# Architecture

`lightroom-classic-mcp` works well locally because the runtime is split into
three pieces with a clean boundary between them:

1. A Lightroom Classic plugin bundle in `plugin/LightroomMCPCustom.lrplugin`
2. A localhost bridge implemented inside Lightroom with `LrSocket`
3. A Python MCP server that exposes stable tools over stdio

The MCP layer should be thought of as two separate capabilities:

1. Lightroom-backed metadata and editing operations
2. direct file-path inspection that the agent can perform once Lightroom returns the original image path

## Why The Current Setup Is Reliable

### 1. Lightroom owns the catalog writes

The plugin executes mutations inside Lightroom itself, using the SDK and
catalog write gates. That avoids direct `.lrcat` mutation and keeps edits
inside the host application's supported transaction model.

### 2. The Python process never touches Lightroom internals directly

The Python side only speaks JSON over localhost sockets. That keeps the MCP
server simple, avoids application embedding, and makes reconnection logic much
easier to reason about.

It can still return Lightroom-provided absolute file paths so the agent can
inspect originals directly without forcing every visual check through an export.

### 3. The handshake is explicit

When the plugin bridge starts, it writes its ports and a random token into
`lightroom_mcp_custom_ports.json`, in the user's Lightroom support folder. The
Python bridge reads that file, connects, and checks the link with a ping. The
plugin refuses any request without the token, so a web page that finds the port
cannot drive Lightroom.

The plugin serves one client at a time. The bridge lets go after 15 idle seconds,
and waits up to 25 seconds when the plugin is busy with another session.

### 4. The managed startup script closes the reliability gap

`scripts/start_managed_server.sh` does three things:

1. refreshes the plugin install, unless told not to
2. optionally launches Lightroom if the user enabled auto-launch
3. launches the long-lived MCP server

The server does not wait for Lightroom. It connects on the first tool call, so a
client started before Lightroom keeps its tools for the whole session.

### 5. Validation happens before Lightroom writes

The Python side validates and clamps develop parameters before they reach the
plugin. That reduces bad writes, gives better error messages, and makes MCP
clients safer to use.

### 6. Writes are read back

Lightroom accepts unknown develop keys without an error. The plugin reads each
photo after a write and reports what was not kept. `DevelopKeys.lua` turns plain
names such as `Exposure` into the key of the photo's process version.

### 7. IDs belong to one catalog

The server remembers which catalog its photo IDs came from and sends it with each
request. The plugin refuses a write by ID when another catalog is open.

### 8. Develop work restores the view

`LrDevelopController` only acts on the photo open in Develop. `DevelopSession.lua`
opens each photo, checks that it is the active one, and puts back the module, the
source and the selection. Mask tools stay on the photo: the selected mask is part
of the view.

## Operational Lessons

The clean-install and packaging pass surfaced a few concrete lessons:

- multiple local checkouts can silently create path drift in MCP registration
- Claude `local` scope is project-scoped, so verification has to happen inside the repo
- auto-launching Lightroom from the MCP wrapper is convenient for demos but noisy in daily use
- version strings must be updated in the Lightroom plugin code, not just package metadata
- the project should be tested from a true fresh clone, not only from a long-lived working tree
- previews show the edited photo without writing a file, so export is only for final output
- the MCP should stay low-level and general-purpose; examples belong in docs rather than new opinionated workflow APIs

## Public Release Constraints

The current design is intentionally local-first:

- macOS and Windows
- Adobe Lightroom Classic only
- assumes the user can install a Lightroom plugin bundle
- assumes a local MCP client will launch the managed server

That is acceptable for an open-source release, but the install path has to be
documented clearly and tested as a fresh checkout, not just as a developer's
existing machine.

## Release Strategy

For public release, keep the architecture the same:

- do not split the plugin and Python server into separate repos yet
- do not replace the socket bridge
- do not add more runtime layers

The highest-value work is packaging and reliability:

- cleaner install instructions
- safer release scripts
- CI for unit tests
- optional live integration tests
- removal of local artifacts from source control
