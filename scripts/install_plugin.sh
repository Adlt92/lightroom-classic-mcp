#!/usr/bin/env bash
# Install the plugin where Lightroom Classic loads plugins by itself.
#
# Lightroom's preferences are left alone: they list the user's other plugins.
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
PLUGIN_SRC="$PROJECT_DIR/plugin/LightroomMCPCustom.lrplugin"
LIGHTROOM_ROOT="${LIGHTROOM_ROOT:-$HOME/Library/Application Support/Adobe/Lightroom}"
DESTINATION="$LIGHTROOM_ROOT/Modules/LightroomMCPCustom.lrplugin"

# Copies made by version 0.4.0. Two loaded copies would fight over the bridge.
OLD_COPIES=(
  "$LIGHTROOM_ROOT/Modules/LightroomMCPCustom.lrdevplugin"
  "$LIGHTROOM_ROOT/Plugins/LightroomMCPCustom.lrplugin"
)

if diff -rq "$PLUGIN_SRC" "$DESTINATION" >/dev/null 2>&1 \
  && [[ ! -d "${OLD_COPIES[0]}" && ! -d "${OLD_COPIES[1]}" ]]; then
  echo "The plugin is already up to date."
  exit 0
fi

# Copy first, then swap, so a failed copy leaves the installed plugin as it was.
mkdir -p "$(dirname "$DESTINATION")"
STAGING="$DESTINATION.installing"
rm -rf "$STAGING"
cp -R "$PLUGIN_SRC" "$STAGING"
rm -rf "$DESTINATION"
mv "$STAGING" "$DESTINATION"
echo "Installed plugin to: $DESTINATION"

for copy in "${OLD_COPIES[@]}"; do
  if [[ -d "$copy" ]]; then
    rm -rf "$copy"
    echo "Removed old copy: $copy"
  fi
done

echo "Quit and reopen Lightroom Classic to load it."
