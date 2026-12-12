"""Reads and writes the .xmp files that hold Lightroom's develop presets and profiles."""

from __future__ import annotations

import os
import re
import sys
import uuid
import xml.etree.ElementTree as ET
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape, quoteattr

_CRS = "{http://ns.adobe.com/camera-raw-settings/1.0/}"
_RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
MAX_FILE_BYTES = 8 * 1024 * 1024

# What describes the file and not the photo.
_ABOUT = frozenset(
    "PresetType Cluster UUID SupportsAmount SupportsAmount2 SupportsColor SupportsMonochrome "
    "SupportsHighDynamicRange SupportsNormalDynamicRange SupportsSceneReferred "
    "SupportsOutputReferred CameraModelRestriction Copyright ContactInfo HasSettings Name "
    "ShortName SortName Group Description RequiresRGBTables ShowInPresets ShowInQuickActions "
    "Stubbed".split()
)
_CURVES = ("ToneCurvePV2012", "ToneCurvePV2012Red", "ToneCurvePV2012Green", "ToneCurvePV2012Blue")


def presets_folder() -> Path:
    """Return where Lightroom keeps the user's develop presets."""
    if custom := os.getenv("LIGHTROOM_DEVELOP_PRESETS"):
        return Path(custom)
    if sys.platform == "win32":
        return Path(os.getenv("APPDATA", "")) / "Adobe/CameraRaw/Settings"
    return Path.home() / "Library/Application Support/Adobe/CameraRaw/Settings"


def _profile_folders() -> list[Path]:
    if custom := os.getenv("LIGHTROOM_PROFILES"):
        return [Path(custom)]
    if sys.platform == "win32":
        app = Path(os.getenv("PROGRAMFILES", "C:/Program Files"))
        app = app / "Adobe/Adobe Lightroom Classic/Resources"
    else:
        app = Path(
            "/Applications/Adobe Lightroom Classic/Adobe Lightroom Classic.app/Contents/Resources"
        )
    return [app / "Settings/Adobe/Profiles", presets_folder()]


def _value(text: str) -> Any:
    if text in {"True", "true"}:
        return True
    if text in {"False", "false"}:
        return False
    if re.fullmatch(r"[+-]?\d+", text):
        return int(text)
    if re.fullmatch(r"[+-]?\d*\.\d+", text):
        return float(text)
    return text


def read(path: Path) -> dict[str, Any]:
    """Return {"about": ..., "settings": ...} of a preset or profile file."""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{path.name} is too large for a preset")
    source = path.read_text(encoding="utf-8")
    if "<!DOCTYPE" in source or "<!ENTITY" in source:
        raise ValueError(f"{path.name} is not a Lightroom preset")
    try:
        found = ET.fromstring(source).find(f".//{_RDF}Description")
    except ET.ParseError as exc:
        raise ValueError(f"{path.name} is not a Lightroom preset: {exc}") from exc
    if found is None or f"{_CRS}UUID" not in found.attrib:
        raise ValueError(f"{path.name} is not a Lightroom preset")

    about: dict[str, Any] = {}
    settings: dict[str, Any] = {}
    for key, text in found.attrib.items():
        name = key.removeprefix(_CRS)
        if name.startswith(("Table_", "{")):
            continue
        # A UUID of digits only must stay text.
        value = text if name in {"UUID", "ProcessVersion", "Version", "LookTable", "RGBTable"} else _value(text)
        (about if name in _ABOUT else settings)[name] = value
    for child in found:
        name = child.tag.removeprefix(_CRS)
        items = [item.text or "" for item in child.iter(f"{_RDF}li")]
        if name in _CURVES:
            settings[name] = [int(number) for item in items for number in item.split(",")]
        elif name in _ABOUT:
            about[name] = items[0] if items else ""
    return {"about": about, "settings": settings}


@lru_cache(maxsize=1)
def profiles() -> tuple[dict[str, Any], ...]:
    """Return the profiles installed with Lightroom, and the user's own."""
    out = []
    for folder in _profile_folders():
        for path in sorted(folder.rglob("*.xmp")):
            try:
                found = read(path)
            except (ValueError, OSError, UnicodeDecodeError):
                continue
            about = found["about"]
            if about.get("PresetType") == "Look" and about.get("Name"):
                out.append(
                    {
                        "name": str(about["Name"]),
                        "group": str(about.get("Group") or path.parent.name),
                        "supports_amount": about.get("SupportsAmount") is True,
                        "raw_only": about.get("SupportsOutputReferred") is not True,
                        "cameras": str(about.get("CameraModelRestriction") or ""),
                        "about": about,
                        "settings": found["settings"],
                    }
                )
    return tuple(out)


