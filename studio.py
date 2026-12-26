"""Night Museum studio: the web page around the curator. All of it is Prefab.

    uv run python studio.py             open http://127.0.0.1:8970
    uv run python studio.py --visitor   the same page, read-only

It holds the Gemini key and the signing key, runs one request at a time, and passes on the user's clicks.
It owns no rule about exhibitions: the museum server does.
"""
from __future__ import annotations

import argparse
import asyncio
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
from prefab_ui.actions import Fetch, SetInterval, SetState
from prefab_ui.app import PrefabApp
from prefab_ui.components import (H1, H2, H3, Button, Div, Embed, Form, Image, Input, Loader, Link, Row, Slot, Small, Span, Svg, Switch, Text)
from prefab_ui.components.control_flow import Else, ForEach, If
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route

import agent
import approval
import layouts

HERE = Path(__file__).parent
THREE = HERE / "node_modules" / "three" / "build" / "three.module.min.js"
EXAMPLES = ["Monsoon", "Moonlight", "Winter", "Longing", "Love", "Solitude"]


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


def brief(tool: str, ok: bool, result: str) -> str:
    """One readable line for the log on the page. The full result is in the log file."""
    if not ok:
        return result[:400]
    try:
        r = json.loads(result)
    except ValueError:
        return result[:200]
    if tool == "search_art":
        return f"{r['total']} paintings match. First: " + "; ".join(w["title"] for w in r["works"][:3])
    if tool == "list_exhibitions":
        return f"{len(r['exhibitions'])} saved"
    if tool == "get_exhibition":
        return f"{r['title']}: {len(r['works'])} works, version {r['revision']}"
    if r.get("status") == "waiting_for_user":
        return "Waiting for your decision. Nothing has been taken down."
    if r.get("status") == "saved":
        return f"Saved as {r['exhibition_id']}, version {r['revision']}, {r['works']} works"
    return result[:200]


