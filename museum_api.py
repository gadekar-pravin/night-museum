"""Everything that touches the internet: the Cleveland Museum of Art's open API and its pictures.

Museum text is outside data. It is cleaned here and never treated as an instruction.
"""
from __future__ import annotations

import io
import json
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import urlparse

import httpx
from fastmcp.exceptions import ToolError
from PIL import Image

from store import clean, write_atomic

API = "https://openaccess-api.clevelandart.org/api/artworks/"
IMAGE_HOST = "openaccess-cdn.clevelandart.org"
FIELDS = "id,title,type,creation_date,creation_date_earliest,creators,culture,dimensions,images,share_license_status,description"
# The museum refuses Python's default User-Agent. Uncompressed replies keep the size limit honest.
HEADERS = {"User-Agent": "night-museum/1.0", "Accept-Encoding": "identity"}
MAX_JSON_BYTES = 5_000_000
MAX_IMAGE_BYTES = 12_000_000
MAX_PIXELS = 60_000_000
TRIES = 3
ABOUT = 700  # the curator reads the same museum text that visitors see, so labels cannot miss its end
PREVIEWS: dict[int, dict] = {}  # what recent searches found: the facts, the shape and where the small picture is
TOTAL_SECONDS = 90  # for all downloads of one tool call; the agent waits longer than this


class TooMuch(Exception):
    """The reply was too big or too slow."""


def download(url: str, params: dict | None, max_bytes: int) -> tuple[int, bytes]:
    """One GET, held to a size limit and about 30 seconds however slowly the bytes arrive. Never follows redirects."""
    deadline = time.monotonic() + 20  # plus at most one 10-second read
    buf = bytearray()
    with httpx.stream("GET", url, params=params, timeout=10, follow_redirects=False, headers=HEADERS) as r:
        if r.status_code == 200:
            for chunk in r.iter_raw():
                buf += chunk
                if len(buf) > max_bytes or time.monotonic() > deadline:
                    raise TooMuch
        return r.status_code, bytes(buf)


def together(jobs: list) -> list:
    """Run downloads side by side, up to four at once, and give up on all of them after TOTAL_SECONDS."""
    pool = ThreadPoolExecutor(4)
    try:
        futures = [pool.submit(job) for job in jobs]
        done, late = wait(futures, TOTAL_SECONDS, return_when="FIRST_EXCEPTION")
        for f in done:
            f.result()  # raises the first problem
        if late:
            raise ToolError("The museum is too slow right now. Nothing was changed. Do not call again now. Tell the user to try again later.")
        return [f.result() for f in futures]
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def api_get(path: str, params: dict | None = None) -> dict:
    """Read from the museum. Reading is safe to repeat, so a failure is tried three times."""
    problem = ""
    for attempt in range(TRIES):
        if attempt:
            time.sleep(attempt)
        try:
            status, content = download(API + path, params, MAX_JSON_BYTES)
            if status == 404 and path:
                raise ToolError(f"No artwork has id {path}. Call search_art and use an id from its results.")
            if status == 200:
                body = json.loads(content)
                if isinstance(body, dict) and isinstance(body.get("data"), dict if path else list):
                    return body
                problem = "sent an unreadable reply"
            else:
                problem = f"returned HTTP {status}"
                if status < 500 and status != 429:
                    break
        except (httpx.HTTPError, TooMuch) as e:
            problem = f"did not respond properly ({type(e).__name__})"
        except (ValueError, RecursionError):
            problem = "sent an unreadable reply"
    raise ToolError(f"The museum {problem}. Nothing was changed. Do not call again now. Tell the user to try again later.")


def pick_size(dimensions: dict | None, aspect: float) -> tuple[float, float] | None:
    """Metres (width, height). Records list image, mount and frame sizes: take the one shaped like the photo."""
    best = None
    for d in dimensions.values() if isinstance(dimensions, dict) else ():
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
    culture = a.get("culture")
    culture = culture[0] if isinstance(culture, list) and culture else culture
    year = a.get("creation_date_earliest")
    return {
        "id": a["id"],
        "title": clean(a.get("title"), 90) or "Untitled",
        "date": clean(a.get("creation_date"), 40) or "Date unknown",
        "year": year if type(year) is int else None,
        "culture": clean(culture, 60) or "Origin unknown",
    }


def artist(a: dict) -> str:
    """As the museum writes it. Without this the curator would complete a surname from memory."""
    people = a.get("creators") if isinstance(a.get("creators"), list) else []
    names = [clean(p.get("description"), 100) for p in people if isinstance(p, dict)]
    return "; ".join([n for n in names if n][:3]) or "The museum names no artist"


def web_picture(a: dict, kind: str = "web") -> dict:
    images = a.get("images")
    picture = images.get(kind) if isinstance(images, dict) else None
    return picture if isinstance(picture, dict) else {}


def can_hang(a) -> bool:
    """An open-licence painting with a picture on the museum's own server. Checked by us, whatever the search promised."""
    if not isinstance(a, dict) or type(a.get("id")) is not int or a.get("type") != "Painting" or a.get("share_license_status") != "CC0":
        return False
    return ours(web_picture(a).get("url"))


def ours(url) -> bool:
    """Pictures come only from the museum's own server."""
    try:
        u = urlparse(url)
        return u.scheme == "https" and u.hostname == IMAGE_HOST
    except (ValueError, TypeError, AttributeError):
        return False


