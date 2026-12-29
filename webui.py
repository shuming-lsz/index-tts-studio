import html
import json
import os
import sys
import threading
import time

import warnings

warnings.filterwarnings("ignore", category=FutureWarning)
warnings.filterwarnings("ignore", category=UserWarning)

import pandas as pd

current_dir = os.path.dirname(os.path.abspath(__file__))
sys.path.append(current_dir)
sys.path.append(os.path.join(current_dir, "indextts"))

from studio import history as studio_history
from studio import output as studio_out
from studio import paths as studio_paths
from studio import voice as studio_voice
from studio import audio_post as studio_audio_post
from studio import subtitles as studio_subtitles
from studio import folder_picker as studio_folder_picker
from studio.runtime import apply_seed, inference_slot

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
parser.add_argument("--model_dir", type=str, default="./checkpoints", help="Model checkpoints directory")
parser.add_argument("--version", type=str, default="2.5", choices=["2", "2.5"], help="Model version to use")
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
    parser.error("IndexTTS Studio 只允许本机监听：--host 必须是 127.0.0.1、localhost 或 ::1。")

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

REQUIRED_FILES = {
    "2": ["bpe.model", "gpt.pth", "s2mel.pth", "wav2vec2bert_stats.pt"],
    "2.5": [
        "gpt.pth",
        "s2mel.pth",
        "codec.pth",
        "multilingual_zh_ja_yue_char_del.tiktoken",
        "wav2vec2bert_stats.pt",
    ],
}
MODEL_REPO = {
    "2": "IndexTeam/IndexTTS-2",
    "2.5": "IndexTeam/IndexTTS-2.5",
}
required_files = REQUIRED_FILES[cmd_args.version]
missing = [f for f in required_files if not os.path.exists(os.path.join(cmd_args.model_dir, f))]
if missing:
    print(
        f"Model directory {cmd_args.model_dir} is incomplete for v{cmd_args.version} "
        f"(missing: {', '.join(missing)}). Downloading {MODEL_REPO[cmd_args.version]}..."
    )
    from indextts.utils.model_download import snapshot_download
    try:
        snapshot_download(MODEL_REPO[cmd_args.version], local_dir=cmd_args.model_dir)
    except Exception as e:
        print(f"Failed to download model to {cmd_args.model_dir}: {e}")
        sys.exit(1)
    missing = [f for f in required_files if not os.path.exists(os.path.join(cmd_args.model_dir, f))]
    if missing:
        print(f"Failed to download model to {cmd_args.model_dir} (still missing: {', '.join(missing)}). Please download it manually.")
        sys.exit(1)
    print("Model downloaded successfully.")

from indextts.utils.model_download import ensure_config_available
try:
    ensure_config_available(cmd_args.model_dir, version=cmd_args.version)
except Exception as e:
    print(f"Failed to download config.yaml: {e}")
    sys.exit(1)

IS_V25 = cmd_args.version == "2.5"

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
else:
    from indextts.infer_v2 import IndexTTS2

i18n = I18nAuto(language="Auto")
MODE = 'local'

# Download example audio files if missing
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
LOAD_QWEN_EMO = cmd_args.qwen_emo or not LOW_VRAM

if LOW_VRAM:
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


tts = build_tts(use_accel=cmd_args.accel, use_torch_compile=cmd_args.torch_compile)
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

    existed = name in list_presets()
    try:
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
        ]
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
    )
    return (
        gr.update(visible=False),  # modal
        result[0],  # load_preset_dropdown
        result[1],  # manage_preset_dropdown
    )


def close_save_preset_modal():
    """Close the save-preset modal without saving."""
    return gr.update(visible=False)


