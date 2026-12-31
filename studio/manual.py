"""Render the bundled Studio manual and its related guides in the workbench."""
from __future__ import annotations

import posixpath
import re
from html import escape
from pathlib import Path, PurePosixPath
from urllib.parse import quote, unquote, urlsplit, urlunsplit

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import HTMLResponse
from markdown_it import MarkdownIt
from markdown_it.token import Token

from . import APP_NAME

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


def _split_contents(tokens: list[Token]) -> tuple[list[Token], list[Token]]:
    """Extract the hand-written table of contents from the rendered manual."""
    for index in range(len(tokens) - 3):
        opening, heading, _, outline = tokens[index:index + 4]
        if (opening.type != "heading_open" or opening.tag != "h2" or heading.content != "目录"
                or outline.type != "ordered_list_open"):
            continue
        for end in range(index + 4, len(tokens)):
            if tokens[end].type == "ordered_list_close" and tokens[end].level == outline.level:
                return tokens[:index] + tokens[end + 1:], tokens[index + 3:end + 1]
    return tokens, []


def _parse_markdown(text: str, source: PurePosixPath) -> tuple[MarkdownIt, list[Token], str]:
    parser = MarkdownIt("commonmark", {"html": False}).enable("table")
    tokens = parser.parse(text)
    title = f"{APP_NAME} 技术手册"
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
    return parser, tokens, title


def _render_markdown(text: str, source: PurePosixPath, *, sidebar: bool = False) -> tuple[str, str, str]:
    parser, tokens, title = _parse_markdown(text, source)
    content, contents = _split_contents(tokens) if sidebar else (tokens, [])
    return (
        title,
        parser.renderer.render(content, parser.options, {}),
        parser.renderer.render(contents, parser.options, {}) if contents else "",
    )


def _search_form(value: str = "", *, css: str = "") -> str:
    return (
        f'<form class="manual-search {css}" role="search" method="get" action="/help/search">'
        '<input type="search" name="q" aria-label="搜索内置手册" placeholder="搜索手册" '
        f'maxlength="120" required value="{escape(value, quote=True)}">'
        '<button type="submit">搜索</button></form>'
    )


def _sections(tokens, title):
    heading, anchor, parts = title, "", []
    for index, token in enumerate(tokens):
        if token.type == "heading_open":
            if parts:
                yield heading, anchor, " ".join(parts)
            heading, anchor, parts = tokens[index + 1].content, token.attrGet("id") or "", []
        elif token.type == "inline" and (index == 0 or tokens[index - 1].type != "heading_open"):
            parts.append("".join(child.content for child in token.children or () if child.content))
        elif token.type in ("fence", "code_block"):
            parts.append(token.content)
    if parts:
        yield heading, anchor, " ".join(parts)


def _highlight(text, pattern):
    matches = list(pattern.finditer(text))
    if not matches:
        return escape(text)
    rendered, cursor = [], 0
    for match in matches:
        rendered.extend((escape(text[cursor:match.start()]), "<mark>" + escape(match[0]) + "</mark>"))
        cursor = match.end()
    rendered.append(escape(text[cursor:]))
    return "".join(rendered)


def _search_results(root, query):
    terms = list(dict.fromkeys(query.casefold().split()))
    if not terms:
        return []
    pattern = re.compile("|".join(re.escape(term) for term in sorted(terms, key=len, reverse=True)), re.I)
    results = []
    for page, file in _PAGES.items():
        try:
            _, tokens, title = _parse_markdown((root / file).read_text(encoding="utf-8"), PurePosixPath(file))
        except FileNotFoundError:
            continue
        if page == _MANUAL:
            tokens, _ = _split_contents(tokens)
        for heading, anchor, content in _sections(tokens, title):
            content = re.sub(r"\s+", " ", content).strip()
            searchable = f"{heading} {content}".casefold()
            if not all(term in searchable for term in terms):
                continue
            score = sum(5 if term in heading.casefold() else min(4, searchable.count(term)) for term in terms)
            match = pattern.search(content)
            start = max(0, match.start() - 36) if match else 0
            excerpt = ("…" if start else "") + content[start:start + 150]
            if start + 150 < len(content):
                excerpt += "…"
            url = f"/help/{page}" + (f"#{quote(anchor)}" if anchor else "")
            result = (
                f'<li><a href="{url}">{_highlight(heading, pattern)}</a>'
                f'<p class="manual-search-page">{escape(title)}</p><p>{_highlight(excerpt, pattern)}</p></li>'
            )
            results.append((score, result))
    results.sort(key=lambda item: item[0], reverse=True)
    return [result for _, result in results[:40]]


def _page_response(title, reader, style):
    return HTMLResponse(
        f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)}</title>
<style>{style}</style>
</head>
<body>{reader}</body>
</html>""",
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; img-src 'self' data:; "
                "frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
            )
        },
    )


def register_manual(app: FastAPI, root: Path) -> None:
    """Serve only explicitly bundled guides, without depending on user data."""
    @app.get("/help/search", response_class=HTMLResponse, include_in_schema=False)
    def search_manual(q: str = Query("", max_length=120)) -> HTMLResponse:
        query = q.strip()
        results = _search_results(root, query)
        if results:
            content = '<ol class="manual-search-results">' + "".join(results) + "</ol>"
        else:
            content = "<p>没有找到匹配章节。</p>" if query else "<p>输入台词、功能或接口名称。</p>"
        reader = (
            f'<main><nav class="manual-back"><a href="/help/{_MANUAL}">← 返回技术手册</a></nav>'
            f'<h1>搜索手册</h1>{_search_form(query)}{content}</main>'
        )
        return _page_response(f"搜索手册 · {APP_NAME}", reader, (root / "studio/ui/manual.css").read_text(encoding="utf-8"))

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

        title, content, contents = _render_markdown(text, PurePosixPath(source), sidebar=page == _MANUAL)
        back_link = (
            f'<nav class="manual-back"><a href="/help/{_MANUAL}">← 返回技术手册</a></nav>'
            if page != _MANUAL else ""
        )
        sidebar, inline_contents = "", ""
        if contents:
            sidebar = (
                '<aside class="manual-sidebar">'
                f'{_search_form(css="manual-sidebar-search")}<nav aria-label="章节目录">'
                f'<p class="manual-sidebar-title">目录</p>{contents}</nav></aside>'
            )
            inline_contents = (
                _search_form(css="manual-mobile-search")
                + '<details class="manual-inline-contents"><summary>目录</summary>'
                + f'<nav aria-label="章节目录">{contents}</nav></details>'
            )
        if not sidebar:
            inline_contents = _search_form()
        reader = (
            f'<main id="top">{back_link}{inline_contents}<article>{content}</article>'
            '<p class="back-to-top"><a href="#top">返回顶部</a></p></main>'
        )
        if sidebar:
            reader = f'<div class="manual-layout">{sidebar}{reader}</div>'
        return _page_response(title, reader, style)
