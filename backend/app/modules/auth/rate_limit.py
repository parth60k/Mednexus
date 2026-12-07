"""PostgreSQL-backed sliding-window login rate limiter safe across multiple workers."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.models import LoginAttempt


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class PostgresLoginRateLimiter:
    """Shared sliding-window failed-login rate limiter stored in PostgreSQL.

    Works consistently across multiple Uvicorn/Gunicorn workers without Redis.
    Automatically prunes expired window entries and never permanently locks accounts.
    """

    def check_allowed(self, db: Session, client_ip: str, email: str) -> tuple[bool, int]:
        """Return (allowed, retry_after_seconds)."""
        settings = get_settings()
        window = settings.login_rate_limit_window_seconds
        max_acct = settings.login_rate_limit_max_attempts
        max_ip = settings.login_rate_limit_ip_max_attempts
        now = _utcnow()
        cutoff = now - timedelta(seconds=window)
        norm_email = email.lower()

        acct_row = db.execute(
            select(func.count(LoginAttempt.id), func.min(LoginAttempt.attempted_at)).where(
                LoginAttempt.client_ip == client_ip,
                LoginAttempt.email == norm_email,
                LoginAttempt.attempted_at > cutoff,
            )
        ).one()
        acct_count = int(acct_row[0])
        acct_oldest: datetime | None = acct_row[1]
        if acct_count >= max_acct and acct_oldest is not None:
            elapsed = (now - acct_oldest).total_seconds()
            retry_after = max(1, math.ceil(window - elapsed))
            return False, retry_after

        ip_row = db.execute(
            select(func.count(LoginAttempt.id), func.min(LoginAttempt.attempted_at)).where(
                LoginAttempt.client_ip == client_ip,
                LoginAttempt.attempted_at > cutoff,
            )
        ).one()
        ip_count = int(ip_row[0])
        ip_oldest: datetime | None = ip_row[1]
        if ip_count >= max_ip and ip_oldest is not None:
            elapsed = (now - ip_oldest).total_seconds()
            retry_after = max(1, math.ceil(window - elapsed))
            return False, retry_after

        return True, 0

    def record_failure(self, db: Session, client_ip: str, email: str) -> None:
        settings = get_settings()
        now = _utcnow()
        cutoff = now - timedelta(seconds=settings.login_rate_limit_window_seconds)
        db.execute(delete(LoginAttempt).where(LoginAttempt.attempted_at <= cutoff))
        db.add(
            LoginAttempt(
                client_ip=client_ip[:64],
                email=email.lower()[:255],
                attempted_at=now,
            )
        )
        db.commit()

    def record_success(self, db: Session, client_ip: str, email: str) -> None:
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.client_ip == client_ip[:64],
                LoginAttempt.email == email.lower()[:255],
            )
        )
        db.commit()

    def clear_all(self, db: Session) -> None:
        db.execute(delete(LoginAttempt))
        db.commit()


login_rate_limiter = PostgresLoginRateLimiter()
