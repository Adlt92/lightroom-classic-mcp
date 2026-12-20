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

## In progress

- Release 0.8.0: the new plugin still has to pass the live tests in Lightroom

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

- Plugins for Claude Code and Codex, installed from this repository
- An entry in the MCP Registry, and settings to copy for Antigravity and OpenCode
- Duplicates that look alike but are different files (**Own**)
- Saying where missing files are now. The plugin cannot relink them (**Own**)
- Matching more than light and balance: contrast, saturation, colors of the shadows and highlights (**Own**)
- A separate book cover with its spine, as printing companies ask (**Own**)
- Sharpening for print in the files this server makes (**Own**)
- Guided Upright with lines given by the assistant. Automaat/lightroom-mcp found how: write the lines, then let Develop compute (**Format**)
- Finding dust and tilted horizons, marked on the image, without changing anything (**Own**)
- Recovering the result of a write whose reply was lost, instead of only refusing to send it again
- Windows: import paths, and process versions shown in another language (fixed in Automaat/lightroom-mcp 0.29)
- Interactive screens in Claude (MCP Apps): a culling board, a before and after slider, a batch to check before it is applied

## Ideas

- Offering the plugins to the directories of Claude Code and Codex
- Jobs that go on after the assistant is closed (**Own**)
- Masks of one chosen person, or of one object. The stored format points at them by place (**Format**)
- Choosing the subject that counts when matching, such as skin (**Own**)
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
