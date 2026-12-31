"""Policy, identifiers and operation outcomes at the public pytools boundary."""

from contextlib import nullcontext
from unittest.mock import Mock

import pytest
import vinc_pytools as vinc

from vinc_mcp.bridge import MAX_DISCOVERY, Bridge
from vinc_mcp.catalog import TOOLS, WRITES

TARGET = {"app": "camera", "appInstanceId": "generation-1"}
WRITE = {**TARGET, "operationId": "sample-operation"}


def discovery(name="camera"):
    return {
        "name": name,
        "appInstanceId": "generation-1",
        "apiVersion": "1.1",
        "methods": ["app.info", "module.stop"],
        "features": {"detail": True},
    }


@pytest.fixture
def app(monkeypatch):
    client = Mock(app_instance_id=TARGET["appInstanceId"])
    client.discovery = discovery()
    client.methods = {tool.method for tool in TOOLS}
    connect = Mock(return_value=nullcontext(client))
    monkeypatch.setattr(vinc, "connect", connect)
    monkeypatch.setattr(vinc, "discover", Mock(side_effect=AssertionError("Unexpected scan")))
    return client


def operation(state, **data):
    result = {"operationId": WRITE["operationId"], "state": state, **data}
    return vinc.Operation(None, WRITE["operationId"], state, None, None, None, None, result)


def test_read_only_blocks_every_write_before_connecting(app):
    bridge = Bridge()
    assert len(bridge.tools) == 14
    assert len(WRITES) == 6
    assert not any(tool.writes for tool in bridge.tools)
    for tool in TOOLS:
        if tool.writes:
            reply = bridge.call(tool.tool_name, WRITE)
            assert reply.failed and reply.payload["error"]["reason"] == "tool_unavailable"
    assert bridge.call("vinc_shell", {"script": "exit"}).failed
    vinc.connect.assert_not_called()


@pytest.mark.parametrize(
    "name,methods",
    [(None, ["module.stop"]), ("../foo", []), ("app", ["shell"]), ("APP", []), ("x" * 49, [])],
)
def test_invalid_configuration(name, methods):
    with pytest.raises(ValueError):
        Bridge(name, methods)


def test_scope_and_capability_intersection(app):
    bridge = Bridge("camera", ["module.stop", "module.start"])
    assert len(bridge.tools) == 16
    assert bridge.call("vinc_discover", {"app": "other"}).failed
    assert bridge.call("vinc_param_get", {**TARGET, "app": "other", "name": "x"}).failed
    vinc.connect.assert_not_called()
    reply = bridge.call("vinc_discover", {})
    assert reply.payload["complete"] and reply.payload["apps"][0]["enabledWrites"] == [
        "module.stop"
    ]
    vinc.connect.assert_called_once_with("camera", timeout=5)
    vinc.discover.assert_not_called()
    app.methods = {"app.info"}
    result = bridge.call("vinc_module_start", {**WRITE, "type": "test"})
    assert result.failed and result.payload["error"]["reason"] == "unsupported_method"
    app.start.assert_not_called()


def test_partial_discovery_keeps_verified_results(monkeypatch):
    def discover(**kwargs):
        yield discovery()
        raise vinc.ControlError("timeout", reason="timeout")

    monkeypatch.setattr(vinc, "discover", discover)
    reply = Bridge().call("vinc_discover", {})
    assert reply.failed and not reply.payload["complete"]
    assert reply.payload["apps"][0]["app"] == "camera"
    assert reply.payload["error"]["reason"] == "timeout"


def test_discovery_cap(monkeypatch):
    apps = (discovery(str(i)) for i in range(MAX_DISCOVERY + 1))
    monkeypatch.setattr(vinc, "discover", lambda **kwargs: apps)
    result = Bridge().call("vinc_discover", {}).payload
    assert len(result["apps"]) == MAX_DISCOVERY and not result["complete"]


def test_generation_pin_checked_before_read_or_write(app):
    app.app_instance_id = "new"
    bridge = Bridge("camera", WRITES)
    for tool, params in [("vinc_app_info", TARGET), ("vinc_app_shutdown", WRITE)]:
        reply = bridge.call(tool, params)
        assert reply.failed and reply.payload["error"]["reason"] == "app_instance_changed"
        vinc.connect.assert_called_with("camera", app_instance_id="generation-1", timeout=5)
    app.info.assert_not_called()
    app.shutdown.assert_not_called()


