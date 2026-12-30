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
    assert "generate_result_subtitle, inputs=[result_path, result_language]" in source
    assert "status, text = make_subtitle(path, language)" in source
    assert "studio_subtitles.generate_srt(" in source
