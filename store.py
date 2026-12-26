"""Exhibition files: one JSON file each, checked in full on every load, saved atomically under one lock."""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from filelock import FileLock, Timeout
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

DATA = Path(os.environ.get("MUSEUM_DATA") or Path(__file__).parent / "data")
ID_PATTERN = r"^[a-z0-9-]{1,40}-[0-9a-f]{8}$"
MIN_WORKS, MAX_WORKS, MAX_SECTIONS = 2, 8, 5

Mood = Literal["ember", "indigo", "moss", "ivory", "charcoal"]
Kind = Literal["journey", "face_to_face", "timeline", "colour_story", "spotlight"]
COUNTS = {"journey": (2, 8), "face_to_face": (2, 2), "timeline": (2, 8), "colour_story": (1, 8), "spotlight": (1, 1)}


def clean(value, limit: int) -> str:
    """Make outside text safe to store and show: no tags, control characters or Prefab {{ }} marks, and not too long."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"<[^>]*>", "", value).replace("{", "(").replace("}", ")")
    text = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", text)
    text = re.sub(r"[\ud800-\udfff\u202a-\u202e\u2066-\u2069]", "", text)  # broken characters, and marks that reverse text
    text = re.sub(r"\s+", " ", text).strip()
    if all(unicodedata.category(c)[0] in "CZ" for c in text):  # only invisible characters
        return ""
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def text(limit: int, least: int = 1):
    """Stored text follows the same rules, so a hand-edited file cannot smuggle anything onto the page."""
    def already_clean(value: str) -> str:
        if clean(value, limit) != value:
            raise ValueError("text is not clean")
        return value
    return Annotated[str, Field(min_length=least, max_length=limit), AfterValidator(already_clean)]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Work(Record):
    id: int = Field(ge=1)
    title: text(90)
    date: text(40)
    year: int | None
    culture: text(60)
    about: text(700, least=0)
    label: text(240)
    aspect: float = Field(gt=0, allow_inf_nan=False)
    width_m: float | None = Field(gt=0, allow_inf_nan=False)
    height_m: float | None = Field(gt=0, allow_inf_nan=False)
    palette: list[Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]] = Field(max_length=5)


class Section(Record):
    kind: Kind
    heading: text(60)
    work_ids: list[int] = Field(max_length=MAX_WORKS)
    note: text(200, least=0)


class Exhibition(Record):
    id: str = Field(pattern=ID_PATTERN)
    title: text(60)
    revision: int = Field(ge=1)
    mood: Mood
    works: list[Work] = Field(min_length=MIN_WORKS, max_length=MAX_WORKS)
    sections: list[Section] = Field(min_length=1, max_length=MAX_SECTIONS)
    change: None = None

    @model_validator(mode="after")
    def consistent(self):
        ids = [w.id for w in self.works]
        problems = section_problems([s.model_dump() for s in self.sections], ids)
        if len(set(ids)) != len(ids):
            problems.append("a work appears twice")
        if problems:
            raise ValueError("; ".join(problems))
        return self


def repeated(ids: list[int]) -> list[int]:
    return sorted({i for i in ids if ids.count(i) > 1})


def section_problems(sections: list[dict], wall: list[int]) -> list[str]:
    """Everything wrong with a layout plan, so the model can fix it in one go."""
    out = []
    for n, s in enumerate(sections, 1):
        ids, (low, high) = s["work_ids"], COUNTS[s["kind"]]
        name = f"section {n} ({s['kind']})"
        if not low <= len(ids) <= high:
            out.append(f"{name} needs {low if low == high else f'{low} to {high}'} work_ids but has {len(ids)}")
        if twice := repeated(ids):
            out.append(f"{name} repeats {twice}")
        if strangers := [i for i in ids if i not in wall]:
            out.append(f"{name} uses {strangers}, which are not in this exhibition's works")
    return out


def write_atomic(path: Path, content: bytes) -> None:
    """The file is either the old version or the new one, never half of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


