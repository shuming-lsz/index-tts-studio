"""Manage a production model and an independently configured audition engine."""
from __future__ import annotations

import atexit
import gc
import json
import os
import subprocess
import sys
from contextlib import contextmanager
from types import MethodType

from .design_worker import memory_error
from .engines import VOICE_DESIGN_MODELS, model_name, runtime_ready
from .model_memory import assessment, hardware, measure_memory, memory_now
from .models import _read_json, _write_json
from .runtime import GENERATION_LOCK, inference_slot

_EMPTY_MEMORY = {"gpu": 0, "ram": 0}


class DesignWorkerError(RuntimeError):
    def __init__(self, message, oom=False):
        super().__init__(message)
        self.oom = oom


class DesignWorker:
    def __init__(self, manager, choice):
        self.model_version = choice.version
        self.gr_progress = None
        self.memory = _EMPTY_MEMORY
        self.tested = False
        self.process = subprocess.Popen(
            [sys.executable, "-u", "-m", "studio.design_worker",
             choice.version, str(choice.path), str(manager.store)],
            cwd=manager.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            encoding="utf-8", env=dict(os.environ, PYTHONIOENCODING="utf-8"),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            self._reply()
        except Exception:
            self.close()
            raise

    def _reply(self):
        try:
            reply = json.loads(self.process.stdout.readline())
        except (OSError, ValueError) as exc:
            raise DesignWorkerError("音色定制进程已退出，请检查运行组件或模型文件。") from exc
        if "error" in reply:
            raise DesignWorkerError(reply["error"], reply.get("oom", False))
        self.memory = reply["memory"]
        return reply

    def infer(self, **options):
        if self.gr_progress:
            self.gr_progress(0.15, "正在生成音色试听")
        try:
            self.process.stdin.write(json.dumps(options, ensure_ascii=True) + "\n")
            self.process.stdin.flush()
        except OSError as exc:
            raise DesignWorkerError("音色定制进程已退出，请重试。") from exc
        output = self._reply()["output"]
        self.tested = self.tested or bool(output)
        return output

    def close(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(timeout=4)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.process.stdout.close()


class PrimaryEngine:
    """Keep lightweight UI metadata available while production weights are unloaded."""

    def __init__(self, sessions, engine):
        self.sessions = sessions
        self.studio_model_family = sessions.main_choice.version
        self.studio_model_revision = sessions.main_choice.history_revision
        self.gr_progress = None
        for name in ("model_version", "device", "sample_rate", "low_vram", "cfg", "tokenizer",
                     "normalizer", "glossary_path", "SPLIT_PROTECTED_PATTERN"):
            if hasattr(engine, name):
                setattr(self, name, getattr(engine, name))
        for name in ("normalize_emo_vec", "_token_len", "_split_atomic_pieces", "_split_text_with_capacity"):
            method = getattr(type(engine), name, None)
            if method:
                setattr(self, name, MethodType(method, self))
        if hasattr(self, "_split_text_with_capacity"):
            self.text_capacity = engine.gpt.text_pos_embedding.emb.num_embeddings

    def split_text_by_tokens(self, text, max_tokens, lang_prefix=""):
        return self._split_text_with_capacity(text, max_tokens, lang_prefix, self.text_capacity)

    def prepare_inference(self, progress=None):
        self.sessions.load_primary(progress or self.gr_progress)

    def infer(self, **options):
        with GENERATION_LOCK:
            self.prepare_inference()
            try:
                with inference_slot(self.sessions.main, self.gr_progress), measure_memory() as memory:
                    output = self.sessions.main.infer(**options)
            except Exception as exc:
                if self.sessions.worker and memory_error(exc):
                    self.sessions.fall_back()
                    raise RuntimeError("双模型推理时显存不足，已切换到按需加载。请重试生成。") from None
                raise
            self.sessions.record(self.sessions.main_key, memory, tested=bool(output))
            return output


class ModelSessions:
    def __init__(self, manager, choice, factory, *, runtime_options):
        self.manager = manager
        self.main_choice = choice
        self.factory = factory
        self.worker = None
        self.main = None
        self.primary = None
        self.design = None
        self.mode = "on-demand"
        self.fallback = False
        self.memory_failures = set()
        self.profile_path = manager.state_file.parent / "model-memory.json"
        self.profiles = _read_json(self.profile_path)
        info = hardware()
        import torch

        self.hardware_key = (info["device"], info["gpu_total"], info["ram_total"], torch.__version__)
        self.main_key = self.key(choice, runtime_options)
        self.load_primary()
        self.primary = PrimaryEngine(self, self.main)
        saved = _read_json(manager.design_file)
        if choice.version not in VOICE_DESIGN_MODELS and saved.get("version") in VOICE_DESIGN_MODELS:
            try:
                selected = self.resolve_design(saved["version"], saved.get("revision", ""))
            except ValueError:
                pass
            else:
                self.design = selected
                self.mode = "resident" if saved.get("mode") == "resident" else "on-demand"
        atexit.register(self.close)

    def key(self, choice, options="design"):
        local_path = str(choice.path.resolve()) if not choice.history_revision else ""
        return json.dumps([self.hardware_key, choice.version, choice.revision, local_path, options])

    def resolve_design(self, version, revision):
        if version not in VOICE_DESIGN_MODELS:
            raise ValueError("请选择音色定制模型。")
        choice = self.manager.resolve(version, revision)
        if not runtime_ready(self.manager.store, version):
            raise ValueError("请先安装该模型的运行组件。")
        return choice

    def record(self, key, memory, *, tested=False):
        previous = self.profiles.get(key, {})
        profile = {field: max(previous.get(field, 0), amount) for field, amount in memory.items()}
        profile["tested"] = previous.get("tested", False) or tested
        if profile != previous:
            self.profiles[key] = profile
            try:
                _write_json(self.profile_path, self.profiles)
            except OSError:
                pass

    def check(self, choice):
        with GENERATION_LOCK:
            key = self.key(choice)
            return assessment(
                hardware(), self.profiles.get(self.main_key), self.profiles.get(key),
                primary_live=memory_now(), design_live=self.worker.memory if self.worker else _EMPTY_MEMORY,
                memory_failure=key in self.memory_failures,
            )

    def state(self):
        choice = self.design
        if not choice:
            return None
        return {"version": choice.version, "revision": choice.revision, "name": model_name(choice.version),
                "mode": self.mode, "fallback": self.fallback}

    def configure(self, choice, mode):
        with GENERATION_LOCK:
            if self.main_choice.version in VOICE_DESIGN_MODELS:
                raise RuntimeError("当前是定制模型独立运行。请先选择一个主模型并重启一次。")
            if mode not in ("on-demand", "resident"):
                raise ValueError("未知的模型加载方式。")
            result = self.check(choice)
            if mode == "resident" and result["grade"] != "supported":
                raise RuntimeError(result["reason"])
            _write_json(self.manager.design_file, {"version": choice.version, "revision": choice.revision, "mode": mode})
            if choice != self.design or mode == "on-demand":
                self.close()
            self.design, self.mode, self.fallback = choice, mode, False
            self.memory_failures.discard(self.key(choice))

    def disable(self):
        with GENERATION_LOCK:
            self.manager.design_file.unlink(missing_ok=True)
            self.close()
            self.design, self.mode, self.fallback = None, "on-demand", False

    def close(self):
        if self.worker is not None:
            worker, self.worker = self.worker, None
            worker.close()

    def fall_back(self):
        self.fallback = True
        self.close()

    def _drop_primary(self):
        import torch

        self.main = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        elif hasattr(torch, "xpu") and torch.xpu.is_available():
            torch.xpu.empty_cache()
        elif torch.backends.mps.is_available():
            torch.mps.empty_cache()

    def _allow_resident(self, choice):
        if self.mode != "resident" or self.fallback:
            return False
        if self.check(choice)["grade"] == "supported":
            return True
        self.fallback = True
        return False

    def load_primary(self, progress=None):
        with GENERATION_LOCK:
            if self.worker and not self._allow_resident(self.design):
                self.close()
            if self.main is None:
                if progress:
                    progress(0.01, "正在加载主模型")
                try:
                    with measure_memory() as memory:
                        self.main = self.factory()
                except Exception as exc:
                    if self.worker is None or not memory_error(exc):
                        raise
                    self.fall_back()
                if self.main is None:
                    gc.collect()
                    with measure_memory() as memory:
                        self.main = self.factory()
                if self.primary is not None:
                    for name in ("tokenizer", "normalizer"):
                        if hasattr(self.primary, name):
                            setattr(self.main, name, getattr(self.primary, name))
                self.record(self.main_key, memory)

    def _start_worker(self, choice, progress):
        if progress:
            progress(0.01, "正在加载音色定制模型")
        try:
            self.worker = DesignWorker(self.manager, choice)
        except DesignWorkerError as exc:
            if not exc.oom or self.main is None:
                raise
            self.fallback = True
            self._drop_primary()
            self.worker = DesignWorker(self.manager, choice)

    @contextmanager
    def audition(self, version, revision, progress=None):
        with GENERATION_LOCK:
            choice = self.design
            if not choice or (choice.version, choice.revision) != (version, revision):
                raise ValueError("音色定制模型已更改，请刷新试听设置。")
            if self.main is not None and not self._allow_resident(choice):
                self._drop_primary()
            key = self.key(choice)
            try:
                if self.worker is None or self.worker.process.poll() is not None:
                    self.close()
                    self._start_worker(choice, progress)
                yield self.worker
            except DesignWorkerError as exc:
                if exc.oom:
                    self.close()
                    if self.main is not None:
                        self.fallback = True
                        self._drop_primary()
                        raise RuntimeError("双模型试听时显存不足，已切换到按需加载。请重试试听。") from None
                    self.memory_failures.add(key)
                raise
            else:
                self.memory_failures.discard(key)
                self.record(key, self.worker.memory, tested=self.worker.tested)