def ratio(a: dict) -> float | None:
    """Width divided by height, as the museum gives them."""
    web = web_picture(a)
    try:
        width, height = float(web["width"]), float(web["height"])
        return width / height if 0 < width < 1e6 and 0 < height < 1e6 else None
    except (KeyError, TypeError, ValueError):
        return None


def shape(a: dict) -> str:
    """What the picture looks like on a wall, so the curator can pair works that sit well together."""
    r = ratio(a)
    if r is None:
        return "unknown"
    return "long thin strip" if r > 3 or r < 1 / 3 else "wide" if r > 1.15 else "tall" if r < 0.87 else "square"


def search(query: str, limit: int) -> dict:
    d = api_get("", {"q": query, "cc0": 1, "has_image": 1, "type": "Painting", "limit": limit, "fields": FIELDS})
    for a in d["data"]:
        if can_hang(a):
            PREVIEWS.pop(a["id"], None)
            PREVIEWS[a["id"]] = facts(a) | {"aspect": ratio(a), "url": web_picture(a)["url"]}
    for old in list(PREVIEWS)[:-200]:
        del PREVIEWS[old]
    works = [facts(a) | {"artist": artist(a), "shape": shape(a), "about": clean(a.get("description"), ABOUT) or "The museum gives no description."} for a in d["data"] if can_hang(a)]
    info = d.get("info")
    total = info.get("total") if isinstance(info, dict) else None
    return {"total": total if type(total) is int else len(works), "works": works}


def fetch_work(artwork_id: int, images: Path) -> dict:
    """Load one artwork, check that it may be hung, and keep a local copy of its picture."""
    a = api_get(str(artwork_id))["data"]
    if a.get("id") != artwork_id:
        raise ToolError(f"No artwork has id {artwork_id}. Call search_art and use an id from its results.")
    if not can_hang(a):
        raise ToolError(f"Artwork {artwork_id} is not an open-licence painting with a picture, so it cannot be hung. Nothing was changed. Choose one from search_art.")
    target = images / f"{artwork_id}.jpg"
    seen = look(target)
    if seen is None:  # missing or damaged copy: fetch it again
        save_image(web_picture(a)["url"], target, artwork_id)
        seen = look(target)
        if seen is None:
            raise picture_problem(artwork_id)
    aspect, palette = seen
    size = pick_size(a.get("dimensions"), aspect)
    return facts(a) | {
        "about": clean(a.get("description"), ABOUT),
        "aspect": round(aspect, 4),
        "width_m": size and size[0],
        "height_m": size and size[1],
        "palette": palette,
    }


def open_picture(source, most: int | None = None) -> Image.Image:
    """Read only the header first, and refuse a picture that would fill the memory. (Pillow itself only warns.)"""
    im = Image.open(source)
    if im.width * im.height > (most or MAX_PIXELS):
        raise ValueError("too many pixels")
    return im


def look(path: Path) -> tuple[float, list[str]] | None:
    """Shape and five main colours of a saved picture, or None if it cannot be read."""
    try:
        with open_picture(path) as im:
            im.load()
            aspect = im.width / im.height
            small = im.convert("RGB").resize((80, 80)).quantize(5, kmeans=5)
        colours = small.getpalette() or []
        counts = sorted(small.getcolors() or [], reverse=True)
        return aspect, ["#%02x%02x%02x" % tuple(colours[i * 3 : i * 3 + 3]) for _, i in counts]
    except Exception:  # a broken picture can fail in many ways inside Pillow; all of them mean "unreadable"
        return None


def picture_problem(artwork_id: int) -> ToolError:
    return ToolError(f"The picture for artwork {artwork_id} could not be loaded. Nothing was changed. Choose a different work from search_art.")


def shrunk(url: str, size: tuple[int, int], artwork_id: int, most: int | None = None) -> bytes:
    """Download a picture and make it fit the size."""
    try:
        status, content = download(url, None, MAX_IMAGE_BYTES)
        if status != 200:
            raise ValueError(f"HTTP {status}")
        im = open_picture(io.BytesIO(content), most).convert("RGB")
        im.thumbnail(size)
        out = io.BytesIO()
        im.save(out, "JPEG", quality=90)
        return out.getvalue()
    except Exception:  # network, size or any Pillow failure: this picture cannot be used
        raise picture_problem(artwork_id) from None


def preview(artwork_id: int) -> bytes:
    """A small picture of a work that a search just found. Nothing is saved."""
    if artwork_id not in PREVIEWS:
        raise ToolError(f"No recent search found artwork {artwork_id}. Call search_art first.")
    return shrunk(PREVIEWS[artwork_id]["url"], (900, 480), artwork_id, 10_000_000)  # several are made while the curator works, so each may use only a little memory


def large(artwork_id: int) -> bytes:
    """A picture about four times as large as the saved one, for looking closely. Nothing is saved."""
    a = api_get(str(artwork_id))["data"]
    url = web_picture(a, "print").get("url")
    if a.get("id") != artwork_id or not can_hang(a) or not ours(url):
        raise ToolError(f"The museum has no larger open-licence picture of artwork {artwork_id}.")
    return shrunk(url, (3400, 3400), artwork_id, 16_000_000)


def save_image(url: str, target: Path, artwork_id: int) -> None:
    content = shrunk(url, (1600, 1600), artwork_id)
    try:
        write_atomic(target, content)
    except OSError as e:
        raise ToolError(f"Pictures cannot be saved ({e.strerror or 'disk error'}). Nothing was changed. Tell the user to check disk space and the permissions of data/images.") from None
