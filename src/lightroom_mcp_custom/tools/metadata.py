"""Ratings, flags, text fields, GPS, keywords, rotation."""

from __future__ import annotations

from typing import Any

from ..runtime import call, call_on, tool
from ..validators import validate_pick_status, validate_rating

# Writing and reading back hundreds of photos takes a while.
WRITE_TIMEOUT_S = 120.0


async def _write(
    command: str, local_ids: list[int] | None, params: dict[str, Any] | None = None
) -> dict[str, Any]:
    return await call_on(command, local_ids, params, WRITE_TIMEOUT_S)


@tool("metadata")
async def get_photo_metadata(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Get the text fields, keywords and GPS position of one photo."""
    return await call_on("metadata.get_fields", local_ids)


@tool("metadata", write=True)
async def set_rating(rating: int, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Set the star rating, 0 to 5. 0 removes the stars."""
    return await _write("metadata.set_rating", local_ids, {"rating": validate_rating(rating)})


@tool("metadata", write=True)
async def set_label(label: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Set the color label: red, yellow, green, blue or purple. An empty string removes it.

    Any other text is written as a label name of the user's own label set.
    """
    return await _write("metadata.set_label", local_ids, {"label": label})


@tool("metadata", write=True)
async def set_pick_status(status: int, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Set the flag: 1 picked, 0 none, -1 rejected."""
    return await _write(
        "metadata.set_pick_status", local_ids, {"status": validate_pick_status(status)}
    )


@tool("metadata", write=True)
async def set_title(title: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Set the title."""
    return await _write("metadata.set_title", local_ids, {"title": title})


@tool("metadata", write=True)
async def set_caption(caption: str, local_ids: list[int] | None = None) -> dict[str, Any]:
    """Set the caption."""
    return await _write("metadata.set_caption", local_ids, {"caption": caption})


@tool("metadata", write=True)
async def set_photo_metadata(
    fields: dict[str, str], local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Set several text fields at once. An empty string clears a field.

    Fields: title, caption, headline, creator, copyright, alt_text, sublocation, city,
    state_province, country, iso_country_code, instructions, job_identifier, source.
    """
    if not fields:
        raise ValueError("fields cannot be empty")
    return await _write("metadata.set_fields", local_ids, {"fields": fields})


@tool("metadata", write=True)
async def set_gps(
    latitude: float | None = None,
    longitude: float | None = None,
    altitude: float | None = None,
    clear: bool = False,
    local_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Set the GPS position in decimal degrees, or remove it with clear=True."""
    if not clear and (latitude is None or longitude is None):
        raise ValueError("latitude and longitude are required, unless clear=True")
    return await _write(
        "metadata.set_gps",
        local_ids,
        {"latitude": latitude, "longitude": longitude, "altitude": altitude, "clear": clear},
    )


@tool("metadata")
async def list_keywords(filter: str | None = None, limit: int = 500) -> dict[str, Any]:
    """List the catalog's keywords as "Parent > Child" paths."""
    return await call("metadata.list_keywords", {"filter": filter, "limit": limit}, 60.0)


def _keywords(keywords: list[str]) -> list[str]:
    if not keywords:
        raise ValueError("keywords cannot be empty")
    return [str(keyword) for keyword in keywords]


@tool("metadata", write=True)
async def add_keywords(keywords: list[str], local_ids: list[int] | None = None) -> dict[str, Any]:
    """Add keywords, creating them if needed. "A > B > C" makes nested keywords."""
    return await _write("metadata.add_keywords", local_ids, {"keywords": _keywords(keywords)})


@tool("metadata", write=True)
async def remove_keywords(
    keywords: list[str], local_ids: list[int] | None = None
) -> dict[str, Any]:
    """Remove keywords from photos. The keywords stay in the catalog.

    A plain name matches at any level; "A > B" matches only that path.
    """
    return await _write("metadata.remove_keywords", local_ids, {"keywords": _keywords(keywords)})


@tool("metadata", write=True)
async def rotate_left(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Rotate photos 90 degrees counterclockwise."""
    return await _write("metadata.rotate_left", local_ids)


@tool("metadata", write=True)
async def rotate_right(local_ids: list[int] | None = None) -> dict[str, Any]:
    """Rotate photos 90 degrees clockwise."""
    return await _write("metadata.rotate_right", local_ids)
