# -*- coding: utf-8 -*-
import io
import time
import wave

import numpy as np


def tts_form(prompt_path, **overrides):
    data = {
        "text": "后期处理测试语音。",
        "prompt_audio_path": str(prompt_path),
        "lang": "ZH",
        "emotion_mode": "same",
    }
    data.update(overrides)
    return {k: v for k, v in data.items() if v is not None}


def wait_job(studio, job_id, timeout=6.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        job = studio.local.get("/api/v1/jobs/" + job_id).json()
        if job["status"] in ("succeeded", "failed", "canceled"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish: " + str(job_id))


def _write_silence_tone(path):
    import soundfile as sf

    sr = 16000
    data = np.zeros(sr * 2, dtype=np.float32)
    tone = (0.1 * np.sin(2 * np.pi * 220 * np.arange(sr // 2) / sr)).astype(np.float32)
    data[sr // 4:sr // 4 + tone.size] = tone
    sf.write(str(path), data, sr, subtype="PCM_16")
    return path, data


def test_postprocess_trim_and_normalize(tmp_path):
    import soundfile as sf
    from studio.audio_post import postprocess_wav

    path, original = _write_silence_tone(tmp_path / "a.wav")
    postprocess_wav(path, normalize=True, trim_silence=True)
    data, sr = sf.read(path)
    assert sr == 16000
    assert len(data) < len(original)
    assert len(data) >= sr // 2
    peak = float(np.max(np.abs(data)))
    assert abs(peak - 10 ** (-1.0 / 20.0)) < 0.01


def test_postprocess_defaults_do_nothing(tmp_path):
    import soundfile as sf
    from studio.audio_post import postprocess_wav

    path, original = _write_silence_tone(tmp_path / "b.wav")
    data_before, _ = sf.read(path)
    postprocess_wav(path)
    data_after, _ = sf.read(path)
    assert np.array_equal(data_before, data_after)


def test_sync_api_normalize_loudness_raises_peak(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    plain = studio.local.post("/api/v1/tts", data=tts_form(ref))
    assert plain.status_code == 200, plain.text
    normalized = studio.local.post("/api/v1/tts", data=tts_form(ref, normalize_loudness="true"))
    assert normalized.status_code == 200, normalized.text

    def peak(resp):
        with wave.open(io.BytesIO(resp.content)) as wf:
            frames = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
        return float(np.max(np.abs(frames)) / 32768.0)

    assert peak(plain) < 0.7
    assert 0.85 <= peak(normalized) <= 0.93


def test_async_job_applies_normalize_loudness(studio, wav_factory):
    ref = wav_factory(studio.root / "ref.wav", seconds=0.3)
    created = studio.local.post("/api/v1/jobs", data=tts_form(ref, normalize_loudness="true", trim_silence="true"))
    assert created.status_code == 202, created.text
    job = wait_job(studio, created.json()["id"])
    assert job["status"] == "succeeded", job
    audio = studio.local.get("/api/v1/jobs/" + job["id"] + "/audio")
    assert audio.status_code == 200
    with wave.open(io.BytesIO(audio.content)) as wf:
        frames = np.frombuffer(wf.readframes(wf.getnframes()), dtype=np.int16).astype(np.float32)
    assert float(np.max(np.abs(frames)) / 32768.0) >= 0.85
