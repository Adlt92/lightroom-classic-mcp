"""Long work in the background: start it, follow it, stop it."""

from __future__ import annotations

import asyncio
import itertools
import time
from dataclasses import dataclass, field
from typing import Any

from ..bridge import PINNED_CATALOG
from ..runtime import FUNCTIONS, mcp, open_catalog, targets, tool

# Tools that treat each photo on its own, with how many photos go in one step.
_BY_PHOTO = {
    "apply_develop_settings": 20, "apply_lightroom_preset": 10, "auto_tone": 5,
    "auto_white_balance": 5, "build_smart_previews": 5, "copy_masks": 1, "create_mask": 1,
    "enhance_photos": 1, "export_photos": 5, "export_versions": 3, "match_photos": 1,
    "set_profile": 10, "set_reflection_removal": 1, "update_ai_settings": 1,
}  # fmt: skip
# Tools that make one file of all the photos.
_WHOLE = (
    "create_book_cover", "create_contact_sheet", "create_photo_book", "create_print_package",
    "create_slideshow", "create_video_slideshow", "create_web_gallery",
)  # fmt: skip
_KEPT = 20
# The same step failing this often in a row means the next ones will fail too.
_MAX_FAILURES_IN_A_ROW = 3
_MAX_WAIT_S = 50


@dataclass
class Job:
    id: str
    tool: str
    arguments: dict[str, Any]
    photos: list[int]
    step: int
    catalog: str
    state: str = "waiting"
    done: int = 0
    result: dict[str, Any] = field(default_factory=dict)
    failures: list[dict[str, Any]] = field(default_factory=list)
    stop: bool = False
    started: float = 0
    ended: float = 0
    task: asyncio.Task[None] | None = None

    @property
    def active(self) -> bool:
        return self.state in {"waiting", "running"}

    def status(self, full: bool = True) -> dict[str, Any]:
        shown: dict[str, Any] = {
            "job_id": self.id, "tool": self.tool, "state": self.state,
            "photos_done": self.done, "photos": len(self.photos),
        }  # fmt: skip
        if self.started:
            spent = (self.ended or time.monotonic()) - self.started
            shown["seconds"] = round(spent)
            if self.state == "running" and 0 < self.done < len(self.photos):
                shown["seconds_left"] = round(spent / self.done * (len(self.photos) - self.done))
        if self.stop and self.active:
            shown["stopping"] = True
        if full:
            shown["failures"] = self.failures
            if not self.active:
                shown["result"] = self.result
                if self.state != "done":
                    shown["not_done_ids"] = self.photos[self.done :]
        return shown


_jobs: dict[str, Job] = {}
_numbers = itertools.count(1)
# Two long jobs at once would get in each other's way in Lightroom.
_turn = asyncio.Lock()


def _add(total: dict[str, Any], part: dict[str, Any]) -> None:
    """Join the result of one step to those before: lists grow and counts add up."""
    for key, value in part.items():
        old = total.get(key)
        if isinstance(old, list) and isinstance(value, list):
            total[key] = [*old, *value]
        elif isinstance(old, int) and isinstance(value, int) and not isinstance(value, bool):
            total[key] = old + value
        else:
            total[key] = value