def test_exact_mid_and_literal_tokens(app):
    module = Mock(mid="12", info={"kind": "user"})
    module.command.return_value = operation("accepted")
    app.modules.return_value = iter([module])
    args = ["camera", "a b", "$unchanged", "曝光", ""]
    reply = Bridge("camera", ["module.command"]).call(
        "vinc_module_command", {**WRITE, "mid": "12", "args": args}
    )
    app.modules.assert_called_once_with(mid="12", include_system=True, total_timeout=5)
    module.command.assert_called_once_with(*args, operation_id=WRITE["operationId"])
    assert reply.payload["operationId"] == WRITE["operationId"]
    assert "vinc_operation_get" in reply.payload["nextAction"]


@pytest.mark.parametrize(
    "mid,kind,reason",
    [("12", "system", "system_module_protected"), ("13", "user", "module_not_found")],
)
def test_module_safety(app, mid, kind, reason):
    module = Mock(mid=mid, info={"kind": kind})
    app.modules.return_value = iter([module])
    reply = Bridge("camera", WRITES).call("vinc_module_stop", {**WRITE, "mid": "12"})
    assert reply.failed and reply.payload["error"]["reason"] == reason
    module.stop.assert_not_called()


def test_cursor_not_consumed_or_rewritten(app):
    page = {"topics": [], "next": "opaque:下一頁"}
    app.topics_page.return_value = page
    params = {**TARGET, "search": "foo", "schema": str(2**64 - 1), "cursor": "abc"}
    reply = Bridge().call("vinc_topic_list", params)
    app.topics_page.assert_called_once_with(search="foo", schema=str(2**64 - 1), cursor="abc")
    assert reply.payload["result"] == page


def test_topic_prefix_forwards_one_page_only(app):
    app.supports_topic_prefix = True
    app.topics_page.return_value = {"topics": [], "next": "next:opaque"}
    params = {**TARGET, "prefix": "前方/Camera/", "schema": "42", "cursor": "page:1"}
    reply = Bridge().call("vinc_topic_list", params)
    assert not reply.failed and reply.payload["result"] == app.topics_page.return_value
    app.topics_page.assert_called_once_with(prefix="前方/Camera/", schema="42", cursor="page:1")


@pytest.mark.parametrize("support", [False, None])
def test_topic_prefix_requires_server_and_client_support(app, support):
    if support is None:
        # A current App can advertise support to a client from an earlier SDK build.
        app.discovery["features"]["topicPrefix"] = True
        del app.supports_topic_prefix
    else:
        app.supports_topic_prefix = support
    reply = Bridge().call("vinc_topic_list", {**TARGET, "prefix": "camera/"})
    assert reply.failed and reply.payload["error"]["reason"] == "unsupported_feature"
    app.topics_page.assert_not_called()


def test_topic_prefix_preserves_cursor_failure_without_retry(app):
    app.supports_topic_prefix = True
    app.topics_page.side_effect = vinc.RequestError(
        {
            "code": -32016,
            "message": "Invalid cursor",
            "data": {"reason": "invalid_cursor", "retryable": False},
        }
    )
    reply = Bridge().call("vinc_topic_list", {**TARGET, "prefix": "@robot/", "cursor": "bad"})
    assert reply.failed and reply.payload["error"]["reason"] == "invalid_cursor"
    app.topics_page.assert_called_once_with(prefix="@robot/", schema=None, cursor="bad")


@pytest.mark.parametrize(
    "state,failed",
    [
        ("accepted", False),
        ("running", False),
        ("succeeded", False),
        ("failed", True),
        ("outcome_unknown", True),
    ],
)
def test_poll_preserves_result(app, state, failed):
    snapshot = operation(state, returnCode=4, data={"original": True})
    app.operation.return_value = snapshot
    reply = Bridge().call("vinc_operation_get", WRITE)
    app.operation.assert_called_once_with(WRITE["operationId"])
    assert reply.payload["result"] == snapshot.result
    assert reply.failed is failed
    if state == "outcome_unknown":
        assert "Do not replay" in reply.payload["nextAction"]


def test_poll_waits_on_original_operation(app):
    pending = Mock(state="running")
    pending.wait.return_value = operation("succeeded")
    app.operation.return_value = pending
    reply = Bridge().call("vinc_operation_get", {**WRITE, "waitSeconds": 2})
    assert reply.payload["result"]["state"] == "succeeded"
    pending.wait.assert_called_once_with(timeout=2)
    app.operation.assert_called_once_with(WRITE["operationId"])


