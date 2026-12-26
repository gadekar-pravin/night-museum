"""Night Museum studio: the web page around the curator. All of it is Prefab.

    uv run python studio.py             open http://127.0.0.1:8970
    uv run python studio.py --visitor   the same page, read-only

It holds the Gemini key and the signing key, runs one request at a time, and passes on the user's clicks.
It owns no rule about exhibitions: the museum server does.
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import contextlib
import hmac
import json
import os
import re
import secrets
import socket
import sys
import time
from pathlib import Path

import uvicorn
from dotenv import load_dotenv
from prefab_ui.actions import Fetch, Focus, SetInterval, SetState, ToggleState
from prefab_ui.app import PrefabApp
from prefab_ui.components import (
    H1, H2, H3, Alert, Badge, Button, Card, CardContent, CardDescription,
    CardFooter, CardHeader, Column, Dialog, Div, Embed, Form, Grid, Image,
    Input, Kbd, Link, Loader, Row, Separator, Slot, Small, Span, Svg, Switch,
    Tab, Tabs, Text,
)
from prefab_ui.components.control_flow import Else, ForEach, If
from prefab_ui.use import Use
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Route

import agent
import approval
import how
import layouts
from layouts import send, take

HERE = Path(__file__).parent
THREE = HERE / "node_modules" / "three" / "build" / "three.module.min.js"
EXAMPLES = ["Monsoon", "Moonlight", "Winter", "Longing", "Love", "Solitude"]
CHOICE_SECONDS = 120  # how long the curator waits for a pick
DOING = {"ask_user": "Preparing a question for you", "search_art": "Searching the museum", "list_exhibitions": "Looking at the saved exhibitions", "get_exhibition": "Reading the exhibition", "show_exhibition": "Opening the exhibition",
         "create_exhibition": "Hanging the paintings", "update_exhibition": "Changing the exhibition", "swap_work": "Preparing a swap for you", "remove_work": "Preparing a change for you", "delete_exhibition": "Preparing a deletion for you"}
DONE = {"ask_user": "Asked you a question", "search_art": "Searched the museum", "list_exhibitions": "Looked at the saved exhibitions", "get_exhibition": "Read the exhibition", "show_exhibition": "Put it on the wall",
        "create_exhibition": "Saved a new exhibition", "update_exhibition": "Changed the exhibition", "swap_work": "Proposed a swap", "remove_work": "Proposed to take a work down", "delete_exhibition": "Proposed to delete the exhibition"}
NO_PICTURE = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 3 4" width="90" height="120"><rect width="3" height="4" fill="#8885"/></svg>'


BUSY = "The curator is still working on your last request. Wait, or press Stop."


class Museum:
    """The connection to the museum server, shared by the curator and the page. If the server dies, the next call starts it again."""

    def __init__(self, factory, seen=None):
        self.factory, self.seen = factory, seen or (lambda *a: None)
        self.client, self.reads, self.lock = None, set(), asyncio.Lock()

    async def connected(self):
        async with self.lock:
            if self.client is None:
                client = self.factory()
                await client.__aenter__()
                try:
                    self.reads = {t.name for t in await client.list_tools() if t.annotations and t.annotations.read_only_hint}
                except BaseException:  # do not leave a half-started server behind
                    with contextlib.suppress(Exception):
                        await client.close()
                    raise
                self.client = client
            return self.client

    async def drop(self, client) -> None:
        if client and self.client is client:
            self.client = None
            with contextlib.suppress(Exception):
                await asyncio.wait_for(client.close(), 5)

    async def close(self) -> None:
        await self.drop(self.client)

    async def _try(self, use, again: bool):
        client = await self.connected()
        try:
            return await use(client)
        except Exception:
            await self.drop(client)
            if not again:
                raise  # it may have been saved, so never send a change twice
        client = await self.connected()
        try:
            return await use(client)
        except Exception:
            await self.drop(client)
            raise

    async def list_tools(self):
        return await self._try(lambda c: c.list_tools(), again=True)

    async def call_tool(self, name: str, args: dict, refresh: bool = False, **options):
        """`refresh` reads again what is on the wall. It must never replace an exhibition that was opened meanwhile."""
        await self.connected()
        started = time.monotonic()
        result = await self._try(lambda c: c.call_tool(name, args, **options), again=name in self.reads)
        self.seen(name, result, started, refresh)
        return result


def words(result) -> str:
    return "".join(b.text for b in result.content if b.type == "text")


def plain(text: str) -> str:
    """The tools' messages are written for the curator. On the page, keep the facts and speak to the user."""
    text = re.sub(r"(Call [^.]*, then tell|Tell) the user to (\w)", lambda m: m[2].upper(), text)
    return re.sub(r"\s*\b(Do not|Tell the user|Ask the user|Call)\b[^.]*\.(?=\s|$)", "", text).strip()


def short(args: dict) -> str:
    """The arguments in one readable line. Lists are only counted, because the exhibition itself shows them."""
    return cut(", ".join(f"{k}: {len(v)} items" if isinstance(v, list) else f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in args.items()), 160)


def cut(text: str, most: int) -> str:
    return text if len(text) <= most else text[:most].rstrip() + "..."


def picks(args: dict) -> set:
    """The ids that the curator wants to hang. The model wrote these arguments, so nothing about them is certain."""
    lists = [v for v in (args.get("works"), args.get("add")) if isinstance(v, list)]
    return {w["id"] for works in lists for w in works if isinstance(w, dict) and type(w.get("id")) is int} | ({args["add_id"]} if type(args.get("add_id")) is int else set())


