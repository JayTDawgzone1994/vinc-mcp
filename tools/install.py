"""Install a checkout and its SDK-supplied Control client into a local virtual environment."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import tomllib
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def client_directory(sdk: Path) -> Path:
    client = sdk / "share" / "vinc" / "tools" / "vinc-pytools"
    required = [
        "pyproject.toml",
        "setup.py",
        "VERSION",
        "README.md",
        "LICENSE",
        "NOTICE",
        "vinc_pytools/__init__.py",
    ]
    if os.name == "nt":
        required.append("vinc_pytools/vinc_control_socket.dll")
    for name in required:
        if not (client / name).is_file():
            raise ValueError(f"Missing {client / name}. Pass the installed Open-VINC SDK prefix.")

    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version = (client / "VERSION").read_text(encoding="ascii").strip()
    pin = next(d for d in project["dependencies"] if d.startswith("vinc-pytools=="))
    if pin != f"vinc-pytools=={version}":
        raise ValueError(f"Expected {pin}, found SDK version {version}.")
    return client


def environment(directory: Path) -> Path:
    python = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    marker = directory / ".vinc-mcp-install"
    if directory.exists() or directory.is_symlink():
        if (
            directory.resolve() != directory
            or not marker.is_file()
            or not (directory / "pyvenv.cfg").is_file()
            or not python.is_file()
        ):
            raise ValueError(
                f"Existing {directory} is not managed by this installer. Move it first."
            )
    else:
        # Some distributions split the pip bootstrap from the base interpreter.
        # Check first so a missing package cannot leave a half-created .venv.
        if importlib.util.find_spec("ensurepip") is None:
            raise ValueError(
                "This Python lacks ensurepip. Use a Python with venv support "
                "(on Ubuntu, install the matching python3-venv package)."
            )
        venv.create(directory, with_pip=True)
        marker.touch()
    return python


def install(client: Path, python: Path) -> None:
    # pip builds local directories in place. Keep build metadata out of the
    # installed SDK and keep the MCP environment out of its own source package.
    with tempfile.TemporaryDirectory(prefix="vinc-build-") as temporary:
        incoming = Path(temporary) / "vinc-pytools"
        shutil.copytree(
            client,
            incoming,
            ignore=shutil.ignore_patterns("__pycache__", "build", "dist", "*.egg-info", ".venv"),
        )
        project = Path(temporary) / "vinc-mcp"
        shutil.copytree(
            ROOT / "src" / "vinc_mcp",
            project / "src" / "vinc_mcp",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        for filename in ("pyproject.toml", "README.md"):
            shutil.copyfile(ROOT / filename, project / filename)

        env = os.environ.copy()
        env.pop("VINC_CONTROL_TRANSPORT", None)
        env.pop("PYTHONPATH", None)
        pip = [str(python), "-I", "-m", "pip", "--disable-pip-version-check"]
        subprocess.run([*pip, "install", str(incoming), str(project)], check=True, env=env)
        subprocess.run([*pip, "check"], check=True, env=env)
        subprocess.run([str(python), "-I", "-m", "vinc_mcp", "--version"], check=True, env=env)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sdk", type=Path, required=True, help="Trusted Open-VINC SDK prefix.")
    args = parser.parse_args()
    try:
        client = client_directory(args.sdk.resolve())
        python = environment(ROOT / ".venv")
        install(client, python)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Installation failed. {error}\n")

    print("\nRead-only MCP configuration (TOML)")
    print("[mcp_servers.vinc]")
    print(f"command = {json.dumps(str(python), ensure_ascii=False)}")
    print('args = ["-I", "-m", "vinc_mcp"]')
    return 0


if __name__ == "__main__":
    sys.exit(main())
