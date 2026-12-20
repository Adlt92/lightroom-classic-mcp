"""Dust spots and tilted lines, found on pictures made for the test."""

from __future__ import annotations

import io
import json
import random
from typing import Any

import pytest
from conftest import shown, use
from PIL import Image, ImageDraw, ImageFilter

from lightroom_mcp_custom import flaws
from lightroom_mcp_custom.tools import flaws as tools


def jpeg(picture: Image.Image) -> bytes:
    out = io.BytesIO()
    picture.save(out, "JPEG", quality=95)
    return out.getvalue()


def sky(specks: list[tuple[float, float]]) -> bytes:
    """A smooth sky with a little grain, dark specks, a wire and a busy bottom."""
    width, height = 1800, 1200
    picture = Image.linear_gradient("L").resize((width, height)).point(lambda v: 150 + v // 4)
    picture = Image.merge("RGB", (picture.point(lambda v: v - 40), picture.point(lambda v: v - 10), picture))
    draw = ImageDraw.Draw(picture)
    for x, y in specks:
        r = 6
        draw.ellipse((x * width - r, y * height - r, x * width + r, y * height + r), fill=(110, 135, 150))
    draw.line((100, 300, 1700, 330), fill=(60, 60, 60), width=3)  # a wire, not dust
    rng = random.Random(4)
    for _ in range(4000):  # trees at the bottom: busy, so never dust
        x, y = rng.randrange(width), rng.randrange(950, height)
        draw.ellipse((x, y, x + 5, y + 5), fill=(rng.randrange(20, 90),) * 3)
    picture = picture.filter(ImageFilter.GaussianBlur(1.2))
    grain = Image.effect_noise((width, height), 3).convert("RGB")
    return jpeg(Image.blend(picture, grain, 0.04))


def test_dust_is_found_on_the_sky_only() -> None:
    specks = [(0.2, 0.15), (0.55, 0.4), (0.8, 0.6)]
    found = flaws.find_dust(sky(specks), edge=1800)
    assert len(found) == 3
    for spot, (x, y) in zip(sorted(found, key=lambda s: s.x), specks):
        assert spot.x == pytest.approx(x, abs=0.01) and spot.y == pytest.approx(y, abs=0.01)
    assert flaws.find_dust(sky([]), edge=1800) == []
    marked = flaws.mark_spots(sky(specks), found)
    assert Image.open(io.BytesIO(marked)).width == 1400


@pytest.mark.parametrize("angle", [-3.0, 0.0, 1.5])
def test_a_tilted_horizon_is_measured(angle: float) -> None:
    picture = Image.new("RGB", (2400, 1600), (170, 200, 235))
    ImageDraw.Draw(picture).rectangle((0, 800, 2400, 1600), fill=(60, 80, 50))
    turned = picture.rotate(angle, resample=Image.Resampling.BICUBIC).crop((500, 400, 1900, 1200))
    tilt = flaws.measure_tilt(jpeg(turned))
    assert tilt.horizontal == pytest.approx(angle, abs=0.2)
    assert tilt.horizontal_confidence > 0.8


def test_leaning_walls_are_measured() -> None:
    picture = Image.new("RGB", (2400, 1600), (200, 200, 200))
    draw = ImageDraw.Draw(picture)
    for left in range(600, 1800, 300):
        draw.rectangle((left, 0, left + 120, 1600), fill=(70, 60, 50))
    turned = picture.rotate(2, resample=Image.Resampling.BICUBIC).crop((500, 400, 1900, 1200))
    tilt = flaws.measure_tilt(jpeg(turned))
    assert tilt.vertical == pytest.approx(2, abs=0.2)


def test_no_lines_means_little_confidence() -> None:
    noise = Image.effect_noise((900, 600), 40).convert("RGB")
    tilt = flaws.measure_tilt(jpeg(noise.filter(ImageFilter.GaussianBlur(2))))
    assert tilt.horizontal_confidence < 0.5 and tilt.vertical_confidence < 0.5


async def test_the_tools(lr: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    picture = Image.new("RGB", (2400, 1600), (170, 200, 235))
    ImageDraw.Draw(picture).rectangle((0, 800, 2400, 1600), fill=(60, 80, 50))
    horizon = jpeg(picture.rotate(2, resample=Image.Resampling.BICUBIC).crop((500, 400, 1900, 1200)))
    pictures = {1: horizon, 2: sky([(0.3, 0.3)])}

    async def preview(local_id: int, size: int = 700, **_: Any) -> bytes:
        return pictures[local_id]

    monkeypatch.setattr(tools, "preview", preview)
    lr.run("world.photos[1].settings.CropAngle = 1")
    measured = await use("measure_tilt", local_id=1)
    assert measured["horizon_degrees"] == pytest.approx(2, abs=0.2)
    # Already turned a degree the other way: the crop goes to one degree clockwise.
    assert measured["straighten"]["angle"] == pytest.approx(1, abs=0.2)
    blocks = await shown("find_dust_spots", local_id=2)
    assert [block.type for block in blocks] == ["text", "image"]
    assert json.loads(blocks[0].text)["spot_count"] == 1
