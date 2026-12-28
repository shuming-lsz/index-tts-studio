# -*- coding: utf-8 -*-
import threading

from studio.runtime import inference_slot


class _DummyTTS:
    gr_progress = None


def test_inference_slot_does_not_expose_progress_to_a_waiting_request():
    tts = _DummyTTS()
    owner_entered = threading.Event()
    waiter_entered = threading.Event()
    release = threading.Event()
    seen = []
    errors = []

    def owner():
        try:
            with inference_slot(tts, 'owner-progress'):
                seen.append(tts.gr_progress)
                owner_entered.set()
                assert release.wait(5)
        except BaseException as exc:  # make a thread failure visible to pytest
            errors.append(exc)

    def waiter():
        try:
            with inference_slot(tts, 'waiter-progress'):
                seen.append(tts.gr_progress)
                waiter_entered.set()
        except BaseException as exc:
            errors.append(exc)

    first = threading.Thread(target=owner)
    first.start()
    try:
        assert owner_entered.wait(2)
        second = threading.Thread(target=waiter)
        second.start()
        assert not waiter_entered.wait(0.2)
        # The waiting request must not have touched the shared attribute yet.
        assert tts.gr_progress == 'owner-progress'
        release.set()
        first.join(3)
        second.join(3)
    finally:
        release.set()
        first.join(3)
    assert seen == ['owner-progress', 'waiter-progress']
    assert waiter_entered.is_set()
    assert tts.gr_progress is None
    assert errors == []
