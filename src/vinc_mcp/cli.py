"""Launch one stdio server. Configuration is fixed by its parent process."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import version

import anyio

from .bridge import Bridge
from .catalog import WRITES


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="vinc-mcp",
        description="Connect MCP to local Open-VINC Apps. Read-only unless explicitly enabled.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('vinc-mcp')}")
    parser.add_argument("--app", help="Restrict all calls and discovery to this App name.")
    parser.add_argument(
        "--allow",
        nargs="+",
        action="extend",
        choices=sorted(WRITES),
        default=[],
        help="Expose only these writes for --app. Use only with trusted clients.",
    )
    parser.add_argument(
        "--check", action="store_true", help="Print a read-only discovery result as JSON and exit."
    )
    options = parser.parse_args()
    try:
        bridge = Bridge(options.app, options.allow)
    except ValueError as error:
        parser.error(str(error))

    if options.check:
        reply = bridge.call("vinc_discover", {})
        print(json.dumps(reply.payload, ensure_ascii=True, indent=2))
        return 1 if reply.failed or not reply.payload["complete"] else 0

    from .server import serve

    try:
        anyio.run(serve, bridge)
    except KeyboardInterrupt:
        return 130
    except Exception as error:
        print(f"vinc-mcp stopped ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0
