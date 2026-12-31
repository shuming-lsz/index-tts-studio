# -*- coding: utf-8 -*-
from pathlib import Path


def test_ui_theme_sync_is_wired_in_webui_api_and_launcher():
    root = Path(__file__).resolve().parents[2]
    api = (root / "studio" / "api.py").read_text(encoding="utf-8")
    js = (root / "studio" / "ui" / "studio-ui.js").read_text(encoding="utf-8")
    launcher = (root / "packaging" / "tts_window.py").read_text(encoding="utf-8")
    assert '@app.post("/api/v1/ui-theme")' in api
    assert 'ui-theme.txt' in api
    assert "reportUiTheme" in js and "/api/v1/ui-theme" in js
    assert "def _read_ui_theme(" in launcher
    assert "SPLASH_DARK_CSS" in launcher and "_splash_html(splash_theme, preparing)" in launcher
    assert 'data-theme="dark"' in launcher


def test_ui_theme_endpoint_persists_choice_for_the_launcher(studio):
    response = studio.local.post("/api/v1/ui-theme", data={"theme": "dark"})
    assert response.status_code == 200, response.text
    assert response.json() == {"ok": True, "theme": "dark"}
    path = studio.root / "data" / "ui-theme.txt"
    assert path.read_text(encoding="utf-8") == "dark"
    assert studio.local.post("/api/v1/ui-theme", data={"theme": "neon"}).status_code == 422
    cross = studio.local.post("/api/v1/ui-theme", data={"theme": "light"},
                              headers={"Origin": "https://evil.example"})
    assert cross.status_code == 403
    assert path.read_text(encoding="utf-8") == "dark"


def test_settings_dialog_shrunk_and_result_card_has_light_palette():
    css = (Path(__file__).resolve().parents[2] / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert ".api-docs .api-docs-wrap" in css
    assert "height: auto !important" in css
    assert "width: min(100%, 430px) !important" in css
    audio_style = css.split("#studio-output {", 1)[1].split("}", 1)[0]
    path_style = css.split("#studio-output-path :is(input, textarea) {", 1)[1].split("}", 1)[0]
    assert "background: var(--studio-input)" in audio_style
    assert "background: var(--studio-input)" in path_style
    assert "color: var(--studio-ink)" in path_style
