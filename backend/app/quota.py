"""Daily AI budgets, enforced before the vendor refuses.

Free tiers are small and metered per day, not per minute: Gemini answers ten TTS
requests a day, and a Workers AI allowance can be spent by one episode with a few
regenerations. Running until the provider returns 429 wastes the calls already
spent and leaves an episode half-finished.

So every metered call is recorded, and a call that would exceed the day's cap is
refused locally. The refusal carries the moment the allowance resets, which the
worker uses to defer the job instead of failing it — an episode then finishes over
two days rather than dying at the quota wall.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone

from .providers.base import ProviderUnavailable
from .security import iso

KINDS = ("text", "vision", "image", "tts")


def next_reset(now: datetime | None = None, *, grace_minutes: int = 5) -> datetime:
    """When the daily allowance is available again: the next UTC midnight.

    The free-tier counters are daily and reset at midnight Pacific for Gemini and
    midnight UTC for Workers AI. UTC midnight plus a grace period is late enough for
    both and early enough that a deferred episode still runs the same night.
    """
    now = now or datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).date()
    return datetime.combine(tomorrow, time(0, 0), tzinfo=timezone.utc) + timedelta(
        minutes=grace_minutes
    )


class BudgetExhausted(ProviderUnavailable):
    """The studio's own daily allowance for a capability is spent."""

    def __init__(self, kind: str, spent: int, cap: int, resume_at: datetime) -> None:
        self.kind = kind
        self.spent = spent
        self.cap = cap
        self.resume_at = resume_at
        super().__init__(
            f"Daily {kind} budget spent ({spent}/{cap}). Generation resumes after "
            f"{resume_at.strftime('%Y-%m-%d %H:%M UTC')}.",
            reason="budget",
        )


@dataclass
class DayUsage:
    kind: str
    spent: int
    cap: int

    @property
    def remaining(self) -> int:
        return max(0, self.cap - self.spent)


class Ledger:
    """Counts metered calls per UTC day and refuses the one that breaks the cap."""

    def __init__(self, conn: sqlite3.Connection, caps: dict[str, int], *, episode_id: str = "") -> None:
        self.conn = conn
        self.caps = caps
        self.episode_id = episode_id

    @staticmethod
    def day(now: datetime | None = None) -> str:
        return (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d")

    def spent(self, kind: str, day: str | None = None) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(units), 0) AS units FROM ai_spend WHERE day=? AND kind=?",
            (day or self.day(), kind),
        ).fetchone()
        return int(row["units"] if row is not None else 0)

    def cap(self, kind: str) -> int:
        return int(self.caps.get(kind, 0))

    def usage(self) -> list[DayUsage]:
        return [DayUsage(kind, self.spent(kind), self.cap(kind)) for kind in KINDS]

    def check(self, kind: str, *, units: int = 1) -> None:
        cap = self.cap(kind)
        if cap <= 0:
            return
        spent = self.spent(kind)
        if spent + units > cap:
            raise BudgetExhausted(kind, spent, cap, next_reset())

    def record(self, kind: str, *, provider: str, model: str, units: int = 1) -> None:
        self.conn.execute(
            "INSERT INTO ai_spend(day, kind, provider, model, episode_id, units, created_at) "
            "VALUES(?,?,?,?,?,?,?)",
            (self.day(), kind, provider, model, self.episode_id, units, iso()),
        )
        self.conn.commit()
