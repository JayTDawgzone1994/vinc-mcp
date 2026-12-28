"""Compare only publishers whose counters share one active ring lifetime."""

from __future__ import annotations

import time
from typing import Any

from vinc_pytools import ProtocolError, Topic


def _counter(value: object) -> int:
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 20:
        number = int(value)
        if str(number) == value and number < 2**64:
            return number
    raise ProtocolError("Expected an unsigned decimal counter")


def _sample(topic: str, data: dict) -> tuple[int, dict[str, tuple[str, int]]]:
    if data.get("topic") != topic or not isinstance(data.get("publishers"), list):
        raise ProtocolError("Mismatched Topic statistics")
    publishers = {}
    for row in data["publishers"]:
        if not isinstance(row, dict):
            raise ProtocolError("Invalid Publisher sample")
        key = str(_counter(row.get("publisherId")))
        if key in publishers:
            raise ProtocolError("Duplicate Publisher ID")
        epoch = str(_counter(row.get("ringEpoch")))
        publishers[key] = (epoch, _counter(row.get("published")))
    return _counter(data.get("sampledAtNs")), publishers


def activity(topic: Topic, sample_ms: int) -> dict[str, Any]:
    # Both samples use one connection. A restart or broken stream must end this comparison.
    start, before = _sample(topic.name, topic.stats())
    time.sleep(sample_ms / 1000)
    end, after = _sample(topic.name, topic.stats())
    elapsed = end - start
    if elapsed <= 0:
        raise ProtocolError("Sample time did not advance")

    rows = []
    for key in sorted(before.keys() | after.keys(), key=int):
        previous, first = before.get(key, (None, 0))
        epoch, last = after.get(key, (None, 0))
        delta = None
        if previous is None:
            state = "appeared"
        elif epoch is None:
            state = "disappeared"
        elif epoch != previous:
            state = "ring_changed"
        elif epoch == "0":
            state = "inactive"
        elif last < first:
            state = "counter_reset"
        else:
            delta = last - first
            state = "publishing" if delta else "quiet"
        rows.append(
            {
                "publisherId": key,
                "startRingEpoch": previous,
                "endRingEpoch": epoch,
                "state": state,
                "publishedDelta": str(delta) if delta is not None else None,
                "hz": delta * 1_000_000_000 / elapsed if delta is not None else None,
            }
        )

    return {
        "topic": topic.name,
        "startNs": str(start),
        "endNs": str(end),
        "elapsedNs": str(elapsed),
        "publishers": rows,
    }
