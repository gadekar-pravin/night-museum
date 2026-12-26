"""Exhibition files: one JSON file each, checked in full on every load, saved atomically under one lock."""
from __future__ import annotations

import json
import os
import re
import secrets
import tempfile
import time
import unicodedata
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Annotated, Literal

from fastmcp.exceptions import ToolError
from filelock import FileLock, Timeout
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

DATA = Path(os.environ.get("MUSEUM_DATA") or Path(__file__).parent / "data")
ID_PATTERN = r"^[a-z0-9-]{1,40}-[0-9a-f]{8}$"
MIN_WORKS, MAX_WORKS, MAX_SECTIONS = 2, 8, 5

Mood = Literal["ember", "indigo", "moss", "ivory", "charcoal"]
Kind = Literal["journey", "face_to_face", "timeline", "colour_story", "spotlight", "scale_story", "catalogue"]
COUNTS = {"journey": (2, 8), "face_to_face": (2, 2), "timeline": (2, 8), "colour_story": (1, 8), "spotlight": (1, 1), "scale_story": (2, 8), "catalogue": (2, 8)}


# A real tag only. "moon < wind > rain" and "a<b and c>d" are words.
TAG = re.compile(r"""<!--[^<]*?-->|</?[a-z][\w:-]*(?:\s+[\w:@-]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s<>"']+))*\s*/?>""", re.I | re.S)


def clean(value, limit: int) -> str:
    """Make outside text safe to store and show: no tags, control characters or Prefab {{ }} marks, and not too long."""
    if not isinstance(value, str):
        return ""
    text = re.sub(r"[\ud800-\udfff\u202a-\u202e\u2066-\u2069]", "", value[: limit * 8 + 2000])  # broken characters, and marks that reverse text
    text, before = re.sub(r"[\x00-\x1f\x7f-\x9f\u2028\u2029]+", " ", text), None
    while text != before:  # removing one tag can leave another
        before, text = text, TAG.sub("", text)
    text = re.sub(r"\{{2,}|\}{2,}", lambda m: ("(" if m[0][0] == "{" else ")") * len(m[0]), text)
    text = re.sub(r"\s+", " ", text).strip()
    text, cut = (text, "") if len(text) <= limit else (text[: limit - 1].rstrip(), "…")
    return "" if all(unicodedata.category(c)[0] in "CZ" for c in text) else text + cut  # only invisible characters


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
    width_m: float | None = Field(gt=0, le=30, allow_inf_nan=False)  # the same limit as for the museum's own numbers
    height_m: float | None = Field(gt=0, le=30, allow_inf_nan=False)
    palette: list[Annotated[str, Field(pattern=r"^#[0-9a-f]{6}$")]] = Field(max_length=5)


class Section(Record):
    kind: Kind
    heading: text(60)
    work_ids: list[int] = Field(max_length=MAX_WORKS)
    note: text(200, least=0)


class Change(Record):
    """Something that would take a work down. It waits here, on the saved record, until the user decides."""
    id: str = Field(pattern=r"^[0-9a-f]{32}$")
    action: Literal["swap", "remove", "delete"]
    work_id: int | None
    new: Work | None
    sections: list[Section] = Field(max_length=MAX_SECTIONS)  # for a swap: the page afterwards, with its new words
    reason: text(200)


class Exhibition(Record):
    id: str = Field(pattern=ID_PATTERN)
    title: text(60)
    revision: int = Field(ge=1)
    mood: Mood
    works: list[Work] = Field(min_length=MIN_WORKS, max_length=MAX_WORKS)
    sections: list[Section] = Field(min_length=1, max_length=MAX_SECTIONS)
    change: Change | None = None

    @model_validator(mode="after")
    def consistent(self):
        ids = [w.id for w in self.works]
        problems = section_problems([s.model_dump() for s in self.sections], ids)
        if len(set(ids)) != len(ids):
            problems.append("a work appears twice")
        if c := self.change:
            if (c.action == "swap") != (c.new is not None) or (c.action == "delete") != (c.work_id is None):
                problems.append("the waiting change is incomplete")
            elif c.action != "delete" and (c.work_id not in ids or c.new and c.new.id in ids):
                problems.append("the waiting change does not fit the wall")
            else:  # a swap may change a section's words, never its kind, its works or its place
                page = sections_with(self.model_dump(), c.work_id, c.new.id) if c.new else []
                if [(s.kind, s.work_ids) for s in c.sections] != [(s["kind"], s["work_ids"]) for s in page]:
                    problems.append("the waiting change does not fit the page")
        if problems:
            raise ValueError("; ".join(problems))
        if self.change and self.change.action != "delete":
            Exhibition.model_validate(after(self.model_dump()))  # approving must never create a damaged file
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


