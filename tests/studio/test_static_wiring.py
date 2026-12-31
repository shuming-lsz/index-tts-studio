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


def test_webui_only_binds_loopback_and_uses_the_shared_progress_slot():
    source = (ROOT / "webui.py").read_text(encoding="utf-8")
    assert 'parser.add_argument("--host", type=str, default="127.0.0.1"' in source
    assert 'if cmd_args.host.strip().lower() not in ("127.0.0.1", "localhost", "::1"):' in source
    assert "tts.gr_progress = progress" not in source
    assert "with inference_slot(tts, progress):" in source
    assert 'demo.queue(status_update_rate="auto", max_size=20)' in source


def test_studio_ui_assets_live_inside_package():
    ui = ROOT / "studio" / "ui"
    assert (ui / "studio-ui.js").is_file()
    assert (ui / "studio-ui.css").is_file()
    assert not (ROOT / "studio-ui.js").exists()
    assert not (ROOT / "studio-ui.css").exists()


def test_old_top_level_modules_were_removed():
    for name in ("studio_api.py", "studio_voice.py", "studio_output.py"):
        assert not (ROOT / name).exists(), name

def test_installer_script_is_offline_per_user_and_keeps_data():
    text = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    assert "PrivilegesRequired=lowest" in text
    assert "Source: \"..\\data" not in text
    assert "Source: \"..\\dev-artifacts" not in text
    assert "finalize_install.py" in text
    assert "checkpoints\\*" in text
    assert "runtime\\*" in text
    assert "env_check.cmd" in text
    assert '#define MyAppExeName "声笺.exe"' in text
    assert 'Source: "..\\{#MyAppExeName}"' in text


def test_signed_release_metadata_and_slim_installer_config():
    import studio

    installer = (ROOT / "packaging" / "installer.iss").read_text(encoding="utf-8-sig")
    assert "AppPublisher=圆环科技部" in installer
    assert "VersionInfoCompany=圆环科技部" in installer
    assert f'#define MyAppVersion "{studio.__version__}"' in installer
    version = tuple(map(int, studio.__version__.split(".")))
    fixed_version = version + (0,) * (4 - len(version))
    assert "VersionInfoVersion=" + ".".join(map(str, fixed_version)) in installer
    assert "Compression=zip/1" in installer
    assert "SolidCompression=no" in installer
    assert 'Excludes: "*.lib,*.h,*.hpp,*.pdb"' in installer
    assert "#ifdef SignTool" in installer and "SignedUninstaller=yes" in installer
    assert "sign_release.ps1" in installer and "packaging\\signing\\*" in installer
    info = (ROOT / "packaging" / "version_info.txt").read_text(encoding="utf-8")
    assert "'CompanyName', '圆环科技部'" in info
    assert f"filevers={fixed_version}" in info and f"prodvers={fixed_version}" in info
    assert f"StringStruct('FileVersion', '{studio.__version__}')" in info
    assert f"StringStruct('ProductVersion', '{studio.__version__}')" in info
    assert (ROOT / "packaging" / "sign_release.ps1").is_file()
    assert (ROOT / "packaging" / "signing" / "yuanhuan-code-signing.cer").is_file()
    assert (ROOT / "packaging" / "signing" / "cert-thumbprint.txt").is_file()


def test_gradio_stock_footer_is_hidden_but_settings_hook_remains():
    css = (ROOT / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    js = (ROOT / "studio" / "ui" / "studio-ui.js").read_text(encoding="utf-8")
    assert "gradio-app:has(#studio-settings-button) footer {" in css
    assert "display: none !important;" in css
    assert 'document.querySelector("gradio-app footer button.settings")?.click()' in js


def test_real_model_acceptance_entry_is_opt_in():
    test_file = (ROOT / "tests" / "studio" / "test_real_model_e2e.py").read_text(encoding="utf-8")
    cmd = (ROOT / "scripts" / "test_real_model.cmd").read_text(encoding="utf-8")
    assert "INDEXTTS_RUN_REAL_MODEL" in test_file
    assert "pytest.mark.gpu" in test_file and "/api/v1/tts" in test_file and "/api/v1/jobs" in test_file
    assert "set INDEXTTS_RUN_REAL_MODEL=1" in cmd
    assert "test_real_model_e2e.py" in cmd


def test_emotion_timbre_hint_is_wired_in_ui_localised_and_documented():
    source = (ROOT / 'webui.py').read_text(encoding='utf-8')
    assert '音色提示：建议情感权重从 0.65 以内开始' in source
    assert '音色提示：高权重情感向量可能推高或压低音高' in source
    for locale in (ROOT / 'tools' / 'i18n' / 'locale').glob('*.json'):
        assert '0.65' in locale.read_text(encoding='utf-8'), locale.name
    api_docs = (ROOT / 'studio' / 'api.py').read_text(encoding='utf-8')
    assert 'emo_alpha' in api_docs and '0.7 以上可能改变音高或音色' in api_docs
    assert '0.7 以上可能改变音高' in (ROOT / 'docs' / 'studio' / '接口文档.md').read_text(encoding='utf-8')


def test_api_admin_is_a_main_tab_not_a_header_link():
    source = (ROOT / "webui.py").read_text(encoding="utf-8")
    assert 'with gr.Tab("API 管理"' in source
    assert '<iframe src="/api/v1/admin"' in source
    assert '<a href="/api/v1/admin">API 管理</a>' not in source
    css = (ROOT / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert ".studio-api-admin-frame" in css


def test_api_admin_iframe_auto_height_script_present():
    js = (ROOT / "studio" / "ui" / "studio-ui.js").read_text(encoding="utf-8")
    assert "fitApiAdminFrames" in js
    assert "studio-api-admin-frame" in js
    assert "doc.documentElement?.scrollHeight" in js
