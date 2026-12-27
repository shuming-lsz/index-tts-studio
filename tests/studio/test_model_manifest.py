# -*- coding: utf-8 -*-
import hashlib
import importlib.util
import json
from pathlib import Path

from scripts.verify_models import load_manifest, verify

ROOT = Path(__file__).resolve().parents[2]


def test_model_manifest_is_well_formed():
    manifest = load_manifest()
    assert manifest["model"] == "IndexTTS-2.5"
    assert manifest["huggingface_repo"] == "IndexTeam/IndexTTS-2.5"
    files = manifest["files"]
    assert len(files) == 20
    names = [item["path"] for item in files]
    assert len(names) == len(set(names))
    assert "gpt.pth" in names
    assert "hf_cache/w2v-bert-2.0/model.safetensors" in names
    for item in files:
        assert not Path(item["path"]).is_absolute()
        assert ".." not in Path(item["path"]).parts
        assert item["size"] > 0
        assert len(item["sha256"]) == 64
        int(item["sha256"], 16)


def test_verify_models_accepts_good_files_and_reports_problems(tmp_path):
    target = tmp_path / "small.bin"
    target.write_bytes(b"data")
    manifest = {
        "version": 1,
        "files": [{"path": "small.bin", "size": 4, "sha256": hashlib.sha256(b"data").hexdigest()}],
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    assert verify(tmp_path, manifest_path, do_hash=True, quiet=True) == []

    target.write_bytes(b"DATA")
    problems = verify(tmp_path, manifest_path, do_hash=True, quiet=True)
    assert len(problems) == 1 and problems[0].startswith("SHA256")
    target.unlink()
    problems = verify(tmp_path, manifest_path, quiet=True)
    assert problems == ["MISSING small.bin"]


def test_finalize_install_rewrites_venv_home(tmp_path):
    path = ROOT / "scripts" / "finalize_install.py"
    spec = importlib.util.spec_from_file_location("finalize_install_test", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    module.__file__ = str(tmp_path / "scripts" / "finalize_install.py")

    (tmp_path / "runtime" / "python").mkdir(parents=True)
    (tmp_path / "runtime" / "python" / "python.exe").write_bytes(b"")
    cfg = tmp_path / ".venv" / "pyvenv.cfg"
    cfg.parent.mkdir()
    cfg.write_text("home = C:\\old\\uv\\python\nimplementation = CPython\n", encoding="utf-8")
    pth = tmp_path / ".venv" / "Lib" / "site-packages" / "_editable_impl_indextts.pth"
    pth.parent.mkdir(parents=True)
    pth.write_text("C:\\old\\index-tts", encoding="utf-8")

    assert module.main() == 0
    text = cfg.read_text(encoding="utf-8")
    assert text.startswith("home = " + str(tmp_path / "runtime" / "python") + "\n")
    assert "old" not in text
    assert text.count("home = ") == 1
    assert not pth.exists()