def gen_single(emo_control_method,prompt, text,
               lang_choice,
               emo_ref_path, emo_weight,
               vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
               emo_text,emo_random,
               max_text_tokens_per_segment=120,
               duration_factor=1.0,
               output_format="wav",
               custom_output_dir="",
               seed=-1,
               normalize_loudness=False,
               trim_silence=False,
                *args, progress=gr.Progress()):
    try:
        final_output_path = studio_out.make_output_path(STUDIO_DATA_DIR, custom_output_dir, output_format)
    except Exception as exc:
        raise gr.Error("输出设置错误：" + str(exc))
    output_path = os.path.join(STUDIO_DATA_DIR, "outputs", "gradio_tmp", "_gradio_raw_" + str(time.time_ns()) + ".wav")
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    do_sample, top_p, top_k, temperature, \
        length_penalty, num_beams, repetition_penalty, max_mel_tokens = args
    seed_value = None
    try:
        seed_value = int(seed) if seed is not None and int(seed) >= 0 else None
    except (TypeError, ValueError):
        seed_value = None

    kwargs = {
        "do_sample": bool(do_sample),
        "top_p": float(top_p),
        "top_k": int(top_k) if int(top_k) > 0 else None,
        "temperature": float(temperature),
        "length_penalty": float(length_penalty),
        "num_beams": num_beams,
        "repetition_penalty": float(repetition_penalty),
        "max_mel_tokens": int(max_mel_tokens),
        # "typical_sampling": bool(typical_sampling),
        # "typical_mass": float(typical_mass),
    }
    if type(emo_control_method) is not int:
        emo_control_method = emo_control_method.value
    if emo_control_method == 0:  # emotion from speaker
        emo_ref_path = None  # remove external reference audio
    if emo_control_method == 1:  # emotion from reference audio
        pass
    if emo_control_method == 2:  # emotion from custom vectors
        vec = [vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8]
        vec = tts.normalize_emo_vec(vec, apply_bias=True)
    else:
        # don't use the emotion vector inputs for the other modes
        vec = None

    if emo_text == "":
        # erase empty emotion descriptions; `infer()` will then automatically use the main prompt
        emo_text = None

    print(f"Emo control mode:{emo_control_method},weight:{emo_weight},vec:{vec}")
    infer_kwargs = dict(
        spk_audio_prompt=prompt, text=text,
        output_path=output_path,
        emo_audio_prompt=emo_ref_path, emo_alpha=emo_weight,
        emo_vector=vec,
        use_emo_text=(emo_control_method==3), emo_text=emo_text, use_random=emo_random,
        verbose=cmd_args.verbose,
        max_text_tokens_per_segment=int(max_text_tokens_per_segment),
        **kwargs,
    )
    if IS_V25:
        infer_kwargs["lang"] = lang_choice or "ZH"
        infer_kwargs["duration_factor"] = float(duration_factor)
    try:
        # The model exposes progress as one shared attribute.  Set it only
        # after acquiring the generation slot, otherwise a waiting WebUI
        # request could overwrite a running API job's progress callback.
        with inference_slot(tts, progress):
            apply_seed(seed_value)
            output = tts.infer(**infer_kwargs)
        if not output or not os.path.isfile(output):
            raise gr.Error("生成失败：没有产生 WAV 文件。")
        if normalize_loudness or trim_silence:
            try:
                studio_audio_post.postprocess_wav(
                    output, normalize=bool(normalize_loudness), trim_silence=bool(trim_silence))
            except Exception as exc:
                raise gr.Error("音频后期处理失败：" + str(exc))
        try:
            studio_out.export_audio(output, final_output_path, output_format)
        except Exception as exc:
            raise gr.Error("输出文件保存失败：" + str(exc))
    finally:
        try:
            if os.path.isfile(output_path):
                os.remove(output_path)
        except OSError:
            pass
    # Cache this generated file for playback even when it was saved outside the installation.
    preview_path = output_audio.move_resource_to_block_cache(final_output_path)
    try:
        studio_history.add_entry(STUDIO_DATA_DIR, {
            "source": "ui", "text": text, "lang": (lang_choice or "ZH") if IS_V25 else "",
            "mode": str(emo_control_method), "duration_factor": float(duration_factor),
            "output_format": output_format, "output": str(final_output_path),
        })
    except Exception as exc:
        print("[Studio] history write failed: " + repr(exc), flush=True)
    return gr.update(value=preview_path, visible=True), gr.update(value=str(final_output_path))

