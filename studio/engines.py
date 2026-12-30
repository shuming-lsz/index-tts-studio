"""Engine-specific settings and optional inference adapters."""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

INDEX_MODELS = {"2", "2.5"}
QWEN = "qwen3-tts-0.6b"
QWEN_DESIGN = "qwen3-tts-1.7b-voicedesign"
KOKORO = "kokoro-82m"
VOXCPM = "voxcpm2"
VOICE_DESIGN_MODELS = frozenset({VOXCPM, QWEN_DESIGN})
MAX_VOICE_DESCRIPTION = 500
MAX_VOICE_AVOID = 200
MODEL_NAMES = {
    "2": "IndexTTS 2",
    "2.5": "IndexTTS 2.5",
    QWEN: "Qwen3-TTS 0.6B Base",
    QWEN_DESIGN: "Qwen3-TTS 1.7B VoiceDesign",
    KOKORO: "Kokoro-82M (CPU)",
    VOXCPM: "VoxCPM2",
}
QWEN_LANGS = {
    "ZH": "Chinese", "EN": "English", "JA": "Japanese", "ES": "Spanish",
    "KO": "Korean", "DE": "German", "FR": "French", "RU": "Russian",
    "PT": "Portuguese", "IT": "Italian",
}
KOKORO_VOICES = {
    "af_heart": "美式英语 · Heart",
    "am_michael": "美式英语 · Michael",
    "bf_emma": "英式英语 · Emma",
    "bm_george": "英式英语 · George",
}
_RUNTIME_DEPENDENCIES = {
    KOKORO: ("onnxruntime==1.22.1", "phonemizer==3.5.0", "espeakng-loader==0.2.4", "numpy==2.2.6"),
    QWEN: ("onnxruntime==1.22.1", "sox==1.5.0", "tokenizers==0.22.1",
           "huggingface-hub==0.35.0", "numpy==2.2.6"),
}
_ENGINE_PACKAGES = {
    QWEN: ("qwen-tts==0.1.1", "transformers==4.57.3", "accelerate==1.12.0"),
    VOXCPM: ("voxcpm==2.0.3",),
}
_RUNTIME_PROBES = {
    QWEN: "from qwen_tts import Qwen3TTSModel",
    KOKORO: "from studio.engines import _kokoro_phonemes; assert _kokoro_phonemes('Hello', 'en-us')",
    VOXCPM: "from voxcpm import VoxCPM; from transformers import LlamaTokenizerFast",
}


def model_name(model_id: str) -> str:
    return MODEL_NAMES.get(model_id, f"IndexTTS {model_id}")


def languages(model_id: str) -> tuple[str, ...]:
    if model_id == KOKORO:
        return ("EN",)
    if model_id in (QWEN, QWEN_DESIGN):
        return tuple(QWEN_LANGS)
    if model_id == VOXCPM:
        return ("AUTO",)
    if model_id == "2":
        return ("ZH", "EN")
    return ("ZH", "EN", "JA", "AR", "ES")


def runtime_path(store: Path, model_id: str) -> Path:
    if model_id == QWEN_DESIGN:
        model_id = QWEN
    return store / ".runtimes" / (model_id + "-1")


def runtime_ready(store: Path, model_id: str) -> bool:
    if model_id in INDEX_MODELS:
        return True
    path = runtime_path(store, model_id)
    module = "voxcpm" if model_id == VOXCPM else "onnxruntime"
    return (path / "ready").is_file() and (path / "site" / module).is_dir()


def install_runtime(store: Path, model_id: str) -> None:
    """Install into the model data directory instead of upgrading Studio's Python."""
    if model_id == QWEN_DESIGN:
        model_id = QWEN
    if runtime_ready(store, model_id):
        return
    path = runtime_path(store, model_id)
    path.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    env = dict(os.environ, PYTHONUTF8="1", PIP_DISABLE_PIP_VERSION_CHECK="1")
    if (store / ".windows-ca.pem").is_file():
        env.setdefault("PIP_CERT", str(store / ".windows-ca.pem"))
    with tempfile.TemporaryDirectory(dir=path, prefix="installer-") as temp:
        subprocess.run([sys.executable, "-m", "venv", temp], check=True, env=env, creationflags=flags)
        python = Path(temp) / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        pip = [str(python), "-m", "pip", "install", "--no-input", "--target", str(path / "site")]
        if dependencies := _RUNTIME_DEPENDENCIES.get(model_id):
            subprocess.run([*pip, "--upgrade", *dependencies], check=True, env=env, creationflags=flags)
        if packages := _ENGINE_PACKAGES.get(model_id):
            subprocess.run([*pip, "--upgrade", "--no-deps", *packages], check=True, env=env, creationflags=flags)
    probe = _RUNTIME_PROBES[model_id]
    probe_code = "import sys; sys.path.insert(0, sys.argv[1]); " + probe
    subprocess.run([sys.executable, "-c", probe_code, str(path / "site")],
                   cwd=Path(__file__).resolve().parents[1], check=True, env=env, creationflags=flags)
    (path / "ready").touch()


