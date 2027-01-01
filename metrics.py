"""Trace list metadata only. Details are stored separately."""

from collections import Counter
import json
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
            "mode": turn.config.get("prompt_backend", "猫神引导"),
            "model": turn.model.rsplit(":", 1)[0],
            "fallback": bool(turn.providers and turn.provider is not turn.providers[0]),
            "scope": turn.scope[:8],
            "stats": dict(turn.stats),
            "sizes": dict(turn.sizes),
            "input": getattr(usage, "input", None),
            "cached": getattr(usage, "input_cached", None),
            "output": getattr(usage, "output", None),
            "transport": transport,
            "tools": called,
            "step": len(turn.steps) + 1,
            "turn_id": turn.turn_id,
            "searches": turn.searches,
        }
    )
