import hashlib
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio import models
from studio.engines import KOKORO, QWEN, QWEN_DESIGN, VOXCPM, runtime_path
from studio.generation import capture, restore
from studio.model_ui import register_model_ui
from studio.model_transfer import _CHUNK_BYTES

ROOT = Path(__file__).resolve().parents[2]
REVISION = "aaa11111" + "0" * 32
NEW_REVISION = "bbb22222" + "0" * 32


def model_fixture(tmp_path):
    for path in (tmp_path / "root", tmp_path / "data"):
        path.mkdir()
    manager = models.ModelManager(tmp_path / "root", tmp_path / "data")
    return manager


def test_selection_persists_and_preserves_independent_legacy_models(tmp_path):
    manager = model_fixture(tmp_path)
    for version, dirname in (("2", "checkpoints_2"), ("2.5", "checkpoints")):
        path = manager.root / dirname
        path.mkdir()
        for name in models.REPOS[version][1]:
            (path / name).write_bytes(b"local")
    assert manager.startup(None, None).version == "2.5"
    manager.select("2", "bundled")
    restarted = models.ModelManager(manager.root, manager.state_file.parent)
    assert restarted.startup(None, None).path == manager.root / "checkpoints_2"
    assert restarted.startup("2.5", None).path == manager.root / "checkpoints"
    assert restarted.startup("2.5", "other").path == Path("other")


@pytest.mark.parametrize("version", ["2", QWEN_DESIGN])
def test_download_retries_without_exposing_partial_weights(tmp_path, monkeypatch, version):
    manager = model_fixture(tmp_path)
    monkeypatch.setattr(models, "_AUX", {})
    repo, required = models.REPOS[version]
    if version == QWEN_DESIGN:
        qwen_runtime = runtime_path(manager.store, QWEN)
        (qwen_runtime / "site" / "onnxruntime").mkdir(parents=True)
        (qwen_runtime / "ready").touch()
    files = {name: models.RemoteFile(4, hashlib.sha256(b"data").hexdigest()) for name in required}
    monkeypatch.setattr(manager, "_latest", lambda version: (REVISION, files, "https://example.com"))
    monkeypatch.setattr(manager, "_configure_windows_trust", lambda: None)
    done = threading.Event()
    original_progress = manager._progress

    def progress(version, **changes):
        original_progress(version, **changes)
        if changes.get("busy") is False:
            done.set()

    monkeypatch.setattr(manager, "_progress", progress)
    failed = False
    downloaded = []

    def download(repository, name, *, revision, stage, report, **kwargs):
        nonlocal failed
        assert repository == repo
        downloaded.append((revision, name))
        if len(downloaded) == 2 and not failed:
            failed = True
            raise OSError("network interrupted")
        path = stage / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"data")
        report(4, 4)
        return path

    monkeypatch.setattr(models, "download_file", download)
    manager.request(version, "download")
    assert done.wait(5)
    assert manager.jobs[version]["error"] is True
    assert manager.installed(version) == []
    done.clear()
    manager.request(version, "download")
    assert done.wait(5)
    assert not manager.jobs[version].get("error"), manager.jobs[version]
    assert downloaded.count((REVISION, required[0])) == 1
    progress = manager.status()["downloads"][0]
    assert progress["phase"] == "complete"
    assert progress["files"][0]["status"] == "reused"
    assert {file["received"] for file in progress["files"]} == {4}
    manager.select(version, REVISION)
    assert manager.startup(None, None).revision == REVISION

    monkeypatch.setattr(manager, "_latest", lambda version: (NEW_REVISION, files, "https://example.com"))
    done.clear()
    manager.request(version, "download")
    assert done.wait(5)
    assert not manager.jobs[version].get("error"), manager.jobs[version]
    assert not any(revision == NEW_REVISION for revision, _ in downloaded)
    assert {choice.revision for choice in manager.installed(version)} == {REVISION, NEW_REVISION}
    assert manager.startup(None, None).revision == REVISION
    manager.select(version, NEW_REVISION)
    assert manager.startup(None, None).history_revision == NEW_REVISION


