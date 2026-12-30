# -*- coding: utf-8 -*-
from pathlib import Path

import studio.voice as voice


def test_voice_library_add_dedupe_sort_delete(tmp_path, wav_factory):
    library_root = tmp_path / "preset"
    clip = wav_factory(tmp_path / "clip.wav", seconds=2.0)

    results, library = voice.add_files(library_root, [clip])
    assert results[0]["status"] == "added", results
    item = results[0]["item"]
    assert 0 < item["score"] <= 100
    assert len(library["items"]) == 1
    stored = voice.item_path(library_root, item)
    assert stored.is_file()
    assert stored.parent == library_root / "voice-library"
    assert (library_root / "voice-library.json").is_file()

    duplicates, _ = voice.add_files(library_root, [clip])
    assert duplicates[0]["status"] == "duplicate"
    assert len(voice.sorted_items(library_root)) == 1
    html = voice.render_library_html(library_root, "已分析")
    assert "已收录 1 条素材" in html
    assert "clip.wav" in html

    deleted = voice.delete_item(library_root, item["id"])
    assert deleted is not None and deleted["id"] == item["id"]
    assert not stored.exists()
    assert voice.sorted_items(library_root) == []
    assert "素材库还是空的" in voice.render_library_html(library_root)


def test_voice_choice_label_and_missing_library(tmp_path):
    assert voice.load_library(tmp_path) == {"version": 1, "items": []}
    assert voice.best_item(tmp_path) is None
    label = voice.choice_label({"name": "a.wav", "score": 88, "duration": 4.2})
    assert label == "a.wav · 88分 · 4.2s"


def test_voice_library_rejects_non_audio_without_discarding_valid_material(tmp_path, wav_factory):
    fake = tmp_path / "notes.wav"
    fake.write_bytes(b"This is a text document.")
    valid = wav_factory(tmp_path / "valid.wav", seconds=0.3)
    results, library = voice.add_files(tmp_path / "preset", [fake, valid])
    assert [item["status"] for item in results] == ["failed", "added"]
    assert [item["name"] for item in library["items"]] == ["valid.wav"]
