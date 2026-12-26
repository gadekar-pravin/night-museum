"""Contract tests: no LLM and no internet. The agent tests use a scripted model."""
import asyncio
import json
import sys
from pathlib import Path

import pytest
from fastmcp import Client
from google.genai import types
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))
import agent
import museum_api
import museum_server as server
import store


def record(i, **over):
    return {"id": i, "title": f"Work {i}", "type": "Painting", "creation_date": "c. 1800", "creation_date_earliest": 1790,
            "culture": ["India"], "share_license_status": "CC0", "description": "Rain <i>falls</i>. {{ secret }}",
            "images": {"web": {"url": f"https://{museum_api.IMAGE_HOST}/{i}.jpg", "width": "900", "height": "450"}},
            "dimensions": {"image": {"width": 0.2, "height": 0.1}}} | over


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    art = {i: record(i) for i in range(1, 10)}
    art[20] = record(20, type="Sculpture")
    art[21] = record(21, share_license_status="Copyrighted")
    art[22] = record(22, images=None)

    def api_get(path, params=None):
        if path:
            if int(path) not in art:
                raise museum_api.ToolError(f"No artwork has id {path}. Call search_art and use an id from its results.")
            return {"data": art[int(path)]}
        hits = [] if params["q"] == "quantum computing" else list(art.values())[: params["limit"]]
        return {"data": hits, "info": {"total": len(hits)}}

    def save_image(url, target, artwork_id):
        target.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (200, 100), "teal").save(target)

    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(museum_api, "api_get", api_get)
    monkeypatch.setattr(museum_api, "save_image", save_image)
    monkeypatch.setattr(server, "SCOPES", {"museum:read", "museum:write"})
    return art


def call(name, **args):
    async def go():
        async with Client(server.mcp) as c:
            r = await c.call_tool(name, args, raise_on_error=False)
            text = r.content[0].text
            return (False, text) if r.is_error else (True, json.loads(text))
    return asyncio.run(go())


def plan(**over):
    return {"title": "Monsoon", "mood": "ember", "works": [{"id": i, "label": f"Label {i}"} for i in (1, 2, 3)],
            "sections": [{"kind": "face_to_face", "heading": "Two skies", "work_ids": [1, 3], "note": "Calm and storm"}]} | over


def test_tool_contract():
    async def go():
        async with Client(server.mcp) as c:
            return {t.name: t for t in await c.list_tools()}
    tools = asyncio.run(go())
    assert set(tools) == {"search_art", "list_exhibitions", "get_exhibition", "create_exhibition"}
    assert tools["create_exhibition"].input_schema["required"] == ["title", "mood", "works"]
    assert not tools["create_exhibition"].annotations.read_only_hint
    assert all(tools[n].annotations.read_only_hint for n in tools if n != "create_exhibition")


def test_create_then_read_back():
    ok, made = call("create_exhibition", **plan())
    assert ok and made["sections"] == ["face_to_face"]
    ok, ex = call("get_exhibition", exhibition_id=made["exhibition_id"])
    assert ok and [w["id"] for w in ex["works"]] == [1, 2, 3] and ex["revision"] == 1
    assert ex["works"][0]["about"] == "Rain falls. (( secret ))" and ex["works"][0]["width_m"] == 0.2
    assert call("list_exhibitions")[1]["exhibitions"] == [{"id": made["exhibition_id"], "title": "Monsoon", "works": 3, "revision": 1}]


def test_no_sections_gives_one_journey_of_everything():
    _, made = call("create_exhibition", **plan(sections=[]))
    ex = store.load(made["exhibition_id"])
    assert [(s["kind"], s["work_ids"]) for s in ex["sections"]] == [("journey", [1, 2, 3])]


@pytest.mark.parametrize("over, hint", [
    ({"mood": "rainy"}, "mood: Input should be 'ember'"),
    ({"works": [{"id": 1, "label": "a"}]}, "works: List should have at least 2"),
    ({"works": [{"id": i, "label": "a"} for i in range(1, 10)]}, "works: List should have at most 8"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 1, "label": "b"}]}, "works repeats [1]"),
    ({"works": [{"id": 1, "label": "<b></b>"}, {"id": 2, "label": "b"}]}, "label for 1 is blank"),
    ({"title": "  "}, "title is blank"),
    ({"sections": [{"kind": "hero", "heading": "h", "work_ids": [1]}]}, "sections.0.kind"),
    ({"sections": [{"kind": "face_to_face", "heading": "h", "work_ids": [1]}]}, "needs 2 work_ids but has 1"),
    ({"sections": [{"kind": "spotlight", "heading": "h", "work_ids": [9]}]}, "uses [9]"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 20, "label": "b"}], "sections": []}, "Artwork 20 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 21, "label": "b"}], "sections": []}, "Artwork 21 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 22, "label": "b"}], "sections": []}, "Artwork 22 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 99, "label": "b"}], "sections": []}, "Call search_art"),
])
def test_bad_plans_are_refused_with_advice_and_nothing_is_saved(over, hint):
    ok, text = call("create_exhibition", **plan(**over))
    assert not ok and hint in text and "pydantic" not in text
    assert store.everything() == []


