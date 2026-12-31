import base64
import contextlib
import html
import io
import json
import os
import sys
import tempfile
import threading
import time
from functools import partial
from inspect import signature
from pathlib import Path

import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)

import pandas as pd

current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(current_dir)
sys.path.append(os.path.join(current_dir, "indextts"))

from studio import APP_NAME, APP_TITLE, __version__
from studio import batch as studio_batch
from studio import script_tools as studio_script
from studio import generation as studio_generation
from studio import history as studio_history
from studio import output as studio_out
from studio import output_migration as studio_output_migration
from studio import paths as studio_paths
from studio import voice as studio_voice
from studio import voice_preview as studio_voice_preview
from studio import audio_post as studio_audio_post
from studio import subtitles as studio_subtitles
from studio import folder_picker as studio_folder_picker
from studio.runtime import apply_seed, inference_slot
from studio.engines import (
    INDEX_MODELS, KOKORO, KOKORO_VOICES, MAX_VOICE_AVOID, MAX_VOICE_DESCRIPTION, MODEL_NAMES,
    QWEN, QWEN_DESIGN, QWEN_LANGS, VOICE_DESIGN_MODELS, VOXCPM, create_engine, languages, model_name,
    validate_voice_avoid, validate_voice_description,
)

# All user data (settings, API keys, presets, generated audio) lives in one
# configurable data directory instead of sitting next to the source files.
STUDIO_DATA_DIR = studio_paths.ensure_data_layout(current_dir)

import argparse
parser = argparse.ArgumentParser(
    description="IndexTTS WebUI",
    formatter_class=argparse.ArgumentDefaultsHelpFormatter,
)
parser.add_argument("--verbose", action="store_true", default=False, help="Enable verbose mode")
parser.add_argument("--port", type=int, default=7860, help="Port to run the web UI on")
parser.add_argument("--host", type=str, default="127.0.0.1", help="Host to run the web UI on (loopback only)")
parser.add_argument("--model_dir", type=str, help="Override the saved model directory")
parser.add_argument("--version", type=str, choices=tuple(MODEL_NAMES), help="Override the saved model family")
parser.add_argument("--fp16", action="store_true", default=False, help="Use FP16 for inference if available")
parser.add_argument("--deepspeed", action="store_true", default=False, help="Use DeepSpeed to accelerate if available")
parser.add_argument("--cuda_kernel", action="store_true", default=False, help="Use CUDA kernel for inference if available")
parser.add_argument("--accel", action="store_true", default=False, help="Use GPT2 acceleration engine if available")
parser.add_argument("--torch_compile", action="store_true", default=False, help="Use torch.compile to optimize s2mel if available")
parser.add_argument("--qwen_emo", action="store_true", default=False, help="Load QwenEmotion even on a low-VRAM GPU, where it is skipped by default")
parser.add_argument("--gui_seg_tokens", type=int, default=120, help="GUI: Max tokens per generation segment")
parser.add_argument("--share", action="store_true", default=False, help="Enable the sharing mode of Gradio WebUI for easier use on platforms such as Colab.")

cmd_args = parser.parse_args()

if cmd_args.host.strip().lower() not in ("127.0.0.1", "localhost", "::1"):
    parser.error(f"{APP_NAME} 只允许本机监听：--host 必须是 127.0.0.1、localhost 或 ::1。")

# Validate optional acceleration dependencies early, so missing extras fail
# at startup instead of halfway through inference.
def _require_optional_extra(flag_name, module_name, install_cmd):
    try:
        __import__(module_name)
    except ImportError:
        parser.error(
            f"--{flag_name} requires {module_name}, which is not installed. "
            f"Install it with: {install_cmd}"
        )

if cmd_args.accel:
    _require_optional_extra("accel", "flash_attn", "uv sync --extra accel")

if cmd_args.torch_compile:
    _require_optional_extra("torch_compile", "triton", "uv sync --extra torch_compile")

from studio.models import ModelManager
from studio.model_sessions import ModelSessions
from studio.model_ui import register_model_ui, run_setup

model_manager = ModelManager(Path(current_dir), STUDIO_DATA_DIR)

def enter_model_setup(error, *, model_missing=False):
    message = f"模型启动失败：{error}"[:420]
    if not model_missing or cmd_args.model_dir or cmd_args.version:
        model_manager.startup_error = message
    print(message, flush=True)
    if __name__ == "__main__":
        run_setup(model_manager, cmd_args.host, cmd_args.port)
    sys.exit(1)

try:
    model_choice = model_manager.startup(cmd_args.version, cmd_args.model_dir)
    cmd_args.version = model_choice.version
    cmd_args.model_dir = str(model_choice.path)
    if not model_manager.core_ready(model_choice.version, model_choice.path):
        raise ValueError("模型目录缺少必要的权重或配置。请在模型管理中下载，或检查指定的目录。")
except (OSError, ValueError) as exc:
    enter_model_setup(exc, model_missing=isinstance(exc, ValueError))

IS_V25 = cmd_args.version == "2.5"
IS_EXTERNAL = cmd_args.version not in INDEX_MODELS
IS_KOKORO = cmd_args.version == KOKORO
IS_QWEN = cmd_args.version == QWEN
IS_QWEN_DESIGN = cmd_args.version == QWEN_DESIGN
IS_VOXCPM = cmd_args.version == VOXCPM
HAS_VOICE_DESIGN = cmd_args.version in VOICE_DESIGN_MODELS
HAS_DURATION_CONTROL = IS_V25 or IS_KOKORO
HAS_LANGUAGE_MENU = IS_V25 or IS_EXTERNAL
ACTIVE_LANGUAGES = languages(cmd_args.version)
LANGUAGE_LABELS = {"AUTO": "自动", "ZH": "中文", "JA": "日本語", "AR": "العربية", "ES": "Español", **{
    key: value for key, value in QWEN_LANGS.items() if key not in {"ZH", "JA", "ES"}
}}

import gradio as gr
from indextts.utils.examples_downloader import ensure_examples_available
from indextts.utils.presets import list_presets, save_preset, load_preset, delete_preset, get_presets_dir, safe_preset_name
import indextts.utils.presets as _preset_store

# Upstream presets default to <repo>/outputs/presets; Studio keeps runtime data
# under STUDIO_DATA_DIR instead (see studio/paths.py).
_preset_store.PRESETS_DIRNAME = os.path.join(str(STUDIO_DATA_DIR), "outputs", "presets")
from tools.i18n.i18n import I18nAuto

if IS_V25:
    from indextts.infer_v2_5 import IndexTTS2
elif not IS_EXTERNAL:
    from indextts.infer_v2 import IndexTTS2

i18n = I18nAuto(language="Auto")
MODE = 'local'

# Download example audio files if missing
if not IS_EXTERNAL:
    ensure_examples_available()

LOW_VRAM_THRESHOLD_GB = 10.0


def detect_vram_gb():
    import torch

    if not torch.cuda.is_available():
        return None
    return torch.cuda.get_device_properties(0).total_memory / (1024 ** 3)


_vram_gb = detect_vram_gb()
LOW_VRAM = _vram_gb is not None and _vram_gb < LOW_VRAM_THRESHOLD_GB

HALF_PRECISION = cmd_args.fp16 or LOW_VRAM
emotion_weights = model_choice.path / "qwen0.6bemo4-merge" / "model.safetensors"
LOAD_QWEN_EMO = (cmd_args.qwen_emo or not LOW_VRAM) and emotion_weights.is_file()
if cmd_args.qwen_emo and not LOAD_QWEN_EMO:
    print(">> QwenEmotion weights missing. Install the official model using 模型管理.")

if LOW_VRAM and not IS_EXTERNAL:
    print(
        f">> {_vram_gb:.1f} GB VRAM detected (< {LOW_VRAM_THRESHOLD_GB:.0f} GB): "
        "enabling half precision"
        + ("" if LOAD_QWEN_EMO else " and skipping QwenEmotion")
    )
    if not LOAD_QWEN_EMO:
        print(">> Emotion control from a text description is unavailable; pass --qwen_emo to force it.")


def build_tts(use_accel=False, use_torch_compile=False):
    """Build an IndexTTS2 instance with the requested acceleration options."""
    import torch

    kwargs = dict(
        model_dir=cmd_args.model_dir,
        cfg_path=os.path.join(cmd_args.model_dir, "config.yaml"),
        use_deepspeed=cmd_args.deepspeed,
        use_cuda_kernel=cmd_args.cuda_kernel,
        use_accel=use_accel,
        use_torch_compile=use_torch_compile,
        use_qwen_emo=LOAD_QWEN_EMO,
    )
    if IS_V25:
        use_bf16 = HALF_PRECISION and torch.cuda.is_bf16_supported()
        if HALF_PRECISION and not use_bf16:
            print(">> BF16 is not supported on this device, falling back to full precision.")
        kwargs["use_bf16"] = use_bf16
    else:
        kwargs["use_fp16"] = HALF_PRECISION
    return IndexTTS2(**kwargs)


def build_primary_model():
    if IS_EXTERNAL:
        return create_engine(cmd_args.version, model_choice.path, model_manager.store)
    return build_tts(use_accel=cmd_args.accel, use_torch_compile=cmd_args.torch_compile)


try:
    sessions = ModelSessions(
        model_manager, model_choice, build_primary_model,
        runtime_options=[HALF_PRECISION, LOAD_QWEN_EMO, cmd_args.deepspeed, cmd_args.cuda_kernel,
                         cmd_args.accel, cmd_args.torch_compile],
    )
    tts = sessions.primary
except Exception as exc:
    # Release model tensors held by the failed constructor before serving setup.
    import traceback
    traceback.print_exc()
    startup_failure = str(exc)
else:
    startup_failure = None
if startup_failure is not None:
    enter_model_setup(startup_failure)
model_manager.running = model_choice
model_manager.sessions = sessions
# 支持的语言列表
LANGUAGES = {
    "中文": "zh_CN",
    "English": "en_US"
}
EMO_CHOICES_ALL = [i18n("与音色参考音频相同"),
                i18n("使用情感参考音频"),
                i18n("使用情感向量控制"),
                i18n("使用情感描述文本控制")]
EMO_CHOICES_OFFICIAL = EMO_CHOICES_ALL[:-1]  # skip experimental features
EMO_CHOICES_EXPERIMENTAL = EMO_CHOICES_ALL if LOAD_QWEN_EMO else EMO_CHOICES_OFFICIAL

os.makedirs(os.path.join(STUDIO_DATA_DIR, "outputs", "tasks"), exist_ok=True)
os.makedirs("prompts",exist_ok=True)

MAX_LENGTH_TO_USE_SPEED = 70
example_cases = []
with open("examples/cases.jsonl", "r", encoding="utf-8") as f:
    for line in f:
        line = line.strip()
        if not line:
            continue
        example = json.loads(line)
        if example.get("emo_audio",None):
            emo_audio_path = os.path.join("examples",example["emo_audio"])
        else:
            emo_audio_path = None

        case = [os.path.join("examples", example.get("prompt_audio", "sample_prompt.wav")),
                              EMO_CHOICES_ALL[example.get("emo_mode",0)],
                              example.get("text"),
                             emo_audio_path,
                             example.get("emo_weight",1.0),
                             example.get("emo_text",""),
                             example.get("emo_vec_1",0),
                             example.get("emo_vec_2",0),
                             example.get("emo_vec_3",0),
                             example.get("emo_vec_4",0),
                             example.get("emo_vec_5",0),
                             example.get("emo_vec_6",0),
                             example.get("emo_vec_7",0),
                             example.get("emo_vec_8",0),
                             ]
        # v2.5 needs the language per-example so ja/es/ar demos auto-select it
        if IS_V25:
            case.append(example.get("lang", "ZH"))
        example_cases.append(case)

def get_example_cases(include_experimental = False):
    if include_experimental and LOAD_QWEN_EMO:
        return example_cases  # show every example

    # exclude emotion control mode 3 (emotion from text description)
    return [x for x in example_cases if x[1] != EMO_CHOICES_ALL[3]]


def example_choice_items(include_experimental=False):
    """Dropdown choices for the quick-example picker: (label, index into example_cases)."""
    items = []
    for idx, case in enumerate(example_cases):
        if not include_experimental and case[1] == EMO_CHOICES_ALL[3]:
            continue
        text = str(case[2] or "").replace("\n", " ").strip()
        if len(text) > 28:
            text = text[:28] + "…"
        lang = str(case[14]) if IS_V25 and len(case) > 14 else ""
        label = f"{idx + 1:02d} · {lang} · {text}" if lang else f"{idx + 1:02d} · {text}"
        items.append((label, str(idx)))
    return items

def format_glossary_markdown():
    """将词汇表转换为Markdown表格格式"""
    if IS_V25 or not hasattr(tts, 'normalizer') or not tts.normalizer.term_glossary:
        return i18n("暂无术语")

    lines = [f"| {i18n('术语')} | {i18n('中文读法')} | {i18n('英文读法')} |"]
    lines.append("|---|---|---|")

    for term, reading in tts.normalizer.term_glossary.items():
        zh = reading.get("zh", "") if isinstance(reading, dict) else reading
        en = reading.get("en", "") if isinstance(reading, dict) else reading
        lines.append(f"| {term} | {zh} | {en} |")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Preset management
# ---------------------------------------------------------------------------

def _build_preset_data(
    emo_control_method,
    emo_weight,
    vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text,
    emo_random,
    do_sample,
    top_p,
    top_k,
    temperature,
    length_penalty,
    num_beams,
    repetition_penalty,
    max_mel_tokens,
    max_text_tokens_per_segment,
):
    """Collect all non-audio UI values into a dictionary for preset storage."""
    return {
        "emo_control_method": int(emo_control_method) if emo_control_method is not None else 0,
        "emo_weight": float(emo_weight) if emo_weight is not None else 0.65,
        "emo_vector": [
            float(v) if v is not None else 0.0
            for v in [vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8]
        ],
        "emo_text": emo_text or "",
        "emo_random": bool(emo_random),
        "advanced_params": {
            "do_sample": bool(do_sample),
            "top_p": float(top_p) if top_p is not None else 0.8,
            "top_k": int(top_k) if top_k is not None else 30,
            "temperature": float(temperature) if temperature is not None else 0.8,
            "length_penalty": float(length_penalty) if length_penalty is not None else 0.0,
            "num_beams": int(num_beams) if num_beams is not None else 3,
            "repetition_penalty": float(repetition_penalty) if repetition_penalty is not None else 10.0,
            "max_mel_tokens": int(max_mel_tokens) if max_mel_tokens is not None else 1500,
            "max_text_tokens_per_segment": int(max_text_tokens_per_segment)
            if max_text_tokens_per_segment is not None else 120,
        },
    }


def on_preset_save(
    name,
    prompt_audio,
    emo_control_method,
    emo_ref_path,
    emo_weight,
    vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text,
    emo_random,
    do_sample,
    top_p,
    top_k,
    temperature,
    length_penalty,
    num_beams,
    repetition_penalty,
    max_mel_tokens,
    max_text_tokens_per_segment,
    description=None,
    avoid=None,
):
    """Save the current UI state as a named preset."""
    name = name.strip() if name else ""
    if not name:
        gr.Warning(i18n("音色档案名称不能为空"))
        # Callers index this result (`confirm_save_preset_from_modal` reads
        # `result[0]`/`result[1]`), so EVERY path has to return two updates. A bare
        # `gr.update()` is gradio's "skip" sentinel -- a plain dict -- and indexing
        # it raises `KeyError: 0`.
        return gr.update(), gr.update()

    data = _build_preset_data(
        emo_control_method, emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text, emo_random,
        do_sample, top_p, top_k, temperature,
        length_penalty, num_beams, repetition_penalty,
        max_mel_tokens, max_text_tokens_per_segment,
    )

    validate_generation_audio(prompt_audio, emo_ref_path)
    existed = name in list_presets()
    try:
        if description or avoid:
            data["voice_description"] = validate_voice_description(description, True)
            data["voice_avoid"] = validate_voice_avoid(avoid)
        save_preset(name, data, prompt_audio=prompt_audio, emo_audio=emo_ref_path)
        _sync_preset_prompt_material(name, prompt_audio)
        msg = i18n("音色档案名称已存在，已覆盖") if existed else i18n("音色档案已保存")
        gr.Info(msg, duration=2)
    except Exception as e:
        gr.Error(f"{i18n('加载音色档案失败')}: {e}")
        return gr.update(), gr.update()

    names = list_presets()
    saved_name = safe_preset_name(name)
    return (
        preset_dropdown_update(names, saved_name, synthesis=True),
        preset_dropdown_update(names, saved_name),
    )


def on_preset_load(name):
    """Load a preset and return updates for all relevant UI components.

    The early-exit paths below return gradio's "skip" sentinel (a bare
    `gr.update()`), NOT `{}`. This handler drives multi-output events, and gradio
    wraps a lone non-tuple value into a one-element list, so an empty dict fails
    its output-arity check with "didn't return enough output values". The
    sentinel, by contrast, is expanded to skip every output.
    """
    if not name:
        return gr.update()

    data = load_preset(name)
    if data is None:
        gr.Warning(i18n("音色档案不存在"))
        return gr.update()

    try:
        emo_method = int(data.get("emo_control_method", 0))
        is_experimental = emo_method == 3

        # Resolve audio paths; warn if files are missing.
        prompt_path = data.get("prompt_audio", "") or None
        emo_path = data.get("emo_audio", "") or None
        missing = []
        if prompt_path and not os.path.exists(prompt_path):
            missing.append("prompt")
            prompt_path = None
        if emo_path and not os.path.exists(emo_path):
            missing.append("emotion")
            emo_path = None
        if missing:
            gr.Warning(i18n("参考音频文件缺失，已跳过"))

        emo_weight_value = data.get("emo_weight", 0.65)
        emo_vec = data.get("emo_vector", [0.0] * 8)
        emo_text_value = data.get("emo_text", "")
        emo_random_value = data.get("emo_random", False)
        advanced = data.get("advanced_params", {})

        # Ensure the emotion vector has 8 elements.
        if len(emo_vec) < 8:
            emo_vec = emo_vec + [0.0] * (8 - len(emo_vec))
        elif len(emo_vec) > 8:
            emo_vec = emo_vec[:8]

        # Update the radio choices when loading an experimental preset.
        emo_choices = EMO_CHOICES_EXPERIMENTAL if is_experimental else EMO_CHOICES_OFFICIAL
        if emo_method >= len(emo_choices):
            gr.Warning(i18n("该音色档案使用了情感描述文本控制，当前显存不足未加载该模型，已重置为默认方式"))
            emo_method = 0
            is_experimental = False
            emo_choices = EMO_CHOICES_OFFICIAL

        return {
            experimental_checkbox: gr.update(value=is_experimental),
            emo_control_method: gr.update(choices=emo_choices, value=emo_choices[emo_method]),
            prompt_audio: gr.update(value=prompt_path),
            emo_upload: gr.update(value=emo_path),
            emo_weight: gr.update(value=emo_weight_value),
            vec1: gr.update(value=emo_vec[0]),
            vec2: gr.update(value=emo_vec[1]),
            vec3: gr.update(value=emo_vec[2]),
            vec4: gr.update(value=emo_vec[3]),
            vec5: gr.update(value=emo_vec[4]),
            vec6: gr.update(value=emo_vec[5]),
            vec7: gr.update(value=emo_vec[6]),
            vec8: gr.update(value=emo_vec[7]),
            emo_text: gr.update(value=emo_text_value),
            emo_random: gr.update(value=emo_random_value),
            do_sample: gr.update(value=advanced.get("do_sample", True)),
            top_p: gr.update(value=advanced.get("top_p", 0.8)),
            top_k: gr.update(value=advanced.get("top_k", 30)),
            temperature: gr.update(value=advanced.get("temperature", 0.8)),
            length_penalty: gr.update(value=advanced.get("length_penalty", 0.0)),
            num_beams: gr.update(value=advanced.get("num_beams", 3)),
            repetition_penalty: gr.update(value=advanced.get("repetition_penalty", 10.0)),
            max_mel_tokens: gr.update(value=advanced.get("max_mel_tokens", 1500)),
            max_text_tokens_per_segment: gr.update(
                value=advanced.get("max_text_tokens_per_segment", 120)
            ),
        }
    except Exception as e:
        gr.Error(f"{i18n('加载音色档案失败')}: {e}")
        return gr.update()


def on_preset_delete(name, synthesis_name=None):
    """Delete the selected preset and refresh the dropdown."""
    if not name:
        gr.Warning(i18n("请选择音色档案"))
        return gr.update()

    if delete_preset(name):
        gr.Info(i18n("音色档案已删除"), duration=2)
    else:
        gr.Warning(i18n("音色档案不存在"))

    names = list_presets()
    return preset_dropdown_update(names, synthesis_name, synthesis=True), preset_dropdown_update(names, "")


def update_save_preset_button(prompt_audio):
    """Enable the save button only when a voice reference audio is uploaded."""
    return gr.update(interactive=bool(prompt_audio))


