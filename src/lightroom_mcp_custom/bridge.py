from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import sys
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LOGGER = logging.getLogger(__name__)

# Max bytes per newline-delimited message. asyncio's default (64 KiB) is too small
# for develop settings of photos with many masks/retouch spots, and for previews.
STREAM_LIMIT = 16 * 1024 * 1024

# Commands that only read. They are the only ones that may be sent a second time
# when the reply is lost: replaying a write could rotate or copy a photo twice.
READ_COMMANDS = frozenset(
    {
        "system.ping",
        "system.status",
        "system.list_commands",
        "system.can_undo",
        "catalog.get_selected_photos",
        "catalog.get_active_photo",
        "catalog.find_photo_by_path",
        "catalog.list_collections",
        "catalog.get_previews",
        "catalog.info",
        "catalog.search",
        "catalog.list_folders",
        "catalog.get_folder_photos",
        "catalog.get_collection_photos",
        "catalog.photo_rows",
        "catalog.list_metadata_presets",
        "develop.get_settings",
        "develop.get_many",
        "develop.get_param_range",
        "develop.list_params",
        "develop.list_param_ranges",
        "develop.list_snapshots",
        "develop.list_lr_presets",
        "develop.get_lr_preset",
        "develop.read_look",
        "masks.list",
        "masks.get_local_settings",
        "masks.list_local_params",
        "metadata.get_fields",
        "metadata.list_keywords",
        "metadata.get_keyword",
        "metadata.get_notes",
        "publish.list",
        "tether.status",
        "system.write_result",
        "ai.list_spots",
    }
)

# Replies that give the caller photo or collection IDs. The catalog they come
# from is sent back with every write, and the plugin refuses the write when
# another catalog is open by then.
ID_SOURCES = frozenset(
    {
        "catalog.get_selected_photos",
        "catalog.get_active_photo",
        "catalog.find_photo_by_path",
        "catalog.list_collections",
        "catalog.search",
        "catalog.get_folder_photos",
        "catalog.get_collection_photos",
        "catalog.photo_rows",
        "publish.list",
    }
)

# The catalog that work started earlier belongs to. Without it, reading photos of another
# catalog in the meantime would make the IDs of that work look valid there.
PINNED_CATALOG: ContextVar[str | None] = ContextVar("pinned_catalog", default=None)

PORT_FILE_NAME = "lightroom_mcp_custom_ports.json"
# Where plugin 0.4.0 wrote its ports.
LEGACY_PORT_FILE = Path("/tmp") / PORT_FILE_NAME


def default_port_file() -> Path:
    """Return the file where the plugin publishes its ports and session token."""
    override = os.getenv("LIGHTROOM_MCP_PORT_FILE")
    if override:
        return Path(override).expanduser()
    if sys.platform == "win32":
        folder = Path.home() / "AppData" / "Roaming" / "Adobe" / "Lightroom"
    else:
        folder = Path.home() / "Library" / "Application Support" / "Adobe" / "Lightroom"
    return folder / PORT_FILE_NAME


class BridgeError(RuntimeError):
    """Base bridge failure."""


class BridgeConnectionError(BridgeError):
    """Raised when bridge cannot connect to Lightroom plugin sockets."""


class BridgeCommandError(BridgeError):
    """Raised when Lightroom reports that a command failed."""


class BridgeOutcomeUnknownError(BridgeError):
    """Raised when a write was sent but its reply never came back."""


class _NotExecutedError(BridgeError):
    """The plugin refused the request before doing anything."""


class _ReplyLostError(BridgeError):
    """The command was sent, but the reply timed out or the socket closed."""

    request_id: str | None = None


@dataclass
class BridgeConfig:
    host: str = "127.0.0.1"
    port_file: Path = field(default_factory=default_port_file)
    connect_timeout_s: float = 10.0
    # The plugin serves one client at a time. Wait longer than idle_release_s
    # when it accepts the connection but does not answer.
    busy_timeout_s: float = 25.0
    handshake_timeout_s: float = 3.0
    # Let go of the plugin when idle, so another session can use Lightroom.
    idle_release_s: float = 15.0
    # Refuse every command that is not in READ_COMMANDS.
    read_only: bool = False
    command_timeout_s: float = 30.0
    reconnect_attempts: int = 1
    reconnect_backoff_s: float = 0.5


@dataclass(eq=False)
class _Connection:
    """One pair of plugin sockets, with the requests waiting on it.

    Keeping this state together means a late failure on an old connection can
    never tear down the one that replaced it.
    """

    rx_reader: asyncio.StreamReader
    rx_writer: asyncio.StreamWriter
    tx_reader: asyncio.StreamReader
    tx_writer: asyncio.StreamWriter
    token: str | None = None
    pending: dict[str, asyncio.Future[dict[str, Any]]] = field(default_factory=dict)
    last_used: float = field(default_factory=time.monotonic)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    closed: bool = False


async def _close_writer(writer: asyncio.StreamWriter) -> None:
    # Abort first so Lightroom sees a hard close and drops stale sender sockets.
    with contextlib.suppress(Exception):
        writer.transport.abort()
    writer.close()
    with contextlib.suppress(Exception):
        await writer.wait_closed()


