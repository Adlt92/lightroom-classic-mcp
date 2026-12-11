"""A stand-in for the Lightroom plugin: same two sockets and port file, no Lightroom."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

# Returned by a handler to leave the request unanswered.
NO_REPLY = object()


class FakePlugin:
    def __init__(self, port_file: Path, handler: Callable[[dict[str, Any]], Any]) -> None:
        self.port_file = port_file
        self.handler = handler
        self.requests: list[dict[str, Any]] = []
        self.pings = 0
        self.port_extra: dict[str, Any] = {}
        self.catalog = "/catalogs/2026.lrcat"
        # Like Lightroom busy with another client: connects, never answers.
        self.silent = False
        self._writers: list[asyncio.StreamWriter] = []

    @property
    def commands(self) -> list[str]:
        return [request["command"] for request in self.requests]

    async def __aenter__(self) -> FakePlugin:
        self._send = await asyncio.start_server(self._on_send, "127.0.0.1", 0)
        self._receive = await asyncio.start_server(
            self._on_receive, "127.0.0.1", 0, limit=16 * 1024 * 1024
        )
        self.port_file.write_text(
            json.dumps(
                {
                    "send_port": self._send.sockets[0].getsockname()[1],
                    "receive_port": self._receive.sockets[0].getsockname()[1],
                    **self.port_extra,
                }
            )
        )
        return self

    async def __aexit__(self, *_: object) -> None:
        self._send.close()
        self._receive.close()
        self.drop_clients()

    def drop_clients(self) -> None:
        for writer in self._writers:
            writer.close()
        self._writers.clear()

    async def _on_send(self, _reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.append(writer)

    async def _on_receive(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while line := await reader.readline():
            request = json.loads(line)
            if self.silent:
                continue
            if request["command"] == "system.ping":
                # The bridge checks every new connection with a ping.
                self.pings += 1
                self._reply(request, {"pong": True})
                continue
            self.requests.append(request)
            result = self.handler(request)
            if result is NO_REPLY or not self._writers:
                continue
            self._reply(request, result)
        writer.close()

    def _reply(self, request: dict[str, Any], result: Any) -> None:
        reply = {"id": request["id"], "success": True, "result": result, "catalog": self.catalog}
        if "token" in self.port_extra and request.get("token") != self.port_extra["token"]:
            error = {"code": "UNAUTHORIZED", "message": "wrong token"}
            reply = {"id": request["id"], "success": False, "error": error}
        self._writers[-1].write((json.dumps(reply) + "\n").encode())