def format_preset_details(name):
    """Render a preset's parameters as a Markdown table for the management tab."""
    if not name:
        return i18n("请选择要管理的音色档案")

    data = load_preset(name)
    if data is None:
        return i18n("音色档案不存在")

    try:
        emo_method = int(data.get("emo_control_method", 0))
        emo_label = EMO_CHOICES_ALL[emo_method] if 0 <= emo_method < len(EMO_CHOICES_ALL) else i18n("未知")
        emo_weight = data.get("emo_weight", 0.0)
        emo_vec = data.get("emo_vector", [0.0] * 8)
        emo_text = data.get("emo_text", "") or i18n("无")
        emo_random = data.get("emo_random", False)
        advanced = data.get("advanced_params", {})
        prompt_path = data.get("prompt_audio", "") or i18n("无")
        emo_path = data.get("emo_audio", "") or i18n("无")

        lines = [
            f"### {i18n('音色档案详情')}: {name}",
            "",
            f"| {i18n('属性')} | {i18n('值')} |",
            "|---|---|",
            f"| {i18n('名称')} | {name} |",
        ]
        for field, label in (("voice_description", "音色描述"), ("voice_avoid", "负面提示词")):
            if value := data.get(field):
                value = html.escape(" ".join(value.split())).replace("|", "&#124;")
                lines.append(f"| {label} | {value} |")
        lines.extend([
            f"| {i18n('情感控制方式')} | {emo_label} |",
            f"| {i18n('情感权重')} | {emo_weight} |",
            f"| {i18n('情感随机采样')} | {'On' if emo_random else 'Off'} |",
            f"| 音色素材库 | {len(studio_voice.sorted_items(os.path.join(get_presets_dir(), safe_preset_name(name))))} 条 |",
            f"| {i18n('音色音频')} | `{prompt_path}` |",
            f"| {i18n('情感音频')} | `{emo_path}` |",
            "",
            f"**{i18n('情感向量')}**: `[{', '.join(str(round(v, 2)) for v in emo_vec)}]`",
            "",
            f"**{i18n('情感描述文本')}**: {emo_text}",
            "",
            f"**{i18n('高级生成参数设置')}**:",
            "",
        ])
        for key, value in advanced.items():
            lines.append(f"- `{key}`: {value}")
        return "\n".join(lines)
    except Exception as e:
        return f"{i18n('加载音色档案失败')}: {e}"


def preset_choices(names, *, synthesis=False):
    empty_label = "手动上传或录制" if synthesis else "未选择档案"
    return [(empty_label, "")] + names


def preset_dropdown_update(names, selected, *, synthesis=False, preserve=False):
    properties = {"choices": preset_choices(names, synthesis=synthesis), "interactive": bool(names)}
    if not preserve or (selected and selected not in names):
        properties["value"] = selected if selected in names else ""
    return gr.update(**properties)


def refresh_preset_choices(synthesis_name=None, manage_name=None):
    names = list_presets()
    return (
        preset_dropdown_update(names, synthesis_name, synthesis=True, preserve=True),
        preset_dropdown_update(names, manage_name, preserve=manage_name is not None),
    )


def preferred_synthesis_preset(names, previous):
    candidates = [previous] + names if previous in names else names
    for name in dict.fromkeys(candidates):
        try:
            reference = (load_preset(name) or {}).get("prompt_audio")
            if reference and os.path.isfile(reference):
                return name
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return ""


def _format_preset_preview(
    prompt_audio,
    emo_control_method,
    emo_ref_path,
    emo_weight,
    vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text,
    emo_random,
    do_sample,
    top_p,
    top_k,
    temperature,
    length_penalty,
    num_beams,
    repetition_penalty,
    max_mel_tokens,
    max_text_tokens_per_segment,
):
    """Format the current UI state as a Markdown preview for the save modal."""
    emo_label = EMO_CHOICES_ALL[emo_control_method] if 0 <= emo_control_method < len(EMO_CHOICES_ALL) else i18n("未知")
    vec = [float(v) for v in [vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8]]
    prompt_label = os.path.basename(prompt_audio) if prompt_audio else i18n("无")
    emo_label_audio = os.path.basename(emo_ref_path) if emo_ref_path else i18n("无")

    lines = [
        f"**{i18n('情感控制方式')}**: {emo_label}",
        f"**{i18n('情感权重')}**: {emo_weight}",
        f"**{i18n('情感随机采样')}**: {'On' if emo_random else 'Off'}",
        f"**{i18n('音色音频')}**: `{prompt_label}`",
        f"**{i18n('情感音频')}**: `{emo_label_audio}`",
        "",
        f"**{i18n('情感向量')}**: `[{', '.join(str(round(v, 2)) for v in vec)}]`",
        f"**{i18n('情感描述文本')}**: {emo_text or i18n('无')}",
        "",
        f"**{i18n('高级生成参数设置')}**:",
        f"- do_sample: {do_sample}",
        f"- top_p: {top_p}",
        f"- top_k: {top_k}",
        f"- temperature: {temperature}",
        f"- length_penalty: {length_penalty}",
        f"- num_beams: {num_beams}",
        f"- repetition_penalty: {repetition_penalty}",
        f"- max_mel_tokens: {max_mel_tokens}",
        f"- max_text_tokens_per_segment: {max_text_tokens_per_segment}",
    ]
    return "\n".join(lines)


def open_save_preset_modal(
    prompt_audio,
    emo_control_method,
    emo_ref_path,
    emo_weight,
    vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text,
    emo_random,
    do_sample,
    top_p,
    top_k,
    temperature,
    length_penalty,
    num_beams,
    repetition_penalty,
    max_mel_tokens,
    max_text_tokens_per_segment,
):
    """Open the save-preset modal and populate the preview."""
    preview = _format_preset_preview(
        prompt_audio, emo_control_method, emo_ref_path, emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text, emo_random,
        do_sample, top_p, top_k, temperature,
        length_penalty, num_beams, repetition_penalty,
        max_mel_tokens, max_text_tokens_per_segment,
    )
    return (
        gr.update(visible=True),
        gr.update(value=preview),
        gr.update(value=""),
    )


def confirm_save_preset_from_modal(
    name,
    prompt_audio,
    emo_control_method,
    emo_ref_path,
    emo_weight,
    vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text,
    emo_random,
    do_sample,
    top_p,
    top_k,
    temperature,
    length_penalty,
    num_beams,
    repetition_penalty,
    max_mel_tokens,
    max_text_tokens_per_segment,
    description=None,
    avoid=None,
):
    """Save the preset and close the modal."""
    result = on_preset_save(
        name,
        prompt_audio,
        emo_control_method,
        emo_ref_path,
        emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text,
        emo_random,
        do_sample,
        top_p,
        top_k,
        temperature,
        length_penalty,
        num_beams,
        repetition_penalty,
        max_mel_tokens,
        max_text_tokens_per_segment,
        description,
        avoid,
    )
    return (
        gr.update(visible=False),  # modal
        result[0],  # load_preset_dropdown
        result[1],  # manage_preset_dropdown
    )


def close_save_preset_modal():
    """Close the save-preset modal without saving."""
    return gr.update(visible=False)


def current_model_version():
    return getattr(tts, "model_version", None) or cmd_args.version


def validate_generation_audio(prompt, emotion):
    for label, path in (("参考音色", prompt), ("情感参考音频", emotion)):
        if path:
            try:
                studio_voice.require_audio(path)
            except ValueError as exc:
                raise gr.Error(f"{label}：{exc}") from exc


def generation_request(
    emo_control_method, prompt, _text, lang_choice,
    emo_ref_path, emo_weight, vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
    emo_text, emo_random, max_text_tokens_per_segment, duration_factor,
    output_format, custom_output_dir, seed, normalize_loudness, trim_silence,
    do_sample, top_p, top_k, temperature, length_penalty, num_beams, repetition_penalty, max_mel_tokens,
    ref_text=None, builtin_voice=None, voice_design_mode=None, voice_description=None, voice_avoid=None,
    *, voice_preset=None,
):
    if HAS_VOICE_DESIGN:
        if IS_QWEN_DESIGN or voice_design_mode == "description":
            prompt = None
        elif not prompt:
            raise gr.Error("请先上传、录制或选择参考音色，或切换到「仅文字」。")
        try:
            voice_description = validate_voice_description(voice_description, prompt)
            voice_avoid = validate_voice_avoid(voice_avoid)
        except ValueError as exc:
            raise gr.Error(str(exc)) from exc
    elif not prompt and not IS_KOKORO:
        raise gr.Error("请先上传、录制或选择参考音色。")
    mode = 0 if IS_EXTERNAL else int(getattr(emo_control_method, "value", emo_control_method) or 0)
    emotion = emo_ref_path if mode == 1 else None
    validate_generation_audio(prompt, emotion)
    vector = None
    if mode == 2:
        vector = list(tts.normalize_emo_vec([vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8], apply_bias=True))
    inference = dict(
        spk_audio_prompt=prompt,
        emo_audio_prompt=emotion,
        emo_alpha=float(emo_weight), emo_vector=vector, use_emo_text=mode == 3,
        emo_text=emo_text or None, use_random=bool(emo_random),
        max_text_tokens_per_segment=int(max_text_tokens_per_segment),
        do_sample=bool(do_sample), top_p=float(top_p), top_k=int(top_k) or None,
        temperature=float(temperature), length_penalty=float(length_penalty),
        num_beams=int(num_beams), repetition_penalty=float(repetition_penalty),
        max_mel_tokens=int(max_mel_tokens),
    )
    if HAS_LANGUAGE_MENU:
        inference["lang"] = lang_choice if lang_choice in ACTIVE_LANGUAGES else ACTIVE_LANGUAGES[0]
    if HAS_DURATION_CONTROL:
        inference["duration_factor"] = float(duration_factor)
    if IS_EXTERNAL:
        inference = {
            "spk_audio_prompt": None if IS_KOKORO else prompt,
            "lang": inference["lang"],
            "duration_factor": inference.get("duration_factor", 1.0),
        }
        if IS_KOKORO:
            inference["voice"] = builtin_voice or next(iter(KOKORO_VOICES))
        elif HAS_VOICE_DESIGN:
            inference["voice_description"] = voice_description
            inference["voice_avoid"] = voice_avoid
        else:
            inference["ref_text"] = (ref_text or "").strip() or None
    try:
        snapshot = studio_generation.capture(
            STUDIO_DATA_DIR, current_model_version(), inference,
            output_format, normalize_loudness, trim_silence, revision=model_choice.history_revision,
        )
    except (OSError, ValueError) as exc:
        raise gr.Error("保存生成设置失败：" + str(exc)) from exc
    if voice_preset and (snapshot["reference"] or IS_QWEN_DESIGN) and voice_preset in list_presets():
        snapshot["voice_preset"] = voice_preset
    return snapshot, str(mode), int(seed) if seed is not None else -1, custom_output_dir


def render_saved_generation(snapshot, mode, seed, text, output_dir, progress, *, source="ui", line_id=None,
                            destination=None, spoken_text=None, **metadata):
    if spoken_text and spoken_text != text:
        metadata["spoken_text"] = spoken_text
    def archive(saved):
        try:
            studio_generation.record(
                STUDIO_DATA_DIR, source=source, text=text, mode=mode, output=saved,
                seed=seed, snapshot=snapshot, **metadata,
            )
        except (OSError, TypeError, ValueError) as exc:
            print("[Studio] history write failed: " + repr(exc), flush=True)
            gr.Warning("音频已保存，写入生成历史时出错。")

    if destination is not None:
        with studio_out.OUTPUT_LOCK:
            destination = studio_out.relocated_path(STUDIO_DATA_DIR, destination)
            if destination.is_file():
                archive(destination)
                return str(destination)
    if not str(text or "").strip():
        raise gr.Error("请输入要合成的文本。")
    try:
        infer_kwargs = studio_generation.restore(
            STUDIO_DATA_DIR, snapshot, current_model_version(), spoken_text or text,
            revision=model_choice.history_revision,
        )
        fmt = snapshot["format"]
    except (KeyError, TypeError, OSError, ValueError) as exc:
        raise gr.Error("无法开始生成：" + str(exc)) from exc

    if infer_kwargs.get("use_emo_text") and not LOAD_QWEN_EMO:
        raise gr.Error("这次生成使用情感描述文本，请启用 QwenEmotion 后再试。")
    temporary_root = STUDIO_DATA_DIR / "outputs" / "gradio_tmp"
    with tempfile.TemporaryDirectory(dir=temporary_root, prefix="synth_") as directory:
        infer_kwargs["output_path"] = str(Path(directory) / "result.wav")
        with inference_slot(tts, progress):
            apply_seed(seed)
            output = tts.infer(**infer_kwargs, verbose=cmd_args.verbose)
        if not output or not os.path.isfile(output):
            raise gr.Error("生成失败：没有产生 WAV 文件。")
        pause_ms = snapshot.get("pause_ms", 0)
        if snapshot["normalize_loudness"] or snapshot["trim_silence"] or pause_ms:
            try:
                studio_audio_post.postprocess_wav(
                    output, normalize=snapshot["normalize_loudness"], trim_silence=snapshot["trim_silence"],
                    pause_ms=pause_ms,
                )
            except Exception as exc:
                raise gr.Error("音频后期处理失败：" + str(exc)) from exc
        with studio_out.OUTPUT_LOCK:
            try:
                saved = destination or studio_out.make_output_path(
                    STUDIO_DATA_DIR, output_dir, fmt, voice_preset=snapshot.get("voice_preset"), line_id=line_id,
                )
                studio_out.export_audio_atomic(output, saved, fmt)
            except Exception as exc:
                raise gr.Error("输出文件保存失败：" + str(exc)) from exc
            archive(saved)
    return str(saved)


def generate_from_inputs(values, progress, *, voice_preset=None):
    text = values[2]
    if not str(text or "").strip():
        raise gr.Error("请输入要合成的文本。")
    snapshot, mode, requested_seed, output_dir = generation_request(*values, voice_preset=voice_preset)
    seed = studio_generation.resolve_seed(requested_seed)
    output = render_saved_generation(snapshot, mode, seed, text, output_dir, progress)
    return output, seed, snapshot["inference"].get("lang")


def gen_single(emo_control_method, prompt, text, lang_choice,
               emo_ref_path, emo_weight, vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
               emo_text, emo_random, max_text_tokens_per_segment=120, duration_factor=1.0,
               output_format="wav", custom_output_dir="", seed=-1,
               normalize_loudness=False, trim_silence=False, *args, progress=gr.Progress()):
    """Keep the original two-output Gradio endpoint available."""
    values = (
        emo_control_method, prompt, text, lang_choice,
        emo_ref_path, emo_weight, vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text, emo_random, max_text_tokens_per_segment, duration_factor,
        output_format, custom_output_dir, seed, normalize_loudness, trim_silence, *args,
    )
    saved, _, _ = generate_from_inputs(values, progress)
    preview = output_audio.move_resource_to_block_cache(saved)
    return gr.update(value=preview, visible=True), gr.update(value=saved)


def generation_progress(progress):
    def report(value, desc=None):
        if value < 0.1:
            label = "正在准备音色"
        elif value < 0.2:
            label = "正在处理文本"
        elif value < 0.9:
            label = "正在合成语音"
        else:
            label = "正在保存音频"
        progress(value, desc=label)
    return report


def result_updates(saved, seed, language, *, transcript, replay=False):
    with studio_out.OUTPUT_LOCK:
        saved = str(studio_out.relocated_path(STUDIO_DATA_DIR, saved))
        preview = output_audio.move_resource_to_block_cache(saved)
    status = "已按原设置生成" if replay else "音频已保存"
    return (
        gr.update(value=preview, visible=True), gr.update(value=saved),
        gr.update(value=preview), gr.update(visible=True),
        f"{status} · seed {seed}", saved, language, transcript,
        gr.update(visible=False), "", "",
        gr.update(value="生成当前台词" if replay else "重新生成"),
    )


def generate_current_result(progress=gr.Progress(), *values):
    progress(0, desc="正在等待模型")
    *generation_values, voice_preset = values
    return result_updates(
        *generate_from_inputs(generation_values, generation_progress(progress), voice_preset=voice_preset),
        transcript=generation_values[2],
    )


def replay_history(selected, output_dir, progress=gr.Progress()):
    item = selected_history(selected)
    if not item or not isinstance(item.get("settings"), dict) or type(item.get("seed")) is not int:
        raise gr.Error("这条历史只有基本记录，可使用「复用台词」。")
    snapshot = item["settings"]
    seed = item["seed"]
    progress(0, desc="正在读取原生成设置")
    saved = render_saved_generation(
        snapshot, item.get("mode", ""), seed, item["text"], output_dir,
        generation_progress(progress), source="replay", replay_of=item["id"],
        project=item.get("project", ""), row_id=item.get("row_id"), voice_preset=item.get("voice_preset"),
        batch_id=item.get("batch_id"), batch_role=item.get("batch_role"), spoken_text=item.get("spoken_text"),
    )
    return result_updates(saved, seed, snapshot["inference"].get("lang"), transcript=item["text"], replay=True)


def open_result_folder(saved_path):
    path = studio_out.relocated_path(STUDIO_DATA_DIR, saved_path) if saved_path else None
    if not path or not path.parent.is_dir():
        gr.Warning("找不到生成结果的保存文件夹。")
        return
    try:
        os.startfile(str(path.parent))
    except OSError as exc:
        gr.Warning("无法打开保存文件夹：" + str(exc))


_BATCH_STATUS = {"pending": "待生成", "running": "中断，待重试", "completed": "已完成", "failed": "失败"}


def batch_role_settings(role, values, available_presets, *, baseline=None):
    options = dict(signature(generation_request).bind(*values).arguments)
    if baseline:
        source = baseline["settings"]
        options.update(
            lang_choice=source["inference"].get("lang"),
            duration_factor=source["inference"].get("duration_factor", 1.0),
            output_format=source["format"], seed=baseline["seed"],
            normalize_loudness=source["normalize_loudness"], trim_silence=source["trim_silence"],
            custom_output_dir=baseline["output_dir"],
        )
    if IS_KOKORO:
        if role not in KOKORO_VOICES:
            raise ValueError(f"找不到 Kokoro 音色「{role}」。请填写音色代码。")
        options["builtin_voice"] = role
        return generation_request(**options)
    name = safe_preset_name(role)
    if name not in available_presets or not (preset := load_preset(name)):
        raise ValueError(f"找不到角色「{role}」对应的音色档案。")
    mode = int(preset.get("emo_control_method") or 0)
    if not IS_EXTERNAL and mode == 3 and not LOAD_QWEN_EMO:
        raise ValueError(f"角色「{role}」使用情感描述文本，请先启用 QwenEmotion。")
    if not IS_EXTERNAL and mode == 1 and not preset.get("emo_audio"):
        raise ValueError(f"角色「{role}」的音色档案缺少情感参考音频。")
    vector = (list(preset.get("emo_vector") or []) + [0.0] * 8)[:8]
    options.update(
        voice_preset=name, prompt=preset.get("prompt_audio") or None,
        emo_control_method=mode, emo_ref_path=preset.get("emo_audio") or None,
        emo_weight=preset.get("emo_weight", 0.65), emo_text=preset.get("emo_text", ""),
        emo_random=preset.get("emo_random", False),
        **{f"vec{index}": value for index, value in enumerate(vector, 1)},
    )
    for key, value in preset.get("advanced_params", {}).items():
        if key in ("max_text_tokens_per_segment", "do_sample", "top_p", "top_k", "temperature",
                   "length_penalty", "num_beams", "repetition_penalty", "max_mel_tokens"):
            options[key] = value
    if IS_QWEN:
        options["ref_text"] = None
    if HAS_VOICE_DESIGN:
        options.update(
            voice_design_mode="reference" if preset.get("prompt_audio") else "description",
            voice_description=preset.get("voice_description") or "",
            voice_avoid=preset.get("voice_avoid") or "",
        )
    return generation_request(**options)


def validate_script_language(item):
    language = item.get("lang", "").upper()
    if language and (not HAS_LANGUAGE_MENU or language not in ACTIVE_LANGUAGES):
        raise ValueError(f"台词 {item['id']} 的语言「{language}」不适用于当前模型。")


def new_batch(text, values, *, voice_preset=None, csv_path=None, project=""):
    project = (project or "").strip()
    try:
        if any(ord(char) < 32 for char in project):
            raise ValueError("项目名称不能包含换行或控制字符。")
        script, roles, timeline = None, None, None
        if csv_path and str(text or "").strip():
            raise ValueError("请清空手动台词框，或移除脚本文件后再创建批次。")
        if csv_path and Path(csv_path).suffix.lower() == ".csv":
            script = studio_batch.read_script(csv_path)
            roles = {}
            available_presets = set(list_presets())
            for item in script:
                validate_script_language(item)
                role = item["role"]
                if role not in roles:
                    snapshot, mode, seed, output_dir = batch_role_settings(role, values, available_presets)
                    roles[role] = {"settings": snapshot, "mode": mode, "seed": seed}
            first = roles[script[0]["role"]]
            snapshot, mode, seed = first["settings"], first["mode"], first["seed"]
            folder = studio_out.resolve_output_dir(STUDIO_DATA_DIR, output_dir)
            lines = [item["text"] for item in script]
        else:
            if csv_path:
                if Path(csv_path).suffix.lower() != ".srt":
                    raise ValueError("请输入台词，或上传 CSV / SRT。")
                timeline = studio_script.read_srt(csv_path)
            lines = ([item["text"] for item in timeline] if timeline else
                     [line.strip() for line in str(text or "").splitlines() if line.strip()])
            if not lines:
                raise ValueError("请至少输入一条台词，或上传 CSV / SRT。")
            snapshot, mode, seed, output_dir = generation_request(*values, voice_preset=voice_preset)
            folder = studio_out.result_directory(STUDIO_DATA_DIR, output_dir, voice_preset=snapshot.get("voice_preset"))
            folder = studio_out.resolve_output_dir(STUDIO_DATA_DIR, str(folder))
        return studio_batch.create(
            STUDIO_DATA_DIR, lines, snapshot, mode, seed, folder, use_default_output=not (output_dir or "").strip(),
            project=project, script=script, roles=roles, timeline=timeline,
        )
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise gr.Error("无法创建批次：" + str(exc)) from exc


