# -*- coding: utf-8 -*-
import base64
from pathlib import Path

import pytest

from studio import folder_picker


@pytest.fixture(autouse=True)
def _reset_fake_popen():
    _FakePopen.next_result = None
    _FakePopen.next_error = b""
    _FakePopen.next_code = 0
    _FakePopen.last_cmd = None
    _FakePopen.last_env = None
    yield


def _fake_exe(monkeypatch):
    monkeypatch.setattr(folder_picker, "_powershell", lambda: "powershell.exe")
    monkeypatch.setattr(folder_picker, "_app_icon_path", lambda: None)


class _FakePopen:
    next_result = None
    next_error = b""
    next_code = 0

    def __init__(self, cmd, **kwargs):
        self.cmd = cmd
        self.env = kwargs["env"]
        _FakePopen.last_cmd = cmd
        _FakePopen.last_env = kwargs["env"]
        self.pid = 424242
        self.returncode = None
        if _FakePopen.next_result is not None:
            Path(self.env["INDEXTTS_FOLDER_PICKER_RESULT"]).write_text(_FakePopen.next_result, encoding="utf-8")
        if _FakePopen.next_code == 0:
            self.returncode = 0
        else:
            self.returncode = _FakePopen.next_code
        self.killed = False

    def poll(self):
        return self.returncode

    def communicate(self, timeout=None):
        if _FakePopen.next_code == "timeout" and not self.killed:
            raise folder_picker.subprocess.TimeoutExpired(self.cmd, timeout or 0)
        return b"", _FakePopen.next_error

    def kill(self):
        self.killed = True
        self.returncode = -9


def test_pick_folder_reads_utf8_result_and_passes_initial(monkeypatch):
    _fake_exe(monkeypatch)
    _FakePopen.next_result = "D:\\输出 目录"
    _FakePopen.next_error = b""
    _FakePopen.next_code = 0
    monkeypatch.setattr(folder_picker.subprocess, "Popen", _FakePopen)
    assert folder_picker.pick_folder("D:\\old") == "D:\\输出 目录"
    assert _FakePopen.last_env is not None
    assert _FakePopen.last_env["INDEXTTS_FOLDER_PICKER_INITIAL"] == "D:\\old"
    assert "-EncodedCommand" in _FakePopen.last_cmd
    script = base64.b64decode(_FakePopen.last_cmd[-1]).decode("utf-16-le")
    assert "FolderSelectDialog" in script and "FOS_PICKFOLDERS" in script


def test_pick_folder_returns_none_on_cancel(monkeypatch):
    _fake_exe(monkeypatch)
    _FakePopen.next_result = None
    _FakePopen.next_code = 0
    monkeypatch.setattr(folder_picker.subprocess, "Popen", _FakePopen)
    assert folder_picker.pick_folder("C:\\") is None


def test_pick_folder_raises_with_stderr_on_failure(monkeypatch):
    _fake_exe(monkeypatch)
    _FakePopen.next_result = None
    _FakePopen.next_error = b"boom"
    _FakePopen.next_code = 1
    monkeypatch.setattr(folder_picker.subprocess, "Popen", _FakePopen)
    with pytest.raises(RuntimeError, match="boom"):
        folder_picker.pick_folder(None)


def test_pick_folder_timeout_is_reported(monkeypatch):
    _fake_exe(monkeypatch)
    _FakePopen.next_result = None
    _FakePopen.next_code = "timeout"
    monkeypatch.setattr(folder_picker.subprocess, "Popen", _FakePopen)
    with pytest.raises(RuntimeError, match="超时"):
        folder_picker.pick_folder(None, timeout=0.1)


def test_app_icon_file_exists():
    icon = folder_picker._app_icon_path()
    assert icon is not None and icon.is_file() and icon.name == "app.ico"


def test_webui_output_paths_use_absolute_display_and_picker_buttons():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    assert "custom_output_dir_display = gr.Textbox(" in source
    assert "custom_output_dir_state = gr.State(\"\")" in source
    assert "custom_output_dir_btn = gr.Button(\"📁 更改\"" in source
    assert "default_output_dir_btn = gr.Button(\"📁 更改\"" in source
    assert "choose_custom_output_dir," in source
    assert "choose_default_output_dir," in source
    assert "custom_output_dir_state," in source
    assert "custom_output_dir = gr.Textbox(" not in source
