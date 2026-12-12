#!/usr/bin/env python3
"""Build the files of a release from the last commit, in dist/.

Everything comes from git, so nothing of this computer ends up in a release.
"""

from __future__ import annotations

import io
import re
import subprocess
import zipfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
NAME = "lightroom-classic-mcp"


def git(*arguments: str) -> bytes:
    return subprocess.run(["git", *arguments], cwd=PROJECT, check=True, capture_output=True).stdout


def bundle(version: str) -> bytes:
    """The extension that Claude Desktop installs with a double-click. It gets Python by itself."""
    files = git(
        "archive", "--format=zip", "HEAD", "pyproject.toml", "README.md", "LICENSE", "src", "plugin"
    )
    out = io.BytesIO(files)
    with zipfile.ZipFile(out, "a", zipfile.ZIP_DEFLATED) as archive:
        manifest = git("show", "HEAD:mcpb/manifest.json").decode()
        archive.writestr("manifest.json", manifest.replace("__VERSION__", version))
    return out.getvalue()


def main() -> None:
    match = re.search(r'^version = "(.+)"', git("show", "HEAD:pyproject.toml").decode(), re.M)
    if not match:
        raise SystemExit("pyproject.toml has no version")
    version = match.group(1)
    made = {
        f"{NAME}-{version}-source.zip": git("archive", "--format=zip", f"--prefix={NAME}/", "HEAD"),
        f"LightroomMCPCustom-{version}.zip": git("archive", "--format=zip", "HEAD:plugin"),
        f"{NAME}-{version}.mcpb": bundle(version),
    }
    folder = PROJECT / "dist"
    folder.mkdir(exist_ok=True)
    for name, content in made.items():
        (folder / name).write_bytes(content)
        print(folder / name)


if __name__ == "__main__":
    main()