def brief(tool: str, ok: bool, result: str) -> str:
    """One readable line for the log on the page. The full result is in the log file."""
    if not ok:
        return result[:400]
    if tool == "show_exhibition":
        return result.replace("The user now sees", "You now see").replace("The page also asks the user", "The page also asks you").replace("at revision", "in version").replace("_", " ")
    if tool == "ask_user":
        return re.split(r"\. (?=Its id is |Decide yourself|Nothing is decided)", result)[0].replace("The user", "You", 1) + "."  # a title may hold a full stop, such as St. Jerome
    try:
        r = json.loads(result)
    except ValueError:
        return result[:200]
    if tool == "search_art":
        return f"{r['total']} {'painting matches' if r['total'] == 1 else 'paintings match'}. The first: " + "; ".join(cut(w["title"], 48) for w in r["works"][:3])
    if tool == "list_exhibitions":
        return f"{len(r['exhibitions'])} saved"
    if tool == "get_exhibition":
        return f"{r['title']}: {len(r['works'])} works, version {r['revision']}"
    if r.get("status") == "waiting_for_user":
        return "Waiting for your decision. Nothing has been taken down."
    if r.get("status") == "saved":
        return f"{r['works']} works saved as version {r['revision']}, in data/exhibitions/{r['exhibition_id']}.json"
    return result[:200]


