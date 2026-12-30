from pathlib import Path

import pytest

from studio import batch, generation, history


def test_snapshot_replays_after_original_files_are_removed(tmp_path, wav_factory):
    prompt = wav_factory(tmp_path / "speaker.wav", freq=230)
    emotion = wav_factory(tmp_path / "emotion.wav", freq=270)
    data_dir = tmp_path / "data"
    inference = {
        "spk_audio_prompt": str(prompt), "emo_audio_prompt": str(emotion),
        "lang": "JA", "duration_factor": 1.25, "emo_alpha": 0.4,
        "max_text_tokens_per_segment": 100, "temperature": 0.7, "do_sample": True,
    }
    snapshot = generation.capture(data_dir, "2.5", inference, "mp3", True, False)
    assert generation.capture(data_dir, "2.5", inference, "mp3", True, False) == snapshot
    assert len(list((data_dir / "replay-audio").iterdir())) == 2

    original = prompt.read_bytes(), emotion.read_bytes()
    prompt.unlink()
    emotion.unlink()
    restored = generation.restore(data_dir, snapshot, "2.5", "こんにちは")
    assert Path(restored["spk_audio_prompt"]).read_bytes() == original[0]
    assert Path(restored["emo_audio_prompt"]).read_bytes() == original[1]
    assert restored["duration_factor"] == 1.25
    assert restored["temperature"] == 0.7
    assert restored["lang"] == "JA"
    assert restored["text"] == "こんにちは"
    assert snapshot["format"] == "mp3" and snapshot["normalize_loudness"]

    item = generation.record(
        data_dir, source="ui", text="こんにちは", mode="1",
        output=tmp_path / "result.mp3", seed=0, snapshot=snapshot,
    )
    assert history.find(data_dir, item["id"]) == item
    with pytest.raises(ValueError, match="2.5"):
        generation.restore(data_dir, snapshot, "2", "こんにちは")
    Path(restored["emo_audio_prompt"]).unlink()
    with pytest.raises(ValueError, match="情感参考音频已丢失"):
        generation.restore(data_dir, snapshot, "2.5", "こんにちは")


def test_batch_failure_retry_and_edit_preserve_unaffected_results(tmp_path):
    playlist = batch.create(tmp_path, ["第一句", "第二句", "第三句"], {}, "0", 17, tmp_path)
    attempted = []

    def first_attempt(row):
        attempted.append(row["id"])
        if row["id"] == "2":
            raise RuntimeError("模拟失败")
        return tmp_path / (row["id"] + ".wav")

    list(batch.generate_rows(
        tmp_path, playlist, playlist["rows"], use_new_seed=False, render=first_attempt,
    ))
    stored = batch.load(tmp_path, playlist["id"])
    assert attempted == ["1", "2", "3"]
    assert [row["status"] for row in stored["rows"]] == ["completed", "failed", "completed"]
    assert stored["rows"][1]["error"] == "模拟失败"
    before = [dict(stored["rows"][index]) for index in (0, 2)]

    targets = batch.rows_to_run(stored, [], "failed")
    assert [row["id"] for row in targets] == ["2"]
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=False, render=lambda row: tmp_path / "retry.wav",
    ))
    stored = batch.load(tmp_path, playlist["id"])
    assert [stored["rows"][index] for index in (0, 2)] == before
    second = stored["rows"][1]
    assert second["result"]["seed"] == 17
    batch.edit(second, "改过的第二句")
    batch.save(tmp_path, stored)
    assert second["status"] == "pending"
    assert second["result"]["text"] == "第二句"
    assert batch.choices(tmp_path)[0][1] == playlist["id"]


def test_batch_recovers_an_interrupted_line_with_its_seed(tmp_path, monkeypatch):
    monkeypatch.setattr(generation.secrets, "randbits", lambda bits: 1234)
    playlist = batch.create(tmp_path, ["重试这句"], {}, "0", -1, tmp_path)
    attempts = batch.generate_rows(
        tmp_path, playlist, playlist["rows"], use_new_seed=False,
        render=lambda row: tmp_path / "complete.wav",
    )
    assert next(attempts)["status"] == "running"
    attempts.close()

    stored = batch.load(tmp_path, playlist["id"])
    targets = batch.rows_to_run(stored, [], "failed")
    assert len(targets) == 1 and targets[0]["seed"] == 1234
    monkeypatch.setattr(generation.secrets, "randbits", lambda bits: 9876)
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=False, render=lambda row: tmp_path / "complete.wav",
    ))
    assert stored["rows"][0]["result"]["seed"] == 1234
    list(batch.generate_rows(
        tmp_path, stored, targets, use_new_seed=True, render=lambda row: tmp_path / "variant.wav",
    ))
    assert stored["rows"][0]["result"]["seed"] == 9876
