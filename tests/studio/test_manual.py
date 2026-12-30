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
        assert "<h1" in response.text and "IndexTTS Studio 技术手册</h1>" in response.text
        assert "<table>" in response.text
        assert '<code class="language-powershell">' in response.text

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


def test_manual_missing_files_and_unlisted_pages(tmp_path):
    app = FastAPI()
    register_manual(app, tmp_path)
    with TestClient(app) as client:
        response = client.get("/help/technical-manual")
        assert response.status_code == 404
        assert "未找到内置手册文件" in response.text
        assert client.get("/help/history.jsonl").status_code == 404
        assert client.get("/help/unknown").status_code == 404
