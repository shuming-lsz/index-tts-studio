# -*- coding: utf-8 -*-
from pathlib import Path


def test_srt_timestamp_formats_milliseconds():
    from studio.subtitles import srt_timestamp

    assert srt_timestamp(0) == "00:00:00,000"
    assert srt_timestamp(1.234) == "00:00:01,234"
    assert srt_timestamp(3661.5) == "01:01:01,500"


def test_segments_to_srt_numbers_and_skips_empty_text():
    from studio.subtitles import segments_to_srt

    srt = segments_to_srt([
        {"start": 0, "end": 1.234, "text": " 你好 "},
        {"start": 1.2, "end": 1.8, "text": "   "},
        {"start": 2, "end": 3, "text": "第二句"},
    ])
    assert "1\n00:00:00,000 --> 00:00:01,234\n你好\n" in srt
    assert "2\n00:00:02,000 --> 00:00:03,000\n第二句\n" in srt
    assert "   " not in srt


def test_generate_srt_calls_model_with_language_and_returns_segments(wav_factory, tmp_path):
    from studio.subtitles import generate_srt

    class FakeModel:
        def __init__(self):
            self.kwargs = None

        def transcribe(self, audio, **kwargs):
            self.kwargs = kwargs
            assert len(audio) > 0
            return {"language": "zh", "segments": [{"start": 0.0, "end": 0.25, "text": " 测试 "}]}

    ref = wav_factory(tmp_path / "a.wav", seconds=0.25)
    model = FakeModel()
    result = generate_srt(ref, language="ZH", model=model)
    assert model.kwargs["language"] == "zh"
    assert model.kwargs["fp16"] is False
    assert result["srt"].startswith("1\n00:00:00,000 --> 00:00:00,250")
    assert result["segments"] == [{"start": 0.0, "end": 0.25, "text": "测试"}]


def test_subtitle_endpoint_local_path_returns_and_saves_srt(studio, wav_factory, monkeypatch):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    seen = {}

    def fake_generate(path, *, language=None, **kwargs):
        seen["path"] = str(path)
        seen["language"] = language
        return {"srt": "1\n00:00:00,000 --> 00:00:00,300\n测试\n", "segments": [], "language": "zh"}

    monkeypatch.setattr(studio.api.studio_subtitles, "generate_srt", fake_generate)
    response = studio.local.post("/api/v1/subtitles", data={"audio_path": str(ref), "lang": "ZH"})
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["ok"] is True
    assert "测试" in payload["srt"]
    assert seen["language"] == "ZH"
    srt_path = Path(payload["saved_to"])
    assert srt_path.is_file() and srt_path.suffix == ".srt"
    assert "测试" in srt_path.read_text(encoding="utf-8")

    assert studio.local.post("/api/v1/subtitles", data={"audio_path": str(ref), "lang": "XX"}).status_code == 422
    assert studio.local.post("/api/v1/subtitles", data={}).status_code == 422
    blocked = studio.local.post("/api/v1/subtitles", data={"audio_path": str(ref)},
                                headers={"Origin": "https://evil.example"})
    assert blocked.status_code == 403


def test_subtitle_endpoint_accepts_upload(studio, wav_factory, monkeypatch):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    monkeypatch.setattr(
        studio.api.studio_subtitles, "generate_srt",
        lambda path, *, language=None, **kwargs: {"srt": "1\n00:00:00,000 --> 00:00:00,300\n上传\n", "segments": [], "language": "zh"},
    )
    response = studio.local.post(
        "/api/v1/subtitles",
        data={"lang": "ZH"},
        files={"audio": ("clip.wav", ref.read_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert "上传" in payload["srt"]
    assert payload["saved_to"] is None


def test_webui_wires_subtitle_button():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    assert "def make_subtitle(" in source
    assert "generate_result_subtitle, inputs=[result_path, result_language, result_transcript]" in source
    assert "status, text = make_subtitle(path, language, transcript)" in source
    assert "studio_subtitles.generate_srt(" in source



def test_script_subtitle_keeps_edited_words_and_uses_whisper_word_times(tmp_path, wav_factory):
    from studio.subtitles import generate_srt

    class Recognizer:
        def transcribe(self, audio, **kwargs):
            assert kwargs["word_timestamps"] is True
            return {"language": "zh", "segments": [{
                "start": 0.25, "end": 2.5, "text": "这里是小王。请报到。",
                "words": [{"word": "这里是小王。", "start": 0.25, "end": 0.9},
                          {"word": "请报到。", "start": 1.8, "end": 2.5}],
            }]}

    audio = wav_factory(tmp_path / "voice.wav", seconds=3)
    result = generate_srt(audio, language="ZH", model=Recognizer(), transcript="这里是小汪。请报到。")
    assert result["alignment"] == "script_aligned"
    assert "这里是小汪。" in result["srt"] and "小王" not in result["srt"]
    assert result["segments"][0]["start"] == 0.25
    assert result["segments"][1]["start"] == 1.8



def test_subtitle_api_accepts_french_and_auto(studio, wav_factory, monkeypatch):
    source = wav_factory(studio.root / "french.wav")
    received = []

    def generate(path, *, language=None, transcript=None):
        received.append((language, transcript))
        return {"srt": "Bonjour", "language": "fr"}

    monkeypatch.setattr(studio.api.studio_subtitles, "generate_srt", generate)
    for language in ("FR", "AUTO"):
        reply = studio.local.post("/api/v1/subtitles", data={
            "audio_path": str(source), "lang": language, "text": "Bonjour",
        })
        assert reply.status_code == 200, reply.text
    assert received == [("FR", "Bonjour"), (None, "Bonjour")]
