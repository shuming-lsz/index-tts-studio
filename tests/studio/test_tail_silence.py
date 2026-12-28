# -*- coding: utf-8 -*-
"""Unit tests for the final 120ms silence buffer added after fade_out_tail."""
import pytest

torch = pytest.importorskip('torch')

from indextts.utils.common import TAIL_SILENCE_MS, append_tail_silence

SR = 22050


def test_append_tail_silence_adds_tail_without_touching_speech():
    wav = torch.ones(1, 1000)
    original = wav.clone()
    padded = append_tail_silence(wav, SR)
    expected = int(SR * TAIL_SILENCE_MS / 1000.0)
    assert padded.shape == (1, 1000 + expected)
    assert torch.equal(padded[:, :1000], wav)
    assert torch.count_nonzero(padded[:, 1000:]) == 0
    assert torch.equal(wav, original), 'helper must not mutate the caller tensor'


def test_append_tail_silence_preserves_dtype_and_accepts_zero():
    pcm = torch.full((1, 256), 1234, dtype=torch.int16)
    padded = append_tail_silence(pcm, SR)
    assert padded.dtype == torch.int16 and padded[0, 0] == 1234
    assert torch.equal(append_tail_silence(pcm, SR, 0), pcm)
    empty = torch.zeros(1, 0)
    assert torch.equal(append_tail_silence(empty, SR), empty)


def test_tail_buffer_default_is_at_least_three_digit_milliseconds():
    assert 80.0 <= TAIL_SILENCE_MS <= 150.0
