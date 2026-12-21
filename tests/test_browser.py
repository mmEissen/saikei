import base64
import datetime
import os
import pathlib
import re
import subprocess
import threading
import time

import playwright.sync_api
import pytest
import sqlalchemy
from conftest import wait_for
from playwright.sync_api import expect

from saikei import core, db, models, proposals, web


def test_page_shows_tree_without_errors(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    errors: list[str] = []
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on(
        "console",
        lambda message: (
            errors.append(message.text) if message.type == "error" else None
        ),
    )

    page.goto(live_url)

    expect(page.locator('a.branch[data-branch-id="4"]')).to_be_visible()
    assert errors == []


def test_status_menu_click_survives_catch_up_reload(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="4"]').click()
    # A change arrives while focus is in the panel, so leaving the panel reloads it.
    # Safari and Firefox move focus to the body on mousedown on a button; that reload
    # must not replace the panel and eat the click.
    page.locator(".branch-panel .goal-field").focus()
    engine = core.open_project(database.parent.parent)
    core.edit_title(engine, 3, "B changed")
    engine.dispose()
    expect(page.locator('a.branch[data-branch-id="3"]')).to_contain_text("B changed")

    page.locator(".branch-panel .status-trigger").click()
    expect(page.locator("#status-menu")).to_be_visible()
    page.get_by_role("menuitemradio", name="doing").click()

    expect(page.locator('a.branch[data-branch-id="4"]')).to_have_attribute(
        "data-status", "doing"
    )


def test_cmd_z_undoes_and_redoes(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    engine = core.open_project(database.parent.parent)
    core.edit_title(engine, 3, "B changed")
    engine.dispose()
    branch = page.locator('a.branch[data-branch-id="3"]')
    expect(branch).to_contain_text("B changed")

    page.locator("body").press("ControlOrMeta+z")

    expect(branch).not_to_contain_text("B changed")
    expect(page.locator("#history-status")).to_have_text("Undid: title #3 (agent)")

    page.locator("body").press("ControlOrMeta+Shift+z")

    expect(branch).to_contain_text("B changed")
    expect(page.locator("#history-status")).to_have_text("Redid: title #3 (agent)")


def _record_posts(page: playwright.sync_api.Page) -> list[str]:
    """URLs of the POST requests the page sends from now on."""
    posts: list[str] = []
    page.on(
        "request",
        lambda request: posts.append(request.url) if request.method == "POST" else None,
    )
    return posts


def test_cmd_z_in_field_is_text_undo(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    posts = _record_posts(page)
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="4"]').click()
    field = page.locator(".branch-panel .goal-field")
    field.click()

    field.press("ControlOrMeta+z")

    expect(page.locator("#history-status")).to_have_text("")
    assert not any(url.endswith(("/undo", "/redo")) for url in posts)


def _goal(database: pathlib.Path, branch_id: int) -> str:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).goal
    finally:
        engine.dispose()


def _wait_for_goal(database: pathlib.Path, branch_id: int, goal: str) -> None:
    assert wait_for(lambda: _goal(database, branch_id) == goal)


def _wait_for_panel_settled(page: playwright.sync_api.Page) -> None:
    """Wait until htmx has processed the new panel: its fields and live-reload listener.

    htmx wires up swapped-in content in its settle step, after the content is visible.
    """
    expect(page.locator("#panel")).not_to_have_class(
        re.compile(r"htmx-(swapping|settling)")
    )


def _open_panel(page: playwright.sync_api.Page, branch_id: int) -> None:
    """Open a branch's panel and wait until htmx has wired it up."""
    page.locator(f'a.branch[data-branch-id="{branch_id}"]').click()
    expect(page.locator(".branch-panel")).to_have_attribute(
        "data-branch-id", str(branch_id)
    )
    _wait_for_panel_settled(page)


def test_goal_saves_after_5s_idle(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    posts = _record_posts(page)
    page.clock.install()
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .goal-field").press_sequentially("why")

    page.clock.run_for(4000)
    assert not any(url.endswith("/goal") for url in posts)

    page.clock.run_for(1500)
    _wait_for_goal(database, 4, "why")


def test_title_saves_on_enter(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    field = page.locator(".branch-panel .title-field")
    field.fill("C2")

    field.press("Enter")

    expect(page.locator("#save-status")).to_have_text("Saved")
    engine = core.open_project(database.parent.parent)
    assert core.get_branch(engine, 4).title == "C2"
    engine.dispose()


def test_pagehide_saves_focused_field(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .goal-field").press_sequentially("bye")

    page.goto("about:blank")

    _wait_for_goal(database, 4, "bye")


def _box(
    page: playwright.sync_api.Page, selector: str
) -> playwright.sync_api.FloatRect:
    # A catch-up tree reload right after page load briefly detaches the branches.
    locator = page.locator(selector)
    deadline = time.monotonic() + 5
    while True:
        expect(locator).to_be_visible()
        box = locator.bounding_box()
        if box is not None:
            return box
        assert time.monotonic() < deadline, f"no bounding box for {selector}"


def _drag_to(
    page: playwright.sync_api.Page,
    branch_id: int,
    x: float,
    y: float,
    *,
    shift: bool = False,
) -> None:
    box = _box(page, f'a.branch[data-branch-id="{branch_id}"]')
    page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
    if shift:
        page.keyboard.down("Shift")
    page.mouse.down()
    page.mouse.move(x, y, steps=10)
    page.mouse.up()
    if shift:
        page.keyboard.up("Shift")


def _drag_onto(page: playwright.sync_api.Page, branch_id: int, target_id: int) -> None:
    box = _box(page, f'a.branch[data-branch-id="{target_id}"]')
    _drag_to(page, branch_id, box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)


def _parent_of(database: pathlib.Path, branch_id: int) -> int | None:
    engine = core.open_project(database.parent.parent)
    try:
        parent = core.get_branch(engine, branch_id).parent
        return None if parent is None else parent.id
    finally:
        engine.dispose()


def test_drag_onto_node_reparents(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)

    _drag_onto(page, 4, 3)

    expect(page.locator('a.branch[data-branch-id="4"]')).to_have_attribute(
        "data-parent-id", "3"
    )
    assert _parent_of(database, 4) == 3


def test_drag_onto_descendant_does_not_reparent(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    reparents: list[str] = []
    page.on(
        "request",
        lambda request: (
            reparents.append(request.url) if request.url.endswith("/parent") else None
        ),
    )

    _drag_onto(page, 2, 4)

    expect(page.locator("#move-status")).to_have_text(re.compile("Moved|placed"))
    assert reparents == []
    assert _parent_of(database, 2) == 1


def test_drag_onto_row_makes_new_row(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    a_box = _box(page, 'a.branch[data-branch-id="2"]')
    tree_box = _box(page, ".branch-tree")

    _drag_to(page, 3, tree_box["x"] + 2, a_box["y"] + a_box["height"] / 2 - 3)

    expect(page.locator("#move-status")).to_have_text(re.compile("Moved|placed"))
    expect(page.locator('a.branch[data-branch-id="3"]')).to_have_attribute(
        "data-row", "1"
    )
    expect(page.locator('a.branch[data-branch-id="2"]')).to_have_attribute(
        "data-row", "2"
    )
    assert _parent_of(database, 3) == 1


def test_doing_reparent_confirm_and_cancel(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    engine = core.open_project(database.parent.parent)
    core.set_status(engine, 4, models.Status.DOING)
    engine.dispose()
    page.goto(live_url)
    status = page.locator("#move-status")

    _drag_onto(page, 4, 3)
    expect(status.get_by_role("button", name="Cancel")).to_be_visible()
    status.get_by_role("button", name="Cancel").click()

    expect(status).to_be_empty()
    assert _parent_of(database, 4) == 2

    _drag_onto(page, 4, 3)
    status.get_by_role("button", name="Confirm").click()

    expect(page.locator('a.branch[data-branch-id="4"]')).to_have_attribute(
        "data-parent-id", "3"
    )
    assert _parent_of(database, 4) == 3


def _below_b(page: playwright.sync_api.Page) -> tuple[float, float]:
    """A point in the gap between B (3) and Root (1), left of the branches."""
    b_box = _box(page, 'a.branch[data-branch-id="3"]')
    root_box = _box(page, 'a.branch[data-branch-id="1"]')
    tree_box = _box(page, ".branch-tree")
    middle = b_box["y"] + b_box["height"] / 2 + root_box["y"] + root_box["height"] / 2
    return tree_box["x"] + 2, middle / 2


def _row(page: playwright.sync_api.Page, branch_id: int) -> int:
    return int(
        page.locator(f'a.branch[data-branch-id="{branch_id}"]').get_attribute(
            "data-row"
        )
        or ""
    )


def test_shift_drag_moves_subtree(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)

    _drag_to(page, 2, *_below_b(page), shift=True)

    expect(page.locator('a.branch[data-branch-id="2"]')).to_have_attribute(
        "data-row", "2"
    )
    assert (_row(page, 3), _row(page, 4), _row(page, 2)) == (0, 1, 2)


def test_drag_without_shift_leaves_children(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)

    _drag_to(page, 2, *_below_b(page))

    expect(page.locator('a.branch[data-branch-id="2"]')).to_have_attribute(
        "data-row", "2"
    )
    assert (_row(page, 4), _row(page, 3)) == (0, 1)


def test_shift_released_before_drop(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    bodies: list[str] = []
    page.on(
        "request",
        lambda request: (
            bodies.append(request.post_data or "")
            if request.url.endswith("/move")
            else None
        ),
    )
    x, y = _below_b(page)
    box = _box(page, 'a.branch[data-branch-id="2"]')
    page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
    page.keyboard.down("Shift")
    page.mouse.down()
    page.mouse.move(x, y, steps=10)
    page.keyboard.up("Shift")
    page.mouse.move(x, y + 1)
    page.mouse.up()

    expect(page.locator("#move-status")).to_have_text(re.compile("Moved"))
    assert len(bodies) == 1
    assert "with_children" not in bodies[0]


def test_shift_drag_slides_children(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    child = page.locator('a.branch[data-branch-id="4"]')
    x, y = _below_b(page)
    box = _box(page, 'a.branch[data-branch-id="2"]')
    page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(x, y, steps=10)

    assert child.evaluate("e => e.style.transform") == ""
    page.keyboard.down("Shift")
    assert child.evaluate("e => e.style.transform") != ""
    page.keyboard.up("Shift")
    assert child.evaluate("e => e.style.transform") == ""

    page.keyboard.press("Escape")
    page.mouse.up()


def _prune(database: pathlib.Path, branch_id: int) -> None:
    engine = core.open_project(database.parent.parent)
    try:
        prune = core.Prune(branch_id, ())
        try:
            core.prune_branch(engine, branch_id)
        except core.PruneConfirmationNeededError as error:
            prune = error.prune
        core.prune_branch(engine, branch_id, confirmed=prune.token)
    finally:
        engine.dispose()


def _open_compost(page: playwright.sync_api.Page) -> playwright.sync_api.Locator:
    page.locator("#compost-button").click()
    compost = page.locator("#panel .compost-panel")
    expect(compost).to_be_visible()
    _wait_for_panel_settled(page)
    return compost


def _drag_from_compost(
    page: playwright.sync_api.Page, branch_id: int, x: float, y: float
) -> None:
    box = _box(page, f'.compost-branch[data-branch-id="{branch_id}"]')
    page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(x, y, steps=10)
    page.mouse.up()


def _centre(page: playwright.sync_api.Page, branch_id: int) -> tuple[float, float]:
    box = _box(page, f'a.branch[data-branch-id="{branch_id}"]')
    return box["x"] + box["width"] / 2, box["y"] + box["height"] / 2


def test_compost_opens_and_closes(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _prune(database, 2)
    page.goto(f"{live_url}/#compost")
    compost = page.locator("#panel .compost-panel")
    expect(compost).to_be_visible()
    compost.locator("[data-close-panel]").click()
    expect(page.locator("#panel")).to_be_empty()

    _open_compost(page)
    expect(page).to_have_url(re.compile("#compost$"))
    page.keyboard.press("Escape")
    expect(page.locator("#panel")).to_be_empty()


def test_compost_follows_tree_changes(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _prune(database, 2)
    page.goto(live_url)
    compost = _open_compost(page)

    _prune(database, 3)

    expect(compost.locator('.compost-branch[data-branch-id="3"]')).to_be_visible()
    expect(page.locator("#panel .compost-panel")).to_be_visible()


def test_drag_from_compost_restores(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _prune(database, 2)
    page.goto(live_url)
    compost = _open_compost(page)

    _drag_from_compost(page, 2, *_centre(page, 3))

    expect(page.locator("#move-status")).to_have_text("Restored")
    expect(page.locator('a.branch[data-branch-id="2"]')).to_have_attribute(
        "data-parent-id", "3"
    )
    expect(page.locator('a.branch[data-branch-id="4"]')).to_be_visible()
    expect(compost.locator(".compost-branch")).to_have_count(0)


def test_drag_sub_branch_from_compost(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _prune(database, 2)
    page.goto(live_url)
    compost = _open_compost(page)

    _drag_from_compost(page, 4, *_centre(page, 3))

    expect(page.locator('a.branch[data-branch-id="4"]')).to_have_attribute(
        "data-parent-id", "3"
    )
    expect(compost.locator('.compost-branch[data-branch-id="2"]')).to_be_visible()
    expect(compost.locator('.compost-branch[data-branch-id="4"]')).to_have_count(0)


def test_compost_drag_cancels(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    posts = _record_posts(page)
    _prune(database, 2)
    page.goto(live_url)
    _open_compost(page)
    status_bar = _box(page, ".status-bar")

    # Released outside the tree.
    _drag_from_compost(page, 2, status_bar["x"] + 4, status_bar["y"] + 4)
    # Escape mid-drag, then released over a branch.
    box = _box(page, '.compost-branch[data-branch-id="2"]')
    page.mouse.move(box["x"] + 4, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(*_centre(page, 3), steps=10)
    page.keyboard.press("Escape")
    page.mouse.up()

    assert not any(url.endswith("/restore") for url in posts)
    expect(page.locator('a.branch[data-branch-id="2"]')).to_have_count(0)
    expect(page.locator("#panel .compost-panel")).to_be_visible()
    assert _parent_of(database, 2) == 1


def test_move_status_clears(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.clock.install()
    page.goto(live_url)

    _drag_onto(page, 4, 3)

    expect(page.locator("#move-status")).not_to_be_empty()
    page.clock.run_for(4000)
    expect(page.locator("#move-status")).to_be_empty()


def test_compost_entries_sit_close(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _prune(database, 2)
    _prune(database, 3)
    page.goto(f"{live_url}/#compost")

    newer = _box(page, '.compost-branch[data-branch-id="3"]')
    older = _box(page, '.compost-branch[data-branch-id="4"]')

    # B (one branch) on top, then A's tree with C above A: B's label to C's is one gap.
    assert 0 < older["y"] - newer["y"] <= 34


def _details(database: pathlib.Path, branch_id: int) -> str:
    engine = core.open_project(database.parent.parent)
    try:
        return core.get_branch(engine, branch_id).details
    finally:
        engine.dispose()


def _set_details(database: pathlib.Path, branch_id: int, details: str) -> None:
    engine = core.open_project(database.parent.parent)
    try:
        core.edit_details(engine, branch_id, details)
    finally:
        engine.dispose()


def test_edit_details(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    field = page.locator(".branch-panel .details-field")
    expect(field).to_be_hidden()

    page.locator(".branch-panel .edit-details").click()
    expect(field).to_be_focused()
    field.press_sequentially("**hi**")
    field.press("Tab")

    assert wait_for(lambda: _details(database, 4) == "**hi**")
    expect(page.locator(".branch-panel .details-view strong")).to_have_text("hi")
    expect(page.locator(".branch-panel .details-field")).to_be_hidden()


def test_details_blur_without_change_renders(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_details(database, 4, "*x*")
    page.goto(live_url)
    _open_panel(page, 4)

    page.locator(".branch-panel .edit-details").click()
    expect(page.locator(".branch-panel .details-field")).to_be_focused()
    page.keyboard.press("Escape")

    expect(page.locator(".branch-panel .details-view em")).to_be_visible()
    expect(page.locator(".branch-panel .details-field")).to_be_hidden()


def test_details_mermaid_draws_diagram(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_details(database, 4, "```mermaid\ngraph TD\n  Alpha --> Beta\n```")
    page.goto(live_url)
    _open_panel(page, 4)

    diagram = page.locator(".branch-panel .details-view pre.mermaid svg")
    expect(diagram).to_be_visible()
    expect(diagram.locator(".nodeLabel")).to_have_text(["Alpha", "Beta"])


def test_select_details_text_stays_rendered(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_details(database, 4, "some words")
    page.goto(live_url)
    _open_panel(page, 4)

    page.locator(".branch-panel .details-view p").click(click_count=3)

    expect(page.locator(".branch-panel .details-field")).to_be_hidden()
    assert page.evaluate("getSelection().toString()").strip() == "some words"


def test_details_repo_link_posts_open(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_details(database, 4, "[s](docs/x.md)")
    page.goto(live_url)
    _open_panel(page, 4)

    with page.expect_request(lambda r: r.method == "POST" and r.url.endswith("/open")):
        page.locator(".branch-panel .details-view a").click()

    expect(page.locator(".branch-panel")).to_have_attribute("data-branch-id", "4")
    expect(page.locator("#save-status")).to_contain_text("File not found")


def test_click_out_of_details_lands(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    # Leaving the field saves and re-renders the details; the element pressed to leave it
    # must still be there when the mouse comes up.
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .edit-details").click()
    page.locator(".branch-panel .details-field").press_sequentially("x")
    parent = page.locator(".branch-panel a.ref").first.bounding_box()
    assert parent is not None

    page.mouse.move(parent["x"] + 5, parent["y"] + parent["height"] / 2)
    with page.expect_response(
        lambda r: r.request.method == "GET" and "/branches/4" in r.url
    ):
        page.mouse.down()
    _wait_for_panel_settled(page)
    page.mouse.up()

    expect(page.locator(".branch-panel")).to_have_attribute("data-branch-id", "2")


def test_details_stay_in_edit_when_window_loses_focus(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .edit-details").click()
    field = page.locator(".branch-panel .details-field")
    expect(field).to_be_focused()

    posts = _record_posts(page)

    # The window goes to the background: focus leaves the field, the page has no focus.
    page.evaluate(
        "() => { const own = document.hasFocus; document.hasFocus = () => false;"
        " document.activeElement.blur(); document.hasFocus = own; }"
    )
    expect(field).to_be_visible()
    field.focus()
    page.keyboard.press("Escape")

    expect(page.locator(".branch-panel .details-field")).to_be_hidden()
    assert [url for url in posts if url.endswith("/details")] == [
        f"{live_url}/branches/4/details"
    ]


def test_details_saved_on_reload(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .edit-details").click()
    page.locator(".branch-panel .details-field").press_sequentially("x")

    page.reload()

    assert wait_for(lambda: _details(database, 4) == "x")


def _start_thread(database: pathlib.Path, branch_id: int, text: str) -> int:
    engine = core.open_project(database.parent.parent)
    try:
        return core.start_thread(engine, branch_id, text)
    finally:
        engine.dispose()


def test_comment_keys(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _open_panel(page, 4)
    field = page.get_by_label("New thread")

    field.press_sequentially("   ")
    field.press("Enter")
    field.fill("line 1")
    field.press("Shift+Enter")
    field.press_sequentially("line 2")
    expect(page.locator(".branch-panel .thread")).to_have_count(0)
    field.press("Enter")

    expect(page.locator(".branch-panel .thread")).to_have_count(1)
    [thread] = core.get_branch(core.open_project(database.parent.parent), 4).threads
    assert [c.text for c in thread.comments] == ["line 1\nline 2"]


def test_reply_goes_to_its_thread(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    first = _start_thread(database, 4, "one")
    second = _start_thread(database, 4, "two")
    page.goto(live_url)
    _open_panel(page, 4)

    page.get_by_label(f"Reply to thread #{first}").fill("answer")
    page.get_by_label(f"Reply to thread #{first}").press("Enter")

    thread = page.locator(f'.branch-panel .thread[data-thread-id="{first}"]')
    expect(thread).to_contain_text("answer")
    other = page.locator(f'.branch-panel .thread[data-thread-id="{second}"]')
    expect(other).not_to_contain_text("answer")


def test_comment_draft_survives_live_reload(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    thread_id = _start_thread(database, 4, "Q?")
    page.goto(live_url)
    _open_panel(page, 4)
    page.get_by_label(f"Reply to thread #{thread_id}").fill("half an answer")
    page.locator(
        ".branch-panel h3"
    ).first.click()  # focus leaves the field, stays in panel
    page.locator("main, body").first.click(
        position={"x": 5, "y": 5}
    )  # leaves the panel

    engine = core.open_project(database.parent.parent)
    core.reply(engine, thread_id, "agent follow-up")
    engine.dispose()

    expect(page.locator(".branch-panel")).to_contain_text("agent follow-up")
    expect(page.get_by_label(f"Reply to thread #{thread_id}")).to_have_value(
        "half an answer"
    )


def test_comment_draft_survives_sending_in_other_thread(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    first = _start_thread(database, 4, "one")
    second = _start_thread(database, 4, "two")
    page.goto(live_url)
    _open_panel(page, 4)
    page.get_by_label(f"Reply to thread #{first}").fill("draft")

    page.get_by_label(f"Reply to thread #{second}").fill("sent")
    page.get_by_label(f"Reply to thread #{second}").press("Enter")

    expect(page.locator(f'.thread[data-thread-id="{second}"]')).to_contain_text("sent")
    expect(page.get_by_label(f"Reply to thread #{first}")).to_have_value("draft")
    expect(page.get_by_label(f"Reply to thread #{second}")).to_have_value("")


def _set_awaiting(database: pathlib.Path, thread_id: int, pid: int | None) -> None:
    engine = core.open_project(database.parent.parent)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Thread)
            .where(models.Thread.id == thread_id)
            .values(awaiting_pid=pid)
        )
    engine.dispose()


def test_tree_dot_follows_await(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    thread_id = _start_thread(database, 4, "Q?")
    page.goto(live_url)
    dot = page.locator('.branch[data-branch-id="4"] .awaiting-dot')
    expect(dot).to_have_count(0)

    _set_awaiting(database, thread_id, os.getpid())
    expect(dot).to_have_count(1)

    _set_awaiting(database, thread_id, None)
    expect(dot).to_have_count(0)


def test_estimate_slot_same_width_set_or_not(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    engine = core.open_project(database.parent.parent)
    core.edit_estimate(engine, 4, models.Size.XL)
    engine.dispose()

    page.goto(live_url)

    pie = page.locator('a.branch[data-branch-id="4"] .estimate')
    dash = page.locator('a.branch[data-branch-id="3"] .estimate')
    expect(pie.locator(".pie")).to_have_attribute("style", "--fill: 100%")
    expect(dash).to_have_text("–")
    expect(pie).to_have_attribute("title", "XL · ≫1 week")
    pie_box, dash_box = pie.bounding_box(), dash.bounding_box()
    assert pie_box is not None and dash_box is not None
    assert pie_box["width"] == dash_box["width"] == 12


def test_estimate_menu_click_survives_catch_up_reload(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="4"]').click()
    # Same trap as the status menu: a pending catch-up reload must not eat the click.
    page.locator(".branch-panel .goal-field").focus()
    engine = core.open_project(database.parent.parent)
    core.edit_title(engine, 3, "B changed")
    engine.dispose()
    expect(page.locator('a.branch[data-branch-id="3"]')).to_contain_text("B changed")

    page.locator(".branch-panel .estimate-trigger").click()
    expect(page.locator("#estimate-menu")).to_be_visible()
    expect(page.get_by_role("menuitemradio", name="– none")).to_be_focused()
    page.keyboard.press("ArrowUp")
    expect(page.get_by_role("menuitemradio", name="XL ≫1 week")).to_be_focused()
    page.get_by_role("menuitemradio", name="M ~1 day").click()

    expect(
        page.locator('a.branch[data-branch-id="4"] .estimate .pie')
    ).to_have_attribute("style", "--fill: 50%")


def test_estimate_pies_same_size(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    # Pie glyphs come from different fallback fonts at different sizes: draw them instead.
    engine = core.open_project(database.parent.parent)
    core.edit_estimate(engine, 3, models.Size.XS)
    core.edit_estimate(engine, 4, models.Size.XL)
    engine.dispose()
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="4"]').click()
    page.locator(".branch-panel .estimate-trigger").click()
    expect(page.locator("#estimate-menu")).to_be_visible()

    menu_pies = page.locator("#estimate-menu .pie")
    expect(menu_pies).to_have_count(5)
    label_pies = page.locator(
        'a.branch[data-branch-id="3"] .pie, a.branch[data-branch-id="4"] .pie'
    )
    expect(label_pies).to_have_count(2)
    for pies in (menu_pies, label_pies):
        assert all(text == "" for text in pies.all_inner_texts())
        sizes = {
            (box["width"], box["height"])
            for box in (pie.bounding_box() for pie in pies.all())
            if box is not None
        }
        assert len(sizes) == 1
        ((width, height),) = sizes
        assert width == height > 0


def test_panel_shows_worked(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    engine = core.open_project(database.parent.parent)
    started = datetime.datetime(2026, 1, 1, 12, 0)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.insert(models.WorkSpan).values(
                branch_id=2,
                session_id="s",
                confirmed=True,
                started_at=started,
                ended_at=started + datetime.timedelta(minutes=45),
                output_tokens=12_345,
                cost=1.5,
            )
        )
    engine.dispose()
    page.goto(live_url)

    page.locator('a.branch[data-branch-id="2"]').click()
    worked = page.locator(".branch-panel .worked")
    time = worked.locator(".time")
    expect(time).to_have_text("45m")
    expect(time).to_have_attribute("title", "Agent time, including sub-branches")
    expect(time.locator("svg.clock")).to_have_count(1)
    tokens = worked.locator(".tokens")
    expect(tokens).to_have_text("12k")
    expect(tokens).to_have_attribute("title", "Output tokens, including sub-branches")
    expect(tokens.locator("svg.coins")).to_have_count(1)
    time_box, tokens_box = time.bounding_box(), tokens.bounding_box()
    assert time_box is not None and tokens_box is not None
    assert tokens_box["x"] > time_box["x"] + time_box["width"]
    cost = worked.locator(".cost")
    expect(cost).to_have_text("$1.50")
    expect(cost).to_have_attribute(
        "title", "API-equivalent cost, including sub-branches"
    )
    cost_box = cost.bounding_box()
    assert cost_box is not None
    assert cost_box["x"] > tokens_box["x"] + tokens_box["width"]
    title_box = page.locator(".branch-panel .title-field").bounding_box()
    worked_box = worked.bounding_box()
    assert title_box is not None and worked_box is not None
    assert worked_box["y"] >= title_box["y"] + title_box["height"]
    page.locator('a.branch[data-branch-id="3"]').click()
    expect(page.locator('.branch-panel[data-branch-id="3"]')).to_be_visible()
    expect(page.locator(".branch-panel .worked")).to_have_count(0)


@pytest.mark.parametrize("details", ["", "line\n\n" * 200])
def test_panel_footer_at_bottom_edge(
    page: playwright.sync_api.Page,
    live_url: str,
    database: pathlib.Path,
    details: str,
) -> None:
    # prune is always in reach: short branch or long, the footer sits on the panel's edge
    engine = core.open_project(database.parent.parent)
    core.edit_details(engine, 2, details)
    engine.dispose()
    page.goto(live_url)

    _open_panel(page, 2)

    panel = page.locator("#panel").bounding_box()
    footer = page.locator(".branch-panel .panel-footer").bounding_box()
    assert panel is not None and footer is not None
    assert footer["y"] + footer["height"] == pytest.approx(
        panel["y"] + panel["height"] - 1,
        abs=1,  # inside the 1px border
    )
    expect(page.locator(".branch-panel .prune")).to_be_in_viewport()


class _Waiting:
    """The agent's side of a proposal: draft the changes, commit, then wait for the
    answer in a thread."""

    def __init__(
        self, database: pathlib.Path, *steps: tuple[str, dict[str, object]]
    ) -> None:
        self.engine = db.open_database(database)
        for operation, arguments in steps:
            proposals.draft_if_needed(self.engine, proposals.Step(operation, arguments))
        self.proposal_id = proposals.commit(self.engine)
        self.answers: list[models.Proposal] = []
        self.thread = threading.Thread(
            target=lambda: self.answers.append(
                proposals.await_proposal(
                    self.engine, self.proposal_id, poll_seconds=0.05
                )
            ),
            daemon=True,
        )
        self.thread.start()

    def answer(self) -> models.Proposal:
        self.thread.join(timeout=5)
        self.engine.dispose()
        (answer,) = self.answers
        return answer


def test_proposal_accept(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_title", {"branch_id": 2, "title": "X"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    expect(proposal).to_contain_text('✎–A #2 to "X"')

    proposal.get_by_role("button", name="Accept").click()

    expect(proposal).to_have_count(0)
    expect(page.locator("#tree")).to_contain_text("X")
    assert waiting.answer().status is models.ProposalStatus.ACCEPTED


def test_preview_new_branch_opens_panel(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(
        database, ("create_branch", {"parent_id": 2, "title": "Newcomer"})
    )
    newcomer = page.locator(".branch-tree.preview .branch", has_text="Newcomer")

    newcomer.click()

    panel = page.locator(".branch-panel")
    expect(panel.get_by_role("textbox", name="Title")).to_have_value("Newcomer")
    expect(panel).to_contain_text("Proposed: how this branch looks after you accept.")
    page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}").get_by_role(
        "button", name="Accept"
    ).click()
    assert waiting.answer().status is models.ProposalStatus.ACCEPTED


def test_proposal_reject_with_reason(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("prune_branch", {"branch_id": 3}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")

    proposal.get_by_role("textbox", name="Reason").fill("no")
    proposal.get_by_role("button", name="Reject").click()

    expect(proposal).to_have_count(0)
    answer = waiting.answer()
    assert answer.status is models.ProposalStatus.REJECTED
    assert answer.reason == "no"


def test_proposal_reject_on_enter(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")

    proposal.get_by_role("textbox", name="Reason").fill("later")
    proposal.get_by_role("textbox", name="Reason").press("Enter")

    expect(proposal).to_have_count(0)
    answer = waiting.answer()
    assert answer.status is models.ProposalStatus.REJECTED
    assert answer.reason == "later"


def test_proposal_reason_survives_other_commits(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    reason = proposal.get_by_role("textbox", name="Reason")
    reason.fill("half typ")

    engine = db.open_database(database)
    core.edit_title(engine, 3, "Renamed meanwhile")
    engine.dispose()

    expect(page.locator("#tree")).to_contain_text("Renamed meanwhile")
    expect(reason).to_have_value("half typ")
    reason.press("Enter")
    assert waiting.answer().reason == "half typ"


def test_two_change_proposal_accept(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(
        database,
        ("edit_title", {"branch_id": 2, "title": "X"}),
        ("edit_goal", {"branch_id": 3, "goal": "g"}),
    )
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    proposal.get_by_text("2 changes").click()
    expect(proposal.get_by_role("listitem")).to_have_text(
        ['✎–A #2 to "X"', "✎goal of –B #3: g"]
    )

    proposal.get_by_role("button", name="Accept").click()

    expect(proposal).to_have_count(0)
    expect(page.locator("#tree")).to_contain_text("X")
    assert waiting.answer().status is models.ProposalStatus.ACCEPTED


def test_proposal_preview_marks(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(
        database,
        ("create_branch", {"parent_id": 2, "title": "N"}),
        ("edit_title", {"branch_id": 3, "title": "X"}),
    )
    preview = page.get_by_role("group", name="Branch tree after the proposal")
    expect(preview.locator('a.branch[data-branch-id="5"]')).to_contain_text("(new)")
    expect(preview.locator('a.branch[data-branch-id="3"]')).to_contain_text("(changed)")
    page.get_by_text("2 changes").click()
    expect(page.locator(".proposal-legend")).to_contain_text("New")

    page.get_by_role("button", name="Accept").click()

    expect(page.get_by_role("group", name="Branch tree", exact=True)).to_be_visible()
    expect(page.locator('[class*="mark-"]')).to_have_count(0)
    waiting.answer()


def test_proposal_collapsed_by_default(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_title", {"branch_id": 2, "title": "X"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")

    expect(proposal.get_by_text("1 change", exact=True)).to_be_visible()
    expect(proposal.get_by_role("listitem")).to_be_hidden()
    expect(proposal.get_by_role("button", name="Accept")).to_be_visible()
    expect(proposal.get_by_role("textbox", name="Reason")).to_be_visible()
    expect(proposal.get_by_role("button", name="Reject")).to_be_visible()

    proposal.get_by_text("1 change", exact=True).click()

    expect(proposal.get_by_role("listitem")).to_have_text(['✎–A #2 to "X"'])
    proposal.get_by_role("button", name="Accept").click()
    assert waiting.answer().status is models.ProposalStatus.ACCEPTED


def test_open_proposal_stays_open_on_reload(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    proposal.get_by_text("1 change", exact=True).click()
    proposal.evaluate("form => form.setAttribute('data-before-reload', '')")

    engine = db.open_database(database)
    core.edit_title(engine, 3, "Renamed meanwhile")
    engine.dispose()

    expect(page.locator("#proposals [data-before-reload]")).to_have_count(0)
    expect(proposal.get_by_role("listitem")).to_be_visible()
    proposal.get_by_role("button", name="Reject").click()
    assert waiting.answer().status is models.ProposalStatus.REJECTED


def test_proposal_preview_no_drag(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_title", {"branch_id": 2, "title": "X"}))
    expect(page.locator(".branch-tree.preview")).to_be_visible()

    _drag_to(page, 2, *_below_b(page), shift=True)

    expect(
        page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    ).to_be_visible()
    assert (_row(page, 4), _row(page, 2)) == (0, 1)
    page.get_by_role("button", name="Reject").click()
    waiting.answer()


def test_proposal_reason_survives_refresh_in_flight(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    reason = proposal.get_by_role("textbox", name="Reason")
    expect(reason).to_be_visible()
    held: list[playwright.sync_api.Route] = []
    page.route("**/proposals", lambda route: held.append(route))

    with page.expect_request("**/proposals"):
        engine = db.open_database(database)
        core.edit_title(engine, 3, "Renamed meanwhile")
        engine.dispose()
    reason.fill("typed while loading")
    page.evaluate(
        """() => { window.panelLoaded = new Promise((done) =>
            document.body.addEventListener("htmx:afterRequest", (event) => {
                if (event.detail.elt.id === "proposals") done();
            })); }"""
    )
    held[0].continue_()
    page.evaluate("() => window.panelLoaded")

    expect(reason).to_have_value("typed while loading")
    reason.press("Enter")
    assert waiting.answer().reason == "typed while loading"


def test_proposal_reject_on_enter_right_after_swap(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    page.evaluate("() => { htmx.config.defaultSettleDelay = 3000; }")
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")

    proposal.get_by_role("textbox", name="Reason").fill("soon")
    proposal.get_by_role("textbox", name="Reason").press("Enter")

    assert waiting.answer().reason == "soon"


def test_cmd_z_skipped_while_proposal_waits(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    posts = _record_posts(page)
    page.goto(live_url)
    engine = core.open_project(database.parent.parent)
    core.edit_title(engine, 3, "B changed")
    engine.dispose()
    waiting = _Waiting(database, ("edit_goal", {"branch_id": 2, "goal": "g"}))
    expect(
        page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    ).to_be_visible()

    page.locator("body").press("ControlOrMeta+z")

    assert not any(url.endswith(("/undo", "/redo")) for url in posts)
    page.get_by_role("button", name="Accept").click()
    assert waiting.answer().status is models.ProposalStatus.ACCEPTED
    engine = core.open_project(database.parent.parent)
    assert core.get_branch(engine, 3).title == "B changed"
    engine.dispose()


def test_proposal_summaries_use_full_width(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    waiting = _Waiting(
        database,
        ("create_branch", {"parent_id": 2, "title": "A rather long new branch title"}),
        ("edit_title", {"branch_id": 3, "title": "Another fairly long title here"}),
    )
    proposal = page.get_by_role("form", name=f"Proposal #{waiting.proposal_id}")
    proposal.get_by_text("2 changes").click()

    form = _box(page, ".proposal")
    summaries = _box(page, ".proposal-summaries")
    assert summaries["width"] > 0.8 * form["width"]
    assert summaries["height"] < 3 * 20

    page.get_by_role("button", name="Reject").click()
    waiting.answer()


def _panel_width(page: playwright.sync_api.Page) -> float:
    return _box(page, "#panel")["width"]


def _drag_resizer(page: playwright.sync_api.Page, dx: float) -> None:
    handle = _box(page, ".panel-resizer")
    x = handle["x"] + handle["width"] / 2
    y = handle["y"] + handle["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + dx, y, steps=5)
    page.mouse.up()


def test_panel_resize_by_drag(page: playwright.sync_api.Page, live_url: str) -> None:
    page.set_viewport_size({"width": 1200, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)
    before = _panel_width(page)

    _drag_resizer(page, -100)

    assert abs(_panel_width(page) - (before + 100)) <= 2


def test_panel_width_persists(page: playwright.sync_api.Page, live_url: str) -> None:
    page.set_viewport_size({"width": 1200, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)
    _drag_resizer(page, -100)
    width = _panel_width(page)

    page.reload()
    _open_panel(page, 2)

    assert abs(_panel_width(page) - width) <= 1


def test_panel_resize_keyboard_and_reset(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.set_viewport_size({"width": 1200, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)
    before = _panel_width(page)
    handle = page.locator(".panel-resizer")

    handle.focus()
    page.keyboard.press("ArrowLeft")
    page.keyboard.press("ArrowLeft")

    assert abs(_panel_width(page) - (before + 32)) <= 1
    handle.dblclick()
    assert abs(_panel_width(page) - 360) <= 1


def test_panel_width_clamped(page: playwright.sync_api.Page, live_url: str) -> None:
    page.set_viewport_size({"width": 1200, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)

    _drag_resizer(page, 600)
    assert abs(_panel_width(page) - 280) <= 1

    _drag_resizer(page, -2000)
    assert abs(_panel_width(page) - (1200 - 48)) <= 2


def test_panel_beside_tree_on_narrow_window(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.set_viewport_size({"width": 700, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)

    canvas = _box(page, ".canvas")
    assert _box(page, "#panel")["x"] >= canvas["x"] + canvas["width"]


def test_page_borders(page: playwright.sync_api.Page, live_url: str) -> None:
    page.set_viewport_size({"width": 1200, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)

    expect(page.locator("h1")).to_have_count(0)
    canvas = _box(page, ".canvas")
    assert canvas["x"] == 8
    assert canvas["y"] == 8
    version = _box(page, ".status-bar .version")
    assert abs(version["x"] + version["width"] - (1200 - 8)) <= 1
    handle = _box(page, ".panel-resizer")
    panel = _box(page, "#panel")
    assert handle["x"] == canvas["x"] + canvas["width"]
    assert panel["x"] == handle["x"] + handle["width"]
    assert handle["width"] == 8


def test_panel_resizer_hidden_when_closed(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)

    expect(page.locator(".panel-resizer")).to_be_hidden()


def test_panel_stays_in_window_with_wide_tree(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    engine = core.open_project(database.parent.parent)
    core.edit_title(engine, 4, "A very long branch title " * 8)
    engine.dispose()
    page.set_viewport_size({"width": 900, "height": 700})
    page.goto(live_url)
    _open_panel(page, 2)

    _drag_resizer(page, -2000)

    panel = _box(page, "#panel")
    assert panel["x"] + panel["width"] <= 900
    assert page.evaluate("document.documentElement.scrollWidth") <= 900


def _set_branch(database: pathlib.Path, branch_id: int, **values: object) -> None:
    engine = core.open_project(database.parent.parent)
    with engine.begin() as connection:
        connection.execute(
            sqlalchemy.update(models.Branch)
            .where(models.Branch.id == branch_id)
            .values(**values)
        )
    engine.dispose()


def _add_under_root(database: pathlib.Path, *titles: str) -> None:
    engine = core.open_project(database.parent.parent)
    for title in titles:
        core.create_branch(engine, 1, title)
    engine.dispose()


def _multi_selected(page: playwright.sync_api.Page) -> list[int]:
    return sorted(
        int(element.get_attribute("data-branch-id") or "")
        for element in page.locator(".branch-tree .branch.multi-selected").all()
    )


def _cmd_click(page: playwright.sync_api.Page, branch_id: int) -> None:
    page.locator(f'a.branch[data-branch-id="{branch_id}"]').click(
        modifiers=["ControlOrMeta"]
    )


def _expect_multi_selected(page: playwright.sync_api.Page, ids: list[int]) -> None:
    assert wait_for(lambda: _multi_selected(page) == ids), _multi_selected(page)


def test_cmd_click_selects_without_panel(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)

    _cmd_click(page, 2)
    _cmd_click(page, 3)

    _expect_multi_selected(page, [2, 3])
    expect(page.locator("#panel")).to_be_empty()
    _cmd_click(page, 2)
    _expect_multi_selected(page, [3])


def test_shift_click_selects_sibling_range(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _add_under_root(database, "D", "E")
    for branch_id, rank in ((4, 0), (6, 1), (5, 2), (2, 3), (3, 4), (1, 5)):
        _set_branch(database, branch_id, rank=rank)
    _set_branch(database, 5, status=models.Status.DONE)
    page.goto(live_url)

    page.locator('a.branch[data-branch-id="3"]').click()
    page.locator('a.branch[data-branch-id="6"]').click(modifiers=["Shift"])

    _expect_multi_selected(page, [2, 3, 6])


def test_shift_click_non_sibling_adds_one(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)

    page.locator('a.branch[data-branch-id="3"]').click()
    page.locator('a.branch[data-branch-id="4"]').click(modifiers=["Shift"])

    _expect_multi_selected(page, [3, 4])


def test_plain_click_clears_selection(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    _cmd_click(page, 2)
    _cmd_click(page, 3)
    _expect_multi_selected(page, [2, 3])

    page.locator('a.branch[data-branch-id="4"]').click()

    _expect_multi_selected(page, [])
    expect(page.locator("#panel > [data-branch-id]")).to_have_attribute(
        "data-branch-id", "4"
    )


def test_escape_clears_selection(page: playwright.sync_api.Page, live_url: str) -> None:
    page.goto(live_url)
    _cmd_click(page, 2)
    _expect_multi_selected(page, [2])

    page.keyboard.press("Escape")

    _expect_multi_selected(page, [])


def test_trunk_and_done_not_selectable(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_branch(database, 3, status=models.Status.DONE)
    page.goto(live_url)

    _cmd_click(page, 1)
    _cmd_click(page, 3)
    _cmd_click(page, 2)

    _expect_multi_selected(page, [2])


def test_selection_survives_tree_refresh(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    _cmd_click(page, 2)
    _cmd_click(page, 3)
    _expect_multi_selected(page, [2, 3])

    engine = core.open_project(database.parent.parent)
    with pytest.raises(core.PruneConfirmationNeededError) as needed:
        core.prune_branch(engine, 3)
    core.prune_branch(engine, 3, confirmed=needed.value.prune.token)
    engine.dispose()

    expect(page.locator('a.branch[data-branch-id="3"]')).to_have_count(0)
    _expect_multi_selected(page, [2])


def test_drag_selection_reprioritises(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _add_under_root(database, "D")
    for branch_id, rank in ((5, 0), (4, 1), (2, 2), (3, 3), (1, 4)):
        _set_branch(database, branch_id, rank=rank)
    page.goto(live_url)
    _cmd_click(page, 2)
    _cmd_click(page, 3)
    d_box = _box(page, 'a.branch[data-branch-id="5"]')
    tree_box = _box(page, ".branch-tree")

    _drag_to(page, 2, tree_box["x"] + 2, d_box["y"] + d_box["height"] / 2 - 7)

    expect(page.locator('a.branch[data-branch-id="5"]')).to_have_attribute(
        "data-row", "3"
    )
    assert (_row(page, 4), _row(page, 2), _row(page, 3)) == (0, 1, 2)


def test_drag_selection_reparents(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _add_under_root(database, "D")
    page.goto(live_url)
    _cmd_click(page, 2)
    _cmd_click(page, 3)

    _drag_onto(page, 2, 5)

    expect(page.locator('a.branch[data-branch-id="3"]')).to_have_attribute(
        "data-parent-id", "5"
    )
    assert (_parent_of(database, 2), _parent_of(database, 3)) == (5, 5)


def test_drag_unselected_moves_only_it(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    bodies: list[str] = []
    page.on(
        "request",
        lambda request: (
            bodies.append(request.post_data or "")
            if request.url.endswith("/parent")
            else None
        ),
    )
    _cmd_click(page, 2)
    _cmd_click(page, 3)

    _drag_onto(page, 4, 3)

    expect(page.locator('a.branch[data-branch-id="4"]')).to_have_attribute(
        "data-parent-id", "3"
    )
    assert len(bodies) == 1
    assert "selected" not in bodies[0]


def test_open_session_button(
    page: playwright.sync_api.Page,
    live_url: str,
    database: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []

    def which(name: str) -> str:
        return f"/bin/{name}"

    def run(args: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if args[0] == "/bin/code":
            opened.append(args[2])
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(web.shutil, "which", which)
    monkeypatch.setattr(web.uuid, "uuid4", lambda: "s1")
    monkeypatch.setattr(web.subprocess, "run", run)
    page.goto(live_url)
    _open_panel(page, 2)

    page.get_by_role("button", name="Start session").click()

    assert wait_for(lambda: bool(opened))
    assert opened == ["vscode://anthropic.claude-code/open?session=s1&prompt=go"]
    expect(page.locator(".branch-panel .session-button .idle")).to_be_visible()
    expect(page.locator(".branch-panel .session-button .busy")).to_be_hidden()


def _attach(database: pathlib.Path, branch_id: int, document: str, path: str) -> None:
    engine = core.open_project(database.parent.parent)
    try:
        core.attach_document(engine, branch_id, document, path)
    finally:
        engine.dispose()


def test_design_row_approve(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _attach(database, 4, "design", "d.md")
    page.goto(live_url)
    _open_panel(page, 4)
    expect(page.locator('a.branch[data-branch-id="4"] .awaiting-dot')).to_have_count(1)

    page.get_by_role("button", name="Approve design").click()

    expect(page.get_by_role("img", name="Design approved")).to_be_visible()
    expect(page.locator('a.branch[data-branch-id="4"] .awaiting-dot')).to_have_count(0)


def test_plan_row_build_with_subagents(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _attach(database, 4, "plan", "p.md")
    page.goto(live_url)
    _open_panel(page, 4)

    page.get_by_role("button", name="Approve, build with subagents").click()

    expect(
        page.get_by_role("button", name="Approved, build with subagents")
    ).to_have_attribute("aria-pressed", "true")


def test_owned_toggle_shows_badge(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()

    expect(page.get_by_role("switch", name="Owned")).to_have_attribute(
        "aria-checked", "false"
    )
    page.get_by_role("switch", name="Owned").click()

    expect(page.get_by_role("switch", name="Owned")).to_have_attribute(
        "aria-checked", "true"
    )
    expect(
        page.locator('a.branch[data-branch-id="2"] .square .square-agent')
    ).to_have_count(1)
    expect(page.locator("a.branch .square-agent")).to_have_count(1)


def test_keyboard_focus_visible_on_new_buttons(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _attach(database, 4, "plan", "p.md")
    page.goto(live_url)
    _open_panel(page, 4)

    for target in (
        page.get_by_role("switch", name="Owned"),
        page.get_by_role("button", name="Approve, build inline"),
    ):
        target.focus()
        page.keyboard.press("Shift+Tab")
        page.keyboard.press("Tab")
        expect(target).to_be_focused()
        assert target.evaluate("e => getComputedStyle(e).outlineStyle") == "solid"


def test_done_children_toggle_stays_open_across_panels(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_branch(database, 3, status=models.Status.DONE)
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="1"]').click()
    done = page.locator(".branch-panel .done-children")
    expect(done.locator('a[href="#branch-3"]')).to_be_hidden()

    done.locator("summary").click()
    expect(done.locator('a[href="#branch-3"]')).to_be_visible()
    page.locator('a.branch[data-branch-id="2"]').click()
    expect(page.locator(".branch-panel .title-field")).to_have_value("A")
    page.locator('a.branch[data-branch-id="1"]').click()

    expect(
        page.locator(".branch-panel .done-children a[href='#branch-3']")
    ).to_be_visible()


_PIXEL_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


def test_media_image_in_details_loads(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    media = database.parent / "media"
    media.mkdir()
    (media / "pixel.png").write_bytes(_PIXEL_PNG)
    _set_branch(database, 2, details="![pixel](.bonsai/media/pixel.png)")
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()

    image = page.locator(".branch-panel .details-view img")
    expect(image).to_have_attribute("src", "/media/pixel.png")
    expect(image).to_have_js_property("naturalWidth", 1)


def test_click_image_enlarges_in_dialog(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    media = database.parent / "media"
    media.mkdir()
    (media / "pixel.png").write_bytes(_PIXEL_PNG)
    _set_branch(database, 2, details="![pixel](.bonsai/media/pixel.png)")
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()

    page.locator(".branch-panel .details-view img").click()

    lightbox = page.locator("dialog.lightbox")
    expect(lightbox).to_be_visible()
    expect(lightbox.locator('img[src="/media/pixel.png"]')).to_be_visible()
    page.keyboard.press("Escape")
    expect(lightbox).to_be_hidden()


def test_click_diagram_enlarges_in_dialog(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    _set_branch(database, 2, details="```mermaid\ngraph TD\n  A --> B\n```")
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()

    page.locator(".branch-panel .details-view pre.mermaid svg").click()

    lightbox = page.locator("dialog.lightbox")
    expect(lightbox.locator("svg .node")).to_have_count(2)
    lightbox.click()
    expect(lightbox).to_be_hidden()


_DROP_IMAGE = """([field, kind, bytes]) => {
    const transfer = new DataTransfer();
    transfer.items.add(new File([new Uint8Array(bytes)], "pixel.png", { type: "image/png" }));
    const event = kind === "drop"
        ? new DragEvent("drop", { dataTransfer: transfer, bubbles: true, cancelable: true })
        : new ClipboardEvent("paste", { clipboardData: transfer, bubbles: true, cancelable: true });
    document.querySelector(field).dispatchEvent(event);
}"""


def test_drop_image_on_details_uploads_and_inserts(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()
    page.locator(".branch-panel .edit-details").click()
    field = page.locator(".branch-panel .details-field")
    expect(field).to_be_visible()

    page.evaluate(
        _DROP_IMAGE, [".branch-panel .details-field", "drop", list(_PIXEL_PNG)]
    )

    expect(field).to_have_value(
        re.compile(r"^!\[pixel\]\(\.bonsai/media/pixel-[0-9a-f]{8}\.png\)\n$")
    )
    page.locator(".branch-panel .goal-field").focus()
    image = page.locator(".branch-panel .details-view img")
    expect(image).to_have_js_property("naturalWidth", 1)


def test_paste_image_in_new_thread_inserts(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    page.goto(live_url)
    page.locator('a.branch[data-branch-id="2"]').click()
    field = page.get_by_label("New thread")
    field.fill("look: ")

    page.evaluate(
        _DROP_IMAGE,
        ['.branch-panel [aria-label="New thread"]', "paste", list(_PIXEL_PNG)],
    )

    expect(field).to_have_value(
        re.compile(r"^look: !\[pixel\]\(\.bonsai/media/pixel-[0-9a-f]{8}\.png\)\n$")
    )
