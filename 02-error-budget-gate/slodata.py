"""Synthetic SLO data: 28 days of request and error counts for an invented service."""

from datetime import datetime, timedelta

PER_DAY = 1_000_000
NORMAL = 0.0002  # share of requests that fail on an ordinary day


def slo_data(now: datetime, incidents: dict[int, float] | None = None, last_hour=NORMAL) -> dict:
    """`incidents` maps "days ago" to the share of that day's requests that failed."""
    incidents = incidents or {}
    days = [
        {
            "date": str(now.date() - timedelta(days=ago)),
            "total": PER_DAY,
            "errors": round(PER_DAY * incidents.get(ago, NORMAL)),
        }
        for ago in range(27, -1, -1)
    ]
    return {
        "service": "checkout",
        "objective": 99.9,
        "window_days": 28,
        "updated": now.isoformat(),
        "days": days,
        "last_hour": {"total": 40_000, "errors": round(40_000 * last_hour)},
    }