class AsyncLightroomBridge:
    def __init__(self, config: BridgeConfig | None = None) -> None:
        self.config = config or BridgeConfig()
        self._lock = asyncio.Lock()
        self._conn: _Connection | None = None
        self._catalog: str | None = None

    @property
    def is_connected(self) -> bool:
        return self._conn is not None and not self._conn.closed

    @property
    def catalog(self) -> str | None:
        """The catalog that the IDs given to the caller come from."""
        return self._catalog

    async def connect(self) -> None:
        await self._ensure_connection()

    async def close(self) -> None:
        async with self._lock:
            if self._conn is not None:
                await self._drop(self._conn, "Bridge was closed")

    async def send_command(
        self,
        command: str,
        params: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        if not command:
            raise ValueError("command must be non-empty")
        if self.config.read_only and command not in READ_COMMANDS:
            raise BridgeCommandError(
                f"{command} was not sent: this server runs in read-only mode "
                "(LIGHTROOM_MCP_READ_ONLY=1)."
            )

        attempts = max(1, int(self.config.reconnect_attempts) + 1)
        last_error: BridgeError | None = None
        for attempt in range(attempts):
            if attempt:
                await asyncio.sleep(self.config.reconnect_backoff_s * attempt)
            try:
                return await self._send_command_once(command, params, timeout_s)
            except _NotExecutedError as exc:
                # Nothing was done, so trying again is safe for any command.
                last_error = exc
            except _ReplyLostError as exc:
                if command not in READ_COMMANDS:
                    raise BridgeOutcomeUnknownError(
                        f"{command}: no reply from Lightroom ({exc}). The change may or may not "
                        "have been applied, so it was not sent again. get_write_result with "
                        f'request_id="{exc.request_id}" says how it ended, once Lightroom has '
                        "finished. Check Lightroom for an open dialog."
                    ) from exc
                last_error = exc

        raise BridgeConnectionError(f"{command} failed after {attempts} attempt(s): {last_error}")

    async def _send_command_once(
        self,
        command: str,
        params: dict[str, Any] | None,
        timeout_s: float | None,
    ) -> dict[str, Any]:
        conn = await self._ensure_connection()
        return await self._request(conn, command, params, timeout_s)

    async def _request(
        self,
        conn: _Connection,
        command: str,
        params: dict[str, Any] | None = None,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        request_id = str(uuid.uuid4())
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        conn.pending[request_id] = future
        payload: dict[str, Any] = {"id": request_id, "command": command, "params": params or {}}
        if conn.token is not None:
            payload["token"] = conn.token
        if expected := PINNED_CATALOG.get() or self._catalog:
            payload["expected_catalog"] = expected
        message = json.dumps(payload, separators=(",", ":"), ensure_ascii=False) + "\n"
        timeout = timeout_s if timeout_s is not None else self.config.command_timeout_s

        try:
            try:
                conn.tx_writer.write(message.encode("utf-8"))
                await conn.tx_writer.drain()
                response = await asyncio.wait_for(future, timeout=timeout)
            except asyncio.TimeoutError as exc:
                # The plugin may hold a stale sender socket: reconnect next time.
                await self._drop(conn, f"{command} timed out")
                raise _ReplyLostError(f"no answer after {timeout:g}s") from exc
            except OSError as exc:
                await self._drop(conn, str(exc))
                raise _ReplyLostError(str(exc)) from exc
        except _ReplyLostError as exc:
            exc.request_id = request_id
            raise
        finally:
            conn.pending.pop(request_id, None)
            conn.last_used = time.monotonic()

        if not response.get("success", False):
            err = response.get("error") or {}
            code = err.get("code", "UNKNOWN")
            detail = err.get("message", "unknown Lightroom error")
            if code == "UNAUTHORIZED":
                # The plugin restarted and has a new token in its port file.
                await self._drop(conn, "session token refused")
                raise _NotExecutedError(detail)
            raise BridgeCommandError(f"{command} failed ({code}): {detail}")

        # A reply to a read by ID must not move the expected catalog: those IDs
        # may come from the catalog that was open before.
        if command in ID_SOURCES or self._catalog is None:
            self._catalog = response.get("catalog") or self._catalog
        return response.get("result", {})

    async def _ensure_connection(self) -> _Connection:
        async with self._lock:
            if self._conn is not None and not self._conn.closed:
                return self._conn

            started = time.monotonic()
            problem: Exception | None = None
            answered_nothing = False
            while True:
                ports = self._read_ports()
                if ports is not None:
                    conn: _Connection | None = None
                    try:
                        conn = await self._open(*ports)
                        # The system accepts a second client even while the plugin
                        # serves another one, so only a reply proves the link.
                        await self._request(
                            conn, "system.ping", timeout_s=self.config.handshake_timeout_s
                        )
                        self._conn = conn
                        conn.tasks.append(asyncio.create_task(self._release_when_idle(conn)))
                        return conn
                    except OSError as exc:
                        # Left over from a closed Lightroom, or the plugin is
                        # restarting and about to write new ports.
                        problem, answered_nothing = exc, False
                    except (_ReplyLostError, _NotExecutedError, BridgeCommandError) as exc:
                        problem, answered_nothing = exc, True
                    finally:
                        if conn is not None and self._conn is not conn:
                            await self._drop(conn, "handshake failed")
                limit = (
                    self.config.busy_timeout_s
                    if answered_nothing
                    else self.config.connect_timeout_s
                )
                if time.monotonic() - started >= limit:
                    break
                await asyncio.sleep(0.25)

            raise BridgeConnectionError(self._explain(problem, answered_nothing))

    def _explain(self, problem: Exception | None, answered_nothing: bool) -> str:
        if answered_nothing:
            return (
                "Lightroom accepts the connection but does not answer. Close any dialog open in "
                "Lightroom, and check that no other Claude session is using it. "
                f"({problem})"
            )
        if problem is not None:
            return (
                "Cannot reach the Lightroom plugin. Lightroom Classic is probably closed, or "
                "showing a dialog. Open it and bring its window to the front once. "
                f"({problem})"
            )
        if self.config.port_file != LEGACY_PORT_FILE and LEGACY_PORT_FILE.exists():
            return (
                "Lightroom is running an older version of the plugin. Run "
                "scripts/install_plugin.sh, then quit and reopen Lightroom Classic."
            )
        return (
            "The Lightroom plugin is not running. Open Lightroom Classic, bring its window to "
            "the front once, and check that 'Lightroom MCP Custom' is enabled in Plug-in Manager."
        )

    async def _release_when_idle(self, conn: _Connection) -> None:
        limit = self.config.idle_release_s
        while not conn.closed:
            idle = time.monotonic() - conn.last_used
            if not conn.pending and idle >= limit:
                await self._drop(conn, "idle")
                return
            await asyncio.sleep(max(0.05, limit if conn.pending else limit - idle))

    def _read_ports(self) -> tuple[int, int, str | None] | None:
        """Return the plugin's send port, receive port and session token.

        None means they are not published yet. The age of the file says nothing
        about the plugin: Lightroom can stay open for days. Only a reply tells
        whether the ports are alive.
        """
        try:
            payload = json.loads(self.config.port_file.read_text(encoding="utf-8"))
            return int(payload["send_port"]), int(payload["receive_port"]), payload.get("token")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # The plugin may be halfway through writing the file.
            LOGGER.debug("Port file not readable yet: %s", exc)
            return None

    async def _dial(self, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        # Windows tries a closed port again for two seconds before it says no.
        limit = min(1.0, self.config.connect_timeout_s)
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(self.config.host, port, limit=STREAM_LIMIT), limit
            )
        except asyncio.TimeoutError as exc:
            raise ConnectionRefusedError(f"nothing answers on port {port}") from exc

    async def _open(self, send_port: int, receive_port: int, token: str | None) -> _Connection:
        # Plugin's "send" socket -> we read responses/events from it.
        rx_reader, rx_writer = await self._dial(send_port)
        try:
            # Plugin's "receive" socket -> we write requests to it, and may also
            # receive protocol acks or replies on it.
            tx_reader, tx_writer = await self._dial(receive_port)
        except OSError:
            await _close_writer(rx_writer)
            raise

        conn = _Connection(rx_reader, rx_writer, tx_reader, tx_writer, token)
        conn.tasks = [
            asyncio.create_task(self._read_loop(conn, rx_reader, "send-port")),
            asyncio.create_task(self._read_loop(conn, tx_reader, "receive-port")),
        ]
        LOGGER.info("Connected to Lightroom on ports send=%s receive=%s", send_port, receive_port)
        return conn

    async def _drop(self, conn: _Connection, reason: str) -> None:
        if conn.closed:
            return
        conn.closed = True
        if self._conn is conn:
            self._conn = None

        # Fail waiting requests first, so they report the real cause and not the
        # "socket closed" that closing the sibling socket triggers.
        for future in conn.pending.values():
            if not future.done():
                future.set_exception(_ReplyLostError(reason))
        conn.pending.clear()

        current = asyncio.current_task()
        for task in conn.tasks:
            if task is not current:
                task.cancel()
        for writer in (conn.tx_writer, conn.rx_writer):
            await _close_writer(writer)

    async def _read_loop(
        self, conn: _Connection, reader: asyncio.StreamReader, label: str
    ) -> None:
        try:
            while True:
                line = await reader.readline()
                if not line:
                    raise ConnectionError(f"Lightroom closed the {label} socket")

                raw = line.decode("utf-8", errors="replace").strip()
                if not raw or raw.lower() == "ok":
                    # "ok" is an LrSocket acknowledgement, not a JSON payload.
                    continue

                try:
                    message = json.loads(raw)
                except json.JSONDecodeError:
                    LOGGER.debug("Dropping non-JSON message from Lightroom (%s)", label)
                    continue

                future = conn.pending.pop(message.get("id") or "", None)
                if future is not None and not future.done():
                    future.set_result(message)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            LOGGER.info("Lightroom connection ended: %s", exc)
            await self._drop(conn, str(exc))