def gen_batch(batch_text, emo_control_method, prompt, _single_text,
              lang_choice, emo_ref_path, emo_weight,
              vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
              emo_text, emo_random,
              max_text_tokens_per_segment, duration_factor,
              output_format, custom_output_dir, seed,
              normalize_loudness, trim_silence,
              *args, progress=gr.Progress()):
    """Synthesize one line per row, reusing the current generation settings."""
    lines = [line.strip() for line in str(batch_text or "").splitlines() if line.strip()]
    if not lines:
        gr.Warning("请先在「批量文本」里输入至少一行台词。")
        return gr.update(value="")
    if not prompt:
        gr.Warning("请先上传或录制参考音色。")
        return gr.update(value="")
    rows = []
    for index, line in enumerate(lines, 1):
        try:
            progress((index - 1) / len(lines), desc="批量生成 " + str(index) + "/" + str(len(lines)))
            result = gen_single(
                emo_control_method, prompt, line, lang_choice,
                emo_ref_path, emo_weight,
                vec1, vec2, vec3, vec4, vec5, vec6, vec7, vec8,
                emo_text, emo_random,
                max_text_tokens_per_segment, duration_factor,
                output_format, custom_output_dir, seed,
                normalize_loudness, trim_silence,
                *args, progress=progress,
            )
            path_update = result[1] if isinstance(result, (tuple, list)) and len(result) > 1 else None
            saved = path_update.get("value") if isinstance(path_update, dict) else str(path_update or "")
            rows.append("[" + str(index) + "/" + str(len(lines)) + "] 完成  " + str(saved))
        except Exception as exc:
            rows.append("[" + str(index) + "/" + str(len(lines)) + "] 失败  " + str(exc)[:200])
    progress(1.0, desc="批量生成完成")
    return gr.update(value="\n".join(rows))


def make_subtitle(audio_path, lang_choice):
    """Build an SRT for the current generation result with Whisper (CPU)."""
    path = os.path.abspath(str(audio_path or "").strip()) if str(audio_path or "").strip() else ""
    if not path or not os.path.isfile(path):
        gr.Warning("请先生成语音，再导出字幕。")
        return gr.update(value="未找到当前生成结果。"), gr.update(value="")
    try:
        result = studio_subtitles.generate_srt(path, language=lang_choice or None)
    except Exception as exc:
        print("[Studio] subtitle failed: " + repr(exc), flush=True)
        return gr.update(value="字幕生成失败：" + str(exc)[:300]), gr.update(value="")
    srt = (result.get("srt") or "").strip()
    if not srt:
        return gr.update(value="Whisper 没有识别出文本，无法生成字幕。"), gr.update(value="")
    srt_path = os.path.splitext(path)[0] + ".srt"
    try:
        with open(srt_path, "w", encoding="utf-8") as fh:
            fh.write(srt + "\n")
    except OSError as exc:
        return gr.update(value="字幕内容已生成，但保存文件失败：" + str(exc)[:200]), gr.update(value=srt)
    return gr.update(value="已保存字幕：" + srt_path), gr.update(value=srt)


def _ab_audio_value(path):
    """Return a cache-safe value for a gr.Audio component, or None."""
    if not path or not os.path.isfile(str(path)):
        return None
    try:
        return output_audio.move_resource_to_block_cache(str(path))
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


def refresh_ab_choices():
    return gr.update(choices=_history_choices())


def save_default_output_settings(output_dir, output_format):
    try:
        saved = studio_out.save_settings(STUDIO_DATA_DIR, output_dir, output_format)
        resolved = studio_out.resolve_output_dir(STUDIO_DATA_DIR)
        return "已保存默认输出设置：" + str(resolved) + " · " + saved["default_output_format"]
    except Exception as exc:
        return "保存失败：" + html.escape(str(exc))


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


def reset_custom_output_dir():
    try:
        default = str(studio_out.resolve_output_dir(STUDIO_DATA_DIR))
    except Exception as exc:
        gr.Warning("读取默认输出文件夹失败：" + str(exc))
        return gr.update(), gr.update()
    return gr.update(value=""), gr.update(value=default)


def choose_default_output_dir(current_value):
    try:
        chosen = studio_folder_picker.pick_folder(str(current_value or "").strip() or None)
    except Exception as exc:
        gr.Warning("无法打开文件夹选择窗口：" + str(exc))
        return gr.update()
    if not chosen:
        return gr.update()
    return gr.update(value=chosen)


def save_default_output_settings_and_refresh(output_dir, output_format, custom_state):
    """Save the default and refresh the absolute-path displays / session state."""
    message = save_default_output_settings(output_dir, output_format)
    try:
        new_default = str(studio_out.resolve_output_dir(STUDIO_DATA_DIR))
    except Exception:
        return message, gr.update(), gr.update(), gr.update()
    if str(custom_state or "").strip():
        return message, gr.update(value=new_default), gr.update(), gr.update()
    return message, gr.update(value=new_default), gr.update(value=new_default), gr.update(value="")


def _history_choices(limit=15):
    choices = []
    for item in studio_history.recent(STUDIO_DATA_DIR, limit):
        text = str(item.get("text", "")).replace("\n", " ").strip()
        if len(text) > 32:
            text = text[:32] + "…"
        stamp = str(item.get("time", ""))[5:16]
        label = (stamp + " · " + (text or "（无文本）") + " · " + str(item.get("lang") or "")) if stamp else (text or "（无文本）")
        choices.append((label, str(item.get("id", ""))))
    return choices


