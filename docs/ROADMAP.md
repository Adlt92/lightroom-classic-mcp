# Roadmap

What this server does not do yet. The aim is to cover the current version of Lightroom
Classic as far as a plugin can, without giving up safety. Each item is marked:

- **SDK**: Lightroom offers a documented function.
- **Format**: possible only by writing settings Adobe does not document. It needs a check
  of the version, a read-back and a way back.
- **Own**: done by this server, outside Lightroom.

## 1. Solid ground

- [ ] Live checks never made: HDR, lens profiles, Raw Details, Super Resolution, switching catalogs, deletions
- [ ] Automatic checks on GitHub at every push
- [ ] A live test suite that runs on a throwaway catalog and puts everything back
- [ ] Jobs in the background with progress and cancel, for long exports and AI work (**Own**)
- [ ] Wait for photos that background AI work has locked (**SDK** 15.3)
- [ ] An edit session: baseline, before and after images, accept or restore (**Own**)
- [ ] Move to version 2 of the `mcp` package

## 2. Masks and retouching

- [ ] Linear and radial gradients, brushes (**Format**)
- [ ] People, their parts, and landscape masks (**Format**)
- [ ] Luminance, color and depth ranges with chosen values (**Format**)
- [ ] Add, subtract and intersect any two mask parts; rename, copy and hide masks
- [ ] Curves and point color inside a mask (**SDK**)
- [ ] The same mask on many photos, recomputed for each (**Format**)
- [ ] Edit and delete Remove spots, find dust (**SDK** for existing spots)
- [ ] Delete empty masks (**SDK** 14.0)

## 3. Develop

- [ ] Crop to a ratio, straighten, Upright, with named tools (**SDK**)
- [ ] Choose a color profile, and its strength
- [ ] Curve tools per channel with ready shapes; parametric curve
- [ ] Match the look of a reference photo, not only copy its sliders (**Own**)
- [ ] Even out exposure and white balance over a series (**Own**)
- [ ] Compare two presets, or a photo and a preset; preview a preset before applying it
- [ ] Show presets made here in the Presets panel; export and import preset files
- [ ] Change the process version; edit, list and remove point colors
- [ ] Learn from the user's own edits: usual values by camera and ISO (**Own**)

## 4. Catalog

- [ ] Rename and move collections; change the rules of a smart collection (**SDK**)
- [ ] Quick Collection, target collection, library filters (**SDK**)
- [ ] Rename keywords, synonyms, keyword sets; remove a whole branch
- [ ] Remove photos from the catalog, never from the disk (**SDK** 14.3)
- [ ] Build and delete smart previews (**SDK**)
- [ ] Import with a preset, metadata and a target collection; import by the settings used last (**SDK**)
- [ ] Find duplicates over the whole catalog; missing files (**Own**)
- [ ] Metadata presets, copyright on a batch, capture time, place names from GPS, GPX tracks
- [ ] Keywords and captions written from what the assistant sees, for the user to accept (**Own**)
- [ ] Private notes and scores from a culling session (**SDK**)
- [ ] Catalog report: cameras, lenses, focal lengths, ratings by year (**Own**)

## 5. Output

- [ ] Publish services: list, fill and publish collections (**SDK**)
- [ ] Create export presets; watermark; several sizes in one go
- [ ] Book: bleed and crop marks, full-bleed and double pages, text pages, print profiles (**Own**)
- [ ] Print: packages with several sizes on a sheet, ICC profile, print sharpening (**Own**)
- [ ] Templates for Lightroom's Print and Slideshow modules, written as files (**Format**)
- [ ] Slideshow as a video, with slow zooms and cuts on the beat (**Own**)
- [ ] Web gallery (**Own**)
- [ ] Hand a photo to Photoshop and bring it back

## 6. Shooting and other systems

- [ ] Tethered shooting: start, trigger, stop (**SDK**)
- [ ] Windows installer, Homebrew formula for this fork, one-click Claude Desktop bundle

## Out of reach of a plugin today

No function was found for these in Lightroom Classic 16.0.1:

- arranging or ordering a book in the Book module, changing a layout or printing in the Print module
- HDR and panorama merges
- naming people in the People view
- Lightroom's own Assisted Culling and its blemish correction
- clearing the history of a photo

Driving the screen could do some of them. It breaks easily and depends on the language of
Lightroom, so it is left out on purpose.
