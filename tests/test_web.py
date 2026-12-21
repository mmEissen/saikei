import collections.abc
import datetime
import hashlib
import html
import html.parser
import io
import os
import pathlib
import re
import socket
import subprocess
import sys
import threading
import typing
import urllib.request

import flask
import flask.testing
import pytest
import sqlalchemy
import sqlalchemy.orm
import syrupy.assertion
import werkzeug.test
from conftest import make_project, wait_for

import saikei
from saikei import core, db, models, proposals, web


def _set(database: pathlib.Path, branch_id: int, **values: object) -> None:
    engine = core.open_project(database.parent.parent)
    with sqlalchemy.orm.Session(engine) as session:
        session.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == branch_id)
            .values(**values)
        )
        session.commit()
    engine.dispose()


class _Texts(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.labels: list[str] = []
        self._text: list[str] | None = None
        self._in_icon = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "a" and "branch" in (dict(attrs).get("class") or "").split():
            self._text = []
        # Icons (the estimate pie) carry their own aria-label: not part of the label text.
        self._in_icon = dict(attrs).get("role") == "img"

    def handle_endtag(self, tag: str) -> None:
        self._in_icon = False
        if tag == "a" and self._text is not None:
            self.labels.append(" ".join("".join(self._text).split()))
            self._text = None

    def handle_data(self, data: str) -> None:
        if self._text is not None and not self._in_icon:
            self._text.append(data)


class TestTree:
    def test_happy_path(
        self, database: pathlib.Path, html_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/tree")

        assert response.status_code == 200
        assert response.mimetype == "text/html"
        assert response.get_data(as_text=True) == html_snapshot

    def test_labels_branches(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/tree").get_data(as_text=True)

        assert 'aria-label="Branch tree"' in body
        assert 'hx-get="/branches/1"' in body

    def test_interleaving_branches(
        self, tmp_path: pathlib.Path, html_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        # rows top to bottom D, F, E, A, B, Root — B's child F between A's children
        database = make_project(
            tmp_path, (1, "A"), (1, "B"), (2, "D"), (2, "E"), (3, "F")
        )
        for branch_id, rank in {2: -3, 3: -2, 4: -6, 5: -4, 6: -5}.items():
            _set(database, branch_id, rank=rank)

        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        assert body == html_snapshot

    def test_statuses(
        self, database: pathlib.Path, html_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        _set(database, 1, status=models.Status.DOING)
        _set(database, 2, status=models.Status.DOING)
        _set(database, 3, status=models.Status.DONE)

        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        assert body == html_snapshot

    def test_labels_carry_ids(self, database: pathlib.Path) -> None:
        parser = _Texts()

        parser.feed(
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        assert sorted(parser.labels) == ["A #2", "B #3", "C #4", "Root #1"]

    def test_escapes_titles(self, tmp_path: pathlib.Path) -> None:
        database = make_project(tmp_path, (1, 'a<b & "c"'))

        body = (
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        assert 'a&lt;b &amp; &#34;c&#34; <span class="id">#2</span>' in body
        assert "<b" not in body

    def test_hides_pruned_subtree(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        parser = _Texts()

        parser.feed(
            web.create_app(database).test_client().get("/tree").get_data(as_text=True)
        )

        assert sorted(parser.labels) == ["B #3", "Root #1"]

    def test_nodes_not_natively_draggable(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/tree").get_data(as_text=True)

        assert body.count('draggable="false"') == 4

    def test_root_marked(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/tree").get_data(as_text=True)

        assert 'class="ref branch root"' in body


class TestBranchesAreClickable:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/tree").get_data(as_text=True)

        for branch_id in (1, 2, 3, 4):
            assert f'data-branch-id="{branch_id}"' in body
            assert f'hx-get="/branches/{branch_id}"' in body
        assert body.count('href="#branch-') == 4
        assert body.count('hx-target="#panel"') == 4


class TestBranchPanel:
    def test_happy_path(
        self, database: pathlib.Path, snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        _set(database, 2, goal="Make *A* happen", status=models.Status.DOING)
        client = web.create_app(database).test_client()

        response = client.get("/branches/2")

        assert response.status_code == 200
        assert response.get_data(as_text=True) == snapshot

    def test_links(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert 'value="A"' in body and "#2" in body
        assert 'hx-get="/branches/1"' in body  # parent
        assert 'hx-get="/branches/4"' in body  # child
        assert 'href="#branch-4"' in body

    def test_goal_heading(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert "<h3>Goal</h3>" in body
        assert 'aria-label="Goal"' in body
        assert "Root goal" not in body

    def test_root_without_goal_text(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/1").get_data(as_text=True)

        assert "></textarea>" in body

    def test_escapes_goal_text(self, database: pathlib.Path) -> None:
        _set(database, 2, goal="</textarea><script>x</script>")
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert "&lt;/textarea&gt;&lt;script&gt;" in body
        assert "<script>" not in body

    def test_fields_save_automatically(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert 'name="title"' in body and 'value="A"' in body
        assert 'name="goal"' in body
        assert 'hx-post="/branches/2/title"' in body
        assert 'hx-post="/branches/2/goal"' in body
        assert (
            "hx-trigger=\"input changed delay:5s, blur changed, keydown[key=='Enter']\""
            in body
        )
        assert body.count('hx-trigger="input changed delay:5s, blur changed"') == 1
        assert body.count('hx-target="#save-status"') == 3  # title, goal, details
        assert (
            'hx-trigger="input changed delay:5s"' in body
        )  # details: page.js saves on blur
        assert 'id="save-status"' in body

    def test_live_reload_pauses_while_editing(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert 'hx-trigger="sse:tree-changed[' in body
        assert "document.activeElement" in body and ".branch-panel" in body

    @pytest.mark.parametrize(
        "path",
        [
            pytest.param("/branches/99", id="missing"),
            pytest.param("/branches/abc", id="not_a_number"),
        ],
    )
    def test_missing(self, database: pathlib.Path, path: str) -> None:
        client = web.create_app(database).test_client()

        assert client.get(path).status_code == 404

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        assert client.get("/branches/4").status_code == 404


HTMX = {"HX-Request": "true"}


def _title(database: pathlib.Path, branch_id: int) -> str:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).title
    finally:
        engine.dispose()


class TestSaveTitle:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/title", data={"title": "A2"}, headers=HTMX)

        assert response.status_code == 200
        assert "Saved" in response.get_data(as_text=True)
        assert _title(database, 2) == "A2"

    def test_invalid_title(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/title", data={"title": ""}, headers=HTMX)

        assert response.status_code == 422
        assert "must not be empty" in response.get_data(as_text=True)
        assert _title(database, 2) == "A"

    def test_missing_branch(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post(
                "/branches/99/title", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        assert (
            client.post(
                "/branches/4/title", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_missing_field(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post("/branches/2/title", data={}, headers=HTMX).status_code == 400
        )

    def test_refuses_requests_not_from_htmx(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/title", data={"title": "X"})

        assert response.status_code == 403
        assert _title(database, 2) == "A"

    def test_refuses_foreign_origin(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        headers = {**HTMX, "Origin": "https://evil.example"}

        response = client.post(
            "/branches/2/title", data={"title": "X"}, headers=headers
        )

        assert response.status_code == 403
        assert _title(database, 2) == "A"

    def test_accepts_own_origin(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        headers = {**HTMX, "Origin": "http://localhost"}

        assert (
            client.post(
                "/branches/2/title", data={"title": "X"}, headers=headers
            ).status_code
            == 200
        )


class TestHostCheck:
    def test_refuses_foreign_host_names(self, database: pathlib.Path) -> None:
        # DNS rebinding — an attacker's domain resolving to this machine
        client = web.create_app(database).test_client()

        page = client.get("/", base_url="http://evil.example:8765")
        save = client.post(
            "/branches/2/title",
            data={"title": "X"},
            headers={**HTMX, "Origin": "http://evil.example:8765"},
            base_url="http://evil.example:8765",
        )

        assert page.status_code == 403
        assert save.status_code == 403
        assert _title(database, 2) == "A"

    @pytest.mark.parametrize(
        "base_url",
        [
            pytest.param("http://localhost:8765", id="localhost"),
            pytest.param("http://127.0.0.1:8765", id="ipv4"),
            pytest.param("http://[::1]:8765", id="ipv6"),
            pytest.param("http://192.168.1.20:8765", id="lan_ip"),
        ],
    )
    def test_accepts_local_names_and_ips(
        self, database: pathlib.Path, base_url: str
    ) -> None:
        client = web.create_app(database).test_client()

        assert client.get("/", base_url=base_url).status_code == 200


class TestDetails:
    def test_rendered(self, database: pathlib.Path) -> None:
        _set(database, 2, details="**b** [s](docs/x.md)")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert "<strong>b</strong>" in page
        assert 'hx-post="/open"' in page
        assert ">**b** [s](docs/x.md)</textarea>" in page

    def test_save(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/details", data={"details": "ctx"}, headers=HTMX
        )

        assert response.status_code == 200
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).details == "ctx"
        engine.dispose()


def _thread(database: pathlib.Path, branch_id: int, text: str) -> int:
    engine = core.open_project(database.parent.parent)
    try:
        return core.start_thread(engine, branch_id, text)
    finally:
        engine.dispose()


def _threads(database: pathlib.Path, branch_id: int) -> tuple[core.ThreadView, ...]:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).threads
    finally:
        engine.dispose()


def _set_awaiting(database: pathlib.Path, thread_id: int, pid: int | None) -> None:
    engine = core.open_project(database.parent.parent)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Thread)
            .where(models.Thread.id == thread_id)
            .values(awaiting_pid=pid)
        )
    engine.dispose()


def _dead_pid() -> int:
    process = subprocess.Popen([sys.executable, "-c", ""])
    process.wait()
    return process.pid


class TestAwaitingDot:
    DOT = 'class="awaiting-dot"'

    def test_live_pid(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "Q?")
        _set_awaiting(database, thread_id, os.getpid())
        client = web.create_app(database).test_client()

        panel = client.get("/branches/2").get_data(as_text=True)
        tree = client.get("/tree").get_data(as_text=True)

        assert self.DOT in panel
        assert 'aria-label="AI is waiting for a reply"' in panel
        [branch] = re.findall(r'<a [^>]*data-branch-id="2".*?</a>', tree)
        assert self.DOT in branch
        assert tree.count(self.DOT) == 1

    @pytest.mark.parametrize("dead", [True, False])
    def test_no_dot(self, database: pathlib.Path, dead: bool) -> None:
        thread_id = _thread(database, 2, "Q?")
        if dead:
            _set_awaiting(database, thread_id, _dead_pid())
        client = web.create_app(database).test_client()

        panel = client.get("/branches/2").get_data(as_text=True)
        tree = client.get("/tree").get_data(as_text=True)

        assert self.DOT not in panel
        assert self.DOT not in tree


class TestComments:
    def test_shown_in_panel(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "**Q?**")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert f'data-thread-id="{thread_id}"' in page
        assert "<strong>Q?</strong>" in page
        assert f'aria-label="Reply to thread #{thread_id}"' in page
        assert 'aria-label="New thread"' in page

    def test_comment_escapes_raw_html(self, database: pathlib.Path) -> None:
        _thread(database, 2, "<script>alert(1)</script>")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert "<script>alert(1)</script>" not in page
        assert "&lt;script&gt;" in page

    def test_start_thread_route(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/threads", data={"text": "note"}, headers=HTMX
        )

        assert response.status_code == 200
        assert 'data-branch-id="2"' in response.text
        assert "note" in response.text
        [thread] = _threads(database, 2)
        assert [(c.author, c.text) for c in thread.comments] == [
            (models.Actor.USER, "note")
        ]

    def test_reply_route(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "Q?")
        client = web.create_app(database).test_client()

        response = client.post(
            f"/threads/{thread_id}/comments", data={"text": "A!"}, headers=HTMX
        )

        assert response.status_code == 200
        assert 'data-branch-id="2"' in response.text
        [thread] = _threads(database, 2)
        assert [(c.author, c.text) for c in thread.comments] == [
            (models.Actor.AGENT, "Q?"),
            (models.Actor.USER, "A!"),
        ]

    def test_comment_route_empty_422(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "Q?")
        client = web.create_app(database).test_client()

        response = client.post(
            f"/threads/{thread_id}/comments", data={"text": " "}, headers=HTMX
        )

        assert response.status_code == 422
        assert "comment is empty" in response.text
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_comment_route_missing_thread_404(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/threads/99/comments", data={"text": "x"}, headers=HTMX)

        assert response.status_code == 404

    def test_comment_route_pruned_branch_404(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "Q?")
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        threads = client.post("/branches/2/threads", data={"text": "x"}, headers=HTMX)
        comments = client.post(
            f"/threads/{thread_id}/comments", data={"text": "x"}, headers=HTMX
        )

        assert (threads.status_code, comments.status_code) == (404, 404)

    def test_routes_need_htmx(self, database: pathlib.Path) -> None:
        thread_id = _thread(database, 2, "Q?")
        client = web.create_app(database).test_client()

        threads = client.post("/branches/2/threads", data={"text": "x"})
        comments = client.post(f"/threads/{thread_id}/comments", data={"text": "x"})

        assert (threads.status_code, comments.status_code) == (403, 403)


def _attach(database: pathlib.Path, document: str, path: str = "d.md") -> None:
    engine = core.open_project(database.parent.parent)
    try:
        core.attach_document(engine, 2, document, path)
    finally:
        engine.dispose()


def _document(database: pathlib.Path, document: str) -> core.DocumentView | None:
    engine = core.open_project(database.parent.parent)
    try:
        branch = core.get_branch(engine, 2)
        return branch.design if document == "design" else branch.plan
    finally:
        engine.dispose()


class TestDocuments:
    def test_approve_design(self, database: pathlib.Path) -> None:
        _attach(database, "design")
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/documents/design/approve", headers=HTMX)

        assert response.status_code == 200
        assert _document(database, "design") == core.DocumentView(
            "d.md", models.DocumentState.APPROVED, None
        )
        assert "approved" in response.text

    def test_approve_plan_with_subagents(self, database: pathlib.Path) -> None:
        _attach(database, "plan", "p.md")
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/documents/plan/approve",
            data={"build": "subagents"},
            headers=HTMX,
        )

        assert response.status_code == 200
        assert _document(database, "plan") == core.DocumentView(
            "p.md", models.DocumentState.APPROVED, models.BuildMode.SUBAGENTS
        )
        assert 'aria-label="Approved, build with subagents"' in response.text

    def test_approve_twice_shows_error(self, database: pathlib.Path) -> None:
        _attach(database, "design")
        client = web.create_app(database).test_client()
        client.post("/branches/2/documents/design/approve", headers=HTMX)

        response = client.post("/branches/2/documents/design/approve", headers=HTMX)

        assert response.status_code == 422
        assert "is not waiting for approval" in response.text
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_approve_refused_for_replaced_document(
        self, database: pathlib.Path
    ) -> None:
        _attach(database, "design", "a.md")
        client = web.create_app(database).test_client()
        _attach(database, "design", "b.md")

        response = client.post(
            "/branches/2/documents/design/approve",
            data={"path": "a.md"},
            headers=HTMX,
        )

        assert response.status_code == 422
        assert "changed since" in response.text
        assert _document(database, "design") == core.DocumentView(
            "b.md", models.DocumentState.WAITING, None
        )

    def test_panel_sends_shown_path(self, database: pathlib.Path) -> None:
        _attach(database, "design", "a.md")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert page.count('"path": "a.md"') == 1

    def test_unknown_document_404(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/documents/memo/approve", headers=HTMX)

        assert response.status_code == 404

    def test_panel_rows(self, database: pathlib.Path) -> None:
        _attach(database, "design", "docs/d.md")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert 'hx-post="/open"' in page
        assert ">Design</a>" in page
        assert 'title="docs/d.md"' in page
        assert 'aria-label="Approve design"' in page
        assert "<h3>Design" not in page
        assert "Request changes" not in page

    def test_plan_row_build_buttons(self, database: pathlib.Path) -> None:
        _attach(database, "plan", "p.md")
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert 'aria-label="Approve, build inline"' in page
        assert 'aria-label="Approve, build with subagents"' in page

    def test_plan_approved_shows_mode(self, database: pathlib.Path) -> None:
        _attach(database, "plan", "p.md")
        client = web.create_app(database).test_client()

        page = client.post(
            "/branches/2/documents/plan/approve",
            data={"build": "subagents"},
            headers=HTMX,
        ).text

        assert (
            'aria-label="Approved, build with subagents" aria-pressed="true" disabled'
            in page
        )
        assert 'aria-label="Build inline" aria-pressed="false" disabled' in page

    def test_changes_requested_old_row(self, database: pathlib.Path) -> None:
        _attach(database, "design")
        _set(database, 2, design_state=models.DocumentState.CHANGES)
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert 'title="d.md · Changes requested"' in page
        assert 'aria-label="Approve' not in page

    def test_no_rows_without_documents(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").get_data(as_text=True)

        assert "doc-pill" not in page

    def test_locked_panel_has_no_buttons(self, database: pathlib.Path) -> None:
        _attach(database, "design")
        _propose_rename(database)
        client = web.create_app(database).test_client()

        page = client.get("/branches/3").get_data(as_text=True)
        page_a = client.get("/branches/2").get_data(as_text=True)

        assert 'aria-label="Approve' not in page + page_a

    def test_request_changes_route_gone(self, database: pathlib.Path) -> None:
        _attach(database, "design")
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/documents/design/changes",
            data={"text": "shorter"},
            headers=HTMX,
        )

        assert response.status_code in (404, 405)


class TestRenderedDetails:
    def test_happy_path(self, database: pathlib.Path) -> None:
        _set(database, 2, details="*x*")
        client = web.create_app(database).test_client()

        response = client.get("/branches/2/details")

        assert response.status_code == 200
        assert response.get_data(as_text=True).strip() == "<p><em>x</em></p>"

    def test_hidden_branch(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        assert client.get("/branches/2/details").status_code == 404


class TestSaveGoal:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/goal", data={"goal": "line 1\nline 2"}, headers=HTMX
        )

        assert response.status_code == 200
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).goal == "line 1\nline 2"
        engine.dispose()

    def test_allows_empty(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post("/branches/2/goal", data={"goal": ""}, headers=HTMX).status_code
            == 200
        )


class TestIndex:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/")

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert "<title>Root · saikei</title>" in body
        assert saikei.__version__ in body
        assert "<svg" in body

    def test_wires_live_updates(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        assert 'hx-ext="sse"' in body
        assert 'sse-connect="/events"' in body
        assert 'hx-get="/tree"' in body
        assert 'hx-trigger="sse:tree-changed"' in body

    def test_status_bar_below_tree(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        assert body.index('class="layout"') < body.index('class="status-bar"')

    def test_no_legend_compost_button_first(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        bar = body.split('class="status-bar"', 1)[1].split("</div>", 1)[0]
        assert "legend" not in body
        assert "To do" not in body
        assert bar.lstrip(">\n ").startswith(
            '<button type="button" id="compost-button"'
        )

    def test_no_priority_explanation(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        assert "Higher row" not in body

    def test_uses_only_local_scripts(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        assert 'src="/static/htmx.min.js"' in body
        assert 'src="/static/sse.js"' in body
        without_namespace = body.replace('xmlns="http://www.w3.org/2000/svg"', "")
        assert "http://" not in without_namespace
        assert "https://" not in without_namespace

    def test_serves_static_files(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        responses = [
            client.get(f"/static/{name}") for name in ("htmx.min.js", "sse.js")
        ]

        assert [r.status_code for r in responses] == [200, 200]


class _Stream:
    """Reads an event stream in a background thread. The stream is closed from that same
    thread (closing a generator from another thread while it runs is an error)."""

    def __init__(self, client: flask.testing.FlaskClient) -> None:
        self.chunks: list[str] = []
        self._stop = threading.Event()
        self._response = client.get("/events", buffered=False)
        self._thread = threading.Thread(target=self._read, daemon=True)
        self._thread.start()

    def _read(self) -> None:
        try:
            for chunk in self._response.iter_encoded():
                self.chunks.append(chunk.decode())
                if self._stop.is_set():
                    break
        finally:
            self._response.close()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=2)


def _changes(stream: _Stream) -> int:
    return sum(chunk.count("event: tree-changed") for chunk in stream.chunks)


@pytest.mark.usefixtures("fast_events")
class TestEvents:
    def test_happy_path(self, database: pathlib.Path) -> None:
        stream = _Stream(web.create_app(database).test_client())
        assert wait_for(lambda: _changes(stream) == 1, 2)

        engine = core.open_project(database.parent.parent)
        core.create_branch(engine, 1, "New")
        engine.dispose()

        try:
            assert wait_for(lambda: _changes(stream) == 2, 2)
        finally:
            stream.stop()

    def test_heartbeat_without_changes(self, database: pathlib.Path) -> None:
        stream = _Stream(web.create_app(database).test_client())

        def heartbeat() -> bool:
            return any(": heartbeat" in chunk for chunk in stream.chunks)

        assert wait_for(heartbeat)
        stream.stop()

        assert _changes(stream) == 1  # only the one sent on connect

    def test_first_message_is_a_change(self, database: pathlib.Path) -> None:
        # a page may have missed changes while it had no connection (server
        # restart, reconnect), so every new connection starts with a refresh
        stream = _Stream(web.create_app(database).test_client())

        assert wait_for(lambda: bool(stream.chunks), 2)
        stream.stop()

        assert stream.chunks[0].startswith("event: tree-changed\n")

    def test_content_type(self, database: pathlib.Path) -> None:
        response = web.create_app(database).test_client().get("/events", buffered=False)
        response.close()

        assert response.mimetype == "text/event-stream"


class TestPageScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        assert 'src="/static/page.js"' in page
        assert "htmx:beforeSwap" in script
        assert "htmx:afterSwap" in script
        assert "scrollHeight" in script


@pytest.fixture
def busy_port() -> collections.abc.Iterator[int]:
    with socket.socket() as held:
        held.bind(("127.0.0.1", 0))
        held.listen()
        yield held.getsockname()[1]


class TestBind:
    def test_default_port(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert web.DEFAULT_PORT == 8765
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        monkeypatch.setattr(web, "DEFAULT_PORT", free)

        server = web.bind(database, "127.0.0.1", None)

        try:
            assert server.port == free
        finally:
            server.server_close()

    def test_falls_back_when_default_taken(
        self, database: pathlib.Path, busy_port: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(web, "DEFAULT_PORT", busy_port)

        server = web.bind(database, "127.0.0.1", None)

        try:
            assert server.port not in (busy_port, 0)
        finally:
            server.server_close()

    def test_serves(self, database: pathlib.Path) -> None:
        server = web.bind(database, "127.0.0.1", 0)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{server.port}/") as page:
                assert page.status == 200
        finally:
            server.shutdown()
            thread.join()
            server.server_close()

    def test_port_taken_on_other_address_raises(
        self, database: pathlib.Path, busy_port: int
    ) -> None:
        with pytest.raises(web.PortInUseError, match=str(busy_port)):
            web.bind(database, "0.0.0.0", busy_port)

    def test_debug_off_despite_environment(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("FLASK_DEBUG", "1")

        server = web.bind(database, "127.0.0.1", 0)

        try:
            assert isinstance(server.app, flask.Flask)
            assert server.app.debug is False
        finally:
            server.server_close()

    def test_explicit_port_taken_raises(
        self, database: pathlib.Path, busy_port: int
    ) -> None:
        with pytest.raises(web.PortInUseError, match=str(busy_port)):
            web.bind(database, "127.0.0.1", busy_port)

    def test_reloader_child_serves_on_parent_socket(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        parent = web.bind(database, "127.0.0.1", 0)
        monkeypatch.setenv("WERKZEUG_RUN_MAIN", "true")
        monkeypatch.setenv("WERKZEUG_SERVER_FD", str(parent.fileno()))

        child = web.bind(database, "127.0.0.1", None)
        thread = threading.Thread(
            target=child.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        try:
            assert child.port == parent.port
            with urllib.request.urlopen(f"http://127.0.0.1:{parent.port}/") as page:
                assert page.status == 200
        finally:
            child.shutdown()
            thread.join()
            child.server_close()
            parent.server_close()


class TestServe:
    def test_without_reload_serves_in_process(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        served: list[bool] = []
        server = web.bind(database, "127.0.0.1", 0)
        monkeypatch.setattr(server, "serve_forever", lambda: served.append(True))

        try:
            web.serve(server, reload=False)
        finally:
            server.server_close()

        assert served == [True]

    def test_reload_hands_socket_to_reloader(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("WERKZEUG_SERVER_FD", "")
        calls: list[tuple[object, list[str]]] = []

        def run_with_reloader(main: object, extra_files: list[str]) -> None:
            calls.append((main, extra_files))

        monkeypatch.setattr("werkzeug._reloader.run_with_reloader", run_with_reloader)
        server = web.bind(database, "127.0.0.1", 0)

        try:
            web.serve(server, reload=True)

            assert os.environ["WERKZEUG_SERVER_FD"] == str(server.fileno())
            assert server.socket.get_inheritable()
            [(main, extra_files)] = calls
            assert main == server.serve_forever
            template = pathlib.Path(web.__file__).parent / "templates" / "index.html"
            assert str(template) in extra_files
        finally:
            server.server_close()


class TestPanelWiring:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        assert 'id="panel"' in page
        assert page.index('sse-connect="/events"') < page.index('id="panel"')
        for needle in (
            "#branch-",
            "Escape",
            "htmx:responseError",
            "selected",
            "data-close-panel",
        ):
            assert needle in script


class TestHtmxConfig:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/").get_data(as_text=True)

        assert '<meta name="htmx-config"' in page
        assert "422" in page


class TestEscapeLeavesFieldFirst:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert ".blur()" in script


class TestFailedSaveFeedback:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # error answers and network failures of a field's save are shown
        assert "htmx:sendError" in script
        assert "Not saved" in script


class TestCatchUpAfterEditing:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # a refresh skipped while typing is done once focus leaves the panel
        assert "htmx:sseMessage" in script
        assert "focusout" in script


def _engine_for(database: pathlib.Path) -> sqlalchemy.Engine:
    return core.open_project(database.parent.parent)


class TestCreateChild:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/children", data={"title": "New"}, headers=HTMX
        )

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'data-branch-id="5"' in body
        assert 'value="New"' in body
        assert re.search(r'<textarea class="goal-field"[^>]*data-autofocus', body)
        engine = _engine_for(database)
        parent = core.get_branch(engine, 5).parent
        assert parent is not None and parent.id == 2
        engine.dispose()

    def test_stay_on_parent(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/children", data={"title": "New", "stay": "1"}, headers=HTMX
        )

        assert response.status_code == 200
        body = response.get_data(as_text=True)
        assert 'data-branch-id="2"' in body
        assert 'New <span class="id">#5</span>' in body
        assert re.search(r'<input class="new-child-field"[^>]*data-autofocus', body)

    def test_typed_order(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        for title in ("X", "Y", "Z"):
            client.post(
                "/branches/3/children", data={"title": title, "stay": "1"}, headers=HTMX
            )

        engine = _engine_for(database)
        titles = [view.title for view in core.list_branches(engine)]
        engine.dispose()
        assert titles.index("X") < titles.index("Y") < titles.index("Z")

    def test_invalid_title(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/children", data={"title": ""}, headers=HTMX)

        assert response.status_code == 422
        assert "must not be empty" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"
        assert client.get("/branches/5").status_code == 404

    def test_done_parent(self, database: pathlib.Path) -> None:
        _set(database, 2, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/children", data={"title": "New"}, headers=HTMX
        )

        assert response.status_code == 422
        assert "is done" in response.get_data(as_text=True)
        assert client.get("/branches/5").status_code == 404

    def test_missing_parent(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post(
                "/branches/99/children", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_hidden_below_pruned(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=sqlalchemy.func.now())
        client = web.create_app(database).test_client()

        assert (
            client.post(
                "/branches/4/children", data={"title": "X"}, headers=HTMX
            ).status_code
            == 404
        )

    def test_missing_field(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post("/branches/2/children", data={}, headers=HTMX).status_code
            == 400
        )

    def test_refuses_requests_not_from_htmx(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert (
            client.post("/branches/2/children", data={"title": "X"}).status_code == 403
        )


def _children_entry(body: str) -> str:
    return body.split("<dt>Children</dt>", 1)[1].split("</dd>", 1)[0]


class TestNewChildField:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        children = _children_entry(body)
        assert (
            '<button type="button" class="add-child">+ Add child</button>' in children
        )
        assert '<div class="new-child" hidden>' in children
        assert 'hx-post="/branches/2/children"' in children
        assert (
            "<kbd>↵</kbd> edit goal · <kbd>⇧</kbd><kbd>↵</kbd> add another" in children
        )
        assert "<form" not in body
        for needle in ("shiftKey", "stay", "data-autofocus", ".add-child"):
            assert needle in script

    def test_new_child_field_has_todo_square(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        new_child = _children_entry(body).split('class="new-child"', 1)[1]
        assert re.search(
            r'<span class="square n-todo"></span>\s*<input class="new-child-field"',
            new_child,
        )

    def test_open_after_stay(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.post(
            "/branches/2/children", data={"title": "New", "stay": "1"}, headers=HTMX
        ).get_data(as_text=True)

        children = _children_entry(body)
        assert 'class="add-child" hidden' in children
        assert '<div class="new-child">' in children

    def test_no_children(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        children = _children_entry(body)
        assert "–" not in children
        assert "+ Add child" in children

    def test_done_branch(self, database: pathlib.Path) -> None:
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        assert "add-child" not in body
        assert "new-child-field" not in body
        assert "–" in _children_entry(body)

    def test_done_children_collapsed_above_open_ones(
        self, database: pathlib.Path
    ) -> None:
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        children = _children_entry(client.get("/branches/1").get_data(as_text=True))

        done, rest = children.split("</details>", 1)
        assert '<details class="done-children"><summary>1 done</summary>' in done
        assert 'href="#branch-3"' in done
        assert 'href="#branch-2"' not in done
        assert 'href="#branch-2"' in rest

    def test_no_done_children_no_toggle(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/1").get_data(as_text=True)

        assert "done-children" not in body


class TestAddChildKeepsFocus:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # pressing "+ Add child" must not take focus (Safari and Firefox move it
        # to the body), or the panel's catch-up reload replaces the just-opened field
        handler = script.split('addEventListener("mousedown"', 1)[1][:300]
        assert ".add-child" in handler
        assert "preventDefault()" in handler


class TestBranchLabels:
    def test_tree(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/tree").get_data(as_text=True)

        assert (
            '<span class="square n-todo"></span>'
            '<span class="estimate none" role="img" aria-label="Not estimated" title="Not estimated">–</span>A <span class="id">#2</span></a>'
            in body
        )

    def test_panel_links(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        assert (
            '<span class="square n-todo"></span>'
            '<span class="estimate none" role="img" aria-label="Not estimated" title="Not estimated">–</span>Root <span class="id">#1</span></a>'
            in body
        )
        assert (
            '<span class="square n-todo"></span>'
            '<span class="estimate none" role="img" aria-label="Not estimated" title="Not estimated">–</span>C <span class="id">#4</span></a>'
            in _children_entry(body)
        )

    def test_done(self, database: pathlib.Path) -> None:
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        panel = client.get("/branches/2").get_data(as_text=True)
        own = client.get("/branches/4").get_data(as_text=True)
        tree = client.get("/tree").get_data(as_text=True)

        assert 'class="ref done"' in _children_entry(panel)
        assert '<span class="square n-done"></span>' in _children_entry(panel)
        assert re.search(r'<header class="done">', own)
        assert 'class="ref branch done"' in tree
        assert (
            '<span class="square n-done"></span>'
            '<span class="estimate none" role="img" aria-label="Not estimated" title="Not estimated">–</span>C <span class="id">#4</span>'
            in tree
        )

    def test_done_trunk(self, database: pathlib.Path) -> None:
        for branch in (4, 2, 3, 1):
            _set(database, branch, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        tree = client.get("/tree").get_data(as_text=True)

        assert 'class="ref branch root done"' in tree


class TestStatusMenuScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert ".panel-menu" in script
        assert '"toggle"' in script
        assert ":popover-open" in script
        assert '[aria-checked="true"]' in script
        assert "ArrowDown" in script and "ArrowUp" in script

    def test_placed_before_showing(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # placed in beforetoggle, so the first frame is not drawn at the top-left
        assert '"beforetoggle"' in script

    def test_pressing_keeps_focus(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # Safari/Firefox: mousedown must not blur into a catch-up reload that eats the click
        assert ".branch-panel [popovertarget], .panel-menu button" in script


class TestStatusSquareSize:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # tree: 9px square on 10px labels; the panel square keeps that ratio to the title
        assert "font-size: 10px" in css
        assert ".title-field { flex: 1; min-width: 0; font-size: 1.1em;" in css
        rule = css.split(
            ".branch-panel .status-trigger, .branch-panel .estimate-trigger {", 1
        )[1].split("}", 1)[0]
        assert "font-size: 1.1em" in rule
        square = css.split(".branch-panel .status-trigger .square {", 1)[1].split(
            "}", 1
        )[0]
        assert "width: .9em; height: .9em;" in square


class TestDetailsFieldFont:
    def test_monospace(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        rule = css.split(".details-field { font-family:", 1)[1].split("}", 1)[0]
        assert "monospace" in rule


class TestPruneInFooter:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/2").get_data(as_text=True)

        footer = body.split('class="panel-footer"', 1)[1]
        assert 'id="save-status"' in footer
        assert 'class="prune"' in footer
        assert "✂ prune" in footer
        assert footer.index('id="save-status"') < footer.index('class="prune"')


class TestCatchUpKeepsTyping:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # no catch-up reload while a new sub-goal title is typed or the window is
        # in the background, and a late catch-up never reopens a closed panel
        assert "document.hasFocus()" in script
        assert ".new-child-field" in script.split("focusout", 1)[1]
        assert "X-Catch-Up" in script
        assert "shouldSwap = false" in script


class TestPanelSwapCountsAsCatchUp:
    def test_happy_path(self, database: pathlib.Path) -> None:
        # replacing the panel removes the focused field, which the browser reports
        # as focus leaving the panel; that must not trigger a catch-up reload (it would
        # replace the fresh panel and lose the focus the server asked for)
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        # some htmx:beforeSwap handler clears the skipped mark for the panel
        handlers = script.split('addEventListener("htmx:beforeSwap"')[1:]
        assert any(
            '"panel"' in body.split("addEventListener", 1)[0]
            and "reloadSkipped = false" in body.split("addEventListener", 1)[0]
            for body in handlers
        )


def _order(database: pathlib.Path) -> list[int]:
    engine = core.open_project(database.parent.parent)
    try:
        return [view.id for view in core.list_branches(engine)]
    finally:
        engine.dispose()


class TestMove:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        assert response.status_code == 200
        assert "Moved" in response.get_data(as_text=True)
        assert _order(database) == [3, 4, 2, 1]

    def test_with_children(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/move",
            data={"placement": "below", "target": "3", "with_children": "1"},
            headers=HTMX,
        )

        assert response.status_code == 200
        assert _order(database) == [3, 4, 2, 1]

    def test_clamp_message(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/4/move", data={"placement": "below", "target": "2"}, headers=HTMX
        )

        assert response.status_code == 200
        assert "placed directly above parent #2" in response.get_data(as_text=True)

    @pytest.mark.parametrize(
        ("branch", "data", "message"),
        [
            pytest.param(
                3,
                {"placement": "above", "target": "99"},
                "does not exist",
                id="target_missing",
            ),
            pytest.param(
                3,
                {"placement": "sideways", "target": "4"},
                "invalid move",
                id="placement",
            ),
            pytest.param(
                3,
                {"placement": "above", "target": "x"},
                "invalid move",
                id="target_not_int",
            ),
            pytest.param(
                3, {"placement": "above"}, "invalid move", id="target_missing_field"
            ),
            pytest.param(1, {"placement": "above", "target": "4"}, "trunk", id="trunk"),
        ],
    )
    def test_refusals_are_422(
        self, database: pathlib.Path, branch: int, data: dict[str, str], message: str
    ) -> None:
        client = web.create_app(database).test_client()

        response = client.post(f"/branches/{branch}/move", data=data, headers=HTMX)

        assert response.status_code == 422
        assert message in response.get_data(as_text=True)
        assert _order(database) == [4, 2, 3, 1]

    def test_done_is_422(self, database: pathlib.Path) -> None:
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        assert response.status_code == 422
        assert "keep their place" in response.get_data(as_text=True)

    def test_pruned_is_404(self, database: pathlib.Path) -> None:
        _set(database, 3, pruned_at=datetime.datetime(2026, 11, 23))
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}, headers=HTMX
        )

        assert response.status_code == 404

    def test_requires_htmx_header(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/move", data={"placement": "above", "target": "4"}
        )

        assert response.status_code == 403
        assert _order(database) == [4, 2, 3, 1]


def _siblings(tmp_path: pathlib.Path) -> pathlib.Path:
    """Root (1) with A (2), B (3) and X (4) under it; rows top first: X, A, B, Root."""
    database = make_project(tmp_path, (1, "A"), (1, "B"), (1, "X"))
    for branch_id, rank in ((4, 0), (2, 1), (3, 2), (1, 3)):
        _set(database, branch_id, rank=rank)
    return database


class TestSelected:
    def test_move_with_selected(self, tmp_path: pathlib.Path) -> None:
        database = _siblings(tmp_path)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/move",
            data={"placement": "above", "target": "4", "selected": ["2"]},
            headers=HTMX,
        )

        assert response.status_code == 200
        assert _order(database) == [2, 3, 4, 1]

    def test_reparent_with_selected(self, tmp_path: pathlib.Path) -> None:
        database = _siblings(tmp_path)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/parent", data={"parent": "4", "selected": ["3"]}, headers=HTMX
        )

        assert response.status_code == 200
        assert (_parent_id(database, 2), _parent_id(database, 3)) == (4, 4)

    def test_reparent_selected_confirm_round_trip(self, tmp_path: pathlib.Path) -> None:
        database = _siblings(tmp_path)
        _set(database, 1, status=models.Status.DOING)
        _set(database, 2, status=models.Status.DOING)
        client = web.create_app(database).test_client()
        token = core.Reparent((2, 3), 4, (4,), ()).token

        refused = client.post(
            "/branches/2/parent", data={"parent": "4", "selected": ["3"]}, headers=HTMX
        )

        assert refused.status_code == 409
        assert '"selected": ["3"]' in refused.text
        confirmed = client.post(
            "/branches/2/parent",
            data={"parent": "4", "selected": ["3"], "confirm": token},
            headers=HTMX,
        )
        assert confirmed.status_code == 200
        assert (_parent_id(database, 2), _parent_id(database, 3)) == (4, 4)

    @pytest.mark.parametrize("path", ["/branches/3/move", "/branches/3/parent"])
    def test_selected_not_shown_404(self, tmp_path: pathlib.Path, path: str) -> None:
        client = web.create_app(_siblings(tmp_path)).test_client()

        response = client.post(
            path,
            data={"placement": "above", "target": "4", "parent": "4", "selected": "99"},
            headers=HTMX,
        )

        assert response.status_code == 404

    @pytest.mark.parametrize("path", ["/branches/3/move", "/branches/3/parent"])
    def test_selected_not_integer_422(self, tmp_path: pathlib.Path, path: str) -> None:
        client = web.create_app(_siblings(tmp_path)).test_client()

        response = client.post(
            path,
            data={"placement": "above", "target": "4", "parent": "4", "selected": "x"},
            headers=HTMX,
        )

        assert response.status_code == 422


def _parent_id(database: pathlib.Path, branch_id: int) -> int | None:
    engine = core.open_project(database.parent.parent)
    try:
        parent = core.get_branch(engine, branch_id).parent
        return None if parent is None else parent.id
    finally:
        engine.dispose()


class TestReparent:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/4/parent", data={"parent": "3"}, headers=HTMX)

        assert response.status_code == 200
        assert "#4 now under #3" in response.text
        assert _parent_id(database, 4) == 3

    def test_with_children_confirm_keeps_flag(self, database: pathlib.Path) -> None:
        engine = core.open_project(database.parent.parent)
        core.create_branch(engine, 1, "D")
        engine.dispose()
        _set(database, 1, status=models.Status.DOING)
        _set(database, 2, status=models.Status.DOING)
        client = web.create_app(database).test_client()
        token = core.Reparent((2,), 5, (5,), ()).token

        refused = client.post(
            "/branches/2/parent",
            data={"parent": "5", "with_children": "1"},
            headers=HTMX,
        )

        assert refused.status_code == 409
        assert '"with_children": "1"' in refused.text
        confirmed = client.post(
            "/branches/2/parent",
            data={"parent": "5", "confirm": token, "with_children": "1"},
            headers=HTMX,
        )
        assert confirmed.status_code == 200
        assert _order(database) == [4, 2, 5, 3, 1]

    def test_needs_confirm_then_confirms(self, database: pathlib.Path) -> None:
        _set(database, 1, status=models.Status.DOING)
        _set(database, 2, status=models.Status.DOING)
        _set(database, 4, status=models.Status.DOING)
        client = web.create_app(database).test_client()
        token = core.Reparent((4,), 3, (3,), (2,)).token

        refused = client.post("/branches/4/parent", data={"parent": "3"}, headers=HTMX)

        assert refused.status_code == 409
        assert "#4 now under #3; #3 now doing; #2 back to todo" in refused.text
        assert token in refused.text
        assert "data-clear-move-status" in refused.text
        assert _parent_id(database, 4) == 2

        confirmed = client.post(
            "/branches/4/parent", data={"parent": "3", "confirm": token}, headers=HTMX
        )

        assert confirmed.status_code == 200
        assert _parent_id(database, 4) == 3

    @pytest.mark.parametrize(
        ("branch", "data", "message"),
        [
            pytest.param(2, {"parent": "4"}, "cannot move under itself", id="cycle"),
            pytest.param(4, {"parent": "99"}, "does not exist", id="parent_missing"),
            pytest.param(4, {"parent": "x"}, "invalid parent", id="not_int"),
            pytest.param(4, {}, "invalid parent", id="no_field"),
            pytest.param(1, {"parent": "2"}, "trunk", id="trunk"),
        ],
    )
    def test_refusals_are_422(
        self, database: pathlib.Path, branch: int, data: dict[str, str], message: str
    ) -> None:
        client = web.create_app(database).test_client()

        response = client.post(f"/branches/{branch}/parent", data=data, headers=HTMX)

        assert response.status_code == 422
        assert message in response.text

    def test_pruned_is_404(self, database: pathlib.Path) -> None:
        _set(database, 4, pruned_at=datetime.datetime(2026, 11, 23))
        client = web.create_app(database).test_client()

        response = client.post("/branches/4/parent", data={"parent": "3"}, headers=HTMX)

        assert response.status_code == 404


class TestNoPriorityButtons:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        # dragging in the tree reprioritises
        assert "/step" not in body
        assert "move-buttons" not in body

    def test_step_route_gone(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/step", data={"direction": "up"}, headers=HTMX
        )

        assert response.status_code == 404


class TestTreeRowData:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        svg = client.get("/tree").get_data(as_text=True)

        assert (
            'data-branch-id="4" data-row="0" data-parent-id="2" data-status="todo"'
            in svg
        )
        assert (
            'data-branch-id="1" data-row="3" data-parent-id="" data-status="todo"'
            in svg
        )


class TestDragScript:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert "pointerdown" in script
        assert "/move" in script
        assert "placement" in script

    def test_uses_html_tree(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert ".branch-tree .branch" in script
        for svg_only in ("g.branch", "getScreenCTM", "createElementNS"):
            assert svg_only not in script


class TestDragFeedback:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/").get_data(as_text=True)
        script = client.get("/static/page.js").get_data(as_text=True)

        # drops report into a status line next to the tree, errors included
        assert 'id="move-status"' in page
        assert 'target: "#move-status"' in script
        assert '"move-status"' in script


def _status(database: pathlib.Path, branch_id: int) -> models.Status:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).status
    finally:
        engine.dispose()


class TestSetStatus:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/4/status", data={"status": "doing"}, headers=HTMX
        )

        assert response.status_code == 200
        assert 'data-branch-id="4"' in response.get_data(as_text=True)
        assert _status(database, 4) is models.Status.DOING

    def test_needs_confirm(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        token = core.StatusChange(3, models.Status.DOING, (3,), (1,), ()).token
        dialog = client.post(
            "/branches/3/status", data={"status": "doing"}, headers=HTMX
        )
        body = dialog.get_data(as_text=True)
        assert dialog.status_code == 409
        assert "#3 moves above its todo siblings; #1 now doing" in body
        assert token in body
        assert _order(database) == [4, 2, 3, 1]

        response = client.post(
            "/branches/3/status",
            data={"status": "doing", "confirm": token},
            headers=HTMX,
        )

        assert response.status_code == 200
        assert _order(database) == [4, 3, 2, 1]
        assert _status(database, 3) is models.Status.DOING

    @pytest.mark.parametrize(
        ("branch_id", "status", "message"),
        [
            pytest.param(4, "doing", "#1, #2 now doing", id="summary"),
            pytest.param(4, "done", "Saved", id="no_side_effects"),
        ],
    )
    def test_reports_result(
        self, database: pathlib.Path, branch_id: int, status: str, message: str
    ) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            f"/branches/{branch_id}/status", data={"status": status}, headers=HTMX
        )

        shown = re.search(
            r'id="save-status"[^>]*><span class="saved">([^<]*)</span>',
            response.get_data(as_text=True),
        )
        assert shown is not None
        assert shown[1] == message

    def test_stale_token(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/3/status",
            data={"status": "doing", "confirm": "00000000"},
            headers=HTMX,
        )

        assert response.status_code == 409
        assert _order(database) == [4, 2, 3, 1]
        assert _status(database, 3) is models.Status.TODO

    def test_refusal(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/status", data={"status": "done"}, headers=HTMX
        )

        assert response.status_code == 422
        assert "has open sub-branches #4" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_invalid_status(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/status", data={"status": "finished"}, headers=HTMX
        )

        assert response.status_code == 422
        assert "invalid status" in response.get_data(as_text=True)

    def test_requires_htmx(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/4/status", data={"status": "doing"})

        assert response.status_code == 403
        assert _status(database, 4) is models.Status.TODO


class TestStatusMenu:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert 'popovertarget="status-menu"' in header
        assert '<span class="square n-todo"></span>' in header
        assert 'aria-label="Status: todo"' in header
        menu = body.split('id="status-menu"', 1)[1].split("</div>", 1)[0]
        assert menu.count('hx-post="/branches/3/status"') == 3
        assert menu.count('role="menuitemradio"') == 3
        assert menu.count('aria-checked="true"') == 1
        for status in ("todo", "doing", "done"):
            assert f'"status": "{status}"' in menu
        assert "status-buttons" not in body
        assert "aria-pressed" not in menu

    def test_done(self, database: pathlib.Path) -> None:
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        body = client.get("/branches/4").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert '<span class="square n-done"></span>' in header
        assert 'aria-label="Status: done"' in header


class TestEstimateMenu:
    def test_happy_path(self, database: pathlib.Path) -> None:
        _set(database, 3, estimate=models.Size.M)
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert 'popovertarget="estimate-menu"' in header
        assert 'aria-label="Estimate: M"' in header
        assert '<span class="pie" style="--fill: 50%"></span></button>' in header
        menu = body.split('id="estimate-menu"', 1)[1].split("</div>", 1)[0]
        assert menu.count('hx-post="/branches/3/estimate"') == 6
        assert menu.count('role="menuitemradio"') == 6
        assert menu.count('aria-checked="true"') == 1
        checked = menu.split('aria-checked="true"', 1)[1].split("</button>", 1)[0]
        assert "M ~1 day" in " ".join(re.sub(r"<[^>]+>", " ", checked).split())
        for value in ("xs", "s", "m", "l", "xl", ""):
            assert f'"estimate": "{value}"' in menu

    def test_unestimated(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        body = client.get("/branches/3").get_data(as_text=True)

        header = body.split("<header", 1)[1].split("</header>", 1)[0]
        assert 'aria-label="Estimate: none"' in header
        assert ">–</button>" in header
        menu = body.split('id="estimate-menu"', 1)[1].split("</div>", 1)[0]
        checked = menu.split('aria-checked="true"', 1)[1].split("</button>", 1)[0]
        assert "none" in checked


class TestSetOwned:
    def test_marks_and_clears(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        marked = client.post("/branches/2/owned", data={"owned": "true"}, headers=HTMX)

        assert marked.status_code == 200
        text = marked.get_data(as_text=True)
        assert "owned" not in text.split("<header", 1)[1].split("</header>")[0]
        assert (
            'class="owned-switch" role="switch" aria-label="Owned" aria-checked="true"'
            in text
        )
        assert 'title="Changes apply without asking"' in text
        assert ">Owned</span>" in text
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).owned
        cleared = client.post(
            "/branches/2/owned", data={"owned": "false"}, headers=HTMX
        ).get_data(as_text=True)
        assert 'role="switch" aria-label="Owned" aria-checked="false"' in cleared
        assert 'title="Changes ask first"' in cleared
        assert ">Not owned</span>" in cleared
        assert not core.get_branch(engine, 2).owned
        engine.dispose()

    def test_invalid(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/owned", data={"owned": "x"}, headers=HTMX)

        assert response.status_code == 422

    def test_badge_in_tree(self, database: pathlib.Path) -> None:
        _set(database, 2, owned=True)
        client = web.create_app(database).test_client()

        body = client.get("/").get_data(as_text=True)

        assert body.count('class="agent square-agent"') == 1
        assert "owned-badge" not in body


class TestAgentRow:
    def test_start_without_session(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").text

        assert "Start session" in page
        assert "Resume session" not in page

    def test_resume_with_session(self, database: pathlib.Path) -> None:
        engine = core.open_project(database.parent.parent)
        core.link_session(engine, 2, "s1")
        engine.dispose()
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").text

        assert "Resume session" in page
        assert "Start session" not in page

    def test_proposed_panel_disables_switch_and_hides_session(
        self, database: pathlib.Path
    ) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").text

        assert 'aria-label="Owned" aria-checked="false" disabled' in page
        assert "session-button" not in page

    def test_done_without_session_has_no_button(self, database: pathlib.Path) -> None:
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        page = client.get("/branches/4").text

        assert "session-button" not in page

    def test_owned_panel_has_no_top_line(self, database: pathlib.Path) -> None:
        _set(database, 2, owned=True)
        client = web.create_app(database).test_client()

        page = client.get("/branches/2").text

        assert page.startswith('<div class="branch-panel" ')


class TestSetEstimate:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/estimate", data={"estimate": "l"}, headers=HTMX
        )

        assert response.status_code == 200
        assert 'aria-label="Estimate: L"' in response.get_data(as_text=True)
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).estimate is models.Size.L
        engine.dispose()

    def test_clears(self, database: pathlib.Path) -> None:
        _set(database, 2, estimate=models.Size.M)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/estimate", data={"estimate": ""}, headers=HTMX
        )

        assert response.status_code == 200
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).estimate is None
        engine.dispose()

    def test_invalid(self, database: pathlib.Path) -> None:
        _set(database, 2, estimate=models.Size.M)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/estimate", data={"estimate": "huge"}, headers=HTMX
        )

        assert response.status_code == 422
        assert response.headers["HX-Retarget"] == "#save-status"
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).estimate is models.Size.M
        engine.dispose()

    def test_hidden_branch(self, database: pathlib.Path) -> None:
        _set(database, 2, pruned_at=datetime.datetime(2026, 11, 25))
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/estimate", data={"estimate": "s"}, headers=HTMX
        )

        assert response.status_code == 404


class TestPrune:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        token = core.Prune(2, (4,)).token
        dialog = client.post("/branches/2/prune", headers=HTMX)
        body = dialog.get_data(as_text=True)
        assert dialog.status_code == 409
        assert "prunes #2 and sub-branches #4" in body
        assert token in body
        assert client.get("/branches/2").status_code == 200

        response = client.post(
            "/branches/2/prune", data={"confirm": token}, headers=HTMX
        )

        assert response.status_code == 200
        assert response.get_data(as_text=True) == ""
        assert client.get("/branches/2").status_code == 404
        assert client.get("/branches/4").status_code == 404

    def test_refuses_done_descendant(self, database: pathlib.Path) -> None:
        _set(database, 4, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        response = client.post("/branches/2/prune", headers=HTMX)

        assert response.status_code == 422
        assert response.headers["HX-Retarget"] == "#save-status"
        assert "done branches cannot be pruned (#4)" in response.get_data(as_text=True)
        assert client.get("/branches/2").status_code == 200

    def test_stale_token(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/prune", data={"confirm": "00000000"}, headers=HTMX
        )

        assert response.status_code == 409
        assert client.get("/branches/2").status_code == 200

    def test_trunk(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/1/prune", data={"confirm": "00000000"}, headers=HTMX
        )

        assert response.status_code == 422
        assert "the trunk cannot be pruned" in response.get_data(as_text=True)
        assert response.headers["HX-Retarget"] == "#save-status"

    def test_requires_htmx(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()
        token = core.Prune(3, ()).token

        response = client.post("/branches/3/prune", data={"confirm": token})

        assert response.status_code == 403
        assert client.get("/branches/3").status_code == 200


class TestPruneButton:
    @pytest.mark.parametrize(
        ("branch_id", "shown"),
        [
            pytest.param(3, True, id="branch"),
            pytest.param(1, False, id="trunk"),
        ],
    )
    def test_happy_path(
        self, database: pathlib.Path, branch_id: int, shown: bool
    ) -> None:
        client = web.create_app(database).test_client()

        body = client.get(f"/branches/{branch_id}").get_data(as_text=True)

        assert (f'hx-post="/branches/{branch_id}/prune"' in body) is shown

    def test_empty_panel_closes(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        script = client.get("/static/page.js").get_data(as_text=True)

        assert "if (!id) closePanel();" in script


class TestHoverHighlight:
    def test_happy_path(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # tree nodes and panel links: a rounded box lights up, no underline
        rule = css.split(".ref:hover, .ref:focus-visible", 1)[1].split("}", 1)[0]
        assert "background: var(--hover)" in rule
        assert "underline" not in css

    def test_pointer_cursor(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # draggable branches too show the hand, not the grab cursor
        assert "cursor: pointer" in css.split(".ref {", 1)[1].split("}", 1)[0]
        assert "cursor: grab;" not in css

    def test_selected_outlines_box(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # the open branch: a thin grey outline around square and title, not a ring on the square
        rule = css.split(".branch-tree .branch.selected {", 1)[1].split("}", 1)[0]
        assert "outline: 1px solid var(--muted)" in rule
        # on top of the next row's box, but below a dragged branch
        assert "z-index: 1" in rule
        dragging = css.split(".branch-tree .branch.dragging {", 1)[1].split("}", 1)[0]
        assert "z-index: 2" in dragging
        assert ".selected .square" not in css


ROOT_BLOCK = re.compile(r":root\s*\{([^}]*)\}")


def _palettes(css: str) -> list[dict[str, str]]:
    """The light and the dark `:root` variables, as {name: #hex}."""
    return [
        dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-fA-F]{6})", block))
        for block in ROOT_BLOCK.findall(css)
    ]


def _contrast(a: str, b: str) -> float:
    def luminance(hex_color: str) -> float:
        channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (
            c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            for c in channels
        )
        return 0.2126 * r + 0.7152 * g + 0.0722 * b

    light, dark = sorted((luminance(a), luminance(b)), reverse=True)
    return (light + 0.05) / (dark + 0.05)


class TestColorScheme:
    def test_colors_only_in_root(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # every color is a variable, so the palette lives in one place
        assert re.findall(r"#[0-9a-fA-F]{3,8}\b", ROOT_BLOCK.sub("", css)) == []

    def test_text_contrast(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        css = client.get("/static/page.css").get_data(as_text=True)

        # small text meets WCAG AA (4.5:1) on page and panel, light and dark
        palettes = _palettes(css)
        assert len(palettes) == 2
        for palette in palettes:
            for text in ("fg", "muted", "danger"):
                for background in ("bg", "panel"):
                    ratio = _contrast(palette[text], palette[background])
                    assert ratio >= 4.5, (text, background, round(ratio, 2))


class TestUndoRedo:
    def test_undo_then_redo(self, database: pathlib.Path) -> None:
        engine = core.open_project(database.parent.parent)
        core.edit_title(engine, 2, "A2")
        engine.dispose()
        client = web.create_app(database).test_client()

        undone = client.post("/undo", headers=HTMX)
        assert undone.status_code == 200
        assert "Undid: title #2 (agent)" in undone.text
        assert _title(database, 2) == "A"

        redone = client.post("/redo", headers=HTMX)
        assert redone.status_code == 200
        assert "Redid: title #2 (agent)" in redone.text
        assert _title(database, 2) == "A2"

    def test_nothing_to_redo(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.post("/redo", headers=HTMX)

        assert response.status_code == 200
        assert "Nothing to redo" in response.text

    def test_nothing_to_undo(self, tmp_path: pathlib.Path) -> None:
        client = web.create_app(make_project(tmp_path)).test_client()

        response = client.post("/undo", headers=HTMX)

        assert response.status_code == 200
        assert "Nothing to undo" in response.text

    def test_branch_with_comments_is_422(self, database: pathlib.Path) -> None:
        engine = core.open_project(database.parent.parent)
        branch_id = core.create_branch(engine, 1, "D")
        core.start_thread(engine, branch_id, "Q?")
        engine.dispose()
        client = web.create_app(database).test_client()

        response = client.post("/undo", headers=HTMX)

        assert response.status_code == 422
        assert f"branch #{branch_id} has comments" in response.text

    def test_mismatch_is_422(self, database: pathlib.Path) -> None:
        engine = core.open_project(database.parent.parent)
        core.edit_title(engine, 2, "A2")
        engine.dispose()
        _set(database, 2, title="outside")
        client = web.create_app(database).test_client()

        response = client.post("/undo", headers=HTMX)

        assert response.status_code == 422
        assert "the tree changed outside the history" in response.text
        assert _title(database, 2) == "outside"

    @pytest.mark.parametrize("path", ["/undo", "/redo"])
    def test_needs_htmx(self, database: pathlib.Path, path: str) -> None:
        client = web.create_app(database).test_client()

        assert client.post(path).status_code == 403
        assert (
            client.post(
                path, headers={**HTMX, "Origin": "https://evil.example"}
            ).status_code
            == 403
        )

    def test_page_has_history_status(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        assert 'id="history-status"' in client.get("/").text


def _prune_branch(database: pathlib.Path, branch_id: int) -> None:
    engine = core.open_project(database.parent.parent)
    try:
        with pytest.raises(core.PruneConfirmationNeededError) as error:
            core.prune_branch(engine, branch_id)
        core.prune_branch(engine, branch_id, confirmed=error.value.prune.token)
    finally:
        engine.dispose()


class TestCompost:
    """``database`` rows, top first: C (4, child of A), A (2), B (3), Root (1)."""

    def test_empty(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/compost")

        body = response.get_data(as_text=True)
        assert response.status_code == 200
        assert 'data-panel="compost"' in body
        assert "Nothing pruned" in body

    def test_lists_entries(
        self, database: pathlib.Path, html_snapshot: syrupy.assertion.SnapshotAssertion
    ) -> None:
        _prune_branch(database, 2)
        _prune_branch(database, 3)
        client = web.create_app(database).test_client()

        body = client.get("/compost").get_data(as_text=True)

        trees = body.split('<div class="compost-tree"')[1:]
        ids = [
            sorted(
                re.findall(
                    r'class="ref compost-branch[^"]*"[^>]*data-branch-id="(\d+)"', t
                )
            )
            for t in trees
        ]
        assert ids == [["3"], ["2", "4"]]
        assert trees[1].count('<path class="edge"') >= 1
        assert "<path" not in trees[0]
        assert "branch-tree" not in body
        assert 'class="ref branch' not in body
        assert 'hx-get="/branches' not in body
        assert "Drag a branch" not in body
        assert body == html_snapshot

    def test_button_has_no_count(self, database: pathlib.Path) -> None:
        _prune_branch(database, 3)
        client = web.create_app(database).test_client()

        page = client.get("/").get_data(as_text=True)
        tree = client.get("/tree").get_data(as_text=True)

        assert re.search(r'id="compost-button"[^>]*>Compost</button>', page)
        assert "compost-count" not in page + tree

    def test_restore(self, database: pathlib.Path) -> None:
        _prune_branch(database, 2)
        client = web.create_app(database).test_client()

        response = client.post("/compost/4/restore", data={"parent": "3"}, headers=HTMX)

        assert response.status_code == 200
        assert "Restored" in response.get_data(as_text=True)
        assert _parent_id(database, 4) == 3
        assert client.get("/branches/4").status_code == 200

    @pytest.mark.parametrize(
        ("branch_id", "data", "message"),
        [
            pytest.param(
                3, {"parent": "1"}, "branch 3 is not in the compost", id="in-tree"
            ),
            pytest.param(2, {"parent": "4"}, "branch 4 is pruned", id="hidden-parent"),
            pytest.param(2, {"parent": "x"}, "invalid parent", id="bad-parent"),
            pytest.param(2, {}, "invalid parent", id="no-parent"),
        ],
    )
    def test_restore_refusals(
        self,
        database: pathlib.Path,
        branch_id: int,
        data: dict[str, str],
        message: str,
    ) -> None:
        _prune_branch(database, 2)
        client = web.create_app(database).test_client()

        response = client.post(f"/compost/{branch_id}/restore", data=data, headers=HTMX)

        assert response.status_code == 422
        assert message in response.get_data(as_text=True)

    def test_restore_done_parent(self, database: pathlib.Path) -> None:
        _prune_branch(database, 2)
        _set(database, 3, status=models.Status.DONE)
        client = web.create_app(database).test_client()

        response = client.post("/compost/2/restore", data={"parent": "3"}, headers=HTMX)

        assert response.status_code == 422
        assert "branch 3 is done" in response.get_data(as_text=True)

    def test_restore_needs_htmx(self, database: pathlib.Path) -> None:
        _prune_branch(database, 2)
        client = web.create_app(database).test_client()

        response = client.post("/compost/2/restore", data={"parent": "3"})

        assert response.status_code == 403


class _FakeCode:
    """Stands in for ``shutil.which`` and ``subprocess.run`` in ``web``."""

    def __init__(
        self, monkeypatch: pytest.MonkeyPatch, *, path: str | None = "/bin/code"
    ) -> None:
        self.calls: list[list[str]] = []
        self.returncode = 0
        self.stderr = ""
        self._path = path
        monkeypatch.setattr(web.shutil, "which", self._which)
        monkeypatch.setattr(web.subprocess, "run", self._run)

    def _which(self, name: str) -> str | None:
        return self._path

    def _run(
        self, args: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        self.calls.append(args)
        return subprocess.CompletedProcess(args, self.returncode, "", self.stderr)


class TestMedia:
    def test_serves_image(self, database: pathlib.Path) -> None:
        media = database.parent / "media" / "a"
        media.mkdir(parents=True)
        (media / "my plan.png").write_bytes(b"\x89PNG")

        response = web.create_app(database).test_client().get("/media/a/my%20plan.png")

        assert response.status_code == 200
        assert response.mimetype == "image/png"
        assert response.data == b"\x89PNG"
        assert response.headers["Content-Security-Policy"] == "sandbox"
        assert response.headers["X-Content-Type-Options"] == "nosniff"

    @pytest.mark.parametrize(
        "name", ["../bonsai.db", "missing.png", "notes.txt", "link.png", "folder.png"]
    )
    def test_refuses(self, database: pathlib.Path, name: str) -> None:
        media = database.parent / "media"
        media.mkdir()
        (media / "notes.txt").write_text("x")
        (media / "folder.png").mkdir()
        outside = database.parent.parent / "outside.png"
        outside.write_bytes(b"x")
        (media / "link.png").symlink_to(outside)

        response = web.create_app(database).test_client().get(f"/media/{name}")

        assert response.status_code == 404


def _upload(
    database: pathlib.Path, name: str, data: bytes, headers: dict[str, str] = HTMX
) -> werkzeug.test.TestResponse:
    return (
        web.create_app(database)
        .test_client()
        .post(
            "/media",
            data={"file": (io.BytesIO(data), name)},
            headers=headers,
            content_type="multipart/form-data",
        )
    )


class TestUploadMedia:
    def test_saves_image(self, database: pathlib.Path) -> None:
        response = _upload(database, "My Plan.PNG", b"\x89PNG")

        digest = hashlib.sha256(b"\x89PNG").hexdigest()[:8]
        path = f".bonsai/media/My_Plan-{digest}.png"
        assert response.status_code == 200
        assert response.json == {"path": path}
        assert (database.parent.parent / path).read_bytes() == b"\x89PNG"

    def test_same_image_twice_one_file(self, database: pathlib.Path) -> None:
        first = _upload(database, "a.png", b"x").json
        second = _upload(database, "a.png", b"x").json

        assert first == second
        assert len(list((database.parent / "media").iterdir())) == 1

    def test_different_images_same_name(self, database: pathlib.Path) -> None:
        first = _upload(database, "a.png", b"x").json
        second = _upload(database, "a.png", b"y").json

        assert first != second

    @pytest.mark.parametrize("name", ["../../../x.png", ".hidden.png", "<>.png"])
    def test_cleans_name(self, database: pathlib.Path, name: str) -> None:
        response = _upload(database, name, b"x").get_data(as_text=True)

        assert re.fullmatch(
            r'\{"path":"\.bonsai/media/[A-Za-z0-9_.-]+-[0-9a-f]{8}\.png"\}\n', response
        )

    @pytest.mark.parametrize("name", ["notes.txt", "image", "evil.html"])
    def test_refuses_non_image(self, database: pathlib.Path, name: str) -> None:
        response = _upload(database, name, b"x")

        assert response.status_code == 422
        assert response.json == {
            "error": "Not an image: png, jpg, gif, webp, avif, svg"
        }
        assert not (database.parent / "media").exists()

    def test_refuses_too_large(self, database: pathlib.Path) -> None:
        response = _upload(database, "big.png", b"x" * (10 * 1024 * 1024 + 1))

        assert response.status_code == 422
        assert response.json == {"error": "Image larger than 10 MB"}

    def test_needs_htmx_header(self, database: pathlib.Path) -> None:
        response = _upload(database, "a.png", b"x", headers={})

        assert response.status_code == 403


class TestOpen:
    def test_opens_file(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = _FakeCode(monkeypatch)
        file = database.parent.parent / "docs" / "x.md"
        file.parent.mkdir()
        file.write_text("x")

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": "docs/x.md"}, headers=HTMX)
        )

        assert response.status_code == 204
        assert code.calls == [["/bin/code", str(file.resolve())]]

    @pytest.mark.parametrize("path", ["../outside.md", "link.md"])
    def test_refuses_path_outside_root(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch, path: str
    ) -> None:
        code = _FakeCode(monkeypatch)
        root = database.parent.parent
        outside = root.parent / "outside.md"
        outside.write_text("x")
        (root / "link.md").symlink_to(outside)

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": path}, headers=HTMX)
        )

        assert response.status_code == 422
        assert "File not found" in response.text
        assert code.calls == []

    @pytest.mark.parametrize("path", ["nope.md", "docs", ""])
    def test_refuses_missing_and_directory(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch, path: str
    ) -> None:
        code = _FakeCode(monkeypatch)
        (database.parent.parent / "docs").mkdir()

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": path}, headers=HTMX)
        )

        assert response.status_code == 422
        assert "File not found" in response.text
        assert code.calls == []

    def test_get_not_allowed(self, database: pathlib.Path) -> None:
        response = web.create_app(database).test_client().get("/open?path=x.md")

        assert response.status_code == 405

    def test_needs_htmx(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = _FakeCode(monkeypatch)

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": ".bonsai/bonsai.db"})
        )

        assert response.status_code == 403
        assert code.calls == []

    def test_code_missing(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _FakeCode(monkeypatch, path=None)

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": ".bonsai/bonsai.db"}, headers=HTMX)
        )

        assert response.status_code == 422
        assert "VS Code `code` command not found" in response.text

    def test_code_fails(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        code = _FakeCode(monkeypatch)
        code.returncode, code.stderr = 1, "boom"

        response = (
            web.create_app(database)
            .test_client()
            .post("/open", data={"path": ".bonsai/bonsai.db"}, headers=HTMX)
        )

        assert response.status_code == 422
        assert "boom" in response.text


def test_status_change_in_ui_keeps_claimed_span(database: pathlib.Path) -> None:
    engine = core.open_project(database.parent.parent)
    core.link_session(engine, 4, "s1")
    client = web.create_app(database).test_client()
    client.post("/branches/4/status", data={"status": "doing"}, headers=HTMX)
    core.start_turn(engine, "s1")

    client.post("/branches/4/status", data={"status": "todo"}, headers=HTMX)

    with sqlalchemy.orm.Session(engine) as session:
        open_spans = session.scalars(
            sqlalchemy.select(models.WorkSpan.branch_id).where(
                models.WorkSpan.ended_at.is_(None)
            )
        ).all()
    engine.dispose()
    assert open_spans == [4]


def _propose_rename(database: pathlib.Path) -> int:
    engine = db.open_database(database)
    proposals.draft_if_needed(
        engine, proposals.Step("edit_title", {"branch_id": 2, "title": "X"})
    )
    proposal_id = proposals.commit(engine)
    engine.dispose()
    return proposal_id


def _propose(database: pathlib.Path, *steps: tuple[str, dict[str, object]]) -> int:
    engine = db.open_database(database)
    for operation, arguments in steps:
        proposals.draft_if_needed(engine, proposals.Step(operation, arguments))
    proposal_id = proposals.commit(engine)
    engine.dispose()
    return proposal_id


def _proposal(database: pathlib.Path, proposal_id: int) -> models.Proposal:
    engine = db.open_database(database)
    with sqlalchemy.orm.Session(engine) as session:
        proposal = session.get(models.Proposal, proposal_id)
        assert proposal is not None
        session.expunge(proposal)
    engine.dispose()
    return proposal


class TestProposals:
    def test_panel_lists_pending(self, database: pathlib.Path) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.get("/proposals")

        assert response.status_code == 200
        assert 'A <span class="id">#2</span></span> to &#34;X&#34;' in response.text
        assert ">Accept<" in response.text

    def test_panel_empty(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/proposals")

        assert response.status_code == 200
        assert "Accept" not in response.text

    def test_tree_shows_preview_marks(self, database: pathlib.Path) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.get("/tree")

        assert 'class="branch-tree preview"' in response.text
        assert 'class="ref branch mark-changed"' in response.text
        assert ">X <" in response.text

    def test_tree_without_proposal_has_no_preview(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/tree")

        assert "preview" not in response.text
        assert "mark-" not in response.text

    def test_branch_panel_read_only_while_waiting(self, database: pathlib.Path) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        text = client.get("/branches/3").text

        assert 'aria-label="Title" disabled' in text
        assert 'aria-label="Goal" disabled' in text
        assert 'disabled popovertarget="status-menu"' in text
        assert 'disabled popovertarget="estimate-menu"' in text
        assert "add-child" not in text
        assert "edit-details" not in text
        assert "/prune" not in text
        assert "Proposed: how this branch looks after you accept." in text
        assert 'aria-label="New thread"' in text

    def test_new_branch_opens_from_preview(self, database: pathlib.Path) -> None:
        _propose(database, ("create_branch", {"parent_id": 2, "title": "Newcomer"}))
        client = web.create_app(database).test_client()

        tree = client.get("/tree").text
        text = client.get("/branches/5").text

        assert 'href="#branch-5"' in tree
        assert 'hx-get="/branches/5"' in tree
        assert 'value="Newcomer"' in text
        assert 'aria-label="Title" disabled' in text
        assert "Proposed: how this branch looks after you accept." in text
        assert 'aria-label="New thread"' not in text

    def test_panel_shows_proposed_title(self, database: pathlib.Path) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        text = client.get("/branches/2").text

        assert 'value="X"' in text

    def test_panel_children_include_new_branch(self, database: pathlib.Path) -> None:
        _propose(database, ("create_branch", {"parent_id": 2, "title": "Newcomer"}))
        client = web.create_app(database).test_client()

        text = client.get("/branches/2").text

        assert 'hx-get="/branches/5"' in text

    def test_panel_shows_pruned_branch(self, database: pathlib.Path) -> None:
        _propose(database, ("prune_branch", {"branch_id": 4}))
        client = web.create_app(database).test_client()

        response = client.get("/branches/4")

        assert response.status_code == 200
        assert "Proposed: how this branch looks after you accept." in response.text

    def test_reply_shows_proposed_branch(self, database: pathlib.Path) -> None:
        _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.post(
            "/branches/2/threads", data={"text": "why?"}, headers=HTMX
        )

        assert response.status_code == 200
        assert 'value="X"' in response.text
        assert "why?" in response.text

    def test_new_branch_missing_when_stale(self, database: pathlib.Path) -> None:
        _propose(database, ("create_branch", {"parent_id": 2, "title": "Newcomer"}))
        user = db.open_database(database, actor=models.Actor.USER)
        core.edit_title(user, 3, "Changed")
        user.dispose()
        client = web.create_app(database).test_client()

        assert client.get("/branches/5").status_code == 404

    def test_compost_branch_missing_while_waiting(self, database: pathlib.Path) -> None:
        user = db.open_database(database, actor=models.Actor.USER)
        with pytest.raises(core.PruneConfirmationNeededError) as needed:
            core.prune_branch(user, 3)
        core.prune_branch(user, 3, confirmed=needed.value.prune.token)
        user.dispose()
        _propose_rename(database)
        client = web.create_app(database).test_client()

        assert client.get("/branches/3").status_code == 404

    def test_new_branch_takes_no_threads(self, database: pathlib.Path) -> None:
        _propose(database, ("create_branch", {"parent_id": 2, "title": "Newcomer"}))
        client = web.create_app(database).test_client()

        response = client.post("/branches/5/threads", data={"text": "hi"}, headers=HTMX)

        assert response.status_code == 404

    def test_branch_panel_editable_without_proposal(
        self, database: pathlib.Path
    ) -> None:
        client = web.create_app(database).test_client()

        text = client.get("/branches/3").text

        assert "disabled" not in text
        assert "add-child" in text
        assert "Read-only" not in text

    def test_panel_shows_branches_like_the_tree(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)
        proposals.draft_if_needed(
            engine,
            proposals.Step("create_branch", {"parent_id": 2, "title": "Newcomer"}),
        )
        proposals.commit(engine)
        engine.dispose()
        client = web.create_app(database).test_client()

        text = client.get("/proposals").text

        assert 'Newcomer <span class="id">#5</span>' in text
        assert 'A <span class="id">#2</span>' in text
        assert 'class="square n-todo"' in text

    def test_panel_marks_each_change_with_a_glyph(self, database: pathlib.Path) -> None:
        engine = db.open_database(database)
        proposals.draft_if_needed(
            engine, proposals.Step("create_branch", {"parent_id": 2, "title": "N"})
        )
        proposals.draft_if_needed(
            engine, proposals.Step("edit_title", {"branch_id": 3, "title": "X"})
        )
        proposals.commit(engine)
        engine.dispose()
        client = web.create_app(database).test_client()

        text = client.get("/proposals").text

        assert (
            '<span class="change-glyph mark-new" role="img" aria-label="Add">+</span>'
            '<span class="ref' in text
        )
        assert (
            '<span class="change-glyph mark-changed" role="img" aria-label="Rename">'
            "✎</span><span" in text
        )
        assert ">Add" not in text
        assert ">Rename" not in text

    def test_index_has_panel(self, database: pathlib.Path) -> None:
        client = web.create_app(database).test_client()

        response = client.get("/")

        assert 'id="proposals"' in response.text

    def test_accept_route_applies(self, database: pathlib.Path) -> None:
        proposal_id = _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.post(f"/proposals/{proposal_id}/accept", headers=HTMX)

        assert response.status_code == 200
        assert _title(database, 2) == "X"
        assert _proposal(database, proposal_id).status is models.ProposalStatus.ACCEPTED

    def test_reject_route_stores_reason(self, database: pathlib.Path) -> None:
        proposal_id = _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.post(
            f"/proposals/{proposal_id}/reject", data={"reason": "no"}, headers=HTMX
        )

        assert response.status_code == 200
        proposal = _proposal(database, proposal_id)
        assert proposal.status is models.ProposalStatus.REJECTED
        assert proposal.reason == "no"

    def test_accept_without_htmx_header_forbidden(self, database: pathlib.Path) -> None:
        proposal_id = _propose_rename(database)
        client = web.create_app(database).test_client()

        response = client.post(f"/proposals/{proposal_id}/accept")

        assert response.status_code == 403
        assert _title(database, 2) == "A"

    def test_accept_not_pending_409(self, database: pathlib.Path) -> None:
        proposal_id = _propose_rename(database)
        client = web.create_app(database).test_client()
        client.post(f"/proposals/{proposal_id}/accept", headers=HTMX)

        response = client.post(f"/proposals/{proposal_id}/accept", headers=HTMX)

        assert response.status_code == 409

    def test_stale_accept_shows_message(self, database: pathlib.Path) -> None:
        proposal_id = _propose_rename(database)
        client = web.create_app(database).test_client()
        client.post("/branches/3/goal", data={"goal": "g"}, headers=HTMX)

        response = client.post(f"/proposals/{proposal_id}/accept", headers=HTMX)

        assert response.status_code == 409
        assert "tree changed" in response.text
        assert _title(database, 2) == "A"


def test_panel_lists_every_change(database: pathlib.Path) -> None:
    engine = db.open_database(database)
    proposals.draft_if_needed(
        engine, proposals.Step("edit_title", {"branch_id": 2, "title": "X"})
    )
    proposals.draft_if_needed(
        engine, proposals.Step("edit_goal", {"branch_id": 3, "goal": "g"})
    )
    proposals.commit(engine)
    engine.dispose()
    client = web.create_app(database).test_client()

    response = client.get("/proposals")

    assert (
        'aria-label="Rename">✎</span><span class="ref mark-changed">' in response.text
    )
    assert 'A <span class="id">#2</span></span> to &#34;X&#34;</li>' in response.text
    assert (
        'aria-label="Set">✎</span>goal of <span class="ref mark-changed">'
        in response.text
    )
    assert response.text.count(">Accept<") == 1


def test_every_operation_has_a_glyph() -> None:
    assert set(web.CHANGE_GLYPHS) == set(proposals.OPERATIONS)


class _FakeClaude:
    """Stands in for ``shutil.which`` and ``subprocess.run`` of ``claude`` and ``code``
    in ``web``."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        *,
        missing: str | None = None,
        returncode: int = 0,
        stderr: str = "",
        timeout: bool = False,
        code_returncode: int = 0,
        during: collections.abc.Callable[[], object] | None = None,
    ) -> None:
        self.calls: list[tuple[list[str], dict[str, object]]] = []
        self.opened: list[str] = []
        self._missing = missing
        self._returncode = returncode
        self._stderr = stderr
        self._timeout = timeout
        self._code_returncode = code_returncode
        self._during = during
        monkeypatch.setattr(web.shutil, "which", self._which)
        monkeypatch.setattr(web.subprocess, "run", self._run)

    def _which(self, name: str) -> str | None:
        return None if name == self._missing else f"/bin/{name}"

    def _run(
        self, args: list[str], **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        if args[0] == "/bin/code":
            assert args[1] == "--open-url"
            self.opened.append(args[2])
            return subprocess.CompletedProcess(
                args, self._code_returncode, "", "code broke\n"
            )
        self.calls.append((args, kwargs))
        if self._during is not None:
            self._during()
        if self._timeout:
            raise subprocess.TimeoutExpired(args, 60)
        return subprocess.CompletedProcess(args, self._returncode, "", self._stderr)

    @property
    def session_id(self) -> str:
        args = self.calls[0][0]
        return args[args.index("--session-id") + 1]


def _start_session(database: pathlib.Path) -> werkzeug.test.TestResponse:
    client = web.create_app(database).test_client()
    return client.post("/branches/2/session", headers=HTMX)


class TestSession:
    def test_happy_path(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        claude = _FakeClaude(monkeypatch)

        response = _start_session(database)

        args, kwargs = claude.calls[0]
        session_id = claude.session_id
        assert response.status_code == 204
        assert claude.opened == [
            f"vscode://anthropic.claude-code/open?session={session_id}&prompt=go"
        ]
        assert args == [
            "/bin/claude",
            "-p",
            "--session-id",
            session_id,
            (
                "You work on branch #2. Use no tools now. When the user writes next, "
                "start with /bonsai:start-branch 2. Reply only: Ready for #2."
            ),
        ]
        assert kwargs["timeout"] == 60
        assert kwargs["stdin"] == subprocess.DEVNULL
        env = typing.cast("dict[str, str]", kwargs["env"])
        assert env["CLAUDE_CODE_ENTRYPOINT"] == "claude-vscode"
        assert env["PATH"] == os.environ["PATH"]
        assert kwargs["cwd"] == database.parent.parent.resolve()
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).session_id == session_id

    def test_reopens_without_run(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        claude = _FakeClaude(monkeypatch)
        core.link_session(core.open_project(database.parent.parent), 2, "s1")

        response = _start_session(database)

        assert response.status_code == 204
        assert claude.opened == ["vscode://anthropic.claude-code/open?session=s1"]
        assert claude.calls == []

    def test_second_start_opens_existing(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        engine = core.open_project(database.parent.parent)
        claude = _FakeClaude(
            monkeypatch, during=lambda: core.link_session(engine, 2, "s9")
        )

        response = _start_session(database)

        assert response.status_code == 204
        assert claude.opened == ["vscode://anthropic.claude-code/open?session=s9"]
        assert core.get_branch(engine, 2).session_id == "s9"

    @pytest.mark.parametrize(
        ("fake", "message"),
        [
            pytest.param(
                {"missing": "claude"},
                "Claude Code `claude` command not found",
                id="missing",
            ),
            pytest.param(
                {"returncode": 1, "stderr": "not signed in\n"},
                "not signed in",
                id="fails",
            ),
            pytest.param({"returncode": 2}, "`claude` failed (2)", id="fails_silently"),
            pytest.param(
                {"timeout": True}, "`claude` did not answer in 60 s", id="timeout"
            ),
        ],
    )
    def test_error_links_nothing(
        self,
        database: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        fake: dict[str, typing.Any],
        message: str,
    ) -> None:
        _FakeClaude(monkeypatch, **fake)

        response = _start_session(database)

        assert response.status_code == 422
        assert html.escape(message, quote=False) in response.text
        engine = core.open_project(database.parent.parent)
        assert core.get_branch(engine, 2).session_id is None

    @pytest.mark.parametrize(
        ("fake", "message"),
        [
            pytest.param(
                {"missing": "code"}, "VS Code `code` command not found", id="missing"
            ),
            pytest.param({"code_returncode": 1}, "code broke", id="fails"),
        ],
    )
    def test_open_error_shown(
        self,
        database: pathlib.Path,
        monkeypatch: pytest.MonkeyPatch,
        fake: dict[str, typing.Any],
        message: str,
    ) -> None:
        _FakeClaude(monkeypatch, **fake)
        core.link_session(core.open_project(database.parent.parent), 2, "s1")

        response = _start_session(database)

        assert response.status_code == 422
        assert message in response.text

    def test_pruned_branch_not_found(
        self, database: pathlib.Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        claude = _FakeClaude(monkeypatch)
        _set(database, 2, pruned_at=datetime.datetime.now(datetime.UTC))

        response = _start_session(database)

        assert response.status_code == 404
        assert claude.calls == []


class TestSessionButton:
    BUTTON = 'hx-post="/branches/2/session"'

    def _panel(self, database: pathlib.Path) -> str:
        client = web.create_app(database).test_client()
        return client.get("/branches/2").get_data(as_text=True)

    def test_happy_path(self, database: pathlib.Path) -> None:
        assert self.BUTTON in self._panel(database)

    def test_hidden_on_done_without_session(self, database: pathlib.Path) -> None:
        _set(database, 2, status=models.Status.DONE)

        assert self.BUTTON not in self._panel(database)

    def test_shown_on_done_with_session(self, database: pathlib.Path) -> None:
        _set(database, 2, status=models.Status.DONE, session_id="s1")

        assert self.BUTTON in self._panel(database)

    def test_hidden_in_proposed_view(self, database: pathlib.Path) -> None:
        _propose_rename(database)

        assert self.BUTTON not in self._panel(database)

    def _read_only_panel(self, database: pathlib.Path) -> str:
        _propose(database, ("edit_title", {"branch_id": 4, "title": "X"}))
        _set(database, 4, pruned_at=datetime.datetime.now(datetime.UTC))
        client = web.create_app(database).test_client()
        panel = client.get("/branches/3").get_data(as_text=True)
        assert "Read-only while a proposal waits" in panel
        return panel

    def test_start_hidden_on_read_only_panel(self, database: pathlib.Path) -> None:
        panel = self._read_only_panel(database)

        assert 'hx-post="/branches/3/session"' not in panel

    def test_reopen_shown_on_read_only_panel(self, database: pathlib.Path) -> None:
        _set(database, 3, session_id="s1")

        panel = self._read_only_panel(database)

        assert 'hx-post="/branches/3/session"' in panel

    def test_hidden_on_other_branch_while_proposal_waits(
        self, database: pathlib.Path
    ) -> None:
        _set(database, 3, session_id="s1")
        _propose_rename(database)

        client = web.create_app(database).test_client()
        panel = client.get("/branches/3").get_data(as_text=True)

        assert 'hx-post="/branches/3/session"' not in panel
