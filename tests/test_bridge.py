"""Bridge tests against a fake plugin (no Lightroom needed)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fake_plugin import NO_REPLY, FakePlugin

from lightroom_mcp_custom.bridge import (
    AsyncLightroomBridge,
    BridgeConfig,
    BridgeConnectionError,
    BridgeOutcomeUnknownError,
)


def make_bridge(port_file, **overrides) -> AsyncLightroomBridge:
    options = {
        "port_file": port_file,
        "connect_timeout_s": 2,
        "command_timeout_s": 0.3,
        "reconnect_backoff_s": 0.01,
        **overrides,
    }
    return AsyncLightroomBridge(BridgeConfig(**options))


async def test_large_response_over_default_stream_limit(tmp_path):
    """Develop settings with many masks exceed asyncio's 64 KiB line limit."""
    big = "x" * 2_000_000
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"blob": big}) as plugin:
        bridge = make_bridge(plugin.port_file, command_timeout_s=5)
        assert (await bridge.send_command("develop.get_settings"))["blob"] == big
        await bridge.close()


async def test_old_port_file_still_connects(tmp_path):
    """Lightroom can stay open for days before a client connects."""
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"pong": True}) as plugin:
        payload = json.loads(plugin.port_file.read_text())
        plugin.port_file.write_text(json.dumps({**payload, "started_at": time.time() - 90_000}))
        bridge = make_bridge(plugin.port_file)
        assert await asyncio.wait_for(bridge.send_command("system.ping"), 1.5) == {"pong": True}
        await bridge.close()


@pytest.mark.parametrize("content", [None, "{half", '{"send_port": 1, "receive_port": 2}'])
async def test_unreachable_plugin_fails_within_the_deadline(tmp_path, content):
    port_file = tmp_path / "ports.json"
    if content is not None:
        port_file.write_text(content)
    bridge = make_bridge(port_file, connect_timeout_s=0.3, reconnect_attempts=0)
    with pytest.raises(BridgeConnectionError, match="Lightroom"):
        await asyncio.wait_for(bridge.send_command("system.ping"), 2)


async def test_write_without_reply_is_never_replayed(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: NO_REPLY) as plugin:
        bridge = make_bridge(plugin.port_file)
        with pytest.raises(BridgeOutcomeUnknownError, match="not sent again"):
            await bridge.send_command("metadata.rotate_left")
        assert plugin.commands == ["metadata.rotate_left"]
        await bridge.close()


async def test_read_without_reply_is_retried(tmp_path):
    replies = [NO_REPLY, {"pong": True}]
    async with FakePlugin(tmp_path / "ports.json", lambda _: replies.pop(0)) as plugin:
        bridge = make_bridge(plugin.port_file)
        assert await bridge.send_command("system.ping") == {"pong": True}
        assert plugin.commands == ["system.ping"] * 2
        await bridge.close()


async def test_reconnects_after_lightroom_drops_the_socket(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1}) as plugin:
        bridge = make_bridge(plugin.port_file)
        await bridge.send_command("system.ping")
        plugin.drop_clients()
        await asyncio.sleep(0.05)
        assert not bridge.is_connected
        # A write is fine here: nothing had been sent on the dead connection.
        await bridge.send_command("metadata.rotate_left")
        assert plugin.commands.count("metadata.rotate_left") == 1
        await bridge.close()


async def test_concurrent_commands_share_one_connection(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda r: {"cmd": r["command"]}) as plugin:
        bridge = make_bridge(plugin.port_file)
        names = ["system.ping", "system.status", "system.list_commands"]
        results = await asyncio.gather(*(bridge.send_command(name) for name in names))
        assert [r["cmd"] for r in results] == names
        assert len(plugin._writers) == 1
        await bridge.close()
