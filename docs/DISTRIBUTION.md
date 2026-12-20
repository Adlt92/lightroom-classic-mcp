# Distribution

## What people install

| Who | How |
| --- | --- |
| Claude Desktop, macOS or Windows | the `.mcpb` file of the release |
| Claude Code or Codex | the plugin of this repository, which runs `uvx` from the release tag |
| OpenCode, Antigravity and others | `uvx --from git+https://github.com/Adlt92/lightroom-classic-mcp@vX.Y.Z lightroom-classic-mcp` |
| Claude Code or Codex on macOS | a clone and `scripts/install_for_ai.sh`, or Homebrew |
| Claude Code or Codex on Windows | a clone and `scripts/install_windows.ps1` |

The `.mcpb` file holds the sources and the plugin. Claude Desktop runs it with its own `uv`, which
gets Python and the packages. At each start, the server updates the plugin when it changed.

There is no npm package: the server is written in Python, and the real work of an installation is
to place the plugin. The Python package carries the Lua plugin as data, so an installation
without a clone, with uvx or pipx, can place it too.

## Publishing a version

1. Set the version in `pyproject.toml`, `Config.lua`, `Info.lua`, `README.md`, `.mcp.json`, the
   two plugin manifests, the marketplace, `server.json` and the client settings in the docs. A
   test compares most of them.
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
7. Point the MCP Registry entry to the new `.mcpb`, commit, push, and publish it with the
   registry's tool (it asks to sign in with GitHub):

   ```bash
   python3 scripts/update_registry_entry.py dist/lightroom-classic-mcp-X.Y.Z.mcpb
   mcp-publisher login github
   mcp-publisher publish
   ```