class Studio:
    """What the page shows, kept here so that a reload or a second tab sees the same."""

    def __init__(self, factory, model, logs: Path, key: str, hide: list[str] | None = None, visitor: bool = False):
        self.museum = Museum(factory, self.noticed)
        self.model, self.logs, self.key, self.hide, self.visitor = model, logs, key, [*(hide or []), key], visitor
        self.task, self.stop = None, asyncio.Event()
        self.events, self.status, self.asked, self.answer, self.notice, self.last_decision = [], "", "", "", "", ""
        self.saved, self.show, self.stage, self.version, self.unseen, self.clock = [], None, None, int(time.time() * 1000), None, 0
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
                self.saved = [{"id": e["id"], "title": e.get("title") or e["id"], "damaged": bool(e.get("damaged")),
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
            self.task = asyncio.create_task(self.work(prompt, self.show))

    async def work(self, prompt: str, shown: dict | None) -> None:
        try:
            ex = await agent.read(self.museum, "get_exhibition", exhibition_id=shown["id"]) if shown else None
            if shown and (not ex or ex["revision"] != shown["revision"] or [w["id"] for w in ex["works"]] != [w["id"] for w in shown["wall"]]):
                self.notice = "The exhibition on the wall was changed or removed outside this page, so I did not start. Look at how it is now, then ask again."
                return  # "the second painting" would mean another one
            context = agent.on_screen(ex, self.last_decision)
            self.unseen = None
            log = agent.RunLog(self.logs, self.hide, self.heard)
            answer = re.sub(r"\*+", "", await agent.run_agent(self.museum, self.model, prompt, log, context, self.stop))
            self.answer = f"You decided about a change while the curator was working, so these words may be out of date: {answer}" if self.decided else answer
            if self.unseen:  # the curator changed something but did not open it
                await self.open(self.unseen)
        except Exception as e:
            self.answer = f"The museum server stopped working ({type(e).__name__}). Ask again, and it will be started again. {agent.CHECK}"
        finally:
            self.status = ""
            await self.settle()
            self.notice = self.notice.replace(BUSY, "").strip()  # no longer true

    def heard(self, e: dict) -> None:
        """Turn log events into lines on the page."""
        if e["event"] == "tool":
            args = ", ".join(f"{k}: {v if isinstance(v, (str, int)) else json.dumps(v, ensure_ascii=False)}" for k, v in e["args"].items())
            self.events.append({"tool": e["tool"], "args": args[:160] + ("..." if len(args) > 160 else ""), "result": brief(e["tool"], e["ok"], e["result"]), "ok": e["ok"]})
            self.status = "Thinking about the result"
        elif e["event"] == "model":
            headings = re.findall(r"\*\*(.+?)\*\*", e["thoughts"])
            self.status = "Using " + ", ".join(c["tool"] for c in e["calls"][:3]) if e["calls"] else headings[-1] if headings else "Thinking"
        elif e["event"] == "model_busy":
            self.status = f"Gemini is busy. Trying again in {e['waiting_seconds']} seconds"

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
        now = {"seq": self.clock, "version": self.version, "running": self.running, "status": self.status, "asked": self.asked, "events": self.events,
               "answer": self.answer, "notice": self.notice, "saved": self.saved, "visitor": self.visitor}
        fresh = seen != self.version
        return {"now": now, "fresh": fresh} | ({"show": self.show, "stage": self.stage} if fresh else {})

    async def shut(self) -> None:
        self.stop.set()
        if self.running:
            await asyncio.wait({self.task}, timeout=agent.TOOL_SECONDS)  # let a save in progress finish
        await self.museum.close()


# ---------- the page ----------
def take() -> list:
    """Put a server answer into the page state. An answer that is older than what is shown changes nothing."""
    newer = "$result.now.seq > now.seq"
    return [SetState("show", f"{{{{ $result.fresh && {newer} ? $result.show : show }}}}"), SetState("stage", f"{{{{ $result.fresh && {newer} ? $result.stage : stage }}}}"),
            SetState("now", f"{{{{ {newer} ? $result.now : now }}}}"), SetState("lost", False)]


def send(path: str, then: list | None = None, **body) -> list:
    return [SetState("busy", True), Fetch.post(path, headers={"X-Page-Token": "{{ page_token }}"}, body=body, on_success=[*take(), *(then or []), SetState("busy", False)],
                                               on_error=[SetState("busy", False), SetState("stale", True)])]


def asking(prompt: str) -> list:
    """A notice in the answer means that the request was not accepted, so the typed words stay."""
    return send("/ui/ask", [SetState("prompt", "{{ $result.now.notice ? prompt : '' }}")], prompt=prompt, seen="{{ now.version }}")


def desk() -> None:
    """The left side: the request, what the curator is doing, and the saved exhibitions."""
    with Div(css_class="nm-desk"):
        with Row(justify="between", align="center"):
            H1("Night Museum")
            with If("now.visitor"):
                Small("Visitor: read-only")
        with Form(gap=2, on_submit=asking("{{ prompt }}")):
            Input(name="prompt", max_length=agent.MAX_PROMPT, aria_label="A theme, or a change to this exhibition", placeholder="{{ show ? 'A new theme, or a change' : 'A theme, a mood, a season' }}")
            with If("now.running"):
                Button("Stop", variant="outline", button_type="button", on_click=send("/ui/stop"))
                with Row(gap=2, align="center", css_class="nm-status"):
                    Loader(size="sm")
                    Text("{{ now.status }}", css_class="nm-dim")
            with Else():
                Button("Ask the curator", disabled="{{ busy }}", button_type="submit")
        with If("lost"):
            Div(css_class="nm-notice", children=[Text("The studio is not answering. Start it if needed, then reload this page.")])
        with If("stale && !lost"):
            Div(css_class="nm-notice", children=[Text("That click was not accepted, probably because the studio was restarted. Reload this page, then try again.")])
        with If("now.notice"):
            Div(css_class="nm-notice", children=[Text("{{ now.notice }}")])
        with If("show.card"):
            with Div(css_class="nm-notice"):
                Text("A change waits for your decision. Nothing has been taken down yet. ")
                Link("Show it", href="#decision", target="_self")
        with If("now.answer"):
            with Div(css_class="nm-said"):
                H2("The curator")
                Text("{{ now.answer }}")
        with If("!now.running"):
            with Div():
                H2("Pick a theme")
                with Row(gap=2, css_class="nm-themes"):
                    for theme in EXAMPLES:
                        Button(theme, size="sm", variant="outline", disabled="{{ busy }}", on_click=asking(theme))
        with If("now.asked"):
            with Div(css_class="nm-log"):
                H2("Tool log")
                Text("{{ now.asked }}", css_class="nm-dim mb-3")
                with ForEach("now.events"):
                    with If("$item.ok"):
                        with Div(css_class="nm-event"):
                            Span("{{ $item.tool }}", css_class="nm-tool")
                            Text("{{ $item.args }}", css_class="nm-dim")
                            Text("{{ $item.result }}")
                    with Else():
                        with Div(css_class="nm-event nm-bad"):
                            Span("{{ $item.tool }} did not work", css_class="nm-tool")
                            Text("{{ $item.args }}", css_class="nm-dim")
                            Text("{{ $item.result }}")
        with If("now.saved.length > 0"):
            with Div(css_class="nm-list"):
                H2("Saved exhibitions")
                with ForEach("now.saved"):
                    with Div(css_class="nm-saved"):
                        with Div():
                            Text("{{ $item.title }}")
                            Text("{{ $item.line }}", css_class="nm-dim")
                        with If("!$item.damaged"):
                            Button("Open", size="sm", variant="outline", disabled="{{ busy }}", on_click=send("/ui/open", exhibition_id="{{ $item.id }}"))


def rehearsal(key: str, name: str) -> None:
    with Div():
        H3(name)
        Image(src=f"{{{{ show.card.{key}.image }}}}", alt=f"{{{{ show.card.{key}.title }}}}", css_class="nm-picture")
        Text(f"{{{{ show.card.{key}.title }}}}")
        Text(f"{{{{ show.card.{key}.line }}}}", css_class="nm-facts")
        Text(f"{{{{ show.card.{key}.label }}}}", css_class="nm-label")
        Small("AI-written label", css_class="nm-ai")


def approval_card() -> None:
    """Now and proposed, side by side. The buttons send back the fingerprint of exactly this card."""
    def choose(decision: str) -> list:
        return send("/ui/decide", decision=decision, **{k: f"{{{{ show.card.{k} }}}}" for k in ("exhibition_id", "change_id", "fingerprint")})
    with If("show.card"):
        with Div(css_class="nm-approval"):
            Svg('<svg xmlns="http://www.w3.org/2000/svg" id="decision" width="1" height="1"></svg>', width="1px", height="1px")  # the target of "Show it"; Prefab drops the id of a Div
            H2("{{ show.card.question }}")
            Text("{{ show.card.reason }}")
            with If("show.card.down"):
                with Div(css_class="nm-rehearsal"):
                    rehearsal("down", "On the wall now")
                    with If("show.card.up"):
                        rehearsal("up", "Proposed")
            H3("If you say yes")
            with ForEach("show.card.effects"):
                Text("{{ $item.text }}", css_class="nm-effect")
            with If("now.visitor"):
                Text("You are a visitor, so you cannot decide this.", css_class="mt-3")
            with Div(css_class="nm-choices"):
                Button("{{ show.card.yes }}", disabled="{{ busy || now.visitor }}", on_click=choose("approve"))
                Button("Keep as it is", disabled="{{ busy || now.visitor }}", on_click=choose("reject"))


def hall() -> None:
    """The 3D room. It stays outside the slot, so a new layout never restarts it. State reaches it through the address."""
    with Div(css_class="nm-hall"):
        Embed(url="/room#id={{ show ? show.id : '' }}&rev={{ show ? show.revision : 0 }}&real={{ real }}&focus={{ focus }}&step={{ step }}", aria_label="The gallery in 3D", css_class="nm-room")
        with If("!show"):
            with Div(css_class="nm-dark"):
                H1("The museum is dark")
                Text("Ask the curator for an exhibition and the lights come up.")
    with If("show"):
        with Div(css_class="nm-walk"):
            with ForEach("show.wall"):
                Button("{{ $index + 1 }}. {{ real && $item.size == 'Size unknown' ? 'Size unknown: ' : '' }}{{ $item.title }}", size="sm", variant="outline", css_class="nm-step", on_click=step_to("{{ $item.id }}"))
            Button("Whole wall", size="sm", variant="outline", on_click=step_to(""))
            Switch(name="real", label="True sizes", value=False)


def step_to(work: str) -> list:
    """`step` changes on every click, so the room listens even when the same painting is chosen again."""
    return [SetState("focus", work), SetState("step", "{{ step + 1 }}")]


def shell(first: dict, page_token: str) -> PrefabApp:
    state = {"now": first["now"], "show": first["show"], "stage": first["stage"], "prompt": "", "real": False, "focus": "", "step": 0, "busy": False, "lost": False, "stale": False, "page_token": page_token}
    look = SetInterval(1000, while_="{{ true }}", on_tick=Fetch.get("/ui/now?seen={{ now.version }}", on_success=take(), on_error=SetState("lost", True)))
    with PrefabApp(title="Night Museum", mode="dark", state=state, css=[layouts.CSS], on_mount=look) as app:
        with Div(css_class="nm-studio"):
            desk()
            with Div():
                approval_card()
                hall()
                Slot("stage")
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
            studio.status = "Stopping"

    async def open_one(body):
        await studio.open(str(body.get("exhibition_id")))
        await studio.settle()

    async def decide(body):
        card = {k: body.get(k) for k in ("exhibition_id", "change_id", "fingerprint")}
        if body.get("decision") in ("approve", "reject") and all(isinstance(v, str) for v in card.values()):
            await studio.decide(card, body["decision"])
        else:
            studio.notice = "That click did not say what to decide. Nothing was changed. Reload the page and try again."

    async def home(request):
        html = shell(studio.snapshot(), token).html(renderer_mode="bundled")
        policy = "default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; frame-ancestors 'none'; form-action 'self'"
        return HTMLResponse(html, headers={"Cache-Control": "no-store", "Content-Security-Policy": policy})

    async def now(request):
        seen = request.query_params.get("seen", "")
        return JSONResponse(studio.snapshot(int(seen) if re.fullmatch(r"\d{1,15}", seen) else 0), headers={"Cache-Control": "no-store"})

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

    @contextlib.asynccontextmanager
    async def lifespan(app):
        await studio.begin()
        yield
        await studio.shut()

    return Starlette(
        routes=[Route("/", home), Route("/ui/now", now), Route("/img/{id}.jpg", image),
                Route("/ui/room", room), Route("/room", own("room.html", "text/html")), Route("/hang.js", own("hang.js", "text/javascript")), Route("/three.js", library),
                *(Route(f"/ui/{name}", guarded(f), methods=["POST"]) for name, f in (("ask", ask), ("stop", stop), ("open", open_one), ("decide", decide)))],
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
