"""Writes a web gallery: one folder with a page, thumbnails and photos. No Lightroom needed."""

from __future__ import annotations

import html
import shutil
from collections.abc import Sequence
from pathlib import Path

from PIL import Image, ImageOps

from .layouts import Photo

_THUMBNAIL = 700

_PAGE = """<!DOCTYPE html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>%(title)s</title><style>
:root{color-scheme:%(scheme)s}
body{margin:0;background:%(paper)s;color:%(ink)s;
 font-family:-apple-system,"Helvetica Neue",Arial,sans-serif}
header{padding:6vh 4vw 3vh}h1{font-weight:300;font-size:clamp(28px,5vw,52px);margin:0}
header p{opacity:.65;max-width:60ch;line-height:1.5}
main{display:flex;flex-wrap:wrap;gap:8px;padding:0 4vw 8vh}
main a{flex-grow:var(--r);flex-basis:calc(var(--r)*260px);position:relative;display:block}
main a::before{content:"";display:block;padding-top:calc(100%%/var(--r))}
main img{position:absolute;inset:0;width:100%%;height:100%%;object-fit:cover}
main i{flex-grow:999}
dialog{border:0;padding:0;margin:0;max-width:none;max-height:none;width:100vw;height:100vh;
 background:#000e;color:#eee}
dialog img{width:100%%;height:100%%;object-fit:contain}
dialog p{position:absolute;bottom:2vh;width:100%%;margin:0;text-align:center;text-shadow:0 0 6px #000}
dialog button{position:absolute;top:0;height:100%%;width:16vw;background:none;border:0;color:#fff;
 font-size:40px;opacity:.5;cursor:pointer}
dialog button:hover,dialog button:focus-visible{opacity:1}
#previous{left:0;text-align:left;padding-left:2vw}#next{right:0;text-align:right;padding-right:2vw}
#close{height:auto;width:auto;top:1vh;right:2vw;z-index:1}
</style></head><body>
<header><h1>%(title)s</h1>%(about)s</header>
<main>
%(items)s
<i></i></main>
<dialog><button id="close" aria-label="Close">&times;</button>
<button id="previous" aria-label="Previous">&lsaquo;</button><img alt="">
<button id="next" aria-label="Next">&rsaquo;</button><p></p></dialog>
<script>
const links=[...document.querySelectorAll("main a")],box=document.querySelector("dialog");
let at=0;
function show(n){at=(n+links.length)%%links.length;const link=links[at];
 box.querySelector("img").src=link.href;box.querySelector("img").alt=link.title;
 box.querySelector("p").textContent=link.title;if(!box.open)box.showModal()}
links.forEach((link,n)=>link.addEventListener("click",e=>{e.preventDefault();show(n)}));
document.getElementById("previous").onclick=()=>show(at-1);
document.getElementById("next").onclick=()=>show(at+1);
document.getElementById("close").onclick=()=>box.close();
addEventListener("keydown",e=>{if(!box.open)return;
 if(e.key==="ArrowRight")show(at+1);if(e.key==="ArrowLeft")show(at-1)});
</script></body></html>
"""


def write(
    photos: Sequence[Photo], folder: Path, *, title: str, about: str = "", dark: bool = True
) -> int:
    """Fill an empty folder with the gallery. Returns its size in bytes."""
    (folder / "photos").mkdir(parents=True)
    (folder / "thumbnails").mkdir()
    items = []
    for number, photo in enumerate(photos, start=1):
        name = f"{number:03d}.jpg"
        shutil.copyfile(photo.path, folder / "photos" / name)
        with Image.open(photo.path) as image:
            small = ImageOps.exif_transpose(image).convert("RGB")
        small.thumbnail((_THUMBNAIL, _THUMBNAIL))
        small.save(folder / "thumbnails" / name, "JPEG", quality=85)
        caption = html.escape(photo.caption)
        items.append(
            f'<a href="photos/{name}" title="{caption}" style="--r:{small.width / small.height:.4f}">'
            f'<img loading="lazy" alt="{caption}" src="thumbnails/{name}"></a>'
        )
    page = _PAGE % {
        "title": html.escape(title),
        "about": f"<p>{html.escape(about)}</p>" if about else "",
        "scheme": "dark" if dark else "light",
        "paper": "#141414" if dark else "#ffffff",
        "ink": "#eeeeee" if dark else "#222222",
        "items": "\n".join(items),
    }
    (folder / "index.html").write_text(page, encoding="utf-8")
    return sum(path.stat().st_size for path in folder.rglob("*") if path.is_file())
