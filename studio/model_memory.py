"""Observe model memory and assess two resident engines with serialized inference."""
from __future__ import annotations

from contextlib import contextmanager
from threading import Event, Thread

GIB = 1024 ** 3


def hardware() -> dict:
    import torch

    info = {"device": "CPU", "gpu_free": 0, "gpu_total": 0, "ram_free": None, "ram_total": None}
    if torch.cuda.is_available():
        info["gpu_free"], info["gpu_total"] = torch.cuda.mem_get_info(0)
        info["device"] = torch.cuda.get_device_name(0)
    elif hasattr(torch, "xpu") and torch.xpu.is_available():
        info.update(device="Intel XPU", gpu_unmeasured=True)
    elif torch.backends.mps.is_available():
        info.update(device="Apple MPS", gpu_unmeasured=True)
    try:
        import psutil

        ram = psutil.virtual_memory()
        info.update(ram_free=ram.available, ram_total=ram.total)
    except (ImportError, OSError):
        pass
    return info


def memory_now() -> dict:
    import torch

    cuda = torch.cuda.is_available()
    gpu = torch.cuda.memory_reserved(0) if cuda else 0
    allocated = torch.cuda.memory_allocated(0) if cuda else 0
    try:
        import psutil

        ram = psutil.Process().memory_info().rss
    except (ImportError, OSError):
        ram = 0
    return {"gpu": gpu, "gpu_allocated": allocated, "ram": ram}


@contextmanager
def measure_memory():
    import torch

    try:
        import psutil

        process = psutil.Process()
    except (ImportError, OSError):
        process = None
    stopped = Event()
    peak_ram = 0

    def sample():
        nonlocal peak_ram
        try:
            while True:
                peak_ram = max(peak_ram, process.memory_info().rss)
                if stopped.wait(.10):
                    break
        except (AttributeError, OSError):
            pass

    gpu = torch.cuda.is_available()
    if gpu:
        torch.cuda.init()
        torch.cuda.reset_peak_memory_stats(0)
    monitor = Thread(target=sample, daemon=True)
    monitor.start()
    result = {}
    try:
        yield result
    finally:
        stopped.set()
        monitor.join()
        current = memory_now()
        result.update(current, gpu_peak=torch.cuda.max_memory_reserved(0) if gpu else 0,
                      ram_peak=max(current["ram"], peak_ram))


def assessment(info, primary, design, *, primary_live, design_live, memory_failure=False) -> dict:
    gpu_budget = min(info["gpu_total"], info["gpu_free"] + primary_live["gpu"] + design_live["gpu"])
    ram_budget = None if info["ram_free"] is None else min(
        info["ram_total"], info["ram_free"] + primary_live["ram"] + design_live["ram"],
    )
    result = {**info, "grade": "caution", "label": "不推荐", "gpu_required": None, "ram_required": None}

    def classify(grade, label, reason):
        return {**result, "grade": grade, "label": label, "reason": reason}

    if memory_failure:
        return classify("unsupported", "不支持", "音色定制模型单独运行时也出现内存不足。释放资源后可重新尝试。")
    if info.get("gpu_unmeasured"):
        return classify("caution", "不推荐", "无法测量此加速设备的显存峰值。建议使用按需加载。")
    if not primary or not design or not primary.get("tested") or not design.get("tested"):
        return classify("caution", "不推荐", "缺少实测峰值。启用按需加载后，先各完成一次正式合成和音色试听，再评估常驻。")

    # Inference is serialized. The other engine contributes its resident allocation.
    gpu_peak = max(primary["gpu_peak"] + design["gpu"], design["gpu_peak"] + primary["gpu"])
    ram_peak = max(primary["ram_peak"] + design["ram"], design["ram_peak"] + primary["ram"])
    gpu_margin = max(GIB, info["gpu_total"] // 10) if gpu_peak else 0
    result.update(gpu_required=gpu_peak + gpu_margin, ram_required=ram_peak + 2 * GIB)
    if primary.get("gpu_allocated", 0) + design.get("gpu_allocated", 0) > gpu_budget:
        return classify("unsupported", "不支持", "当前可用显存不足以同时保留两个模型。可使用按需加载。")
    if ram_budget is None or not primary["ram_peak"] or not design["ram_peak"]:
        return classify("caution", "不推荐", "无法读取完整的系统内存数据。建议使用按需加载。")
    if result["gpu_required"] > gpu_budget or result["ram_required"] > ram_budget:
        return classify("caution", "不推荐", "两个模型可能能加载，但实测峰值与当前余量不足以启用常驻。")
    return classify("supported", "可用", "依据两个模型各自的推理实测，预计常驻后仍有足够余量。")
