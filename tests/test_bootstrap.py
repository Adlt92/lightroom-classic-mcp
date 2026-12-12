"""Runs bootstrap_runtime.sh with stand-ins for python3 and uv: nothing is downloaded."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "scripts" / "bootstrap_runtime.sh"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="shell script")

# Answers the version check, and creates a venv whose python3 is a copy of itself.
_PYTHON = """#!/bin/bash
if [[ "$1" == "-c" && "$2" == *version_info* ]]; then exit {too_old}; fi
if [[ "$1" == "-c" ]]; then exit 0; fi
if [[ "$1 $2 $3" == "-m venv --clear" ]]; then
  rm -rf "$4"; mkdir -p "$4/bin"; touch "$4/pyvenv.cfg"
  echo "{name}" > "$4/made-by"
  printf '#!/bin/bash\\nexit 0\\n' > "$4/bin/python3"; chmod +x "$4/bin/python3"
fi
"""
_UV = """#!/bin/bash
for last; do :; done
mkdir -p "$last/bin"; echo "uv $*" > "$last/made-by"
printf '#!/bin/bash\\nexit 0\\n' > "$last/bin/python3"; chmod +x "$last/bin/python3"
"""


class Machine:
    def __init__(self, folder: Path) -> None:
        self.bin = folder / "bin"
        self.venv = folder / "a venv"
        self.bin.mkdir()
        # Only the system tools the script needs: no real Python can be found.
        for tool in ("bash", "dirname", "ls", "mkdir", "rm", "touch", "chmod"):
            for parent in ("/bin", "/usr/bin"):
                if Path(parent, tool).exists():
                    (self.bin / tool).symlink_to(Path(parent, tool))
                    break

    def add(self, name: str, text: str) -> Path:
        path = self.bin / name
        path.write_text(text)
        path.chmod(0o755)
        return path

    def add_python(self, name: str, too_old: bool = False) -> Path:
        return self.add(name, _PYTHON.format(name=name, too_old=int(too_old)))

    def bootstrap(self, **env: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["/bin/bash", str(SCRIPT)],
            env={
                "PATH": str(self.bin), "HOME": str(self.bin), "LIGHTROOM_EXTRA_PATH": "",
                "LIGHTROOM_VENV_DIR": str(self.venv), **env,
            },
            capture_output=True, text=True, timeout=30,
        )

    @property
    def made_by(self) -> str:
        return (self.venv / "made-by").read_text().strip()


@pytest.fixture
def machine(tmp_path: Path) -> Machine:
    return Machine(tmp_path)


def test_an_old_python3_is_passed_over(machine: Machine) -> None:
    machine.add_python("python3", too_old=True)
    machine.add_python("python3.11")
    assert machine.bootstrap().returncode == 0
    assert machine.made_by == "python3.11"


def test_a_known_version_is_preferred_to_the_newest(machine: Machine) -> None:
    machine.add_python("python3")
    machine.add_python("python3.10")
    machine.bootstrap()
    assert machine.made_by == "python3.10"


def test_uv_helps_when_no_python_fits(machine: Machine) -> None:
    machine.add_python("python3", too_old=True)
    machine.add("uv", _UV)
    assert machine.bootstrap().returncode == 0
    assert "--python 3.12" in machine.made_by


def test_no_python_at_all_is_explained(machine: Machine) -> None:
    result = machine.bootstrap()
    assert result.returncode != 0
    assert "brew install" in result.stderr


def test_a_chosen_python_that_is_too_old_is_refused(machine: Machine) -> None:
    machine.add_python("python3.12")
    old = machine.add_python("mine", too_old=True)
    result = machine.bootstrap(LIGHTROOM_BOOTSTRAP_PYTHON=str(old))
    assert result.returncode != 0
    assert "older than Python 3.10" in result.stderr
    assert not machine.venv.exists()


def test_a_working_venv_is_kept(machine: Machine) -> None:
    machine.add_python("python3.12")
    machine.bootstrap()
    (machine.venv / "mine.txt").write_text("keep")
    assert machine.bootstrap().returncode == 0
    assert (machine.venv / "mine.txt").exists()


def test_a_venv_whose_python_was_removed_is_rebuilt(machine: Machine) -> None:
    machine.add_python("python3.12")
    machine.bootstrap()
    python = machine.venv / "bin" / "python3"
    python.unlink()
    python.symlink_to("/removed/python3")
    assert machine.bootstrap().returncode == 0
    assert os.access(python, os.X_OK)


def test_a_folder_that_is_not_a_venv_is_never_emptied(machine: Machine) -> None:
    machine.add_python("python3.12")
    machine.venv.mkdir()
    (machine.venv / "photo.jpg").write_text("precious")
    result = machine.bootstrap()
    assert result.returncode != 0
    assert (machine.venv / "photo.jpg").read_text() == "precious"