def refresh_history():
    choices = _history_choices()
    note = ("已载入 " + str(len(choices)) + " 条历史记录（保存在 data/history.jsonl）。选择一条后点“填入所选历史”。") if choices else "还没有生成历史。生成一次语音后这里会记录。"
    return gr.update(choices=choices, value=None), note


def load_history(history_id):
    item = studio_history.find(STUDIO_DATA_DIR, history_id) if history_id else None
    if item is None:
        return gr.update(), gr.update(), gr.update(), "未找到所选历史记录。"
    text = str(item.get("text", ""))
    lang = str(item.get("lang") or "ZH")
    if IS_V25 and lang not in ("ZH", "EN", "JA", "AR", "ES"):
        lang = "ZH"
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
        return '<div class="voice-lib-empty"><b>请先选择一个音色档案</b><p>选中档案后即可上传、分析和管理参考音频。</p></div>'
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


def update_prompt_audio():
    update_button = gr.update(interactive=True)
    return update_button

def create_warning_message(warning_text):
    return gr.HTML(f"<div style=\"padding: 0.5em 0.8em; border-radius: 0.5em; background: #ffa87d; color: #000; font-weight: bold\">{html.escape(warning_text)}</div>")

def create_experimental_warning_message():
    return create_warning_message(i18n('提示：此功能为实验版，结果尚不稳定，我们正在持续优化中。'))

model_label = "2.5" if IS_V25 else "2"
with open(os.path.join(current_dir, "studio", "ui", "studio-ui.js"), encoding="utf-8") as script_file:
    studio_ui_script = script_file.read()
