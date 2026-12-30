"""Render the bundled Studio manual and its related guides in the workbench."""
from __future__ import annotations

import posixpath
import re
from html import escape
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from markdown_it import MarkdownIt

_MANUAL = "technical-manual"
_PAGES = {
    _MANUAL: "docs/studio/技术手册.md",
    "getting-started": "docs/studio/使用说明.md",
    "api": "docs/studio/接口文档.md",
    "release": "docs/studio/CURRENT.md",
    "portable": "docs/studio/0.1.5便携版说明.md",
    "voice-license": "docs/studio/LICENSE_AND_VOICE_NOTES.md",
    "development": "docs/studio/DEVELOPMENT.md",
    "quality": "evals/quality/README.md",
}
_PAGE_ROUTES = {path: f"/help/{page}" for page, path in _PAGES.items()}
_SOURCE_URL = "https://github.com/shuming-lsz/index-tts-studio/blob/studio/"


def _link_destination(href: str, source: PurePosixPath) -> str:
    link = urlsplit(href)
    if link.scheme or link.netloc or not link.path or link.path.startswith("/"):
        return href
    path = posixpath.normpath(posixpath.join(str(source.parent), unquote(link.path)))
    dest = _PAGE_ROUTES.get(path) or _SOURCE_URL + quote(path)
    target = urlsplit(dest)
    return urlunsplit((target.scheme, target.netloc, target.path, link.query, link.fragment))


def _render_markdown(text: str, source: PurePosixPath) -> tuple[str, str]:
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = parser.parse(text)
    title = "IndexTTS Studio 技术手册"
    heading_ids = set()
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            heading = tokens[index + 1].content
            if token.tag == "h1":
                title = heading
            base = re.sub(r"[^\w -]", "", heading.lower()).replace(" ", "-")
            anchor = base
            suffix = 1
            while anchor in heading_ids:
                anchor = f"{base}-{suffix}"
                suffix += 1
            heading_ids.add(anchor)
            token.attrSet("id", anchor)
        for child in token.children or ():
            if child.type == "link_open":
                dest = _link_destination(child.attrGet("href") or "", source)
                child.attrSet("href", dest)
                if urlsplit(dest).netloc:
                    child.attrSet("target", "_blank")
                    child.attrSet("rel", "noopener noreferrer")
    return title, parser.renderer.render(tokens, parser.options, {})


def register_manual(app: FastAPI, root: Path) -> None:
    """Serve only explicitly bundled guides, without depending on user data."""
    @app.get("/help/{page}", response_class=HTMLResponse, include_in_schema=False)
    def read_manual(page: str) -> HTMLResponse:
        source = _PAGES.get(page)
        if source is None:
            raise HTTPException(status_code=404, detail="未找到该手册页面。")
        try:
            text = (root / source).read_text(encoding="utf-8")
            style = (root / "studio/ui/manual.css").read_text(encoding="utf-8")
        except FileNotFoundError:
            return HTMLResponse(
                '<meta charset="utf-8"><p>未找到内置手册文件，请检查安装是否完整。</p>',
                status_code=404,
            )

        title, content = _render_markdown(text, PurePosixPath(source))
        back_link = (
            f'<nav><a href="/help/{_MANUAL}">← 返回技术手册</a></nav>'
            if page != _MANUAL else ""
        )
        return HTMLResponse(
            f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{style}</style>
</head>
<body><main id="top">{back_link}
<article>{content}</article>
<p class="back-to-top"><a href="#top">返回顶部</a></p>
</main></body></html>""",
            headers={
                "Content-Security-Policy": (
                    "default-src 'none'; style-src 'unsafe-inline'; "
                    "img-src 'self' data:; frame-ancestors 'self'; base-uri 'none'"
                )
            },
        )
