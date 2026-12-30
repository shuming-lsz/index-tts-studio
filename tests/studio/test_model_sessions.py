import json
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio import model_sessions, models
from studio.engines import QWEN, QWEN_DESIGN, runtime_path
from studio.model_memory import GIB, assessment
from studio.model_ui import register_model_ui
from studio.runtime import inference_slot

ROOT = Path(__file__).resolve().parents[2]
REVISION = "a" * 40


def memory(gpu=2, peak=3):
    return {"gpu": gpu * GIB, "gpu_allocated": gpu * GIB, "gpu_peak": peak * GIB,
            "ram": 2 * GIB, "ram_peak": 3 * GIB}


def machine(free=8):
    return {
        "device": "test GPU", "gpu_total": 16 * GIB, "gpu_free": free * GIB,
        "ram_total": 32 * GIB, "ram_free": 16 * GIB,
    }


def test_dual_model_assessment_distinguishes_missing_peak_margin_and_capacity():
    primary = {**memory(gpu=4, peak=5), "tested": True}
    design = {**memory(gpu=3, peak=4), "tested": True}
    empty = {"gpu": 0, "ram": 0}
    assert assessment(machine(), primary, None, primary_live=empty, design_live=empty)["grade"] == "caution"
    assert assessment(machine(6), primary, design, primary_live=empty, design_live=empty)["grade"] == "unsupported"
    assert assessment(machine(8), primary, design, primary_live=empty, design_live=empty)["grade"] == "caution"
    ready = assessment(machine(11), primary, design, primary_live=empty, design_live=empty)
    assert ready["grade"] == "supported"
    # The other's resident allocation is added to the inference peak, with additional headroom.
    assert 8 * GIB < ready["gpu_required"] < 10 * GIB


def test_preview_and_primary_share_configuration_without_restarting(tmp_path, monkeypatch):
    manager = models.ModelManager(ROOT, tmp_path)
    primary = models.ModelChoice(QWEN, "local", tmp_path / "primary")
    manager.running = primary
    paths = manager.store / QWEN_DESIGN / REVISION
    sizes = {}
    for name in models.REPOS[QWEN_DESIGN][1]:
        path = paths / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"local")
        sizes[name] = 5
    (paths / ".studio-model.json").write_text(json.dumps({"revision": REVISION, "files": sizes}))
    runtime = runtime_path(manager.store, QWEN_DESIGN)
    (runtime / "site" / "onnxruntime").mkdir(parents=True)
    (runtime / "ready").touch()
    observed = []

    class Main:
        model_version = QWEN
        gr_progress = None

        def __init__(self):
            observed.append("load main")

        def infer(self, **kwargs):
            observed.append("run main")
            return kwargs["output_path"]

    class Worker:
        memory = memory()
        tested = False
        process = SimpleNamespace(poll=lambda: None)

        def __init__(self, manager, choice):
            self.model_version = choice.version
            observed.append("load design")

        def infer(self, **kwargs):
            self.tested = True
            observed.append("run design")
            return kwargs["output_path"]

        def close(self):
            observed.append("unload design")

    @contextmanager
    def measure():
        yield memory()

    monkeypatch.setattr(model_sessions, "DesignWorker", Worker)
    monkeypatch.setattr(model_sessions, "hardware", machine)
    monkeypatch.setattr(model_sessions, "memory_now", memory)
    monkeypatch.setattr(model_sessions, "measure_memory", measure)
    sessions = model_sessions.ModelSessions(manager, primary, Main, runtime_options=[])
    manager.sessions = sessions
    app = FastAPI()
    register_model_ui(app, manager)
    base = f"/models/design/{QWEN_DESIGN}/{REVISION}"
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        assert client.get(base + "/assessment").json()["grade"] == "caution"
        assert client.post(base + "/resident").status_code == 409
        assert client.post(base + "/on-demand", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
        assert client.post(base + "/on-demand").status_code == 200
        with sessions.audition(QWEN_DESIGN, REVISION) as worker:
            assert sessions.main is None
            worker.infer(output_path="preview.wav")
        with inference_slot(sessions.primary):
            sessions.primary.infer(output_path="result.wav")
        assert observed == ["load main", "load design", "run design", "unload design", "load main", "run main"]
        assert client.get(base + "/assessment").json()["grade"] == "supported"
        assert client.post(base + "/resident").status_code == 200
        with sessions.audition(QWEN_DESIGN, REVISION):
            assert sessions.main is not None
        with inference_slot(sessions.primary):
            sessions.primary.infer(output_path="result.wav")
        assert sessions.worker is not None
        assert client.get("/models/state").json()["voice_design"]["mode"] == "resident"
        assert client.post("/models/design/disable").status_code == 200
        assert sessions.worker is None and not manager.design_file.exists()
