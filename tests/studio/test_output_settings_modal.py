# -*- coding: utf-8 -*-
from pathlib import Path


def test_output_settings_are_an_overlay_modal_not_an_inline_accordion():
    root = Path(__file__).resolve().parents[2]
    source = (root / "webui.py").read_text(encoding="utf-8")
    assert 'with gr.Accordion("输出设置"' not in source
    assert "output_settings_modal" in source
    assert "output_settings_open_btn = gr.Button(" in source
    assert "output_settings_close_btn = gr.Button(" in source
    assert "output-settings-modal-overlay" in source
    assert "output_settings_open_btn.click(" in source
    assert "output_settings_close_btn.click(" in source
    css = (root / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert ".output-settings-modal-content" in css
    assert ".preset-modal-content > *" in css


def test_modal_children_do_not_flex_shrink_dropdown_to_zero():
    css = (Path(__file__).resolve().parents[2] / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert ".preset-modal-content > *" in css
    assert "flex-shrink: 0" in css


def test_modal_locks_page_scroll_behind_overlay():
    css = (Path(__file__).resolve().parents[2] / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert "html:has(.preset-modal-overlay:not(.hide))" in css
    assert "overflow: hidden !important" in css