def profile(name: str, camera: str | None = None) -> dict[str, Any]:
    """Return the profile of this name, the one for this camera when there are several."""
    wanted = [item for item in profiles() if item["name"].lower() == name.strip().lower()]
    if len(wanted) > 1 and camera:
        wanted = [item for item in wanted if camera.lower() in item["cameras"].lower()] or wanted
    if not wanted:
        raise ValueError(f"no profile is called {name}. Use list_profiles.")
    return wanted[0]


def look(found: dict[str, Any], amount: float = 1) -> dict[str, Any]:
    """Return a profile as the Look setting of a photo."""
    about = found["about"]
    return {
        "Name": found["name"],
        "UUID": about["UUID"],
        "Amount": amount,
        "Group": {"x-default": found["group"]},
        "Copyright": about.get("Copyright", ""),
        "SupportsAmount": found["supports_amount"],
        "SupportsMonochrome": about.get("SupportsMonochrome") is True,
        "SupportsOutputReferred": about.get("SupportsOutputReferred") is True,
        "Parameters": dict(found["settings"]),
    }


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value)


def write(name: str, group: str, settings: dict[str, Any]) -> tuple[str, str, list[str]]:
    """Return the content of a preset file, its UUID, and the settings it cannot hold."""
    identity = uuid.uuid4().hex.upper()
    attributes = {
        "PresetType": "Normal", "Cluster": "", "UUID": identity, "SupportsAmount2": True,
        "SupportsAmount": True, "SupportsColor": True, "SupportsMonochrome": True,
        "SupportsHighDynamicRange": True, "SupportsNormalDynamicRange": True,
        "SupportsSceneReferred": True, "SupportsOutputReferred": True,
        "RequiresRGBTables": False, "CameraModelRestriction": "", "Copyright": "",
        "ContactInfo": "", "HasSettings": True,
    }  # fmt: skip
    left_out = []
    blocks = []
    for key, value in sorted(settings.items()):
        if key in _CURVES and isinstance(value, list):
            points = "".join(
                f"\n     <rdf:li>{x}, {y}</rdf:li>" for x, y in zip(value[::2], value[1::2])
            )
            blocks.append(
                f"\n   <crs:{key}>\n    <rdf:Seq>{points}\n    </rdf:Seq>\n   </crs:{key}>"
            )
        elif key == "Look" and isinstance(value, dict) and value.get("UUID"):
            blocks.append(
                "\n   <crs:Look>\n    <rdf:Description"
                f"\n     crs:Name={quoteattr(str(value.get('Name', '')))}"
                f"\n     crs:Amount=\"{_text(value.get('Amount', 1))}\""
                f"\n     crs:UUID={quoteattr(str(value['UUID']))}"
                f"\n     crs:Stubbed=\"true\"/>\n   </crs:Look>"
            )
        elif isinstance(value, (str, int, float, bool)) and re.fullmatch(r"\w+", key):
            attributes[key] = value
        elif value not in ([], {}, None):
            left_out.append(key)

    def titled(tag: str, text: str) -> str:
        item = f'<rdf:li xml:lang="x-default">{escape(text)}</rdf:li>'
        return f"\n   <crs:{tag}>\n    <rdf:Alt>\n     {item}\n    </rdf:Alt>\n   </crs:{tag}>"

    body = "".join(f"\n   crs:{key}={quoteattr(_text(value))}" for key, value in attributes.items())
    content = (
        '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="lightroom-classic-mcp">\n'
        ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
        '  <rdf:Description rdf:about=""\n'
        '    xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"'
        f"{body}>{titled('Name', name)}{titled('Group', group)}{''.join(blocks)}\n"
        "  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n"
    )
    return content, identity, left_out


def free_path(folder: Path, name: str) -> Path:
    """Return a path for a preset of this name that replaces no file."""
    stem = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "_", name).strip(" .") or "Preset"
    path, number = folder / f"{stem}.xmp", 2
    while path.exists():
        path = folder / f"{stem} {number}.xmp"
        number += 1
    return path