_LINE_EMOTION_CHOICES = [
    ("沿用角色设置", "inherit"), ("跟随参考", "same"), ("喜", "happy"), ("怒", "angry"),
    ("哀", "sad"), ("惧", "afraid"), ("厌恶", "disgusted"), ("低落", "melancholic"),
    ("惊喜", "surprised"), ("平静", "calm"),
]


def batch_row_view(batch, selection, busy=False, *, take_path=None):
    rows = studio_batch.selected_rows(batch, selection) if batch else []
    row = rows[0] if len(rows) == 1 else None
    takes = studio_batch.takes_for(batch, row, data_dir=STUDIO_DATA_DIR) if row and not busy else []
    result = row["result"] if row else None
    if take_path:
        result = next((take for take in takes if take["path"] == take_path), result)
    choices = [
        (Path(take["path"]).name + (" · 定稿" if take["path"] == row.get("pinned") else ""), take["path"])
        for take in reversed(takes) if studio_out.relocated_path(STUDIO_DATA_DIR, take["path"]).is_file()
    ]
    path = result["path"] if result else ""
    preview = _ab_audio_value(path)
    notes = []
    if row and row["error"]:
        notes.append(row["error"])
    if result and not preview:
        notes.append("上次输出文件已移动或删除。")
    elif result and result.get("text") != row["text"]:
        notes.append(f"此版本的台词：{result.get('text') or '未记录'}")
    elif result and path == row.get("pinned"):
        notes.append("已设为交付定稿。")
    heading = "### 台词详情"
    if row:
        heading = f"### 台词 {html.escape(str(row['id']))}"
        if row.get("role"):
            heading += " · " + html.escape(row["role"])
        if result:
            heading += f"\n\n音频 seed {result['seed']}"
    editable = bool(row) and not busy
    options = row.get("line_options", {}) if row else {}
    review = row.get("review", {}) if row else {}
    spoken = row.get("spoken_text", "") if row else ""
    return (
        heading, gr.update(visible=not row), gr.update(visible=bool(row)),
        gr.update(value=row["text"] if row else "", interactive=editable),
        gr.update(interactive=editable), gr.update(interactive=editable),
        gr.update(value="\n".join(notes), visible=bool(notes)),
        gr.update(visible=bool(preview)),
        gr.update(value=preview), gr.update(value=preview), gr.update(value=path), path,
        gr.update(choices=choices, value=path if any(value == path for _, value in choices) else None,
                  visible=bool(choices), interactive=editable),
        gr.update(visible=bool(choices), interactive=bool(preview and editable and path != row.get("pinned"))),
        gr.update(value=spoken, visible=bool(spoken)),
        gr.update(value=options.get("duration_factor"), interactive=editable and HAS_DURATION_CONTROL),
        gr.update(value=options.get("emotion", "inherit"), interactive=editable and not IS_EXTERNAL),
        gr.update(value=options.get("strength", 0.65), interactive=editable and not IS_EXTERNAL),
        gr.update(value=options.get("pause_ms", 0), interactive=editable),
        gr.update(interactive=editable),
        gr.update(value=review.get("state", "pending"), interactive=editable),
        gr.update(value=review.get("note", ""), interactive=editable),
        gr.update(interactive=editable),
    )


def batch_view(batch, selection=(), *, busy=False, running_row=None, message="", batches=None):
    rows = batch["rows"] if batch else []
    available = {row["id"] for row in rows}
    selected = [row_id for row_id in selection if row_id in available]
    table, choices = [], []
    for row in rows:
        result = row["result"]
        label = "生成中" if row["id"] == running_row else _BATCH_STATUS[row["status"]]
        if result and row.get("pinned"):
            label += " · 有定稿"
        elif result and row["status"] != "completed":
            label += " · 有上次音频"
        review = row.get("review", {}).get("state")
        if review in ("approved", "retake"):
            label += " · " + studio_script.REVIEW_STATES[review]
        status = html.escape(row["status"])
        table.append([
            row["id"], row.get("role") or (batch["settings"].get("voice_preset") or "—"), row["text"],
            f'<span class="studio-batch-status" data-status="{status}">{label}</span>',
            Path(result["path"]).name if result else "—",
        ])
        preview = row["text"][:32] + ("…" if len(row["text"]) > 32 else "")
        choice = " · ".join(part for part in (row["id"], row.get("role"), preview, label) if part)
        choices.append((choice, row["id"]))
    pending = sum(row["status"] == "pending" for row in rows)
    failed = sum(row["status"] in ("failed", "running") and row["id"] != running_row for row in rows)
    summary = ""
    if batch:
        snapshot = batch["settings"]
        language = snapshot["inference"].get("lang", "")
        done = sum(row["status"] == "completed" for row in rows)
        seed_label = "随机" if batch["seed"] < 0 else str(batch["seed"])
        summary = f"{len(rows)} 条台词 · {done} 条完成 · {failed} 条待重试 · {pending} 条待生成"
        summary += f"\n\n{snapshot['format'].upper()}"
        if "roles" in batch:
            summary += f" · {len(batch['roles'])} 个角色"
        elif language:
            summary += f" · {language}"
        if batch.get("project"):
            summary += " · " + html.escape(batch["project"])
        summary += f" · 初始 seed {seed_label}"
    picker = (gr.update(choices=batches, value=batch["id"], interactive=True) if batches is not None
              else gr.update(interactive=not busy))
    return (
        gr.update(visible=bool(batch)), gr.update(value=table),
        gr.update(choices=choices, value=selected, interactive=not busy),
        summary, message,
        gr.update(value=str(studio_batch.output_folder(STUDIO_DATA_DIR, batch)) if batch else ""),
        gr.update(interactive=bool(batch) and not busy),
        gr.update(interactive=pending and not busy),
        gr.update(interactive=failed and not busy),
        gr.update(interactive=bool(selected) and not busy),
        gr.update(visible=busy, interactive=busy),
        gr.update(visible=bool(batch and batch.get("run")) and not busy, interactive=not busy),
        gr.update(interactive=not busy), picker,
        gr.update(interactive=not busy), gr.update(interactive=not busy),
        batch["id"] if batch else "",
        gr.update(visible=bool(batch and "roles" in batch)),
        gr.update(interactive=not busy), gr.update(interactive=not busy),
        gr.update(value=None, visible=False),
        gr.update(value=studio_script.glossary_text(studio_script.glossary_for(STUDIO_DATA_DIR, batch)) if batch else "",
                  interactive=not busy),
        gr.update(interactive=not busy),
        gr.update(visible=any(row.get("start_ms") is not None for row in rows)),
        gr.update(value=None, visible=False), gr.update(value=None, visible=False),
        gr.update(value=None, visible=False), [], [], "",
        gr.update(interactive=any(row.get("review", {}).get("state") == "retake" for row in rows) and not busy),
        *batch_row_view(batch, selected, busy),
    )


_batch_pause = {}


def run_batch_rows(batch, rows, use_new_seed, progress, *, should_pause=None, remember_run=False):
    script = "roles" in batch
    folder = studio_batch.output_folder(STUDIO_DATA_DIR, batch)
    checked, issues = set(), []
    try:
        studio_out.resolve_output_dir(STUDIO_DATA_DIR, str(folder))
        if batch["settings"]["format"] != "wav" and not studio_out.find_ffmpeg():
            issues.append("找不到用于导出 MP3 或 FLAC 的 ffmpeg。")
    except (OSError, KeyError, TypeError, ValueError) as exc:
        issues.append("输出设置：" + str(exc))
    for row in rows:
        role = row.get("role") or batch["settings"].get("voice_preset") or "参考音色"
        if role in checked:
            continue
        checked.add(role)
        try:
            snapshot, _ = studio_batch.row_settings(batch, row)
            inference = studio_generation.restore(
                STUDIO_DATA_DIR, snapshot, current_model_version(), row["text"], revision=model_choice.history_revision,
            )
            if inference.get("use_emo_text") and not LOAD_QWEN_EMO:
                raise ValueError("需要启用 QwenEmotion。")
        except (OSError, KeyError, TypeError, ValueError) as exc:
            issues.append(f"{role}：{exc}")
    if issues:
        raise gr.Error("批次检查失败：\n" + "\n".join(issues))

    def prepare(row):
        snapshot, _ = studio_batch.row_settings(batch, row)
        destination = studio_batch.output_folder(STUDIO_DATA_DIR, batch)
        return studio_out.make_output_path(
            STUDIO_DATA_DIR, str(destination), snapshot["format"], line_id=row["id"] if script else None,
        )

    def render(row):
        snapshot, mode = studio_batch.row_settings(batch, row)
        snapshot, mode = studio_script.apply_line_options(
            snapshot, mode, row.get("line_options"), getattr(tts, "normalize_emo_vec", None),
        )
        attempt = row["attempt"]
        return render_saved_generation(
            snapshot, mode, row["seed"], row["text"], None, None, source="batch",
            destination=attempt["path"], generation_id=attempt["id"], batch_id=batch["id"], row_id=row["id"],
            batch_role=row.get("role"), project=batch.get("project") or batch["title"],
            spoken_text=row.get("spoken_text"),
            voice_preset=row.get("role") or snapshot.get("voice_preset") or snapshot["inference"].get("voice"),
        )

    if remember_run and not batch.get("run"):
        batch["run"] = {"remaining": [row["id"] for row in rows], "new_seed": use_new_seed}
        studio_batch.save(STUDIO_DATA_DIR, batch)
    steps = studio_batch.generate_rows(
        STUDIO_DATA_DIR, batch, rows, use_new_seed=use_new_seed, render=render, should_pause=should_pause,
        remember_run=remember_run, prepare=prepare,
    )
    for index, row in enumerate(steps, start=1):
        progress((index - 1, len(rows)), desc=f"正在生成台词 {row['id']}")
        yield row["id"]
    if not (should_pause and should_pause()):
        progress(1, desc="批量生成完成")


def gen_batch(batch_text, progress=gr.Progress(), *values):
    """Compatibility endpoint for one-line-per-item synthesis and its text report."""
    batch = new_batch(batch_text, values)
    for _ in run_batch_rows(batch, batch["rows"], False, progress):
        pass
    report = []
    for row in batch["rows"]:
        status = "完成  " + row["result"]["path"] if row["result"] else "失败  " + row["error"]
        report.append(f"[{row['id']}/{len(batch['rows'])}] {status}")
    return gr.update(value="\n".join(report))


def make_subtitle(audio_path, lang_choice, transcript=None):
    """Build an SRT with the generated script and Whisper speech timing."""
    path = studio_out.relocated_path(STUDIO_DATA_DIR, audio_path) if audio_path else None
    if not path or not path.is_file():
        gr.Warning("请先生成语音，再导出字幕。")
        return gr.update(value="未找到当前生成结果。"), gr.update(value="")
    try:
        options = {"transcript": transcript} if transcript else {}
        result = studio_subtitles.generate_srt(
            path, language=None if lang_choice == "AUTO" else lang_choice or None, **options,
        )
    except Exception as exc:
        print("[Studio] subtitle failed: " + repr(exc), flush=True)
        return gr.update(value="字幕生成失败：" + str(exc)[:300]), gr.update(value="")
    srt = (result.get("srt") or "").strip()
    if not srt:
        return gr.update(value="Whisper 没有识别出文本，无法生成字幕。"), gr.update(value="")
    try:
        with studio_out.OUTPUT_LOCK:
            srt_path = studio_out.relocated_path(STUDIO_DATA_DIR, path).with_suffix(".srt")
            srt_path.write_text(srt + "\n", encoding="utf-8")
    except OSError as exc:
        return gr.update(value="字幕内容已生成，但保存文件失败：" + str(exc)[:200]), gr.update(value=srt)
    message = "已保存到音频所在文件夹：" + srt_path.name
    if result.get("alignment") == "script_estimated":
        message += "。识别结果与原稿匹配较少，时间为估算值，请核对。"
    return gr.update(value=message), gr.update(value=srt)


def _ab_audio_value(path):
    """Return a cache-safe value for a gr.Audio component, or None."""
    if not path:
        return None
    try:
        with studio_out.OUTPUT_LOCK:
            target = studio_out.relocated_path(STUDIO_DATA_DIR, path)
            return output_audio.move_resource_to_block_cache(str(target)) if target.is_file() else None
    except Exception:
        return str(path)


AB_MAX_SLOTS = 6


def load_ab_many(selected_ids):
    """Load two or more saved history results into a grid of audio players."""
    ids = []
    for value in selected_ids or []:
        text_id = str(value)
        if text_id not in ids:
            ids.append(text_id)
    blank = [gr.update(visible=False) for _ in range(AB_MAX_SLOTS)]
    if len(ids) < 2:
        gr.Warning("请至少选择 2 条历史记录进行对比。")
        return [gr.update(value="请至少选择 2 条历史记录进行对比。")] + blank
    too_many = max(0, len(ids) - AB_MAX_SLOTS)
    ids = ids[:AB_MAX_SLOTS]
    loaded = []
    missing = 0
    for entry_id in ids:
        item = studio_history.find(STUDIO_DATA_DIR, entry_id)
        path = str(item.get("output") or "") if item else ""
        if item is None or not path or not os.path.isfile(path):
            missing += 1
            continue
        loaded.append((item, path))
    if not loaded:
        return [gr.update(value="所选历史记录的音频文件不存在（可能已被移动或删除）。")] + blank
    updates = []
    for index in range(AB_MAX_SLOTS):
        if index < len(loaded):
            item, path = loaded[index]
            text = str(item.get("text") or "").replace("\n", " ").strip()
            preview = text[:22] + ("…" if len(text) > 22 else "")
            label = chr(65 + index) + " · " + (preview or "（无文本）")
            updates.append(gr.update(value=_ab_audio_value(path), label=label, visible=True))
        else:
            updates.append(gr.update(visible=False))
    note = "已载入 " + str(len(loaded)) + " 个版本（" + chr(65) + "–" + chr(64 + len(loaded)) + "）。"
    if missing:
        note += " 有 " + str(missing) + " 条找不到音频，已跳过。"
    if too_many:
        note += " 最多同时对比 " + str(AB_MAX_SLOTS) + " 条，多余的已忽略。"
    note += " 比较时可留意 seed、情感和高级参数是否不同。"
    return [gr.update(value=note)] + updates


def choose_custom_output_dir(current_display):
    """Open the native folder picker for the this-session output folder."""
    try:
        chosen = studio_folder_picker.pick_folder(str(current_display or "").strip() or None)
    except Exception as exc:
        gr.Warning("无法打开文件夹选择窗口：" + str(exc))
        return gr.update(), gr.update()
    if not chosen:
        return gr.update(), gr.update()
    return gr.update(value=chosen), gr.update(value=chosen)


def current_output_folder(custom_state="", voice_preset=None, design_mode=None):
    if IS_KOKORO or (IS_VOXCPM and design_mode == "description"):
        voice_preset = None
    return str(studio_out.result_directory(STUDIO_DATA_DIR, custom_state, voice_preset=voice_preset))


def reset_custom_output_dir(voice_preset, design_mode):
    return "", current_output_folder(voice_preset=voice_preset, design_mode=design_mode)


def choose_default_output_dir(current_value):
    try:
        chosen = studio_folder_picker.pick_folder(str(current_value or "").strip() or None)
    except Exception as exc:
        gr.Warning("无法打开文件夹选择窗口：" + str(exc))
        return gr.update()
    if not chosen:
        return gr.update()
    return gr.update(value=chosen)


def _history_choices(query="", project="", role="", favorites=False):
    choices = []
    for item in studio_history.search(STUDIO_DATA_DIR, query=query, project=project, role=role, favorites=favorites):
        text = str(item.get("text", "")).replace("\n", " ").strip()
        if len(text) > 32:
            text = text[:32] + "…"
        stamp = str(item.get("time", ""))[5:19]
        label = " · ".join(str(value) for value in (
            "★" if item.get("favorite") else "", stamp, item.get("project"), item.get("voice_preset"),
            item.get("row_id"), text or "（无文本）", item.get("lang"),
        ) if value)
        choices.append((label, str(item.get("id", ""))))
    return choices


def history_message(choices):
    if not choices:
        return "生成第一条语音后，可以在这里复用台词或对比试听。"
    return "选一条复用台词或按原设置重新生成，选两到六条对比试听。"


def refresh_history(selected, query="", project="", role="", favorites=False):
    choices = _history_choices(query, project, role, favorites)
    available = {entry_id for _, entry_id in choices}
    selection = [entry_id for entry_id in (selected or []) if entry_id in available]
    message = history_message(choices)
    if not choices and (query or project or role or favorites):
        message = "没有符合条件的生成记录。"
    elif len(choices) == studio_history.MAX_ENTRIES:
        message += f" 当前最多显示 {studio_history.MAX_ENTRIES} 条，可缩小搜索范围。"
    return gr.update(choices=choices, value=selection), message


def selected_history(selected):
    if len(selected or []) == 1:
        return studio_history.find(STUDIO_DATA_DIR, selected[0])
    return None


def load_history(selected):
    item = selected_history(selected)
    if item is None:
        return gr.update(), gr.update(), gr.update(), "未找到所选历史记录。"
    text = str(item.get("text", ""))
    lang = str(item.get("lang") or "ZH")
    if HAS_LANGUAGE_MENU and lang not in ACTIVE_LANGUAGES:
        lang = ACTIVE_LANGUAGES[0]
    try:
        duration = max(0.5, min(2.0, float(item.get("duration_factor") or 1.0)))
    except (TypeError, ValueError):
        duration = 1.0
    return (gr.update(value=text), gr.update(value=lang), gr.update(value=duration),
            "已填入所选历史：台词、语言和时长系数。")


def _voice_library_root(preset_name):
    if not preset_name or preset_name not in list_presets():
        return None
    return os.path.join(get_presets_dir(), safe_preset_name(preset_name))


def _render_voice_library(preset_name, message="", is_error=False):
    if not preset_name:
        if not list_presets():
            return '<div class="voice-lib-empty"><b>还没有音色档案</b><p>先新建一个档案，再上传同一位说话人的参考音频。</p></div>'
        return '<div class="voice-lib-empty"><b>请选择音色档案</b><p>选择后即可上传、分析和管理参考音频。</p></div>'
    root = _voice_library_root(preset_name)
    if root is None:
        return '<div class="voice-lib-empty"><b>音色档案不存在</b><p>请重新选择音色档案。</p></div>'
    try:
        active = (load_preset(preset_name) or {}).get("prompt_audio") or None
    except Exception:
        active = None
    scope = '<div class="voice-lib-scope">音色档案「' + html.escape(preset_name) + '」<span>专属音色素材库</span></div>'
    return scope + studio_voice.render_library_html(root, message, is_error, active_path=active)


def _voice_library_paths(files):
    if not files:
        return []
    if isinstance(files, str) or isinstance(files, dict) or hasattr(files, "path"):
        files = [files]
    out = []
    for f in files:
        if isinstance(f, str):
            p = f
        elif isinstance(f, dict):
            p = f.get("path") or f.get("name")
        else:
            p = getattr(f, "path", None) or getattr(f, "name", None) or str(f)
        if p:
            out.append(p)
    return out


def _voice_lib_choices_for(preset_name):
    root = _voice_library_root(preset_name)
    if root is None:
        return []
    return [studio_voice.choice_label(x) for x in studio_voice.sorted_items(root)]


def _voice_item_by_label(preset_name, label):
    root = _voice_library_root(preset_name)
    if root is None:
        return None
    for item in studio_voice.sorted_items(root):
        if studio_voice.choice_label(item) == label:
            return item
    return None


def _write_preset_prompt_reference(preset_name, relative_file):
    """Set the preset's active prompt_audio field while preserving all other settings."""
    root = _voice_library_root(preset_name)
    if root is None:
        return False
    preset_file = os.path.join(root, "preset.json")
    try:
        with open(preset_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        data["prompt_audio"] = relative_file or ""
        tmp = preset_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, preset_file)
        return True
    except Exception as exc:
        print("[Studio voice library] update preset prompt failed: " + repr(exc), flush=True)
        return False


