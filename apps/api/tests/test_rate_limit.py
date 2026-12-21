from sales_api.rate_limit import SlidingWindowLimiter


class ManualClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_requests_over_the_limit_are_refused_until_the_window_passes() -> None:
    clock = ManualClock()
    limiter = SlidingWindowLimiter(limit=2, window_seconds=60, clock=clock)

    assert [limiter.allow("1.2.3.4") for _ in range(3)] == [True, True, False]
    clock.now = 59.0
    assert limiter.allow("1.2.3.4") is False
    clock.now = 60.0
    assert limiter.allow("1.2.3.4") is True


def test_each_client_has_its_own_allowance() -> None:
    limiter = SlidingWindowLimiter(limit=1, window_seconds=60, clock=ManualClock())

    assert limiter.allow("1.2.3.4") is True
    assert limiter.allow("5.6.7.8") is True
    assert limiter.allow("1.2.3.4") is False
