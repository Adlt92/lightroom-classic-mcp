# Client Setup

For Claude Desktop, open the `.mcpb` file of the latest release. On Windows, run
`scripts\install_windows.ps1`. For the other clients on macOS, use the guided installer:

```bash
./scripts/install_for_ai.sh --client both
```

That does three things:

1. installs the Lightroom plugin bundle
2. bootstraps the local Python runtime
3. registers the MCP server with Codex and/or Claude

By default, the registered command expects Lightroom Classic to already be
open. This avoids surprising app launches when an MCP client probes the server.

The preferred operating pattern is:

1. open Lightroom
2. look at the photo with `get_photo_previews`
3. apply Lightroom edits through MCP
4. look again with `get_photo_previews`
5. export only for final output

If you want the MCP registration to open Lightroom automatically, use:

```bash
./scripts/install_for_ai.sh --client both --auto-launch
```

## Codex

If you want to configure Codex manually, use:

```bash
codex mcp add lightroom-classic -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

Auto-launch variant:

```bash
codex mcp add lightroom-classic --env LIGHTROOM_AUTO_LAUNCH=1 -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

Useful commands:

```bash
codex mcp list
codex mcp get lightroom-classic
codex mcp remove lightroom-classic
```

## Claude Code

The installer defaults to Claude's `local` scope, which keeps the server config
private to your local machine in the current project context.

Manual setup:

```bash
claude mcp add -s local lightroom-classic -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

Auto-launch variant:

```bash
claude mcp add -s local -e LIGHTROOM_AUTO_LAUNCH=1 lightroom-classic -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

If you want the server available more broadly in Claude Code, use `-s user`
instead of `-s local`.

Useful commands:

```bash
claude mcp list
claude mcp get lightroom-classic
claude mcp remove lightroom-classic -s local
```

## Plugins for Claude Code and Codex

The repository is also a marketplace. In Claude Code:

```text
/plugin marketplace add Adlt92/lightroom-classic-mcp
/plugin install lightroom-classic@lightroom-classic-mcp
```

In Codex: `codex plugin marketplace add Adlt92/lightroom-classic-mcp`, then `/plugins`.

Both start the server with `uvx` from the release tag, and the server places the Lightroom plugin
at its first start. They bring a skill, `lightroom-classic`, with the way to work: look, change,
look again, and ask before writing ratings or keywords.

## OpenCode

In `~/.config/opencode/opencode.json`, or `opencode.json` in a project:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "lightroom-classic": {
      "type": "local",
      "command": [
        "uvx", "--from", "git+https://github.com/Adlt92/lightroom-classic-mcp@v0.8.0",
        "lightroom-classic-mcp"
      ],
      "environment": { "LIGHTROOM_INSTALL_PLUGIN": "1" },
      "enabled": true
    }
  }
}
```

## Antigravity

In `~/.gemini/config/mcp_config.json`, or `.agents/mcp_config.json` in a project:

```json
{
  "mcpServers": {
    "lightroom-classic": {
      "command": "uvx",
      "args": [
        "--from", "git+https://github.com/Adlt92/lightroom-classic-mcp@v0.8.0",
        "lightroom-classic-mcp"
      ],
      "env": { "LIGHTROOM_INSTALL_PLUGIN": "1" },
      "timeoutSeconds": 600
    }
  }
}
```

Or from its command line:
`agy mcp add -e LIGHTROOM_INSTALL_PLUGIN=1 lightroom-classic -- uvx --from git+https://github.com/Adlt92/lightroom-classic-mcp@v0.8.0 lightroom-classic-mcp`.

The longer timeout leaves room for exports and AI work.

Other settings work in all of them: `LIGHTROOM_MCP_READ_ONLY=1` changes nothing in Lightroom,
`LIGHTROOM_MCP_TOOLSETS=core,develop` shows fewer tools.

## Manual Config Snippet

If your MCP client expects a raw command instead of a CLI helper, use:

```bash
bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

You can also print the repo-local JSON snippet with:

```bash
./scripts/print_mcp_config.sh
```

## Example Usage Pattern

Codex / Claude prompt shape:

```text
Look at the active photo. Describe the edit plan before changing Lightroom. Create a snapshot, apply the edit, then show me the result.
```

This keeps inspection, editing, and export clearly separated.
