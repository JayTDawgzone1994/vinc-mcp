"""One short-lived Control connection per call, with no global 'current App'."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

import vinc_pytools as vinc
from pydantic import ValidationError

from . import inputs as arg
from .catalog import TOOLS, WRITES

MAX_DISCOVERY = 32
DISCOVERY_SECONDS = 5
CONTROL_SECONDS = 5


@dataclass(frozen=True)
class Reply:
    payload: dict
    failed: bool = False


def failure(reason: str, message: str, **context) -> Reply:
    return Reply({**context, "error": {"reason": reason, "message": message}}, failed=True)


def _control_failure(error: vinc.ControlError, context: dict) -> Reply:
    if isinstance(error, vinc.Unconfirmed):
        # Preserve the IDs even when the original reply was lost during a disconnect.
        detail = {"reason": error.reason, "message": "Check the original operation. Do not replay."}
        if isinstance(error.__cause__, vinc.RequestError):
            detail["requestError"] = error.__cause__.error
        elif isinstance(error.__cause__, vinc.ControlError):
            detail["cause"] = error.__cause__.reason
        return Reply(
            {
                **context,
                "appInstanceId": error.app_instance_id,
                "operationId": error.operation_id,
                "error": detail,
            },
            failed=True,
        )

    if isinstance(error, vinc.RequestError):
        detail = {**error.error, "reason": error.reason, "retryable": error.retryable}
        return Reply({**context, "error": detail}, failed=True)
    return failure(error.reason, str(error), **context)


def _operation_reply(snapshot: vinc.Operation, context: dict, method: str) -> Reply:
    payload = {**context, "result": snapshot.result}
    if snapshot.state in ("accepted", "running"):
        payload["nextAction"] = "Poll vinc_operation_get with the same IDs. Do not resend."
    if snapshot.state == "outcome_unknown":
        payload["nextAction"] = "Inspect actual App state. Do not replay this operation."
    if snapshot.result.get("method", method) == "app.shutdown":
        payload["nextAction"] = "The launcher must verify process exit."
    return Reply(payload, failed=snapshot.state in ("failed", "outcome_unknown"))


class Bridge:
    def __init__(self, app: str | None = None, allow: Iterable[str] = ()):
        self._app = app
        self._allow = frozenset(allow)
        if app is not None and not re.fullmatch(arg.APP_PATTERN, app):
            raise ValueError("--app expects 1–48 lowercase letters, digits, underscores or hyphens")
        if self._allow and not app:
            raise ValueError("--allow requires one explicit --app")
        if not self._allow <= WRITES:
            raise ValueError("Unrecognized Control write permission")

        # One allowlist controls both publication and dispatch, including calls made
        # without a preceding tools/list. An unknown tool can never reach Control.
        self._tools = {t.tool_name: t for t in TOOLS if not t.writes or t.method in self._allow}

    @property
    def tools(self):
        return tuple(self._tools.values())

    def _summary(self, info: dict) -> dict:
        return {
            "app": info["name"],
            "appInstanceId": info["appInstanceId"],
            "apiVersion": info["apiVersion"],
            "methods": info["methods"],
            "features": info.get("features", {}),
            "enabledWrites": sorted(self._allow.intersection(info["methods"])),
        }

    def _discover(self, name: str | None) -> Reply:
        selected = self._app or name
        if selected:
            # Scope at the socket boundary. Never probe other Apps just to filter results.
            with vinc.connect(selected, timeout=CONTROL_SECONDS) as app:
                return Reply({"apps": [self._summary(app.discovery)], "complete": True})

        rows = []
        try:
            for info in vinc.discover(timeout=1, total_timeout=DISCOVERY_SECONDS):
                if len(rows) == MAX_DISCOVERY:
                    return Reply({"apps": rows, "complete": False, "limit": MAX_DISCOVERY})
                rows.append(self._summary(info))
        except vinc.ControlError as error:
            return _control_failure(error, {"apps": rows, "complete": False})
        return Reply({"apps": rows, "complete": True})

    def call(self, name: str, arguments: dict) -> Reply:
        tool = self._tools.get(name)
        if tool is None:
            return failure("tool_unavailable", "No such tool in this server's policy.")

        try:
            params = tool.arguments.model_validate(arguments)
        except ValidationError as error:
            # Validation errors may contain the entire requested Param or command.
            fields = [list(e["loc"]) for e in error.errors(include_input=False)[:8]]
            return failure(
                "invalid_params", "Check the tool schema and field types.", fields=fields
            )

        if self._app and params.app is not None and params.app != self._app:
            return failure("app_not_allowed", "This server is restricted to another App.")

        context = {}
        try:
            if isinstance(params, arg.Discover):
                return self._discover(params.app)
            assert isinstance(params, arg.Target) and tool.run is not None
            context = {"app": params.app, "appInstanceId": params.app_instance_id}
            if isinstance(params, (arg.Write, arg.Operation)):
                context["operationId"] = params.operation_id
            with vinc.connect(
                params.app, app_instance_id=params.app_instance_id, timeout=CONTROL_SECONDS
            ) as app:
                if app.app_instance_id != params.app_instance_id:
                    return failure("app_instance_changed", "Discover the new App first.", **context)
                if tool.method not in app.methods:
                    return failure(
                        "unsupported_method", f"App does not provide {tool.method}.", **context
                    )
                result = tool.run(app, params)
                if isinstance(result, vinc.Operation):
                    return _operation_reply(result, context, tool.method)
                return Reply({**context, "result": result})
        except vinc.ControlError as error:
            return _control_failure(error, context)
        except (ValueError, TypeError):
            return failure(
                "invalid_params", "Check the Control argument types and sizes.", **context
            )