def test_ack_does_not_prove_shutdown(app):
    app.shutdown.return_value = operation("accepted")
    reply = Bridge("camera", WRITES).call("vinc_app_shutdown", WRITE)
    assert "verify process exit" in reply.payload["nextAction"]


def test_lost_write_ack_never_replayed(app):
    error = vinc.Unconfirmed(TARGET["appInstanceId"], WRITE["operationId"])
    error.__cause__ = vinc.ControlError("lost stream", reason="connection_lost")
    app.start.side_effect = error
    reply = Bridge("camera", WRITES).call("vinc_module_start", {**WRITE, "type": "sensor"})
    assert reply.failed and reply.payload["error"]["reason"] == "unconfirmed"
    assert reply.payload["error"]["cause"] == "connection_lost"
    assert WRITE.items() <= reply.payload.items()
    app.start.assert_called_once_with("sensor", [], operation_id=WRITE["operationId"])


def test_structured_rejection(app):
    app.operation.side_effect = vinc.RequestError(
        {
            "code": -32001,
            "message": "Not retained",
            "data": {"reason": "operation_unknown", "retryable": False},
        }
    )
    reply = Bridge().call("vinc_operation_get", WRITE)
    assert reply.failed and reply.payload["error"]["reason"] == "operation_unknown"
    assert reply.payload["error"]["code"] == -32001
    assert reply.payload["error"]["retryable"] is False
    assert WRITE.items() <= reply.payload.items()


@pytest.mark.parametrize(
    "tool,params",
    [
        ("vinc_module_list", {"mid": 7}),
        ("vinc_module_list", {"mid": "01"}),
        ("vinc_module_health", {"mid": str(2**63 - 1)}),
        ("vinc_topic_list", {"schema": "0"}),
        ("vinc_topic_list", {"schema": str(2**64)}),
        ("vinc_topic_list", {"cursor": ""}),
        ("vinc_topic_list", {"prefix": ""}),
        ("vinc_topic_list", {"prefix": None}),
        ("vinc_topic_list", {"prefix": "cam\0era"}),
        ("vinc_topic_list", {"prefix": 1}),
        ("vinc_topic_list", {"prefix": "frames/", "search": "camera"}),
        ("vinc_topic_list", {"prefix": "frames/", "search": ""}),
        ("vinc_topic_list", {"prefix": "frames/", "search": None}),
        ("vinc_param_list", {"prefix": "camera"}),
        ("vinc_topic_activity", {"topic": "x", "sampleMs": 99}),
        ("vinc_topic_activity", {"topic": "x", "sampleMs": 2001}),
        ("vinc_operation_get", {"operationId": "a", "waitSeconds": 31}),
        ("vinc_module_command", {"operationId": "x", "mid": "1", "args": "private value"}),
        ("vinc_module_stop", {"mid": "1", "operationId": "測" * 43}),
        ("vinc_module_start", {"type": "test", "operationId": "x", "args": ["x"] * 256}),
        ("vinc_app_shutdown", {}),
        ("vinc_app_info", {"endpoint": "private value"}),
        ("vinc_param_list", {"appInstanceId": ""}),
    ],
)
def test_bad_input_does_not_open_control(app, tool, params):
    reply = Bridge("camera", WRITES).call(tool, {**TARGET, **params})
    assert reply.failed and reply.payload["error"]["reason"] == "invalid_params"
    assert "private value" not in str(reply.payload)
    vinc.connect.assert_not_called()


@pytest.mark.parametrize(
    "kind,value,valid",
    [
        ("bool", True, True),
        ("bool", 1, False),
        ("int8", True, False),
        ("int8", -128, True),
        ("uint8", 256, False),
        ("int32", 2**31, False),
        ("uint32", 2**32 - 1, True),
        ("int64", str(-(2**63)), True),
        ("uint64", str(2**64 - 1), True),
        ("uint64", 2**62, False),
        ("int64", str(2**63), False),
        ("int64", "-0", False),
        ("string", "", True),
        ("double", 2.25, True),
        ("double", "2.5", False),
        ("float", "nan", True),
        ("float", True, False),
        ("float", float("inf"), False),
    ],
)
def test_typed_param_writes(app, kind, value, valid):
    app.param.set.return_value = operation("accepted")
    reply = Bridge("camera", ["param.set"]).call(
        "vinc_param_set", {**WRITE, "name": "m.gain", "type": kind, "value": value}
    )
    assert reply.failed is not valid
    if valid:
        app.param.set.assert_called_once_with(
            "m.gain", kind, value, operation_id=WRITE["operationId"]
        )
    else:
        vinc.connect.assert_not_called()
