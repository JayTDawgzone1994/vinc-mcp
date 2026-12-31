"""Exercise the MCP client/server boundary without using any user's Control sockets."""

import asyncio
import json
import sys
import threading
from contextlib import asynccontextmanager
from datetime import timedelta
from unittest.mock import Mock

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from vinc_mcp import cli
from vinc_mcp.bridge import Bridge, Reply
from vinc_mcp.server import MAX_PARALLEL_CALLS, create_server


@asynccontextmanager
async def session(bridge):
    async with create_connected_server_and_client_session(
        create_server(bridge), read_timeout_seconds=timedelta(seconds=10)
    ) as client:
        yield client


def test_mcp_policy_schema_and_errors():
    async def run():
        async with session(Bridge("demo", ["module.command"])) as client:
            tools = {t.name: t for t in (await client.list_tools()).tools}
            assert len(tools) == 15
            assert "vinc_app_shutdown" not in tools
            command = tools["vinc_module_command"]
            assert not command.annotations.readOnlyHint
            assert command.annotations.destructiveHint and command.annotations.openWorldHint
            assert set(command.inputSchema["required"]) == {
                "app",
                "appInstanceId",
                "mid",
                "operationId",
                "args",
            }
            topics = tools["vinc_topic_list"]
            assert topics.annotations.readOnlyHint
            assert topics.inputSchema["additionalProperties"] is False
            assert "schema" in topics.inputSchema["properties"]
            prefix = topics.inputSchema["properties"]["prefix"]
            assert prefix["type"] == "string" and prefix["minLength"] == 1
            assert set(topics.inputSchema["not"]["required"]) == {"prefix", "search"}
            assert "prefix" not in tools["vinc_param_list"].inputSchema["properties"]
            assert "vinc_topic_describe" in topics.description
            conflict = await client.call_tool(
                "vinc_topic_list",
                {"app": "demo", "appInstanceId": "test", "search": "cam", "prefix": "cam/"},
            )
            assert (
                conflict.isError
                and conflict.structuredContent["error"]["reason"] == "invalid_params"
            )

            bad = await client.call_tool("vinc_module_command", {"args": "private value"})
            assert bad.isError and bad.structuredContent["error"]["reason"] == "invalid_params"
            assert json.loads(bad.content[0].text) == bad.structuredContent
            assert "private value" not in str(bad)
            denied = await client.call_tool("vinc_app_shutdown", {})
            assert (
                denied.isError and denied.structuredContent["error"]["reason"] == "tool_unavailable"
            )
            outside = await client.call_tool("vinc_discover", {"app": "other"})
            assert (
                outside.isError
                and outside.structuredContent["error"]["reason"] == "app_not_allowed"
            )

    asyncio.run(run())


def test_unexpected_error_does_not_echo_data_or_break_session(monkeypatch):
    bridge = Bridge()
    result = {"apps": [], "complete": True}
    monkeypatch.setattr(bridge, "call", Mock(side_effect=[RuntimeError("secret"), Reply(result)]))

    async def run():
        async with session(bridge) as client:
            failed = await client.call_tool("vinc_discover", {})
            assert (
                failed.isError and failed.structuredContent["error"]["reason"] == "internal_error"
            )
            assert "secret" not in str(failed)
            ok = await client.call_tool("vinc_discover", {})
            assert ok.structuredContent == result and not ok.isError

    asyncio.run(run())


def test_slow_control_requests_have_bounded_parallelism(monkeypatch):
    bridge = Bridge()
    release = threading.Event()
    started = threading.Semaphore(0)

    def block(name, arguments):
        started.release()
        assert release.wait(8)
        return Reply({"apps": [], "complete": True})

    worker = Mock(side_effect=block)
    monkeypatch.setattr(bridge, "call", worker)

    async def run():
        async with session(bridge) as client:
            calls = [
                asyncio.create_task(client.call_tool("vinc_discover", {}))
                for _ in range(MAX_PARALLEL_CALLS)
            ]
            try:
                for _ in calls:
                    assert await asyncio.to_thread(started.acquire, timeout=3)
                refused = await asyncio.wait_for(client.call_tool("vinc_discover", {}), timeout=3)
                assert refused.isError and refused.structuredContent["error"]["reason"] == "busy"
                assert worker.call_count == MAX_PARALLEL_CALLS
            finally:
                release.set()
            assert all(not response.isError for response in await asyncio.gather(*calls))
            assert not (await client.call_tool("vinc_discover", {})).isError

    asyncio.run(run())


def test_cli_check_without_running_app(tmp_path, monkeypatch, capsys):
    for name in ("HOME", "TMP", "TEMP", "TMPDIR"):
        monkeypatch.setenv(name, str(tmp_path))
    monkeypatch.setattr(sys, "argv", ["vinc-mcp", "--check"])
    assert cli.main() == 0
    assert json.loads(capsys.readouterr().out) == {"apps": [], "complete": True}
    monkeypatch.setattr(sys, "argv", ["vinc-mcp", "--app", "demo", "--check"])
    assert cli.main() == 1
    assert json.loads(capsys.readouterr().out)["error"]["reason"] == "app_unavailable"


def test_cli_refuses_global_writes(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["vinc-mcp", "--allow", "module.start"])
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "--allow requires" in output.err and not output.out
