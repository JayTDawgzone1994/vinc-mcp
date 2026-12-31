"""Opt in with VINC_TEST_EXE pointing at the deployed Open-VINC example.

Use a trusted, unmodified example built without a custom startup script.
Only a temporary copy runs. All observations and actions go through MCP.
"""

import asyncio
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager, contextmanager
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

APP = "open-vinc"
TOPIC = "mcp/frames"
MODULE = "mcpCamera"
WRITES = (
    "module.start",
    "module.stop",
    "module.command",
    "param.set",
    "param.save",
    "app.shutdown",
)
STOP_SECONDS = 20


def _copy_example(source: Path, root: Path) -> Path:
    """Exclude existing extensions, scripts outside the manifest, and user data."""
    source = source.resolve(strict=True)
    assert source.name == ("Vinc.exe" if os.name == "nt" else "Vinc")
    manifest = source.parent / ".vinc-owned-files"
    owner = source.parent / ".vinc-app-owner"
    snapshot = json.loads(manifest.read_bytes())
    assert snapshot["version"] == 2 and source.name in snapshot["files"]
    assert snapshot["owner"] == owner.read_text(encoding="utf-8") == "VINC-APP-2|Vinc|open-vinc\n"
    assert not (source.parent / ".vinc-app-pending").exists()

    app = root / "example"
    app.mkdir()
    shutil.copyfile(owner, app / owner.name)
    shutil.copyfile(manifest, app / manifest.name)
    for name, record in snapshot["files"].items():
        path = Path(name)
        assert path.parts and not path.anchor and ".." not in path.parts
        assert path.as_posix() == name and (name == source.name or path.parts[0] == "runtime")
        original = (source.parent / path).resolve(strict=True)
        assert original.is_relative_to(source.parent)
        dest = app / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original, dest)
        with dest.open("rb") as stream:
            assert hashlib.file_digest(stream, "sha256").hexdigest() == record["sha256"], name

    data = app / "vinc_data" / APP
    data.mkdir(parents=True)
    (data / "params.toml").write_text(
        "format = 1\n[params.'ui.port']\ndefault = 31411\ntype = 'uint16'\nvalue = 0\n",
        encoding="utf-8",
    )
    return app / source.name


