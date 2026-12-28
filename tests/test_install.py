"""The installer should fail before installing into the wrong environment."""

import importlib.util
from pathlib import Path

import pytest

FILE = Path(__file__).resolve().parents[1] / "tools" / "install.py"
spec = importlib.util.spec_from_file_location("install", FILE)
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


def test_missing_sdk_and_mismatched_sdk(tmp_path):
    with pytest.raises(ValueError, match="installed Open-VINC SDK"):
        installer.client_directory(tmp_path)

    client = tmp_path / "share" / "vinc" / "tools" / "vinc-pytools"
    (client / "vinc_pytools").mkdir(parents=True)
    for name in (
        "setup.py",
        "pyproject.toml",
        "README.md",
        "LICENSE",
        "NOTICE",
        "vinc_pytools/__init__.py",
        "vinc_pytools/vinc_control_socket.dll",
    ):
        (client / name).touch()
    version = client / "VERSION"
    version.write_text("0.3.1\n", encoding="ascii")
    with pytest.raises(ValueError, match="found SDK version 0.3.1"):
        installer.client_directory(tmp_path)
    version.write_text("0.3.2\n", encoding="ascii")
    assert installer.client_directory(tmp_path) == client


def test_protects_unmanaged_environment(tmp_path):
    env = tmp_path / ".venv"
    env.mkdir()
    data = env / "user-file.txt"
    data.write_bytes(b"preserve")
    with pytest.raises(ValueError, match="not managed"):
        installer.environment(env)
    assert list(env.iterdir()) == [data] and data.read_bytes() == b"preserve"


def test_missing_ensurepip_leaves_no_partial_environment(tmp_path, monkeypatch):
    destination = tmp_path / ".venv"
    monkeypatch.setattr(installer.importlib.util, "find_spec", lambda name: None)
    with pytest.raises(ValueError, match="ensurepip"):
        installer.environment(destination)
    assert not destination.exists()


def test_builds_from_disposable_copies(tmp_path, monkeypatch):
    client = tmp_path / "sdk-client"
    client.mkdir()
    (client / "VERSION").write_bytes(b"0.3.2")
    build_paths = []
    monkeypatch.setenv("VINC_CONTROL_TRANSPORT", "unexpected.dll")
    monkeypatch.setenv("PYTHONPATH", "other-site-packages")

    def run(command, *, check, env):
        assert check and "VINC_CONTROL_TRANSPORT" not in env and "PYTHONPATH" not in env
        if "install" in command:
            incoming, project = map(Path, command[-2:])
            assert incoming != client and (incoming / "VERSION").read_bytes() == b"0.3.2"
            assert project != installer.ROOT and (project / "src/vinc_mcp/cli.py").is_file()
            assert {p.name for p in project.iterdir()} == {"README.md", "pyproject.toml", "src"}
            build_paths.extend([incoming, project])

    monkeypatch.setattr(installer.subprocess, "run", run)
    installer.install(client, tmp_path / "python")
    assert len(build_paths) == 2 and all(not path.exists() for path in build_paths)
