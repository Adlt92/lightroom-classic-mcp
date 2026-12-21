# Roadmap

The aim is to cover the current version of Lightroom Classic as far as a plugin can, without
giving up safety. This page works like a kanban board, also shown on
[GitHub](https://github.com/users/Adlt92/projects/1): each item sits in one column and moves up.

| Column | Meaning |
| --- | --- |
| [In production](#in-production) | In the latest release, 0.7.0 |
| [Finished](#finished) | On `main`, and waiting for the 0.8.0 release |
| [In progress](#in-progress) | Being worked on now |
| [Blocked](#blocked) | Waits for something this project cannot do alone |
| [To do](#to-do) | Decided, and possible today |
| [Ideas](#ideas) | Maybe one day: the value or the method is not certain |

Where it helps, an item says how it would be done. **SDK**: Lightroom offers a documented function.
**Format**: only by writing settings Adobe does not document, so it needs a check of the version, a
read-back and a way back. **Own**: done by this server, outside Lightroom.

## In production

- **See and choose**: previews with the edits, reviews, search, measurements, bursts and culling suggestions
- **Develop**: every setting, crop, Upright, profiles, curves, snapshots, presets and preset files, comparisons, matching a series, usual values
- **Masks**: gradients, brushes, color, luminance and depth ranges, subject, sky, background, people and their parts, landscape; adding, subtracting and intersecting; copying to other photos
- **AI**: Denoise, Raw Details, Super Resolution, reflections, passers-by, lens blur, point color, Remove spots
- **Metadata**: stars, flags, labels, keywords and synonyms, text fields, GPS and GPX tracks, private notes
- **Catalog**: collections, smart collections, virtual copies, import, filters, report, duplicates, missing files, smart previews, removing photos
- **Output**: exports and export presets, contact sheets, prints at exact sizes, photo books, web galleries, slideshows, videos, ICC profiles, publish services, Photoshop

## Finished

- Jobs in the background, with progress and cancel
- Edit sessions: before and after, then keep or go back
- Waiting for photos that AI work has locked
- Tethered shooting: start, trigger, stop
- Extension for Claude Desktop, on macOS and Windows
- Windows installer for Claude Code and Codex
- Homebrew formula for this fork: it works once 0.8.0 is released
- Versions 1 and 2 of the `mcp` package
- Tests on Linux, macOS and Windows, and a live test suite on a throwaway catalog
- Plugins for Claude Code and Codex, installed from this repository, with a skill on how to work
- An entry for the MCP Registry, and settings to copy for OpenCode and Antigravity
- Installing without a clone: the Python package carries the Lightroom plugin (`uvx`)
- Look-alike photos, whatever their file, size or date (**Own**)
- Where missing files went, searched by name and size in given folders (**Own**)
- Matching contrast and saturation, besides light and balance (**Own**)
- Book covers with their spine, worked out from the number of pages (**Own**)
- Sharpening for matte or glossy paper in books, contact sheets and prints (**Own**)
- Guided Upright with lines given by the assistant (**Format**, found by Automaat/lightroom-mcp)
- Dust spots circled on the image, and tilted horizons measured (**Own**)
- How a write ended when its reply was lost (`get_write_result`)
- Windows: files given with / are imported and found. Process versions are read as numbers here, so other languages do not matter
- Masks written only in the versions where they were tested: 15.0 to 16.1
- Masks on photos that are out of sight in Lightroom: they get their ID at once
- Denoise on JPEG, new in Lightroom 16.1
- Screens in the conversation (MCP Apps): culling board, before and after slider, series check

## In progress

- Release 0.8.0: the new plugin still has to pass the live tests in Lightroom, Guided Upright and
  the outcome of lost writes included

## Blocked

| Item | Waits for |
| --- | --- |
| Color ranges with several samples | Adobe: Lightroom 16.0.1 crashes when a plugin writes one |
| Tethered shooting, checked for real | A connected camera |
| The whole server, checked on Windows | A Windows computer with Lightroom |
| Depth ranges, checked for real | A photo with a depth map |
| Publish services, checked for real | A configured publish service |
| Photoshop, checked for real | A computer with Photoshop |
| GitHub tests at every push | Workflows on this fork: so far they only start by hand |
| The Codex plugin, checked for real | Codex on this computer; its documentation shows plugins with remote servers only |
| The screens, checked in Claude | A Claude app that shows MCP Apps from a local server |
| The MCP Registry entry, published | The 0.8.0 release, then signing in to the registry with GitHub |

No function for plugins was found for these in Lightroom Classic 16.0.1:

- arranging or ordering a book in the Book module, changing a layout or printing in the Print module
- HDR and panorama merges
- naming people in the People view
- Lightroom's own Assisted Culling and its blemish correction
- clearing the history of a photo
- changing the capture time, deleting a keyword, finding the file of a missing photo again

Driving the screen could do some of them. It breaks easily and depends on the language of
Lightroom, so it is left out on purpose.

## To do

- Copied color-range samples on turned photos: check that they keep their place, as Automaat/lightroom-mcp found they may not (**Format**)
- HDR settings: say in the tools that they are written without a check of the rendered result

## Ideas

- Offering the plugins to the directories of Claude Code and Codex
- Jobs that go on after the assistant is closed (**Own**)
- Masks of one chosen person, or of one object. The stored format points at them by place (**Format**)
- Choosing the subject that counts when matching, such as skin (**Own**)
- Matching the colors of the shadows and highlights too (**Own**)
- Place names from GPS
- Keyword sets: no function was found for them so far
- Templates for Lightroom's Print and Slideshow modules, written as files (**Format**)
- Videos cut on the beat of the music (**Own**)
- Visual search with an AI model on the computer: "find the sunsets" (**Own**)
- Ranking the sharpness of bursts with that model (**Own**)
- Guided workflows: proofs for a client with their favorites, quality checks of exports with ExifTool
- Measurements in a named region of an image (**Own**)
- A catalog audit, page by page (**Own**)
- A link with Immich (**Own**)
