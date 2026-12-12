# Distribution

## What people install

| Who | How |
| --- | --- |
| Claude Desktop, macOS or Windows | the `.mcpb` file of the release |
| Claude Code or Codex on macOS | a clone and `scripts/install_for_ai.sh`, or Homebrew |
| Claude Code or Codex on Windows | a clone and `scripts/install_windows.ps1` |

The `.mcpb` file holds the sources and the plugin. Claude Desktop runs it with its own `uv`, which
gets Python and the packages. At each start, the server updates the plugin when it changed.

There is no npm package: the server is written in Python, and the real work of an installation is
to place the plugin.

## Publishing a version

1. Set the version in `pyproject.toml`, `Config.lua`, `Info.lua` and `README.md`. A test compares them.
2. Run the tests, and the live tests in Lightroom.
3. Commit, push to `main`, then build the files: `python3 scripts/package_release.py`.
4. Create the release `vX.Y.Z` with the three files of `dist/`.
5. Point the formula to it, commit and push:

   ```bash
   python3 scripts/update_homebrew_formula.py \
     https://github.com/Adlt92/lightroom-classic-mcp/releases/download/vX.Y.Z/lightroom-classic-mcp-X.Y.Z-source.zip \
     dist/lightroom-classic-mcp-X.Y.Z-source.zip
   ```

6. Run the `tests` workflow by hand on GitHub: it then also installs the formula on a Mac.
