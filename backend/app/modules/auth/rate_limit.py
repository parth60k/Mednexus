"""Thread-safe bounded sliding-window rate limiter for login brute-force protection."""

from __future__ import annotations

import math
import threading
import time
from collections import deque

from app.config import get_settings


class LoginRateLimiter:
    """In-memory sliding-window failed-login limiter keyed by (client_ip, email) and client_ip."""

    def __init__(self, *, max_keys: int = 4096) -> None:
        self._lock = threading.Lock()
        self._max_keys = max_keys
        self._account_failures: dict[tuple[str, str], deque[float]] = {}
        self._ip_failures: dict[str, deque[float]] = {}

    def _prune(self, bucket: deque[float], now: float, window: int) -> None:
        cutoff = now - window
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()

    def _evict_if_needed(self) -> None:
        if len(self._account_failures) > self._max_keys:
            # Drop oldest empty/earliest keys to bound memory
            for key in list(self._account_failures.keys())[: self._max_keys // 4]:
                self._account_failures.pop(key, None)
        if len(self._ip_failures) > self._max_keys:
            for ip_key in list(self._ip_failures.keys())[: self._max_keys // 4]:
                self._ip_failures.pop(ip_key, None)

    def check_allowed(self, client_ip: str, email: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        settings = get_settings()
        window = settings.login_rate_limit_window_seconds
        max_acct = settings.login_rate_limit_max_attempts
        max_ip = settings.login_rate_limit_ip_max_attempts
        now = time.monotonic()
        acct_key = (client_ip, email.lower())

        with self._lock:
            acct_q = self._account_failures.get(acct_key)
            if acct_q is not None:
                self._prune(acct_q, now, window)
                if not acct_q:
                    self._account_failures.pop(acct_key, None)
                elif len(acct_q) >= max_acct:
                    retry_after = max(1, math.ceil(window - (now - acct_q[0])))
                    return False, retry_after

            ip_q = self._ip_failures.get(client_ip)
            if ip_q is not None:
                self._prune(ip_q, now, window)
                if not ip_q:
                    self._ip_failures.pop(client_ip, None)
                elif len(ip_q) >= max_ip:
                    retry_after = max(1, math.ceil(window - (now - ip_q[0])))
                    return False, retry_after

        return True, 0

    def record_failure(self, client_ip: str, email: str) -> None:
        settings = get_settings()
        window = settings.login_rate_limit_window_seconds
        now = time.monotonic()
        acct_key = (client_ip, email.lower())

        with self._lock:
            self._evict_if_needed()
            acct_q = self._account_failures.setdefault(acct_key, deque())
            self._prune(acct_q, now, window)
            acct_q.append(now)

            ip_q = self._ip_failures.setdefault(client_ip, deque())
            self._prune(ip_q, now, window)
            ip_q.append(now)

    def record_success(self, client_ip: str, email: str) -> None:
        acct_key = (client_ip, email.lower())
        with self._lock:
            self._account_failures.pop(acct_key, None)

    def clear(self) -> None:
        with self._lock:
            self._account_failures.clear()
            self._ip_failures.clear()


login_rate_limiter = LoginRateLimiter()
