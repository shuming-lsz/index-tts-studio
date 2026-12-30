# -*- coding: utf-8 -*-
from pathlib import Path


def test_advanced_settings_are_single_column_without_blank_right_side():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    start = source.index('with gr.Accordion("高级生成参数"')
    end = source.index('with gr.Tab("音色档案"', start)
    block = source[start:end]
    assert "with gr.Column(scale=1):" not in block
    assert "with gr.Column(scale=2):" not in block
    assert "with gr.Row():" in block


def test_quick_examples_are_a_dropdown_not_a_wide_dataset():
    source = (Path(__file__).resolve().parents[2] / "webui.py").read_text(encoding="utf-8")
    assert "example_table" not in source
    assert "with example_accordion:" not in source
    assert "def example_choice_items(" in source
    assert "example_picker = gr.Dropdown(" in source
    editor = source.index('elem_id="studio-script"')
    sidebar = source.index('elem_id="studio-sidebar"', editor)
    assert editor < source.index("example_picker = gr.Dropdown(") < sidebar
    assert "example_picker.input(on_example_pick," in source
    assert "gr.update(choices=example_choice_items(is_experimental), value=None)" in source


def test_gradio_dropdown_lists_are_reanchored_on_page_scroll():
    js = (Path(__file__).resolve().parents[2] / "studio" / "ui" / "studio-ui.js").read_text(encoding="utf-8")
    assert "anchorOpenDropdowns" in js
    assert 'aria-expanded="true"' in js
    assert "setInterval(anchorOpenDropdowns, 100)" in js
