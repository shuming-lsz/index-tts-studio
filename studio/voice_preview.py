"""Short, transient auditions for the voice design workbench."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import NamedTuple

import numpy as np
import soundfile as sf

from .engines import VOICE_DESIGN_MODELS, VOXCPM, languages, validate_voice_avoid, validate_voice_description
from .generation import resolve_seed
from .runtime import apply_seed, inference_slot
from .voice import require_audio

MAX_SECONDS = 10
MAX_TEXT = 160
SAMPLE_TEXT = {
    "ZH": "傍晚的风吹过树梢，街角的灯一盏盏亮了起来。我们慢慢走到河边，停下来听了一会儿水声。",
    "EN": "The evening breeze rustled through the trees, and the lights came on one by one. We walked down to the river and stopped to listen to the water.",
    "JA": "夕方の風が木々を揺らし、街角の明かりが一つずつともりました。私たちはゆっくり川辺へ歩き、水の音に耳を傾けました。",
    "ES": "Al caer la tarde, el viento movía los árboles. Nos acercamos despacio al río y nos quedamos un momento escuchando el agua.",
    "KO": "저녁 바람이 나뭇가지를 흔들고 골목의 불이 하나둘 켜졌습니다. 우리는 천천히 강가로 걸어가 물소리를 들었습니다.",
    "DE": "Der Abendwind strich durch die Bäume, und die ersten Lichter gingen an. Wir gingen zum Fluss hinunter und lauschten dem Wasser.",
    "FR": "Le vent du soir agitait les arbres et les lumières s'allumaient. Nous sommes descendus vers la rivière pour écouter le bruit de l'eau.",
    "RU": "Вечерний ветер качал деревья, и на улице зажигались фонари. Мы медленно подошли к реке и остановились послушать шум воды.",
    "PT": "O vento da tarde balançava as árvores, e as luzes começaram a acender. Caminhamos até o rio e paramos para ouvir a água.",
    "IT": "Il vento della sera muoveva gli alberi e le luci si accendevano. Siamo scesi verso il fiume e ci siamo fermati ad ascoltare l'acqua.",
}


class VoicePreview(NamedTuple):
    audio: tuple[int, np.ndarray]
    description: str
    language: str
    seed: int
    voice_avoid: str = ""

    @property
    def seconds(self) -> float:
        rate, samples = self.audio
        return len(samples) / rate


def sample_text(language: str) -> str:
    return SAMPLE_TEXT.get(language, SAMPLE_TEXT["ZH"])


def render(tts, temporary_root: Path, *, text, language, description, voice_avoid="", reference=None, progress=None) -> VoicePreview:
    model = tts.model_version
    if model not in VOICE_DESIGN_MODELS:
        raise ValueError("请先启用音色定制模型。")
    if language not in languages(model):
        raise ValueError("请选择当前模型支持的试听语言。")
    text = (text or "").strip() or sample_text(language)
    if len(text) > MAX_TEXT:
        raise ValueError(f"试听台词最多 {MAX_TEXT} 字符。")
    if reference:
        if model != VOXCPM:
            raise ValueError("请使用 VoxCPM2 进行参考音色定制。")
        require_audio(reference)
    description = validate_voice_description(description, reference)
    voice_avoid = validate_voice_avoid(voice_avoid)
    seed = resolve_seed(None)
    with tempfile.TemporaryDirectory(dir=temporary_root, prefix="voice-preview-") as directory:
        output = str(Path(directory) / "preview.wav")
        with inference_slot(tts, progress):
            apply_seed(seed)
            result = tts.infer(
                text=text, lang=language, voice_description=description,
                voice_avoid=voice_avoid, spk_audio_prompt=reference, output_path=output, studio_seed=seed,
            )
        if not result:
            raise ValueError("模型没有产生可试听的音频。")
        with sf.SoundFile(result) as audio:
            rate = audio.samplerate
            limit = rate * MAX_SECONDS
            samples = audio.read(limit, dtype="int16")
            if len(audio) > limit:
                fade = min(len(samples), rate // 25)
                if fade:
                    shape = (fade,) + (1,) * (samples.ndim - 1)
                    samples[-fade:] = samples[-fade:] * np.linspace(1, 0, fade).reshape(shape)
    if not samples.size:
        raise ValueError("模型没有产生可试听的音频。")
    return VoicePreview((rate, samples), description, language, seed, voice_avoid)
