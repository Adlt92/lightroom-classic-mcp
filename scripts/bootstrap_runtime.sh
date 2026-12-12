#!/usr/bin/env bash
# Create the Python runtime of the MCP server, or repair it.
#
#   LIGHTROOM_VENV_DIR           where it goes (default: .venv in the project)
#   LIGHTROOM_BOOTSTRAP_PYTHON   the Python to use, instead of looking for one
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
VENV_DIR="${LIGHTROOM_VENV_DIR:-$PROJECT_DIR/.venv}"
VENV_PYTHON="$VENV_DIR/bin/python3"

# Apps started from the Dock get a short PATH, without Homebrew or uv.
SEARCH_PATH="$PATH:${LIGHTROOM_EXTRA_PATH-/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin}"

find_command() {
  PATH="$SEARCH_PATH" command -v "$1" 2>/dev/null
}

is_compatible() {
  "$1" -c 'import sys; sys.exit(sys.version_info < (3, 10))' >/dev/null 2>&1
}

# Versions known to work come first. The newest Python often lacks ready-made
# packages for a few months.
find_python() {
  local name path
  for name in python3.12 python3.13 python3.11 python3.10 python3.14 python3; do
    if path="$(find_command "$name")" && is_compatible "$path"; then
      echo "$path"
      return 0
    fi
  done
  return 1
}

create_venv() {
  local python uv
  if [[ -n "${LIGHTROOM_BOOTSTRAP_PYTHON:-}" ]]; then
    python="$LIGHTROOM_BOOTSTRAP_PYTHON"
    if ! is_compatible "$python"; then
      echo "LIGHTROOM_BOOTSTRAP_PYTHON ($python) does not run, or is older than Python 3.10." >&2
      return 1
    fi
  elif ! python="$(find_python)"; then
    if uv="$(find_command uv)"; then
      echo "No Python 3.10 or later found. Getting Python 3.12 with uv." >&2
      "$uv" venv --quiet --seed --clear --python 3.12 "$VENV_DIR" >&2
      return
    fi
    echo "No Python 3.10 or later found. Install one, for example with: brew install python@3.12" >&2
    return 1
  fi
  "$python" -m venv --clear "$VENV_DIR" >&2
}

if ! is_compatible "$VENV_PYTHON"; then
  # --clear empties the folder: only ever do that to a Python environment.
  if [[ ! -f "$VENV_DIR/pyvenv.cfg" && -n "$(ls -A "$VENV_DIR" 2>/dev/null)" ]]; then
    echo "$VENV_DIR has files but is not a Python environment. Empty it, or set LIGHTROOM_VENV_DIR." >&2
    exit 1
  fi
  create_venv
fi

# Import what the server imports: an installed but incompatible mcp must be replaced too.
if ! PYTHONPATH="$PROJECT_DIR/src" "$VENV_PYTHON" -c "from lightroom_mcp_custom import sdk; import anyio, PIL, pydantic" >/dev/null 2>&1
then
  "$VENV_PYTHON" -m pip install --quiet --upgrade pip >&2
  "$VENV_PYTHON" -m pip install --quiet -e "$PROJECT_DIR" >&2
fi

echo "Runtime ready in: $VENV_DIR"
