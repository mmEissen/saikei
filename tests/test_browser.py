import pathlib
import re
import time

import playwright.sync_api
from playwright.sync_api import expect

from saikei import core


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


def test_cmd_z_in_field_is_text_undo(
    page: playwright.sync_api.Page, live_url: str
) -> None:
    posts: list[str] = []
    page.on(
        "request",
        lambda request: posts.append(request.url) if request.method == "POST" else None,
    )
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
    deadline = time.monotonic() + 5
    while _goal(database, branch_id) != goal and time.monotonic() < deadline:
        time.sleep(0.05)
    assert _goal(database, branch_id) == goal


def _open_panel(page: playwright.sync_api.Page, branch_id: int) -> None:
    """Open a branch's panel and wait until htmx has wired up its fields."""
    page.locator(f'a.branch[data-branch-id="{branch_id}"]').click()
    expect(page.locator(".branch-panel")).to_have_attribute(
        "data-branch-id", str(branch_id)
    )
    expect(page.locator("#panel")).not_to_have_class(
        re.compile(r"htmx-(swapping|settling)")
    )


def test_goal_saves_after_5s_idle(
    page: playwright.sync_api.Page, live_url: str, database: pathlib.Path
) -> None:
    page.clock.install()
    page.goto(live_url)
    _open_panel(page, 4)
    page.locator(".branch-panel .goal-field").press_sequentially("why")

    page.clock.run_for(4000)
    page.wait_for_timeout(300)
    assert _goal(database, 4) == ""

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
