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
from typing import Literal

from fastmcp.exceptions import ToolError
from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, Field, model_validator

DATA = Path(os.environ.get("MUSEUM_DATA") or Path(__file__).parent / "data")
ID_PATTERN = r"^[a-z0-9-]{1,40}-[0-9a-f]{8}$"
MIN_WORKS, MAX_WORKS, MAX_SECTIONS = 2, 8, 5

Mood = Literal["ember", "indigo", "moss", "ivory", "charcoal"]
Kind = Literal["journey", "face_to_face", "timeline", "colour_story", "spotlight"]
COUNTS = {"journey": (2, 8), "face_to_face": (2, 2), "timeline": (2, 8), "colour_story": (1, 8), "spotlight": (1, 1)}


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Work(Record):
    id: int = Field(ge=1)
    title: str = Field(min_length=1)
    date: str
    year: int | None
    culture: str
    about: str
    label: str = Field(min_length=1, max_length=240)
    aspect: float = Field(gt=0, allow_inf_nan=False)
    width_m: float | None = Field(gt=0, allow_inf_nan=False)
    height_m: float | None = Field(gt=0, allow_inf_nan=False)
    palette: list[str]


class Section(Record):
    kind: Kind
    heading: str = Field(min_length=1, max_length=60)
    work_ids: list[int]
    note: str = Field(max_length=200)


class Exhibition(Record):
    id: str = Field(pattern=ID_PATTERN)
    title: str = Field(min_length=1, max_length=60)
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


def section_problems(sections: list[dict], wall: list[int]) -> list[str]:
    """Everything wrong with a layout plan, so the model can fix it in one go."""
    out = []
    for n, s in enumerate(sections, 1):
        ids, (low, high) = s["work_ids"], COUNTS[s["kind"]]
        name = f"section {n} ({s['kind']})"
        if not low <= len(ids) <= high:
            out.append(f"{name} needs {low if low == high else f'{low} to {high}'} work_ids but has {len(ids)}")
        if len(set(ids)) != len(ids):
            out.append(f"{name} repeats a work id")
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
    ascii_title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title).strip("-")[:40].strip("-") or "exhibition"
    return f"{slug}-{secrets.token_hex(4)}"


def load(exhibition_id: str) -> dict:
    unknown = ToolError("No exhibition has that id. Call list_exhibitions to see the valid ids.")
    if not re.fullmatch(ID_PATTERN, exhibition_id):
        raise unknown
    path = folder() / f"{exhibition_id}.json"
    try:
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
        paths = sorted(folder().glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for p in paths:
        try:
            ex = load(p.stem)
            out.append({"id": ex["id"], "title": ex["title"], "works": len(ex["works"]), "revision": ex["revision"]})
        except ToolError:
            out.append({"id": p.stem, "damaged": True})
    return out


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