class Studio:
    """What the page shows, kept here so that a reload or a second tab sees the same."""

    def __init__(self, factory, model, logs: Path, key: str, hide: list[str] | None = None, visitor: bool = False):
        self.museum = Museum(factory, self.noticed)
        self.model, self.logs, self.key, self.hide, self.visitor = model, logs, key, [*(hide or []), key], visitor
        self.task, self.stop = None, asyncio.Event()
        self.events, self.status, self.asked, self.answer, self.notice, self.last_decision = [], "", "", "", "", ""
        self.saved, self.show, self.stage, self.version, self.unseen, self.clock = [], None, None, int(time.time() * 1000), None, 0
        self.found, self.prints, self.tried, self.began, self.spent = [], {}, set(), 0.0, 0  # what the searches of this run brought up, their small pictures, and the time it took
        self.large, self.reading, self.two = {}, set(), asyncio.Semaphore(2)  # large pictures of works that someone looked at closely, and the ones on their way
        self.question, self.picked_one, self.until = None, None, 0.0  # the curator's open question as the server's page, the pick it waits for, and when it stops waiting
        self.counts = self.counted = 0  # the last list asked for, and the last one shown
        self.picked = self.fresh = 0.0  # when the call started that chose this exhibition, and the one that last read it
        self.changed, self.decided = {}, False  # when each exhibition last changed, and to which revision; whether the user decided during this run

    # ---------- what the museum server just said ----------
    def noticed(self, tool: str, result, started: float, refresh: bool = False) -> None:
        """Runs after every tool call, whoever made it. show_exhibition is what fills the stage."""
        r = result.structured_content
        if result.is_error or not isinstance(r, dict):
            return
        if tool == "show_exhibition":
            show = r["state"]["show"]
            when, revision = self.changed.get(show["id"], (0, 0))
            if started < when and show["revision"] < revision:
                return  # a slow answer from before a change or a deletion
            here = bool(self.show and self.show["id"] == show["id"])
            if not here if refresh else started < self.picked:
                return  # another exhibition was opened meanwhile
            if not refresh:
                self.picked = started  # this choice counts, even if a newer reading of the same exhibition is already shown
            if here and started < self.fresh:
                return
            self.fresh = started
            if show != self.show or r["view"] != self.stage:
                self.stage, self.show = r["view"], show
                self.version += 1
            if self.unseen == self.show["id"]:
                self.unseen = None
        elif tool not in self.museum.reads:
            i = r["exhibition_id"]
            self.changed[i] = (time.monotonic(), float("inf") if r["status"] == "deleted" else r["revision"])
            if tool != "decide_change":
                self.unseen = i
            elif r["status"] == "deleted":
                self.saved = [e for e in self.saved if e["id"] != i]
                if self.unseen == i:
                    self.unseen = None
                if self.show and self.show["id"] == i:
                    self.darken()

    def say(self, text: str) -> None:
        """Add to the notice. A later problem must not hide what was said about a save."""
        if text not in self.notice:
            self.notice = f"{self.notice} {text}".strip()

    def darken(self) -> None:
        self.stage, self.show, self.unseen = None, None, None
        self.version += 1

    async def open(self, exhibition_id: str, refresh: bool = False) -> None:
        started = time.monotonic()
        try:
            r = await self.museum.call_tool("show_exhibition", {"exhibition_id": exhibition_id}, refresh=refresh, raise_on_error=False)
            here = bool(self.show and self.show["id"] == exhibition_id and started >= self.fresh)  # an old error says nothing about a newer reading
            if r.is_error and (here or not refresh):
                self.say(plain(words(r)))
            if r.is_error and here:  # deleted or damaged: the wall must not show what is not saved
                self.changed[exhibition_id] = (time.monotonic(), float("inf"))
                self.darken()
        except Exception as e:
            self.say(f"The exhibition could not be opened, because the museum server stopped working ({type(e).__name__}). Try to open it again.")
            if refresh and self.show and self.show["id"] == exhibition_id and not any(e["id"] == exhibition_id for e in self.saved):
                self.darken()  # it could not be read, and the list says that it is gone

    async def recount(self) -> bool:
        """Read the list of saved exhibitions again. True when it is up to date."""
        self.counts += 1
        mine = self.counts
        with contextlib.suppress(Exception):  # the old list is better than none
            r = await self.museum.call_tool("list_exhibitions", {}, raise_on_error=False)
            if r.is_error:
                self.say(plain(words(r)))
            elif mine < self.counted:
                return True  # a newer answer is already shown
            else:
                self.counted = mine
                self.saved = [{"id": e["id"], "title": e.get("title") or e["id"], "damaged": bool(e.get("damaged")), "waiting": bool(e.get("waiting")),
                               "line": f"Damaged file. Repair or remove data/exhibitions/{e['id']}.json" if e.get("damaged") else f"{e['works']} works, version {e['revision']}" + (", waiting for you" if e["waiting"] else "")}
                              for e in r.structured_content["exhibitions"]]
                return True
        return False

    async def settle(self) -> None:
        """Make the page match what is saved, also when a change was saved but its answer was lost."""
        if not await self.recount():
            self.say("The saved exhibitions could not be read just now, so this page may be out of date. Open an exhibition to check again.")
        if self.show:
            await self.open(self.show["id"], refresh=True)

    async def begin(self) -> None:
        """At start, show what needs a decision, or else the newest exhibition."""
        await self.recount()
        with contextlib.suppress(Exception):
            if ex := await agent.newest(self.museum, waiting=True) or await agent.newest(self.museum):
                await self.open(ex["id"])

    # ---------- one request to the curator ----------
    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    def ask(self, prompt, seen=None) -> None:
        """`seen` is the version on the page that asks, so "the second painting" means the one that the user sees."""
        prompt = prompt.strip() if isinstance(prompt, str) else ""
        if self.running:
            self.notice = BUSY
        elif not prompt or len(prompt) > agent.MAX_PROMPT:
            self.notice = f"Write a request of 1 to {agent.MAX_PROMPT} characters. Yours has {len(prompt)}."
        elif seen is not None and str(seen) != str(self.version):
            self.notice = "The wall changed just now, maybe in another tab. This is how it is now. Look at it, then ask again."
        elif self.model is None:
            self.notice = "GEMINI_API_KEY is missing. Copy .env.example to .env, add your key, and start the studio again. Saved exhibitions still open."
        else:
            self.stop.clear()
            self.decided = False
            self.events, self.status, self.asked, self.answer, self.notice = [], "Reading your request", prompt, "", ""
            self.found, self.prints, self.tried, self.began = [], {}, set(), time.monotonic()
            self.task = asyncio.create_task(self.work(prompt, self.show))

    async def work(self, prompt: str, shown: dict | None) -> None:
        printers = [asyncio.create_task(self.develop()) for _ in range(3)]
        try:
            ex = await agent.read(self.museum, "get_exhibition", exhibition_id=shown["id"]) if shown else None
            if shown and (not ex or ex["revision"] != shown["revision"] or [w["id"] for w in ex["works"]] != [w["id"] for w in shown["wall"]]):
                self.notice = "The exhibition on the wall was changed or removed outside this page, so I did not start. Look at how it is now, then ask again."
                return  # "the second painting" would mean another one
            context = agent.on_screen(ex, self.last_decision)
            self.unseen = None
            log = agent.RunLog(self.logs, self.hide, self.heard)
            answer = re.sub(r"\*+", "", await agent.run_agent(self.museum, self.model, prompt, log, context, self.stop, self.put))
            self.answer = f"You decided about a change while the curator was working, so these words may be out of date: {answer}" if self.decided else answer
            if self.unseen:  # the curator changed something but did not open it
                await self.open(self.unseen)
        except Exception as e:
            self.answer = f"The museum server stopped working ({type(e).__name__}). Ask again, and it will be started again. {agent.CHECK}"
        finally:
            for p in printers:
                p.cancel()
            self.status = ""
            await self.settle()
            self.spent = round(time.monotonic() - self.began)
            self.notice = self.notice.replace(BUSY, "").strip()  # no longer true

    async def put(self, page: dict) -> int | None:
        """Show the curator's question and wait for a pick. None means that the user left it to the curator, or did not answer in time."""
        self.question, self.picked_one, self.until = page, asyncio.get_running_loop().create_future(), time.monotonic() + CHOICE_SECONDS
        self.status = "The curator asks you something"
        try:
            return await asyncio.wait_for(self.picked_one, CHOICE_SECONDS)
        except TimeoutError:
            return None
        finally:
            self.question = None

    def choose(self, choice_id, pick) -> None:
        """A click on the question. It counts only for the question that is open now, and only once."""
        choice = self.question["state"]["choice"] if self.question else {}
        if not choice or choice_id != choice["id"] or self.picked_one.done() or self.stop.is_set():
            self.notice = "That question is no longer open, so your pick was not used."
        elif type(pick) is not int or pick not in [0, *(o["id"] for o in choice["options"])]:
            self.notice = "That click did not say which painting. Try again."
        else:
            self.picked_one.set_result(pick or None)
            self.question, self.status = None, "Thinking about your pick" if pick else "Choosing"

    def heard(self, e: dict) -> None:
        """Turn log events into lines on the page."""
        if e["event"] == "tool":
            title = DONE.get(e["tool"], "Used a tool") if e["ok"] else f"{DOING.get(e['tool'], 'Using a tool')} did not work"
            self.events.append({"title": title, "at": f"{round(e.get('t', 0))} s", "call": f"{e['tool']}({short(e['args'])})", "result": brief(e["tool"], e["ok"], e["result"]), "ok": e["ok"], "tool": e["tool"],
                                "sent": cut(json.dumps(e["args"], ensure_ascii=False, indent=1), 3000), "got": cut(e["result"], 1200)})  # the whole answer is in the log file
            if e["tool"] == "search_art" and e["ok"]:
                self.consider(e["args"].get("query"), e["result"])
            if not e["ok"] and picks(e["args"]):
                self.light(set())  # these were refused, so they are not chosen after all
            self.status = "Thinking about the result"
        elif e["event"] == "tools":  # right after the read that brought them
            self.events[-1]["result"] += f". The curator now also has {', '.join(e['added'])}"
        elif e["event"] == "model":
            if chosen := set().union(*(picks(c["args"]) for c in e["calls"])):
                self.light(chosen)
            headings = re.findall(r"\*\*(.+?)\*\*", e["thoughts"])
            self.status = DOING.get(e["calls"][0]["tool"], f"Using {e['calls'][0]['tool'] or 'a tool'}") if e["calls"] else headings[-1] if headings else "Thinking"
        elif e["event"] == "model_busy":
            self.status = f"Gemini is busy. Trying again in {e['waiting_seconds']} seconds"

    def light(self, chosen: set) -> None:
        for search in self.found:
            for w in search["works"]:
                w["chosen"] = w["id"] in chosen

    def consider(self, query, result: str) -> None:
        """Put the paintings of one search on the page, each only once and at most 40 in all."""
        with contextlib.suppress(ValueError, KeyError, TypeError):
            r = json.loads(result)
            old = {w["id"] for search in self.found for w in search["works"]}
            new = [{"id": w["id"], "title": w["title"], "image": f"/found/{w['id']}.jpg", "chosen": False} for w in r["works"] if w["id"] not in old][: 40 - len(old)]
            if new:
                self.found.append({"line": f"{query}: {r['total']} {'painting' if r['total'] == 1 else 'paintings'} in the museum", "works": new})

    async def develop(self) -> None:
        """Fetch the small pictures during a run, one after another. The browser never waits for them, so they cannot hold up Stop.
        They use the museum connection only while it is there, and never start, close or retry it: that is the curator's."""
        while True:
            offered = self.question["state"]["choice"]["options"] if self.question else []  # first, because the user waits for these
            work, client = next((w for w in [*offered, *(w for search in self.found for w in search["works"])] if w["id"] not in self.tried), None), self.museum.client
            if not work or not client:
                await asyncio.sleep(0.2)
                continue
            self.tried.add(work["id"])
            with contextlib.suppress(Exception):
                [picture] = await asyncio.wait_for(client.read_resource(f"museum://preview/{work['id']}"), 40)
                self.prints[work["id"]] = base64.b64decode(picture.blob)

    def hangs(self, i: int) -> bool:
        return bool(self.show and any(w["id"] == i for w in self.show["wall"]))

    async def enlarge(self, i: int) -> tuple[int, bytes | None]:
        """The large picture of a work on the wall, or 503 for "not yet". It never waits long, because an open request holds up the browser and Ctrl+C."""
        if not self.hangs(i):
            return 404, None
        if i not in self.large:
            queue = [k for k, t in self.large.items() if not t.done() and k not in self.reading]
            for old in queue[:-3]:  # someone leafed through many paintings, so the first ones are no longer looked at
                self.large.pop(old).cancel()
            self.large[i] = asyncio.create_task(self.fetch_large(i))
        task = self.large[i]
        await asyncio.wait({task}, timeout=3)
        if not task.done():
            return 503, None
        if picture := None if task.cancelled() else task.result():
            return 200, picture
        if self.large.get(i) is task:
            del self.large[i]  # so that looking again tries again
        return 404, None

    async def fetch_large(self, i: int) -> bytes | None:
        """Like the small pictures, it never starts, closes or retries the museum connection."""
        with contextlib.suppress(Exception):
            async with self.two:
                self.reading.add(i)
                try:
                    [picture] = await asyncio.wait_for(self.museum.client.read_resource(f"museum://large/{i}"), 100)
                finally:
                    self.reading.discard(i)
                for old in [k for k, t in self.large.items() if t.done()][:-7]:  # some megabytes each, so only the last few stay
                    del self.large[old]
                return base64.b64decode(picture.blob)
        return None

    # ---------- the user's decision ----------
    async def decide(self, card: dict, decision: str) -> None:
        shown = self.show if self.show and self.show["card"] and self.show["card"]["change_id"] == card["change_id"] else None  # the wall can change while this waits
        try:
            r = await approval.decide(self.museum, self.key, card, decision)  # signs what was on the card, never fresher values
        except Exception as e:
            self.notice = f"The museum server stopped working ({type(e).__name__}). The change may or may not have been saved, so look at the wall and the saved exhibitions."
            self.decided, self.answer = True, ""  # it may say "waiting for your approval"
            self.last_decision = f"the user decided about a change to exhibition {card['exhibition_id']}, and it is not known whether that was saved"
        else:
            if r.is_error:
                self.notice = plain(words(r))
            else:
                action, yes = r.structured_content["action"], decision == "approve"
                self.decided, self.answer = True, ""  # it said "waiting for your approval", which is no longer true
                self.notice = {"swap": "Replacement hung and saved.", "remove": "Taken down and saved.", "delete": f"Deleted. A copy stays in data/previous/{card['exhibition_id']}.json."}[action] if yes else "Kept as it is."
                what = f"{'deleting' if action == 'delete' else f'the {action} in'} exhibition {card['exhibition_id']}"
                if shown:
                    old, new = shown["card"]["down"], shown["card"]["up"]
                    what = f"replacing {old['title']} with {new['title']}" if new else f"taking down {old['title']}" if old else f"deleting the exhibition '{shown['title']}'"
                copy = f", so it is gone; a copy is in data/previous/{card['exhibition_id']}.json" if yes and action == "delete" else ""
                self.last_decision = f"the user {'approved' if yes else 'said no to'} {what}{copy}"
        outcome = self.notice
        await self.settle()
        if outcome not in self.notice:  # a request from another tab replaced it meanwhile
            self.notice = f"{outcome} {self.notice}".strip()

    # ---------- for the page ----------
    def snapshot(self, seen: int = 0) -> dict:
        """`seq` always grows, even across restarts, so a slow old answer never replaces a newer one on the page."""
        self.clock = max(self.clock + 1, int(time.time() * 1000))
        calls, spent = len(self.events), round(time.monotonic() - self.began) if self.running else self.spent
        elsewhere = next((e for e in self.saved if e.get("waiting") and not (self.show and self.show["id"] == e["id"])), None)
        now = {"waiting": elsewhere, "found": self.found if self.running else [], "effort": f"{calls} tool {'call' if calls == 1 else 'calls'}, {spent} {'second' if spent == 1 else 'seconds'}", "seq": self.clock, "version": self.version, "running": self.running, "status": self.status, "asked": self.asked, "events": self.events,
               "answer": self.answer, "notice": self.notice, "saved": self.saved, "visitor": self.visitor}
        fresh, ready = seen != self.version, lambda w: w | {"image": f"/found/{w['id']}.jpg" + ("?ready" if w["id"] in self.prints else "")}  # a new address, so the page asks again
        now["found"] = [search | {"works": [ready(w) for w in search["works"]]} for search in now["found"]]
        choice = self.question and self.question["state"]["choice"]
        choice = choice and choice | {"options": [ready(o) for o in choice["options"]], "left": max(0, round(self.until - time.monotonic()))}
        return {"now": now, "choice": choice, "question": self.question and self.question["view"], "fresh": fresh} | ({"show": self.show, "stage": self.stage} if fresh else {})

    async def shut(self) -> None:
        self.stop.set()
        for task in self.large.values():
            task.cancel()
        if self.large:
            await asyncio.wait(self.large.values(), timeout=2)
        if self.running:
            await asyncio.wait({self.task}, timeout=agent.TOOL_SECONDS)  # let a save in progress finish
        await self.museum.close()


