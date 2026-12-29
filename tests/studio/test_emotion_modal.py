# -*- coding: utf-8 -*-
from pathlib import Path


def test_emotion_controls_live_in_a_modal_and_examples_still_bind():
    root = Path(__file__).resolve().parents[2]
    source = (root / "webui.py").read_text(encoding="utf-8")
    assert 'with gr.Accordion("情感控制"' not in source
    assert "emotion_settings_open_btn = gr.Button(" in source
    assert "emotion_settings_close_btn = gr.Button(" in source
    assert "as emotion_settings_modal:" in source
    assert "emotion-modal-overlay" in source
    assert "emotion_settings_open_btn.click(" in source
    assert "emotion_settings_close_btn.click(" in source
    assert "example_picker = gr.Dropdown(" in source
    assert "def example_choice_items(" in source
    assert "example_picker.input(on_example_pick," in source
    css = (root / "studio" / "ui" / "studio-ui.css").read_text(encoding="utf-8")
    assert ".emotion-modal-content" in css
