import pytest

from saikei import markdown


def test_renders_basic() -> None:
    html = markdown.render("# H\n\n- a")

    assert "<h1>H</h1>" in html
    assert "<li>a</li>" in html


def test_escapes_raw_html() -> None:
    html = markdown.render("<script>alert(1)</script>")

    assert "<script" not in html
    assert "&lt;script&gt;" in html


def test_repo_link_posts_to_open() -> None:
    html = markdown.render("[s](docs/x.md#L4)")

    assert (
        '<a href="docs/x.md" hx-post="/open"'
        ' hx-vals="{&quot;path&quot;: &quot;docs/x.md&quot;}" hx-target="#save-status">s</a>'
    ) in html


def test_repo_link_path_unquoted() -> None:
    html = markdown.render("[s](<docs/my file ü.md>)")

    assert "&quot;path&quot;: &quot;docs/my file \\u00fc.md&quot;" in html


def test_repo_link_drops_query() -> None:
    assert 'href="docs/x.md"' in markdown.render("[s](docs/x.md?plain=1)")


def test_web_link_new_tab() -> None:
    html = markdown.render("[g](https://example.com)")

    assert '<a href="https://example.com" target="_blank" rel="noopener">g</a>' in html
    assert "hx-post" not in html


@pytest.mark.parametrize("link", ["/etc/passwd", "#x", "ftp://x/y"])
def test_unsupported_links_plain(link: str) -> None:
    html = markdown.render(f"[a]({link}) b")

    assert "<a" not in html
    assert "<p>a b</p>" in html


@pytest.mark.parametrize("link", ["file:///x", "javascript:alert(1)"])
def test_blocked_links_stay_source_text(link: str) -> None:
    # markdown-it refuses these links outright and leaves the markdown source as text.
    html = markdown.render(f"[a]({link}) b")

    assert "<a" not in html
    assert f"<p>[a]({link}) b</p>" in html


def test_is_markup() -> None:
    assert hasattr(markdown.render("x"), "__html__")


def test_file_link_posts_to_open() -> None:
    html = markdown.file_link("docs/my_file.md")

    assert html == (
        '<a href="docs/my_file.md" hx-post="/open"'
        ' hx-vals="{&quot;path&quot;: &quot;docs/my_file.md&quot;}"'
        ' hx-target="#save-status">docs/my_file.md</a>'
    )


def test_file_link_escapes_markup() -> None:
    html = markdown.file_link("docs/*x*<b>.md")

    assert "<b>" not in html
    assert "<em>" not in html


def test_file_link_label() -> None:
    html = markdown.file_link("docs/a.md", "Plan")

    assert html.endswith(">Plan</a>")
    assert 'hx-vals="{&quot;path&quot;: &quot;docs/a.md&quot;}"' in html
    assert 'href="docs/a.md"' in html


def test_mermaid_fence_is_diagram() -> None:
    html = markdown.render("```mermaid\ngraph TD\n  A --> B\n```")

    assert html == '<pre class="mermaid">graph TD\n  A --&gt; B\n</pre>\n'


def test_mermaid_fence_escapes_html() -> None:
    html = markdown.render("```mermaid\ngraph TD\n  A[<img src=x>]\n```")

    assert "<img" not in html
    assert "&lt;img src=x&gt;" in html


def test_other_fence_is_code() -> None:
    html = markdown.render("```python\nx = 1\n```")

    assert html == '<pre><code class="language-python">x = 1\n</code></pre>\n'