def one_journey(title: str, ids: list[int]) -> dict:
    return {"kind": "journey", "heading": title, "work_ids": ids, "note": ""}


def sections_without(ex: dict, work_id: int) -> list[dict]:
    """The page once a work is gone: it leaves every section, and a section left with too few works goes too."""
    kept = [s | {"work_ids": [i for i in s["work_ids"] if i != work_id]} for s in ex["sections"]]
    kept = [s for s in kept if len(s["work_ids"]) >= COUNTS[s["kind"]][0]]
    return kept or [one_journey(ex["title"], [w["id"] for w in ex["works"] if w["id"] != work_id])]


def sections_with(ex: dict, old: int, new: int) -> list[dict]:
    """The page with one work in another's place."""
    return [s | {"work_ids": [new if i == old else i for i in s["work_ids"]]} for s in ex["sections"]]


def after(ex: dict) -> dict:
    """The exhibition if the waiting swap or removal is approved. The preview and the approval both use this."""
    c = ex["change"]
    works = [c["new"] if w["id"] == c["work_id"] else w for w in ex["works"]]
    return ex | {"works": [w for w in works if w], "sections": c["sections"] or sections_without(ex, c["work_id"]), "change": None}


CHARTS = {"scale_story": (2, "size chart", "known sizes", lambda w: w["width_m"] and w["height_m"]), "colour_story": (3, "lightness chart", "known colours", lambda w: w["palette"])}


def has_chart(s: dict, works: dict) -> bool:
    """A chart needs enough works with known values. The page and the approval card both ask here."""
    if s["kind"] not in CHARTS:
        return False
    need, _, _, known = CHARTS[s["kind"]]
    return sum(bool(known(works[i])) for i in s["work_ids"]) >= need


def chart_changes(ex: dict, new: dict) -> list[str]:
    """Charts that come or go with the change, in sections that stay."""
    before, later, c, out = {w["id"]: w for w in ex["works"]}, {w["id"]: w for w in new["works"]}, ex["change"], []
    for n, s in enumerate(ex["sections"], 1):
        ids = [c["new"]["id"] if c["new"] and i == c["work_id"] else i for i in s["work_ids"] if c["new"] or i != c["work_id"]]
        had, has = has_chart(s, before), len(ids) >= COUNTS[s["kind"]][0] and has_chart(s | {"work_ids": ids}, later)
        if len(ids) >= COUNTS[s["kind"]][0] and had != has:
            need, chart, known, _ = CHARTS[s["kind"]]
            out.append(f"Section {n} '{s['heading']}' " + (f"gets a {chart}, because {need} of its works now have {known}." if has else f"loses its {chart}, because it needs {need} works with {known}."))
    return out


def by_date(ids: list[int], works: dict) -> list[int]:
    """The order of a timeline: by year, and works without a year at the end."""
    return sorted((i for i in ids if works[i]["year"] is not None), key=lambda i: works[i]["year"]) + [i for i in ids if works[i]["year"] is None]


def moved_in_time(ex: dict, new: dict) -> list[str]:
    """A timeline hangs by date, so a swapped work may stand somewhere else in it."""
    old, fresh, out = ex["change"]["work_id"], ex["change"]["new"]["id"], []
    before, later = {w["id"]: w for w in ex["works"]}, {w["id"]: w for w in new["works"]}
    for n, s in enumerate(ex["sections"], 1):
        if s["kind"] == "timeline" and old in s["work_ids"]:
            year = later[fresh]["year"]
            if (before[old]["year"] is None) != (year is None):
                out.append(f"Section {n} '{s['heading']}' is ordered by date. The new work has " + ("no known year, so it is not on the date line." if year is None else "a known year, so it goes onto the date line."))
                continue
            after_swap = by_date([fresh if i == old else i for i in s["work_ids"]], later)
            if [fresh if i == old else i for i in by_date(s["work_ids"], before)] != after_swap:
                out.append(f"Section {n} '{s['heading']}' is ordered by date, so the new work stands in another place there.")
    return out


