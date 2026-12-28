# -*- coding: utf-8 -*-
from pathlib import Path

import pytest

from scripts import eval_quality as eq


def test_fixed_quality_cases_cover_five_languages_and_modes():
    cases = eq.load_cases()
    assert len(cases) == 24
    assert {c['lang'] for c in cases} == {'ZH', 'EN', 'JA', 'ES', 'AR'}
    assert {c['emotion_mode'] for c in cases} == {'same', 'vector', 'reference'}
    assert len({c['id'] for c in cases}) == len(cases)
    tags = {tag for c in cases for tag in c.get('tags', [])}
    assert {'official', 'emotion', 'long', 'numbers', 'polyphone', 'speed', 'question'} <= tags
    assert all(c['prompt'].startswith('examples/voice_') for c in cases)
    assert all((c.get('emo_audio') or '').startswith('examples/') for c in cases if c['emotion_mode'] == 'reference')
    assert sum(c['lang'] == 'ZH' for c in cases) == 11


def test_case_to_form_maps_vector_and_reference_without_transmitting_paths_as_keys():
    cases = {c['id']: c for c in eq.load_cases()}
    vector = eq.case_to_form(cases['zh_happy_vec'])
    assert vector['emotion_mode'] == 'vector'
    assert vector['emo_vector'] == '{"happy":0.9,"surprised":0.3}'
    ref = eq.case_to_form(cases['zh_official_05_ref'])
    assert ref['emotion_mode'] == 'reference'
    assert ref['emo_audio_path'] == 'examples/emo_hate.wav'
    assert ref['emo_alpha'] == '0.65'
    assert eq.case_to_form(cases['zh_short_slow'])['duration_factor'] == '1.4'


def test_text_error_rate_normalizes_punctuation_width_and_accents():
    zh = eq.text_error_rate('你好，世界！', '你好世界', 'ZH')
    assert zh['kind'] == 'cer' and zh['error_rate'] == 0.0
    en = eq.text_error_rate('Hello, world!', 'hello world', 'EN')
    assert en['kind'] == 'wer' and en['error_rate'] == 0.0
    es = eq.text_error_rate('¿Dónde está?', 'donde esta', 'ES')
    assert es['error_rate'] == 0.0
    wrong = eq.text_error_rate('你好世界', '你好世', 'ZH')
    assert wrong['errors'] == 1 and wrong['error_rate'] == pytest.approx(0.25)


def test_edit_distance_and_audio_health_metrics(wav_factory, tmp_path):
    assert eq.edit_distance(list('kitten'), list('sitting')) == 3
    assert eq.edit_distance(list('你好'), list('你好')) == 0
    path = wav_factory(tmp_path / 'tone.wav', seconds=0.5, rate=22050)
    metrics = eq.audio_metrics(path)
    assert metrics['channels'] == 1 and metrics['sample_width'] == 2 and metrics['sample_rate'] == 22050
    assert metrics['duration_s'] == 0.5
    assert metrics['rms_dbfs'] > -45.0 and metrics['peak_dbfs'] > -20.0
    assert metrics['active_fraction'] >= 0.15 and metrics['clipping_fraction'] < 0.02
