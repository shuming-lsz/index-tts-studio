# -*- coding: utf-8 -*-
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_webui_static_compile_and_wiring():
    source = (ROOT / "webui.py").read_text(encoding="utf-8")
    compile(source, str(ROOT / "webui.py"), "exec")
    assert "from studio import output as studio_out" in source
    assert "from studio.api import register_studio_api" in source
    assert "from studio_api import" not in source
    assert 'os.path.join(current_dir, "studio", "ui", "studio-ui.js")' in source
    assert 'os.path.join(current_dir, "studio", "ui", "studio-ui.css")' in source
    assert "analytics_enabled=False" in source


def test_studio_ui_assets_live_inside_package():
    ui = ROOT / "studio" / "ui"
    assert (ui / "studio-ui.js").is_file()
    assert (ui / "studio-ui.css").is_file()
    assert not (ROOT / "studio-ui.js").exists()
    assert not (ROOT / "studio-ui.css").exists()


def test_old_top_level_modules_were_removed():
    for name in ("studio_api.py", "studio_voice.py", "studio_output.py"):
        assert not (ROOT / name).exists(), name
