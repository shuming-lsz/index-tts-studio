import time
import wave

import pytest

from studio.engines import KOKORO, QWEN, QWEN_DESIGN, QWEN_LANGS, VOXCPM, QwenVoiceDesignEngine, VoxCPMEngine
from studio.generation import restore
from studio.voice_preview import MAX_SECONDS, render, sample_text


@pytest.mark.parametrize("studio", [KOKORO, QWEN], indirect=True)
def test_external_engine_sync_queue_and_history(studio):
    family = studio.tts.studio_model_family
    client = studio.local
    health = client.get("/api/v1/health").json()
    assert health["requires_reference_audio"] == (family == QWEN)
    assert not health["emotion_control"]
    if family == QWEN:
        ref = studio.root / "ref.wav"
        with wave.open(str(ref), "w") as file:
            file.setparams((1, 2, 16000, 0, "NONE", ""))
            file.writeframes(b"\x02\x00" * 800)
        data = {"text": "Bonjour tout le monde.", "lang": "FR",
                "prompt_audio_path": str(ref), "ref_text": "Hello world."}
        assert client.post("/api/v1/tts", data={"text": "No audio"}).status_code == 422
        assert client.post("/api/v1/tts", data={**data, "lang": "AR"}).status_code == 422
    else:
        data = {"text": "Hello world.", "voice": "am_michael", "duration_factor": "1.2"}
        assert client.post("/api/v1/tts", data={**data, "voice": "unlisted"}).status_code == 422
        assert client.post("/api/v1/tts", data={**data, "lang": "ZH"}).status_code == 422

    assert client.post("/api/v1/tts", data=data).status_code == 200
    assert client.post("/api/v1/tts", data={**data, "voice_avoid": "鼻音重"}).status_code == 422
    submitted = client.post("/api/v1/jobs", data=data)
    assert submitted.status_code == 202, submitted.text
    job_url = "/api/v1/jobs/" + submitted.json()["id"]
    for _ in range(50):
        job = client.get(job_url).json()
        if job["status"] in ("succeeded", "failed"):
            break
        time.sleep(.04)
    assert job["status"] == "succeeded", job
    assert client.get(job_url + "/audio").content.startswith(b"RIFF")
    assert len(studio.tts.calls) == 2
    for inference in studio.tts.calls:
        if family == KOKORO:
            assert inference["spk_audio_prompt"] is None
            assert inference["voice"] == "am_michael"
            assert inference["lang"] == "EN"
        else:
            assert inference["ref_text"] == "Hello world."
            assert inference["lang"] == "FR"

    from studio import history
    from studio.paths import data_root

    entries = history.recent(data_root(studio.root))
    assert len(entries) == 2
    for entry in entries:
        restored = restore(data_root(studio.root), entry["settings"], family, entry["text"], revision="a" * 40)
        assert restored["voice" if family == KOKORO else "ref_text"] == data["voice" if family == KOKORO else "ref_text"]


@pytest.mark.parametrize("studio", [VOXCPM, QWEN_DESIGN], indirect=True)
def test_voice_design_api_and_history(studio):
    client = studio.local
    family = studio.tts.studio_model_family
    accepts_reference = family == VOXCPM
    health = client.get("/api/v1/health").json()
    assert health["voice_description_supported"]
    assert health["accepts_reference_audio"] is accepts_reference
    assert not health["requires_reference_audio"] and not health["ref_text_supported"]
    assert health["languages"] == (["AUTO"] if accepts_reference else list(QWEN_LANGS))

    text = "你好，欢迎收听今天的节目。"
    description = "声音温暖，语速稍慢"
    voice_avoid = "鼻音重 尾音拖长"
    args = {"text": text, "voice_description": description, "voice_avoid": " 鼻音重  尾音拖长 ",
            "lang": "AUTO" if accepts_reference else "ZH"}
    assert client.post("/api/v1/tts", data={"text": text}).status_code == 422
    assert client.post("/api/v1/tts", data={"text": text, "voice_avoid": voice_avoid}).status_code == 422
    assert client.post("/api/v1/tts", data={**args, "voice_description": "x" * 501}).status_code == 422
    assert client.post("/api/v1/jobs", data={**args, "voice_avoid": "x" * 201}).status_code == 422
    assert client.post("/api/v1/tts", data=args).status_code == 200

    reference = studio.root / "voice.wav"
    with wave.open(str(reference), "w") as file:
        file.setparams((1, 2, 16000, 0, "NONE", ""))
        file.writeframes(b"\x02\x00" * 16000)
    with_reference = {**args, "prompt_audio_path": str(reference)}
    if not accepts_reference:
        for route in ("/api/v1/tts", "/api/v1/jobs"):
            assert client.post(route, data=with_reference).status_code == 422
    submitted = client.post("/api/v1/jobs", data=with_reference if accepts_reference else args)
    assert submitted.status_code == 202, submitted.text
    job_url = "/api/v1/jobs/" + submitted.json()["id"]
    for _ in range(50):
        job = client.get(job_url).json()
        if job["status"] in ("succeeded", "failed"):
            break
        time.sleep(.04)
    assert job["status"] == "succeeded", job
    assert studio.tts.calls[0]["spk_audio_prompt"] is None
    assert bool(studio.tts.calls[1]["spk_audio_prompt"]) is accepts_reference
    assert all(inference["voice_description"] == description for inference in studio.tts.calls)
    assert all(inference["voice_avoid"] == voice_avoid for inference in studio.tts.calls)

    from studio import history
    from studio.paths import data_root

    data = data_root(studio.root)
    settings = [entry["settings"] for entry in history.recent(data)]
    assert len(settings) == 2
    restored = [restore(data, item, family, text, revision="a" * 40) for item in settings]
    assert [bool(item["spk_audio_prompt"]) for item in restored] == [accepts_reference, False]
    assert all(item["voice_description"] == description for item in restored)
    assert all(item["voice_avoid"] == voice_avoid for item in restored)


