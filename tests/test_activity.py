"""Exercise two-snapshot activity estimates without a live App or a real clock."""

from unittest.mock import Mock, call

import pytest
from vinc_pytools import ControlError, ProtocolError

from vinc_mcp import activity

TOPIC = "camera/image"
UINT64_MAX = 2**64 - 1


def _sample(ns, *publishers):
    return {
        "topic": TOPIC,
        "sampledAtNs": str(ns),
        "publishers": [
            {"publisherId": str(key), "ringEpoch": str(epoch), "published": str(count)}
            for key, epoch, count in publishers
        ],
    }


@pytest.fixture
def probe(monkeypatch):
    # Limit the fake to passive queries. Any attempt to subscribe fails immediately.
    topic = Mock(spec_set=["name", "stats"])
    topic.name = TOPIC
    clock = Mock(spec_set=["sleep"])
    monkeypatch.setattr(activity, "time", clock)
    calls = Mock()
    calls.attach_mock(topic.stats, "stats")
    calls.attach_mock(clock.sleep, "sleep")

    def measure(first, last):
        topic.stats.side_effect = [first, last]
        return activity.activity(topic, 100)

    return measure, calls


def test_large_counters_use_actual_sample_times(probe):
    measure, calls = probe
    start = UINT64_MAX - 250_000_000
    result = measure(
        _sample(start, (UINT64_MAX, 2, 0), (1, UINT64_MAX, UINT64_MAX - 3)),
        _sample(UINT64_MAX, (1, UINT64_MAX, UINT64_MAX), (UINT64_MAX, 2, 2**53 + 1)),
    )

    assert calls.mock_calls == [call.stats(), call.sleep(0.1), call.stats()]
    assert result["topic"] == TOPIC
    assert result["startNs"] == str(start)
    assert result["endNs"] == str(UINT64_MAX)
    assert result["elapsedNs"] == "250000000"
    small, large = result["publishers"]
    assert small == {
        "publisherId": "1",
        "startRingEpoch": str(UINT64_MAX),
        "endRingEpoch": str(UINT64_MAX),
        "state": "publishing",
        "publishedDelta": "3",
        "hz": 12.0,
    }
    assert large["publisherId"] == str(UINT64_MAX)
    assert large["publishedDelta"] == "9007199254740993"


def test_publisher_identity_and_ring_lifetimes(probe):
    measure, _ = probe
    result = measure(
        _sample(1, (10, 8, 3), (6, 3, 7), (2, 1, 8), (3, 0, 0), (5, 4, 7), (7, 1, 3)),
        _sample(1_000_000_001, (3, 0, 0), (4, 6, 2), (7, 1, 5), (2, 1, 8), (10, 9, 6), (5, 4, 2)),
    )

    assert [
        (
            row["publisherId"],
            row["startRingEpoch"],
            row["endRingEpoch"],
            row["state"],
            row["publishedDelta"],
            row["hz"],
        )
        for row in result["publishers"]
    ] == [
        ("2", "1", "1", "quiet", "0", 0.0),
        ("3", "0", "0", "inactive", None, None),
        ("4", None, "6", "appeared", None, None),
        ("5", "4", "4", "counter_reset", None, None),
        ("6", "3", None, "disappeared", None, None),
        ("7", "1", "1", "publishing", "2", 2.0),
        ("10", "8", "9", "ring_changed", None, None),
    ]


@pytest.mark.parametrize(("start", "end"), [(0, 2), (2, 0)])
def test_lazy_ring_activation_or_retirement_has_no_rate(probe, start, end):
    measure, _ = probe
    result = measure(_sample(1, (1, start, start)), _sample(2, (1, end, end)))
    (row,) = result["publishers"]
    assert row["state"] == "ring_changed"
    assert row["hz"] is None
    assert row["publishedDelta"] is None


def test_no_publishers_needs_only_two_stats_queries(probe):
    measure, calls = probe
    assert measure(_sample(1), _sample(2))["publishers"] == []
    assert calls.mock_calls == [call.stats(), call.sleep(0.1), call.stats()]


@pytest.mark.parametrize("end", [100, 99])
def test_nonadvancing_time_is_invalid(probe, end):
    measure, _ = probe
    with pytest.raises(ProtocolError):
        measure(_sample(100), _sample(end))


@pytest.mark.parametrize(
    "bad",
    [
        {"topic": "other"},
        {"sampledAtNs": 42},
        {"publishers": {}},
        {"publishers": [None]},
        {"publishers": [{}]},
        _sample(1, (2, 4, 3), (2, 5, 6)),
        _sample(1, ("02", 4, 3)),
        _sample(1, (2, -1, 3)),
        _sample(1, (2, 4, "２")),
        _sample(1, (2, 4, UINT64_MAX + 1)),
    ],
)
def test_invalid_first_sample_stops_before_waiting(probe, bad):
    measure, calls = probe
    with pytest.raises(ProtocolError):
        measure(_sample(1) | bad, _sample(2))
    assert calls.mock_calls == [call.stats()]


def test_wrong_topic_in_second_sample_is_not_a_disappearance(probe):
    measure, _ = probe
    with pytest.raises(ProtocolError):
        measure(_sample(1, (2, 3, 5)), _sample(2) | {"topic": "other"})


def test_connection_failure_does_not_restart_sampling(probe):
    measure, calls = probe
    error = ControlError("Disconnected", reason="app_unavailable")
    with pytest.raises(ControlError) as raised:
        measure(_sample(1, (1, 2, 7)), error)
    assert raised.value is error
    assert calls.mock_calls == [call.stats(), call.sleep(0.1), call.stats()]
