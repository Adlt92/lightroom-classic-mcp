#!/usr/bin/env bash
# Start the MCP server for a local client.
#
# The server starts whether or not Lightroom is open: it connects on the first
# tool call, and again after Lightroom restarts. Exiting here instead would leave
# the client without any Lightroom tool for its whole session.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
cd "$PROJECT_DIR"

SKIP_INSTALL="${LIGHTROOM_SKIP_INSTALL:-0}"
AUTO_LAUNCH="${LIGHTROOM_AUTO_LAUNCH:-0}"
LIGHTROOM_APP="${LIGHTROOM_APP:-Adobe Lightroom Classic}"

if [[ "$SKIP_INSTALL" != "1" ]]; then
  ./scripts/install_plugin.sh >&2
fi

if [[ "$AUTO_LAUNCH" == "1" ]]; then
  # Brings a running Lightroom to the front, or opens it.
  open -a "$LIGHTROOM_APP" || echo "Could not open $LIGHTROOM_APP." >&2
fi

exec ./scripts/run_server.sh
