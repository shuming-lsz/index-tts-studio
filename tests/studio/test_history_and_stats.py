# -*- coding: utf-8 -*-
import json
import time
from pathlib import Path

from studio import generation, history


def test_history_roundtrip_lookup_and_trim(tmp_path):
    first = history.add_entry(tmp_path, {"text": "第一句", "lang": "ZH"})
    assert first["id"].startswith("hist_")
    assert "time" in first
    second = history.add_entry(tmp_path, {"text": "第二句", "lang": "EN"})
    got = history.recent(tmp_path, 5)
    assert [x["id"] for x in got] == [second["id"], first["id"]]
    assert history.find(tmp_path, first["id"])["text"] == "第一句"
    assert history.find(tmp_path, "missing") is None

    for i in range(history.MAX_ENTRIES + 5):
        history.add_entry(tmp_path, {"text": "line " + str(i)})
    assert len(history.recent(tmp_path, history.MAX_ENTRIES + 100)) == history.MAX_ENTRIES

    path = history.path_for(tmp_path)
    with path.open("a", encoding="utf-8") as f:
        f.write("not-json\n")
    assert history.recent(tmp_path, 1)  # malformed trailing line is ignored


def test_api_stats_are_persisted_to_data_directory(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    response = studio.local.post("/api/v1/tts", data={
        "text": "统计持久化", "prompt_audio_path": str(ref), "lang": "ZH", "emotion_mode": "same",
    })
    assert response.status_code == 200
    stats_file = studio.root / "data" / "api-stats.json"
    assert stats_file.is_file()
    saved = json.loads(stats_file.read_text(encoding="utf-8"))
    assert saved["requests_ok"] == 1
    assert saved["recent"][-1]["chars"] == len("统计持久化")
    data_dir = studio.root / "data"
    item = history.recent(data_dir, 1)[0]
    assert item["seed"] == int(response.headers["X-Indextts-Seed"])
    assert item["source"] == "api"
    audio_bytes = ref.read_bytes()
    ref.unlink()
    restored = generation.restore(data_dir, item["settings"], "2.5-test", item["text"])
    assert restored["lang"] == "ZH"
    assert response.content[:4] == b"RIFF"
    assert Path(restored["spk_audio_prompt"]).read_bytes() == audio_bytes