def _sync_preset_prompt_material(preset_name, prompt_audio):
    """When a preset is saved from UI state, add its current prompt to its own library."""
    root = _voice_library_root(preset_name)
    if root is None or not prompt_audio or not os.path.isfile(prompt_audio):
        return None
    try:
        results, _ = studio_voice.add_files(root, [prompt_audio])
        for r in results:
            item = r.get("item")
            if item:
                _write_preset_prompt_reference(preset_name, item.get("file", ""))
                return item
    except Exception as exc:
        print("[Studio voice library] seed preset material failed: " + repr(exc), flush=True)
    return None


def add_voice_references(preset_name, files):
    root = _voice_library_root(preset_name)
    if root is None:
        return gr.update(value=_render_voice_library(preset_name, "请先在上方选择一个音色档案。", True)), gr.update(choices=[]), gr.update()
    paths = _voice_library_paths(files)
    if not paths:
        html_out = _render_voice_library(preset_name, "请先选择至少一个音频文件。", True)
        return gr.update(value=html_out), gr.update(choices=_voice_lib_choices_for(preset_name)), gr.update()
    results, _ = studio_voice.add_files(root, paths)
    added = sum(1 for r in results if r["status"] == "added")
    dup = sum(1 for r in results if r["status"] == "duplicate")
    failed = sum(1 for r in results if r["status"] == "failed")
    msg = "本次：新增 " + str(added) + " 条，重复 " + str(dup) + " 条，失败 " + str(failed) + " 条。"
    details = [r["name"] + "：" + str(r.get("message", "")) for r in results if r["status"] in ("failed", "duplicate")]
    if details:
        msg += " " + "；".join(details)[:700]
    items = studio_voice.sorted_items(root)
    best_label = studio_voice.choice_label(items[0]) if items else None
    html_out = _render_voice_library(preset_name, msg, is_error=(added == 0 and failed > 0))
    return gr.update(value=html_out), gr.update(choices=_voice_lib_choices_for(preset_name), value=best_label), gr.update(value=None)


def use_best_voice_reference(preset_name):
    root = _voice_library_root(preset_name)
    if root is None:
        return gr.update(value=_render_voice_library(preset_name, "请先在上方选择一个音色档案。", True)), gr.update()
    best = studio_voice.best_item(root)
    if not best:
        return gr.update(value=_render_voice_library(preset_name, "素材库为空，请先上传音频并分析。", True)), gr.update()
    p = studio_voice.item_path(root, best)
    if not p.is_file():
        return gr.update(value=_render_voice_library(preset_name, "推荐素材文件缺失，请重新上传。", True)), gr.update()
    _write_preset_prompt_reference(preset_name, str(best.get("file", "")))
    msg = "已将音色档案「" + str(preset_name) + "」的音色参考设为「" + str(best.get("name", "")) + "」（推荐分 " + str(best.get("score", 0)) + "）。点上方「用于生成」即可载入。"
    return gr.update(value=_render_voice_library(preset_name, msg, False)), gr.update(value=format_preset_details(preset_name))


def use_selected_voice_reference(preset_name, label):
    root = _voice_library_root(preset_name)
    if root is None:
        return gr.update(value=_render_voice_library(preset_name, "请先在上方选择一个音色档案。", True)), gr.update()
    item = _voice_item_by_label(preset_name, label)
    if item is None:
        return gr.update(value=_render_voice_library(preset_name, "请先从下拉框选择一个素材。", True)), gr.update()
    p = studio_voice.item_path(root, item)
    if not p.is_file():
        return gr.update(value=_render_voice_library(preset_name, "所选素材文件缺失，请重新上传。", True)), gr.update()
    _write_preset_prompt_reference(preset_name, str(item.get("file", "")))
    msg = "已将音色档案「" + str(preset_name) + "」的音色参考设为「" + str(item.get("name", "")) + "」。点上方「用于生成」即可载入该音色档案。"
    return gr.update(value=_render_voice_library(preset_name, msg, False)), gr.update(value=format_preset_details(preset_name))


def delete_voice_reference(preset_name, label):
    root = _voice_library_root(preset_name)
    if root is None:
        return gr.update(value=_render_voice_library(preset_name, "请先在上方选择一个音色档案。", True)), gr.update(choices=[]), gr.update()
    item = _voice_item_by_label(preset_name, label)
    if item is None:
        return gr.update(value=_render_voice_library(preset_name, "请先从下拉框选择要删除的素材。", True)), gr.update(choices=_voice_lib_choices_for(preset_name)), gr.update()
    active_path = None
    try:
        active_path = (load_preset(preset_name) or {}).get("prompt_audio")
    except Exception:
        pass
    was_active = bool(active_path) and os.path.abspath(str(active_path)) == os.path.abspath(str(studio_voice.item_path(root, item)))
    deleted = studio_voice.delete_item(root, str(item.get("id", "")))
    if deleted is None:
        msg = "找不到这个素材。"
        is_err = True
    else:
        msg = "已从该音色档案的素材库删除「" + str(item.get("name", "")) + "」。"
        is_err = False
        if was_active:
            remaining = studio_voice.sorted_items(root)
            if remaining:
                _write_preset_prompt_reference(preset_name, str(remaining[0].get("file", "")))
                msg += " 它原本是当前音色参考，已自动改用「" + str(remaining[0].get("name", "")) + "」。"
            else:
                _write_preset_prompt_reference(preset_name, "")
                msg += " 它原本是当前音色参考；素材库已空，已清空该音色档案的音色参考。"
    choices = _voice_lib_choices_for(preset_name)
    return gr.update(value=_render_voice_library(preset_name, msg, is_err)), gr.update(choices=choices, value=(choices[0] if choices else None)), gr.update(value=format_preset_details(preset_name))


def validate_reference_upload(path):
    if path:
        try:
            studio_voice.require_audio(path)
        except ValueError as exc:
            gr.Warning(str(exc))
            return gr.update(value=None)
    return gr.update()

def create_warning_message(warning_text):
    return gr.HTML(f"<div style=\"padding: 0.5em 0.8em; border-radius: 0.5em; background: #ffa87d; color: #000; font-weight: bold\">{html.escape(warning_text)}</div>")

def create_experimental_warning_message():
    return create_warning_message(i18n('提示：此功能为实验版，结果尚不稳定，我们正在持续优化中。'))


def designer_selection():
    if HAS_VOICE_DESIGN:
        return model_choice.version, model_choice.revision
    configured = sessions.state()
    return (configured["version"], configured["revision"]) if configured else None


model_label = model_name(cmd_args.version)
with open(os.path.join(current_dir, "studio", "ui", "studio-ui.js"), encoding="utf-8") as script_file:
    audio_accept = ",".join(("audio/*", *studio_voice.AUDIO_EXTENSIONS))
    studio_ui_script = script_file.read().replace("__STUDIO_AUDIO_ACCEPT__", audio_accept)
