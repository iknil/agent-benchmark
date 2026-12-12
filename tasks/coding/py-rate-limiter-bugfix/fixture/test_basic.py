from rate_limiter import SlidingWindowRateLimiter


def test_quota_recovers_after_window():
    now = 0.0
    limiter = SlidingWindowRateLimiter(2, 10, clock=lambda: now)
    assert limiter.allow("catalog")
    assert limiter.allow("catalog")
    assert not limiter.allow("catalog")
    now = 11.0
    assert limiter.allow("catalog")
