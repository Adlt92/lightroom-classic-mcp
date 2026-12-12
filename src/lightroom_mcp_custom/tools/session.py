"""An edit session: photos as they were, before and now side by side, keep or go back."""

from __future__ import annotations

import time
from contextvars import Token
from dataclasses import dataclass, field
from typing import Any

from ..bridge import PINNED_CATALOG
from ..previews import preview
from ..runtime import call, call_on, each_photo, open_catalog, targets, text, tool
from ..sdk import Image
from .look import _settings, _sheet

_MAX_PHOTOS = 30
_MAX_SHOWN = 4
# Lightroom fills these again by itself.
_DERIVED = ("AutoBrightness", "AutoContrast", "AutoExposure", "AutoShadows")


@dataclass
class Session:
    name: str
    catalog: str
    snapshots: dict[int, Any]
    before: dict[int, dict[str, Any]] = field(default_factory=dict)
    pictures: dict[int, bytes] = field(default_factory=dict)


_current: Session | None = None


def _open() -> tuple[Session, Token[str | None]]:
    if _current is None:
        raise ValueError(
            "no edit session is open. If the assistant was restarted, the photos still have their "
            "snapshot \"Before ...\": see list_snapshots and apply_snapshot."
        )
    return _current, PINNED_CATALOG.set(_current.catalog)


def _changed(before: dict[str, Any], now: dict[str, Any]) -> list[str]:
    return sorted(
        key
        for key in set(before) | set(now)
        if key not in _DERIVED and (before.get(key) or None) != (now.get(key) or None)
    )


@tool("develop", write=True)
async def start_edit_session(
    local_ids: list[int] | None = None, replace: bool = False
) -> dict[str, Any]:
    """Keep photos as they are now, before editing them in several steps. 30 at most.

    Saves a snapshot of each, named after the time, so the user can also go back by hand.
    Then edit with any tool, look with show_edit_session, and finish with end_edit_session.
    replace=True forgets the session that was open, and keeps its edits.
    """
    global _current
    if _current is not None and not replace:
        raise ValueError(
            f"the session of photos {sorted(_current.snapshots)} is still open: end it, or pass replace=true"
        )
    ids = await targets(local_ids)
    if len(ids) > _MAX_PHOTOS:
        raise ValueError(f"a session takes at most {_MAX_PHOTOS} photos")
    name = time.strftime("Before %Y-%m-%d %H:%M:%S")
    catalog = await open_catalog()
    made = await call_on("develop.create_snapshot", ids, {"name": name}, 120.0)
    session = Session(
        name, catalog, {item["local_id"]: item["snapshot_id"] for item in made["snapshots"]}
    )
    for photo in session.snapshots:
        session.before[photo] = await _settings(photo)
        if len(session.pictures) < _MAX_SHOWN:
            session.pictures[photo] = await preview(photo)
    _current = session
    return {
        "local_ids": list(session.snapshots), "snapshot_name": name,
        "failures": made["failures"], "missing_ids": made["missing_ids"],
    }  # fmt: skip


@tool("develop", structured_output=False)
async def show_edit_session(local_ids: list[int] | None = None) -> list[Any]:
    """Show photos of the edit session before and now, with the settings that changed.

    Shows the first 4 photos of the session, or those of local_ids.
    """
    session, token = _open()
    try:
        ids = local_ids or list(session.snapshots)
        if unknown := [photo for photo in ids if photo not in session.snapshots]:
            raise ValueError(f"not in this session: {unknown}")
        out: list[Any] = []
        for photo in ids[:_MAX_SHOWN]:
            changed = _changed(session.before[photo], await _settings(photo))
            before = session.pictures.get(photo)
            if before is None:
                out.append(f"Photo {photo}: no picture was kept from before, only the first {_MAX_SHOWN} have one.")
            elif changed:
                now = await preview(photo, stale=before)
                out.append(Image(data=_sheet([(f"{photo} before", before), ("Now", now)]), format="jpeg"))
            out.append(f"Photo {photo} changed: {', '.join(changed) or 'nothing'}.")
        if len(ids) > _MAX_SHOWN:
            out.append(f"Not shown: {ids[_MAX_SHOWN:]}")
        return out
    finally:
        PINNED_CATALOG.reset(token)


@tool("develop", write=True)
async def end_edit_session(
    keep: bool, save_as: str | None = None, local_ids: list[int] | None = None
) -> dict[str, Any]:
    """End the edit session: keep=True keeps the edits, keep=False puts the photos back.

    save_as saves the result as a snapshot first. local_ids only treats some photos and
    leaves the session open for the others. The snapshots from before stay on the photos.
    """
    global _current
    session, token = _open()
    try:
        ids = local_ids or list(session.snapshots)
        if unknown := [photo for photo in ids if photo not in session.snapshots]:
            raise ValueError(f"not in this session: {unknown}")
        done: dict[str, Any] = {"kept": keep}
        if save_as:
            made = await call_on(
                "develop.create_snapshot", ids, {"name": text(save_as, "save_as")}, 120.0
            )
            done["saved_as"] = made["snapshot_name"]
        ended = ids
        if not keep:

            async def put_back(photo: int) -> dict[str, Any]:
                if _changed(session.before[photo], await _settings(photo)):
                    await call(
                        "develop.apply_snapshot",
                        {"local_ids": [photo], "snapshot_id": session.snapshots[photo]},
                        120.0,
                    )
                left = _changed(session.before[photo], await _settings(photo))
                return {"restored": not left, **({"still_different": left} if left else {})}

            done |= await each_photo(ids, put_back)
            ended = [item["local_id"] for item in done["photos"]]
        for photo in ended:
            del session.snapshots[photo]
        if not session.snapshots:
            _current = None
        return {**done, "still_open": list(session.snapshots)}
    finally:
        PINNED_CATALOG.reset(token)