def effects(ex: dict) -> list[str]:
    """Everything the waiting change does, in plain words for the approval card."""
    c = ex["change"]
    if c["action"] == "delete":
        return [f"All {len(ex['works'])} works come down and the exhibition leaves the list.", f"A copy stays in data/previous/{ex['id']}.json."]
    new, out = after(ex), []
    if c["action"] == "swap":
        out.append("The new work takes the same place on the wall and is in the same sections.")
        for n, (old, s) in enumerate(zip(ex["sections"], new["sections"]), 1):
            if old["heading"] != s["heading"]:
                out.append(f"Section {n} '{old['heading']}' will be called '{s['heading']}'.")
            if old["note"] != s["note"]:
                out.append(f"The text of section {n} will be: {s['note']}" if s["note"] else f"Section {n} loses its text: {old['note']}")
        return out + moved_in_time(ex, new) + chart_changes(ex, new)
    left = [len([i for i in s["work_ids"] if i != c["work_id"]]) for s in ex["sections"]]
    least = [COUNTS[s["kind"]][0] for s in ex["sections"]]
    for n, (s, now, need) in enumerate(zip(ex["sections"], left, least), 1):
        if now < need:
            out.append(f"Section {n} '{s['heading']}' also goes, because it needs {need} work{'s' if need > 1 else ''}.")
        elif now < len(s["work_ids"]):
            out.append(f"Section {n} '{s['heading']}' keeps its text and its other {now} work{'s' if now > 1 else ''}.")
    out += chart_changes(ex, new)
    if all(now < need for now, need in zip(left, least)):
        out.append("One carousel of the remaining works replaces the page.")
    placed = lambda e: {i for s in e["sections"] for i in s["work_ids"]}
    out += [f"'{w['title']}' stays on the wall but is in no section." for w in new["works"] if w["id"] in placed(ex) - placed(new)]
    if not out:  # it hangs only below the sections
        out.append("The sections stay as they are. The work leaves 'Also on the wall'" + (", and that part goes with it." if len(ex["works"]) - len(placed(ex)) == 1 else " below them."))
    return out


def patiently(action, *args):
    """Windows refuses to replace or remove a file while someone reads it. That passes in a moment, so try again."""
    for wait in (0.02, 0.05, 0.1, None):
        try:
            return action(*args)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def write_atomic(path: Path, content: bytes) -> None:
    """The file is either the old version or the new one, never half of each."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        patiently(os.replace, tmp, path)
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
        ex = Exhibition.model_validate(json.loads(patiently(path.read_text, "utf-8")))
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
            out.append((changed, {"id": ex["id"], "title": ex["title"], "works": len(ex["works"]), "revision": ex["revision"], "waiting": ex["change"] is not None}))
        except ToolError:
            if os.path.lexists(folder() / name):  # not deleted a moment ago
                out.append((changed, {"id": name.removesuffix(".json"), "damaged": True}))
    return [e for _, e in sorted(out, key=lambda x: (-x[0], x[1]["id"]))]


def title_owner(title: str, besides: str = "") -> str | None:
    def same(t):  # an accent can be stored in two ways that look the same
        return unicodedata.normalize("NFC", unicodedata.normalize("NFC", t).casefold())
    return next((e["id"] for e in everything() if e["id"] != besides and same(e.get("title", "")) == same(title)), None)


def title_taken(owner: str, title: str) -> ToolError:
    return ToolError(f"'{title}' is already saved as {owner}. Nothing was changed. Call get_exhibition with that id; use a new title only if the user wants a second exhibition.")


def keep_copy(ex: dict) -> None:
    """The wall as it was. A waiting change is left out, so putting the copy back by hand never revives a decided one."""
    ex = ex | ({"change": None, "revision": ex["revision"] + 1} if ex["change"] else {})
    write_atomic(DATA / "previous" / f"{ex['id']}.json", Exhibition.model_validate(ex).model_dump_json(indent=2).encode())


def save(ex: dict) -> None:
    """Call only while holding the lock. Keeps the version before it first."""
    body = Exhibition.model_validate(ex).model_dump_json(indent=2).encode()
    path = folder() / f"{ex['id']}.json"
    for part in (folder(), DATA / "previous"):  # half-written files from a process that was killed; only the lock holder writes here
        for left in part.glob(".tmp-*"):
            with suppress(OSError):
                left.unlink()
    try:
        if path.exists():
            keep_copy(Exhibition.model_validate_json(path.read_bytes()).model_dump())
        write_atomic(path, body)
    except OSError as e:
        raise ToolError(f"The save was not confirmed ({e.strerror or 'disk error'}). Do not try again yet. Call list_exhibitions or get_exhibition to check, then tell the user to check disk space and folder permissions.")


def delete(ex: dict) -> None:
    """Call only while holding the lock."""
    path = folder() / f"{ex['id']}.json"
    try:
        keep_copy(ex)
        patiently(path.unlink)
    except OSError as e:
        raise ToolError(f"The deletion was not confirmed ({e.strerror or 'disk error'}). Look at the list again to check, then at the permissions of the data folder.")
