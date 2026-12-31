# -*- coding: utf-8 -*-
from pathlib import Path


def test_webui_shares_history_selection_between_reuse_and_compare():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    for token in (
        "history_picker = gr.Dropdown(",
        "multiselect=True, max_choices=AB_MAX_SLOTS",
        "ab_slot_audios = []",
        "AB_MAX_SLOTS = 6",
        "ab_load_btn.click(load_ab_many, inputs=[history_picker]",
        "outputs=[ab_note] + ab_slot_audios)",
        "load_history, inputs=[history_picker]",
        "for event in (gen_event, replay_event):",
        "refresh_history, inputs=history_refresh_inputs, outputs=[history_picker, history_note]",
    ):
        assert token in source, token
