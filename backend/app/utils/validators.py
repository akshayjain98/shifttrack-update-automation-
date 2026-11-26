from __future__ import annotations

import re

_SAFE_PATH = re.compile(r"^/[A-Za-z0-9_\-./?=&%#]*$")


def validate_cron(expr: str) -> str:
    """Validate a 5-field crontab expression using APScheduler's own parser."""
    from apscheduler.triggers.cron import CronTrigger

    expr = " ".join(expr.split())
    if len(expr.split(" ")) != 5:
        raise ValueError("Schedule must be a 5-field cron expression, e.g. '0 17 * * 1-5'")
    try:
        CronTrigger.from_crontab(expr)
    except ValueError as exc:
        raise ValueError(f"Invalid cron expression: {exc}") from exc
    return expr


def validate_relative_path(path: str) -> str:
    """Navigation paths in the field mapping must stay on the ShiftTrack origin."""
    if not _SAFE_PATH.match(path) or path.startswith("//"):
        raise ValueError(f"Navigation path must be a site-relative path starting with '/': {path!r}")
    return path


_WINDOW = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)-([01]\d|2[0-3]):([0-5]\d)$")


def validate_window(v: str) -> str:
    """A local-time window 'HH:MM-HH:MM' (start <= end, same day)."""
    v = v.replace(" ", "")
    m = _WINDOW.match(v)
    if not m:
        raise ValueError("Time window must look like 09:50-10:00")
    a, b = int(m[1]) * 60 + int(m[2]), int(m[3]) * 60 + int(m[4])
    if a > b:
        raise ValueError("Time window start must be before its end")
    return v


def window_minutes(v: str) -> tuple[int, int]:
    a, b = validate_window(v).split("-")
    to_min = lambda t: int(t[:2]) * 60 + int(t[3:])  # noqa: E731
    return to_min(a), to_min(b)
