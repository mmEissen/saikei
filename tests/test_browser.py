import playwright.sync_api
from playwright.sync_api import expect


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

    expect(page.locator('[data-branch-id="4"]')).to_be_visible()
    assert errors == []