# ---------- the page ----------
def asking(prompt: str) -> list:
    """A notice in the answer means that the request was not accepted, so the typed words stay. Otherwise switch to the live tool log."""
    return send("/ui/ask", [SetState("prompt", "{{ $result.now.notice ? prompt : '' }}"), SetState("desk_tab", "{{ $result.now.notice ? desk_tab : 'log' }}")], prompt=prompt, seen="{{ now.version }}")


FILLED = "show || now.asked || now.saved.length > 0"  # there is something to put in the panel


def owl(css_class: str = "") -> None:
    """The curator's emblem. It stands wherever the curator speaks or works; its name is always written beside it or in the text."""
    with Div(css_class=f"nm-owl {css_class}"):
        Image(src="/pictures/owl.jpg", alt="")


def request_form() -> None:
    with Form(gap=2, on_submit=asking("{{ prompt }}"), css_class="nm-form"):
        Input(name="prompt", max_length=agent.MAX_PROMPT, aria_label="A theme, or a change to this exhibition", placeholder="{{ show ? 'A new theme, or a change' : 'A theme, a mood, a season' }}")
        Button("Ask the curator", disabled="{{ busy }}", button_type="submit", css_class="nm-ask")


def themes() -> None:
    with Row(gap=2, css_class="nm-themes"):
        for theme in EXAMPLES:
            Button(theme, size="sm", variant="outline", disabled="{{ busy }}", on_click=asking(theme))