def _cleanup(child):
    # This path is only for test failures. Successful shutdown is checked via the
    # process handle, independently of the best-effort shutdown acknowledgement.
    try:
        if child.poll() is None:
            child.stdin.write(b"exit\n")
            child.stdin.flush()
            child.wait(timeout=STOP_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        if child.poll() is None:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(child.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=STOP_SECONDS,
                )
            else:
                os.killpg(child.pid, signal.SIGKILL)
            child.wait(timeout=STOP_SECONDS)
    finally:
        child.stdin.close()


@contextmanager
def _running(exe, env):
    with (exe.parent / "live.log").open("w+b") as output:
        child = subprocess.Popen(
            [str(exe), "--control", "--shell-port", "0"],
            cwd=exe.parent,
            stdin=subprocess.PIPE,
            stdout=output,
            stderr=subprocess.STDOUT,
            env={**os.environ, **env},
            start_new_session=os.name != "nt",
        )
        try:
            try:
                yield child
            finally:
                _cleanup(child)
        except BaseException:
            output.seek(max(0, output.tell() - 8192))
            print(output.read().decode("utf-8", errors="replace"), file=sys.stderr)
            raise


@asynccontextmanager
async def _server(env, *, writable=False):
    args = ["-m", "vinc_mcp"]
    if writable:
        args.extend(["--app", APP, "--allow", *WRITES])
    params = StdioServerParameters(command=sys.executable, args=args, env=env)
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(
            reader, writer, read_timeout_seconds=timedelta(seconds=30)
        ) as session:
            await session.initialize()
            yield session


async def _read(session, target, tool, **params):
    reply = await session.call_tool(tool, {**target, **params})
    assert not reply.isError and reply.structuredContent, reply
    return reply.structuredContent["result"]


async def _identify(session, child):
    async with asyncio.timeout(30):
        while True:
            assert child.poll() is None, f"Vinc exited with code {child.returncode}"
            reply = await session.call_tool("vinc_discover", {})
            payload = reply.structuredContent
            assert payload, reply
            if reply.isError:
                assert payload["error"]["reason"] == "app_unavailable", reply
            elif payload["apps"]:
                (app,) = payload["apps"]
                assert app["app"] == APP and "module.health" in app["methods"]
                target = {"app": APP, "appInstanceId": app["appInstanceId"]}
                info = await _read(session, target, "vinc_app_info")
                # Never permit a write before confirming this specific child.
                assert info["pid"] == str(child.pid)
                if info["state"] == "running":
                    assert info["startupScript"]["state"] == "none"
                    return target
            await asyncio.sleep(0.05)


async def _write(session, target, tool, **params):
    operation = {"operationId": str(uuid4())}
    accepted = await _read(session, target, tool, **operation, **params)
    assert accepted["operationId"] == operation["operationId"]
    # Completion is a separate query. Never replay the command on a timeout.
    done = await _read(session, target, "vinc_operation_get", **operation, waitSeconds=15)
    assert done["operationId"] == operation["operationId"] and done["state"] == "succeeded", done
    return done


async def _shutdown(session, target, child):
    params = {**target, "operationId": str(uuid4())}
    reply = await session.call_tool("vinc_app_shutdown", params)
    if reply.isError:
        assert reply.structuredContent["error"]["reason"] == "unconfirmed", reply
    else:
        assert reply.structuredContent["result"]["state"] in ("accepted", "running", "succeeded")
    assert await asyncio.to_thread(child.wait, timeout=STOP_SECONDS) == 0


async def _exercise(session, target):
    async def read(tool, **params):
        return await _read(session, target, tool, **params)

    async def write(tool, **params):
        return await _write(session, target, tool, **params)

    types = await read("vinc_module_types")
    options = {"type": "userExampleModule", "args": ["--name", MODULE, "--topic", TOPIC]}
    assert any(t["name"] == options["type"] and t["startable"] for t in types["types"])
    mid = (await write("vinc_module_start", **options))["mid"]
    modules = await read("vinc_module_list", mid=mid)
    (camera,) = modules["modules"]
    assert camera["name"] == MODULE and camera["ready"]
    catalog = await read("vinc_module_describe", mid=mid)
    assert ["push"] in [row["path"] for row in catalog["commands"]]
    report = await read("vinc_module_health", mid=mid)
    assert report["current"] and report["health"] == "healthy"
    assert report["reason"] == "waiting_for_source"

    gain = f"{MODULE}.gain"
    page = await read("vinc_param_list", search=gain)
    assert any(row["name"] == gain for row in page["params"])
    await write("vinc_param_set", name=gain, type="double", value=2.5)
    assert (await read("vinc_param_get", name=gain))["value"] == 2.5
    assert (await read("vinc_param_status"))["persistenceEnabled"]
    await write("vinc_param_save")

    page = await read("vinc_topic_list", search=TOPIC)
    assert page["topics"][0]["publisherCount"] == 1
    before = await read("vinc_topic_describe", topic=TOPIC)
    assert before["publishers"][0]["mid"] == mid and len(before["subscribers"]) == 2
    discovery = await session.call_tool("vinc_discover", {"app": APP})
    assert not discovery.isError
    (app,) = discovery.structuredContent["apps"]
    assert app["appInstanceId"] == target["appInstanceId"]
    if app["features"].get("topicPrefix") is True:
        assert await read("vinc_topic_list", prefix="mcp/", schema=before["schema"]) == page
        assert await read("vinc_topic_list", prefix="frames") == {"topics": [], "next": None}
        assert await read("vinc_topic_list", search="frames") == page
    else:
        reply = await session.call_tool("vinc_topic_list", {**target, "prefix": "mcp/"})
        assert reply.isError and reply.structuredContent["error"]["reason"] == "unsupported_feature"
    stats = await read("vinc_topic_stats", topic=TOPIC)
    assert int(stats["publishers"][0]["published"]) == 0
    sample = await read("vinc_topic_activity", topic=TOPIC, sampleMs=100)
    (publisher,) = sample["publishers"]
    assert publisher["state"] == "quiet" and publisher["publishedDelta"] == "0"
    assert await read("vinc_topic_describe", topic=TOPIC) == before

    status = await write("vinc_module_command", mid=mid, args=["status"])
    assert status["data"]["stream"]["topic"] == TOPIC
    await write("vinc_module_command", mid=mid, args=["push", "42"])
    async with asyncio.timeout(10):
        while True:
            health = await read("vinc_module_health", mid=mid)
            if health["reason"] == "source_received":
                break
            await asyncio.sleep(0.05)
    assert health["current"] and health["health"] == "healthy"
    stats = await read("vinc_topic_stats", topic=TOPIC)
    assert int(stats["publishers"][0]["published"]) == 1
    assert int(stats["readerTotals"]["lostMessages"]) == 0

    stopped = await write("vinc_module_stop", mid=mid)
    assert stopped["exit"]["mid"] == mid
    replacement = (await write("vinc_module_start", **options))["mid"]
    assert replacement != mid
    history = await read("vinc_module_health", mid=mid)
    assert history["mid"] == mid and history["state"] == "stopped" and not history["current"]
    assert not history["ready"] and history["reason"] == "source_received"

    # A fresh command cannot reach a retired MID. A fresh stop can still
    # succeed, but only by reporting that exact MID's recorded exit.
    stale = await session.call_tool(
        "vinc_module_command",
        {**target, "operationId": str(uuid4()), "mid": mid, "args": ["push", "9"]},
    )
    assert stale.isError and stale.structuredContent["error"]["reason"] in (
        "not_ready",
        "module_not_found",
    ), stale
    retired = await write("vinc_module_stop", mid=mid)
    assert retired["mid"] == mid and retired["exit"] == stopped["exit"]

    current = await read("vinc_module_health", mid=replacement)
    assert current["mid"] == replacement and current["state"] == "running"
    assert current["ready"] and current["current"] and current["health"] == "healthy"
    assert current["reason"] == "waiting_for_source"
    stats = await read("vinc_topic_stats", topic=TOPIC)
    assert int(stats["publishers"][0]["published"]) == 0
    await write("vinc_module_stop", mid=replacement)


async def _run(exe, env):
    with _running(exe, env) as child:
        async with _server(env) as reader:
            tools = {tool.name for tool in (await reader.list_tools()).tools}
            assert not tools.intersection("vinc_" + method.replace(".", "_") for method in WRITES)
            original = await _identify(reader, child)

            # A client can bypass tool discovery. A forbidden write must not
            # be admitted to Control even with a valid target and arguments.
            request = {**original, "operationId": str(uuid4())}
            denied = await reader.call_tool("vinc_param_save", request)
            assert denied.isError, denied
            assert denied.structuredContent["error"]["reason"] == "tool_unavailable", denied
            unknown = await reader.call_tool("vinc_operation_get", request)
            assert unknown.isError, unknown
            assert unknown.structuredContent["error"]["reason"] == "operation_unknown", unknown
        async with _server(env, writable=True) as operator:
            assert await _identify(operator, child) == original
            await _exercise(operator, original)
            await _shutdown(operator, original, child)

    with _running(exe, env) as child:
        async with _server(env, writable=True) as operator:
            current = await _identify(operator, child)
            assert current != original
            stale = await operator.call_tool(
                "vinc_param_set",
                {
                    **original,
                    "operationId": str(uuid4()),
                    "name": f"{MODULE}.gain",
                    "type": "double",
                    "value": 1.0,
                },
            )
            assert (
                stale.isError
                and stale.structuredContent["error"]["reason"] == "app_instance_changed"
            ), stale
            saved = await _read(operator, current, "vinc_param_get", name=f"{MODULE}.gain")
            assert saved["value"] == 2.5
            await _shutdown(operator, current, child)


@pytest.mark.skipif(
    not os.getenv("VINC_TEST_EXE"), reason="set VINC_TEST_EXE to a deployed Vinc example"
)
def test_live_control():
    # A short path is necessary for AF_UNIX, especially on macOS.
    with tempfile.TemporaryDirectory(prefix="vm-", dir=None if os.name == "nt" else "/tmp") as tmp:
        root = Path(tmp).resolve()
        exe = _copy_example(Path(os.environ["VINC_TEST_EXE"]), root)
        env = {key: str(root) for key in ("HOME", "TMP", "TEMP", "TMPDIR")}
        for key in ("PYTHONPATH", "VINC_CONTROL_TRANSPORT", "PYTHONDONTWRITEBYTECODE"):
            if key in os.environ:
                env[key] = os.environ[key]
        asyncio.run(_run(exe, env))
