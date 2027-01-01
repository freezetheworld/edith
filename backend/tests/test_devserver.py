"""The dev reloader waits for a live agent turn instead of killing it (chat 406 was interrupted four times)."""

from devserver import wait_for_idle


def test_no_turn_means_no_wait():
    assert wait_for_idle(lambda: False, max_wait=10, sleep=lambda _: None) is True


def test_a_turn_gets_to_finish_before_the_reload():
    states = iter([True, True, False])
    assert wait_for_idle(lambda: next(states), max_wait=10, sleep=lambda _: None) is True


def test_a_runaway_turn_times_out_instead_of_blocking_forever():
    assert wait_for_idle(lambda: True, max_wait=0, sleep=lambda _: None) is False
