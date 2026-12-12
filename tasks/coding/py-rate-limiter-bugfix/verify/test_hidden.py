from concurrent.futures import ThreadPoolExecutor

from rate_limiter import SlidingWindowRateLimiter


def test_exact_expiry_and_rejected_requests():
    now = 100.0
    limiter = SlidingWindowRateLimiter(1, 10, clock=lambda: now)
    assert limiter.allow("catalog")
    now = 109.999
    assert not limiter.allow("catalog")
    now = 110.0
    assert limiter.allow("catalog")


def test_independent_keys_with_shared_prefix():
    limiter = SlidingWindowRateLimiter(1, 10, clock=lambda: 100.0)
    assert limiter.allow("catalog:read")
    assert limiter.allow("catalog:write")
    assert limiter.allow("catalog")
    assert not limiter.allow("catalog:read")
    assert not limiter.allow("catalog:write")


def test_rolling_window_with_injected_monotonic_clock():
    now = 0.0
    limiter = SlidingWindowRateLimiter(2, 10, clock=lambda: now)
    assert limiter.allow("catalog")
    now = 5.0
    assert limiter.allow("catalog")
    now = 9.0
    assert not limiter.allow("catalog")
    now = 11.0
    assert limiter.allow("catalog")
    assert not limiter.allow("catalog")
    now = 16.0
    assert limiter.allow("catalog")


def test_concurrent_burst_obeys_quota():
    limiter = SlidingWindowRateLimiter(5, 10, clock=lambda: 100.0)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(limiter.allow, ["catalog"] * 40))
    assert sum(results) == 5
