# -*- coding: utf-8 -*-
import pytest

import studio.output as output


def test_defaults_and_settings_roundtrip(tmp_path):
    assert output.load_settings(tmp_path)["default_output_dir"] == "outputs"
    saved = output.save_settings(tmp_path, "生成结果", "mp3")
    assert saved == {"version": 1, "default_output_dir": "生成结果", "default_output_format": "mp3"}
    assert (tmp_path / "studio-settings.json").is_file()
    loaded = output.load_settings(tmp_path)
    assert loaded["default_output_dir"] == "生成结果"
    assert loaded["default_output_format"] == "mp3"
    assert (tmp_path / "生成结果").is_dir()


def test_relative_output_dir_resolves_under_data_root(tmp_path):
    resolved = output.resolve_output_dir(tmp_path)
    assert resolved == (tmp_path / "outputs").resolve()
    assert resolved.is_dir()
    described = output.describe_settings(tmp_path)
    assert described["resolved_default_output_dir"] == str(resolved)
    assert described["formats"] == ["wav", "mp3", "flac"]


def test_make_output_path_is_unique_and_uses_requested_format(tmp_path):
    first = output.make_output_path(tmp_path, None, "FLAC")
    second = output.make_output_path(tmp_path, None, "flac")
    assert first.suffix == ".flac" and second.suffix == ".flac"
    assert first.parent == (tmp_path / "outputs").resolve()
    assert first != second
    with pytest.raises(ValueError):
        output.normalize_format("ogg")


def test_export_wav_copies_file(tmp_path, wav_factory):
    src = wav_factory(tmp_path / "raw.wav", seconds=0.2)
    dst = tmp_path / "out" / "final.wav"
    result = output.export_audio(src, dst, "wav")
    assert result == dst
    assert dst.read_bytes() == src.read_bytes()


def test_absolute_output_dir_is_allowed(tmp_path):
    custom = tmp_path / "absolute-out"
    resolved = output.resolve_output_dir(tmp_path, str(custom))
    assert resolved == custom.resolve()
    assert custom.is_dir()

def test_find_ffmpeg_prefers_env_then_bundled(tmp_path, monkeypatch):
    explicit = tmp_path / "my-ffmpeg.exe"
    explicit.write_bytes(b"fake")
    monkeypatch.setenv("INDEXTTS_FFMPEG", str(explicit))
    assert output.find_ffmpeg() == str(explicit)
    monkeypatch.delenv("INDEXTTS_FFMPEG")
    bundled = tmp_path / "ffmpeg.exe"
    bundled.write_bytes(b"fake")
    monkeypatch.setattr(output, "_bundled_ffmpeg_candidates", lambda: iter([bundled]))
    monkeypatch.setattr(output.shutil, "which", lambda name: r"C:\system\ffmpeg.exe")
    assert output.find_ffmpeg() == str(bundled)


def test_find_ffmpeg_falls_back_to_path_or_none(monkeypatch):
    monkeypatch.delenv("INDEXTTS_FFMPEG", raising=False)
    monkeypatch.setattr(output, "_bundled_ffmpeg_candidates", lambda: iter([]))
    monkeypatch.setattr(output.shutil, "which", lambda name: "ffmpeg-from-path")
    assert output.find_ffmpeg() == "ffmpeg-from-path"
    monkeypatch.setattr(output.shutil, "which", lambda name: None)
    assert output.find_ffmpeg() is None
