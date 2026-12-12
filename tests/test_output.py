"""Books, contact sheets, slideshows and export presets."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pytest
from PIL import Image
from PIL.PdfParser import PdfParser

from lightroom_mcp_custom import export_presets, images, layouts, runtime
from lightroom_mcp_custom.server import mcp


class ExportingBridge:
    """A Lightroom that only exports: one plain picture per photo, photo 9 fails."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def send_command(self, command: str, params: Any = None, timeout_s: Any = None) -> Any:
        self.sent.append((command, params))
        if command == "metadata.get_fields":
            number = params["local_ids"][0]
            photo = {"file_name": f"photo{number}.jpg", "capture_time": "2026-03-01T10:00:00"}
            return {"photo": photo, "fields": {"title": f"<b>Été {number}"}}
        if command != "catalog.export_photos":
            return {}
        ids = params.get("local_ids") or [3, 1, 2]
        files = []
        for number in sorted(i for i in ids if i != 9):
            path = Path(params["destination"]) / f"{number}.jpg"
            size = (600, 400) if number % 2 else (400, 600)
            Image.new("RGB", size, (number * 20, 90, 160)).save(path)
            files.append({"local_id": number, "path": str(path)})
        failed = [{"local_id": 9, "error": "offline"}] if 9 in ids else []
        return {
            "exported_files": files, "failed_files": failed, "skipped_ids": [], "missing_ids": []
        }


@pytest.fixture
def lr(monkeypatch: pytest.MonkeyPatch) -> ExportingBridge:
    bridge = ExportingBridge()
    monkeypatch.setattr(runtime, "bridge", bridge)
    return bridge


async def use(name: str, **arguments: Any) -> Any:
    return (await mcp.call_tool(name, arguments))[1]


def pdf_pages(path: str) -> int:
    with PdfParser(path) as document:
        return len(document.pages)


async def test_contact_sheet(lr: ExportingBridge, tmp_path: Path) -> None:
    target = str(tmp_path / "new" / "sheet.pdf")
    asked = {"destination": target, "local_ids": [1, 2, 3, 4, 5], "columns": 2, "rows": 2, "dpi": 72}
    made = await use("create_contact_sheet", **asked, title="Concert")
    assert (made["pages"], made["photos"], made["files"]) == (2, 5, [target])
    assert pdf_pages(target) == 2
    again = await use("create_contact_sheet", **asked)
    assert again["files"] == [str(tmp_path / "new" / "sheet 2.pdf")]
    # The exported copies are gone.
    folder = next(params for name, params in lr.sent if name == "catalog.export_photos")
    assert not Path(folder["destination"]).exists()


async def test_prints_without_border(lr: ExportingBridge, tmp_path: Path) -> None:
    made = await use(
        "create_contact_sheet", destination=str(tmp_path / "p.jpg"), local_ids=[1, 3], columns=1,
        rows=1, paper="10x15", landscape=True, margin_mm=0, captions="none", dpi=100,
    )
    assert [Path(path).name for path in made["files"]] == ["p.jpg", "p-2.jpg"]
    with Image.open(made["files"][0]) as page:
        assert page.size == (591, 394)
        assert max(page.getpixel((2, 200))) < 250  # the photo reaches the edge


async def test_book(lr: ExportingBridge, tmp_path: Path) -> None:
    made = await use(
        "create_photo_book", destination=str(tmp_path / "b.pdf"), pages=[[4], [1, 2, 9], [9]],
        title="Yeu", subtitle="2025", cover_id=3, dpi=72, captions="title",
    )
    # Cover, then two pages: the third only held the photo that failed.
    assert (made["pages"], made["photos"]) == (3, 3)
    assert made["failed_files"] == [{"local_id": 9, "error": "offline"}]
    with pytest.raises(Exception, match="1 to 6 photos"):
        await use("create_photo_book", destination=str(tmp_path / "c.pdf"), pages=[[]])
    with pytest.raises(Exception, match="full path"):
        await use("create_photo_book", destination="c.pdf")