def _arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Check the arguments now, so that a mistake does not show up later in the background."""
    registered = mcp._tool_manager.get_tool(name)
    if registered is None:
        raise ValueError(f"{name} is turned off on this server")
    return registered.fn_metadata.arg_model.model_validate(arguments).model_dump_one_level()


async def _run(job: Job, function: Any) -> None:
    PINNED_CATALOG.set(job.catalog)
    try:
        async with _turn:
            if job.stop:
                job.state = "cancelled"
                return
            job.state, job.started = "running", time.monotonic()
            if job.step:
                await _by_photo(job, function)
            else:
                job.result = await function(**job.arguments)
                job.done = len(job.photos)
            job.state = "done" if job.done >= len(job.photos) else "cancelled"
    except asyncio.CancelledError:
        job.state = "cancelled"
    except Exception as exc:  # noqa: BLE001  (it must reach the user, not only a log)
        job.state = "failed"
        job.failures.append({"error": str(exc)})
    finally:
        job.ended = time.monotonic()


async def _by_photo(job: Job, function: Any) -> None:
    in_a_row = 0
    while job.done < len(job.photos) and not job.stop:
        ids = job.photos[job.done : job.done + job.step]
        try:
            part = await function(**{**job.arguments, "local_ids": ids})
        except (RuntimeError, ValueError, OSError) as exc:
            job.failures.append({"local_ids": ids, "error": str(exc)})
            in_a_row += 1
            if in_a_row >= _MAX_FAILURES_IN_A_ROW:
                raise RuntimeError(
                    f"stopped after {in_a_row} failures in a row. The last one: {exc}"
                ) from exc
        else:
            in_a_row = 0
            # A tool that ran out of time gives back what is left: it goes to a later step.
            left = [photo for photo in part.pop("remaining_ids", None) or [] if photo in ids]
            if left and len(left) < len(ids):
                done = [photo for photo in ids if photo not in left]
                rest = job.photos[job.done + len(ids) :]
                job.photos[job.done :] = [*done, *left, *rest]
                ids = done
            job.failures += part.pop("failures", None) or []
            _add(job.result, part)
        job.done += len(ids)


@tool("core", write=True)
async def start_job(
    tool: str, arguments: dict[str, Any], photos_per_step: int | None = None
) -> dict[str, Any]:
    """Run a long tool in the background, and get an ID for get_job and cancel_job at once.

    arguments are those of the tool. Photos go through a few at a time, so it has progress,
    no time limit, and can stop between two steps: apply_develop_settings,
    apply_lightroom_preset, auto_tone, auto_white_balance, build_smart_previews, copy_masks,
    create_mask, enhance_photos, export_photos, export_versions, match_photos (with a
    reference_id), set_profile, set_reflection_removal, update_ai_settings. Tools that make
    one file run in one piece: create_book_cover, create_contact_sheet, create_photo_book,
    create_print_package, create_slideshow, create_video_slideshow, create_web_gallery.
    Jobs run one after the other, and end when the assistant is closed.
    """
    if tool not in _BY_PHOTO and tool not in _WHOLE:
        raise ValueError(f"{tool} cannot run as a job. Possible: {', '.join([*_BY_PHOTO, *_WHOLE])}")
    if photos_per_step is not None and not 1 <= photos_per_step <= 100:
        raise ValueError("photos_per_step goes from 1 to 100")
    checked = _arguments(tool, arguments)
    photos = await targets(checked.get("local_ids"))
    checked["local_ids"] = photos
    # File names that count up, and the middle of a series, need all the photos together.
    together = tool in _WHOLE or checked.get("preset") or (
        tool == "match_photos" and checked.get("reference_id") is None
    )
    job = Job(
        id=f"job{next(_numbers)}", tool=tool, arguments=checked, photos=list(photos),
        step=0 if together else photos_per_step or _BY_PHOTO[tool], catalog=await open_catalog(),
    )  # fmt: skip
    for old in [known.id for known in _jobs.values() if not known.active][:-_KEPT]:
        del _jobs[old]
    _jobs[job.id] = job
    job.task = asyncio.create_task(_run(job, FUNCTIONS[tool]))
    return job.status(full=False)


def _find(job_id: str) -> Job:
    if job_id not in _jobs:
        raise ValueError(f"no job {job_id}. Known: {', '.join(_jobs) or 'none'}")
    return _jobs[job_id]


@tool("core")
async def get_job(job_id: str | None = None, wait_seconds: float = 0) -> dict[str, Any]:
    """Say how far a job is, with its result once it has ended, or list all the jobs.

    wait_seconds, up to 50, answers as soon as the job ends instead of at once.
    """
    if job_id is None:
        return {"jobs": [job.status(full=False) for job in _jobs.values()]}
    job = _find(job_id)
    if job.task and job.active and wait_seconds > 0:
        await asyncio.wait({job.task}, timeout=min(wait_seconds, _MAX_WAIT_S))
    return job.status()


@tool("core", write=True)
async def cancel_job(job_id: str) -> dict[str, Any]:
    """Stop a job. The step under way goes to its end, and what is done stays."""
    job = _find(job_id)
    if job.active:
        job.stop = True
        if job.task and not job.step:
            job.task.cancel()
        # A short step ends here and now.
        if job.task:
            await asyncio.wait({job.task}, timeout=5)
    return job.status()
