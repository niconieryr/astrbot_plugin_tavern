"""Keep OneBot event time distinct from receipt, processing and model output."""

from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def _seconds(value, now):
    if (
        isinstance(value, str)
        and value.isascii()
        and value.isdecimal()
        and len(value) <= 13
    ):
        value = int(value)
    if type(value) not in (int, float):
        return None
    if 10**12 <= value < 10**13:
        value /= 1000
    # Reject sentinel values and implausible future dates. Allow minor clock skew.
    if 946684800 <= value <= now + 300:
        return int(value)
    return None


def event_timing(message, processing_at):
    raw = getattr(message, "raw_message", None)
    sent = raw.get("time") if isinstance(raw, Mapping) else getattr(raw, "time", None)
    result = {"processing_at": processing_at}
    for key, value in (
        ("sent_at", sent),
        ("received_at", getattr(message, "timestamp", None)),
    ):
        stamp = _seconds(value, processing_at)
        if stamp is not None:
            result[key] = stamp
    return result


def user_time(timing):
    return timing.get("sent_at") or timing.get("received_at")


def timing_fields(step):
    return {
        k: step[k] for k in ("sent_at", "received_at", "processing_at") if k in step
    }


def message_clock(timing, timezone):
    """Use the same timezone and minute precision as AstrBot's reminder."""
    stamp = user_time(timing)
    if stamp is None:
        return None
    try:
        zone = ZoneInfo(timezone) if timezone else None
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        zone = None
    return datetime.fromtimestamp(stamp, zone).strftime("%Y-%m-%d %H:%M")
