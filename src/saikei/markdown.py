"""Markdown for branch details, rendered for the web UI.

Raw HTML in the text is escaped. Links to repo files (relative paths) become htmx posts to
``/open``, which opens the file in the editor (errors go to the panel's status line); web
links open in a new tab; any other link is shown as its text only. Images under
``.bonsai/media/`` load from the ``/media/`` route; web images load as they are; any other
image is shown as its alt text. A ``mermaid`` code fence becomes ``<pre class="mermaid">``,
which the page draws as a diagram.
"""

import json
import posixpath
import re
import urllib.parse

import markdown_it
import markdown_it.common.utils
import markdown_it.renderer
import markdown_it.rules_core
import markdown_it.token
import markdown_it.utils
import markupsafe

from saikei import db

_WEB_SCHEMES = frozenset({"http", "https", "mailto"})
_IMAGE_SCHEMES = frozenset({"http", "https", "data"})


def render(text: str) -> markupsafe.Markup:
    """``text`` as HTML (see the module docstring for links)."""
    return markupsafe.Markup(_md.render(text))


def file_link(path: str, label: str | None = None) -> markupsafe.Markup:
    """A link to the repo file ``path``, labelled with ``label`` (default: the path), that
    opens it like a repo link in the details."""
    text = re.sub(r"([\\`*_\[\]<>&!#~|])", r"\\\1", path if label is None else label)
    return markupsafe.Markup(_md.renderInline(f"[{text}]({urllib.parse.quote(path)})"))


def _rewrite_links(state: markdown_it.rules_core.StateCore) -> None:
    for block in state.tokens:
        dropping = False  # links do not nest: a link_close ends the last link_open
        for token in block.children or ():
            if token.type == "link_close":
                token.meta["drop"] = dropping
            elif token.type == "link_open":
                dropping = not _rewrite_link(token)
                token.meta["drop"] = dropping
            elif token.type == "image":
                token.meta["drop"] = not _rewrite_image(token)


def _rewrite_link(token: markdown_it.token.Token) -> bool:
    """Set the attributes of a ``link_open`` token; False if the link is not shown."""
    link = urllib.parse.urlsplit(str(token.attrGet("href") or ""))
    if link.scheme in _WEB_SCHEMES:
        token.attrSet("target", "_blank")
        token.attrSet("rel", "noopener")
        return True
    if not link.scheme and link.path and not link.path.startswith("/"):
        token.attrSet("href", link.path)
        token.attrSet("hx-post", "/open")
        # markdown-it percent-encodes the href; the file name is the decoded path.
        path = urllib.parse.unquote(link.path)
        token.attrSet("hx-vals", json.dumps({"path": path}))
        token.attrSet("hx-target", "#save-status")
        return True
    return False


def _rewrite_image(token: markdown_it.token.Token) -> bool:
    """Set the ``src`` of an ``image`` token; False if the image is not shown."""
    source = urllib.parse.urlsplit(str(token.attrGet("src") or ""))
    if source.scheme in _IMAGE_SCHEMES:
        return True
    if source.scheme or source.netloc:
        return False
    path = posixpath.normpath(urllib.parse.unquote(source.path))
    name = path.removeprefix(db.MEDIA_PATH.as_posix() + "/")
    if name == path:
        return False
    token.attrSet("src", "/media/" + urllib.parse.quote(name))
    return True


def _image(
    self: markdown_it.renderer.RendererHTML,
    tokens: list[markdown_it.token.Token],
    idx: int,
    options: markdown_it.utils.OptionsDict,
    env: dict[str, object],
) -> str:
    token = tokens[idx]
    if token.meta.get("drop"):
        alt = self.renderInlineAsText(token.children or [], options, env)
        return markdown_it.common.utils.escapeHtml(alt)
    return self.image(tokens, idx, options, env)


def _link_tag(
    self: markdown_it.renderer.RendererHTML,
    tokens: list[markdown_it.token.Token],
    idx: int,
    options: markdown_it.utils.OptionsDict,
    env: dict[str, object],
) -> str:
    return (
        ""
        if tokens[idx].meta.get("drop")
        else self.renderToken(tokens, idx, options, env)
    )


def _fence(
    self: markdown_it.renderer.RendererHTML,
    tokens: list[markdown_it.token.Token],
    idx: int,
    options: markdown_it.utils.OptionsDict,
    env: dict[str, object],
) -> str:
    token = tokens[idx]
    if token.info.strip() == "mermaid":
        return f'<pre class="mermaid">{markdown_it.common.utils.escapeHtml(token.content)}</pre>\n'
    return self.fence(tokens, idx, options, env)


_md = markdown_it.MarkdownIt("commonmark", {"html": False})
_md.core.ruler.push("rewrite_links", _rewrite_links)
_md.add_render_rule("link_open", _link_tag)
_md.add_render_rule("link_close", _link_tag)
_md.add_render_rule("fence", _fence)
_md.add_render_rule("image", _image)
