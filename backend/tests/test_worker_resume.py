"""A provider allowance that is spent is a wait, not a failure.

The studio promises to work while the laptop is off, so an episode paused on a
provider's daily quota has to resume on its own when that quota resets. A wrong
credential is the opposite: waiting never fixes it, so it stays blocked.
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.worker import _next_provider_reset


def test_the_reset_is_the_next_utc_day_with_a_margin():
    now = datetime(2026, 12, 20, 7, 2, tzinfo=timezone.utc)
    resume = _next_provider_reset(now)
    assert resume.date().isoformat() == "2026-12-21"
    assert resume.hour == 0 and resume.minute == 5


def test_late_in_the_day_still_resumes_after_midnight():
    now = datetime(2026, 12, 20, 23, 59, tzinfo=timezone.utc)
    resume = _next_provider_reset(now)
    assert resume > now
    assert resume.date().isoformat() == "2026-12-21"
