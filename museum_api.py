"""Everything that touches the internet: the Cleveland Museum of Art's open API and its pictures.

Museum text is outside data. It is cleaned here and never treated as an instruction.
"""
from __future__ import annotations

import io
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastmcp.exceptions import ToolError
from PIL import Image

from store import write_atomic

API = "https://openaccess-api.clevelandart.org/api/artworks/"
IMAGE_HOST = "openaccess-cdn.clevelandart.org"
FIELDS = "id,title,type,creation_date,creation_date_earliest,culture,dimensions,images,share_license_status,description"
HEADERS = {"User-Agent": "night-museum/1.0"}  # the museum refuses Python's default one
MAX_IMAGE_BYTES = 12_000_000
Image.MAX_IMAGE_PIXELS = 60_000_000
TRIES = 3


def api_get(path: str, params: dict | None = None) -> dict:
    """Read from the museum. Reading is safe to repeat, so a failure is tried three times."""
    problem = ""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(attempt)
        try:
            r = httpx.get(API + path, params=params, timeout=15, headers=HEADERS)
            if r.status_code == 404:
                raise ToolError(f"No artwork has id {path}. Call search_art and use an id from its results.")
            if r.status_code == 200:
                body = r.json()
                if isinstance(body, dict) and isinstance(body.get("data"), dict if path else list):
                    return body
                problem = "sent an unreadable reply"
            else:
                problem = f"returned HTTP {r.status_code}"
                if r.status_code < 500 and r.status_code != 429:
                    break
        except httpx.HTTPError as e:
            problem = f"did not respond ({type(e).__name__})"
        except ValueError:
            problem = "sent an unreadable reply"
    raise ToolError(f"The museum {problem}. Nothing was changed. Do not call again now. Tell the user to try again later.")


def clean(value, limit: int) -> str:
    """Drop tags, control characters and Prefab's {{ }} marks from any outside text, and shorten it."""
    text = re.sub(r"<[^>]*>", "", str(value or ""))
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", text).replace("{", "(").replace("}", ")")
    text = re.sub(r"\s+", " ", text).strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def pick_size(dimensions: dict | None, aspect: float) -> tuple[float, float] | None:
    """Metres (width, height). Records list image, mount and frame sizes: take the one shaped like the photo."""
    best = None
    for d in (dimensions or {}).values():
        try:
            w, h = float(d["width"]), float(d["height"])
        except (TypeError, KeyError, ValueError):
            continue
        if not (0.005 <= w <= 30 and 0.005 <= h <= 30):
            continue
        off = max((w / h) / aspect, aspect / (w / h))
        if best is None or off < best[0]:
            best = (off, w, h)
    return (best[1], best[2]) if best and best[0] <= 1.25 else None


def facts(a: dict) -> dict:
    culture = a.get("culture") or []
    year = a.get("creation_date_earliest")
    return {
        "id": a["id"],
        "title": clean(a.get("title"), 90) or "Untitled",
        "date": clean(a.get("creation_date"), 40) or "Date unknown",
        "year": year if isinstance(year, int) else None,
        "culture": clean(culture[0] if culture else "", 60) or "Origin unknown",
    }


def shape(a: dict) -> str:
    """What the picture looks like on a wall, so the curator can pair works that sit well together."""
    web = (a.get("images") or {}).get("web") or {}
    try:
        ratio = float(web["width"]) / float(web["height"])
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        return "unknown"
    return "long thin strip" if ratio > 3 or ratio < 1 / 3 else "wide" if ratio > 1.15 else "tall" if ratio < 0.87 else "square"


def picture_url(a: dict) -> str:
    return ((a.get("images") or {}).get("web") or {}).get("url") or ""


def search(query: str, limit: int) -> dict:
    d = api_get("", {"q": query, "cc0": 1, "has_image": 1, "type": "Painting", "limit": limit, "fields": FIELDS})
    works = [facts(a) | {"shape": shape(a), "about": clean(a.get("description"), 400) or "The museum gives no description."} for a in d["data"]]
    return {"total": (d.get("info") or {}).get("total", len(works)), "works": works}


def fetch_work(artwork_id: int, images: Path) -> dict:
    """Load one artwork, check that it may be hung, and keep a local copy of its picture."""
    a = api_get(str(artwork_id))["data"]
    if a.get("id") != artwork_id:
        raise ToolError(f"No artwork has id {artwork_id}. Call search_art and use an id from its results.")
    url = picture_url(a)
    if a.get("type") != "Painting" or a.get("share_license_status") != "CC0" or not url:
        raise ToolError(f"Artwork {artwork_id} is not an open-licence painting with a picture, so it cannot be hung. Nothing was changed. Choose one from search_art.")
    target = images / f"{artwork_id}.jpg"
    seen = look(target)
    if seen is None:  # missing or damaged copy: fetch it again
        save_image(url, target, artwork_id)
        seen = look(target)
        if seen is None:
            raise picture_problem(artwork_id)
    aspect, palette = seen
    size = pick_size(a.get("dimensions"), aspect)
    return facts(a) | {
        "about": clean(a.get("description"), 700),
        "aspect": round(aspect, 4),
        "width_m": size and size[0],
        "height_m": size and size[1],
        "palette": palette,
    }


def look(path: Path) -> tuple[float, list[str]] | None:
    """Shape and five main colours of a saved picture, or None if it cannot be read."""
    try:
        with Image.open(path) as im:
            im.load()
            aspect = im.width / im.height
            small = im.convert("RGB").resize((80, 80)).quantize(5, kmeans=5)
        colours = small.getpalette() or []
        counts = sorted(small.getcolors() or [], reverse=True)
        return aspect, ["#%02x%02x%02x" % tuple(colours[i * 3 : i * 3 + 3]) for _, i in counts]
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return None


def picture_problem(artwork_id: int) -> ToolError:
    return ToolError(f"The picture for artwork {artwork_id} could not be loaded. Nothing was changed. Choose a different work from search_art.")


def save_image(url: str, target: Path, artwork_id: int) -> None:
    u = urlparse(url)
    if u.scheme != "https" or u.hostname != IMAGE_HOST:
        raise picture_problem(artwork_id)
    try:
        buf = bytearray()
        deadline = time.monotonic() + 30  # a slow trickle must not hang the tool
        with httpx.stream("GET", url, timeout=20, follow_redirects=False, headers=HEADERS) as r:
            if r.status_code != 200:
                raise picture_problem(artwork_id)
            for chunk in r.iter_bytes():
                buf += chunk
                if len(buf) > MAX_IMAGE_BYTES or time.monotonic() > deadline:
                    raise picture_problem(artwork_id)
        im = Image.open(io.BytesIO(bytes(buf))).convert("RGB")
        im.thumbnail((1600, 1600))
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90)
    except (httpx.HTTPError, OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise picture_problem(artwork_id)
    write_atomic(target, out.getvalue())
