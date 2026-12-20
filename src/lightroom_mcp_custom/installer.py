"""Puts the plugin where Lightroom Classic loads plugins by itself, on macOS and Windows.

    python -m lightroom_mcp_custom.installer

scripts/install_plugin.sh does the same before there is any Python. Lightroom's preferences
are left alone: they list the user's other plugins.
"""

from __future__ import annotations

import filecmp
import os
import shutil
import sys
from pathlib import Path

NAME = "LightroomMCPCustom.lrplugin"
# In a clone, or where the package was installed with its data, as uvx and pipx do.
SOURCES = (
    Path(__file__).parents[2] / "plugin" / NAME,
    Path(sys.prefix) / "share" / "lightroom-classic-mcp" / NAME,
)
SOURCE = next((folder for folder in SOURCES if folder.is_dir()), SOURCES[0])
# Copies made by version 0.4.0. Two loaded copies would fight over the bridge.
OLD_COPIES = ("Modules/LightroomMCPCustom.lrdevplugin", f"Plugins/{NAME}")


def lightroom_folder() -> Path:
    if override := os.getenv("LIGHTROOM_ROOT"):
        return Path(override).expanduser()
    if sys.platform == "win32":
        return Path(os.getenv("APPDATA") or Path.home() / "AppData/Roaming") / "Adobe/Lightroom"
    return Path.home() / "Library/Application Support/Adobe/Lightroom"


def _files(folder: Path) -> list[str]:
    return sorted(str(path.relative_to(folder)) for path in folder.rglob("*") if path.is_file())


def _same(a: Path, b: Path) -> bool:
    files = _files(a)
    if files != _files(b):
        return False
    _, different, unreadable = filecmp.cmpfiles(a, b, files, shallow=False)
    return not different and not unreadable


def install() -> bool:
    """Install the plugin, and say whether anything changed."""
    if not SOURCE.is_dir():
        raise FileNotFoundError(f"the plugin is not at {SOURCE}: run this from the project folder")
    root = lightroom_folder()
    destination = root / "Modules" / NAME
    changed = not destination.is_dir() or not _same(SOURCE, destination)
    if changed:
        # Copy first, then swap, so a failed copy leaves the installed plugin as it was.
        staging = destination.with_name(f"{NAME}.installing")
        if staging.exists():
            shutil.rmtree(staging)
        shutil.copytree(SOURCE, staging)
        if destination.exists():
            shutil.rmtree(destination)
        staging.rename(destination)
    for copy in OLD_COPIES:
        if (root / copy).is_dir():
            shutil.rmtree(root / copy)
            changed = True
    return changed


def main() -> None:
    # A server talks to its client on stdout, so this goes to stderr.
    if install():
        print(
            f"Installed the plugin in {lightroom_folder() / 'Modules'}. "
            "Quit and reopen Lightroom Classic to load it.",
            file=sys.stderr,
        )
    else:
        print("The plugin is already up to date.", file=sys.stderr)


if __name__ == "__main__":
    main()
