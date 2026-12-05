"""Bounded, process-local login attempt budget for the single-process demo."""
import math
from collections import OrderedDict, deque
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request


class LoginThrottle:
    def __init__(self, limit=10, window_seconds=300, max_clients=4096, clock=monotonic):
        self.limit = limit
        self.window = window_seconds
        self.max_clients = max_clients
        self.clock = clock
        self.clients = OrderedDict()
        self.lock = Lock()

    def check(self, address: str) -> None:
        # Reserve a slot BEFORE password hashing, including concurrent attempts.
        with self.lock:
            now = self.clock()
            attempts = self.clients.pop(address, deque())
            while attempts and attempts[0] <= now - self.window:
                attempts.popleft()
            self.clients[address] = attempts
            if len(attempts) >= self.limit:
                # The oldest attempt leaves the window at exactly attempts[0] + window, so the
                # smallest whole wait that is accepted is the ceiling; int(x) + 1 overshot
                # by a second whenever x was whole (e.g. 300 s reported as 301).
                retry = max(1, math.ceil(attempts[0] + self.window - now))
                raise HTTPException(429, "Too many login attempts. Try again later.",
                                    headers={"Retry-After": str(retry)})
            attempts.append(now)
            while len(self.clients) > self.max_clients:
                self.clients.popitem(last=False)


login_throttle = LoginThrottle()


def limit_login(request: Request) -> None:
    # Never parse user-supplied forwarding headers here. Configure trusted
    # reverse proxies explicitly in Uvicorn when deploying behind one.
    login_throttle.check(request.client.host if request.client else "unknown")
