# Lightroom Classic MCP

![Lightroom Classic MCP banner](assets/readme-banner.png)

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Release](https://img.shields.io/github/v/release/Adlt92/lightroom-classic-mcp)](https://github.com/Adlt92/lightroom-classic-mcp/releases)

Agentic professional photo editing for **Adobe Lightroom Classic**, on macOS and Windows.

This project combines a Lightroom Classic plugin bundle and a Python MCP server
so Codex, Claude, and other MCP clients can operate Lightroom through
Lightroom itself. The goal is simple: expose serious editing and catalog
workflows without touching the catalog database directly.

This is an independent fork of
[4xiomdev/lightroom-classic-mcp](https://github.com/4xiomdev/lightroom-classic-mcp),
version 0.8.0. See [What This Fork Changes](#what-this-fork-changes).

This project is not affiliated with or endorsed by Adobe.

## Install In 2 Minutes

**Claude Desktop**: download the `.mcpb` file of the
[latest release](https://github.com/Adlt92/lightroom-classic-mcp/releases/latest) and open it. It
installs the server, its Python and the plugin. Then quit and reopen Lightroom once.

**Claude Code**, as a plugin. It needs [uv](https://docs.astral.sh/uv/), which gets Python and
the packages, and installs the Lightroom plugin at the first start:

```text
/plugin marketplace add Adlt92/lightroom-classic-mcp
/plugin install lightroom-classic@lightroom-classic-mcp
```

On Claude Code 2.1.275 or later, one step does both:
`/plugin install lightroom-classic --marketplace Adlt92/lightroom-classic-mcp`.

**Codex**, as a plugin, with uv too: `codex plugin marketplace add Adlt92/lightroom-classic-mcp`,
then install Lightroom Classic from the plugins list (`/plugins`). Codex documents plugins with
remote servers best; if the server does not start, use the command below.

**Any other assistant** (OpenCode, Antigravity, Cursor...) runs this command, with uv:

```bash
uvx --from git+https://github.com/Adlt92/lightroom-classic-mcp@v0.8.0 lightroom-classic-mcp
```

with the environment variable `LIGHTROOM_INSTALL_PLUGIN=1`, so that it installs the Lightroom
plugin. Ready-made settings for OpenCode and Antigravity are in
[docs/CLIENT_SETUP.md](docs/CLIENT_SETUP.md).

**Claude Code or Codex on macOS, from a clone**:

```bash
git clone https://github.com/Adlt92/lightroom-classic-mcp.git
cd lightroom-classic-mcp
./scripts/install_for_ai.sh --client both
```

That one command:

- installs the Lightroom plugin bundle
- bootstraps the Python runtime
- registers the MCP server with Codex
- registers the MCP server with Claude

It needs Python 3.10 or later and picks a suitable version by itself. If there is
none, it gets Python 3.12 with [uv](https://docs.astral.sh/uv/) when uv is
installed. Set `LIGHTROOM_BOOTSTRAP_PYTHON` to choose the Python yourself.

By default, the registered MCP command expects Lightroom to already be open.
That avoids surprising app launches when Codex or Claude probes the server.

**With Homebrew**:

```bash
brew tap adlt92/lightroom https://github.com/Adlt92/lightroom-classic-mcp
brew install adlt92/lightroom/lightroom-classic-mcp
lightroom-classic-mcp-install --client both
```

The upstream formula, `4xiomdev/tap`, installs version 0.4.0 and not this fork.

**Claude Code or Codex on Windows**, from a clone or the source zip of a release:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_windows.ps1
```

On Windows, the installation and the server are tested on GitHub, but nobody has tried this
version with Lightroom for Windows yet. Reports are welcome.

If you prefer the old behavior where the MCP command opens Lightroom for you,
use `--auto-launch` during install.

## Use With Codex

Fast path:

```bash
./scripts/install_for_ai.sh --client codex
```

Manual Codex registration:

```bash
codex mcp add lightroom-classic -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

## Use With Claude

Fast path:

```bash
./scripts/install_for_ai.sh --client claude
```

Manual Claude registration:

```bash
claude mcp add -s local lightroom-classic -- bash -lc 'cd "/absolute/path/to/lightroom-classic-mcp" && ./scripts/start_managed_server.sh'
```

More detail: [docs/CLIENT_SETUP.md](docs/CLIENT_SETUP.md)

## Launch Behavior

The MCP wrapper does **not** auto-open Lightroom by default.

That is intentional. During clean-install testing, automatic app launch turned
out to be noisy and surprising, especially when clients probe MCP servers in
the background.

Default behavior:

- open Lightroom yourself
- then let Codex or Claude connect through MCP

If you want the MCP wrapper to launch Lightroom for you, install with:

```bash
./scripts/install_for_ai.sh --client both --auto-launch
```

## Why This Exists

Lightroom Classic is still the center of a lot of real photo workflows, but it
is hard to automate safely from external tools. This project gives an AI agent
a controlled way to:

- inspect the current selection
- read and write metadata
- read and write Develop settings
- apply grouped looks and presets
- work with masks, collections, snapshots, exports, and virtual copies
- make contact sheets, photo books and slideshows from edited photos

The key design choice is that Lightroom still performs the actual work. The
Python side acts as a bridge and validation layer, not as a catalog editor.

## What This Feels Like

This is meant to feel like a professional photo editing operator for
Lightroom Classic:

- inspect selected photos and catalog state
- inspect the original file directly from the Lightroom-provided path
- apply structured edit changes safely
- read and write Develop settings through Lightroom
- automate repetitive editing workflows
- stay local, deterministic, and compatible with real Lightroom usage

## Look, Edit, Look Again

1. `get_photo_previews` shows a photo as Lightroom renders it, edits included. It works for RAW files.
2. `get_develop_settings` gives the current sliders.
3. `create_snapshot` gives you a way back.
4. `apply_develop_settings` changes several sliders at once and says which ones Lightroom kept.
5. `get_photo_previews` again, to judge the result.

`get_active_photo_file` and `get_selected_photo_files` still give the path of the original file.

To get a proposal instead of a change, ask for a review: `review_photos` gives the image, its
measurements, the main sliders and starting points, and changes nothing.

## Tools

162 tools in eight sets. Choose some with `LIGHTROOM_MCP_TOOLSETS`: a shorter list costs the
assistant less to read.

| Set | What it does |
| --- | --- |
| `core` (always on) | Previews, reviews, search, folders, selection, photo measurements, culling suggestions, look-alike photos, undo, long work in the background |
| `develop` | Every develop setting, crop and straighten, Upright with or without guides, tilted horizons and dust spots found on the image, profiles with their strength, tone curves with ready shapes, snapshots, copying a look, Auto, reset, presets and preset files, side-by-side comparisons, matching a series in light, color, contrast and saturation, your usual values, edit sessions you can keep or take back |
| `metadata` | Stars, flags, labels, keywords and synonyms, text fields, GPS, GPX tracks, rotation, private notes |
| `organize` | Collections, smart collections, virtual copies, import, export with your own export presets, library filters, catalog report, duplicates, missing files and where they went, smart previews, removing photos from the catalog |
| `masks` | Gradients, brushes, color and luminance ranges, subject, sky, background, people, landscape; add, subtract, intersect; sliders, curves, precise colors; copying masks to other photos |
| `ai` | Denoise, Raw Details, Super Resolution, reflections, passers-by, lens blur, point color, retouching spots |
| `output` | Contact sheets, prints at exact sizes, photo books and their covers with the spine, web galleries, slideshows, videos, several exports at once, export presets, publish services, Photoshop |
| `capture` | Tethered shooting: start, trigger the camera, stop |

Glow, Projection and HDR, new in recent versions, are ordinary develop settings.

### Masks

`create_mask` builds a whole mask in one call, on one photo or many, without opening Develop.
Parts are placed on the photo as you see it, from 0 to 1:

```json
{
  "parts": [
    {"type": "sky"},
    {"type": "linear", "start": [0.5, 0], "end": [0.5, 0.4], "mode": "intersect"}
  ],
  "settings": {"Exposure": -0.5, "Dehaze": 15}
}
```

Adobe does not document how masks are stored. So the plugin only writes them in Lightroom
Classic 15.0 to 16.1 with process version 15.4, reads them back, and puts the previous masks back
when Lightroom did not keep the new ones.

### Books, Prints And Slideshows

Plugins cannot fill Lightroom's Book module, change a print layout or press Print. So this
server makes the files itself, from photos that Lightroom renders with their edits:

- `create_contact_sheet`: a PDF or JPEG pages, from a grid of thumbnails to one print per page
- `create_print_package`: photos at exact sizes to cut out, such as one 10x15 and eight identity photos
- `create_photo_book`: a PDF with a cover, text pages, full-page photos and photos over two pages, with the bleed and crop marks a printing company asks for
- `create_book_cover`: the cover of a printed book on one sheet, back, spine and front, with the spine width worked out from the number of pages
- each of them can sharpen the photos at their printed size, for matte or glossy paper (`print_sharpening`)
- `create_web_gallery`: a folder to put on any web server
- `create_slideshow`: one HTML file that plays offline, with music if you give it a file
- `create_video_slideshow`: an MP4 with fades, slow zooms and music. It needs ffmpeg: `brew install ffmpeg`
- `open_lightroom_module`: puts the photos in a collection and opens Print, Book or Slideshow, for you to finish there

Contact sheets, prints and books can be converted to the ICC profile of a printer and paper.

### Presets

`create_lightroom_preset` makes a preset that works at once, but Lightroom does not show it in
its Presets panel. `create_preset_file` makes one that the panel shows after a restart, and that
you can share.

### Screens In The Conversation

In assistants that show MCP Apps, such as Claude, three tools open a screen in the conversation:

- `show_culling_board`: the photos as a board, bursts grouped with the sharpest one marked. Set
  stars and flags with the mouse or the keys 0–5, P, X, U, and press Save: nothing is written before
- `show_before_after`: a photo of the edit session before and now, with a slider between the two
- `show_batch_check`: a series before export, with the photos darker or brighter than the others,
  clipped or soft

Elsewhere they return the same data as a list. `tests/screen_host.html` plays the assistant, to
try the screens in a browser: `python3 -m http.server` in the repository, then open
`/tests/screen_host.html?screen=culling`.

### Long Work

`start_job` runs exports, AI work, masks, books and videos in the background, a few photos at a
time. `get_job` says how far it is and `cancel_job` stops it between two steps. Jobs end when the
assistant is closed.

While Lightroom computes AI edits for a photo, it locks it, and what is written meanwhile can be
lost. Edits wait for the end, for 20 seconds at most, then say so.

### Edit Sessions

`start_edit_session` keeps photos as they are, with a snapshot in Lightroom too.
`show_edit_session` puts before and now side by side, with the settings that changed.
`end_edit_session` keeps the result or puts the photos back, masks and crop included.

### Not Supported Yet

[docs/ROADMAP.md](docs/ROADMAP.md) shows it all like a kanban board: in production, finished, in
progress, blocked, to do and ideas.

## What This Fork Changes

- **Starts every time.** It works with the current `mcp` package, connects when Lightroom opens later, and two Claude sessions can take turns.
- **Never edits the wrong photos.** Nothing selected means nothing changed. A write by ID is refused when another catalog was opened since the IDs were read.
- **Tells the truth.** Settings are read back after each write. Lightroom silently ignores some names, such as the old `Exposure` key that 0.4.0 used for recent photos.
- **Closes cleanly.** The plugin tells Lightroom when it has finished, so quitting does not wait for it.
- **Protects originals.** Exports never replace files by default, and the folder of the originals is refused.
- **Asks first.** Deleting or resetting needs `confirm=true`. Removing people needs a second agreement, because it can use Adobe generative credits.

## Example Agent Prompts

Inspect the active image before editing:

```text
Show me the active photo, then tell me what edit you would make before changing anything in Lightroom.
```

Snapshot first, then make a targeted edit:

```text
Look at the active photo, create a snapshot, then lift the subject slightly without blowing out highlights. Show me the result.
```

Sort a concert:

```text
Find the bursts in the selected photos and show me the best of each. Do not flag anything before I agree.
```

Make a book:

```text
Look at the photos of the collection "Yeu 2025", choose the 30 best, and make an A4 landscape book. Show me the plan of the pages first.
```

Save a look:

```text
Save the look of the active photo as a preset called "Concert chaud", then apply it at 70% to the selected photos.
```

Choose between looks:

```text
Show me the active photo with four different looks side by side, then apply the one I pick.
```

Even out a series:

```text
Give the selected photos the same brightness and white balance as the active one.
```

Restore if needed:

```text
If the edit is not an improvement, restore the most recent Lightroom snapshot instead of trying to manually undo each slider.
```

## Who This Is For

- photographers building agentic editing workflows around Lightroom Classic
- creative technologists connecting Codex or Claude to a real editing environment
- developers who want a local-first Lightroom MCP server that is installable and scriptable

## How It Works

`lightroom-classic-mcp` is split into three parts:

1. a Lightroom plugin bundle in `plugin/LightroomMCPCustom.lrplugin`
2. a localhost socket bridge implemented inside Lightroom
3. a Python MCP server in `src/lightroom_mcp_custom/`

When the plugin starts, it opens two localhost sockets. It writes their ports and
a token for this session to
`~/Library/Application Support/Adobe/Lightroom/lightroom_mcp_custom_ports.json`.
The server connects on the first tool call, and lets go after 15 seconds without
one so that another session can use Lightroom.

More detail: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)

## Requirements

- macOS or Windows
- Adobe Lightroom Classic 13.3 or later. Masks made by `create_mask` need 15.0 to 16.1, the versions where they were tested, Denoise needs 15.3 (16.1 for JPEG), Glow and Projection need 16.0.
- Python `3.10+`, except for the Claude Desktop extension, which gets its own
- An MCP client that can launch a local command

## What You Get

- non-destructive Lightroom SDK-driven edits
- localhost-only bridge
- validation before Develop writes
- a one-command managed startup path
- a repo layout that keeps the Lightroom plugin and MCP server together
- previews and measurements of photos, edits included

## Repository Layout

- `plugin/LightroomMCPCustom.lrplugin/` - Lightroom plugin bundle
- `src/lightroom_mcp_custom/` - Python MCP server and bridge client
- `scripts/install_plugin.sh` - installs the plugin bundle into Lightroom's plugin folders
- `scripts/start_managed_server.sh` - recommended launcher for daily use
- `scripts/run_server.sh` - starts the MCP server directly
- `scripts/diagnose_bridge.py` - checks the link to Lightroom step by step
- `scripts/smoke_bridge.py` - prints the plugin status and commands
- `scripts/print_mcp_config.sh` - prints an MCP config snippet for the current checkout path
- `scripts/install_windows.ps1` - installs the plugin and the server on Windows
- `scripts/package_release.py` - builds the files of a release in `dist/`

## Install From A Release

If you downloaded a release zip instead of cloning the repo:

1. Unzip it anywhere on your computer.
2. Run `./scripts/install_for_ai.sh --client both`.

If you only want one client, use `--client codex` or `--client claude`.

## Quick Start

1. Clone the repo anywhere on your computer.

```bash
git clone https://github.com/Adlt92/lightroom-classic-mcp.git
cd lightroom-classic-mcp
```

2. Run the guided installer.

```bash
./scripts/install_for_ai.sh --client both
```

3. Quit and reopen Lightroom Classic. The plugin loads by itself. If it does not, check
   `Lightroom MCP Custom` in `File -> Plug-in Manager`.

4. Check the link.

```bash
python3 scripts/diagnose_bridge.py
```

5. Print the MCP config snippet for your actual checkout path.

```bash
./scripts/print_mcp_config.sh
```

6. Use the managed server command in your MCP client.

```bash
./scripts/start_managed_server.sh
```

## Recommended MCP Client Command

The printed config from `scripts/print_mcp_config.sh` is the easiest way to
avoid path mistakes. The generated command uses your current absolute checkout
path and launches the managed server:

```bash
./scripts/start_managed_server.sh
```

That script updates the plugin when it changed, then starts the MCP server. A new
version of the plugin only loads when Lightroom restarts.

## Why The Managed Launcher Matters

The managed launcher is the reason this project behaves reliably on a normal
local Lightroom setup:

- it updates the plugin when it changed, unless you opt out
- it starts even when Lightroom is closed, and connects on the first tool call
- it reconnects after Lightroom or the plugin restarts
- it never sends a write twice: when the reply to a write is lost, `get_write_result` tells later how it ended

## Configuration

Optional environment variables:

- `LIGHTROOM_SKIP_INSTALL=1` leaves the installed plugin as it is
- `LIGHTROOM_AUTO_LAUNCH=1` opens Lightroom automatically when the managed server starts
- `LIGHTROOM_ROOT=/custom/path` overrides the default Lightroom support directory during install
- `LIGHTROOM_MCP_READ_ONLY=1` hides every tool that changes something, and blocks those commands
- `LIGHTROOM_MCP_TOOLSETS=develop,masks` offers only these sets, plus `core`
- `LIGHTROOM_MCP_PORT_FILE=/custom/path` overrides where the server looks for the plugin
- `LIGHTROOM_FFMPEG=/custom/ffmpeg` overrides the ffmpeg used for videos
- `LIGHTROOM_VENV_DIR=/custom/venv/path` overrides the Python runtime location
- `LIGHTROOM_BOOTSTRAP_PYTHON=python3.12` chooses the Python executable used for venv creation

## Safety And Scope

- Python-side validation clamps or rejects invalid Develop settings before they reach Lightroom
- Lightroom writes happen through the Lightroom SDK, not direct `.lrcat` mutation
- The bridge is localhost-only, and the plugin refuses requests without its session token
- This project is intentionally local-first
- MIDI2LR can show a `Limits.lua ... 'lr_value' (a nil value)` alert when a photo opens in Develop. The alert comes from MIDI2LR, which reads the crop before Lightroom has loaded it. Close it, or disable MIDI2LR while an assistant works on many photos
- Snapshot-first is the recommended non-destructive edit pattern, but it is documentation guidance rather than a forced wrapper mode

## Testing

Unit tests run with plain `pytest`. They run the real plugin code in Lua against a
small fake Lightroom (`tests/fake_sdk.lua`).

GitHub runs them on Linux, macOS and Windows, with versions 1 and 2 of the `mcp` package.

Live tests run in a real Lightroom, open on a throwaway catalog with a raw file and a JPEG:

```bash
LIGHTROOM_LIVE_CATALOG=/path/to/test.lrcat pytest tests/test_live.py -v
```

With any other catalog open, nothing runs. The tests work on virtual copies that they make and
remove again. `LIGHTROOM_LIVE_AI=1` adds the AI tools, without generative credits.

## Packaging GitHub Releases

To build release bundles:

```bash
python3 scripts/package_release.py
```

That creates:

- a source zip for the repo
- a plugin zip containing `LightroomMCPCustom.lrplugin`
- the `.mcpb` extension for Claude Desktop

Homebrew release notes and packaging guidance live in [docs/DISTRIBUTION.md](docs/DISTRIBUTION.md).

## Limits

- Lightroom Classic only
- requires the plugin bundle to be installed locally
- live integration tests cannot run in generic CI because they need Lightroom

## Credits

- [4xiomdev](https://github.com/4xiomdev/lightroom-classic-mcp) wrote the original project.
- alpaniagu proposed the large-reply fix, clearing a rating, copying develop settings
  and setting GPS in upstream pull requests 5 to 8. This fork has its own version of each.
- kailin5 proposed pinning `mcp` and reporting settings that were not applied in upstream
  pull request 9.
- [Automaat/lightroom-mcp](https://github.com/Automaat/lightroom-mcp) is the source of several
  plugin parts. See [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## License

[MIT](LICENSE). The original project is © 4xiom, and parts of the plugin are © 2026 Marcin
Skalski, under the same license: see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