@pytest.mark.parametrize("avoid", ["", "a breathy tone"])
def test_qwen_design_adapter_uses_one_voice_for_the_whole_script(tmp_path, avoid):
    from unittest.mock import Mock

    import numpy as np
    import soundfile as sf

    engine = object.__new__(QwenVoiceDesignEngine)
    engine.model = Mock()
    engine.model.generate_voice_design.return_value = ([np.full(800, 0.05, dtype=np.float32)], 24000)
    output = tmp_path / "result.wav"
    engine.infer(text="Bonjour. Je suis là.", lang="FR", output_path=output,
                 voice_description="  Voix calme  ", voice_avoid=avoid)
    engine.model.generate_voice_design.assert_called_once()
    options = engine.model.generate_voice_design.call_args.kwargs
    expected = "Voix calme Avoid these vocal traits: a breathy tone" if avoid else "Voix calme"
    assert (options["text"], options["language"], options["instruct"]) == ("Bonjour. Je suis là.", "French", expected)
    assert options["non_streaming_mode"]
    assert sf.info(output).samplerate == 24000


@pytest.mark.parametrize("family,language,seconds", [(QWEN_DESIGN, "FR", 12), (VOXCPM, "AUTO", 7)])
def test_voice_preview_uses_temporary_audio_and_limits_duration(tmp_path, family, language, seconds):
    from pathlib import Path
    from unittest.mock import Mock

    import numpy as np
    import soundfile as sf

    rate = 8000
    waveform = np.full(rate * seconds, 1024, dtype=np.int16)
    reference = None
    if family == VOXCPM:
        reference = tmp_path / "reference.wav"
        sf.write(reference, waveform, rate)

    def infer(*, output_path, **kwargs):
        assert Path(output_path).parent.parent == tmp_path
        sf.write(output_path, waveform, rate)
        return output_path

    tts = Mock(model_version=family, gr_progress=None)
    tts.infer.side_effect = infer
    preview = render(tts, tmp_path, text="", language=language, description="温柔  清晰",
                     voice_avoid=" 尾音  拖长 ", reference=reference)
    assert preview.seconds == min(seconds, MAX_SECONDS)
    assert preview.audio[0] == rate
    assert preview.audio[1][-1] == (0 if seconds > MAX_SECONDS else 1024)
    assert preview.description == "温柔 清晰"
    assert preview.voice_avoid == tts.infer.call_args.kwargs["voice_avoid"] == "尾音 拖长"
    assert preview.language == language
    assert tts.infer.call_args.kwargs["spk_audio_prompt"] == reference
    assert tts.infer.call_args.kwargs["text"] == sample_text(language)
    assert not list(tmp_path.glob("voice-preview-*"))


def test_voxcpm_adapter_uses_first_generated_voice_for_later_segments(tmp_path):
    import numpy as np
    import soundfile as sf

    class Model:
        def __init__(self):
            self.calls = []

        def generate(self, *, text, reference_wav_path, **kwargs):
            self.calls.append((text, reference_wav_path))
            if reference_wav_path:
                assert sf.info(reference_wav_path).frames
            return np.ones(24000, dtype=np.float32) * 0.05

    engine = object.__new__(VoxCPMEngine)
    engine.model = Model()
    output = tmp_path / "result.wav"
    engine.infer(text="第一句。第二句。", output_path=output, voice_description="年轻(低音)")
    first, second = engine.model.calls
    assert first == ("(年轻（低音）)第一句。", None)
    assert second[0] == "(年轻（低音）)第二句。"
    assert second[1].endswith("designed.wav")
    assert sf.info(output).samplerate == 48000

    engine.model.calls.clear()
    engine.infer(text="新台词。", output_path=tmp_path / "reference-mode.wav",
                 voice_avoid="尾音拖长(过于明显)", spk_audio_prompt=output)
    assert engine.model.calls[0][0] == "(避免以下声音特征：尾音拖长（过于明显）)新台词。"
    assert engine.model.calls[0][1].endswith("reference.wav")