@contextmanager
def locked():
    """One writer at a time for all exhibitions, across processes too. Never hold this during a download."""
    try:
        DATA.mkdir(parents=True, exist_ok=True)
        lock = FileLock(DATA / ".lock", timeout=10)
        lock.acquire()
    except (Timeout, OSError):
        raise ToolError("The exhibitions folder is busy or cannot be written. Nothing was changed. Tell the user to check the data folder, then try again.")
    try:
        yield
    finally:
        lock.release()


def folder() -> Path:
    return DATA / "exhibitions"


def new_id(title: str) -> str:
    """An id that no saved, deleted or damaged exhibition has used. Call while holding the lock."""
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")[:40].strip("-") or "exhibition"
    while True:
        exhibition_id = f"{slug}-{secrets.token_hex(4)}"
        if not any(os.path.lexists(f / f"{exhibition_id}.json") for f in (folder(), DATA / "previous")):
            return exhibition_id


def load(exhibition_id: str) -> dict:
    unknown = ToolError("No exhibition has that id. Call list_exhibitions to see the valid ids.")
    if not re.fullmatch(ID_PATTERN, exhibition_id):
        raise unknown
    path = folder() / f"{exhibition_id}.json"
    try:
        if os.path.lexists(path) and not path.is_file():
            raise ValueError("not an ordinary file")  # a pipe or folder could hang or crash the read
        ex = Exhibition.model_validate(json.loads(path.read_text("utf-8")))
        if ex.id != exhibition_id:
            raise ValueError("the id inside does not match the file name")
        return ex.model_dump()
    except FileNotFoundError:
        raise unknown
    except (ValueError, TypeError, OSError, RecursionError):
        raise ToolError(
            f"The file data/exhibitions/{path.name} is damaged. It was left untouched. Do not try to overwrite it. "
            f"Tell the user to repair or remove it; the last good copy, if there is one, is data/previous/{path.name}."
        )


def everything() -> list[dict]:
    """All exhibitions, newest first. A damaged file is marked and never hides the others."""
    try:
        names = os.listdir(folder())
    except FileNotFoundError:
        return []
    except OSError as e:  # guessing "none" here would let a duplicate title through
        raise ToolError(f"The exhibitions folder cannot be read ({e.strerror or 'disk error'}). Nothing was changed. Tell the user to check the permissions of data/exhibitions.")
    out = []
    for name in names:
        if not re.fullmatch(ID_PATTERN, name.removesuffix(".json")) or not name.endswith(".json"):
            continue
        try:
            changed = (folder() / name).stat().st_mtime
        except OSError:
            changed = 0
        try:
            ex = load(name.removesuffix(".json"))
            out.append((changed, {"id": ex["id"], "title": ex["title"], "works": len(ex["works"]), "revision": ex["revision"]}))
        except ToolError:
            if os.path.lexists(folder() / name):  # not deleted a moment ago
                out.append((changed, {"id": name.removesuffix(".json"), "damaged": True}))
    return [e for _, e in sorted(out, key=lambda x: (-x[0], x[1]["id"]))]


def title_owner(title: str) -> str | None:
    return next((e["id"] for e in everything() if e.get("title", "").casefold() == title.casefold()), None)


def title_taken(owner: str, title: str) -> ToolError:
    return ToolError(f"'{title}' is already saved as {owner}. Nothing was changed. Call get_exhibition with that id; use a new title only if the user wants a second exhibition.")


def save(ex: dict) -> None:
    """Call only while holding the lock. Keeps the last good version first."""
    body = Exhibition.model_validate(ex).model_dump_json(indent=2).encode()
    path = folder() / f"{ex['id']}.json"
    try:
        if path.exists():
            write_atomic(DATA / "previous" / path.name, path.read_bytes())
        write_atomic(path, body)
    except OSError as e:
        raise ToolError(f"The save was not confirmed ({e.strerror or 'disk error'}). Do not try again yet. Call list_exhibitions or get_exhibition to check, then tell the user to check disk space and folder permissions.")
