import pathlib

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