def bulletin(up_close: bool = False) -> None:
    """What happens now, and what needs the user's attention. It stays at the top of the page, whatever is hidden or scrolled away.
    Beside a painting in the whole window, it also says what the hidden panel and bar would."""
    with Div(css_class="nm-now"):
        with If("now.running"):
            with Div(css_class="nm-working"):
                owl("nm-awake")
                with Div(css_class="nm-doing"):
                    with Row(gap=2, align="center"):
                        Text("{{ now.status }}", css_class="nm-status")
                        Loader(variant="dots", size="sm")
                    with If("choice"):
                        if up_close:
                            Text("Close this painting to answer.")
                        else:
                            Link("Show the question", href="#question", target="_self")
                    Text("{{ now.effort }}. Most requests take one to two minutes.", css_class="nm-dim")
                Button("Stop", variant="outline", on_click=send("/ui/stop"))
        notices(up_close)
        elsewhere()
        if up_close:
            with If("now.answer && now.answer != told"):  # only what the curator said since this painting was opened
                Text("{{ now.answer }}", css_class="nm-short")


def elsewhere() -> None:
    with If("now.waiting"):
        with Alert(variant="warning", css_class="nm-notice"):
            Text("{{ now.waiting.title }}: a change waits for your decision.")
            Button("Open", size="sm", variant="ghost", disabled="{{ busy }}", aria_label="Open {{ now.waiting.title }}", on_click=[SetState("zoom", ""), *send("/ui/open", exhibition_id="{{ now.waiting.id }}")])


def notices(up_close: bool = False) -> None:
    with If("lost"):
        Alert(variant="destructive", css_class="nm-notice", children=[Text("The studio is not answering. Start it if needed, then reload this page.")])
    with If("stale && !lost"):
        Alert(variant="warning", css_class="nm-notice", children=[Text("That click got no clear answer, and it may have worked. Look at the wall and the saved exhibitions first. If nothing changed, reload this page and try again.")])
    with If("now.notice && now.notice != read"):
        with Alert(variant="warning", css_class="nm-notice"):
            Text("{{ now.notice }}")
            Button("Close", size="sm", variant="ghost", aria_label="Close this message", on_click=SetState("read", "{{ now.notice }}"))
    with If("show.card"):
        with Alert(variant="warning", css_class="nm-notice"):
            Text("A change waits for your decision. Nothing has been taken down yet." + (" Close this painting to see it." if up_close else ""))
            if not up_close:
                Link("Show it", href="#decision", target="_self")


def shortcuts_dialog() -> None:
    """Keyboard shortcuts powered by PrefabApp.key_bindings."""
    with Dialog(title="Keyboard shortcuts", description="Active on the main page outside text fields."):
        Button("Shortcuts", size="sm", variant="ghost", css_class="nm-shortcuts-btn")
        with Column(gap=3, css_class="nm-shortcuts-list"):
            with Row(justify="between", align="center"):
                Text("Toggle curator panel")
                Kbd("[")
            with Row(justify="between", align="center"):
                Text("Step back to whole 3D wall")
                Kbd("0")
            with Row(justify="between", align="center"):
                Text("Close painting up close")
                Kbd("Esc")


def how_it_works() -> None:
    with If("now.running"):  # the curator may ask something: keep this tab, with its question and Stop
        Link("How it works", href="/how", target="_blank", css_class="nm-how-link")
    with Else():
        Link("How it works", href="/how", target="_self", css_class="nm-how-link")


