"""Books, contact sheets, slideshows and export presets."""

from __future__ import annotations

import io
import sys
from pathlib import Path
from typing import Any

import pytest
from conftest import use
from PIL import Image, ImageCms
from PIL.PdfParser import PdfParser

from lightroom_mcp_custom import export_presets, images, layouts, runtime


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
    page = Path(made["file"]).read_text(encoding="utf-8")
    assert page.count("<figure>") == 2 and "data:audio/mpeg;base64,SUQz" in page
    assert "A &amp; B" in page and "&lt;b&gt;Été 2" in page and "<b>Été" not in page
    assert page.index("Été 2") < page.index("Été 1")
    assert "http" not in page


async def test_book_for_a_printer(lr: ExportingBridge, tmp_path: Path) -> None:
    pages = [
        {"text": "Yeu\n\nÉté 2025"}, {"photos": [1], "layout": "spread"}, {},
        {"photos": [2, 3], "text": "Deux amis"}, {"photos": [2], "layout": "full", "focus": [0, 0]},
    ]  # fmt: skip
    asked = {"destination": str(tmp_path / "b.pdf"), "paper": "A5", "dpi": 72}
    made = await use("create_photo_book", pages=pages, bleed_mm=3, crop_marks=True, **asked)
    assert made["pages"] == 6
    exported = next(params for name, params in lr.sent if name == "catalog.export_photos")
    assert exported["long_edge"] == 2 * round(216 * 72 / 25.4)
    with pytest.raises(Exception, match="on the right"):
        await use("create_photo_book", pages=[{"photos": [1], "layout": "spread"}], **asked)
    for wrong in ({"photos": [1], "typo": 1}, {"photos": [1, 2], "layout": "full"}, [1] * 7, "x"):
        with pytest.raises(Exception, match="page 1"):
            await use("create_photo_book", pages=[wrong], **asked)


def test_a_spread_meets_at_the_fold(tmp_path: Path) -> None:
    path = tmp_path / "ramp.png"
    Image.linear_gradient("L").rotate(90).resize((800, 200)).convert("RGB").save(path)
    page = layouts.Page(100, 50, dpi=72, bleed=5)
    left, right = layouts.book([layouts.Photo(path)], page, [layouts.Leaf((0,), "spread")])
    bleed = page.px(5)
    assert left.size == right.size == page.blank().size
    a = left.getpixel((left.width - bleed, 50))[0]
    assert a == pytest.approx(right.getpixel((bleed, 50))[0], abs=2)


async def test_print_package(lr: ExportingBridge, tmp_path: Path) -> None:
    made = await use(
        "create_print_package", destination=str(tmp_path / "id.jpg"), local_ids=[1],
        sizes=["10x15", *["3.5x4.5"] * 4], dpi=100,
    )  # fmt: skip
    assert (made["pages"], made["prints"]) == (1, 5)
    with pytest.raises(Exception, match="larger than the paper"):
        await use(
            "create_print_package", destination=str(tmp_path / "x.pdf"), local_ids=[1], sizes=["40x50"]
        )


def test_packed_prints_stay_apart() -> None:
    sizes = [(150, 100), (90, 130), (45, 35), (45, 35), (200, 180), (60, 60)] * 3
    pages = layouts.pack(sizes, 210, 297, 3)
    assert sorted(item[0] for page in pages for item in page) == list(range(len(sizes)))
    for page in pages:
        for i, (index, left, top, width, height) in enumerate(page):
            assert {width, height} == set(sizes[index])
            assert left + width <= 210 and top + height <= 297
            for _, left2, top2, width2, height2 in page[i + 1 :]:
                apart = left + width <= left2 or left2 + width2 <= left
                assert apart or top + height <= top2 or top2 + height2 <= top


