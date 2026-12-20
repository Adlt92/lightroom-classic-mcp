"""Bridge tests against a fake plugin (no Lightroom needed)."""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fake_plugin import NO_REPLY, FakePlugin

from lightroom_mcp_custom.bridge import (
    AsyncLightroomBridge,
    BridgeCommandError,
    BridgeConfig,
    BridgeConnectionError,
    BridgeOutcomeUnknownError,
)


def make_bridge(port_file, **overrides) -> AsyncLightroomBridge:
    options = {
        "port_file": port_file,
        "connect_timeout_s": 2,
        "command_timeout_s": 0.3,
        "busy_timeout_s": 2,
        "handshake_timeout_s": 0.2,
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
        with pytest.raises(BridgeOutcomeUnknownError, match="not sent again") as error:
            await bridge.send_command("metadata.rotate_left")
        assert plugin.commands == ["metadata.rotate_left"]
        assert f'request_id="{plugin.requests[0]["id"]}"' in str(error.value)
        await bridge.close()


async def test_read_without_reply_is_retried(tmp_path):
    replies = [NO_REPLY, {"running": True}]
    async with FakePlugin(tmp_path / "ports.json", lambda _: replies.pop(0)) as plugin:
        bridge = make_bridge(plugin.port_file)
        assert await bridge.send_command("system.status") == {"running": True}
        assert plugin.commands == ["system.status"] * 2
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
        names = ["catalog.info", "system.status", "system.list_commands"]
        results = await asyncio.gather(*(bridge.send_command(name) for name in names))
        assert [r["cmd"] for r in results] == names
        assert len(plugin._writers) == 1
        await bridge.close()


async def test_sends_the_session_token_and_accents_unescaped(tmp_path):
    plugin = FakePlugin(tmp_path / "ports.json", lambda r: r["params"])
    plugin.port_extra = {"token": "secret"}
    async with plugin:
        bridge = make_bridge(plugin.port_file)
        assert await bridge.send_command("catalog.search", {"text": "chœur 🎶"}) == {"text": "chœur 🎶"}
        assert plugin.requests[0]["token"] == "secret"
        await bridge.close()


async def test_a_new_token_is_read_again(tmp_path):
    """The plugin restarts with a new token whenever a client leaves."""
    plugin = FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1})
    plugin.port_extra = {"token": "first"}
    async with plugin:
        bridge = make_bridge(plugin.port_file)
        await bridge.send_command("system.status")
        plugin.port_extra["token"] = "second"
        plugin.port_file.write_text(
            json.dumps({**json.loads(plugin.port_file.read_text()), "token": "second"})
        )
        assert await bridge.send_command("metadata.rotate_left") == {"ok": 1}
        await bridge.close()


async def test_writes_carry_the_catalog_their_ids_come_from(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1}) as plugin:
        bridge = make_bridge(plugin.port_file)
        await bridge.send_command("catalog.get_selected_photos")
        plugin.catalog = "/catalogs/2025.lrcat"
        # Neither of these gives new IDs, so the write still expects 2026.
        await bridge.send_command("system.status")
        await bridge.send_command("develop.get_settings", {"local_ids": [1]})
        await bridge.send_command("metadata.set_rating", {"local_ids": [1], "rating": 1})
        assert plugin.requests[-1]["expected_catalog"] == "/catalogs/2026.lrcat"
        await bridge.send_command("catalog.search", {"text": "a"})
        await bridge.send_command("metadata.set_rating", {"local_ids": [1], "rating": 1})
        assert plugin.requests[-1]["expected_catalog"] == "/catalogs/2025.lrcat"
        await bridge.close()


async def test_silent_plugin_is_reported_as_busy(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {}) as plugin:
        plugin.silent = True
        bridge = make_bridge(plugin.port_file, busy_timeout_s=0.5)
        with pytest.raises(BridgeConnectionError, match="other Claude session"):
            await bridge.send_command("metadata.rotate_left")
        assert plugin.commands == []


async def test_waits_for_a_busy_plugin(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1}) as plugin:
        plugin.silent = True
        bridge = make_bridge(plugin.port_file)
        call = asyncio.create_task(bridge.send_command("system.status"))
        await asyncio.sleep(0.5)
        plugin.silent = False
        assert await call == {"ok": 1}
        await bridge.close()


async def test_idle_connection_is_released_then_reopened(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1}) as plugin:
        bridge = make_bridge(plugin.port_file, idle_release_s=0.1)
        await bridge.send_command("system.status")
        assert bridge.is_connected
        await asyncio.sleep(0.4)
        assert not bridge.is_connected
        assert await bridge.send_command("system.status") == {"ok": 1}
        await bridge.close()


async def test_read_only_mode_sends_no_write(tmp_path):
    async with FakePlugin(tmp_path / "ports.json", lambda _: {"ok": 1}) as plugin:
        bridge = make_bridge(plugin.port_file, read_only=True)
        assert await bridge.send_command("system.status") == {"ok": 1}
        with pytest.raises(BridgeCommandError, match="read-only"):
            await bridge.send_command("metadata.rotate_left")
        assert plugin.commands == ["system.status"]
        await bridge.close()
