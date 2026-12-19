"""Trace list metadata only. Opt-in details live in a separate expiring cache."""

from collections import Counter
import json
import secrets
from time import time


def size(obj):
    return len(json.dumps(obj, ensure_ascii=False, default=str, separators=(",", ":")))


def metrics(turn, tools=None):
    counts = Counter(turn.sizes)
    if tools:
        for tool in tools.tools:
            counts["工具定义"] += size([tool.name, tool.description, tool.parameters])
    return dict(counts)


def record(turn, reply, transport, called):
    usage = getattr(reply, "usage", None)
    turn.steps.append(
        {
            "at": int(time()),
            "mode": turn.mode,
            "scope": turn.scope[:8],
            "stats": dict(turn.stats),
            "sizes": dict(turn.sizes),
            "input": getattr(usage, "input", None),
            "cached": getattr(usage, "input_cached", None),
            "output": getattr(usage, "output", None),
            "transport": transport,
            "tools": called,
            "step": len(turn.steps) + 1,
            "turn_id": turn.steps[0]["turn_id"]
            if turn.steps
            else secrets.token_hex(16),
        }
    )