def create_engine(model_id: str, model_dir: Path, store: Path):
    if not runtime_ready(store, model_id):
        raise RuntimeError("缺少模型运行组件。请打开模型管理安装运行组件。")
    sys.path.insert(0, str(runtime_path(store, model_id) / "site"))
    engine = {
        KOKORO: KokoroEngine,
        QWEN: QwenEngine,
        QWEN_DESIGN: QwenVoiceDesignEngine,
        VOXCPM: VoxCPMEngine,
    }[model_id]
    return engine(model_dir)


def text_segments(text: str, limit: int = 180):
    for sentence in re.split(r"(?<=[。！？!?；;])\s*|(?<=\.)\s+|\n+", text.strip()):
        while len(sentence) > limit:
            stop = sentence.rfind(" ", 0, limit)
            stop = stop if stop > limit // 2 else limit
            yield sentence[:stop]
            sentence = sentence[stop:].lstrip()
        if sentence:
            yield sentence


def _save_audio(chunks, output_path, sample_rate):
    import numpy as np
    import soundfile as sf

    chunks = [np.asarray(chunk, dtype=np.float32).reshape(-1) for chunk in chunks if len(chunk)]
    if not chunks:
        raise ValueError("模型没有产生可用的语音。")
    audio = np.concatenate(chunks)
    sf.write(output_path, audio, sample_rate, subtype="PCM_16")
    return output_path


class QwenEngine:
    model_version = QWEN
    sample_rate = 24000
    gr_progress = None

    def __init__(self, model_dir):
        import torch
        from qwen_tts import Qwen3TTSModel

        self.device = "cuda:0" if torch.cuda.is_available() else "cpu"
        dtype = torch.float32 if self.device == "cpu" else (
            torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
        )
        self.model = Qwen3TTSModel.from_pretrained(
            str(model_dir), device_map=self.device, dtype=dtype, attn_implementation="sdpa", local_files_only=True,
        )

    def infer(self, *, text, spk_audio_prompt, output_path, lang="ZH", ref_text=None, **kwargs):
        import librosa

        transcript = (ref_text or "").strip() or None
        if transcript and librosa.get_duration(path=spk_audio_prompt) > 30:
            raise ValueError("提供参考录音原文时，请使用不超过 30 秒的录音。")
        waveform, rate = librosa.load(spk_audio_prompt, sr=None, mono=True, duration=None if transcript else 15)
        prompt = self.model.create_voice_clone_prompt(
            ref_audio=(waveform, rate), ref_text=transcript, x_vector_only_mode=not transcript,
        )
        chunks = []
        rate = self.sample_rate
        segments = list(text_segments(text))
        for i, segment in enumerate(segments):
            if self.gr_progress:
                self.gr_progress(i / max(1, len(segments)), "Qwen3-TTS 正在合成")
            wavs, rate = self.model.generate_voice_clone(
                text=segment, language=QWEN_LANGS[lang], voice_clone_prompt=prompt,
                non_streaming_mode=True, max_new_tokens=2048,
            )
            chunks.extend(wavs)
        return _save_audio(chunks, output_path, rate)


def _kokoro_phonemes(text: str, accent: str) -> str:
    import espeakng_loader
    from phonemizer import phonemize
    from phonemizer.backend.espeak.wrapper import EspeakWrapper

    EspeakWrapper.set_library(espeakng_loader.get_library_path())
    EspeakWrapper.set_data_path(espeakng_loader.get_data_path())
    phones = phonemize(text, language=accent, preserve_punctuation=True, with_stress=True,
                       tie=True, strip=True, language_switch="remove-flags")
    conversions = {"t͡ʃ": "ʧ", "d͡ʒ": "ʤ", "a͡ɪ": "I", "a͡ʊ": "W", "ɔ͡ɪ": "Y",
                   "o͡ʊ": "O", "ə͡ʊ": "Q", "e͡ɪ": "A", "ɚ": "əɹ"}
    for source, target in conversions.items():
        phones = phones.replace(source, target)
    return phones.replace("͡", "")


class KokoroEngine:
    model_version = KOKORO
    sample_rate = 24000
    device = "cpu"
    gr_progress = None

    def __init__(self, model_dir):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        self.session = ort.InferenceSession(
            str(model_dir / "onnx/model_quantized.onnx"), sess_options=options, providers=["CPUExecutionProvider"],
        )
        self.model_dir = model_dir

    def infer(self, *, text, output_path, voice="af_heart", duration_factor=1.0, **kwargs):
        import numpy as np

        if voice not in KOKORO_VOICES:
            raise ValueError("请选择 Kokoro 预设音色。")
        styles = np.fromfile(self.model_dir / f"voices/{voice}.bin", dtype="<f4").reshape(-1, 256)
        accent = "en-gb" if voice.startswith("b") else "en-us"
        chunks = []
        segments = list(text_segments(text))
        for i, segment in enumerate(segments):
            if self.gr_progress:
                self.gr_progress(i / max(1, len(segments)), "Kokoro 正在合成")
            phones = _kokoro_phonemes(segment, accent)
            tokens = self.tokenizer.encode(phones, add_special_tokens=False).ids
            limit = min(510, len(styles) - 1)
            if limit < 1:
                raise ValueError("Kokoro 音色文件内容不完整。")
            for index in range(0, len(tokens), limit):
                ids = tokens[index:index + limit]
                audio, *_ = self.session.run(None, {
                    "input_ids": np.asarray([[0, *ids, 0]], dtype=np.int64),
                    "style": styles[len(ids)][None, :],
                    "speed": np.asarray([1.0 / duration_factor], dtype=np.float32),
                })
                chunks.append(audio.reshape(-1))
        return _save_audio(chunks, output_path, self.sample_rate)


