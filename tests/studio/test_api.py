# -*- coding: utf-8 -*-
from pathlib import Path
from urllib.parse import unquote

import pytest
from fastapi import HTTPException


def tts_form(prompt_path, **overrides):
    data = {
        "text": "你好，这是一段测试语音。",
        "prompt_audio_path": str(prompt_path),
        "lang": "ZH",
        "emotion_mode": "same",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


def test_health_reports_runtime_and_loopback_state(studio):
    response = studio.local.get("/api/v1/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["model_version"] == "2.5-test"
    assert body["sample_rate"] == 22050
    assert body["languages"] == ["ZH", "EN", "JA", "AR", "ES"]
    assert body["api_key_required"] is False
    assert body["admin_local"] is True
    assert studio.remote.get("/api/v1/health").json()["admin_local"] is False


def test_admin_endpoints_only_allow_loopback(studio):
    assert studio.local.get("/api/v1/admin/keys").status_code == 200
    assert studio.remote.get("/api/v1/admin/keys").status_code == 403
    assert studio.remote.post("/api/v1/admin/keys", data={"name": "x"}).status_code == 403
    assert studio.remote.get("/api/v1/admin/output-settings").status_code == 403


def test_admin_writes_reject_cross_site_browser_requests(studio):
    evil = studio.local.post(
        "/api/v1/admin/keys", data={"name": "csrf"},
        headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"},
    )
    assert evil.status_code == 403
    assert studio.local.post(
        "/api/v1/admin/keys", data={"name": "csrf"}, headers={"Sec-Fetch-Site": "cross-site"},
    ).status_code == 403
    assert studio.local.get("/api/v1/admin/keys").json()["keys"] == []

    same_origin = studio.local.post(
        "/api/v1/admin/keys", data={"name": "same-origin"},
        headers={"Origin": "http://testserver", "Sec-Fetch-Site": "same-origin"},
    )
    assert same_origin.status_code == 200, same_origin.text


def test_api_key_lifecycle_guards_tts(studio, wav_factory):
    secret = "sk-pytest-key-123456"
    created = studio.local.post("/api/v1/admin/keys", data={"name": "pytest", "key": secret})
    assert created.status_code == 200, created.text
    payload = created.json()
    assert payload["secret"] == secret
    assert payload["auto_enabled"] is True
    key_id = payload["key"]["id"]
    assert payload["key"]["key_masked"] != secret
    assert studio.local.get("/api/v1/health").json()["api_key_required"] is True

    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    form = tts_form(ref)
    assert studio.local.post("/api/v1/tts", data=form).status_code == 401
    assert studio.local.post("/api/v1/tts", data=form, headers={"X-API-Key": "wrong-key"}).status_code == 401
    ok = studio.local.post("/api/v1/tts", data=form, headers={"X-API-Key": secret})
    assert ok.status_code == 200, ok.text

    listed = studio.local.get("/api/v1/admin/keys").json()
    assert listed["require_key"] is True
    assert listed["keys"][0]["use_count"] == 1

    disabled = studio.local.post(f"/api/v1/admin/keys/{key_id}/toggle", data={"enabled": "false"})
    assert disabled.status_code == 200
    assert studio.local.post("/api/v1/tts", data=form, headers={"X-API-Key": secret}).status_code == 401
    studio.local.post(f"/api/v1/admin/keys/{key_id}/toggle", data={"enabled": "true"})
    bearer = studio.local.post("/api/v1/tts", data=form, headers={"Authorization": "Bearer " + secret})
    assert bearer.status_code == 200

    deleted = studio.local.post(f"/api/v1/admin/keys/{key_id}/delete")
    assert deleted.status_code == 200
    assert deleted.json()["require_key"] is False
    assert studio.local.get("/api/v1/health").json()["api_key_required"] is False
    assert studio.local.post("/api/v1/tts", data=form).status_code == 200


def test_tts_success_writes_into_data_outputs_and_counts_stats(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    response = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert response.status_code == 200, response.text
    assert response.content[:4] == b"RIFF"
    assert response.headers["content-type"].startswith("audio/wav")
    assert float(response.headers["X-Indextts-Seconds"]) == pytest.approx(0.25, abs=0.03)
    assert float(response.headers["X-Indextts-Elapsed"]) >= 0
    saved = Path(unquote(response.headers["X-Indextts-File"]))
    assert saved.is_file()
    assert saved.parent == (studio.root / "data" / "outputs" / "未归档").resolve()

    assert len(studio.tts.calls) == 1
    call = studio.tts.calls[0]
    assert call["text"] == "你好，这是一段测试语音。"
    assert call["lang"] == "ZH"
    assert Path(call["spk_audio_prompt"]).read_bytes() == ref.read_bytes()
    assert call["emo_vector"] is None
    assert call["use_emo_text"] is False
    assert call["max_text_tokens_per_segment"] == 120

    stats = studio.local.get("/api/v1/stats").json()
    assert stats["requests_ok"] == 1
    assert stats["requests_failed"] == 0
    assert stats["recent"][-1]["chars"] == len("你好，这是一段测试语音。")
    assert stats["recent"][-1]["mode"] == "same"

    second = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert second.status_code == 200
    saved_second = Path(unquote(second.headers["X-Indextts-File"]))
    assert saved_second != saved
    assert len(list(saved.parent.glob("IndexTTS_*.wav"))) == 2



@pytest.mark.parametrize("endpoint", ["/api/v1/tts", "/api/v1/jobs"])
def test_reference_rejects_non_audio_even_with_audio_filename_and_mime(studio, endpoint, wav_factory):
    wav = wav_factory(studio.root / "valid.wav", seconds=0.3)
    fake_audio = ("not-a-recording.wav", b"This is a text document.", "audio/wav")

    response = studio.local.post(
        endpoint, data=tts_form(None), files={"prompt_audio": fake_audio},
    )
    assert response.status_code == 422
    assert "可读取的音频" in response.json()["detail"]

    response = studio.local.post(
        endpoint, data=tts_form(wav, emotion_mode="reference"), files={"emo_audio": fake_audio},
    )
    assert response.status_code == 422
    assert "可读取的音频" in response.json()["detail"]
    assert studio.tts.calls == []


def test_local_reference_path_must_also_contain_audio(studio):
    fake = studio.root / "unsupported.mp3"
    fake.write_bytes(b"This is not audio.")
    response = studio.local.post("/api/v1/tts", data=tts_form(fake))
    assert response.status_code == 422
    assert "prompt_audio_path" in response.json()["detail"]
    assert studio.tts.calls == []


def test_vector_mode_accepts_uploaded_audio_and_normalizes_vector(studio, wav_factory):
    ref = wav_factory(studio.root / "upload-src.wav", seconds=0.3)
    form = tts_form(ref, prompt_audio_path=None, emotion_mode="vector", emo_vector='{"happy": 1.0}')
    response = studio.local.post(
        "/api/v1/tts",
        data=form,
        files={"prompt_audio": ("ref.wav", ref.read_bytes(), "audio/wav")},
    )
    assert response.status_code == 200, response.text
    call = studio.tts.calls[-1]
    # FakeTTS.normalize_emo_vec halves the values, mirroring the WebUI's bias/scaling hook.
    assert call["emo_vector"] == [0.5, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert call["emo_audio_prompt"] is None
    assert Path(call["spk_audio_prompt"]).read_bytes() == ref.read_bytes()
    assert response.headers["X-Indextts-Prompt-Count"] == "1"


def test_parse_vector_accepts_array_object_and_csv():
    from studio.api import _parse_vector

    assert _parse_vector("[1, 0, 0, 0, 0, 0, 0, 0]") == [1.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert _parse_vector('{"sad": 0.4}') == [0.0, 0.0, 0.4, 0.0, 0.0, 0.0, 0.0, 0.0]
    assert _parse_vector("0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8")[0] == 0.1
    assert _parse_vector(None) is None
    with pytest.raises(HTTPException):
        _parse_vector("[1, 0, 0]")
    with pytest.raises(HTTPException):
        _parse_vector('{"nope": 1}')
    with pytest.raises(HTTPException):
        _parse_vector("[1, 0, 0, 0, 0, 0, 0, 2]")


def test_tts_rejects_invalid_inputs_without_calling_model(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    cases = [
        ({"text": ""}, "text"),
        ({"lang": "FR"}, "lang"),
        ({"duration_factor": "3.0"}, "duration_factor"),
        ({"emotion_mode": "vector"}, "emo_vector"),
        ({"emotion_mode": "reference"}, "emo_audio"),
        ({"emo_vector": "[1,0,0]"}, "exactly 8"),
        ({"prompt_audio_path": None}, "prompt_audio"),
    ]
    for overrides, needle in cases:
        response = studio.local.post("/api/v1/tts", data=tts_form(ref, **overrides))
        assert response.status_code == 422, (overrides, response.text)
        detail = response.json()["detail"]
        rendered = str(detail)
        assert needle.lower() in rendered.lower(), (overrides, rendered)
    assert studio.tts.calls == []


def test_generation_parameters_are_bounded_on_both_endpoints(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    cases = [
        ("top_k", "101"), ("top_k", "-1"),
        ("num_beams", "11"), ("temperature", "2.01"),
        ("length_penalty", "2.1"), ("repetition_penalty", "20.1"),
        ("max_mel_tokens", "1816"), ("max_mel_tokens", "49"),
        ("max_text_tokens_per_segment", "601"),
        ("emo_alpha", "1.1"), ("top_p", "-0.01"),
    ]
    for path in ("/api/v1/tts", "/api/v1/jobs"):
        for field, value in cases:
            response = studio.local.post(path, data=tts_form(ref, **{field: value}))
            assert response.status_code == 422, (path, field, value, response.text)
    assert studio.tts.calls == []
    assert studio.api._JOB_QUEUE.counts()["total"] == 0


def test_output_settings_admin_roundtrip_uses_data_directory(studio):
    response = studio.local.post(
        "/api/v1/admin/output-settings",
        data={"default_output_dir": "my_out", "default_output_format": "mp3"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["default_output_dir"] == "my_out"
    assert response.json()["default_output_format"] == "mp3"
    settings_file = studio.root / "data" / "studio-settings.json"
    assert settings_file.is_file()
    assert (studio.root / "data" / "my_out").is_dir()
    assert studio.local.get("/api/v1/admin/output-settings").json()["default_output_format"] == "mp3"


def test_output_root_plan_and_selective_move_from_admin(studio, wav_factory):
    from urllib.parse import unquote

    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    generated = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert generated.status_code == 200, generated.text
    original = Path(unquote(generated.headers["X-Indextts-File"]))
    assert original.parent.name == "未归档"
    options = {"default_output_dir": "new_output", "default_output_format": "wav"}
    plan = studio.local.post("/api/v1/admin/output-settings/plan", data=options)
    assert plan.status_code == 200, plan.text
    assert plan.json()["groups"][0]["name"] == "未归档"
    assert original.is_file() and not (studio.root / "data" / "new_output").exists()
    result = studio.local.post("/api/v1/admin/output-settings", data={
        **options, "old_output_root": plan.json()["source"], "old_output_action": "move",
        "old_output_groups": "未归档",
    })
    assert result.status_code == 200, result.text
    copied = studio.root / "data" / "new_output" / "未归档" / original.name
    assert copied.read_bytes() == generated.content and not original.exists()


def test_docs_and_admin_pages_render(studio):
    assert studio.local.get("/api/v1/docs").status_code == 200
    assert studio.local.get("/api/v1/admin").status_code == 200