async def test_printer_colors(lr: ExportingBridge, tmp_path: Path) -> None:
    profile = tmp_path / "Paper.icc"
    profile.write_bytes(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    made = await use(
        "create_contact_sheet", destination=str(tmp_path / "s.jpg"), local_ids=[1, 2], dpi=72,
        icc_profile=str(profile),
    )  # fmt: skip
    with Image.open(made["files"][0]) as page:
        assert page.info["icc_profile"] == profile.read_bytes()
    sent = len(lr.sent)
    with pytest.raises(Exception, match="no color profile"):
        await use("create_contact_sheet", destination=str(tmp_path / "t.jpg"), icc_profile="Nope 42")
    assert len(lr.sent) == sent


async def test_web_gallery(lr: ExportingBridge, tmp_path: Path) -> None:
    taken = tmp_path / "site"
    taken.mkdir()
    (taken / "mine.txt").touch()
    made = await use(
        "create_web_gallery", destination=str(taken), local_ids=[2, 1], title="A & B", captions="title"
    )
    folder = Path(made["file"]).parent
    assert folder == tmp_path / "site 2" and list(taken.iterdir()) == [taken / "mine.txt"]
    page = (folder / "index.html").read_text(encoding="utf-8")
    assert "A &amp; B" in page and "&lt;b&gt;Été 2" in page and "<b>Été" not in page
    assert sorted(path.name for path in (folder / "photos").iterdir()) == ["001.jpg", "002.jpg"]


async def test_video(lr: ExportingBridge, tmp_path: Path) -> None:
    pytest.importorskip("imageio_ffmpeg")
    made = await use(
        "create_video_slideshow", destination=str(tmp_path / "v.mp4"), local_ids=[1, 2],
        seconds_per_photo=1, fade_seconds=0.3, captions="title",
    )  # fmt: skip
    assert made["duration_s"] == 2.3
    assert Path(made["file"]).read_bytes()[4:8] == b"ftyp"


async def test_video_without_ffmpeg(
    lr: ExportingBridge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIGHTROOM_FFMPEG", "/no/ffmpeg")
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", None)
    with pytest.raises(Exception, match="brew install ffmpeg"):
        await use("create_video_slideshow", destination=str(tmp_path / "v.mp4"), local_ids=[1])
    assert not lr.sent


async def test_several_exports(
    lr: ExportingBridge, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LIGHTROOM_EXPORT_PRESETS", str(tmp_path / "Export Presets"))
    for name in ("Web", "Print"):
        (tmp_path / name).mkdir()
    made = await use(
        "export_versions", destination=str(tmp_path), local_ids=[1, 2],
        versions=[{"name": "Web", "long_edge": 800, "watermark": "copyright"}, {"name": "Print"}],
    )  # fmt: skip
    assert [version["exported"] for version in made["versions"]] == [2, 2]
    first = next(params for name, params in lr.sent if name == "catalog.export_photos")
    assert first["preset_settings"]["LR_useWatermark"] is True
    for wrong in ([{"name": "../x"}], [{"name": "a"}, {"name": "A"}], [{"name": "a", "size": 1}], []):
        with pytest.raises(Exception, match="version|option"):
            await use("export_versions", destination=str(tmp_path), local_ids=[1], versions=wrong)


async def test_saving_an_export_preset(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIGHTROOM_EXPORT_PRESETS", str(tmp_path))
    name = 'Été "web" \\ 1/2'
    await use("create_export_preset", name=name, long_edge=2048, folder=str(tmp_path / "é"))
    found = export_presets.find(name)
    assert found["settings"]["LR_size_maxWidth"] == 2048
    assert found["destination"] == str(tmp_path / "é")
    with pytest.raises(Exception, match="already called"):
        await use("create_export_preset", name=name)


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


def test_print_sharpening_raises_edge_contrast() -> None:
    picture = Image.new("RGB", (200, 200), (90, 90, 90))
    picture.paste((160, 160, 160), (100, 0, 200, 200))

    def spread(paper: str) -> int:
        page = layouts.Page(210, 297, sharpen=paper)
        row = layouts.sharpened(picture, page).convert("L").crop((90, 100, 110, 101))
        values = list(row.getdata())
        return max(values) - min(values)

    assert spread("none") == 70
    assert spread("glossy") > 70
    assert spread("matte") > spread("glossy")


async def test_sharpened_print_package(lr: ExportingBridge, tmp_path: Path) -> None:
    made = await use(
        "create_print_package", destination=str(tmp_path / "a.pdf"), local_ids=[1],
        sizes=["10x15"], dpi=100, print_sharpening="matte",
    )  # fmt: skip
    assert made["prints"] == 1


async def test_book_cover(lr: ExportingBridge, tmp_path: Path) -> None:
    made = await use(
        "create_book_cover", destination=str(tmp_path / "cover.pdf"), front_id=1, back_id=2,
        title="Été", spine_text="Été 2026", page_count=120, paper="A5", landscape=False,
        dpi=100, crop_marks=False,
    )  # fmt: skip
    # 120 pages of 0.1 mm sheets: a 6 mm spine between two A5 pages and 3 mm of bleed.
    assert made["spine_mm"] == 6
    assert made["sheet_mm"] == [148 * 2 + 6 + 6, 216]
    with PdfParser(made["file"]) as document:
        box = document.read_indirect(document.pages[0])[b"MediaBox"]
    assert round(float(box[2]) / 72 * 25.4) == 308
    with pytest.raises(Exception, match="spine_mm or page_count"):
        await use("create_book_cover", destination=str(tmp_path / "x.pdf"), front_id=1)
    with pytest.raises(Exception, match="leave back_id out"):
        await use(
            "create_book_cover", destination=str(tmp_path / "x.pdf"), front_id=1, back_id=2,
            spine_mm=8, wrap=True,
        )  # fmt: skip


def test_cover_layout_puts_the_spine_between_the_pages(tmp_path: Path) -> None:
    red, blue = tmp_path / "red.jpg", tmp_path / "blue.jpg"
    Image.new("RGB", (300, 400), (220, 0, 0)).save(red)
    Image.new("RGB", (300, 400), (0, 0, 220)).save(blue)
    page = layouts.Page(100, 150, dpi=50, bleed=3)
    sheet = layouts.book_cover(
        page, 20, layouts.Photo(red), layouts.Photo(blue), spine_text="Titre"
    )
    middle = sheet.height // 2
    assert sheet.size == (page.px(226), page.px(156))
    assert sheet.getpixel((page.px(50), middle))[2] > 200  # back on the left
    assert sheet.getpixel((page.px(170), middle))[0] > 200  # front on the right
    spine = [sheet.getpixel((page.px(113), y)) for y in range(sheet.height)]
    assert any(pixel != (255, 255, 255) for pixel in spine)  # the spine is written
    marked = layouts.book_cover(
        layouts.Page(100, 150, dpi=50, bleed=3, marks=True), 20, layouts.Photo(red)
    )
    assert marked.width > sheet.width
