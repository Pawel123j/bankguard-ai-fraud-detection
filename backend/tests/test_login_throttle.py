from concurrent.futures import ThreadPoolExecutor

import pytest
from app.login_throttle import LoginThrottle
from fastapi import HTTPException


def test_login_api_limits_attempts_and_ignores_spoofed_forwarding(client):
    payload = {"email": "unknown@example.org", "password": "invalid"}
    for _ in range(10):
        assert client.post("/api/auth/login", json=payload).status_code == 401
    response = client.post("/api/auth/login", json=payload,
                           headers={"X-Forwarded-For": "203.0.113.5"})
    assert response.status_code == 429
    assert int(response.headers["Retry-After"]) > 0


def test_budgets_expire_without_unbounded_memory():
    now = [1000.0]
    throttle = LoginThrottle(limit=1, window_seconds=10, max_clients=2, clock=lambda: now[0])
    throttle.check("a")
    with pytest.raises(HTTPException) as error:
        throttle.check("a")
    assert error.value.status_code == 429
    now[0] += 11
    throttle.check("a")
    throttle.check("b")
    throttle.check("c")
    assert len(throttle.clients) == 2


def test_parallel_attempts_cannot_exceed_budget():
    throttle = LoginThrottle(limit=3)
    def attempt(_):
        try:
            throttle.check("shared-client")
            return True
        except HTTPException:
            return False
    with ThreadPoolExecutor(max_workers=12) as pool:
        assert sum(pool.map(attempt, range(12))) == 3


def _blocked_until(throttle, address):
    with pytest.raises(HTTPException) as error:
        throttle.check(address)
    assert error.value.status_code == 429
    return int(error.value.headers["Retry-After"])


@pytest.mark.parametrize(
    "elapsed,expected",
    [(0, 10), (5.5, 5), (8, 2), (9.999, 1), (10, None), (10.001, None)],
    ids=["window-start", "mid-fraction", "whole-seconds-left", "last-instant", "window-end", "after-end"],
)
def test_decision_and_retry_after_at_the_end_of_the_window(elapsed, expected):
    """An attempt at t leaves the window at exactly t + window; Retry-After is the
    smallest whole number of seconds after which the next attempt is accepted."""
    now = [1000.0]
    throttle = LoginThrottle(limit=1, window_seconds=10, clock=lambda: now[0])
    throttle.check("a")
    now[0] += elapsed
    if expected is None:
        throttle.check("a")  # accepted: the first attempt has just left the window
    else:
        assert _blocked_until(throttle, "a") == expected


@pytest.mark.parametrize("elapsed", [0, 3, 6.25, 9.5])
def test_waiting_the_advertised_retry_after_is_exactly_enough(elapsed):
    def blocked_at(t):
        now = [1000.0]
        throttle = LoginThrottle(limit=1, window_seconds=10, clock=lambda: now[0])
        throttle.check("a")
        now[0] = t
        return throttle, now

    throttle, now = blocked_at(1000.0 + elapsed)
    retry_after = _blocked_until(throttle, "a")

    throttle, now = blocked_at(1000.0 + elapsed + retry_after)
    throttle.check("a")  # waiting Retry-After seconds is accepted
    if retry_after > 1:
        throttle, now = blocked_at(1000.0 + elapsed + retry_after - 1)
        _blocked_until(throttle, "a")  # one second less is still too early
