"""Reads the export presets saved in Lightroom. The SDK has no call for them.

They are Lua source, such as s = { title = "Web", value = { format = "JPEG" } }.
The files are parsed, never run.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_HARD_DRIVE = "com.adobe.ag.export.file"
_TOKEN = re.compile(
    r"""\s*(?:--[^\n]*\n\s*)*(?:
        (?P<string>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
      | (?P<number>-?\d+\.?\d*(?:[eE][+-]?\d+)?)
      | (?P<word>[A-Za-z_]\w*)
      | (?P<mark>[{}\[\]=,;()])
    )""",
    re.VERBOSE | re.DOTALL,
)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "\n": "\n"}


def _unescape(text: str) -> str:
    raw = bytearray()
    index = 0
    while index < len(text):
        if text[index] != "\\":
            raw += text[index].encode()
            index += 1
            continue
        if digits := re.match(r"\d{1,3}", text[index + 1 :]):
            raw.append(int(digits[0]) & 255)
            index += 1 + len(digits[0])
        else:
            raw += _ESCAPES.get(text[index + 1], text[index + 1]).encode()
            index += 2
    return raw.decode("utf-8", "replace")


class _Reader:
    def __init__(self, source: str) -> None:
        self.source = source
        self.at = 0

    def peek(self) -> tuple[str, str]:
        match = _TOKEN.match(self.source, self.at)
        if not match or match.lastgroup is None:
            raise ValueError("not a preset file")
        return match.lastgroup, match[match.lastgroup]

    def next(self) -> tuple[str, str]:
        token = self.peek()
        match = _TOKEN.match(self.source, self.at)
        assert match is not None
        self.at = match.end()
        return token

    def expect(self, mark: str) -> None:
        if self.next() != ("mark", mark):
            raise ValueError("not a preset file")

    def value(self, depth: int = 0) -> Any:
        if depth > 32:
            raise ValueError("preset file nested too deeply")
        kind, text = self.next()
        if kind == "string":
            return _unescape(text[1:-1])
        if kind == "number":
            return float(text) if re.search(r"[.eE]", text) else int(text)
        if text in {"LOC", "ZSTR"}:
            # $$$/Key=Shown text
            return str(self.value(depth + 1)).partition("=")[2]
        if kind == "word":
            return {"true": True, "false": False}.get(text)
        if text != "{":
            raise ValueError("not a preset file")
        return self.table(depth)

    def table(self, depth: int) -> dict[Any, Any]:
        out: dict[Any, Any] = {}
        position = 1
        while self.peek() != ("mark", "}"):
            start = self.at
            key: Any = None
            kind, text = self.next()
            if (kind, text) == ("mark", "["):
                key = self.value(depth + 1)
                self.expect("]")
                self.expect("=")
            elif kind == "word" and self.peek() == ("mark", "="):
                key = text
                self.next()
            else:
                self.at = start
                key = position
                position += 1
            out[key] = self.value(depth + 1)
            if self.peek() in {("mark", ","), ("mark", ";")}:
                self.next()
        self.next()
        return out


def parse(source: str) -> dict[str, Any]:
    """Return the table of a preset file."""
    reader = _Reader(source)
    if reader.next()[0] != "word":
        raise ValueError("not a preset file")
    reader.expect("=")
    table = reader.value()
    if not isinstance(table, dict):
        raise ValueError("not a preset file")
    return table


def folder() -> Path:
    """Return where Lightroom keeps export presets."""
    if custom := os.getenv("LIGHTROOM_EXPORT_PRESETS"):
        return Path(custom)
    if os.name == "nt":
        return Path(os.getenv("APPDATA", "")) / "Adobe/Lightroom/Export Presets"
    return Path.home() / "Library/Application Support/Adobe/Lightroom/Export Presets"


def _describe(path: Path) -> dict[str, Any]:
    table = parse(path.read_text(encoding="utf-8"))
    value = table.get("value")
    if table.get("type") != "Export" or not isinstance(value, dict):
        raise ValueError("not an export preset")
    destination = None
    if value.get("export_destinationType") == "specificFolder":
        destination = value.get("export_destinationPathPrefix")
        if destination and value.get("export_useSubfolder"):
            destination = str(Path(destination) / (value.get("export_destinationPathSuffix") or ""))
    return {
        "name": str(table.get("title") or path.stem),
        "folder": path.parent.name,
        "format": value.get("format"),
        "destination": destination,
        "usable": value.get("exportServiceProvider", _HARD_DRIVE) == _HARD_DRIVE,
        "settings": {f"LR_{key}": item for key, item in value.items() if not isinstance(item, dict)},
    }


def load() -> tuple[list[dict[str, Any]], list[str]]:
    """Return the presets, and the files that could not be read."""
    presets, unreadable = [], []
    for path in sorted(folder().rglob("*.lrtemplate")):
        try:
            presets.append(_describe(path))
        except (ValueError, OSError):
            unreadable.append(path.name)
    return presets, unreadable


def find(name: str) -> dict[str, Any]:
    """Return the preset of this name, or say which ones exist."""
    presets, _ = load()
    found = [preset for preset in presets if preset["name"].lower() == name.strip().lower()]
    if not found:
        names = ", ".join(preset["name"] for preset in presets) or "none"
        raise ValueError(f"no export preset is called {name}. Saved in Lightroom: {names}")
    if len(found) > 1:
        raise ValueError(f"{len(found)} export presets are called {name}. Rename one in Lightroom.")
    if not found[0]["usable"]:
        raise ValueError(f"{name} sends photos to another service, not to a folder")
    return found[0]
