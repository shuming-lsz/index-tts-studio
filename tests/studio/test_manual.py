import re
from pathlib import Path
from urllib.parse import unquote

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.manual import register_manual

ROOT = Path(__file__).resolve().parents[2]


def test_manual_renders_chapters_and_bundled_guides():
    app = FastAPI()
    register_manual(app, ROOT)
    with TestClient(app) as client:
        response = client.get("/help/technical-manual")
        assert response.status_code == 200
        assert "<h1" in response.text and "声笺技术手册</h1>" in response.text
        assert "<table>" in response.text
        assert '<code class="language-powershell">' in response.text

        sidebar = response.text.split('<aside class="manual-sidebar">', 1)[1].split("</aside>", 1)[0]
        inline = response.text.split('<details class="manual-inline-contents">', 1)[1].split("</details>", 1)[0]
        article = response.text.split("<article>", 1)[1].split("</article>", 1)[0]
        assert '<summary>目录</summary>' in inline
        assert 'id="目录"' not in article
        chapters = re.findall(r'<h2 id="([0-9][^"]*)"', article)
        assert len(chapters) == 12
        assert [unquote(fragment) for fragment in re.findall(r'href="#([^"]+)"', sidebar)] == chapters
        assert [unquote(fragment) for fragment in re.findall(r'href="#([^"]+)"', inline)] == chapters

        headings = set(re.findall(r'<h[1-4] id="([^"]+)"', response.text))
        fragments = {unquote(fragment) for fragment in re.findall(r'href="#([^"]+)"', response.text)}
        assert len(fragments) >= 13
        assert fragments <= headings | {"top"}

        related = set(re.findall(r'href="(/help/[^"#]+)"', response.text))
        assert {"/help/getting-started", "/help/api", "/help/quality"} <= related
        for path in related:
            guide = client.get(path)
            assert guide.status_code == 200, path
            assert 'href="/help/technical-manual"' in guide.text
            assert '<aside class="manual-sidebar">' not in guide.text


def test_manual_missing_files_and_unlisted_pages(tmp_path):
    app = FastAPI()
    register_manual(app, tmp_path)
    with TestClient(app) as client:
        response = client.get("/help/technical-manual")
        assert response.status_code == 404
        assert "未找到内置手册文件" in response.text
        assert client.get("/help/history.jsonl").status_code == 404
        assert client.get("/help/unknown").status_code == 404



def test_manual_search_highlights_text_and_returns_working_anchors():
    app = FastAPI()
    register_manual(app, ROOT)
    with TestClient(app) as client:
        for query in ("续跑", "/api/v1/jobs"):
            response = client.get("/help/search", params={"q": query})
            assert response.status_code == 200
            assert "<mark>" + query + "</mark>" in response.text
            match = re.search(r'class="manual-search-results"><li><a href="([^"#]+)#([^"]+)"', response.text)
            assert match
            result = client.get(match[1])
            assert f'id="{unquote(match[2])}"' in result.text
        response = client.get("/help/search", params={"q": '<b onload="x">不匹配</b>'})
        assert "<b onload" not in response.text
        assert "没有找到匹配章节" in response.text
