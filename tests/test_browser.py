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
