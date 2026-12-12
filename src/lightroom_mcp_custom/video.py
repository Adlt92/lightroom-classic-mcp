"""Makes a slideshow video with ffmpeg. No Lightroom needed."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Sequence
from pathlib import Path

from PIL import Image, ImageOps

from .layouts import Photo, write_line

SIZES = {"1080p": (1920, 1080), "4K": (3840, 2160), "square": (1080, 1080), "vertical": (1080, 1920)}
FPS = 30
_ZOOM = 0.06


def ffmpeg() -> str:
    """Return the path of ffmpeg, or say how to get it."""
    custom = os.getenv("LIGHTROOM_FFMPEG")
    places = [custom] if custom else ["ffmpeg", "/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg"]
    for place in places:
        if found := shutil.which(place):
            return found
    try:
        import imageio_ffmpeg

        return str(imageio_ffmpeg.get_ffmpeg_exe())
    except (ImportError, RuntimeError) as exc:
        raise RuntimeError(
            "Videos need ffmpeg. Install it with: brew install ffmpeg. "
            "create_slideshow makes a web page that plays without it."
        ) from exc


class _Slide:
    """One photo, ready to be drawn at any moment of its time on screen."""

    def __init__(self, photo: Photo, size: tuple[int, int], motion: bool, inwards: bool) -> None:
        self.size, self.motion, self.inwards = size, motion, inwards
        with Image.open(photo.path) as image:
            image.draft("RGB", size)
            picture = ImageOps.exif_transpose(image).convert("RGB")
        self.canvas = Image.new("RGB", size, "black")
        fitted = ImageOps.contain(picture, size, Image.Resampling.LANCZOS)
        self.canvas.paste(fitted, ((size[0] - fitted.width) // 2, (size[1] - fitted.height) // 2))
        if photo.caption and not motion:
            self._write(self.canvas, photo.caption)
        self.caption = photo.caption if motion else ""

    def _write(self, canvas: Image.Image, text: str) -> None:
        width, height = self.size
        pixels = round(min(width, height) * 0.032)
        box = (width * 0.05, height - pixels * 2.4, width * 0.9, pixels)
        shadow = (box[0] + 2, box[1] + 2, box[2], box[3])
        write_line(canvas, text, shadow, pixels, "black")
        write_line(canvas, text, box, pixels, "white")

    def at(self, share: float) -> Image.Image:
        if not self.motion:
            return self.canvas
        zoom = _ZOOM * (share if self.inwards else 1 - share) / 2
        width, height = self.size
        box = (width * zoom, height * zoom, width * (1 - zoom), height * (1 - zoom))
        frame = self.canvas.resize(self.size, Image.Resampling.BILINEAR, box=box)
        if self.caption:
            self._write(frame, self.caption)
        return frame


def _frames(
    photos: Sequence[Photo], size: tuple[int, int], seconds: float, fade: float, motion: bool
) -> Iterator[bytes]:
    """Yield the raw frames. Only two photos are in memory at a time."""
    hold, cross = max(1, round((seconds - fade) * FPS)), round(fade * FPS)
    life = hold + 2 * cross
    current = _Slide(photos[0], size, motion, True)
    black = Image.new("RGB", size, "black")
    for step in range(cross):
        yield Image.blend(black, current.at(step / life), step / cross).tobytes()
    for index in range(len(photos)):
        still = None if motion else current.at(0).tobytes()
        for step in range(hold):
            yield still or current.at((cross + step) / life).tobytes()
        following = (
            _Slide(photos[index + 1], size, motion, index % 2 == 1)
            if index + 1 < len(photos)
            else None
        )
        for step in range(cross):
            ahead = following.at(step / life) if following else black
            mixed = Image.blend(current.at((cross + hold + step) / life), ahead, step / cross)
            yield mixed.tobytes()
        if following:
            current = following


def make(
    photos: Sequence[Photo], target: Path, *, size: str, seconds: float, fade: float,
    motion: bool, music: Path | None = None,
) -> float:  # fmt: skip
    """Write an .mp4 that plays everywhere. Returns how long it lasts."""
    program = ffmpeg()
    width, height = SIZES[size]
    hold, cross = max(1, round((seconds - fade) * FPS)), round(fade * FPS)
    duration = (cross + len(photos) * (hold + cross)) / FPS
    command = [
        program, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
        "-s", f"{width}x{height}", "-r", str(FPS), "-i", "-",
    ]  # fmt: skip
    if music:
        end = max(0.0, duration - 3)
        command += ["-stream_loop", "-1", "-i", str(music), "-map", "0:v", "-map", "1:a"]
        command += ["-af", f"afade=t=out:st={end:.2f}:d=3", "-c:a", "aac", "-b:a", "192k"]
    command += [
        "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264",
        "-preset", "fast", "-crf", "19", "-colorspace", "bt709", "-color_primaries", "bt709",
        "-color_trc", "bt709", "-t", f"{duration:.3f}", "-movflags", "+faststart", str(target),
    ]  # fmt: skip
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdin=subprocess.PIPE, stderr=errors)
        assert process.stdin is not None
        try:
            for frame in _frames(photos, (width, height), seconds, fade, motion):
                process.stdin.write(frame)
            process.stdin.close()
        except BrokenPipeError:
            pass
        except BaseException:
            process.kill()
            process.wait()
            target.unlink(missing_ok=True)
            raise
        if process.wait() != 0:
            errors.seek(0)
            target.unlink(missing_ok=True)
            message = errors.read()[-500:].decode("utf-8", "replace")
            raise RuntimeError(f"ffmpeg failed: {message}")
    return duration
