# -*- coding: utf-8 -*-
import importlib.util
import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load_launcher():
    path = ROOT / "packaging" / "tts_window.py"
    spec = importlib.util.spec_from_file_location("indextts_launcher", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def launcher():
    return load_launcher()


def test_find_root_uses_indextts_home(tmp_path, monkeypatch, launcher):
    install = tmp_path / "my index-tts"
    (install / ".venv" / "Scripts").mkdir(parents=True)
    (install / "webui.py").write_text("# fake", encoding="utf-8")
    (install / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    monkeypatch.setenv("INDEXTTS_HOME", str(install))
    assert launcher.find_root() == install.resolve()


def test_find_root_finds_checkout_from_source_location(tmp_path, monkeypatch, launcher):
    # A clean CI checkout has no local .venv, so build a miniature checkout
    # next to the launcher's synthetic source path instead of depending on
    # machine-local untracked files in the real workspace.
    checkout = tmp_path / "source-checkout"
    (checkout / ".venv" / "Scripts").mkdir(parents=True)
    (checkout / "webui.py").write_text("# fake", encoding="utf-8")
    (checkout / ".venv" / "Scripts" / "python.exe").write_bytes(b"")
    monkeypatch.delenv("INDEXTTS_HOME", raising=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(launcher, "__file__", str(checkout / "packaging" / "tts_window.py"))
    assert launcher.find_root() == checkout.resolve()


def test_lightweight_install_is_found_before_runtime_setup(tmp_path, monkeypatch, launcher):
    lite = tmp_path / "lite"
    full = tmp_path / "full"
    for path in (
        lite / "webui.py", lite / "声笺.exe", lite / launcher._LITE_MARKER,
        lite / launcher._RUNTIME_PYTHON, lite / launcher._UV_EXE, full / "webui.py",
        full / launcher._VENV_PYTHON,
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(lite / "声笺.exe"))
    monkeypatch.setenv("INDEXTTS_HOME", str(full))
    assert launcher.find_root() == lite.resolve()
    assert not launcher._runtime_ready(lite)


def test_frozen_launcher_uses_full_install_with_leftover_lightweight_marker(tmp_path, monkeypatch, launcher):
    for relative in ("webui.py", "声笺.exe", launcher._VENV_PYTHON, launcher._LITE_MARKER):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()

    monkeypatch.setattr(launcher.sys, "frozen", True, raising=False)
    monkeypatch.setattr(launcher.sys, "executable", str(tmp_path / "声笺.exe"))
    monkeypatch.delenv("INDEXTTS_HOME", raising=False)

    assert launcher.find_root() == tmp_path.resolve()
    assert not launcher._is_lightweight_install(tmp_path)


def test_runtime_readiness_requires_success_stamp_for_current_lock(tmp_path, launcher):
    lock = tmp_path / "uv.lock"
    lock.write_text("original", encoding="ascii")
    python = tmp_path / launcher._VENV_PYTHON
    python.parent.mkdir(parents=True)
    python.touch()
    assert not launcher._runtime_ready(tmp_path)
    marker = tmp_path / launcher._RUNTIME_MARKER
    marker.write_text(launcher._runtime_stamp(tmp_path) + "\n", encoding="ascii")
    assert launcher._runtime_ready(tmp_path)
    lock.write_text("updated", encoding="ascii")
    assert not launcher._runtime_ready(tmp_path)


def test_visual_cpp_check_requires_all_runtime_libraries(tmp_path, monkeypatch, launcher):
    def system_directory(buffer, _):
        buffer.value = str(tmp_path)
        return len(buffer.value)

    missing = {"msvcp140.dll"}

    def load_library(path):
        dll = Path(path)
        assert dll.parent == tmp_path
        if dll.name in missing:
            raise OSError(dll.name)

    monkeypatch.setattr(
        launcher.ctypes, "windll",
        SimpleNamespace(kernel32=SimpleNamespace(GetSystemDirectoryW=system_directory)),
        raising=False,
    )
    monkeypatch.setattr(launcher.ctypes, "WinDLL", load_library, raising=False)
    assert not launcher._visual_cpp_available()
    missing.clear()
    assert launcher._visual_cpp_available()


def test_data_dir_helpers_match_studio_paths(tmp_path, monkeypatch, launcher):
    from studio import paths

    monkeypatch.delenv("INDEXTTS_STUDIO_DATA", raising=False)
    assert launcher.studio_data_dir(tmp_path) == paths.data_root(tmp_path)
    custom = tmp_path / "portable data"
    monkeypatch.setenv("INDEXTTS_STUDIO_DATA", str(custom))
    assert launcher.studio_data_dir(tmp_path) == paths.data_root(tmp_path) == custom.resolve()
    assert launcher._log_dir(tmp_path) == paths.data_root(tmp_path) / "logs"


def test_choose_workdir_keeps_ascii_path_unchanged(tmp_path, launcher):
    assert launcher.choose_workdir(tmp_path) == tmp_path


def test_choose_port_skips_busy_port(launcher):
    busy = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    busy.bind(("127.0.0.1", 0))
    busy.listen(1)
    port = busy.getsockname()[1]
    try:
        assert launcher.port_is_free(port) is False
        chosen = launcher.choose_port(port)
        assert chosen != port
        assert launcher.port_is_free(chosen) is True
    finally:
        busy.close()


class _HealthHandler(BaseHTTPRequestHandler):
    payload = {"status": "ok", "service": "IndexTTS 2.5"}

    def do_GET(self):
        if self.path != "/api/v1/health":
            self.send_response(404)
            self.end_headers()
            return
        body = json.dumps(self.payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        return


@pytest.fixture
def health_server():
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_fetch_health_and_find_existing_instance(launcher, health_server):
    port = health_server
    payload = launcher.fetch_health(port)
    assert payload is not None and payload["service"] == "IndexTTS 2.5"
    assert launcher.is_ready(port) is True
    assert launcher.find_existing_instance(port) == port


def test_fetch_health_rejects_non_indextts_service(launcher):
    original = _HealthHandler.payload
    _HealthHandler.payload = {"status": "ok", "service": "something-else"}
    server = HTTPServer(("127.0.0.1", 0), _HealthHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert launcher.fetch_health(server.server_address[1]) is None
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        _HealthHandler.payload = original


def test_wait_ready_returns_false_for_finished_process(launcher):
    import subprocess
    import sys

    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    # choose a port that is definitely closed to keep this fast
    assert launcher.wait_ready(proc, None, threading.Event(), timeout=2.0, port=1) is False


def test_launcher_source_compiles_and_has_new_behaviors():
    source = (ROOT / "packaging" / "tts_window.py").read_text(encoding="utf-8")
    compile(source, str(ROOT / "packaging" / "tts_window.py"), "exec")
    assert "HEALTH_PATH" in source and "choose_port" in source and "find_existing_instance" in source
    assert "DEFAULT_ROOT" not in source and "ALIAS_ROOT" not in source
    assert (ROOT / "packaging" / "build.ps1").is_file()
    assert (ROOT / "packaging" / "version_info.txt").is_file()
