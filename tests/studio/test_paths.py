# -*- coding: utf-8 -*-
from pathlib import Path

from studio import paths


def test_default_data_root_is_data_directory(tmp_path):
    assert paths.data_root(tmp_path) == (tmp_path / "data").resolve()
    assert paths.outputs_dir(tmp_path) == (tmp_path / "data" / "outputs").resolve()
    assert paths.presets_dir(tmp_path) == (tmp_path / "data" / "outputs" / "presets").resolve()


def test_env_override_accepts_relative_or_absolute_path(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.DATA_DIR_ENV, "portable-data")
    assert paths.data_root(tmp_path) == (tmp_path / "portable-data").resolve()
    custom = tmp_path / "elsewhere"
    monkeypatch.setenv(paths.DATA_DIR_ENV, str(custom))
    assert paths.data_root(tmp_path) == custom.resolve()


def test_ensure_data_layout_creates_folders(tmp_path):
    base = paths.ensure_data_layout(tmp_path)
    assert base == (tmp_path / "data").resolve()
    for name in ("outputs", "outputs/presets", "outputs/gradio_tmp", "outputs/api_tmp", "outputs/tasks"):
        assert (base / name).is_dir(), name


def test_project_root_contains_studio_package():
    root = paths.project_root()
    assert (root / "studio" / "api.py").is_file()
    assert (root / "webui.py").is_file()