def desk() -> None:
    """The left side: the request, live tool log, and saved exhibitions in Prefab Tabs."""
    with Div(css_class="nm-desk"):
        with Div(css_class="nm-head"):
            H1("Night Museum")
            with If("now.visitor"):
                Badge("Visitor: read-only", variant="warning", css_class="nm-visitor-badge")
            how_it_works()
            Button("Hide", id="nm-hide-panel", size="sm", variant="ghost", css_class="nm-fold", aria_label="Hide this panel", on_click=[ToggleState("panel"), Focus("nm-show-panel")])
        with If("now.answer"):
            with Card(css_class="nm-said"):
                with CardContent():
                    with Div(css_class="nm-speaker"):
                        owl()
                        H2("The curator")
                    Text("{{ now.answer }}")
        with Tabs(name="desk_tab", value="curator", variant="line", css_class="nm-desk-tabs"):
            with Tab("Curator", value="curator"):
                with Column(gap=5, css_class="nm-tab-body"):
                    with If("!now.running && show"):
                        request_form()
                    with If("!now.running && show"):
                        with Div():
                            H2("Pick a theme")
                            themes()
                    shortcuts_dialog()
            with Tab("Tool log", value="log"):
                with Div(css_class="nm-log nm-tab-body"):
                    with If("now.asked"):
                        Text("Your request: {{ now.asked }}", css_class="nm-dim")
                        Text("{{ now.effort }}", css_class="nm-dim mb-3")
                        with ForEach("now.events"):
                            with Card(css_class="nm-event nm-{{ $item.ok ? 'good' : 'bad' }}"):
                                with CardContent():
                                    with Div(css_class="nm-step-head"):
                                        Text("{{ $index + 1 }}. {{ $item.title }}", css_class="nm-did")
                                        Badge("{{ $item.at }}", variant="{{ $item.ok ? 'secondary' : 'destructive' }}", css_class="nm-time-badge")
                                    Text("{{ $item.call }}", css_class="nm-call")
                                    Text("{{ $item.result }}", css_class="nm-got")
                                    with Dialog(title="{{ $item.tool }}", description="What the model sent and what it got back. Long text that ends in ... is cut here. The log file has all of it."):
                                        Button("Call and answer", size="sm", variant="ghost", css_class="nm-raw-btn")
                                        with Column(gap=2):
                                            Small("Sent to {{ $item.tool }}")
                                            Text("{{ $item.sent }}", css_class="nm-raw")
                                            Small("Answer")
                                            Text("{{ $item.got }}", css_class="nm-raw")
                    with Else():
                        Text("No tool calls yet in this session. Ask the curator to watch MCP tool calls live.", css_class="nm-dim")
            with Tab("Saved", value="saved"):
                with Div(css_class="nm-list nm-tab-body"):
                    with If("now.saved.length > 0"):
                        with ForEach("now.saved"):
                            with Card(css_class="nm-saved-card"):
                                with Div(css_class="nm-saved"):
                                    with Div():
                                        with Row(gap=2, align="center"):
                                            Text("{{ $item.title }}")
                                            with If("$item.waiting"):
                                                Badge("Waiting", variant="warning", css_class="nm-saved-badge")
                                            with If("$item.damaged"):
                                                Badge("Damaged", variant="destructive", css_class="nm-saved-badge")
                                        Text("{{ $item.line }}", css_class="nm-dim")
                                    with If("!$item.damaged"):
                                        Button("Open", size="sm", variant="outline", disabled="{{ busy }}", aria_label="Open {{ $item.title }}", on_click=send("/ui/open", exhibition_id="{{ $item.id }}"))
                    with Else():
                        Text("No saved exhibitions yet.", css_class="nm-dim")


def strip() -> None:
    """A thin bar in place of the panel: when it is hidden, and before there is anything to put in it."""
    with Div(css_class="nm-strip"):
        Span("Night Museum", css_class="nm-brand")
        with If("now.visitor"):
            Badge("Visitor: read-only", variant="warning", css_class="nm-visitor-badge")
        with If(FILLED):
            Button("Show the curator", id="nm-show-panel", size="sm", variant="outline", on_click=[ToggleState("panel"), Focus("nm-hide-panel")])
        how_it_works()
        shortcuts_dialog()
        with If("now.answer"):
            Text("{{ now.answer }}", css_class="nm-short")


def rehearsal(key: str, name: str) -> None:
    with Card(css_class="nm-side nm-rehearsal-card"):
        H3(name)
        Image(src=f"{{{{ show.card.{key}.image }}}}", alt=f"{{{{ show.card.{key}.title }}}}", css_class="nm-picture")
        with Div():
            Text(f"{{{{ show.card.{key}.title }}}}", css_class="nm-name")
            Text(f"{{{{ show.card.{key}.line }}}}", css_class="nm-facts")
            Text(f"{{{{ show.card.{key}.label }}}}", css_class="nm-label")
            Use("nm-ai-badge")


def approval_card() -> None:
    """Now and proposed, side by side. The buttons send back the fingerprint of exactly this card."""
    def choose(decision: str) -> list:
        return send("/ui/decide", decision=decision, **{k: f"{{{{ show.card.{k} }}}}" for k in ("exhibition_id", "change_id", "fingerprint")})
    with If("show.card"):
        with Div(css_class="nm-decision"):
            Svg('<svg xmlns="http://www.w3.org/2000/svg" id="decision" width="1" height="1"></svg>', width="1px", height="1px")  # the target of "Show it"; Prefab drops the id of a Div
            with Card(css_class="nm-approval"):
                with CardHeader():
                    Badge("Approval required", variant="warning", css_class="nm-approval-badge")
                    H2("{{ show.card.question }}")
                    CardDescription("{{ show.card.reason }}", css_class="nm-reason")
                with CardContent():
                    with If("show.card.down"):
                        with Grid(columns=2, gap=6, css_class="nm-rehearsal"):
                            rehearsal("down", "On the wall now")
                            with If("show.card.up"):
                                rehearsal("up", "Proposed")
                    Separator(css_class="nm-approval-rule")
                    H3("If you say yes")
                    with ForEach("show.card.effects"):
                        Text("{{ $item.text }}", css_class="nm-effect")
                    Text("Nothing has been taken down yet.", css_class="nm-effect")
                    with If("now.visitor"):
                        Alert(variant="warning", css_class="nm-visitor-alert", children=[Text("You are a visitor, so you cannot decide this.", css_class="nm-effect")])
                with CardFooter(css_class="nm-choices"):
                    Button("{{ show.card.yes }}", disabled="{{ busy || now.visitor }}", on_click=choose("approve"))
                    Button("Keep as it is", disabled="{{ busy || now.visitor }}", on_click=choose("reject"))


def found() -> None:
    """The paintings that the curator's searches brought up, as they arrive. The chosen ones light up."""
    with Div(css_class="nm-found"):
        with ForEach("now.found") as search:
            with Div(css_class="nm-row"):
                Text("{{ $item.line }}", css_class="nm-query")
                with Div(css_class="nm-prints"):
                    with ForEach(search.works):
                        with If("$item.chosen"):
                            Image(src="{{ $item.image }}", alt="Chosen: {{ $item.title }}", css_class="nm-print nm-chosen")
                        with Else():
                            Image(src="{{ $item.image }}", alt="{{ $item.title }}", css_class="nm-print")


