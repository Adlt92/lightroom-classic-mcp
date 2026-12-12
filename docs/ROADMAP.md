# Roadmap

What this server does not do yet. The aim is to cover the current version of Lightroom
Classic as far as a plugin can, without giving up safety. Each item is marked:

- **SDK**: Lightroom offers a documented function.
- **Format**: possible only by writing settings Adobe does not document. It needs a check
  of the version, a read-back and a way back.
- **Own**: done by this server, outside Lightroom.

## 1. Solid ground

Done in 0.8.0: GitHub checks on three systems, a live test suite on a throwaway catalog, jobs in
the background, waiting for photos that AI work has locked, edit sessions, version 2 of the `mcp`
package. What is left:

- [ ] Jobs that go on after the assistant is closed (**Own**)

## 2. Masks and retouching

Done in 0.7.0: gradients, brushes, luminance, color and depth ranges, people and their parts,
landscape, adding, subtracting and intersecting parts, curves and precise colors, hiding,
renaming, duplicating, copying to other photos, deleting empty masks, opacity and deletion of
Remove spots. What is left:

- [ ] Color ranges with several samples: Lightroom 16.0.1 crashes when a plugin writes one
- [ ] Masks of one chosen person, or of one object. The stored format points at them by place (**Format**)
- [ ] Depth ranges checked on a photo with a depth map
- [ ] Find dust and propose spots (**Own**)

## 3. Develop

Done in 0.7.0: crop, straighten, Upright, profiles and their strength, ready curves, matching a
reference and evening out a series, comparing edits and presets, preset files in both directions,
process version, editing point colors, the user's usual values. What is left:

- [ ] Guided Upright with lines given by the assistant (**Format**)
- [ ] Match more than light and balance: contrast, saturation, colors of the shadows and highlights (**Own**)
- [ ] Choose the subject that counts when matching, such as skin (**Own**)

## 4. Catalog

Done in 0.7.0: renaming and moving collections, rules of smart collections, library filters and
sources, renaming keywords and synonyms, removing photos from the catalog, smart previews,
importing with presets, duplicates, missing files, metadata presets on import, copying metadata,
GPX tracks, private notes, the catalog report. What is left:

- [ ] Keyword sets; place names from GPS
- [ ] Duplicates that look alike but are different files (**Own**)
- [ ] Find the new place of missing files. The plugin cannot relink them: it would only say where they are (**Own**)

## 5. Output

Done in 0.7.0: publish services, export presets, watermarks, several exports at once, books with
bleed, crop marks, double pages and text, ICC profiles, print packages, web gallery, video,
Photoshop and other applications. What is left:

- [ ] Templates for Lightroom's Print and Slideshow modules, written as files (**Format**)
- [ ] A separate cover with its spine, as printing companies ask (**Own**)
- [ ] Videos cut on the beat of the music (**Own**)
- [ ] Sharpening for print in the files this server makes

## 6. Shooting and other systems

Done in 0.8.0: tethered shooting, a Windows installer, a Homebrew formula for this fork, an
extension for Claude Desktop. What is left:

- [ ] Tethered shooting checked with a camera
- [ ] The whole server checked with Lightroom for Windows
- [ ] Plugins for Claude Code and Codex, installed from this repository, then offered to their directories
- [ ] An entry in the MCP Registry, and settings to copy for Antigravity and OpenCode

## Out of reach of a plugin today

No function was found for these in Lightroom Classic 16.0.1:

- arranging or ordering a book in the Book module, changing a layout or printing in the Print module
- HDR and panorama merges
- naming people in the People view
- Lightroom's own Assisted Culling and its blemish correction
- clearing the history of a photo
- changing the capture time, deleting a keyword, finding the file of a missing photo again

Driving the screen could do some of them. It breaks easily and depends on the language of
Lightroom, so it is left out on purpose.
