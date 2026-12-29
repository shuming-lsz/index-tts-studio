# -*- coding: utf-8 -*-
from pathlib import Path


def test_webui_has_multiselect_ab_compare_controls_and_wiring():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    for token in (
        "ab_choice = gr.Dropdown(",
        "multiselect=True,",
        "ab_slot_audios = []",
        "AB_MAX_SLOTS = 6",
        "def load_ab_many(",
        "def refresh_ab_choices(",
        "ab_load_btn.click(load_ab_many, inputs=[ab_choice],",
        "outputs=[ab_note] + ab_slot_audios)",
        "ab_refresh_btn.click(refresh_ab_choices, outputs=[ab_choice])",
        "gen_event.then(refresh_ab_choices, outputs=[ab_choice])",
    ):
        assert token in source, token
    assert "ab_choice_a" not in source and "ab_audio_a" not in source
    assert "load_ab_pair" not in source