with gr.Blocks(
    title=f"IndexTTS {model_label} · 本地声音工作室",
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
    css_paths=[os.path.join(current_dir, "studio", "ui", "studio-ui.css")],
) as demo:
    mutex = threading.Lock()
    previous_preset = gr.Textbox(visible=False)
    arxiv_id = "2601.03888" if IS_V25 else "2506.21619"
    gr.HTML(f"""
      <header class="studio-header">
        <div class="studio-brand">
          <span class="studio-mark" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>
          <div>
            <h1>IndexTTS <small>{model_label}</small></h1>
            <p>本地声音工作室</p>
          </div>
        </div>
        <nav aria-label="项目与 API">
          <span class="studio-local">本地运行</span>
          <a href="/api/v1/docs">API 文档</a>
          <a href="https://arxiv.org/abs/{arxiv_id}" target="_blank" rel="noopener">技术论文 <span aria-hidden="true">↗</span></a>
          <button type="button" id="studio-settings-button">
            <span aria-hidden="true">⚙</span> 设置
          </button>
        </nav>
      </header>
    """, elem_id="studio-header", container=False)

    with gr.Tabs(elem_id="studio-tabs") as studio_tabs:
        with gr.Tab("生成语音", id="generate", elem_id="studio-synthesis"):
            os.makedirs("prompts", exist_ok=True)
            _has_presets = bool(list_presets())

            with gr.Row(equal_height=False, elem_id="studio-workspace"):
                with gr.Column(scale=8, min_width=0, elem_classes=["studio-stack"]):
                    with gr.Column(elem_classes=["studio-card"], elem_id="studio-voice"):
                        gr.HTML(
                            '<h2>参考音色</h2><p>建议上传或录制 5–15 秒无伴奏、无混响的单人声音。</p>',
                            elem_classes=["studio-heading"], container=False,
                        )
                        with gr.Row(equal_height=False, elem_id="studio-voice-source"):
                            prompt_audio = gr.Audio(
                                label="参考音色",
                                show_label=False,
                                key="prompt_audio",
                                sources=["upload", "microphone"],
                                type="filepath",
                                elem_id="prompt_audio_compact",
                                scale=3,
                                min_width=0,
                            )
                            with gr.Column(scale=2, min_width=0, elem_id="studio-voice-preset"):
                                load_preset_dropdown = gr.Dropdown(
                                    choices=preset_choices(list_presets(), synthesis=True),
                                    value="",
                                    label="从音色档案加载",
                                    info="加载参考音频和生成参数，也可直接上传或录制。",
                                    allow_custom_value=False,
                                    interactive=_has_presets,
                                )
                                save_preset_btn = gr.Button(
                                    "存为音色档案", interactive=False, size="sm",
                                )

                    with gr.Column(elem_classes=["studio-card"], elem_id="studio-script"):
                        gr.HTML('<h2>合成文本</h2>', elem_classes=["studio-heading"], container=False)
                        input_text_single = gr.TextArea(
                            label="合成文本",
                            show_label=False,
                            key="input_text_single",
                            elem_id="studio-text-input",
                            placeholder=i18n("请输入目标文本"),
                            lines=5,
                        )
                        with gr.Row(elem_id="studio-text-options", visible=IS_V25):
                            if IS_V25:
                                lang_dropdown = gr.Dropdown(
                                    choices=["ZH", "EN", "JA", "AR", "ES"],
                                    value="ZH",
                                    label=i18n("语言"),
                                    elem_id="studio-lang",
                                    scale=1,
                                    min_width=120,
                                )
                                duration_factor = gr.Slider(
                                    label=i18n("时长系数"),
                                    minimum=0.5, maximum=2.0, value=1.0, step=0.01,
                                    info="向左加快 · 向右放慢",
                                    key="duration_factor",
                                    elem_id="studio-duration",
                                    scale=3,
                                    min_width=160,
                                )
                            else:
                                lang_dropdown = gr.State(value=None)
                                duration_factor = gr.State(value=1.0)

                with gr.Column(scale=5, min_width=0, elem_classes=["studio-stack"], elem_id="studio-sidebar"):
                    with gr.Column(elem_classes=["studio-card"], elem_id="studio-result-card"):
                        gr.HTML(
                            '<h2>生成结果</h2><p>试听、下载或复制保存路径。</p>',
                            elem_classes=["studio-heading"], container=False,
                        )
                        output_audio = gr.Audio(
                            label=i18n("生成结果"),
                            show_label=False,
                            visible=True,
                            key="output_audio",
                            elem_id="studio-output",
                            waveform_options=gr.WaveformOptions(
                                waveform_color="#aea4ee",
                                waveform_progress_color="#ffffff",
                            ),
                        )
                        output_path_display = gr.Textbox(
                            label="保存位置",
                            value="",
                            placeholder="生成后显示文件路径",
                            interactive=False,
                            max_lines=1,
                            show_copy_button=True,
                            elem_id="studio-output-path",
                        )
                        gen_button = gr.Button(
                            i18n("生成语音"), key="gen_button", variant="primary",
                            interactive=True, elem_id="studio-generate",
                        )

                    emotion_settings_open_btn = gr.Button(
                        "🎭 情感控制（语气 · 向量 · 参考）",
                        size="sm",
                        elem_id="studio-emotion-settings-open",
                    )

                    output_settings_open_btn = gr.Button(
                        "⚙ 输出设置（格式 · 文件夹 · 后期）",
                        size="sm",
                        elem_id="studio-output-settings-open",
                    )

            with gr.Column(elem_id="studio-extra-settings"):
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

                with gr.Accordion("高级生成参数", open=False, visible=True, elem_classes=["studio-setting"]) as advanced_settings_group:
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
                    max_mel_tokens = gr.Slider(label="max_mel_tokens", value=1500, minimum=50, maximum=tts.cfg.gpt.max_mel_tokens, step=10, info=i18n("生成Token最大数量，过小导致音频被截断"), key="max_mel_tokens")
                    # with gr.Row():
                    #     typical_sampling = gr.Checkbox(label="typical_sampling", value=False, info="不建议使用")
                    #     typical_mass = gr.Slider(label="typical_mass", value=0.9, minimum=0.0, maximum=1.0, step=0.1)
                    gr.Markdown(f'**{i18n("分句设置")}** _{i18n("参数会影响音频质量和生成速度")}_')
                    with gr.Row():
                        initial_value = max(20, min(tts.cfg.gpt.max_text_tokens, cmd_args.gui_seg_tokens))
                        max_text_tokens_per_segment = gr.Slider(
                            label=i18n("分句最大Token数"), value=initial_value, minimum=20, maximum=tts.cfg.gpt.max_text_tokens, step=2, key="max_text_tokens_per_segment",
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
                            value=-1, precision=0, minimum=-1, maximum=2147483647, step=1,
                            info="留空或 -1 = 每次随机；填 ≥0 的整数可复现同一次采样（需相同输入、参数、模型与软件栈）。",
                        )
                    advanced_params = [
                        do_sample, top_p, top_k, temperature,
                        length_penalty, num_beams, repetition_penalty, max_mel_tokens,
                        # typical_sampling, typical_mass,
                    ]

                with gr.Accordion(i18n("快速示例 · 选一条填入"), open=False, elem_classes=["studio-setting"]):
                    gr.Markdown("选择一个示例，会代入参考音色、情感控制、文本和语言。")
                    example_picker = gr.Dropdown(
                        label="快速示例",
                        choices=example_choice_items(),
                        value=None,
                    )

                with gr.Accordion("生成历史 · 一键复用", open=False, elem_classes=["studio-setting"]):
                    history_note = gr.Markdown(_history_choices() and "最近生成记录；选择后点“填入所选历史”。" or "还没有生成历史。生成一次语音后这里会记录。")
                    history_picker = gr.Dropdown(label="选择一条历史", choices=_history_choices(), value=None)
                    with gr.Row():
                        history_reuse_btn = gr.Button("填入所选历史（台词 / 语言 / 时长）", size="sm")
                        history_refresh_btn = gr.Button("刷新历史", size="sm")

                with gr.Accordion("批量生成（一行一条）", open=False, elem_classes=["studio-setting"]):
                    gr.Markdown("沿用当前参考音色、语言、情感设置与高级参数，按行逐条合成；每行写一条台词。")
                    batch_text = gr.TextArea(label="批量文本（一行一条）", lines=4, placeholder="第一句台词\n第二句台词")
                    batch_run_btn = gr.Button("开始批量生成", size="sm")
                    batch_status = gr.Textbox(label="批量进度与结果", lines=4, interactive=False)

                with gr.Accordion("字幕 SRT（Whisper）", open=False, elem_classes=["studio-setting"]):
                    gr.Markdown("用本机 Whisper small（CPU）识别当前「生成结果」的音频，并保存同名 .srt。首次使用会加载模型；识别文本可能和原台词有出入。")
                    srt_btn = gr.Button("为当前结果生成 SRT 字幕", size="sm")
                    srt_status = gr.Textbox(label="字幕文件", lines=1, interactive=False)
                    srt_text = gr.Textbox(label="SRT 内容（可复制）", lines=4, interactive=False)

                with gr.Accordion("多版本对比试听", open=False, elem_classes=["studio-setting"]):
                    gr.Markdown("从生成历史里选 **2 条或更多** 结果一起试听，用来比较不同 seed、参数或情感设置。")
                    ab_choice = gr.Dropdown(
                        label="选择要对比的版本（可多选）",
                        choices=_history_choices(),
                        value=[],
                        multiselect=True,
                    )
                    with gr.Row():
                        ab_load_btn = gr.Button("载入所选版本", size="sm")
                        ab_refresh_btn = gr.Button("刷新候选", size="sm")
                    ab_note = gr.Markdown("")
                    ab_slot_audios = []
                    for _ab_row_start in range(0, AB_MAX_SLOTS, 2):
                        with gr.Row():
                            for _ab_index in range(_ab_row_start, _ab_row_start + 2):
                                ab_slot_audios.append(
                                    gr.Audio(label="版本 " + chr(65 + _ab_index), interactive=False, visible=False)
                                )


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
                        apply_preset_btn = gr.Button("用于生成", variant="primary", interactive=False)
                        with gr.Row(elem_id="studio-profile-actions"):
                            refresh_preset_btn = gr.Button(i18n("刷新"), min_width=0, size="sm")
                            delete_preset_btn = gr.Button(
                                "删除档案", interactive=False, min_width=0, size="sm",
                                elem_classes=["studio-danger"],
                            )

                    with gr.Accordion("把当前状态存为新档案", open=False, elem_classes=["studio-setting"]):
                        create_preset_name = gr.Textbox(
                            label=i18n("音色档案名称"),
                            placeholder=i18n("请输入音色档案名称"),
                            value="",
                        )
                        create_preset_btn = gr.Button(i18n("创建"), variant="primary")
                    with gr.Accordion("档案详情 · 音色与高级参数", open=False, elem_classes=["studio-setting"]):
                        preset_details_markdown = gr.Markdown(
                            value=i18n("请选择要管理的音色档案"),
                        )

                with gr.Column(scale=5, min_width=0, elem_classes=["studio-card"], elem_id="studio-materials"):
                    gr.HTML(
                        '<h2>音色素材库</h2><p>每个档案独立管理素材。可上传同一人的多段录音，合成时使用一条参考。</p>',
                        elem_classes=["studio-heading"], container=False,
                    )
                    voice_lib_status = gr.HTML(_render_voice_library(""), container=False)
                    voice_upload = gr.File(
                        label="上传参考音频",
                        file_count="multiple", type="filepath", elem_id="studio-voice-upload", interactive=False,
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

    # ---------------------------------------------------------------------------

        with gr.Tab("API 管理", id="api-admin", elem_id="studio-api-admin"):
            gr.HTML(
                '<iframe src="/api/v1/admin" class="studio-api-admin-frame" title="API 管理" loading="lazy"></iframe>',
                container=False,
            )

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


    _studio_out_settings = studio_out.load_settings(STUDIO_DATA_DIR)
    _initial_output_dir = str(studio_out.resolve_output_dir(STUDIO_DATA_DIR))
    with gr.Column(
        visible=False,
        elem_classes=["preset-modal-overlay", "output-settings-modal-overlay"],
        elem_id="studio-output-settings-modal",
    ) as output_settings_modal:
        with gr.Column(elem_classes=["preset-modal-content", "output-settings-modal-content"]):
            gr.Markdown("### 输出设置")
            output_format = gr.Dropdown(
                choices=["wav", "mp3", "flac"],
                value=_studio_out_settings["default_output_format"],
                label="输出格式",
                info="WAV 无损 · MP3 192 kbps · FLAC 无损压缩",
                elem_id="studio-output-format",
            )
            gr.Markdown("**本次输出文件夹**")
            with gr.Row():
                custom_output_dir_display = gr.Textbox(
                    label="本次输出文件夹（绝对路径）",
                    value=_initial_output_dir,
                    interactive=False,
                    show_copy_button=True,
                    elem_id="studio-custom-output-dir",
                )
                custom_output_dir_btn = gr.Button("📁 更改", size="sm", min_width=90, scale=0)
            custom_output_dir_reset_btn = gr.Button("恢复使用默认输出文件夹", size="sm")
            custom_output_dir_state = gr.State("")
            gr.Markdown("**默认输出文件夹**")
            with gr.Row():
                default_output_dir = gr.Textbox(
                    label="默认输出文件夹（绝对路径）",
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
        visible=False,
        elem_classes=["preset-modal-overlay", "emotion-modal-overlay"],
        elem_id="studio-emotion-settings-modal",
    ) as emotion_settings_modal:
        with gr.Column(elem_classes=["preset-modal-content", "emotion-modal-content"]):
            gr.Markdown("### 情感控制")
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
                    emo_upload = gr.Audio(label=i18n("上传情感参考音频"), type="filepath")
                gr.Markdown(i18n("音色提示：建议情感权重从 0.65 以内开始；0.7 以上可能改变音高或音色，参考音色与情感参考音域差异大时尤其明显。"))
                gr.Markdown(i18n("尽量选用同性别或音域相近的情感参考音频；跨性别/跨音域时，即使 0.65 也可能拉偏音高。"))

            # 情感随机采样
            with gr.Row(visible=False) as emotion_randomize_group:
                emo_random = gr.Checkbox(label=i18n("情感随机采样"), value=False)

            # 情感向量控制部分
            with gr.Group(visible=False) as emotion_vector_group:
                with gr.Row():
                    with gr.Column():
                        vec1 = gr.Slider(label=i18n("喜"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                        vec2 = gr.Slider(label=i18n("怒"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                        vec3 = gr.Slider(label=i18n("哀"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                        vec4 = gr.Slider(label=i18n("惧"), minimum=0.0, maximum=1.0, value=0.0, step=0.05)
                    with gr.Column():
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
            with gr.Row():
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
        

    def on_method_change(emo_control_method):
        if emo_control_method == 1:  # emotion reference audio
            return (gr.update(visible=True),
                    gr.update(visible=False),
                    gr.update(visible=False),
                    gr.update(visible=False),
                    gr.update(visible=True)
                    )
        elif emo_control_method == 2:  # emotion vectors
            return (gr.update(visible=False),
                    gr.update(visible=True),
                    gr.update(visible=True),
                    gr.update(visible=False),
                    gr.update(visible=True)
                    )
        elif emo_control_method == 3:  # emotion text description
            return (gr.update(visible=False),
                    gr.update(visible=True),
                    gr.update(visible=False),
                    gr.update(visible=True),
                    gr.update(visible=True)
                    )
        else:  # 0: same as speaker voice
            return (gr.update(visible=False),
                    gr.update(visible=False),
                    gr.update(visible=False),
                    gr.update(visible=False),
                    gr.update(visible=False)
                    )

    emo_control_method.change(on_method_change,
        inputs=[emo_control_method],
        outputs=[emotion_reference_group,
                 emotion_randomize_group,
                 emotion_vector_group,
                 emo_text_group,
                 emo_weight_group]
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

    prompt_audio.upload(update_prompt_audio,
                         inputs=[],
                         outputs=[gen_button])

    prompt_audio.change(
        update_save_preset_button,
        inputs=[prompt_audio],
        outputs=[save_preset_btn]
    )

    def on_demo_load(previous):
        names = list_presets()
        selected = preferred_synthesis_preset(names, previous)
        managed = selected or (names[0] if names else "")
        updates = {
            load_preset_dropdown: preset_dropdown_update(names, selected, synthesis=True),
            manage_preset_dropdown: preset_dropdown_update(names, managed),
        }
        if selected:
            preset_updates = on_preset_load(selected)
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

    remember_preset = "(name) => window.indexTTSVoicePreference.write(name)"

    demo.load(
        on_demo_load,
        inputs=[previous_preset],
        outputs=[glossary_table, load_preset_dropdown, manage_preset_dropdown, save_preset_btn, *_preset_load_outputs],
        js="() => [window.indexTTSVoicePreference.read()]",
    )

    def on_synthesis_preset_input(name):
        return on_preset_load(name) if name else {prompt_audio: gr.update(value=None)}

    load_preset_dropdown.input(
        on_synthesis_preset_input,
        inputs=[load_preset_dropdown],
        outputs=_preset_load_outputs,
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
        inputs=[modal_preset_name] + _preset_save_inputs,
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
        voice_use_selected_btn, voice_delete_btn,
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
        updates = on_preset_load(name)
        if prompt_audio in updates:
            updates[load_preset_dropdown] = gr.update(value=name)
            updates[studio_tabs] = gr.update(selected="generate")
        return updates

    apply_preset_btn.click(
        apply_managed_preset,
        inputs=[manage_preset_dropdown],
        outputs=[*_preset_load_outputs, load_preset_dropdown, studio_tabs],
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
        inputs=[create_preset_name] + _preset_save_inputs,
        outputs=[load_preset_dropdown, manage_preset_dropdown],
    )

    custom_output_dir_btn.click(
        choose_custom_output_dir,
        inputs=[custom_output_dir_display],
        outputs=[custom_output_dir_state, custom_output_dir_display],
    )
    custom_output_dir_reset_btn.click(
        reset_custom_output_dir,
        inputs=[],
        outputs=[custom_output_dir_state, custom_output_dir_display],
    )
    default_output_dir_btn.click(
        choose_default_output_dir,
        inputs=[default_output_dir],
        outputs=[default_output_dir],
    )
    save_default_output_btn.click(
        save_default_output_settings_and_refresh,
        inputs=[default_output_dir, output_format, custom_output_dir_state],
        outputs=[output_settings_msg, default_output_dir, custom_output_dir_display, custom_output_dir_state],
    )

    output_settings_open_btn.click(
        lambda: gr.update(visible=True), inputs=[], outputs=[output_settings_modal], api_name=False,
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
    gen_event = gen_button.click(gen_single,
                     inputs=_shared_generation_inputs,
                     outputs=[output_audio, output_path_display])
    batch_run_btn.click(gen_batch,
                        inputs=[batch_text] + _shared_generation_inputs,
                        outputs=[batch_status])
    srt_btn.click(make_subtitle,
                  inputs=[output_path_display, lang_dropdown],
                  outputs=[srt_status, srt_text])
    ab_load_btn.click(load_ab_many, inputs=[ab_choice],
                      outputs=[ab_note] + ab_slot_audios)
    ab_refresh_btn.click(refresh_ab_choices, outputs=[ab_choice])
    gen_event.then(refresh_history, outputs=[history_picker, history_note])
    gen_event.then(refresh_ab_choices, outputs=[ab_choice])
    history_reuse_btn.click(load_history, inputs=[history_picker],
                            outputs=[input_text_single, lang_dropdown, duration_factor, history_note])
    history_refresh_btn.click(refresh_history, outputs=[history_picker, history_note])



if __name__ == "__main__":
    demo.queue(status_update_rate="auto", max_size=20)
    # Start Gradio non-blocking so our REST routes can be added to the FastAPI app it just created.
    studio_app, _local_url, _share_url = demo.launch(
        server_name=cmd_args.host, server_port=cmd_args.port, share=cmd_args.share,
        prevent_thread_lock=True,
    )
    try:
        from studio.api import register_studio_api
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
