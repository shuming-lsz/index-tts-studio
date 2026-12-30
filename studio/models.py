"""Install catalogued speech models as independently selectable revisions."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import ssl
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

from filelock import FileLock, Timeout

from .engines import (
    INDEX_MODELS, KOKORO, KOKORO_VOICES, QWEN, QWEN_DESIGN, VOICE_DESIGN_MODELS, VOXCPM,
    install_runtime, model_name, runtime_ready,
)
from .model_transfer import download_file

_COMMON = ("config.yaml", "gpt.pth", "s2mel.pth", "wav2vec2bert_stats.pt", "feat1.pt", "feat2.pt")
_QWEN_FILES = (
    "config.json", "generation_config.json", "merges.txt", "model.safetensors",
    "preprocessor_config.json", "tokenizer_config.json", "vocab.json",
    "speech_tokenizer/config.json", "speech_tokenizer/model.safetensors",
    "speech_tokenizer/preprocessor_config.json",
)
REPOS = {
    "2.5": ("IndexTeam/IndexTTS-2.5", _COMMON + ("codec.pth", "multilingual_zh_ja_yue_char_del.tiktoken")),
    "2": ("IndexTeam/IndexTTS-2", _COMMON + ("bpe.model",)),
    QWEN: ("Qwen/Qwen3-TTS-12Hz-0.6B-Base", _QWEN_FILES),
    KOKORO: ("onnx-community/Kokoro-82M-v1.0-ONNX", (
        "tokenizer.json", "onnx/model_quantized.onnx", *(f"voices/{voice}.bin" for voice in KOKORO_VOICES),
    )),
    QWEN_DESIGN: ("Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign", _QWEN_FILES),
    VOXCPM: ("openbmb/VoxCPM2", (
        "config.json", "model.safetensors", "audiovae.pth", "tokenizer.json",
        "tokenizer_config.json", "special_tokens_map.json",
    )),
}
_DESIGN_MODES = {
    QWEN_DESIGN: "仅文字定制",
    VOXCPM: "仅文字定制 · 参考音色＋描述",
}
_EMOTION = "qwen0.6bemo4-merge/"
_AUX = {
    "hf_cache/w2v-bert-2.0/config.json": ("facebook/w2v-bert-2.0", "config.json"),
    "hf_cache/w2v-bert-2.0/preprocessor_config.json": ("facebook/w2v-bert-2.0", "preprocessor_config.json"),
    "hf_cache/w2v-bert-2.0/model.safetensors": ("facebook/w2v-bert-2.0", "model.safetensors"),
    "hf_cache/campplus_cn_common.bin": ("funasr/campplus", "campplus_cn_common.bin"),
    "hf_cache/bigvgan/config.json": ("nvidia/bigvgan_v2_22khz_80band_256x", "config.json"),
    "hf_cache/bigvgan/bigvgan_generator.pt": ("nvidia/bigvgan_v2_22khz_80band_256x", "bigvgan_generator.pt"),
    "hf_cache/semantic_codec_model.safetensors": ("amphion/MaskGCT", "semantic_codec/model.safetensors"),
}
_REVISION = re.compile(r"[0-9a-f]{40}")
_RECEIPT = ".studio-model.json"


@dataclass(frozen=True)
class ModelChoice:
    version: str
    revision: str
    path: Path

    @property
    def history_revision(self) -> str | None:
        return self.revision if _REVISION.fullmatch(self.revision) else None


class RemoteFile(NamedTuple):
    size: int
    sha256: str | None = None


class _DownloadPaused(Exception):
    pass


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _size(path: Path) -> int:
    try:
        return path.stat().st_size if path.is_file() else 0
    except OSError:
        return 0


def _matches(path: Path, info: RemoteFile, *, verify_hash: bool = True) -> bool:
    if _size(path) != info.size or info.size <= 0:
        return False
    if not verify_hash or not info.sha256:
        return True
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest() == info.sha256


def _reuse(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
    except OSError:
        shutil.copy2(source, target)


class ModelManager:
    def __init__(self, root: Path, data: Path):
        self.root = root
        self.store = data / "models"
        self.state_file = data / "studio-model.json"
        self.design_file = data / "studio-design-model.json"
        self.sessions = None
        self.lock = threading.Lock()
        self.jobs: dict[str, dict] = {}
        self.downloads: dict[str, dict] = {}
        self.latest: dict[str, tuple[str, dict[str, RemoteFile], str]] = {}
        self.running: ModelChoice | None = None
        self.startup_error = ""

    def _bundled_path(self, version: str) -> Path:
        preferred = self.root / ("checkpoints" if version == "2.5" else "checkpoints_2")
        if version == "2" and not preferred.is_dir():
            old = self.root / "checkpoints"
            if self.core_ready("2", old) and not self.core_ready("2.5", old):
                return old
        return preferred

    @staticmethod
    def core_ready(version: str, path: Path) -> bool:
        return all(_size(path / file) for file in REPOS[version][1])

    def resolve(self, version: str, revision: str) -> ModelChoice:
        if version not in REPOS:
            raise ValueError("未知的模型。")
        if revision == "bundled" and version in INDEX_MODELS:
            path = self._bundled_path(version)
            if self.core_ready(version, path):
                return ModelChoice(version, revision, path)
        elif _REVISION.fullmatch(revision):
            path = self.store / version / revision
            receipt = _read_json(path / _RECEIPT)
            files = receipt.get("files")
            if receipt.get("revision") == revision and isinstance(files, dict):
                required = set(REPOS[version][1]) | (_AUX.keys() if version in INDEX_MODELS else set())
                if required <= files.keys() and all(
                    isinstance(size, int) and size > 0
                    and (name in required or re.fullmatch(r"(LICENSE(_ZH)?(\.txt)?|qwen0\.6bemo4-merge/[\w.-]+)", name))
                    and _size(path / name) == size
                    for name, size in files.items()
                ):
                    return ModelChoice(version, revision, path)
        raise ValueError("这个版本尚未下载完成，或有文件缺失。")

    def preferred(self) -> tuple[str, str]:
        saved = _read_json(self.state_file)
        return str(saved.get("version", "2.5")), str(saved.get("revision", "bundled"))

    def startup(self, version: str | None, path: str | None) -> ModelChoice:
        if path is not None:
            return ModelChoice(version or "2.5", "local", Path(path))
        if version is None:
            return self.resolve(*self.preferred())
        if version in INDEX_MODELS:
            return self.resolve(version, "bundled")
        selected_version, revision = self.preferred()
        if version == selected_version:
            return self.resolve(version, revision)
        raise ValueError("请先在模型管理中选择该模型的一个已安装版本。")

    def select(self, version: str, revision: str) -> None:
        choice = self.resolve(version, revision)
        _write_json(self.state_file, {"version": choice.version, "revision": choice.revision})

    def installed(self, version: str) -> list[ModelChoice]:
        versions = self.store / version
        candidates = sorted(
            (path.name for path in versions.iterdir() if _REVISION.fullmatch(path.name)),
        ) if versions.is_dir() else []
        result = []
        for revision in ["bundled", *candidates]:
            try:
                result.append(self.resolve(version, revision))
            except ValueError:
                continue
        return result

    def status(self) -> dict:
        with self.lock:
            jobs = {key: {field: job[field] for field in ("busy", "message", "action", "phase", "error")
                          if field in job} for key, job in self.jobs.items()}
            latest = {key: (item[0], sum(file.size for file in item[1].values()))
                      for key, item in self.latest.items()}
            downloads = [
                {**task, "version": version, "name": model_name(version),
                 "files": [file.copy() for file in task["files"].values()]}
                for version, task in self.downloads.items()
            ]
        return {
            "running": (
                {"version": self.running.version, "revision": self.running.revision, "name": model_name(self.running.version)}
                if self.running else None
            ),
            "selected": dict(zip(("version", "revision"), self.preferred())),
            "voice_design": self.sessions.state() if self.sessions else None,
            "dual_models_available": self.running is not None and self.running.version not in VOICE_DESIGN_MODELS,
            "startup_error": self.startup_error,
            "download_dir": str(self.store.absolute()),
            "downloads": sorted(downloads, key=lambda task: task["started"], reverse=True),
            "models": [
                {
                    "version": version, "repository": repo, "name": model_name(version),
                    "category": "voice-design" if version in VOICE_DESIGN_MODELS else "main",
                    "design_modes": _DESIGN_MODES.get(version),
                    "runtime_ready": runtime_ready(self.store, version),
                    "installed": [choice.revision for choice in self.installed(version)],
                    "latest": latest[version][0] if version in latest else None,
                    "download_bytes": latest[version][1] if version in latest else None,
                    "job": jobs.get(version),
                }
                for version, (repo, _) in REPOS.items()
            ],
        }

    def request(self, version: str, action: str) -> None:
        supported = ("check", "download") if version in INDEX_MODELS else ("check", "download", "runtime")
        if version not in REPOS or action not in (*supported, "pause", "resume"):
            raise ValueError("未知的操作或模型。")
        revision = None
        with self.lock:
            task = self.downloads.get(version)
            if action == "pause":
                if not task or task["phase"] != "downloading":
                    raise RuntimeError("当前没有正在传输的模型文件。")
                task.update(pause_requested=True, message="正在暂停下载…")
                return
            if any(job["busy"] for job in self.jobs.values()):
                raise RuntimeError("有模型任务正在运行，请等待完成。")
            paused = task and task["phase"] == "paused"
            if action == "resume" and not paused:
                raise RuntimeError("当前没有已暂停的下载。")
            if action == "runtime" and paused:
                raise RuntimeError("继续下载时会自动安装所需的运行组件。")
            if action in ("resume", "download") and paused:
                action = "download"
                revision = task["revision"]
                task.update(busy=True, phase="checking", message="正在恢复下载…", started=time.time(),
                            transferred_bytes=0, done=0)
                job = task
            else:
                job = {"busy": True, "message": "正在查询模型仓库…", "done": 0, "total": 0,
                       "action": action, "phase": "checking"}
                if action == "runtime":
                    job.update(phase="runtime", message="正在准备运行组件…")
                if action != "check":
                    job.update(started=time.time(), current="", revision=None, files={}, transferred_bytes=0)
                    self.downloads[version] = job
            self.jobs[version] = job
        threading.Thread(target=self._run, args=(version, action, revision), daemon=True).start()

    def _progress(self, version: str, **changes) -> None:
        with self.lock:
            self.jobs[version].update(changes)

    def _file_status(self, version: str, name: str, status: str, **changes) -> None:
        with self.lock:
            files = self.jobs[version]["files"]
            file = files.setdefault(name, {"name": name, "size": None, "received": 0, "group": "aux"})
            file.update(status=status, **changes)

    @staticmethod
    def _query(repo: str, revision: str | None = None):
        from huggingface_hub import HfApi, constants

        endpoints = dict.fromkeys((constants.ENDPOINT, "https://huggingface.co", "https://hf-mirror.com"))
        for endpoint in endpoints:
            try:
                info = HfApi(endpoint=endpoint).model_info(
                    repo, revision=revision, files_metadata=True, timeout=12, token=False,
                )
                if not info.sha or not _REVISION.fullmatch(info.sha) or (revision and info.sha != revision):
                    raise ValueError("官方仓库未返回有效的提交版本。")
                return info, endpoint
            except Exception as exc:
                error = exc
        raise RuntimeError(f"无法查询 {repo}：{error}") from error

    @staticmethod
    def _remote_files(info) -> dict[str, RemoteFile]:
        return {
            item.rfilename: RemoteFile(item.size, item.lfs.sha256 if item.lfs else None)
            for item in info.siblings or []
            if item.size
        }

    def _latest(self, version: str, revision: str | None = None):
        repo, required = REPOS[version]
        info, endpoint = self._query(repo, revision)
        files = self._remote_files(info)
        missing = set(required) - files.keys()
        if missing:
            raise ValueError("官方仓库缺少必需文件：" + "、".join(sorted(missing)))
        names = set(required)
        names.update(name for name in files if re.fullmatch(
            r"qwen0\.6bemo4-merge/[\w.-]+\.(json|txt|safetensors|jinja)", name,
        ))
        names.update(name for name in ("LICENSE", "LICENSE.txt", "LICENSE_ZH.txt") if name in files)
        return info.sha, {name: files[name] for name in sorted(names)}, endpoint

    def _configure_windows_trust(self) -> None:
        if os.name != "nt" or any(os.environ.get(key) for key in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE")):
            return
        import certifi
        import requests
        from huggingface_hub import configure_http_backend

        self.store.mkdir(parents=True, exist_ok=True)
        roots = ssl.create_default_context().get_ca_certs(binary_form=True)
        with tempfile.NamedTemporaryFile(dir=self.store, delete=False) as stream:
            temp = Path(stream.name)
            stream.write(Path(certifi.where()).read_bytes())
            for root in roots:
                stream.write(("\n" + ssl.DER_cert_to_PEM_cert(root)).encode("ascii"))
        bundle = self.store / ".windows-ca.pem"
        os.replace(temp, bundle)

        def backend():
            session = requests.Session()
            session.verify = str(bundle)
            return session

        configure_http_backend(backend)

    def _run(self, version: str, action: str, resume_revision: str | None) -> None:
        try:
            self._configure_windows_trust()
            if action != "runtime":
                latest = self._latest(version, resume_revision) if resume_revision else self._latest(version)
                if not resume_revision:
                    with self.lock:
                        self.latest[version] = latest
                if action == "download" and not resume_revision:
                    revision, files, _ = latest
                    self._progress(version, revision=revision, total=len(files), files={
                        name: {"name": name, "size": info.size, "received": 0, "status": "pending", "group": "main"}
                        for name, info in files.items()
                    })
            if action == "check":
                message = "已取得仓库最新版本。"
            else:
                self.store.mkdir(parents=True, exist_ok=True)
                with FileLock(str(self.store / ".download.lock"), timeout=0):
                    if not runtime_ready(self.store, version):
                        self._progress(version, phase="runtime", message="正在安装运行组件…")
                        install_runtime(self.store, version)
                    if action == "download":
                        self._install(version, *latest)
                message = "安装完成。选择已安装版本后重启 Studio 即可使用。"
            self._progress(version, phase="complete", current="", message=message, busy=False)
        except _DownloadPaused:
            with self.lock:
                task = self.jobs[version]
                task["files"][task["current"]]["status"] = "paused"
                task.update(phase="paused", busy=False, pause_requested=False, message="已暂停，下载进度已保留。")
        except Exception as exc:
            with self.lock:
                task = self.jobs[version]
                file = task.get("files", {}).get(task.get("current"))
                if file:
                    file["status"] = "failed"
            self._progress(
                version, phase="error", busy=False, error=True,
                message="另一个 Studio 正在下载模型。" if isinstance(exc, Timeout) else str(exc)[:350],
            )

    def _download(self, version: str, name: str, info: RemoteFile, repo: str, filename: str,
                  stage: Path, revision: str, endpoint: str) -> Path:
        self._file_status(version, name, "downloading", size=info.size)
        self._progress(version, phase="downloading", current=name, message="正在下载文件")

        def report(received=None, transferred=0):
            with self.lock:
                task = self.jobs[version]
                if received is not None:
                    task["files"][name]["received"] = received
                    task["transferred_bytes"] += transferred
                if task.get("pause_requested"):
                    raise _DownloadPaused

        try:
            result = download_file(repo, filename, stage=stage, revision=revision, endpoint=endpoint,
                                   size=info.size, report=report)
        except OSError:
            report()
            raise
        with self.lock:
            task = self.jobs[version]
            if task.get("pause_requested"):
                raise _DownloadPaused
            task.update(phase="verifying", message="正在校验下载的文件")
        return result

    def _install(self, version: str, revision: str, files: dict[str, RemoteFile], endpoint: str) -> None:
        try:
            self.resolve(version, revision)
            for name, info in files.items():
                self._file_status(version, name, "reused", received=info.size)
            self._progress(version, done=len(files))
            return
        except ValueError:
            pass

        target = self.store / version / revision
        stage = self.store / ".partial" / version / revision
        stage.mkdir(parents=True, exist_ok=True)
        sources = [choice.path for choice in self.installed(version)]
        bundled = self.root / "checkpoints"
        manifest = _read_json(self.root / "packaging/model_manifest.json")
        aux = {
            item["path"]: RemoteFile(item["size"], item.get("sha256"))
            for item in manifest.get("files", []) if item["path"] in _AUX
        }
        aux_files = _AUX if version in INDEX_MODELS else {}
        if aux_files:
            with self.lock:
                task_files = self.jobs[version]["files"]
                for name in aux_files:
                    size = aux[name].size if name in aux else None
                    task_files.setdefault(name, {
                        "name": name, "size": size, "received": 0, "status": "pending", "group": "aux",
                    })

        for index, (name, info) in enumerate(files.items()):
            self._progress(version, phase="verifying", current=name, message="正在核对本机文件")
            self._file_status(version, name, "verifying")
            dest = stage / name
            status = "reused"
            if not _matches(dest, info):
                dest.unlink(missing_ok=True)
                # Reuse only after matching the official LFS digest.
                previous = next(
                    (source / name for source in sources if info.sha256 and _matches(source / name, info)),
                    None,
                )
                if previous is not None:
                    _reuse(previous, dest)
                else:
                    self._download(version, name, info, REPOS[version][0], name, stage, revision, endpoint)
                    self._file_status(version, name, "verifying", received=info.size)
                    if not _matches(dest, info):
                        dest.unlink(missing_ok=True)
                        self._file_status(version, name, "failed", received=0)
                        raise OSError(f"下载后的校验失败：{name}")
                    status = "downloaded"
            self._file_status(version, name, status, received=info.size)
            self._progress(version, done=index + 1)

        sizes = {name: file.size for name, file in files.items()}
        aux_sources = [bundled, *sources]
        for name, (repo, filename) in aux_files.items():
            self._progress(version, phase="auxiliary", current=name, message="正在准备辅助模型")
            known = aux.get(name)
            self._file_status(version, name, "verifying")
            dest = stage / name
            status = "reused"
            if not known or not _matches(dest, known):
                previous = next(
                    (source / name for source in aux_sources if known and _matches(source / name, known)),
                    None,
                )
                if previous is not None:
                    dest.unlink(missing_ok=True)
                    _reuse(previous, dest)
                else:
                    with self.lock:
                        pinned = self.jobs[version]["files"][name].get("revision")
                    info, aux_endpoint = self._query(repo, pinned)
                    remote = self._remote_files(info)[filename]
                    self._file_status(version, name, "verifying", revision=info.sha, size=remote.size)
                    if not _matches(dest, remote):
                        # Keep auxiliary partial files isolated by their own repository commit.
                        aux_stage = stage / ".cache" / "studio-aux" / repo.replace("/", "--") / info.sha
                        source = self._download(version, name, remote, repo, filename, aux_stage, info.sha, aux_endpoint)
                        self._progress(version, phase="auxiliary", message="正在校验辅助模型")
                        self._file_status(version, name, "verifying", received=remote.size)
                        if not _matches(source, remote):
                            source.unlink(missing_ok=True)
                            self._file_status(version, name, "failed", received=0)
                            raise OSError(f"辅助模型校验失败：{filename}")
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        source.replace(dest)
                        status = "downloaded"
            sizes[name] = _size(dest)
            self._file_status(version, name, status, size=sizes[name], received=sizes[name])

        self._progress(version, phase="installing", current="", message="正在登记已安装版本")
        _write_json(stage / _RECEIPT, {"revision": revision, "files": sizes})
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            recovery = Path(tempfile.mkdtemp(prefix=".incomplete-", dir=target.parent))
            old = recovery / "files"
            target.rename(old)
            try:
                stage.rename(target)
            except OSError:
                old.rename(target)
                recovery.rmdir()
                raise
            shutil.rmtree(recovery, ignore_errors=True)
        else:
            stage.rename(target)
        self.resolve(version, revision)
