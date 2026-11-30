import pytest

from goldsignals.supervisor import keep_running, sweep_forever


class Stop(Exception):
    pass


def scripted(*outcomes):
    """A start() that raises each outcome in turn (an exception instance) or returns (None)."""
    calls = []

    async def start():
        calls.append(1)
        outcome = outcomes[len(calls) - 1]
        if outcome is not None:
            raise outcome

    return start, calls


async def test_restarts_after_connection_errors_with_backoff():  # I2
    start, calls = scripted(ConnectionError("down"), OSError("no network"), Stop())
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    with pytest.raises(Stop):
        await keep_running(start, sleep=sleep, clock=lambda: 0.0)
    assert len(calls) == 3 and sleeps == [10.0, 20.0]


async def test_clean_disconnect_also_restarts():
    start, calls = scripted(None, Stop())

    async def sleep(s):
        pass

    with pytest.raises(Stop):
        await keep_running(start, sleep=sleep, clock=lambda: 0.0)
    assert len(calls) == 2


async def test_other_errors_are_not_swallowed():
    start, calls = scripted(ValueError("bug"))
    with pytest.raises(ValueError):
        await keep_running(start, sleep=None, clock=lambda: 0.0)
    assert len(calls) == 1


async def test_backoff_resets_after_a_long_healthy_run():
    times = iter([0.0, 5.0, 5.0, 5.0 + 3600, 5.0 + 3600, 5.0 + 3600])
    start, _ = scripted(ConnectionError(), ConnectionError(), Stop())
    sleeps = []

    async def sleep(s):
        sleeps.append(s)

    with pytest.raises(Stop):
        await keep_running(start, sleep=sleep, clock=lambda: next(times))
    assert sleeps == [10.0, 10.0]


async def test_sweep_runs_each_cycle_and_survives_errors():  # C1/I1: periodic catch-up and alert retry
    events = []
    cycles = iter(range(3))

    async def sleep(s):
        events.append(("sleep", s))
        if next(cycles) == 2:
            raise Stop()

    async def catch_up():
        events.append("catch_up")
        if len([e for e in events if e == "catch_up"]) == 1:
            raise ConnectionError("blip")

    async def retry():
        events.append("retry")

    with pytest.raises(Stop):
        await sweep_forever(catch_up, retry, every=180, sleep=sleep)
    assert events == [("sleep", 180), "catch_up", "retry", ("sleep", 180), "catch_up", "retry", ("sleep", 180)]