def hall() -> None:
    """The 3D room. It stays outside the slot, so a new layout never restarts it. State reaches it through the address."""
    with Div(css_class="nm-hall"):
        Embed(url="/room#id={{ show ? show.id : '' }}&rev={{ show ? show.revision : 0 }}&real={{ real }}&focus={{ focus }}&step={{ step }}", aria_label="The gallery in 3D", css_class="nm-room")
        with If("!show && !now.running"):
            with Div(css_class="nm-dark"):
                owl("nm-host")
                H1("What should the museum show tonight?")
                Text("Name a theme. An AI curator searches the open collection of the Cleveland Museum of Art, hangs five or six paintings and writes their labels.", css_class="nm-lead")
                request_form()
                themes()
        with If("!show && now.running"):
            with Div(css_class="nm-dark nm-busy"):
                H1("{{ now.asked }}")
                with If("now.found.length == 0"):
                    with Div(css_class="nm-blanks"):  # empty frames, lit in turn, until the first paintings arrive
                        for wide in (3, 5, 3.4, 6, 3):
                            Div(css_class="nm-blank", style={"--shape": f"{wide / 4}"})
                found()
    with If("show && now.running && now.found.length > 0"):
        with Div(css_class="nm-shelfful"):
            H2("The curator is looking at these")
            found()
    with If("show"):
        with Div(css_class="nm-walk"):
            with ForEach("show.wall"):
                Button("{{ $index + 1 }}{{ real && $item.size == 'Size unknown' ? ': size unknown' : '' }}", size="sm", variant="outline", css_class="nm-step", aria_label="Walk to {{ $index + 1 }}. {{ $item.title }}{{ real && $item.size == 'Size unknown' ? ', size unknown' : '' }}", on_click=step_to("{{ $item.id }}"))
            Button("Whole wall", size="sm", variant="outline", on_click=step_to(""))
            Switch(name="real", label="True sizes", value=False)


def close_up() -> None:
    """One painting in the whole window. The page behind it is hidden, also from the keyboard, so what happens now is said here too."""
    with If("zoom"):
        with Div(css_class="nm-zoom"):
            bulletin(up_close=True)
            Embed(url="/zoom#id={{ zoom }}&from={{ zoom_from }}", aria_label="The painting up close", css_class="nm-lens")
            Button("Close", variant="outline", css_class="nm-close", aria_label="Close the painting", on_click=SetState("zoom", ""))


def step_to(work: str) -> list:
    """`step` changes on every click, so the room listens even when the same painting is chosen again."""
    return [SetState("focus", work), SetState("step", "{{ step + 1 }}")]


def shell(first: dict, page_token: str) -> PrefabApp:
    state = {"now": first["now"], "show": first["show"], "stage": first["stage"], "choice": first.get("choice"), "question": first.get("question"), "prompt": "", "desk_tab": "log" if first["now"].get("running") else "curator", "panel": True, "real": False, "focus": "", "step": 0, "zoom": "", "zoom_from": "", "told": "", "busy": False, "lost": False, "stale": False, "read": "", "page_token": page_token}
    follow = SetState("desk_tab", "{{ $result.now.running && !now.running && $result.now.seq > now.seq ? 'log' : desk_tab }}")  # a run that another tab started; a tab that the visitor picks during the run stays
    look = SetInterval(1000, while_="{{ true }}", on_tick=Fetch.get("/ui/now?seen={{ now.version }}&zoom={{ zoom }}", on_success=[follow, *take(), SetState("zoom", "{{ $result.gone && $result.gone == zoom ? '' : zoom }}")], on_error=SetState("lost", True)))
    shortcuts = {"Escape": SetState("zoom", ""), "[": SetState("panel", f"{{{{ zoom || !({FILLED}) ? panel : !panel }}}}"),  # beside a painting up close, its own keys count, and an empty museum has no panel yet
                 "0": [SetState("focus", "{{ zoom ? focus : '' }}"), SetState("step", "{{ zoom ? step : step + 1 }}")]}
    with PrefabApp(title="Night Museum", mode="dark", state=state, defs=layouts.DEFS, key_bindings=shortcuts, css=[layouts.CSS], on_mount=look) as app:
        with Div(css_class="nm-studio"):
            with If(f"panel && ({FILLED})"):
                desk()
            with Else():
                strip()
            bulletin()
            with Div(css_class="nm-main"):
                with If("question"):
                    Svg('<svg xmlns="http://www.w3.org/2000/svg" id="question" width="1" height="1"></svg>', width="1px", height="1px")
                    Slot("question")
                approval_card()
                hall()
                Slot("stage")
            close_up()
    return app


