"""Installing the plugin, and a first conversation with the server over stdio."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from conftest import either
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from lightroom_mcp_custom import installer
from lightroom_mcp_custom.runtime import TOOLSETS

ROOT = Path(__file__).parents[1]


def read(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def by_shell() -> bool:
    done = subprocess.run(
        ["bash", str(ROOT / "scripts/install_plugin.sh")], capture_output=True, text=True, check=True
    )
    return "already up to date" not in done.stdout


no_shell = pytest.mark.skipif(sys.platform == "win32", reason="shell script")


@pytest.mark.parametrize("install", [installer.install, pytest.param(by_shell, marks=no_shell)])
def test_the_plugin_is_only_copied_when_it_changed(
    install: Callable[[], bool], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIGHTROOM_ROOT", str(tmp_path))
    plugin = tmp_path / "Modules" / installer.NAME
    other = tmp_path / "Modules" / "Other.lrplugin"
    other.mkdir(parents=True)
    old = tmp_path / "Plugins" / installer.NAME
    old.mkdir(parents=True)
    assert install() and (plugin / "Info.lua").exists()
    assert other.exists() and not old.exists()
    assert not install()
    (plugin / "Config.lua").write_text("changed")
    (plugin / "Gone.lua").write_text("from an older version")
    assert install()
    assert not (plugin / "Gone.lua").exists()
    assert (plugin / "Config.lua").read_bytes() == (installer.SOURCE / "Config.lua").read_bytes()


async def test_the_server_answers_over_stdio(tmp_path: Path) -> None:
    server = StdioServerParameters(
        command=sys.executable,
        args=["-m", "lightroom_mcp_custom.server"],
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT / "src"),
            "LIGHTROOM_ROOT": str(tmp_path),
            "LIGHTROOM_INSTALL_PLUGIN": "1",
            # Away from a Lightroom that may be open on this computer.
            "LIGHTROOM_MCP_PORT_FILE": str(tmp_path / "no ports.json"),
        },
    )
    async with stdio_client(server) as (incoming, outgoing):
        async with ClientSession(incoming, outgoing) as session:
            await session.initialize()
            names = {tool.name for tool in (await session.list_tools()).tools}
            assert {"get_photo_previews", "start_job", "create_mask"} <= names
            reply = await session.call_tool("set_rating", {"rating": 9})
            assert either(reply, "isError")
    assert (tmp_path / "Modules" / installer.NAME / "Info.lua").exists()


def test_the_bundle_matches_the_server() -> None:
    manifest = json.loads(read("mcpb/manifest.json"))
    described = manifest["user_config"]["toolsets"]["description"]
    assert all(name in described for name in TOOLSETS)
    assert f"{manifest['server']['mcp_config']['args'][-1]} = " in read("pyproject.toml")
    used = set(re.findall(r"user_config\.(\w+)", json.dumps(manifest["server"])))
    assert used == set(manifest["user_config"])


def test_one_version_everywhere() -> None:
    found = re.search(r'^version = "(.*)"', read("pyproject.toml"), re.M)
    assert found
    version = found[1]
    plugin = f"plugin/{installer.NAME}"
    assert f'VERSION = "{version}"' in read(f"{plugin}/Config.lua")
    numbers = re.findall(r"(?:major|minor|revision) = (\d+)", read(f"{plugin}/Info.lua"))
    assert ".".join(numbers[:3]) == version
    assert f"version {version}" in read("README.md")
