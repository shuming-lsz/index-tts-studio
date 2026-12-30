# -*- coding: utf-8 -*-
import pytest

import studio.output as output
from studio import batch, history, output_migration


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
    assert first.parent == (tmp_path / "outputs" / "未归档").resolve()
    assert first != second
    with pytest.raises(ValueError):
        output.normalize_format("ogg")


def test_archive_subdirectories_follow_the_root_and_are_overridable(tmp_path):
    assert output.make_output_path(tmp_path, None, "wav", voice_preset="旁白").parent == (
        tmp_path / "outputs" / "旁白"
    ).resolve()
    assert output.voice_folder("未归档") != output.UNASSIGNED_FOLDER
    assert output.voice_folder("presets") not in output.STUDIO_WORK_FOLDERS
    output.save_settings(tmp_path, "新输出", "wav")
    assert output.result_directory(tmp_path, voice_preset="旁白") == (tmp_path / "新输出" / "旁白").resolve()
    assert output.result_directory(tmp_path, "临时路径", voice_preset="旁白") == (tmp_path / "临时路径").resolve()


def test_selective_output_migration_preserves_subtitles_and_updates_references(tmp_path):
    root = output.resolve_output_dir(tmp_path)
    later = tmp_path / "新输出"
    voice = output.make_output_path(tmp_path, None, "wav", voice_preset="旁白")
    voice.write_bytes(b"audio")
    subtitle = voice.with_suffix(".srt")
    subtitle.write_text("字幕", encoding="utf-8")
    other = output.make_output_path(tmp_path, None, "wav", voice_preset="角色乙")
    other.write_bytes(b"second")
    legacy = root / "IndexTTS_20261229_010203_bbbc.mp3"
    legacy.write_bytes(b"legacy")
    unrelated = voice.parent / "original-recording.wav"
    unrelated.write_bytes(b"private")
    internal = root / "presets"
    internal.mkdir()
    internal_sample = internal / voice.name
    internal_sample.write_bytes(b"reference")
    occupied = later / "旁白" / voice.name
    occupied.parent.mkdir(parents=True)
    occupied.write_bytes(b"other audio")

    entry = history.add_entry(tmp_path, {"output": str(voice)})
    playlist = batch.create(tmp_path, ["台词"], {"voice_preset": "旁白"}, "0", 1, voice.parent, use_default_output=True)
    playlist["rows"][0]["result"] = {"path": str(voice)}
    batch.save(tmp_path, playlist)

    plan = output_migration.plan(tmp_path, str(later))
    assert {group["name"] for group in plan["groups"]} == {"旁白", "角色乙", "未归档"}
    result = output_migration.change_settings(
        tmp_path, str(later), "wav", action="copy", groups=["旁白"], expected_source=plan["source"],
    )
    assert result["audio"] == result["subtitles"] == 1 and voice.is_file() and subtitle.is_file()
    assert history.find(tmp_path, entry["id"])["output"] == str(voice)
    assert not (later / "角色乙").exists()
    output_migration.change_settings(tmp_path, str(root), "wav")

    result = output_migration.change_settings(
        tmp_path, str(later), "wav", action="move", groups=["旁白"], expected_source=plan["source"],
    )
    moved = occupied.with_stem(occupied.stem + "_2")
    assert result["audio"] == result["subtitles"] == 1
    assert moved.read_bytes() == b"audio" and occupied.read_bytes() == b"other audio"
    assert moved.with_suffix(".srt").read_text(encoding="utf-8") == "字幕"
    assert not voice.exists() and not subtitle.exists()
    assert all(path.is_file() for path in (internal_sample, unrelated, other, legacy))
    assert output.relocated_path(tmp_path, voice) == moved
    assert history.find(tmp_path, entry["id"])["output"] == str(moved)
    stored = batch.load(tmp_path, playlist["id"])
    assert stored["rows"][0]["result"]["path"] == str(moved)
    assert batch.output_folder(tmp_path, stored) == moved.parent


def test_failed_migration_preserves_original_and_settings(tmp_path, monkeypatch):
    original = output.make_output_path(tmp_path, None, "wav")
    original.write_bytes(b"audio")
    entry = history.add_entry(tmp_path, {"output": str(original)})

    def fail(*args):
        raise OSError("副本校验失败")

    monkeypatch.setattr(output_migration, "_copy_verified", fail)
    with pytest.raises(OSError, match="副本"):
        output_migration.change_settings(tmp_path, "新目录", "wav", action="move")
    assert original.read_bytes() == b"audio"
    assert output.load_settings(tmp_path)["default_output_dir"] == "outputs"
    assert history.find(tmp_path, entry["id"])["output"] == str(original)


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
