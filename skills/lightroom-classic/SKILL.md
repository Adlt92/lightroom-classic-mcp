---
name: lightroom-classic
description: Edit, sort, caption and export photos in Adobe Lightroom Classic through the lightroom-classic tools. Use when the user talks about their Lightroom photos, catalog, presets, masks, books or prints.
---

# Working in Lightroom Classic

Lightroom Classic must be open. After the first installation or an update, the user quits and
reopens it once, so that it loads the plugin. `lightroom_status` says whether it is ready.

## Look, change, look again

1. `get_photo_previews` shows the photos as Lightroom renders them, RAW files included.
2. `get_develop_settings`, then one `apply_develop_settings` with several sliders.
3. `get_photo_previews` again, to judge the result with your own eyes.

Before a large change, `create_snapshot` or `start_edit_session` gives the user a way back.

## Ask first

- Propose ratings, flags, keywords and captions as a list, and write them once the user agrees.
- Ask before any call that needs `confirm=true`, and before `remove_distracting_people` with
  `apply=true`: it can use the user's Adobe generative credits.
- When a write says its outcome is unknown, `get_write_result` tells how it ended. Never send
  it again blindly.

## Long work

`start_job` runs an export, AI work or a book in the background. `get_job` tells how far it is.

## Printing

`create_photo_book`, `create_book_cover`, `create_contact_sheet` and `create_print_package`
make PDF files. Use the bleed and color profile the printing company asks for, and
`print_sharpening` for its paper.