async def test_slideshow_is_one_safe_file(lr: ExportingBridge, tmp_path: Path) -> None:
    music = tmp_path / "song.mp3"
    music.write_bytes(b"ID3")
    made = await use(
        "create_slideshow", destination=str(tmp_path / "s.html"), local_ids=[2, 1],
        title="A & B", captions="title", music=str(music),
    )
    page = Path(made["file"]).read_text()
    assert page.count("<figure>") == 2 and "data:audio/mpeg;base64,SUQz" in page
    assert "A &amp; B" in page and "&lt;b&gt;Été 2" in page and "<b>Été" not in page
    assert page.index("Été 2") < page.index("Été 1")
    assert "http" not in page


def test_arranged_photos_stay_whole_and_apart() -> None:
    for ratios in ([1.5], [1.5, 0.67], [0.67, 1.5, 1.5], [1.5] * 6, [0.5, 2.5, 1, 1]):
        for text in (0, 20):
            boxes = layouts.arrange(ratios, 1000, 700, 10, text)
            assert len(boxes) == len(ratios)
            for (left, top, width, height), ratio in zip(boxes, ratios):
                assert left >= -0.01 and top >= -0.01
                assert left + width <= 1000.01 and top + height <= 700.01
                assert width / (height - text) == pytest.approx(ratio, rel=0.01)
            for i, a in enumerate(boxes):
                for b in boxes[i + 1 :]:
                    apart_x = a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                    apart_y = a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1]
                    assert apart_x or apart_y


def test_every_photo_gets_one_page() -> None:
    for count in range(1, 40):
        for per_page in range(1, 7):
            pages = layouts.paginate(count, per_page)
            assert [i for page in pages for i in page] == list(range(count))
            assert max(map(len, pages)) <= per_page


PRESET = """s = {
	id = "X",
	title = "Web",
	type = "Export",
	value = {
		exportServiceProvider = "%s",
		export_destinationType = "specificFolder",
		export_destinationPathPrefix = "/Volumes/%s/d\\195\\169p\\244t",
		format = "JPEG",
		jpeg_quality = 0.9,
		size_doConstrain = false,
		markedPresets = {
		},
	},
	version = 0,
}
"""


def test_export_presets_are_read_not_run(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LIGHTROOM_EXPORT_PRESETS", str(tmp_path))
    (tmp_path / "web.lrtemplate").write_text(PRESET % ("com.adobe.ag.export.file", "SSD"))
    (tmp_path / "bad.lrtemplate").write_text('s = os.execute("touch /tmp/no")')
    presets, unreadable = export_presets.load()
    assert unreadable == ["bad.lrtemplate"]
    assert presets[0]["destination"].startswith("/Volumes/SSD/dé")
    found = export_presets.find("web")
    assert found["settings"]["LR_jpeg_quality"] == 0.9
    assert found["settings"]["LR_size_doConstrain"] is False
    with pytest.raises(ValueError, match="Saved in Lightroom: Web"):
        export_presets.find("nope")
    (tmp_path / "web.lrtemplate").write_text(PRESET % ("com.flickr", "SSD"))
    with pytest.raises(ValueError, match="another service"):
        export_presets.find("Web")


def test_starting_points() -> None:
    def advice(color: int, **settings: float) -> dict[str, Any]:
        out = io.BytesIO()
        Image.new("RGB", (300, 200), (color,) * 3).save(out, "JPEG")
        found = images.starting_points(images.measure(out.getvalue()), settings)
        return {key: value for item in found for key, value in item["settings"].items()}

    assert advice(40, Exposure2012=0.5)["Exposure"] == 1.5
    assert advice(200)["Exposure"] < 0
    assert advice(255, Highlights2012=-80)["Highlights"] == -100
    assert "Exposure" not in advice(120)