def validate_voice_description(description, reference) -> str:
    description = " ".join((description or "").split())
    if len(description) > MAX_VOICE_DESCRIPTION:
        raise ValueError(f"音色描述最多 {MAX_VOICE_DESCRIPTION} 字符。")
    if not description and not reference:
        raise ValueError("仅文字定制需要填写音色描述。")
    return description


def validate_voice_avoid(value) -> str:
    value = " ".join((value or "").split())
    if len(value) > MAX_VOICE_AVOID:
        raise ValueError(f"负面提示词最多 {MAX_VOICE_AVOID} 字符。")
    return value


def voice_design_instruction(description, reference, voice_avoid) -> str:
    description = validate_voice_description(description, reference)
    avoid = validate_voice_avoid(voice_avoid)
    if not avoid:
        return description
    if re.search(r"[\u3400-\u9fff]", description + avoid) and not re.search(r"[\u3040-\u30ff]", description + avoid):
        clause = f"避免以下声音特征：{avoid}"
    else:
        clause = f"Avoid these vocal traits: {avoid}"
    return f"{description} {clause}" if description else clause


class QwenVoiceDesignEngine(QwenEngine):
    model_version = QWEN_DESIGN

    def infer(self, *, text, output_path, lang="ZH", voice_description="", voice_avoid="", spk_audio_prompt=None, **kwargs):
        if spk_audio_prompt:
            raise ValueError("Qwen3-TTS VoiceDesign 使用文字描述，请清除参考录音。")
        instruction = voice_design_instruction(voice_description, None, voice_avoid)
        if self.gr_progress:
            self.gr_progress(0.05, "Qwen3-TTS VoiceDesign 正在合成")
        # A single call keeps one designed voice across sentences in the same result.
        wavs, rate = self.model.generate_voice_design(
            text=text, language=QWEN_LANGS[lang], instruct=instruction,
            non_streaming_mode=True, max_new_tokens=4096,
        )
        return _save_audio(wavs, output_path, rate)


class VoxCPMEngine:
    model_version = VOXCPM
    sample_rate = 48000
    gr_progress = None

    def __init__(self, model_dir):
        import torch
        from voxcpm import VoxCPM

        self.device = "cuda" if torch.cuda.is_available() else "cpu"
        try:
            self.model = VoxCPM.from_pretrained(
                str(model_dir), load_denoiser=False, local_files_only=True, optimize=False, device=self.device,
            )
        except torch.OutOfMemoryError as exc:
            raise RuntimeError("VoxCPM2 加载时显存不足。请释放显存后重启，或选择另一模型。") from exc
        self.sample_rate = self.model.tts_model.sample_rate

    def infer(self, *, text, output_path, voice_description="", voice_avoid="", spk_audio_prompt=None, **kwargs):
        import librosa
        import soundfile as sf

        instruction = voice_design_instruction(voice_description, spk_audio_prompt, voice_avoid)
        # The upstream API delimits a style instruction with ASCII parentheses.
        prefix = f"({instruction.translate(str.maketrans('()', '（）'))})" if instruction else ""
        segments = list(text_segments(text))
        chunks = []
        with tempfile.TemporaryDirectory(dir=Path(output_path).parent, prefix="vox-reference-") as directory:
            reference = None
            if spk_audio_prompt:
                waveform, rate = librosa.load(spk_audio_prompt, sr=16000, mono=True, duration=15)
                if waveform.size < 1600:
                    raise ValueError("参考录音太短，请使用清晰的单人录音。")
                reference = Path(directory) / "reference.wav"
                sf.write(reference, waveform, rate, subtype="PCM_16")
            for index, segment in enumerate(segments):
                if self.gr_progress:
                    self.gr_progress(index / len(segments), "VoxCPM2 正在合成")
                wave = self.model.generate(
                    text=prefix + segment, reference_wav_path=str(reference) if reference else None,
                    cfg_value=2.0, inference_timesteps=10,
                )
                chunks.append(wave)
                if not reference and len(segments) > 1 and len(wave) >= self.sample_rate // 2:
                    # Anchor later segments to the voice created in the first usable segment.
                    reference = Path(directory) / "designed.wav"
                    sf.write(reference, wave[: self.sample_rate * 12], self.sample_rate, subtype="PCM_16")
        return _save_audio(chunks, output_path, self.sample_rate)