# ---------- the web server ----------
def create_app(studio: Studio, token: str, images: Path) -> Starlette:
    def guarded(handler):
        """Only our own page may change anything: it knows the token, and other websites do not."""
        async def endpoint(request):
            origin = request.headers.get("origin")
            if not hmac.compare_digest(request.headers.get("x-page-token", "").encode(), token.encode()) or (origin and origin != f"{request.url.scheme}://{request.headers.get('host')}"):
                return JSONResponse({"message": "Reload the page and try again."}, status_code=403)
            raw = b""
            async for chunk in request.stream():
                raw += chunk
                if len(raw) > 20_000:
                    return JSONResponse({"message": "Too long."}, status_code=413)
            try:
                body = json.loads(raw or b"{}")
                body = json.loads(json.dumps(body, ensure_ascii=False).encode("utf-8", "replace"))  # half an emoji, from a text cut in the middle, would end the server connection
                if not isinstance(body, dict):
                    raise ValueError
            except (ValueError, RecursionError):
                return JSONResponse({"message": "Bad request."}, status_code=400)
            studio.notice = ""
            await handler(body)
            return JSONResponse(studio.snapshot(), headers={"Cache-Control": "no-store"})
        return endpoint

    async def ask(body):
        studio.ask(body.get("prompt"), body.get("seen"))

    async def stop(body):
        if studio.running:
            studio.stop.set()
            studio.status, studio.question = "Stopping", None

    async def open_one(body):
        await studio.open(str(body.get("exhibition_id")))
        await studio.settle()

    async def decide(body):
        card = {k: body.get(k) for k in ("exhibition_id", "change_id", "fingerprint")}
        if body.get("decision") in ("approve", "reject") and all(isinstance(v, str) for v in card.values()):
            await studio.decide(card, body["decision"])
        else:
            studio.notice = "That click did not say what to decide. Nothing was changed. Reload the page and try again."

    async def choose(body):
        studio.choose(body.get("choice_id"), body.get("pick"))

    def page(app: PrefabApp, helper: str = "") -> HTMLResponse:
        html = app.html(renderer_mode="bundled")
        if helper:  # one of our own files; the last </body>, because the renderer's code may hold that text too
            start, end, rest = html.rpartition("</body>")
            html = f'{start}<script type="module" src="{helper}"></script>{end}{rest}'
        policy = "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; frame-ancestors 'none'; form-action 'self'"
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "Content-Security-Policy": policy})

    async def home(request):
        return page(shell(studio.snapshot(), token))

    async def how_page(request):
        return page(how.build(), "/tour.js")

    async def now(request):
        seen = request.query_params.get("seen", "")
        close = request.query_params.get("zoom", "")  # the painting that this page shows in the whole window; it closes when the work was taken down
        gone = close if re.fullmatch(r"[0-9]{1,10}", close) and not studio.hangs(int(close)) else ""
        return JSONResponse(studio.snapshot(int(seen) if re.fullmatch(r"[0-9]{1,15}", seen) else 0) | {"gone": gone}, headers={"Cache-Control": "no-store"})

    async def room(request):
        """What hangs in the 3D room now."""
        s = studio.show or {"id": None, "revision": 0, "mood": None, "wall": []}
        return JSONResponse({"id": s["id"], "revision": s["revision"], "mood": s["mood"], "works": s["wall"]}, headers={"Cache-Control": "no-store"})

    def own(file: str, kind: str):
        async def send_file(request):
            return FileResponse(HERE / file, media_type=kind, headers={"Cache-Control": "no-cache", "Content-Security-Policy": "default-src 'self' 'unsafe-inline' data: blob:; frame-ancestors 'self'"})
        return send_file

    async def library(request):
        """The one npm package. The room explains what to do when it is missing."""
        return FileResponse(THREE, media_type="text/javascript") if THREE.exists() else PlainTextResponse("Run npm install in the night-museum folder.", 404)

    async def image(request):
        path = images / f"{request.path_params['id']}.jpg"
        return FileResponse(path, media_type="image/jpeg") if re.fullmatch(r"[0-9]{1,10}", request.path_params["id"]) and path.is_file() else PlainTextResponse("Not found", status_code=404)

    async def considered(request):
        """A picture that is only being considered. An empty frame stands in for one that is not here yet, or cannot be loaded."""
        i = request.path_params["id"]
        if picture := studio.prints.get(int(i)) if re.fullmatch(r"[0-9]{1,10}", i) else None:
            return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})
        return Response(NO_PICTURE, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})

    async def large(request):
        """The picture for looking closely. 503 means that it is on its way."""
        i = request.path_params["id"]
        code, picture = await studio.enlarge(int(i)) if re.fullmatch(r"[0-9]{1,10}", i) else (404, None)
        return Response(picture, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"}) if picture else Response(status_code=code, headers={"Cache-Control": "no-store"})

    async def drawing(request):
        path = HERE / "pictures" / f"{request.path_params['name']}.jpg"
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"}) if re.fullmatch(r"[a-z0-9-]{1,40}", request.path_params["name"]) and path.is_file() else PlainTextResponse("Not found", status_code=404)

    async def font(request):
        path = HERE / "fonts" / f"{request.path_params['name']}.woff2"
        return FileResponse(path, media_type="font/woff2", headers={"Cache-Control": "max-age=86400"}) if re.fullmatch(r"[a-z-]{1,40}", request.path_params["name"]) and path.is_file() else PlainTextResponse("Not found", status_code=404)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await studio.begin()
        yield
        await studio.shut()

    return Starlette(
        routes=[Route("/", home), Route("/how", how_page), Route("/ui/now", now), Route("/img/{id}.jpg", image), Route("/found/{id}.jpg", considered), Route("/large/{id}.jpg", large), Route("/fonts/{name}.woff2", font), Route("/pictures/{name}.jpg", drawing),
                Route("/ui/room", room), Route("/room", own("room.html", "text/html")), Route("/hang.js", own("hang.js", "text/javascript")), Route("/zoom", own("zoom.html", "text/html")), Route("/zoom.js", own("zoom.js", "text/javascript")), Route("/tour.js", own("tour.js", "text/javascript")), Route("/three.js", library),
                *(Route(f"/ui/{name}", guarded(f), methods=["POST"]) for name, f in (("ask", ask), ("stop", stop), ("open", open_one), ("decide", decide), ("choose", choose)))],
        middleware=[Middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])], lifespan=lifespan)


def main() -> int:
    ask = argparse.ArgumentParser(description="Open the Night Museum studio in a browser.")
    ask.add_argument("--data", type=Path, default=HERE / "data")
    ask.add_argument("--logs", type=Path, default=HERE / "logs")
    ask.add_argument("--port", type=int, default=8970)
    ask.add_argument("--visitor", action="store_true", help="read-only")
    a = ask.parse_args()
    load_dotenv(HERE / ".env")
    if a.data.exists() and not a.data.is_dir():
        print(f"{a.data} is a file. Give --data a folder.", file=sys.stderr)
        return 2
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", a.port)) == 0:
            print(f"Port {a.port} is already in use. Close the other program, or add --port {a.port + 1}.", file=sys.stderr)
            return 2
    key, signing_key = os.environ.get("GEMINI_API_KEY", ""), secrets.token_hex(32)
    model = agent.GeminiModel(os.environ.get("GEMINI_MODEL") or "gemini-3.8-flash", key) if key else None
    scopes = "museum:read" if a.visitor else "museum:read museum:write"
    studio = Studio(lambda: agent.museum(a.data, scopes, signing_key), model, a.logs, signing_key, [key], a.visitor)
    print(f"\nNight Museum{' (visitor, read-only)' if a.visitor else ''}: open http://127.0.0.1:{a.port}\nPress Ctrl+C to stop.\n")
    if not key:
        print("GEMINI_API_KEY is missing, so the curator cannot work. Saved exhibitions still open.\n")
    if not THREE.exists():
        print('The 3D room needs one more step: run "npm install" in this folder. Until then, the paintings hang on a flat wall.\n')
    uvicorn.run(create_app(studio, secrets.token_urlsafe(24), a.data / "images"), host="127.0.0.1", port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