def test_same_title_is_refused_and_names_the_saved_one():
    _, made = call("create_exhibition", **plan())
    ok, text = call("create_exhibition", **plan(title="  MONSOON "))
    assert not ok and made["exhibition_id"] in text and "get_exhibition" in text
    assert len(store.everything()) == 1


def test_two_creates_at_once_save_only_one():
    async def go():
        async with Client(server.mcp) as c:
            return await asyncio.gather(*(c.call_tool("create_exhibition", plan(), raise_on_error=False) for _ in range(6)))
    assert sum(not r.is_error for r in asyncio.run(go())) == 1 and len(store.everything()) == 1


def test_read_only_caller_cannot_write_and_no_file_appears(monkeypatch):
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    ok, text = call("create_exhibition", **plan())
    assert not ok and "Permission denied" in text and "Do not try again" in text
    assert not store.DATA.exists()


def test_empty_search_is_an_error_with_advice():
    ok, text = call("search_art", query="quantum computing")
    assert not ok and "broader" in text


@pytest.mark.parametrize("bad", ["../../etc/passwd", "monsoon", "monsoon-12345678", "", "a" * 61])
def test_unknown_or_hostile_ids(bad):
    ok, text = call("get_exhibition", exhibition_id=bad)
    assert not ok and ("list_exhibitions" in text or "Fix these fields" in text)


def test_damaged_file_is_explained_untouched_and_hides_nothing():
    _, a = call("create_exhibition", **plan())
    _, b = call("create_exhibition", **plan(title="Second"))
    path = store.folder() / f"{a['exhibition_id']}.json"
    path.write_text('{"id": "x"')
    ok, text = call("get_exhibition", exhibition_id=a["exhibition_id"])
    assert not ok and "damaged" in text and path.read_text() == '{"id": "x"'
    listed = {e["id"]: e.get("damaged", False) for e in call("list_exhibitions")[1]["exhibitions"]}
    assert listed == {a["exhibition_id"]: True, b["exhibition_id"]: False}


def test_failed_save_leaves_no_half_file(monkeypatch):
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left")))
    ok, text = call("create_exhibition", **plan())
    assert not ok and "not confirmed" in text and "to check" in text
    assert list(store.folder().glob("*")) == [] and list(store.folder().glob(".tmp*")) == []


@pytest.mark.parametrize("w, h, name", [("900", "89", "long thin strip"), ("100", "400", "long thin strip"), ("900", "600", "wide"), ("600", "900", "tall"), ("9", "9", "square"), (None, "9", "unknown"), ("9", "0", "unknown")])
def test_search_tells_the_curator_the_shape(w, h, name):
    assert museum_api.shape({"images": {"web": {"width": w, "height": h}}}) == name


# ---------- the agent, with a scripted model ----------
def says(text=None, *calls):
    parts = ([types.Part(text=text)] if text else []) + [types.Part(function_call=types.FunctionCall(id=str(n), name=c, args=a)) for n, (c, a) in enumerate(calls)]
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])


class Script:
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.seen, self.tools = list(replies), [], []

    async def ask(self, contents, tools, log):
        self.seen, self.tools = list(contents), [t.name for t in tools]
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def run(model, tmp_path, secrets=()):
    log = agent.RunLog(tmp_path / "logs", list(secrets))

    async def go():
        async with Client(server.mcp) as c:
            return await agent.run_agent(c, model, "Make Monsoon", log)
    return asyncio.run(go()), log


def test_agent_finds_tools_and_saves(tmp_path):
    m = Script(says(None, ("search_art", {"query": "monsoon"})), says(None, ("create_exhibition", plan())), says("Done."))
    answer, log = run(m, tmp_path)
    assert answer == "Done." and "create_exhibition" in m.tools and store.everything()[0]["title"] == "Monsoon"
    assert [e["event"] for e in log.events] == ["prompt", "model", "tool", "model", "tool", "model", "answer"]


def test_agent_gets_the_error_and_a_repeat_is_stopped(tmp_path):
    bad = ("search_art", {"query": "quantum computing"})
    _, log = run(Script(says(None, bad), says(None, bad), says("Nothing fits.")), tmp_path)
    tools = [e for e in log.events if e["event"] == "tool"]
    assert "broader" in tools[0]["result"] and "already made exactly this call" in tools[1]["result"]


def test_agent_survives_unknown_tool_endless_calls_blank_replies_and_crashes(tmp_path):
    _, log = run(Script(says(None, ("rm_rf", {})), says("Sorry.")), tmp_path)
    assert "no tool called rm_rf" in log.events[2]["result"]
    assert "stopped after" in run(Script(says(None, ("list_exhibitions", {}))), tmp_path)[0]
    assert "did not give an answer" in run(Script(says()), tmp_path)[0]
    assert "had a problem" in run(Script(RuntimeError("boom sk-123")), tmp_path)[0]


def test_secrets_never_reach_the_logs(tmp_path):
    _, log = run(Script(says("The key is sk-123.")), tmp_path, ["sk-123"])
    assert "sk-123" not in log.path.read_text() + log.md.read_text()


def test_the_server_process_never_gets_the_gemini_key(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "sk-123")
    assert "sk-123" not in str(agent.museum(tmp_path).transport.env)