def test_models_ui_and_actions_are_local(tmp_path, monkeypatch):
    data_dir = tmp_path / "自定义 数据"
    manager = models.ModelManager(ROOT, data_dir)
    app = FastAPI()
    register_model_ui(app, manager)
    qwen_runtime = runtime_path(manager.store, QWEN)
    (qwen_runtime / "site" / "onnxruntime").mkdir(parents=True)
    (qwen_runtime / "ready").touch()
    actions = []
    monkeypatch.setattr(manager, "request", lambda version, action: actions.append((version, action)))
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        page = local.get("/models")
        assert "模型管理" in page.text and "模型下载位置" in page.text
        assert "主模型</h2>" in page.text and "音色定制模型</h2>" in page.text
        assert 'href="/models/theme.css"' in page.text
        theme = local.get("/models/theme.css")
        assert theme.status_code == 200 and theme.headers["content-type"].startswith("text/css")
        assert theme.text == (ROOT / "studio/ui/studio-theme.css").read_text(encoding="utf-8")
        state = local.get("/models/state").json()
        assert state["running"] is None
        assert state["download_dir"] == str(data_dir / "models")
        catalog = {item["version"]: item for item in state["models"]}
        assert set(catalog) == set(models.REPOS)
        assert {version for version, item in catalog.items() if item["category"] == "main"} == {"2", "2.5", QWEN, KOKORO}
        assert {version for version, item in catalog.items() if item["category"] == "voice-design"} == {QWEN_DESIGN, VOXCPM}
        assert catalog[QWEN_DESIGN]["repository"] == "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign"
        assert catalog[QWEN]["runtime_ready"] and catalog[QWEN_DESIGN]["runtime_ready"]
        assert local.post("/models/2/check", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert local.post("/models/2/check").status_code == 200
        assert local.post(f"/models/{QWEN_DESIGN}/download").status_code == 200
        assert local.post("/models/2/select/not-installed").status_code == 422
    with TestClient(app, client=("192.0.2.1", 50000)) as remote:
        assert remote.get("/models/state").status_code == 403
        assert remote.post("/models/2/check").status_code == 403
    assert actions == [("2", "check"), (QWEN_DESIGN, "download")]


def test_history_requires_recorded_model_revision(tmp_path):
    ref = tmp_path / "voice.wav"
    ref.write_bytes(b"audio")
    snapshot = capture(tmp_path, "2.5", {"spk_audio_prompt": ref}, "wav", False, False, revision=REVISION)
    assert restore(tmp_path, snapshot, "2.5", "文本", revision=REVISION)["text"] == "文本"
    with pytest.raises(ValueError, match=REVISION[:8]):
        restore(tmp_path, snapshot, "2.5", "文本", revision=NEW_REVISION)
    del snapshot["model_revision"]
    assert restore(tmp_path, snapshot, "2.5", "文本", revision=NEW_REVISION)["text"] == "文本"


def test_download_view_reports_live_bytes_and_keeps_failed_task(tmp_path, monkeypatch):
    manager = model_fixture(tmp_path)
    required = models.REPOS["2"][1]
    files = {name: models.RemoteFile(16) for name in required}
    monkeypatch.setattr(models, "_AUX", {})
    monkeypatch.setattr(manager, "_latest", lambda version: (REVISION, files, "https://example.com"))
    monkeypatch.setattr(manager, "_configure_windows_trust", lambda: None)
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()
    failed = threading.Event()
    original_progress = manager._progress

    def progress(version, **changes):
        original_progress(version, **changes)
        if changes.get("phase") == "complete":
            finished.set()
        if changes.get("phase") == "error":
            failed.set()

    def download(repo, name, *, report, **kwargs):
        report(7, 7)
        started.set()
        assert release.wait(5)
        raise OSError("network interrupted")

    monkeypatch.setattr(manager, "_progress", progress)
    monkeypatch.setattr(models, "download_file", download)
    manager.request("2", "download")
    try:
        assert started.wait(5)
        task = manager.status()["downloads"][0]
        assert task["phase"] == "downloading"
        assert task["current"] == required[0]
        assert task["files"][0]["received"] == 7
        assert task["transferred_bytes"] == 7
        assert task["files"][0]["size"] == 16
        assert task["files"][1]["received"] == 0
    finally:
        release.set()
    assert failed.wait(5)
    manager.request("2", "check")
    assert finished.wait(5)
    task = manager.status()["downloads"][0]
    assert task["phase"] == "error"
    assert task["files"][0]["status"] == "failed"
    assert task["files"][0]["received"] == 7
    assert manager.installed("2") == []


@pytest.mark.parametrize("ignore_range", [False, True])
def test_pause_releases_http_transfer_and_resumes_pinned_revision(tmp_path, monkeypatch, ignore_range):
    manager = models.ModelManager(ROOT, tmp_path)
    version = "2"
    names = models.REPOS[version][1]
    large = names[1]
    content = {name: b"weights" for name in names}
    content[large] = b"".join(bytes([i]) * _CHUNK_BYTES for i in range(1, 5))
    files = {name: models.RemoteFile(len(data), hashlib.sha256(data).hexdigest()) for name, data in content.items()}
    resume_offsets = []
    revisions = []
    release = threading.Event()

    class Server(BaseHTTPRequestHandler):
        def do_HEAD(self):
            name = unquote(self.path.rsplit("/", 1)[-1])
            self.send_response(200)
            self.send_header("Content-Length", str(files[name].size))
            self.send_header("X-Repo-Commit", REVISION)
            self.send_header("ETag", files[name].sha256)
            self.end_headers()

        def do_GET(self):
            name = unquote(self.path.rsplit("/", 1)[-1])
            data = content[name]
            header = self.headers.get("Range")
            offset = int(header.removeprefix("bytes=").rstrip("-")) if header else 0
            resume_offsets.append((name, offset))
            if ignore_range:
                offset = 0
            self.send_response(206 if offset else 200)
            self.send_header("Content-Length", str(len(data) - offset))
            if offset:
                self.send_header("Content-Range", f"bytes {offset}-{len(data) - 1}/{len(data)}")
            self.end_headers()
            try:
                if name == large and not header:
                    self.wfile.write(data[:_CHUNK_BYTES])
                    assert release.wait(5)
                    self.wfile.write(data[_CHUNK_BYTES:2 * _CHUNK_BYTES])
                    return
                self.wfile.write(data[offset:])
            except (ConnectionResetError, BrokenPipeError):
                pass

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Server)
    endpoint = f"http://127.0.0.1:{server.server_port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    def selected(version, revision=None):
        revisions.append(revision)
        return REVISION, files, endpoint

    def state_until(client, condition):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            tasks = client.get("/models/state").json()["downloads"]
            if tasks and condition(tasks[0]):
                return tasks[0]
            time.sleep(.02)
        pytest.fail(f"Download did not reach the requested state: {tasks}")

    monkeypatch.setattr(models, "_AUX", {})
    monkeypatch.setattr(manager, "_latest", selected)
    monkeypatch.setattr(manager, "_configure_windows_trust", lambda: None)
    app = FastAPI()
    register_model_ui(app, manager)
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as client:
            assert client.post("/models/2/pause").status_code == 409
            assert client.post("/models/2/download").status_code == 200
            active = state_until(client, lambda task: task["current"] == large and task["transferred_bytes"] >= _CHUNK_BYTES)
            assert active["transferred_bytes"] == _CHUNK_BYTES + len(content[names[0]])
            assert client.post("/models/2/pause").status_code == 200
            release.set()
            paused = state_until(client, lambda task: task["phase"] == "paused")
            assert not paused["busy"]
            assert paused["files"][1]["status"] == "paused"
            assert paused["files"][1]["received"] == 2 * _CHUNK_BYTES
            assert not manager.installed(version)
            remaining = sum(file["size"] - file["received"] for file in paused["files"])
            assert client.post("/models/2/resume").status_code == 200
            completed = state_until(client, lambda task: not task["busy"])
            assert completed["phase"] == "complete", completed
            assert completed["files"][0]["status"] == "reused"
            repeated = paused["files"][1]["received"] if ignore_range else 0
            assert completed["transferred_bytes"] == remaining + repeated
            assert (manager.resolve(version, REVISION).path / large).read_bytes() == content[large]
            assert revisions == [None, REVISION]
            assert resume_offsets[:3] == [(names[0], 0), (large, 0), (large, 2 * _CHUNK_BYTES)]
    finally:
        release.set()
        server.shutdown()
        server.server_close()
