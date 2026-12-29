# -*- coding: utf-8 -*-
from pathlib import Path


def test_admin_output_settings_uses_absolute_path_and_picker_controls():
    source = (Path(__file__).resolve().parents[2] / "studio" / "api.py").read_text(encoding="utf-8")
    assert "默认输出文件夹（绝对路径）" in source
    assert "pickOutDirBtn" in source
    assert "/api/v1/admin/pick-folder" in source
    assert "d.resolved_default_output_dir||d.default_output_dir" in source
    assert "def admin_pick_folder(" in source


def test_admin_pick_folder_endpoint_returns_selected_path(studio, monkeypatch):
    calls = []
    monkeypatch.setattr(
        studio.api.studio_folder_picker, "pick_folder",
        lambda initial=None: (calls.append(initial) or r"D:\AI工具\index-tts\data\outputs"),
    )
    response = studio.local.post(
        "/api/v1/admin/pick-folder",
        data={"initial": r"C:\some\place"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "path": r"D:\AI工具\index-tts\data\outputs"}
    assert calls == [r"C:\some\place"]


def test_admin_pick_folder_endpoint_is_local_and_same_origin_only(studio, monkeypatch):
    monkeypatch.setattr(
        studio.api.studio_folder_picker, "pick_folder",
        lambda initial=None: None,
    )
    remote = studio.remote.post("/api/v1/admin/pick-folder", data={"initial": ""})
    assert remote.status_code == 403
    cross = studio.local.post(
        "/api/v1/admin/pick-folder", data={"initial": ""},
        headers={"Origin": "https://evil.example"},
    )
    assert cross.status_code == 403
    cancelled = studio.local.post("/api/v1/admin/pick-folder", data={"initial": ""})
    assert cancelled.status_code == 200
    assert cancelled.json() == {"ok": True, "path": ""}