with gr.Blocks(
    title=APP_TITLE,
    # Avoid Gradio analytics (and its theme comparison bug with string fonts)
    # when the app is started directly instead of through the launcher.
    analytics_enabled=False,
    theme=gr.themes.Base(
        primary_hue=gr.themes.colors.violet,
        secondary_hue=gr.themes.colors.indigo,
        neutral_hue=gr.themes.colors.slate,
        radius_size="md",
        font=["Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", "sans-serif"],
        font_mono=["Cascadia Code", "Consolas", "monospace"],
    ),
    head=f"<script>{studio_ui_script}</script>",
    css_paths=[
        os.path.join(current_dir, "studio", "ui", "studio-theme.css"),
        os.path.join(current_dir, "studio", "ui", "studio-ui.css"),
    ],
) as demo:
    mutex = threading.Lock()
    previous_preset = gr.Textbox(visible=False)
    arxiv_id = "2601.03888" if IS_V25 else "2506.21619"
    gr.HTML(f"""
      <header class="studio-header">
        <div class="studio-brand">
          <span class="studio-mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>
          <div>
            <h1>{APP_NAME} {__version__} <small>{html.escape(model_label)}</small></h1>
          </div>
        </div>
        <nav aria-label="文档与设置">
          <span class="studio-local">本地运行</span>
          <button type="button" id="studio-models-button" aria-haspopup="dialog">模型管理</button>
          <button type="button" id="studio-manual-button" aria-haspopup="dialog">技术手册</button>
          <a href="/api/v1/docs">API 文档</a>
          <a href="https://arxiv.org/abs/{arxiv_id}" target="_blank" rel="noopener">技术论文 <span aria-hidden="true">↗</span></a>
          <button type="button" id="studio-settings-button">
            <span aria-hidden="true">⚙</span> 设置
          </button>
        </nav>
      </header>
      <dialog id="studio-models-dialog" class="studio-reader-dialog" aria-labelledby="studio-models-title">
        <div class="studio-manual-header">
          <h2 id="studio-models-title">模型管理</h2>
          <form method="dialog"><button type="submit" autofocus>关闭</button></form>
        </div>
        <iframe src="/models" title="模型管理" loading="lazy"></iframe>
      </dialog>
      <dialog id="studio-manual-dialog" class="studio-reader-dialog" aria-labelledby="studio-manual-title">
        <div class="studio-manual-header">
          <h2 id="studio-manual-title">技术手册</h2>
          <form method="dialog"><button type="submit" autofocus>关闭</button></form>
        </div>
        <iframe src="/help/technical-manual" title="{APP_NAME} 技术手册" loading="lazy"></iframe>
      </dialog>
    """, elem_id="studio-header", container=False)

    _studio_out_settings = studio_out.load_settings(STUDIO_DATA_DIR)
    _initial_output_dir = str(studio_out.directory_path(STUDIO_DATA_DIR, _studio_out_settings["default_output_dir"]))
    initial_output_format = _studio_out_settings["default_output_format"]

    with gr.Tabs(elem_id="studio-tabs") as studio_tabs:
        with gr.Tab("生成语音", id="generate", elem_id="studio-synthesis"):
            os.makedirs("prompts", exist_ok=True)
            _has_presets = bool(list_presets())

            with gr.Row(equal_height=False, elem_id="studio-workspace"):
                with gr.Column(scale=8, min_width=0, elem_classes=["studio-card"], elem_id="studio-script"):
                    with gr.Row(elem_id="studio-script-header"):
                        gr.HTML('<h2>合成文本</h2>', elem_classes=["studio-heading"], container=False)
                        example_picker = gr.Dropdown(
                            label="试用示例", choices=example_choice_items(), value=None,
                            min_width=160, elem_id="studio-examples", visible=not IS_EXTERNAL,
                        )
                    input_text_single = gr.TextArea(
                        label="合成文本", show_label=False, key="input_text_single",
                        elem_id="studio-text-input", placeholder=i18n("请输入目标文本"), lines=9,
                    )
                    with gr.Row(elem_id="studio-text-options", visible=HAS_LANGUAGE_MENU and not IS_VOXCPM):
                        if HAS_LANGUAGE_MENU:
                            lang_dropdown = gr.Dropdown(
                                choices=[(LANGUAGE_LABELS[lang], lang) for lang in ACTIVE_LANGUAGES],
                                value=ACTIVE_LANGUAGES[0], label=i18n("语言"), elem_id="studio-lang",
                                scale=1, min_width=110,
                            )
                            duration_factor = gr.Slider(
                                label="时长系数", minimum=0.5, maximum=2.0, value=1.0, step=0.01,
                                info="向左加快 · 向右放慢", key="duration_factor",
                                elem_id="studio-duration", scale=3, min_width=145, visible=HAS_DURATION_CONTROL,
                            )
                        else:
                            lang_dropdown = gr.State(value=None)
                            duration_factor = gr.State(value=1.0)

                    with gr.Row(elem_id="studio-generation-settings"):
                        emotion_settings_open_btn = gr.Button(
                            "情感控制 · 跟随参考", size="sm", elem_id="studio-emotion-settings-open", min_width=128, visible=not IS_EXTERNAL,
                        )
                        advanced_open_btn = gr.Button("高级参数", size="sm", min_width=82)
                        output_settings_open_btn = gr.Button(
                            "输出设置 · " + initial_output_format.upper(),
                            size="sm", elem_id="studio-output-settings-open", min_width=112,
                        )
                        gen_button = gr.Button(
                            i18n("生成语音"), key="gen_button", variant="primary",
                            elem_id="studio-generate", min_width=112,
                        )

                with gr.Column(scale=5, min_width=0, elem_classes=["studio-card"], elem_id="studio-sidebar"):
                    with gr.Column(visible=HAS_VOICE_DESIGN, elem_id="studio-voice-design"):
                        gr.HTML('<h2>音色定制</h2>', elem_classes=["studio-heading"], container=False)
                        voice_design_mode = gr.Radio(
                            choices=[("仅文字", "description"), ("参考音色＋描述", "reference")],
                            value="description", label="定制方式", visible=IS_VOXCPM,
                        )
                        voice_description = gr.Textbox(
                            label="音色描述", lines=2, max_length=MAX_VOICE_DESCRIPTION,
                            placeholder="例如：声音温暖、音高偏低，语速稍慢，像在讲睡前故事",
                            info="写明想要的声线和表达方式。左侧台词是实际朗读内容。",
                        )
                        voice_avoid = gr.Textbox(
                            label="负面提示词（选填）", max_length=MAX_VOICE_AVOID, lines=1,
                            placeholder="例如：鼻音重、尾音拖长",
                        )
                    with gr.Column(elem_id="studio-voice", visible=not (IS_KOKORO or HAS_VOICE_DESIGN)) as voice_reference_group:
                        gr.HTML('<h2>参考音色</h2>', elem_classes=["studio-heading"], container=False)
                        with gr.Row(elem_id="studio-voice-preset"):
                            load_preset_dropdown = gr.Dropdown(
                                choices=preset_choices(list_presets(), synthesis=True),
                                value="", label="从音色档案加载", allow_custom_value=False,
                                interactive=_has_presets, min_width=155,
                            )
                            save_preset_btn = gr.Button(
                                "存为档案", interactive=False, size="sm", scale=0, min_width=88,
                            )
                        prompt_audio = gr.Audio(
                            label="参考音色", show_label=False, key="prompt_audio",
                            sources=["upload", "microphone"], type="filepath",
                            elem_id="prompt_audio_compact", min_width=0,
                        )
                        gr.Markdown("建议使用 5–15 秒无伴奏、无混响的单人录音。", elem_id="studio-voice-tip")
                        reference_transcript = gr.Textbox(
                            label="参考录音原文（可选）", visible=IS_QWEN,
                            info="填入参考录音中实际说的话。留空时仅依据录音的声音特征克隆。",
                        )
                    builtin_voice = gr.Dropdown(
                        label="预设音色", choices=[(label, key) for key, label in KOKORO_VOICES.items()],
                        value=next(iter(KOKORO_VOICES)), visible=IS_KOKORO,
                    )

                    with gr.Column(elem_id="studio-result-card"):
                        gr.HTML('<h2>生成结果</h2>', elem_classes=["studio-heading"], container=False)
                        generation_status = gr.Markdown("等待生成", elem_id="studio-generation-status")
                        result_path = gr.State("")
                        result_language = gr.State(None)
                        result_transcript = gr.State("")
                        with gr.Column(visible=False, elem_id="studio-result-details") as result_details:
                            output_audio = gr.Audio(
                                label=i18n("生成结果"), show_label=False, interactive=False,
                                show_download_button=False, key="output_audio", elem_id="studio-output",
                                waveform_options=gr.WaveformOptions(
                                    waveform_color="#8c73e3", waveform_progress_color="#5a3bd0",
                                ),
                            )
                            with gr.Row(elem_id="studio-result-actions"):
                                download_result = gr.DownloadButton("下载音频", size="sm", min_width=82)
                                open_folder_btn = gr.Button(
                                    "打开文件夹", size="sm", min_width=86, visible=hasattr(os, "startfile"),
                                )
                                srt_btn = gr.Button("生成字幕 SRT", size="sm", min_width=104)
                            output_path_display = gr.Textbox(
                                label="保存位置", interactive=False, max_lines=1,
                                show_copy_button=True, elem_id="studio-output-path",
                            )
                            with gr.Accordion("存为音色档案", open=False, visible=HAS_VOICE_DESIGN, elem_id="studio-designed-voice-save"):
                                designed_voice_name = gr.Textbox(
                                    label="档案名称", max_lines=1, elem_id="studio-designed-voice-name",
                                    info="将成品开头最多 15 秒保存为参考音色，可用于新的台词。",
                                )
                                save_designed_voice_btn = gr.Button("保存定制音色", size="sm", elem_id="studio-save-designed-voice")
                        with gr.Accordion(
                            "字幕结果", open=False, visible=False,
                            elem_classes=["studio-setting"], elem_id="studio-subtitle-details",
                        ) as subtitle_details:
                            srt_status = gr.Textbox(
                                label="字幕文件", lines=1, interactive=False,
                                info="字幕沿用生成时的台词，本机 Whisper 用于估计时间。",
                            )
                            srt_text = gr.Textbox(
                                label="SRT 内容", lines=4, interactive=False, show_copy_button=True,
                            )

                        history_open_btn = gr.Button("生成历史与对比试听", size="sm", elem_id="studio-history-open")

            with gr.Column(elem_id="studio-extra-settings"):
                _initial_history = _history_choices()
                with gr.Accordion(
                    "生成历史与对比试听", open=False, elem_classes=["studio-setting"],
                    elem_id="studio-history",
                ) as generation_history:
                    history_note = gr.Markdown(history_message(_initial_history))
                    with gr.Row():
                        history_query = gr.Textbox(label="查找台词或编号", max_lines=1)
                        history_project_filter = gr.Textbox(label="按项目筛选", max_lines=1)
                        history_role_filter = gr.Textbox(label="按角色筛选", max_lines=1)
                        history_favorites = gr.Checkbox(label="只看定稿", value=False)
                    history_picker = gr.Dropdown(
                        label="生成历史", choices=_initial_history, value=[],
                        multiselect=True, max_choices=AB_MAX_SLOTS,
                    )
                    with gr.Row():
                        history_reuse_btn = gr.Button("复用台词", size="sm", interactive=False)
                        history_replay_btn = gr.Button("按原设置重新生成", size="sm", interactive=False)
                        ab_load_btn = gr.Button("对比试听", size="sm", interactive=False)
                        history_refresh_btn = gr.Button("刷新历史", size="sm")
                    history_details = gr.Markdown("")
                    with gr.Row(visible=False) as history_archive_controls:
                        history_project_edit = gr.Textbox(label="这条记录的项目", max_lines=1)
                        history_project_save = gr.Button("保存项目", size="sm", scale=0)
                        history_favorite_btn = gr.Button("收藏为定稿", size="sm", scale=0)
                        history_pin_batch_btn = gr.Button("设为批次交付定稿", size="sm", scale=0, visible=False)
                    ab_note = gr.Markdown("")
                    ab_slot_audios = []
                    for _ab_row_start in range(0, AB_MAX_SLOTS, 2):
                        with gr.Row():
                            for _ab_index in range(_ab_row_start, _ab_row_start + 2):
                                ab_slot_audios.append(
                                    gr.Audio(label="版本 " + chr(65 + _ab_index), interactive=False, visible=False)
                                )

                _has_glossary = not IS_V25 and hasattr(tts, 'normalizer')
                glossary_checkbox = gr.Checkbox(label=i18n("开启术语词汇读音"), value=tts.normalizer.enable_glossary if _has_glossary else False, visible=_has_glossary)
                # 术语词汇表管理
                with gr.Accordion(i18n("自定义术语词汇读音"), open=False, visible=_has_glossary and tts.normalizer.enable_glossary) as glossary_accordion:
                    gr.Markdown(i18n("自定义个别专业术语的读音"))
                    with gr.Row():
                        with gr.Column(scale=1):
                            glossary_term = gr.Textbox(
                                label=i18n("术语"),
                                placeholder="IndexTTS2",
                            )
                            glossary_reading_zh = gr.Textbox(
                                label=i18n("中文读法"),
                                placeholder="Index T-T-S 二",
                            )
                            glossary_reading_en = gr.Textbox(
                                label=i18n("英文读法"),
                                placeholder="Index T-T-S two",
                            )
                            btn_add_term = gr.Button(i18n("添加术语"), scale=1)
                        with gr.Column(scale=2):
                            glossary_table = gr.Markdown(
                                value=format_glossary_markdown()
                            )

                with gr.Accordion("高级生成参数", open=False, elem_classes=["studio-setting"], elem_id="studio-advanced") as advanced_settings_group:
                    gpt_config = getattr(getattr(tts, "cfg", None), "gpt", None)
                    max_mel_tokens_limit = getattr(gpt_config, "max_mel_tokens", 1815)
                    max_text_tokens_limit = getattr(gpt_config, "max_text_tokens", 600)
                    with gr.Group(visible=not IS_EXTERNAL):
                        gr.Markdown(f"**{i18n('GPT2 采样设置')}** _{i18n('参数会影响音频多样性和生成速度详见')} [Generation strategies](https://huggingface.co/docs/transformers/main/en/generation_strategies)._")
                        with gr.Row():
                            do_sample = gr.Checkbox(label="do_sample", value=True, info=i18n("是否进行采样"))
                            temperature = gr.Slider(label="temperature", minimum=0.1, maximum=2.0, value=0.8, step=0.1)
                        with gr.Row():
                            top_p = gr.Slider(label="top_p", minimum=0.0, maximum=1.0, value=0.8, step=0.01)
                            top_k = gr.Slider(label="top_k", minimum=0, maximum=100, value=30, step=1)
                            num_beams = gr.Slider(label="num_beams", value=3, minimum=1, maximum=10, step=1)
                        with gr.Row():
                            repetition_penalty = gr.Number(label="repetition_penalty", precision=None, value=10.0, minimum=0.1, maximum=20.0, step=0.1)
                            length_penalty = gr.Number(label="length_penalty", precision=None, value=0.0, minimum=-2.0, maximum=2.0, step=0.1)
                        max_mel_tokens = gr.Slider(label="max_mel_tokens", value=1500, minimum=50, maximum=max_mel_tokens_limit, step=10, info=i18n("生成Token最大数量，过小导致音频被截断"), key="max_mel_tokens")
                        # with gr.Row():
                        #     typical_sampling = gr.Checkbox(label="typical_sampling", value=False, info="不建议使用")
                        #     typical_mass = gr.Slider(label="typical_mass", value=0.9, minimum=0.0, maximum=1.0, step=0.1)
                        gr.Markdown(f'**{i18n("分句设置")}** _{i18n("参数会影响音频质量和生成速度")}_')
                        with gr.Row():
                            initial_value = max(20, min(max_text_tokens_limit, cmd_args.gui_seg_tokens))
                            max_text_tokens_per_segment = gr.Slider(
                                label=i18n("分句最大Token数"), value=initial_value, minimum=20, maximum=max_text_tokens_limit, step=2, key="max_text_tokens_per_segment",
                                info=i18n("建议80~200之间，值越大，分句越长；值越小，分句越碎；过小过大都可能导致音频质量不高"),
                            )
                        with gr.Accordion(i18n("预览分句结果"), open=True) as segments_settings:
                            segments_preview = gr.Dataframe(
                                headers=[i18n("序号"), i18n("分句内容"), i18n("Token数")],
                                key="segments_preview",
                                wrap=True,
                            )
                    with gr.Row():
                        seed_input = gr.Number(
                            label="seed（随机种子）",
                            value=-1, precision=0, minimum=-1, maximum=studio_generation.MAX_SEED, step=1,
                            info="留空或 -1 会抽取新种子，实际种子随生成记录保存。",
                        )
                    advanced_params = [
                        do_sample, top_p, top_k, temperature,
                        length_penalty, num_beams, repetition_penalty, max_mel_tokens,
                        # typical_sampling, typical_mass,
                    ]

        with gr.Tab("音色定制", id="voice-design", elem_id="studio-design") as design_tab:
            initial_design = designer_selection()
            design_version = initial_design[0] if initial_design else None
            design_languages = languages(design_version) if design_version else ("ZH",)
            design_state = gr.State(initial_design)
            preview_state = gr.State(time_to_live=3600)
            with gr.Row(elem_id="studio-design-header"):
                design_status = gr.Markdown(model_name(design_version) if design_version else "请启用一个音色定制模型。")
                gr.Button("打开模型管理", scale=0, size="sm").click(
                    fn=None, js="() => document.getElementById('studio-models-button')?.click()", api_name=False,
                )
                refresh_design_btn = gr.Button("刷新模型", scale=0, size="sm", elem_id="studio-refresh-design")
            with gr.Row(visible=bool(initial_design), equal_height=False, elem_id="studio-design-layout") as design_workspace:
                with gr.Column(min_width=0, elem_classes=["studio-card"]):
                    gr.HTML('<h2>设计音色</h2>', elem_classes=["studio-heading"], container=False)
                    preview_mode = gr.Radio(
                        [("仅文字", "description"), ("参考音色＋描述", "reference")],
                        value="description", label="定制方式", visible=design_version == VOXCPM,
                    )
                    with gr.Column(visible=False) as preview_reference_group:
                        preview_preset = gr.Dropdown(
                            choices=preset_choices(list_presets(), synthesis=True),
                            value="", label="从音色档案加载参考", interactive=_has_presets,
                        )
                        preview_reference = gr.Audio(
                            label="参考音色", sources=["upload", "microphone"], type="filepath",
                            elem_id="studio-preview-reference", min_width=0,
                        )
                    preview_description = gr.Textbox(
                        label="音色描述", lines=3, max_length=MAX_VOICE_DESCRIPTION,
                        placeholder="例如：中低音、语气温暖、咬字清楚，像在讲睡前故事",
                        elem_id="studio-preview-description",
                    )
                    preview_avoid = gr.Textbox(
                        label="负面提示词（选填）", max_length=MAX_VOICE_AVOID, lines=1,
                        placeholder="例如：鼻音重、尾音拖长",
                        info="填写希望避免的声音特征，模型会把它们作为音色指令参考。",
                        elem_id="studio-preview-avoid",
                    )
                    preview_language = gr.Dropdown(
                        choices=[(LANGUAGE_LABELS[lang], lang) for lang in design_languages],
                        value=design_languages[0], label="试听语言", visible=design_version == QWEN_DESIGN,
                    )
                    with gr.Accordion("试听台词", open=False, elem_classes=["studio-setting"]):
                        preview_text = gr.Textbox(
                            value=studio_voice_preview.sample_text(design_languages[0]),
                            label="试听台词", show_label=False, lines=3, max_length=studio_voice_preview.MAX_TEXT,
                        )
                    render_preview_btn = gr.Button("生成试听", variant="primary", elem_id="studio-render-preview")

                with gr.Column(min_width=0, elem_classes=["studio-card"]):
                    gr.HTML('<h2>试听</h2>', elem_classes=["studio-heading"], container=False)
                    preview_status = gr.Markdown("试听最长 10 秒。满意后可保存到音色档案。")
                    preview_player = gr.HTML(visible=False, container=False, elem_id="studio-preview-player")
                    use_preview_btn = gr.Button("带到生成语音", interactive=False, visible=not IS_KOKORO, elem_id="studio-use-preview")
                    with gr.Row(elem_id="studio-preview-save"):
                        preview_name = gr.Textbox(
                            label="档案名称", placeholder="为这段音色命名", min_width=140,
                        )
                        save_preview_btn = gr.Button("存入音色档案", interactive=False, min_width=116, scale=0)
                    if IS_QWEN_DESIGN:
                        gr.Markdown("带到生成页时会沿用音色指令、语言和种子。切换到主模型后也可将已保存的试听录音用作参考。")
                    if IS_KOKORO:
                        gr.Markdown("当前主模型 Kokoro 使用内置音色。可先保存试听录音，供支持参考录音的主模型使用。")

        with gr.Tab("音色档案", id="voices", elem_id="studio-voices") as voices_tab:
            with gr.Row(equal_height=False, elem_id="studio-library-layout"):
                with gr.Column(scale=2, min_width=0, elem_classes=["studio-stack"]):
                    with gr.Column(elem_classes=["studio-card"], elem_id="studio-profile"):
                        gr.HTML('<h2>档案管理</h2>', elem_classes=["studio-heading"], container=False)
                        manage_preset_dropdown = gr.Dropdown(
                            choices=preset_choices(list_presets()),
                            value="",
                            label="选择一个音色档案",
                            allow_custom_value=False,
                            interactive=_has_presets,
                        )
                        apply_preset_btn = gr.Button(
                            "使用音色描述" if IS_QWEN_DESIGN else "用于生成",
                            variant="primary", interactive=False, visible=not IS_KOKORO,
                        )
                        with gr.Row(elem_id="studio-profile-actions"):
                            refresh_preset_btn = gr.Button(i18n("刷新"), min_width=0, size="sm")
                            delete_preset_btn = gr.Button(
                                "删除档案", interactive=False, min_width=0, size="sm",
                                elem_classes=["studio-danger"],
                            )
                        preset_output_folder = gr.Textbox(
                            label="档案输出文件夹", max_lines=1, interactive=False,
                            show_copy_button=True, visible=False, elem_id="studio-preset-output-folder",
                        )

                    with gr.Column(elem_classes=["studio-card"], elem_id="studio-profile-create"):
                        gr.HTML('<h2>新建档案</h2>', elem_classes=["studio-heading"], container=False)
                        create_preset_name = gr.Textbox(
                            label=i18n("音色档案名称"),
                            placeholder=i18n("请输入音色档案名称"),
                            value="", max_lines=1,
                        )
                        create_preset_btn = gr.Button("保存音色档案", variant="primary")

                with gr.Column(scale=5, min_width=0, elem_classes=["studio-card"], elem_id="studio-materials"):
                    gr.HTML(
                        '<h2>音色素材库</h2><p>每个档案独立管理素材。可上传同一人的多段录音，合成时使用一条参考。</p>',
                        elem_classes=["studio-heading"], container=False,
                    )
                    voice_lib_status = gr.HTML(_render_voice_library(""), container=False)
                    with gr.Column(visible=False) as voice_material_actions:
                        voice_upload = gr.File(
                            label="上传参考音频",
                            file_count="multiple", file_types=list(studio_voice.AUDIO_EXTENSIONS),
                            type="filepath", elem_id="studio-voice-upload", interactive=False,
                        )
                        with gr.Row():
                            voice_add_btn = gr.Button("分析并入库", variant="primary", interactive=False)
                            voice_use_best_btn = gr.Button("自动选最佳并设为档案参考", interactive=False)
                        with gr.Accordion("手动挑选 / 删除素材", open=False, elem_classes=["studio-setting"]):
                            voice_choice = gr.Dropdown(
                                label="从该音色档案的素材库里选一条",
                                choices=[], value=None, interactive=False, elem_id="studio-voice-choice",
                            )
                            with gr.Row():
                                voice_use_selected_btn = gr.Button("用所选素材作为档案参考", interactive=False)
                                voice_delete_btn = gr.Button("从该素材库删除所选", elem_classes=["studio-danger"], interactive=False)

                with gr.Accordion(
                    "档案详情 · 音色与高级参数", open=False,
                    elem_id="studio-profile-details", elem_classes=["studio-setting"],
                ):
                    preset_details_markdown = gr.Markdown(
                        value=i18n("请选择要管理的音色档案"),
                    )

    # ---------------------------------------------------------------------------

        with gr.Tab("批量生成", id="batch", elem_id="studio-batch"):
            with gr.Column(elem_classes=["studio-card"], elem_id="studio-batch-shell"):
                with gr.Row(elem_id="studio-batch-title"):
                    gr.HTML('<h2>批量生成</h2>', elem_classes=["studio-heading"], container=False)
                    batch_new_btn = gr.Button("新建批次", size="sm", scale=0, min_width=102, elem_id="studio-batch-new")
                    batch_run_btn = gr.Button(
                        "生成待处理", variant="primary", interactive=False, size="sm", scale=0, min_width=110,
                        elem_id="studio-batch-generate",
                    )
                    batch_pause_btn = gr.Button("本条结束后暂停", size="sm", visible=False, scale=0)
                    batch_resume_btn = gr.Button("继续上次", size="sm", visible=False, scale=0)
                with gr.Row(elem_id="studio-batch-open"):
                    batch_picker = gr.Dropdown(
                        label="已保存的批次", choices=studio_batch.choices(STUDIO_DATA_DIR), value=None,
                    )
                    batch_open_btn = gr.Button("打开批次", size="sm", scale=0, min_width=92)
                    batch_summary = gr.Markdown("")
                batch_progress = gr.Markdown("", elem_id="studio-batch-progress")
                active_batch_id = gr.State("")
                with gr.Column(visible=False, elem_id="studio-batch-work") as batch_work:
                    with gr.Row(elem_id="studio-batch-layout", equal_height=False):
                        with gr.Column(elem_id="studio-batch-list", min_width=0):
                            batch_table = gr.Dataframe(
                                headers=["编号", "角色", "台词", "状态", "输出文件"],
                                datatype=["str", "str", "str", "html", "str"], interactive=False,
                                wrap=True, max_height=400, show_label=False, label="批次明细",
                                column_widths=["10%", "15%", "35%", "16%", "24%"],
                                elem_id="studio-batch-table",
                            )
                            batch_row_picker = gr.Dropdown(
                                label="多选台词", choices=[], value=[], multiselect=True,
                                info="点击表格可查看单条。在这里可多选后一起重跑。",
                            )
                            with gr.Row(elem_id="studio-batch-actions"):
                                batch_retry_btn = gr.Button("重试失败与中断", size="sm")
                                batch_rerun_btn = gr.Button("重跑所选", size="sm")
                            batch_new_seed = gr.Checkbox(label="重跑时使用新随机种子", value=False)
                            with gr.Accordion("更新多角色脚本", open=False, visible=False) as batch_update_panel:
                                batch_revision_csv = gr.File(label="新版 CSV", file_types=[".csv"], type="filepath")
                                gr.Markdown("按编号更新原批次。请上传完整脚本，未列出的台词会移出交付列表。")
                                batch_update_btn = gr.Button("按编号更新批次", size="sm")
                            with gr.Accordion("项目读法词表", open=False):
                                batch_glossary = gr.TextArea(label="每行一个「原词 = 读法」", lines=4, placeholder="OpenAI = 欧喷 A I")
                                batch_glossary_save = gr.Button("保存词表", size="sm")
                            with gr.Accordion("批次审听", open=False):
                                with gr.Row():
                                    batch_review_prepare = gr.Button("检查并准备连续审听", size="sm")
                                    batch_retake_btn = gr.Button("重跑待补录", size="sm", interactive=False)
                                batch_review_audio = gr.Audio(label="顺序审听", interactive=False, visible=False)
                                batch_review_filter = gr.Dropdown(label="筛选", choices=[
                                    ("全部", "all"), ("待审听", "pending"), ("已通过", "approved"),
                                    ("待补录", "retake"), ("有异常", "flagged"),
                                ], value="all")
                                batch_review_entries = gr.State([])
                                batch_review_table = gr.Dataframe(
                                    headers=["编号", "播放位置", "音频时长", "审听状态", "音频检查", "备注"],
                                    datatype=["str"] * 6, interactive=False, max_height=310, wrap=True,
                                )
                                batch_review_info = gr.Markdown("")
                            with gr.Accordion("时间轴导出", open=False, visible=False) as batch_timeline_panel:
                                batch_timeline_btn = gr.Button("生成时间轴 WAV", size="sm")
                                batch_timeline_wav = gr.DownloadButton("下载整轨 WAV", visible=False, size="sm")
                                batch_timeline_srt = gr.DownloadButton("下载时间轴 SRT", visible=False, size="sm")
                            with gr.Accordion("批次交付", open=False):
                                batch_export_subtitles = gr.Checkbox(label="为缺少字幕的音频补生成字幕", value=True)
                                batch_export_btn = gr.Button("生成交付 ZIP", size="sm")
                                batch_export_download = gr.DownloadButton("下载交付 ZIP", visible=False, size="sm")
                            with gr.Accordion("批次输出设置", open=False):
                                batch_output_dir = gr.Textbox(
                                    label="批次输出文件夹", interactive=False, max_lines=1, show_copy_button=True,
                                )
                                batch_choose_dir_btn = gr.Button(
                                    "更改文件夹", size="sm", visible=os.name == "nt",
                                )

                        with gr.Column(elem_id="studio-batch-inspector", min_width=0):
                            batch_line_heading = gr.Markdown("### 台词详情", elem_id="studio-batch-line-heading")
                            batch_line_empty = gr.Markdown("选择一条台词，即可编辑、试听或重跑。")
                            with gr.Column(visible=False, elem_id="studio-batch-line") as batch_line:
                                batch_line_text = gr.TextArea(label="所选台词", lines=3)
                                batch_spoken_text = gr.Textbox(label="应用词表后的朗读文本", interactive=False, visible=False)
                                with gr.Accordion("单句参数", open=False):
                                    batch_duration = gr.Number(label="时长系数（留空沿用角色设置）", minimum=0.5, maximum=2.0)
                                    batch_emotion = gr.Dropdown(label="情感", choices=_LINE_EMOTION_CHOICES, value="inherit")
                                    batch_strength = gr.Slider(0, 1, step=0.05, value=0.65, label="情感强度")
                                    batch_pause_ms = gr.Number(label="句尾停顿（毫秒）", minimum=0, maximum=10000, precision=0)
                                    batch_opts_save = gr.Button("保存单句参数", size="sm")
                                with gr.Accordion("审听记录", open=False):
                                    batch_review_state = gr.Dropdown(label="状态", choices=[
                                        (title, key) for key, title in studio_script.REVIEW_STATES.items()
                                    ], value="pending")
                                    batch_review_note = gr.TextArea(label="审听备注", lines=2)
                                    batch_review_save = gr.Button("保存审听记录", size="sm")
                                batch_line_note = gr.Textbox(label="结果说明", interactive=False, visible=False)
                                with gr.Row():
                                    batch_take_picker = gr.Dropdown(label="音频版本", choices=[], visible=False)
                                    batch_take_pin_btn = gr.Button("设为交付定稿", visible=False, size="sm", scale=0)
                                with gr.Column(visible=False) as batch_result:
                                    batch_audio = gr.Audio(
                                        label="所选台词试听", interactive=False, show_download_button=False,
                                    )
                                    with gr.Row(elem_id="studio-batch-result-actions"):
                                        batch_download = gr.DownloadButton("下载音频", size="sm", min_width=80)
                                        batch_srt_btn = gr.Button("生成字幕 SRT", size="sm", min_width=94)
                                        batch_folder = gr.Button(
                                            "打开文件夹", size="sm", min_width=86, visible=hasattr(os, "startfile"),
                                        )
                                    batch_output = gr.Textbox(
                                        label="保存位置", interactive=False, max_lines=1, show_copy_button=True,
                                    )
                                with gr.Row(elem_id="studio-batch-edit-actions"):
                                    batch_line_save = gr.Button("保存修改", size="sm", min_width=80)
                                    batch_line_run = gr.Button("重跑本条", variant="primary", size="sm", min_width=80)
                                batch_result_path = gr.State("")

        with gr.Tab("API 管理", id="api-admin", elem_id="studio-api-admin"):
            gr.HTML(
                '<iframe src="/api/v1/admin" class="studio-api-admin-frame" title="API 管理" loading="lazy"></iframe>',
                container=False,
            )

    with gr.Column(
        visible=False, elem_classes=["preset-modal-overlay"], elem_id="studio-batch-create-modal",
    ) as batch_create_modal:
        with gr.Column(elem_classes=["preset-modal-content"]):
            gr.Markdown("### 新建批次")
            batch_project = gr.Textbox(label="项目名称", max_lines=1, placeholder="例如 第 3 集")
            batch_csv = gr.File(
                label="多角色 CSV 或时间轴 SRT", file_types=[".csv", ".srt"], type="filepath",
            )
            gr.Markdown("CSV 填 `编号,角色,台词`，可加 `语言`。SRT 沿用生成页的音色和语言，保留每句起止时间。")
            batch_text = gr.TextArea(
                label="每行一条台词", lines=6, placeholder="第一句台词\n第二句台词",
            )
            with gr.Row():
                batch_create_cancel = gr.Button("取消")
                batch_create_btn = gr.Button("创建批次", variant="primary")

    # Save Preset Modal (global overlay, placed after all tabs)
    # ---------------------------------------------------------------------------
    with gr.Column(
        visible=False,
        elem_classes=["preset-modal-overlay"],
    ) as save_preset_modal:
        with gr.Column(elem_classes=["preset-modal-content"]):
            gr.Markdown(f"### {i18n('保存音色档案')}")
            modal_preset_preview = gr.Markdown(
                label=i18n("音色档案预览"),
                value=i18n("音色档案预览"),
            )
            modal_preset_name = gr.Textbox(
                label=i18n("音色档案名称"),
                placeholder=i18n("请输入音色档案名称"),
                value="",
            )
            with gr.Row():
                modal_cancel_btn = gr.Button(i18n("取消"), scale=1)
                modal_confirm_btn = gr.Button(
                    i18n("确认"), scale=1, variant="primary"
                )


    with gr.Column(
        visible=False,
        elem_classes=["preset-modal-overlay", "output-settings-modal-overlay"],
        elem_id="studio-output-settings-modal",
    ) as output_settings_modal:
        with gr.Column(elem_classes=["preset-modal-content", "output-settings-modal-content"]):
            gr.Markdown("### 输出设置")
            output_format = gr.Dropdown(
                choices=["wav", "mp3", "flac"],
                value=initial_output_format,
                label="输出格式",
                info="WAV 无损 · MP3 192 kbps · FLAC 无损压缩",
                elem_id="studio-output-format",
            )
            gr.Markdown("**本次输出文件夹**")
            with gr.Row():
                custom_output_dir_display = gr.Textbox(
                    label="本次输出文件夹（绝对路径）",
                    value=current_output_folder(),
                    interactive=False,
                    show_copy_button=True,
                    elem_id="studio-custom-output-dir",
                )
                custom_output_dir_btn = gr.Button("📁 更改", size="sm", min_width=90, scale=0)
            custom_output_dir_reset_btn = gr.Button("使用默认路径", size="sm")
            custom_output_dir_state = gr.State("")
            gr.Markdown("**默认输出根目录**")
            with gr.Row():
                default_output_dir = gr.Textbox(
                    label="默认输出根目录（绝对路径）",
                    value=_initial_output_dir,
                    show_copy_button=True,
                    info="点「📁 更改」用资源管理器选择；改完要点下面的「保存为默认输出设置」。",
                    elem_id="studio-default-output-dir",
                )
                default_output_dir_btn = gr.Button("📁 更改", size="sm", min_width=90, scale=0)
            save_default_output_btn = gr.Button("保存为默认输出设置", variant="secondary")
            output_settings_msg = gr.Markdown("")
            with gr.Row():
                normalize_loudness = gr.Checkbox(
                    label="峰值归一化（-1 dBFS）",
                    value=False,
                    info="可选后期：把生成音频的峰值统一到 -1 dBFS，默认关闭。",
                )
                trim_silence = gr.Checkbox(
                    label="裁剪首尾静音",
                    value=False,
                    info="可选后期：按 -45 dBFS 阈值裁掉首尾静音，保留 80ms 余量，默认关闭。",
                )
            with gr.Row():
                output_settings_close_btn = gr.Button("完成", variant="primary")

    with gr.Column(
        visible=False, elem_classes=["preset-modal-overlay"], elem_id="studio-output-migration",
    ) as output_migration_modal:
        with gr.Column(elem_classes=["preset-modal-content", "output-settings-modal-content"]):
            gr.Markdown("### 更改默认输出根目录")
            output_migration_summary = gr.Markdown()
            output_migration_state = gr.State()
            output_migration_action = gr.Radio(
                [("仅更改保存位置", "leave"), ("复制成品", "copy"), ("迁移成品", "move")],
                value="leave", label="原文件处理方式", elem_id="studio-output-migration-action",
            )
            output_migration_scope = gr.Radio(
                [("全部成品", "all"), ("指定角色文件夹", "selected")],
                value="all", label="处理范围", visible=False, elem_id="studio-output-migration-scope",
            )
            output_migration_groups = gr.CheckboxGroup(
                label="选择角色文件夹", visible=False, elem_id="studio-output-migration-groups",
            )
            with gr.Row():
                output_migration_cancel = gr.Button("取消")
                output_migration_apply = gr.Button("确认更改", variant="primary", elem_id="studio-output-migration-apply")

    with gr.Column(
        visible=False,
        elem_classes=["preset-modal-overlay", "emotion-modal-overlay"],
        elem_id="studio-emotion-settings-modal",
    ) as emotion_settings_modal:
        with gr.Column(elem_classes=["preset-modal-content", "emotion-modal-content"]):
            gr.Markdown("### 情感控制")
            with gr.Column(elem_id="studio-emotion-body"):
                experimental_checkbox = gr.Checkbox(label=i18n("显示实验功能"), value=False, visible=LOAD_QWEN_EMO)
                # 情感控制选项部分
                with gr.Row():
                    emo_control_method = gr.Radio(
                        choices=EMO_CHOICES_OFFICIAL,
                        type="index",
                        value=EMO_CHOICES_OFFICIAL[0], label=i18n("情感控制方式"))
                    # we MUST have an extra, INVISIBLE list of *all* emotion control
                    # methods so that gr.Dataset() can fetch ALL control mode labels!
                    # otherwise, the gr.Dataset()'s experimental labels would be empty!
                    emo_control_method_all = gr.Radio(
                        choices=EMO_CHOICES_ALL,
                        type="index",
                        value=EMO_CHOICES_ALL[0], label=i18n("情感控制方式"),
                        visible=False)  # do not render
                # 情感参考音频部分
                with gr.Group(visible=False) as emotion_reference_group:
                    with gr.Row():
                        emo_upload = gr.Audio(
                            label=i18n("上传情感参考音频"), type="filepath",
                            elem_id="studio-emotion-audio",
                        )
                    gr.Markdown(i18n("音色提示：建议情感权重从 0.65 以内开始；0.7 以上可能改变音高或音色，参考音色与情感参考音域差异大时尤其明显。"))
                    gr.Markdown(i18n("尽量选用同性别或音域相近的情感参考音频；跨性别/跨音域时，即使 0.65 也可能拉偏音高。"))

                # 情感随机采样
                with gr.Row(visible=False) as emotion_randomize_group:
                    emo_random = gr.Checkbox(label=i18n("情感随机采样"), value=False)

                # 情感向量控制部分
                with gr.Group(visible=False) as emotion_vector_group:
                    with gr.Row(elem_id="studio-emotion-vectors"):
                        with gr.Column(min_width=0):
                            vec1 = gr.Slider(label=i18n("喜"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec2 = gr.Slider(label=i18n("怒"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec3 = gr.Slider(label=i18n("哀"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec4 = gr.Slider(label=i18n("惧"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                        with gr.Column(min_width=0):
                            vec5 = gr.Slider(label=i18n("厌恶"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec6 = gr.Slider(label=i18n("低落"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec7 = gr.Slider(label=i18n("惊喜"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                            vec8 = gr.Slider(label=i18n("平静"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                    gr.Markdown(i18n("音色提示：高权重情感向量可能推高或压低音高、降低音色相似度；建议先从中等强度试听。"))

                with gr.Group(visible=False) as emo_text_group:
                    create_experimental_warning_message()
                    with gr.Row():
                        emo_text = gr.Textbox(label=i18n("情感描述文本"),
                                              placeholder=i18n("请输入情绪描述（或留空以自动使用目标文本作为情绪描述）"),
                                              value="",
                                              info=i18n("例如：委屈巴巴、危险在悄悄逼近"))

                with gr.Row(visible=False) as emo_weight_group:
                    emo_weight = gr.Slider(label=i18n("情感权重"), minimum=0.0, maximum=1.0, value=0.65, step=0.01)
            with gr.Row(elem_id="studio-emotion-footer"):
                emotion_settings_close_btn = gr.Button("完成", variant="primary")

    def on_example_click(example):
        print(f"Example clicked: ({len(example)} values) = {example!r}")
        updates = [
            gr.update(value=example[0]),
            gr.update(value=example[1]),
            gr.update(value=example[2]),
            gr.update(value=example[3]),
            gr.update(value=example[4]),
            gr.update(value=example[5]),
            gr.update(value=example[6]),
            gr.update(value=example[7]),
            gr.update(value=example[8]),
            gr.update(value=example[9]),
            gr.update(value=example[10]),
            gr.update(value=example[11]),
            gr.update(value=example[12]),
            gr.update(value=example[13]),
        ]
        # v2.5: also restore the per-example language
        if IS_V25:
            updates.append(gr.update(value=example[14]))
        return updates

    # click() event works on both desktop and mobile UI
    example_outputs = [prompt_audio,
                                 emo_control_method,
                                 input_text_single,
                                 emo_upload,
                                 emo_weight,
                                 emo_text,
                                 vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8]
    if IS_V25:
        example_outputs.append(lang_dropdown)
    def on_example_pick(example_id):
        try:
            index = int(example_id)
        except (TypeError, ValueError):
            return [gr.update() for _ in example_outputs]
        if index < 0 or index >= len(example_cases):
            return [gr.update() for _ in example_outputs]
        return on_example_click(example_cases[index])

    example_picker.input(on_example_pick,
                        inputs=[example_picker],
                        outputs=example_outputs
    ).success(
        fn=lambda: gr.update(value=""),
        outputs=[load_preset_dropdown],
        api_name=False,
    )


    def on_input_text_change(text, max_text_tokens_per_segment, lang_choice):
        if IS_EXTERNAL:
            return gr.update()
        if text and len(text) > 0:
            if IS_V25:
                lang_prefix = f'<|{(lang_choice or "ZH").lower()}|> '
                segments = tts.split_text_by_tokens(
                    text,
                    int(max_text_tokens_per_segment),
                    lang_prefix,
                )
                data = []
                for i, segment_str in enumerate(segments):
                    tokens_count = len(tts.tokenizer.encode(
                        lang_prefix + segment_str,
                        allowed_special='all',
                    ))
                    data.append([i, segment_str, tokens_count])
            else:
                text_tokens_list = tts.tokenizer.tokenize(text)
                segments = tts.tokenizer.split_segments(text_tokens_list, max_text_tokens_per_segment=int(max_text_tokens_per_segment))
                data = []
                for i, s in enumerate(segments):
                    segment_str = ''.join(s)
                    tokens_count = len(s)
                    data.append([i, segment_str, tokens_count])
            return {
                segments_preview: gr.update(value=data, visible=True, type="array"),
            }
        else:
            df = pd.DataFrame([], columns=[i18n("序号"), i18n("分句内容"), i18n("Token数")])
            return {
                segments_preview: gr.update(value=df),
            }

    # 术语词汇表事件处理函数
    def on_add_glossary_term(term, reading_zh, reading_en):
        """添加术语到词汇表并自动保存"""
        if IS_V25 or not hasattr(tts, 'normalizer'):
            return gr.update()
        term = term.rstrip()
        reading_zh = reading_zh.rstrip()
        reading_en = reading_en.rstrip()

        if not term:
            gr.Warning(i18n("请输入术语"))
            return gr.update()
            
        if not reading_zh and not reading_en:
            gr.Warning(i18n("请至少输入一种读法"))
            return gr.update()
        

        # 构建读法数据
        if reading_zh and reading_en:
            reading = {"zh": reading_zh, "en": reading_en}
        elif reading_zh:
            reading = {"zh": reading_zh}
        elif reading_en:
            reading = {"en": reading_en}
        else:
            reading = reading_zh or reading_en

        # 添加到词汇表
        tts.normalizer.term_glossary[term] = reading

        # 自动保存到文件
        try:
            tts.normalizer.save_glossary_to_yaml(tts.glossary_path)
            gr.Info(i18n("词汇表已更新"), duration=1)
        except Exception as e:
            gr.Error(i18n("保存词汇表时出错"))
            print(f"Error details: {e}")
            return gr.update()

        # 更新Markdown表格
        return gr.update(value=format_glossary_markdown())
        

    def on_method_change(mode):
        mode_labels = {1: "参考音频", 2: "情感向量", 3: "文本描述"}
        return (
            gr.update(visible=mode == 1),
            gr.update(visible=mode in (2, 3)),
            gr.update(visible=mode == 2),
            gr.update(visible=mode == 3),
            gr.update(visible=mode in mode_labels),
            gr.update(value="情感控制 · " + mode_labels.get(mode, "跟随参考")),
        )

    emo_control_method.change(
        on_method_change, inputs=[emo_control_method],
        outputs=[emotion_reference_group, emotion_randomize_group, emotion_vector_group,
                 emo_text_group, emo_weight_group, emotion_settings_open_btn],
        queue=False, api_name=False,
    )

    def on_experimental_change(is_experimental, current_mode_index):
        # 切换情感控制选项
        new_choices = EMO_CHOICES_EXPERIMENTAL if is_experimental else EMO_CHOICES_OFFICIAL
        # if their current mode selection doesn't exist in new choices, reset to 0.
        # we don't verify that OLD index means the same in NEW list, since we KNOW it does.
        new_index = current_mode_index if current_mode_index < len(new_choices) else 0

        return (
            gr.update(choices=new_choices, value=new_choices[new_index]),
            gr.update(choices=example_choice_items(is_experimental), value=None),
        )

    experimental_checkbox.change(
        on_experimental_change,
        inputs=[experimental_checkbox, emo_control_method],
        outputs=[emo_control_method, example_picker]
    )

    def on_glossary_checkbox_change(is_enabled):
        """控制术语词汇表的可见性"""
        if IS_V25 or not hasattr(tts, 'normalizer'):
            return gr.update(visible=False)
        tts.normalizer.enable_glossary = is_enabled
        return gr.update(visible=is_enabled)

    glossary_checkbox.change(
        on_glossary_checkbox_change,
        inputs=[glossary_checkbox],
        outputs=[glossary_accordion]
    )

    input_text_single.change(
        on_input_text_change,
        inputs=[input_text_single, max_text_tokens_per_segment, lang_dropdown],
        outputs=[segments_preview]
    )

    max_text_tokens_per_segment.change(
        on_input_text_change,
        inputs=[input_text_single, max_text_tokens_per_segment, lang_dropdown],
        outputs=[segments_preview]
    )

    if IS_V25:
        lang_dropdown.change(
            on_input_text_change,
            inputs=[input_text_single, max_text_tokens_per_segment, lang_dropdown],
            outputs=[segments_preview]
        )

    for reference in (prompt_audio, emo_upload):
        reference.upload(
            validate_reference_upload, inputs=[reference], outputs=[reference],
            show_progress="hidden", api_name=False,
        )

    prompt_audio.change(
        update_save_preset_button,
        inputs=[prompt_audio],
        outputs=[save_preset_btn]
    )

    def on_demo_load(previous):
        names = list_presets()
        selected = "" if IS_KOKORO or IS_QWEN_DESIGN else preferred_synthesis_preset(names, previous)
        managed = selected or (names[0] if names else "")
        updates = {
            load_preset_dropdown: preset_dropdown_update(names, selected, synthesis=True),
            manage_preset_dropdown: preset_dropdown_update(names, managed),
        }
        if selected:
            preset_updates = on_synthesis_preset_input(selected)
            if prompt_audio in preset_updates:
                updates.update(preset_updates)
                updates[save_preset_btn] = update_save_preset_button(True)

        if not IS_V25 and hasattr(tts, "normalizer"):
            try:
                tts.normalizer.load_glossary_from_yaml(tts.glossary_path)
                updates[glossary_table] = gr.update(value=format_glossary_markdown())
            except Exception as exc:
                gr.Error(i18n("加载词汇表时出错"))
                print(f"Failed to reload glossary on page load: {exc}")
        return updates

    # 术语词汇表事件绑定
    btn_add_term.click(
        on_add_glossary_term,
        inputs=[glossary_term, glossary_reading_zh, glossary_reading_en],
        outputs=[glossary_table]
    )

    # Preset event bindings
    _preset_load_outputs = [
        experimental_checkbox,
        emo_control_method,
        prompt_audio,
        emo_upload,
        emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text,
        emo_random,
        do_sample,
        top_p,
        top_k,
        temperature,
        length_penalty,
        num_beams,
        repetition_penalty,
        max_mel_tokens,
        max_text_tokens_per_segment,
    ]
    _preset_save_inputs = [
        prompt_audio,
        emo_control_method,
        emo_upload,
        emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text,
        emo_random,
        do_sample,
        top_p,
        top_k,
        temperature,
        length_penalty,
        num_beams,
        repetition_penalty,
        max_mel_tokens,
        max_text_tokens_per_segment,
    ]
    _preset_design_inputs = [voice_description, voice_avoid] if HAS_VOICE_DESIGN else []
    _vox_design_outputs = [voice_description, voice_avoid] if IS_VOXCPM else []

    remember_preset = "(name) => window.indexTTSVoicePreference.write(name)"

    demo.load(
        on_demo_load,
        inputs=[previous_preset],
        outputs=[glossary_table, load_preset_dropdown, manage_preset_dropdown, save_preset_btn,
                 *_preset_load_outputs, *_vox_design_outputs],
        js="() => [window.indexTTSVoicePreference.read()]",
    )

    def on_synthesis_preset_input(name):
        updates = on_preset_load(name) if name else {prompt_audio: gr.update(value=None)}
        if IS_VOXCPM and prompt_audio in updates and name:
            preset = load_preset(name) or {}
            if description := preset.get("voice_description"):
                updates[voice_description] = gr.update(value=description)
            updates[voice_avoid] = gr.update(value=preset.get("voice_avoid") or "")
        return updates

    load_preset_dropdown.input(
        on_synthesis_preset_input,
        inputs=[load_preset_dropdown],
        outputs=[*_preset_load_outputs, *_vox_design_outputs],
        api_name="on_preset_load",
    ).success(
        fn=None, inputs=[load_preset_dropdown], outputs=None, js=remember_preset, api_name=False,
    )

    # A manually supplied or example recording is independent of the selected archive.
    gr.on(
        triggers=[prompt_audio.upload, prompt_audio.stop_recording, prompt_audio.clear],
        fn=lambda: gr.update(value=""),
        outputs=[load_preset_dropdown],
        api_name=False,
    )

    # Audio generation tab: save current state as preset (opens modal)
    save_preset_btn.click(
        open_save_preset_modal,
        inputs=_preset_save_inputs,
        outputs=[save_preset_modal, modal_preset_preview, modal_preset_name],
    )

    # Save preset modal: confirm
    modal_confirm_btn.click(
        confirm_save_preset_from_modal,
        inputs=[modal_preset_name, *_preset_save_inputs, *_preset_design_inputs],
        outputs=[save_preset_modal, load_preset_dropdown, manage_preset_dropdown],
    )

    # Save preset modal: cancel
    modal_cancel_btn.click(
        close_save_preset_modal,
        inputs=[],
        outputs=[save_preset_modal],
    )

    voice_panel_outputs = [
        preset_details_markdown, apply_preset_btn, delete_preset_btn, voice_lib_status,
        voice_choice, voice_upload, voice_add_btn, voice_use_best_btn,
        voice_use_selected_btn, voice_delete_btn, voice_material_actions, preset_output_folder,
    ]

    def refresh_voice_panel(name, current_material=None, *, clear_upload=False):
        enabled = _voice_library_root(name) is not None
        choices = _voice_lib_choices_for(name) if enabled else []
        selected = current_material if current_material in choices else next(iter(choices), None)
        interactive = gr.update(interactive=enabled)
        return (
            format_preset_details(name),
            interactive,
            interactive,
            _render_voice_library(name),
            gr.update(choices=choices, value=selected, interactive=enabled),
            gr.update(value=None, interactive=enabled) if clear_upload else interactive,
            interactive,
            interactive,
            interactive,
            interactive,
            gr.update(visible=enabled),
            gr.update(value=str(studio_out.result_directory(STUDIO_DATA_DIR, voice_preset=name)) if enabled else "",
                      visible=enabled),
        )

    def on_managed_preset_change(name):
        return refresh_voice_panel(name, clear_upload=True)

    manage_preset_dropdown.change(
        on_managed_preset_change,
        inputs=[manage_preset_dropdown],
        outputs=voice_panel_outputs,
        api_name=False,
    )
    # The tab can mount after the synthesis view has loaded the default archive.
    voices_tab.select(
        refresh_voice_panel,
        inputs=[manage_preset_dropdown, voice_choice],
        outputs=voice_panel_outputs,
        api_name=False,
    )

    def apply_managed_preset(name):
        if IS_QWEN_DESIGN:
            if not name:
                raise gr.Error("请先选择一个音色档案。")
            preset = load_preset(name) or {}
            description = (preset.get("voice_description") or "").strip()
            if not description:
                raise gr.Error("此档案没有音色描述。要使用档案录音，请切换到支持参考音频的模型。")
            updates = {
                voice_description: gr.update(value=description),
                voice_avoid: gr.update(value=preset.get("voice_avoid") or ""),
                load_preset_dropdown: gr.update(value=name),
                studio_tabs: gr.update(selected="generate"),
            }
            language = preset.get("voice_design_language")
            if language in ACTIVE_LANGUAGES:
                updates[lang_dropdown] = gr.update(value=language)
                seed = preset.get("voice_design_seed")
                if type(seed) is int and 0 <= seed <= studio_generation.MAX_SEED:
                    updates[seed_input] = gr.update(value=seed)
            return updates
        updates = on_synthesis_preset_input(name)
        if prompt_audio in updates:
            updates[load_preset_dropdown] = gr.update(value=name)
            updates[studio_tabs] = gr.update(selected="generate")
            if IS_QWEN:
                updates[reference_transcript] = gr.update(value="")
            if IS_VOXCPM:
                updates[voice_design_mode] = gr.update(value="reference")
                updates[voice_reference_group] = gr.update(visible=True)
        return updates

    apply_preset_btn.click(
        apply_managed_preset,
        inputs=[manage_preset_dropdown],
        outputs=[*_preset_load_outputs, load_preset_dropdown, studio_tabs,
                 *_preset_design_inputs,
                 *([lang_dropdown, seed_input] if IS_QWEN_DESIGN else []),
                 *([reference_transcript] if IS_QWEN else []),
                 *([voice_design_mode, voice_reference_group] if IS_VOXCPM else [])],
    ).success(
        fn=None, inputs=[load_preset_dropdown], outputs=None, js=remember_preset, api_name=False,
    )

    # Preset management tab: delete preset
    delete_preset_btn.click(
        on_preset_delete,
        inputs=[manage_preset_dropdown, load_preset_dropdown],
        outputs=[load_preset_dropdown, manage_preset_dropdown],
    )

    # Preset management tab: refresh list
    refresh_preset_btn.click(
        refresh_preset_choices,
        inputs=[load_preset_dropdown, manage_preset_dropdown],
        outputs=[load_preset_dropdown, manage_preset_dropdown],
    ).success(
        refresh_voice_panel,
        inputs=[manage_preset_dropdown, voice_choice],
        outputs=voice_panel_outputs,
        api_name=False,
    )

    # Preset management tab: create from current state
    create_preset_btn.click(
        on_preset_save,
        inputs=[create_preset_name, *_preset_save_inputs, *_preset_design_inputs],
        outputs=[load_preset_dropdown, manage_preset_dropdown],
    )

    custom_output_dir_btn.click(
        choose_custom_output_dir,
        inputs=[custom_output_dir_display],
        outputs=[custom_output_dir_state, custom_output_dir_display],
    )
    custom_output_dir_reset_btn.click(
        reset_custom_output_dir,
        inputs=[load_preset_dropdown, voice_design_mode],
        outputs=[custom_output_dir_state, custom_output_dir_display],
    )
    default_output_dir_btn.click(
        choose_default_output_dir,
        inputs=[default_output_dir],
        outputs=[default_output_dir],
    )
    def output_settings_result(result, action, custom_state, voice_preset, design_mode, managed, saved):
        new_root = studio_out.directory_path(STUDIO_DATA_DIR, result["settings"]["default_output_dir"])
        updates = {
            output_settings_modal: gr.update(visible=True),
            output_migration_modal: gr.update(visible=False),
            output_settings_msg: studio_output_migration.result_message(result, action),
            default_output_dir: str(new_root),
            custom_output_dir_display: current_output_folder(custom_state, voice_preset, design_mode),
            preset_output_folder: gr.update(
                value=str(studio_out.result_directory(STUDIO_DATA_DIR, voice_preset=managed)) if managed else "",
                visible=bool(managed),
            ),
        }
        if action == "move" and saved:
            relocated = studio_out.relocated_path(STUDIO_DATA_DIR, saved)
            if relocated.is_file() and relocated != Path(saved):
                updates[result_path] = str(relocated)
                updates[output_path_display] = str(relocated)
        return updates

    def prepare_output_change(folder, fmt, custom_state, voice_preset, design_mode, managed, saved):
        try:
            change = studio_output_migration.plan(STUDIO_DATA_DIR, folder)
            if not change["changed"]:
                result = studio_output_migration.change_settings(
                    STUDIO_DATA_DIR, folder, fmt, expected_source=change["source"],
                )
                return output_settings_result(result, "leave", custom_state, voice_preset, design_mode, managed, saved)
        except (OSError, ValueError) as exc:
            return {output_settings_msg: "保存失败：" + html.escape(str(exc))}
        change["format"] = fmt
        summary = (
            f"原目录　{html.escape(change['source'])}  \n新目录　{html.escape(change['destination'])}"
        )
        actions = [("仅更改保存位置", "leave")]
        if change["groups"]:
            actions += [("复制成品", "copy"), ("迁移成品", "move")]
            total = sum(group["audio"] for group in change["groups"])
            summary += f"\n\n找到 {total} 个成品音频，匹配的字幕会一同处理。"
        else:
            summary += "\n\n" + (change["notice"] or "原目录没有可处理的 Studio 成品。")
        choices = [
            (f"{group['name']} · {group['audio']} 个音频 · {group['subtitles']} 个字幕", group["name"])
            for group in change["groups"]
        ]
        return {
            output_settings_modal: gr.update(visible=False),
            output_migration_modal: gr.update(visible=True),
            output_migration_state: change,
            output_migration_summary: summary,
            output_migration_action: gr.update(choices=actions, value="leave"),
            output_migration_scope: gr.update(value="all", visible=False),
            output_migration_groups: gr.update(choices=choices, value=[], visible=False),
        }

    def apply_output_change(change, action, scope, groups, custom_state, voice_preset, design_mode, managed, saved,
                            progress=gr.Progress()):
        if not change:
            raise gr.Error("请重新打开输出目录确认窗口。")
        try:
            result = studio_output_migration.change_settings(
                STUDIO_DATA_DIR, change["destination"], change["format"], action=action,
                groups=(groups or []) if scope == "selected" else None,
                expected_source=change["source"], progress=progress,
            )
        except (OSError, ValueError) as exc:
            raise gr.Error("无法更改输出目录：" + str(exc)) from exc
        return {
            **output_settings_result(result, action, custom_state, voice_preset, design_mode, managed, saved),
            output_migration_state: None,
        }

    _output_context_inputs = [
        custom_output_dir_state, load_preset_dropdown, voice_design_mode, manage_preset_dropdown, result_path,
    ]
    _output_change_outputs = [
        output_settings_modal, output_migration_modal, output_settings_msg,
        default_output_dir, custom_output_dir_display, preset_output_folder, output_migration_state,
        result_path, output_path_display,
    ]
    save_default_output_btn.click(
        prepare_output_change, inputs=[default_output_dir, output_format, *_output_context_inputs],
        outputs=[*_output_change_outputs, output_migration_summary, output_migration_action,
                 output_migration_scope, output_migration_groups],
        api_name=False,
    )
    gr.on(
        triggers=[output_migration_action.input, output_migration_scope.input],
        fn=lambda action, scope: (gr.update(visible=action != "leave"),
                                  gr.update(visible=action != "leave" and scope == "selected")),
        inputs=[output_migration_action, output_migration_scope],
        outputs=[output_migration_scope, output_migration_groups], queue=False, api_name=False,
    )
    output_migration_apply.click(
        apply_output_change,
        inputs=[output_migration_state, output_migration_action, output_migration_scope,
                output_migration_groups, *_output_context_inputs],
        outputs=_output_change_outputs, api_name=False,
    )
    output_migration_cancel.click(
        lambda: (gr.update(visible=False), gr.update(visible=True), None),
        outputs=[output_migration_modal, output_settings_modal, output_migration_state], queue=False, api_name=False,
    )

    output_format.change(
        lambda fmt: gr.update(value="输出设置 · " + studio_out.normalize_format(fmt).upper()),
        inputs=[output_format], outputs=[output_settings_open_btn], queue=False, api_name=False,
    )
    output_settings_open_btn.click(
        lambda custom, name, mode: (gr.update(visible=True), current_output_folder(custom, name, mode)),
        inputs=[custom_output_dir_state, load_preset_dropdown, voice_design_mode],
        outputs=[output_settings_modal, custom_output_dir_display], api_name=False,
    )
    output_settings_close_btn.click(
        lambda: gr.update(visible=False), inputs=[], outputs=[output_settings_modal], api_name=False,
    )
    emotion_settings_open_btn.click(
        lambda: gr.update(visible=True), inputs=[], outputs=[emotion_settings_modal], api_name=False,
    )
    emotion_settings_close_btn.click(
        lambda: gr.update(visible=False), inputs=[], outputs=[emotion_settings_modal], api_name=False,
    )
    voice_add_btn.click(add_voice_references, inputs=[manage_preset_dropdown, voice_upload], outputs=[voice_lib_status, voice_choice, voice_upload])
    voice_use_best_btn.click(use_best_voice_reference, inputs=[manage_preset_dropdown], outputs=[voice_lib_status, preset_details_markdown])
    voice_use_selected_btn.click(use_selected_voice_reference, inputs=[manage_preset_dropdown, voice_choice], outputs=[voice_lib_status, preset_details_markdown])
    voice_delete_btn.click(delete_voice_reference, inputs=[manage_preset_dropdown, voice_choice], outputs=[voice_lib_status, voice_choice, preset_details_markdown])

    _shared_generation_inputs = [
        emo_control_method, prompt_audio, input_text_single,
        lang_dropdown,
        emo_upload, emo_weight,
        vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
        emo_text, emo_random,
        max_text_tokens_per_segment,
        duration_factor,
        output_format,
        custom_output_dir_state,
        seed_input,
        normalize_loudness,
        trim_silence,
        *advanced_params,
    ]
    if IS_EXTERNAL:
        _shared_generation_inputs += [reference_transcript, builtin_voice]
    if HAS_VOICE_DESIGN:
        _shared_generation_inputs += [voice_design_mode, voice_description, voice_avoid]
    if IS_VOXCPM:
        voice_design_mode.change(
            lambda mode: gr.update(visible=mode == "reference"), inputs=[voice_design_mode],
            outputs=[voice_reference_group], queue=False, api_name=False,
        )

    def store_designed_voice(name, audio, metadata, active_preset):
        import soundfile as sf

        if not (name or "").strip():
            raise gr.Error("请输入档案名称。")
        name = safe_preset_name(name)
        rate, waveform = audio
        try:
            if not waveform.size:
                raise ValueError("生成结果没有可用音频。")
            with tempfile.TemporaryDirectory() as directory, mutex:
                if name in list_presets():
                    raise ValueError("这个档案名称已存在，请换一个名称。")
                clip = str(Path(directory) / "designed.wav")
                sf.write(clip, waveform, rate, subtype="PCM_16")
                save_preset(name, metadata, prompt_audio=clip)
                _sync_preset_prompt_material(name, clip)
        except (OSError, ValueError, RuntimeError) as exc:
            raise gr.Error(f"保存定制音色失败：{exc}") from exc
        gr.Info("定制音色已存入档案。")
        names = list_presets()
        return "", preset_dropdown_update(names, active_preset, synthesis=True), preset_dropdown_update(names, name)

    if HAS_VOICE_DESIGN:
        def save_designed_voice(name, saved, active_preset):
            import librosa

            saved = studio_out.relocated_path(STUDIO_DATA_DIR, saved) if saved else None
            if not saved or not saved.is_file():
                raise gr.Error("请先生成可试听的音频。")
            try:
                waveform, rate = librosa.load(saved, sr=None, mono=True, duration=15)
            except (OSError, ValueError, RuntimeError) as exc:
                raise gr.Error(f"读取定制音色失败：{exc}") from exc
            inference = next((
                ((item.get("settings") or {}).get("inference") or {})
                for item in studio_history.recent(STUDIO_DATA_DIR, 200) if item.get("output") == str(saved)
            ), {})
            metadata = {field: inference.get(field, "") for field in ("voice_description", "voice_avoid")}
            return store_designed_voice(name, (rate, waveform), metadata, active_preset)

        save_designed_voice_btn.click(
            save_designed_voice, inputs=[designed_voice_name, result_path, load_preset_dropdown],
            outputs=[designed_voice_name, load_preset_dropdown, manage_preset_dropdown], api_name=False,
        )

    def refresh_preview_presets(current):
        return preset_dropdown_update(list_presets(), current, synthesis=True)

    def refresh_design(current, preset):
        selection = designer_selection()
        configured = sessions.state()
        status = "请在模型管理中评估并启用一个音色定制模型。"
        if selection:
            status = model_name(selection[0])
            if configured:
                resident = configured["mode"] == "resident" and not configured["fallback"]
                status += " · " + ("双模型常驻" if resident else "按需加载")
        updates = {
            design_state: selection,
            design_status: status,
            design_workspace: gr.update(visible=bool(selection)),
            preview_preset: refresh_preview_presets(preset if selection == current else ""),
        }
        if selection != current:
            version = selection[0] if selection else None
            codes = languages(version) if version else ("ZH",)
            updates.update({
                preview_mode: gr.update(value="description", visible=version == VOXCPM),
                preview_reference_group: gr.update(visible=False),
                preview_reference: None,
                preview_language: gr.update(
                    choices=[(LANGUAGE_LABELS[lang], lang) for lang in codes], value=codes[0], visible=version == QWEN_DESIGN,
                ),
                preview_text: studio_voice_preview.sample_text(codes[0]),
                preview_state: None,
                preview_player: gr.update(value="", visible=False),
                preview_status: "试听最长 10 秒。满意后可保存到音色档案。",
                use_preview_btn: gr.update(interactive=False),
                save_preview_btn: gr.update(interactive=False),
            })
        return updates

    def render_voice_preview(selection, mode, reference, description, avoid, language, text, progress=gr.Progress()):
        import soundfile as sf

        if not selection or selection != designer_selection():
            raise gr.Error("请刷新试听设置，确认已启用音色定制模型。")
        version, revision = selection
        if version == VOXCPM and mode == "reference":
            if not reference:
                raise gr.Error("请先选择档案、上传或录制参考音色。")
            validate_generation_audio(reference, None)
        else:
            reference = None
        try:
            description = validate_voice_description(description, reference)
            avoid = validate_voice_avoid(avoid)
            audition = contextlib.nullcontext(tts) if HAS_VOICE_DESIGN else sessions.audition(version, revision, progress)
            with audition as engine:
                preview = studio_voice_preview.render(
                    engine, STUDIO_DATA_DIR / "outputs" / "gradio_tmp", text=text,
                    language=language, description=description, voice_avoid=avoid, reference=reference, progress=progress,
                )
        except (OSError, ValueError, RuntimeError) as exc:
            raise gr.Error(f"生成试听失败：{exc}") from exc
        rate, samples = preview.audio
        buffer = io.BytesIO()
        sf.write(buffer, samples, rate, format="WAV", subtype="PCM_16")
        wave = base64.b64encode(buffer.getbuffer()).decode("ascii")
        player = (
            '<audio controls controlslist="nodownload noremoteplayback" preload="metadata" '
            f'aria-label="音色试听" src="data:audio/wav;base64,{wave}"></audio>'
        )
        enabled = gr.update(interactive=True)
        return gr.update(value=player, visible=True), preview, f"试听就绪 · {preview.seconds:.1f} 秒", enabled, enabled

    def save_voice_preview(name, preview, active_preset):
        if preview is None:
            raise gr.Error("请先生成试听。")
        metadata = {
            "voice_description": preview.description,
            "voice_avoid": preview.voice_avoid,
            "voice_design_language": preview.language,
            "voice_design_seed": preview.seed,
        }
        return store_designed_voice(name, preview.audio, metadata, active_preset)

    def use_voice_preview(preview):
        if preview is None:
            raise gr.Error("请先生成试听。")
        if IS_KOKORO:
            raise gr.Error("当前主模型使用内置音色。请先将试听存入音色档案。")
        updates = {studio_tabs: gr.update(selected="generate")}
        updates[load_preset_dropdown] = gr.update(value="")
        if HAS_VOICE_DESIGN:
            updates[voice_description] = gr.update(value=preview.description)
            updates[voice_avoid] = gr.update(value=preview.voice_avoid)
        if IS_QWEN_DESIGN:
            updates[lang_dropdown] = gr.update(value=preview.language)
            updates[seed_input] = gr.update(value=preview.seed)
        else:
            updates[prompt_audio] = gr.update(value=preview.audio)
            if IS_VOXCPM:
                updates[voice_design_mode] = gr.update(value="reference")
                updates[voice_reference_group] = gr.update(visible=True)
            if HAS_LANGUAGE_MENU and preview.language in ACTIVE_LANGUAGES:
                updates[lang_dropdown] = gr.update(value=preview.language)
            if IS_QWEN:
                updates[reference_transcript] = gr.update(value="")
        return updates

    def load_preview_reference(name):
        reference = (load_preset(name) or {}).get("prompt_audio") if name else None
        if name and (not reference or not Path(reference).is_file()):
            gr.Warning("此档案没有可用的参考录音。")
            return None
        return validate_reference_upload(reference).get("value", reference)

    gr.on(
        triggers=[design_tab.select, refresh_design_btn.click], fn=refresh_design,
        inputs=[design_state, preview_preset],
        outputs=[design_state, design_status, design_workspace, preview_preset, preview_mode,
                 preview_reference_group, preview_reference, preview_language, preview_text,
                 preview_state, preview_player, preview_status, use_preview_btn, save_preview_btn],
        queue=False, api_name=False,
    )
    preview_mode.change(
        lambda mode: gr.update(visible=mode == "reference"), inputs=[preview_mode],
        outputs=[preview_reference_group], queue=False, api_name=False,
    )
    preview_preset.input(
        load_preview_reference, inputs=[preview_preset], outputs=[preview_reference], api_name=False,
    )
    preview_reference.upload(
        validate_reference_upload, inputs=[preview_reference], outputs=[preview_reference], api_name=False,
    )
    gr.on(
        triggers=[preview_reference.upload, preview_reference.stop_recording, preview_reference.clear],
        fn=lambda: "", outputs=[preview_preset], queue=False, api_name=False,
    )
    preview_language.input(
        studio_voice_preview.sample_text, inputs=[preview_language], outputs=[preview_text],
        queue=False, api_name=False,
    )
    render_preview_btn.click(
        render_voice_preview,
        inputs=[design_state, preview_mode, preview_reference, preview_description, preview_avoid, preview_language, preview_text],
        outputs=[preview_player, preview_state, preview_status, use_preview_btn, save_preview_btn],
        show_progress_on=[preview_status], concurrency_id="studio-current-result", api_name=False,
    )
    save_preview_btn.click(
        save_voice_preview, inputs=[preview_name, preview_state, load_preset_dropdown],
        outputs=[preview_name, load_preset_dropdown, manage_preset_dropdown], api_name=False,
    ).success(
        refresh_preview_presets, inputs=[preview_preset], outputs=[preview_preset], queue=False, api_name=False,
    )
    use_preview_btn.click(
        use_voice_preview, inputs=[preview_state],
        outputs=[studio_tabs, prompt_audio, load_preset_dropdown, lang_dropdown, reference_transcript,
                 voice_description, voice_avoid, voice_design_mode, voice_reference_group, seed_input],
        api_name=False,
    )
    if IS_QWEN:
        gr.on(
            triggers=[prompt_audio.upload, prompt_audio.stop_recording, prompt_audio.clear, load_preset_dropdown.input],
            fn=lambda: "", outputs=[reference_transcript], api_name=False,
        )
    _generation_outputs = [
        output_audio, output_path_display, download_result, result_details, generation_status,
        result_path, result_language, result_transcript, subtitle_details, srt_status, srt_text, gen_button,
    ]
    gen_event = gen_button.click(
        generate_current_result, inputs=[*_shared_generation_inputs, load_preset_dropdown], outputs=_generation_outputs,
        show_progress_on=[generation_status], concurrency_id="studio-current-result", api_name=False,
    )
    gen_event.success(fn=None, js="""() => {
        if (matchMedia('(max-width: 850px)').matches) {
            document.getElementById('studio-result-card')?.scrollIntoView({block: 'nearest'});
        }
    }""", api_name=False)
    for opener, accordion, section in (
        (advanced_open_btn, advanced_settings_group, "studio-advanced"),
        (history_open_btn, generation_history, "studio-history"),
    ):
        opener.click(
            lambda: gr.update(open=True), outputs=[accordion], queue=False, api_name=False,
        ).success(fn=None, js=f"() => document.getElementById('{section}')?.scrollIntoView({{block: 'start'}})",
                  api_name=False)
    gr.Button(visible=False).click(
        gen_single, inputs=_shared_generation_inputs, outputs=[output_audio, output_path_display],
        api_name="gen_single",
    )
    gr.Button(visible=False).click(
        gen_batch, inputs=[batch_text, *_shared_generation_inputs],
        outputs=[gr.Textbox(visible=False, label="批量进度与结果")], api_name="gen_batch",
    )
    replay_event = history_replay_btn.click(
        replay_history, inputs=[history_picker, custom_output_dir_state], outputs=_generation_outputs,
        show_progress_on=[generation_status], concurrency_id="studio-current-result", api_name=False,
    )
    replay_event.success(fn=None, js="""() => {
        document.getElementById('studio-result-card')?.scrollIntoView({block: 'center', behavior: 'smooth'});
    }""", api_name=False)

    history_filter_inputs = [history_query, history_project_filter, history_role_filter, history_favorites]
    history_refresh_inputs = [history_picker, *history_filter_inputs]

    batch_detail_outputs = [
        batch_line_heading, batch_line_empty, batch_line, batch_line_text,
        batch_line_save, batch_line_run, batch_line_note, batch_result,
        batch_audio, batch_download, batch_output, batch_result_path, batch_take_picker, batch_take_pin_btn,
        batch_spoken_text, batch_duration, batch_emotion, batch_strength, batch_pause_ms, batch_opts_save,
        batch_review_state, batch_review_note, batch_review_save,
    ]
    batch_view_outputs = [
        batch_work, batch_table, batch_row_picker, batch_summary, batch_progress,
        batch_output_dir, batch_choose_dir_btn, batch_run_btn, batch_retry_btn, batch_rerun_btn, batch_pause_btn,
        batch_resume_btn, batch_create_btn, batch_picker, batch_open_btn, batch_new_btn, active_batch_id,
        batch_update_panel, batch_update_btn, batch_export_btn, batch_export_download,
        batch_glossary, batch_glossary_save, batch_timeline_panel, batch_timeline_wav, batch_timeline_srt,
        batch_review_audio, batch_review_entries, batch_review_table, batch_review_info, batch_retake_btn,
        *batch_detail_outputs,
    ]

    def open_batch(batch_id):
        try:
            return batch_view(studio_batch.load(STUDIO_DATA_DIR, batch_id))
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc

    def create_batch(text, csv_path, project, *values):
        *generation_values, voice_preset = values
        batch = new_batch(text, generation_values, voice_preset=voice_preset, csv_path=csv_path, project=project)
        return gr.update(visible=False), "", None, "", *batch_view(batch, batches=studio_batch.choices(STUDIO_DATA_DIR))

    def update_batch_script(batch_id, csv_path, *generation_values):
        if not csv_path:
            raise gr.Error("请先上传新版 CSV。")
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
            if "roles" not in batch:
                raise ValueError("请打开一个多角色批次。")
            studio_generation.check_model(
                batch["settings"], current_model_version(), revision=model_choice.history_revision,
            )
            script = studio_batch.read_script(csv_path)
            roles = {}
            available_presets = set(list_presets())
            for item in script:
                validate_script_language(item)
                role = item["role"]
                if role not in batch["roles"] and role not in roles:
                    snapshot, mode, seed, _ = batch_role_settings(
                        role, generation_values, available_presets, baseline=batch,
                    )
                    roles[role] = {"settings": snapshot, "mode": mode, "seed": seed}
            counts = studio_batch.update_script(STUDIO_DATA_DIR, batch, script, roles)
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise gr.Error("无法更新脚本：" + str(exc)) from exc
        message = f"新增 {counts['added']} 条，修改 {counts['changed']} 条，移出 {counts['removed']} 条。"
        return None, *batch_view(batch, message=message, batches=studio_batch.choices(STUDIO_DATA_DIR))

    def export_batch_delivery(batch_id, add_missing):
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)

            def generate_subtitle(path, language, transcript):
                return studio_subtitles.generate_srt(path, language=language, transcript=transcript)

            path = studio_batch.export_delivery(
                STUDIO_DATA_DIR, batch, add_subtitles=generate_subtitle if add_missing else None,
            )
            download = batch_export_download.move_resource_to_block_cache(path)
            if download and Path(download) != path:
                path.unlink()
                path.parent.rmdir()
        except (OSError, RuntimeError, ValueError) as exc:
            raise gr.Error("无法生成交付包：" + str(exc)) from exc
        return gr.update(value=download, visible=True), "交付包已生成。"

    def save_batch_glossary(batch_id, text):
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
            studio_script.save_glossary(STUDIO_DATA_DIR, batch, text)
            affected = studio_batch.refresh_pronunciation(STUDIO_DATA_DIR, batch)
            studio_batch.save(STUDIO_DATA_DIR, batch)
        except (OSError, ValueError) as exc:
            raise gr.Error("无法保存词表：" + str(exc)) from exc
        return batch_view(batch, message=f"词表已保存。本批次有 {affected} 条读法更新。")

    def save_batch_line_options(batch_id, selection, duration, emotion, strength, pause_ms):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        rows = studio_batch.selected_rows(batch, selection)
        if len(rows) != 1:
            raise gr.Error("请选择一条台词。")
        try:
            studio_generation.check_model(
                batch["settings"], current_model_version(), revision=model_choice.history_revision,
            )
            options = studio_script.line_options(duration, emotion, strength, pause_ms)
            if ("duration_factor" in options and not HAS_DURATION_CONTROL
                    or "emotion" in options and IS_EXTERNAL):
                raise ValueError("当前模型不支持所选的时长或情感设置。")
            studio_batch.set_line_options(rows[0], options)
            studio_batch.save(STUDIO_DATA_DIR, batch)
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc
        return batch_view(batch, selection, message="单句参数已保存。改动后的台词可单独重跑。")

    def review_table_values(batch, entries, view):
        checks = {item["id"]: item for item in (entries or [])}
        table = []
        for row in batch["rows"]:
            review = row.get("review", {})
            state = review.get("state", "pending")
            audio = checks.get(row["id"], {})
            flags = audio.get("flags", [])
            if view != "all" and (not flags if view == "flagged" else state != view):
                continue
            start = studio_subtitles.srt_timestamp(audio["start"]) if audio else "—"
            duration = f"{audio['duration']:.2f} 秒" if audio else "—"
            table.append([row["id"], start, duration, studio_script.REVIEW_STATES[state],
                          "、".join(flags) if flags else "—", review.get("note", "")])
        return table

    def filter_batch_reviews(batch_id, entries, view):
        return review_table_values(studio_batch.load(STUDIO_DATA_DIR, batch_id), entries, view)

    def prepare_batch_review(batch_id, view):
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
            path, entries = studio_script.build_track(STUDIO_DATA_DIR, batch)
            audio = cache_batch_file(batch_review_audio, path)
            path.parent.rmdir()
        except (OSError, RuntimeError, ValueError) as exc:
            raise gr.Error("无法准备审听：" + str(exc)) from exc
        return (gr.update(value=audio, visible=True), entries, review_table_values(batch, entries, view),
                f"已准备 {len(entries)} 条。点击审听表中的台词，可从右侧记录结论。")

    def save_batch_review(batch_id, selection, state, note, entries, view):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        rows = studio_batch.selected_rows(batch, selection)
        if len(rows) != 1:
            raise gr.Error("请选择一条台词。")
        try:
            studio_batch.review_row(rows[0], state, note)
            studio_batch.save(STUDIO_DATA_DIR, batch)
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc
        retakes = any(row.get("review", {}).get("state") == "retake" for row in batch["rows"])
        table = batch_view(batch, selection)[1]
        return table, review_table_values(batch, entries, view), gr.update(interactive=retakes), "审听记录已保存。"

    def cache_batch_file(component, path):
        cached = component.move_resource_to_block_cache(path)
        if cached and Path(cached) != path:
            path.unlink()
        return cached

    def export_batch_timeline(batch_id):
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
            wav, entries = studio_script.build_track(STUDIO_DATA_DIR, batch, timed=True)
            srt = wav.with_suffix(".srt")
            srt.write_text(studio_script.timeline_srt(batch), encoding="utf-8")
            audio_path = cache_batch_file(batch_timeline_wav, wav)
            srt_path = cache_batch_file(batch_timeline_srt, srt)
            wav.parent.rmdir()
        except (OSError, RuntimeError, ValueError) as exc:
            raise gr.Error("无法导出时间轴：" + str(exc)) from exc
        overruns = [entry["id"] for entry in entries if any(flag.startswith("超时") for flag in entry["flags"])]
        message = "已按原 SRT 起点放置每句音频。"
        if overruns:
            message += f" {len(overruns)} 条超时，已保留完整音频。请核对编号 " + "、".join(overruns[:12]) + "。"
        return gr.update(value=audio_path, visible=True), gr.update(value=srt_path, visible=True), message

    def preview_batch_take(batch_id, selection, take_path):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        updates = list(batch_row_view(batch, selection, take_path=take_path))
        updates[3] = gr.update()
        return updates

    def pin_batch_take(batch_id, selection, take_path):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        rows = studio_batch.selected_rows(batch, selection)
        if len(rows) != 1 or not take_path:
            raise gr.Error("请选择一个音频版本。")
        try:
            studio_batch.choose_take(STUDIO_DATA_DIR, batch, rows[0], take_path)
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc
        return batch_view(batch, selection, message="已设为交付定稿。")

    def select_batch_rows(batch_id, selection):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        return gr.update(interactive=bool(selection)), *batch_row_view(batch, selection)

    def select_batch_table_row(batch_id, event: gr.SelectData):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        row_id = str(event.row_value[0]) if event.row_value else ""
        selected = [row["id"] for row in studio_batch.selected_rows(batch, [row_id])]
        return gr.update(value=selected), gr.update(interactive=bool(selected)), *batch_row_view(batch, selected)

    def change_batch_output_dir(batch_id):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        try:
            current = studio_batch.output_folder(STUDIO_DATA_DIR, batch)
            folder = studio_folder_picker.pick_folder(str(current.parent if "roles" in batch else current))
            if not folder:
                return gr.update(), gr.update()
            batch["output_dir"] = str(studio_out.resolve_output_dir(STUDIO_DATA_DIR, folder))
            batch["use_default_output"] = False
            studio_batch.save(STUDIO_DATA_DIR, batch)
        except (OSError, ValueError) as exc:
            raise gr.Error("无法更改批次文件夹：" + str(exc)) from exc
        return str(studio_batch.output_folder(STUDIO_DATA_DIR, batch)), "此后的生成将保存到新文件夹。"

    def edit_batch_row(batch_id, selection, text):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        rows = studio_batch.selected_rows(batch, selection)
        if len(rows) != 1:
            raise gr.Error("请选择一条台词来编辑。")
        try:
            studio_batch.edit(rows[0], str(text or "").strip())
            studio_batch.refresh_pronunciation(STUDIO_DATA_DIR, batch)
            studio_batch.save(STUDIO_DATA_DIR, batch)
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc
        return batch_view(batch, selection, message="台词已保存。")

    def run_batch(batch_id, selection, editor_text, new_seed, progress=gr.Progress(), *, action):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        selected_rows = studio_batch.selected_rows(batch, selection)
        if len(selected_rows) == 1 and str(editor_text or "").strip() != selected_rows[0]["text"]:
            raise gr.Error("请先保存选中台词的修改。")
        if action == "resume":
            previous = batch.get("run") or {}
            rows = studio_batch.selected_rows(batch, previous.get("remaining"))
            replace_seed = previous.get("new_seed", False)
        else:
            batch.pop("run", None)
            rows = studio_batch.rows_to_run(batch, selection, action)
            replace_seed = new_seed and action == "selected"
        if not rows:
            raise gr.Error("没有符合条件的台词。")
        pause = threading.Event()
        _batch_pause[batch_id] = pause
        attempted = set()
        try:
            for running in run_batch_rows(
                batch, rows, replace_seed, progress, should_pause=pause.is_set, remember_run=True,
            ):
                attempted.add(running)
                yield batch_view(batch, selection, busy=True, running_row=running, message="正在处理本批次…")
        finally:
            _batch_pause.pop(batch_id, None)
        failed = sum(row["status"] == "failed" for row in rows if row["id"] in attempted)
        status = f"本次完成 {len(attempted) - failed} 条，失败 {failed} 条。"
        if len(attempted) < len(rows):
            status = "批次已暂停。" + status
        yield batch_view(batch, selection, message=status)

    def pause_batch(batch_id):
        pause = _batch_pause.get(batch_id)
        if pause is not None:
            pause.set()
            gr.Info("当前台词保存后暂停。")

    _batch_queue = {"concurrency_id": "studio-batch", "api_name": False}
    demo.load(
        lambda: gr.update(choices=studio_batch.choices(STUDIO_DATA_DIR)),
        outputs=[batch_picker], queue=False, api_name=False,
    )
    batch_open_btn.click(
        open_batch, inputs=[batch_picker], outputs=batch_view_outputs,
        show_progress_on=[batch_open_btn], **_batch_queue,
    )
    batch_new_btn.click(
        lambda: gr.update(visible=True), outputs=[batch_create_modal], queue=False, api_name=False,
    )
    batch_create_cancel.click(
        lambda: gr.update(visible=False), outputs=[batch_create_modal], queue=False, api_name=False,
    )
    batch_create_btn.click(
        create_batch, inputs=[batch_text, batch_csv, batch_project, *_shared_generation_inputs, load_preset_dropdown],
        outputs=[batch_create_modal, batch_text, batch_csv, batch_project, *batch_view_outputs],
        show_progress_on=[batch_create_btn], **_batch_queue,
    )
    batch_update_btn.click(
        update_batch_script, inputs=[active_batch_id, batch_revision_csv, *_shared_generation_inputs],
        outputs=[batch_revision_csv, *batch_view_outputs], show_progress_on=[batch_update_btn], **_batch_queue,
    )
    batch_export_btn.click(
        export_batch_delivery, inputs=[active_batch_id, batch_export_subtitles],
        outputs=[batch_export_download, batch_progress], show_progress_on=[batch_export_btn], **_batch_queue,
    )
    batch_take_picker.input(
        preview_batch_take, inputs=[active_batch_id, batch_row_picker, batch_take_picker],
        outputs=batch_detail_outputs, show_progress="hidden", **_batch_queue,
    )
    batch_take_pin_btn.click(
        pin_batch_take, inputs=[active_batch_id, batch_row_picker, batch_take_picker],
        outputs=batch_view_outputs, show_progress="hidden", **_batch_queue,
    )
    batch_glossary_save.click(
        save_batch_glossary, inputs=[active_batch_id, batch_glossary], outputs=batch_view_outputs, **_batch_queue,
    )
    batch_opts_save.click(
        save_batch_line_options,
        inputs=[active_batch_id, batch_row_picker, batch_duration, batch_emotion, batch_strength, batch_pause_ms],
        outputs=batch_view_outputs, **_batch_queue,
    )
    batch_review_prepare.click(
        prepare_batch_review, inputs=[active_batch_id, batch_review_filter],
        outputs=[batch_review_audio, batch_review_entries, batch_review_table, batch_review_info],
        show_progress_on=[batch_review_prepare], **_batch_queue,
    )
    batch_review_filter.change(
        filter_batch_reviews, inputs=[active_batch_id, batch_review_entries, batch_review_filter],
        outputs=[batch_review_table], **_batch_queue,
    )
    batch_review_table.select(
        select_batch_table_row, inputs=[active_batch_id],
        outputs=[batch_row_picker, batch_rerun_btn, *batch_detail_outputs], show_progress="hidden", **_batch_queue,
    )
    batch_review_save.click(
        save_batch_review,
        inputs=[active_batch_id, batch_row_picker, batch_review_state, batch_review_note,
                batch_review_entries, batch_review_filter],
        outputs=[batch_table, batch_review_table, batch_retake_btn, batch_review_info], **_batch_queue,
    )
    batch_timeline_btn.click(
        export_batch_timeline, inputs=[active_batch_id],
        outputs=[batch_timeline_wav, batch_timeline_srt, batch_progress],
        show_progress_on=[batch_timeline_btn], **_batch_queue,
    )
    batch_row_picker.input(
        select_batch_rows, inputs=[active_batch_id, batch_row_picker],
        outputs=[batch_rerun_btn, *batch_detail_outputs], show_progress="hidden", **_batch_queue,
    )
    batch_table.select(
        select_batch_table_row, inputs=[active_batch_id],
        outputs=[batch_row_picker, batch_rerun_btn, *batch_detail_outputs], show_progress="hidden", **_batch_queue,
    )
    batch_choose_dir_btn.click(
        change_batch_output_dir, inputs=[active_batch_id], outputs=[batch_output_dir, batch_progress],
        show_progress_on=[batch_choose_dir_btn], **_batch_queue,
    )
    batch_line_save.click(
        edit_batch_row, inputs=[active_batch_id, batch_row_picker, batch_line_text],
        outputs=batch_view_outputs, show_progress="hidden", **_batch_queue,
    )
    for button, action in (
        (batch_run_btn, "pending"), (batch_retry_btn, "failed"),
        (batch_rerun_btn, "selected"), (batch_line_run, "selected"), (batch_resume_btn, "resume"),
        (batch_retake_btn, "retake"),
    ):
        batch_event = button.click(
            partial(run_batch, action=action),
            inputs=[active_batch_id, batch_row_picker, batch_line_text, batch_new_seed],
            outputs=batch_view_outputs, show_progress_on=[batch_progress], **_batch_queue,
        )
        batch_event.success(
            refresh_history, inputs=history_refresh_inputs, outputs=[history_picker, history_note], api_name=False,
        )
    batch_pause_btn.click(pause_batch, inputs=[active_batch_id], queue=False, api_name=False)
    batch_folder.click(open_result_folder, inputs=[batch_result_path], queue=False, api_name=False)

    def batch_result_subtitle(batch_id, selection, take_path):
        batch = studio_batch.load(STUDIO_DATA_DIR, batch_id)
        rows = studio_batch.selected_rows(batch, selection)
        if len(rows) != 1:
            raise gr.Error("请选择一条已有音频的台词。")
        row = rows[0]
        available = studio_batch.takes_for(batch, row, data_dir=STUDIO_DATA_DIR)
        take = next((item for item in available if item["path"] == take_path), row.get("result"))
        if take is None:
            raise gr.Error("请先选择要生成字幕的版本。")
        snapshot, _ = studio_batch.row_settings(batch, row)
        status, _ = make_subtitle(
            take["path"], take.get("lang", snapshot["inference"].get("lang")), take.get("text"),
        )
        return gr.update(value=status.get("value"), visible=True)

    batch_srt_btn.click(
        batch_result_subtitle, inputs=[active_batch_id, batch_row_picker, batch_take_picker], outputs=[batch_line_note],
        show_progress_on=[batch_srt_btn], **_batch_queue,
    )

    open_folder_btn.click(open_result_folder, inputs=[result_path], queue=False, api_name=False)

    def generate_result_subtitle(path, language, transcript):
        status, text = make_subtitle(path, language, transcript)
        return gr.update(visible=True, open=True), status, text

    srt_btn.click(
        generate_result_subtitle, inputs=[result_path, result_language, result_transcript],
        outputs=[subtitle_details, srt_status, srt_text],
        show_progress_on=[srt_btn], concurrency_id="studio-current-result", api_name=False,
    )

    def history_selection_actions(selected):
        count = len(selected or [])
        item = selected_history(selected)
        can_replay = bool(item and isinstance(item.get("settings"), dict) and type(item.get("seed")) is int)
        summary = ""
        if item:
            if can_replay:
                model = item["settings"].get("model")
                summary = f"{model_name(model)} · seed {item['seed']} · {str(item.get('output_format') or '').upper()}"
            else:
                summary = "这条历史只保存了基本信息，可复用台词。"
        return (
            gr.update(interactive=count == 1), gr.update(interactive=can_replay),
            gr.update(interactive=count >= 2), summary, gr.update(visible=bool(item)),
            (item.get("project") or "") if item else "",
            gr.update(value="取消定稿收藏" if item and item.get("favorite") else "收藏为定稿"),
            gr.update(visible=bool(item and item.get("batch_id") and item.get("row_id"))),
        )

    history_selection_outputs = [
        history_reuse_btn, history_replay_btn, ab_load_btn, history_details,
        history_archive_controls, history_project_edit, history_favorite_btn, history_pin_batch_btn,
    ]
    history_picker.change(
        history_selection_actions, inputs=[history_picker], outputs=history_selection_outputs,
        queue=False, api_name=False,
    )

    def update_history_archive(selected, project_name, query, project, role, favorites, *, toggle=False):
        item = selected_history(selected)
        if item is None:
            raise gr.Error("请选择一条生成记录。")
        try:
            studio_history.annotate(
                STUDIO_DATA_DIR, item["id"], project=None if toggle else project_name,
                favorite=not item.get("favorite") if toggle else None,
            )
        except (ValueError, OSError) as exc:
            raise gr.Error(str(exc)) from exc
        picker, message = refresh_history(selected, query, project, role, favorites)
        return picker, message, *history_selection_actions(picker["value"])

    for button, toggle in ((history_project_save, False), (history_favorite_btn, True)):
        button.click(
            partial(update_history_archive, toggle=toggle),
            inputs=[history_picker, history_project_edit, *history_filter_inputs],
            outputs=[history_picker, history_note, *history_selection_outputs],
            queue=False, api_name=False,
        )
    gr.on(
        triggers=[control.change for control in history_filter_inputs], fn=refresh_history,
        inputs=history_refresh_inputs, outputs=[history_picker, history_note], queue=False, api_name=False,
    )
    def pin_history_take(selected):
        item = selected_history(selected)
        if not item or not item.get("batch_id") or not item.get("row_id"):
            raise gr.Error("请选择一条批次生成历史。")
        try:
            batch = studio_batch.load(STUDIO_DATA_DIR, item["batch_id"])
            rows = studio_batch.selected_rows(batch, [item["row_id"]])
            if not rows:
                raise ValueError("这条台词已移出当前脚本。")
            studio_batch.choose_take(STUDIO_DATA_DIR, batch, rows[0], item["output"])
        except (OSError, ValueError) as exc:
            raise gr.Error(str(exc)) from exc
        return "已设为批次交付定稿。重新打开批次即可看到当前版本。"

    history_pin_batch_btn.click(
        pin_history_take, inputs=[history_picker], outputs=[history_note],
        show_progress_on=[history_pin_batch_btn], **_batch_queue,
    )
    ab_load_btn.click(load_ab_many, inputs=[history_picker], outputs=[ab_note] + ab_slot_audios)
    history_reuse_btn.click(
        load_history, inputs=[history_picker],
        outputs=[input_text_single, lang_dropdown, duration_factor, history_note],
    )
    for event in (gen_event, replay_event):
        event.success(
            refresh_history, inputs=history_refresh_inputs, outputs=[history_picker, history_note], api_name=False,
        )
    history_refresh_btn.click(
        refresh_history, inputs=history_refresh_inputs, outputs=[history_picker, history_note], api_name=False,
    )



if __name__ == "__main__":
    demo.queue(status_update_rate="auto", max_size=20)
    # Start Gradio non-blocking so our REST routes can be added to the FastAPI app it just created.
    studio_app, _local_url, _share_url = demo.launch(
        server_name=cmd_args.host, server_port=cmd_args.port, share=cmd_args.share,
        prevent_thread_lock=True,
    )
    try:
        from studio.api import register_studio_api
        from studio.manual import register_manual
        register_manual(studio_app, Path(current_dir))
        register_model_ui(studio_app, model_manager)
        register_studio_api(studio_app, tts, current_dir, host=cmd_args.host, port=cmd_args.port)
    except Exception:
        import traceback
        traceback.print_exc()
    try:
        demo.block_thread()
    except (KeyboardInterrupt, OSError):
        pass
    finally:
        try:
            demo.close()
        except Exception:
            pass
