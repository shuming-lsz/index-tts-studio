from scripts import batch_tts
from studio import history


def test_cli_submits_multirole_csv_and_reference_emotion(studio, wav_factory, monkeypatch):
    first = wav_factory(studio.root / "one.wav", freq=220)
    second = wav_factory(studio.root / "two.wav", freq=330)
    emotion = wav_factory(studio.root / "emotion.wav", freq=440)
    script = studio.root / "episode.csv"
    script.write_text("编号,角色,台词,语言\n037,甲,第一句,ZH\n038,乙,Second line,EN\n", encoding="utf-8-sig")
    downloads = studio.root / "downloads"
    monkeypatch.setattr(batch_tts.requests, "Session", lambda: studio.local)
    code = batch_tts.main([
        str(script), "--role-prompt", f"甲={first}", "--role-prompt", f"乙={second}",
        "--emotion-mode", "reference", "--emo-audio", str(emotion), "--download-dir", str(downloads),
        "--base-url", "http://testserver",
    ])
    assert code == 0
    assert sorted(p.name for p in downloads.iterdir()) == ["台词_037.wav", "台词_038.wav"]
    a, b = studio.tts.calls
    assert a["spk_audio_prompt"] != b["spk_audio_prompt"]
    assert a["lang"] == "ZH" and b["lang"] == "EN"
    assert a["emo_audio_prompt"] == b["emo_audio_prompt"]
    found = history.search(studio.root / "data", project="episode", role="乙")
    assert len(found) == 1 and found[0]["row_id"] == "038"
