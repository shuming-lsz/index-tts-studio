import wave

import numpy as np
import pytest

from studio import audio_post, batch, script_tools


def test_project_glossary_only_invalidates_affected_lines(tmp_path, wav_factory):
    settings = {"format": "wav", "inference": {"lang": "ZH"}}
    first = batch.create(tmp_path, ["打开 GPT。", "打开 GPT4。"], settings, "0", 7, tmp_path,
                         project="剧集")
    second = batch.create(tmp_path, ["欢迎使用 GPT。"], settings, "0", 7, tmp_path, project="剧集")
    third = batch.create(tmp_path, ["GPT"], settings, "0", 7, tmp_path, project="另一项目")
    list(batch.generate_rows(tmp_path, first, first["rows"], use_new_seed=False,
                             render=lambda row: wav_factory(tmp_path / f"{row['id']}.wav")))
    script_tools.save_glossary(tmp_path, first, "GPT = 吉皮提")
    loaded = batch.load(tmp_path, first["id"])
    a, b = loaded["rows"]
    assert (a["text"], a["spoken_text"], a["status"]) == ("打开 GPT。", "打开 吉皮提。", "pending")
    assert b["status"] == "completed" and "spoken_text" not in b
    assert batch.load(tmp_path, second["id"])["rows"][0]["spoken_text"] == "欢迎使用 吉皮提。"
    assert "spoken_text" not in batch.load(tmp_path, third["id"])["rows"][0]
    with pytest.raises(ValueError, match="当前脚本不同"):
        batch.choose_take(tmp_path, loaded, a, a["result"]["path"])
    with pytest.raises(ValueError, match="重复"):
        script_tools.parse_glossary("GPT = 吉皮提\nGPT = 其他读法")


def test_per_line_options_and_review_state(tmp_path, wav_factory):
    settings = {"format": "wav", "inference": {"lang": "ZH", "use_emo_text": True}}
    item = batch.create(tmp_path, ["这是一句台词"], settings, "0", 7, tmp_path)
    row = item["rows"][0]
    options = script_tools.line_options(1.3, "happy", 0.4, 300)
    batch.set_line_options(row, options)
    snapshot, mode = script_tools.apply_line_options(settings, "0", row["line_options"])
    assert mode == "2" and snapshot["pause_ms"] == 300
    assert snapshot["inference"]["emo_vector"] == [1, 0, 0, 0, 0, 0, 0, 0]
    assert snapshot["inference"]["emo_alpha"] == 0.4 and not snapshot["inference"]["use_emo_text"]
    assert snapshot["inference"]["duration_factor"] == 1.3 and "duration_factor" not in settings["inference"]
    batch.review_row(row, "retake", "需要补录")
    assert batch.rows_to_run(item, [], "retake") == [row]
    path = wav_factory(tmp_path / "clip.wav", seconds=0.25, rate=16000)
    audio_post.postprocess_wav(path, pause_ms=300)
    with wave.open(str(path), "rb") as wav:
        assert wav.getnframes() == 8800
        wav.setpos(4000)
        assert wav.readframes(4800) == bytes(9600)
    list(batch.generate_rows(tmp_path, item, [row], use_new_seed=False, render=lambda _: path))
    assert row["review"] == {"state": "pending", "note": "需要补录"}


def test_srt_track_keeps_start_times_and_reports_duration(tmp_path, wav_factory):
    source = tmp_path / "original.srt"
    source.write_text(
        "037\n00:00:01,000 --> 00:00:02,000\n你好。\n\n"
        "040\n00:00:03,000 --> 00:00:03,100\n第二句。\n",
        encoding="utf-8-sig",
    )
    timeline = script_tools.read_srt(source)
    settings = {"format": "wav", "inference": {"lang": "ZH"}}
    item = batch.create(tmp_path, [row["text"] for row in timeline], settings, "0", 7, tmp_path, timeline=timeline)
    list(batch.generate_rows(tmp_path, item, item["rows"], use_new_seed=False,
                             render=lambda row: wav_factory(tmp_path / f"{row['id']}.wav", seconds=0.35)))
    preview, review = script_tools.build_track(tmp_path, item)
    assert preview.is_file() and review[1]["start"] == pytest.approx(0.35)
    track, positions = script_tools.build_track(tmp_path, item, timed=True)
    assert [entry["start"] for entry in positions] == [1.0, 3.0]
    assert positions[1]["flags"] == ["超时 0.25 秒"]
    with wave.open(str(track), "rb") as actual:
        rate = actual.getframerate()
        assert actual.readframes(rate) == bytes(rate * 2)
        assert any(actual.readframes(round(rate * 0.2)))
    assert "00:00:03,000 --> 00:00:03,100" in script_tools.timeline_srt(item)
    assert script_tools.inspect_audio(np.zeros(100), 100) == ["静音或电平很低"]
    assert script_tools.inspect_audio(np.ones(100), 100) == ["疑似削波"]
