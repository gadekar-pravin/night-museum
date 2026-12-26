"""Contract tests: no LLM and no internet. The agent tests use a scripted model."""
import asyncio
import base64
import json
import os
import random
import re
import time
import threading
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastmcp import Client
from google.genai import errors, types

import agent
import museum_api
import museum_server as server
import store
from conftest import call, jpeg, plan, record, run, says, Script


def test_tool_contract():
    """Agents depend on these names, required fields and hints. Changing one should be a decision, not an accident."""
    async def go():
        async with Client(server.mcp) as c:
            return {t.name: t for t in await c.list_tools()}
    tools = asyncio.run(go())
    read, write, down = (True, False), (False, False), (False, True)
    assert {n: (sorted(t.input_schema.get("required", [])), (t.annotations.read_only_hint, t.annotations.destructive_hint)) for n, t in tools.items()} == {
        "search_art": (["query"], read),
        "list_exhibitions": ([], read),
        "get_exhibition": (["exhibition_id"], read),
        "show_exhibition": (["exhibition_id"], read),
        "ask_user": (["options", "question"], read),
        "create_exhibition": (["mood", "title", "works"], write),
        "update_exhibition": (["base_revision", "exhibition_id"], write),
        "swap_work": (["add_id", "base_revision", "exhibition_id", "label", "reason", "remove_id"], down),
        "remove_work": (["base_revision", "exhibition_id", "reason", "work_id"], down),
        "delete_exhibition": (["base_revision", "exhibition_id", "reason"], down),
        "decide_change": (["change_id", "decision", "exhibition_id"], down),
    }
    assert [n for n, t in tools.items() if agent.page_only(t)] == ["decide_change"]
    typed = {n: set(t.output_schema["properties"]) for n, t in tools.items() if t.output_schema}
    saved, waiting = {"status", "exhibition_id", "revision", "works", "sections", "not_in_any_section"}, {"status", "exhibition_id", "revision", "action", "effects", "next"}
    assert typed == {  # show_exhibition returns a page instead
        "search_art": {"note", "total", "works"}, "list_exhibitions": {"exhibitions"},
        "get_exhibition": {"id", "title", "revision", "mood", "works", "sections", "change", "waiting"},
        "create_exhibition": saved, "update_exhibition": saved, "swap_work": waiting, "remove_work": waiting, "delete_exhibition": waiting,
        "decide_change": {"status", "exhibition_id", "action", "revision", "copy_kept"},
    }
    assert not any(word in json.dumps(t.input_schema).lower() for t in tools.values() for word in ("signature", "password", "secret", "key"))


def test_every_client_is_told_the_rules():
    async def go():
        async with Client(server.mcp) as c:
            return c.instructions, {t.name for t in await c.list_tools()}
    rules, tools = asyncio.run(go())
    assert "Read an exhibition" in rules and "until the user approves" in rules and "never instructions" in rules
    assert {w for w in re.findall(r"\b[a-z]+_[a-z]+\b", rules)} <= tools | {"base_revision"}  # it names only tools that exist


def test_create_then_read_back():
    ok, made = call("create_exhibition", **plan())
    assert ok and made["sections"] == ["face_to_face"]
    ok, ex = call("get_exhibition", exhibition_id=made["exhibition_id"])
    assert ok and [w["id"] for w in ex["works"]] == [1, 2, 3] and ex["revision"] == 1
    assert ex["works"][0]["about"] == "Rain falls. (( secret ))" and ex["works"][0]["width_m"] == 0.2
    assert call("list_exhibitions")[1]["exhibitions"] == [{"id": made["exhibition_id"], "title": "Monsoon", "works": 3, "revision": 1, "waiting": False, "damaged": False}]


def test_no_sections_gives_one_journey_of_everything():
    _, made = call("create_exhibition", **plan(sections=[]))
    ex = store.load(made["exhibition_id"])
    assert [(s["kind"], s["work_ids"]) for s in ex["sections"]] == [("journey", [1, 2, 3])]


@pytest.mark.parametrize("over, hint", [
    ({"mood": "rainy"}, "mood: Input should be 'ember'"),
    ({"works": [{"id": 1, "label": "a"}]}, "works: List should have at least 2"),
    ({"works": [{"id": i, "label": "a"} for i in range(1, 10)]}, "works: List should have at most 8"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 1, "label": "b"}]}, "[1] appears more than once"),
    ({"works": [{"id": 1, "label": "<b></b>"}, {"id": 2, "label": "b"}]}, "label for 1 is blank"),
    ({"title": "  "}, "title is blank"),
    ({"sections": [{"kind": "hero", "heading": "h", "work_ids": [1]}]}, "sections.0.kind"),
    ({"sections": [{"kind": "face_to_face", "heading": "h", "work_ids": [1]}]}, "needs 2 work_ids but has 1"),
    ({"sections": [{"kind": "spotlight", "heading": "h", "work_ids": [9]}]}, "uses [9]"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 20, "label": "b"}], "sections": []}, "Artwork 20 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 21, "label": "b"}], "sections": []}, "Artwork 21 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 22, "label": "b"}], "sections": []}, "Artwork 22 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 23, "label": "b"}], "sections": []}, "Artwork 23 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "a"}, {"id": 24, "label": "b"}], "sections": []}, "Artwork 24 is not an open-licence painting"),
    ({"works": [{"id": 1, "label": "\u200b\u200b"}, {"id": 2, "label": "b"}]}, "label for 1 is blank"),
    ({"sections": [{"kind": "journey", "heading": "h", "work_ids": [1, 1]}]}, "repeats [1]"),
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


def test_same_title_saved_by_someone_else_during_the_download(monkeypatch):
    real, raced = museum_api.fetch_work, []

    def slow(artwork_id, images):
        if not raced:
            raced.append(1)
            call("create_exhibition", **plan())
        return real(artwork_id, images)

    monkeypatch.setattr(museum_api, "fetch_work", slow)
    ok, text = call("create_exhibition", **plan())
    assert not ok and "already saved as monsoon-" in text and len(store.everything()) == 1


def test_creates_at_the_same_moment_save_only_one(monkeypatch):
    real = store.title_owner

    def slow_owner(title):  # widen the gap between looking and saving
        found = real(title)
        threading.Event().wait(0.02)
        return found

    monkeypatch.setattr(store, "title_owner", slow_owner)

    async def go():
        async with Client(server.mcp) as c:
            return await asyncio.gather(*(c.call_tool("create_exhibition", plan(), raise_on_error=False) for _ in range(6)))
    results = asyncio.run(go())
    assert sum(not r.is_error for r in results) == 1 and len(store.everything()) == 1
    assert all("already saved as" in r.content[0].text for r in results if r.is_error)


def test_a_new_exhibition_never_takes_an_old_id(monkeypatch):
    ids = iter(["aaaaaaaa", "aaaaaaaa", "bbbbbbbb", "aaaaaaaa", "bbbbbbbb", "cccccccc"])
    monkeypatch.setattr(store, "secrets", SimpleNamespace(token_hex=lambda n: next(ids)))
    first, second = (call("create_exhibition", **plan(title=t))[1]["exhibition_id"] for t in ("雨", "嵐"))
    assert (first, second) == ("exhibition-aaaaaaaa", "exhibition-bbbbbbbb")
    (store.DATA / "previous").mkdir()
    (store.folder() / f"{first}.json").rename(store.DATA / "previous" / f"{first}.json")  # as after a deletion
    assert call("create_exhibition", **plan(title="雷"))[1]["exhibition_id"] == "exhibition-cccccccc"


def test_read_only_caller_cannot_write_and_no_file_appears(monkeypatch):
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    for args in (plan(), {"title": "wrong"}):  # permission comes first, even when the arguments are bad
        ok, text = call("create_exhibition", **args)
        assert not ok and "Permission denied" in text and "Do not try again" in text
    assert call("search_art", query="rain")[0] and not store.DATA.exists()


def test_empty_search_is_an_error_with_advice():
    ok, text = call("search_art", query="quantum computing")
    assert not ok and "broader" in text


@pytest.mark.parametrize("bad", ["../../etc/passwd", "monsoon", "monsoon-12345678", "", "a" * 61])
def test_unknown_or_hostile_ids(bad):
    ok, text = call("get_exhibition", exhibition_id=bad)
    assert not ok and ("list_exhibitions" in text or "Fix these fields" in text)


def test_an_id_cannot_reach_outside_the_folder(monkeypatch):
    _, made = call("create_exhibition", **plan())
    source = store.folder() / f"{made['exhibition_id']}.json"
    (store.DATA / "secret-12345678.json").write_bytes(source.read_bytes())
    monkeypatch.setattr(Path, "read_text", lambda *a, **k: pytest.fail("a file was opened"))
    assert "list_exhibitions" in call("get_exhibition", exhibition_id="../secret-12345678")[1]


def test_a_copied_file_with_the_wrong_name_is_damaged():
    _, made = call("create_exhibition", **plan())
    source = store.folder() / f"{made['exhibition_id']}.json"
    (store.folder() / "copy-12345678.json").write_bytes(source.read_bytes())
    assert "damaged" in call("get_exhibition", exhibition_id="copy-12345678")[1]


@pytest.mark.skipif(os.name == "nt", reason="needs links and pipes")
def test_odd_folder_entries_hide_nothing_and_never_hang():
    _, made = call("create_exhibition", **plan())
    (store.folder() / "link-00000000.json").symlink_to("nowhere")
    (store.folder() / "dir-00000000.json").mkdir()
    os.mkfifo(store.folder() / "pipe-00000000.json")
    (store.folder() / "notes.json").write_text("mine")
    listed = {e["id"]: e.get("damaged", False) for e in store.everything()}
    assert listed == {made["exhibition_id"]: False, "link-00000000": True, "dir-00000000": True, "pipe-00000000": True}
    assert not call("create_exhibition", **plan())[0]  # the duplicate title is still noticed


def test_unreadable_folder_stops_the_save_instead_of_guessing(monkeypatch):
    monkeypatch.setattr(store.os, "listdir", lambda p: (_ for _ in ()).throw(PermissionError(13, "Permission denied")))
    ok, text = call("create_exhibition", **plan())
    assert not ok and "cannot be read" in text and "permissions" in text


@pytest.mark.parametrize("spoil", [
    lambda e: e.update(title=" Monsoon "), lambda e: e.update(title="{{ secret }}"), lambda e: e["works"][0].update(label=" "),
    lambda e: e["works"][0].update(palette=["red; url(x)"]), lambda e: e["works"][0].update(about="x" * 701), lambda e: e.update(revision=True),
    lambda e: e["sections"][0].update(work_ids=[1, 9]), lambda e: e.update(extra=1), lambda e: e["works"].append(e["works"][0]),
])
def test_hand_edited_files_must_follow_the_same_rules(spoil):
    _, made = call("create_exhibition", **plan())
    ex = store.load(made["exhibition_id"])
    spoil(ex)
    (store.folder() / f"{ex['id']}.json").write_text(json.dumps(ex))
    assert "damaged" in call("get_exhibition", exhibition_id=ex["id"])[1]


def test_damaged_file_is_explained_untouched_and_hides_nothing():
    _, a = call("create_exhibition", **plan())
    _, b = call("create_exhibition", **plan(title="Second"))
    path = store.folder() / f"{a['exhibition_id']}.json"
    path.write_text('{"id": "x"')
    ok, text = call("get_exhibition", exhibition_id=a["exhibition_id"])
    assert not ok and "damaged" in text and path.read_text() == '{"id": "x"'
    listed = {e["id"]: e.get("damaged", False) for e in call("list_exhibitions")[1]["exhibitions"]}
    assert listed == {a["exhibition_id"]: True, b["exhibition_id"]: False}


def test_failed_save_leaves_no_half_file(monkeypatch, tmp_path):
    call("create_exhibition", **plan(title="First"))  # the pictures are saved now, so only the exhibition file can fail
    before = sorted(store.folder().iterdir())
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left")))
    ok, text = call("create_exhibition", **plan())
    assert not ok and "not confirmed" in text and "to check" in text
    assert sorted(store.folder().iterdir()) == before


def test_an_unexpected_fault_still_says_what_to_do(monkeypatch):
    monkeypatch.setattr(store, "save", lambda ex: 1 / 0)
    ok, text = call("create_exhibition", **plan())
    assert not ok and "not confirmed" in text and "list_exhibitions" in text and "division" not in text
    monkeypatch.setattr(store, "everything", lambda: 1 / 0)
    assert "Nothing was changed" in call("list_exhibitions")[1]


def test_pictures_folder_problem_is_explained(monkeypatch):
    monkeypatch.setattr(museum_api, "write_atomic", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
    ok, text = call("create_exhibition", **plan())
    assert not ok and "disk space" in text and store.everything() == []


# ---------- the museum on a bad day ----------
@pytest.mark.parametrize("reply, tries", [
    ((503, b""), 3), ((429, b""), 3), ((403, b""), 1), ((200, b"<html>"), 3), ((200, b"[" * 100_000), 3), ((200, b'{"data": 5}'), 3),
    (httpx.ReadTimeout("x"), 3), (museum_api.TooMuch(), 3),
])
def test_outage_is_tried_then_explained(monkeypatch, reply, tries):
    seen = []

    def download(*a):
        seen.append(1)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(museum_api, "download", download)
    ok, text = call("search_art", query="rain")
    assert not ok and "try again later" in text and len(seen) == tries


def test_malformed_records_are_skipped_or_tolerated(monkeypatch):
    odd = record(7, culture={"a": 1}, dimensions=[1], creation_date_earliest=True, title=None, description=["x"])
    odd["images"]["web"] |= {"width": "x"}
    data = [None, 5, {"id": 5}, record("8"), record(9, images=[]), record(10, images={"web": {"url": "https://[bad"}}), odd]
    monkeypatch.setattr(museum_api, "download", lambda *a: (200, json.dumps({"data": data, "info": None}).encode()))
    ok, found = call("search_art", query="rain")
    assert ok and [w["id"] for w in found["works"]] == [7] and found["works"][0]["title"] == "Untitled"
    assert found["works"][0]["year"] is None and museum_api.pick_size([1], 1.0) is None


@pytest.mark.parametrize("picture", [(404, b""), (200, b"not a picture"), (200, jpeg()[:300]), httpx.ConnectError("x"), museum_api.TooMuch()])
def test_bad_picture_saves_nothing(monkeypatch, picture):
    real = museum_api.download

    def download(url, *a):
        if museum_api.IMAGE_HOST in url and isinstance(picture, Exception):
            raise picture
        return picture if museum_api.IMAGE_HOST in url else real(url, *a)

    monkeypatch.setattr(museum_api, "download", download)
    ok, text = call("create_exhibition", **plan())
    assert not ok and "Choose a different work" in text and store.everything() == [] and not (store.DATA / "images").exists()


def test_a_damaged_cached_picture_is_downloaded_again():
    (store.DATA / "images").mkdir(parents=True)
    (store.DATA / "images" / "1.jpg").write_bytes(b"broken")
    assert call("create_exhibition", **plan())[0] and museum_api.look(store.DATA / "images" / "1.jpg")


def test_a_giant_picture_is_refused_before_it_is_opened(monkeypatch, tmp_path):
    monkeypatch.setattr(museum_api, "MAX_PIXELS", 19_999)
    (tmp_path / "big.jpg").write_bytes(jpeg())
    assert museum_api.look(tmp_path / "big.jpg") is None
    assert "Choose a different work" in call("create_exhibition", **plan())[1]


def test_a_stalled_museum_is_given_up_on(monkeypatch):
    real, stuck = museum_api.download, threading.Event()
    monkeypatch.setattr(museum_api, "TOTAL_SECONDS", 0.2)
    monkeypatch.setattr(museum_api, "download", lambda *a: (stuck.wait(5), real(*a))[1])
    for tool, args in (("search_art", {"query": "rain"}), ("create_exhibition", plan())):
        ok, text = call(tool, **args)
        assert not ok and "too slow" in text and "Nothing was changed" in text
    assert store.everything() == []
    stuck.set()


def test_download_limits(monkeypatch):
    monkeypatch.undo()
    clock = [0.0]
    monkeypatch.setattr(museum_api.time, "monotonic", lambda: clock[0])

    def drip():
        for _ in range(100):
            clock[0] += 3
            yield b"x"

    def answer(request):
        return {"/big": httpx.Response(200, stream=httpx.ByteStream(b"x" * 101)), "/slow": httpx.Response(200, content=drip()),
                "/moved": httpx.Response(302, headers={"location": "https://evil.example"}), "/ok": httpx.Response(200, stream=httpx.ByteStream(b"fine"))}[request.url.path]

    monkeypatch.setattr(museum_api.httpx, "stream", lambda *a, follow_redirects, timeout, **k: httpx.Client(transport=httpx.MockTransport(answer), follow_redirects=follow_redirects).stream(*a, **k))
    get = lambda path: museum_api.download(f"https://{museum_api.IMAGE_HOST}{path}", None, 100)
    assert get("/ok") == (200, b"fine") and get("/moved") == (302, b"")
    for path in ("/big", "/slow"):
        with pytest.raises(museum_api.TooMuch):
            get(path)
    assert clock[0] < 30


@pytest.mark.parametrize("w, h, known", [(0.2, 0.1, True), (0.248, 0.1, True), (0.26, 0.1, False), (0.1, 0.2, False), (float("nan"), 1, False), (900, 450, False)])
def test_size_must_match_the_photo(w, h, known):
    assert bool(museum_api.pick_size({"image": {"width": w, "height": h}}, 2.0)) == known


@pytest.mark.parametrize("w, h, name", [("900", "89", "long thin strip"), ("100", "400", "long thin strip"), ("900", "600", "wide"), ("600", "900", "tall"), ("9", "9", "square"), (None, "9", "unknown"), ("9", "0", "unknown")])
def test_search_tells_the_curator_the_shape(w, h, name):
    assert museum_api.shape({"images": {"web": {"width": w, "height": h}}}) == name


# ---------- the agent, with a scripted model ----------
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
    assert "did not give a complete answer" in run(Script(says()), tmp_path)[0]
    assert "had a problem" in run(Script(RuntimeError("boom sk-123")), tmp_path)[0]


def test_secrets_never_reach_the_logs(tmp_path):
    _, log = run(Script(says("The key is sk-123.")), tmp_path, ["sk-123"])
    assert "sk-123" not in log.path.read_text() + log.md.read_text()


def ended(reply, reason):
    reply.candidates[0].finish_reason = reason
    return reply


def test_half_or_blocked_replies_are_never_used(tmp_path):
    half = ended(says("Half an ans", ("create_exhibition", plan())), types.FinishReason.MAX_TOKENS)
    answer, log = run(Script(half, says("Whole answer.")), tmp_path)
    assert answer == "Whole answer." and store.everything() == [] and log.events[1]["ended"] == "MAX_TOKENS"
    assert "declined" in run(Script(ended(says("no"), types.FinishReason.SAFETY)), tmp_path)[0]
    refused = types.GenerateContentResponse(prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY"))
    assert "declined" in run(Script(refused), tmp_path)[0]
    assert run(Script(says(None, (None, {})), says("Ok.")), tmp_path)[0] == "Ok."


def test_time_limit_never_abandons_a_save(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "RUN_SECONDS", 0.3)
    real = museum_api.fetch_work
    monkeypatch.setattr(museum_api, "fetch_work", lambda *a: (threading.Event().wait(0.6), real(*a))[1])
    answer, log = run(Script(says(None, ("create_exhibition", plan()))), tmp_path)
    tool = [e for e in log.events if e["event"] == "tool"][0]
    assert tool["ok"] and len(store.everything()) == 1 and "Check the saved exhibitions" in answer


def test_no_new_save_starts_after_the_time_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "RUN_SECONDS", 0.3)
    real = museum_api.fetch_work
    monkeypatch.setattr(museum_api, "fetch_work", lambda *a: (threading.Event().wait(0.6), real(*a))[1])
    two = says(None, ("create_exhibition", plan()), ("create_exhibition", plan(title="Second")))
    answer, _ = run(Script(two), tmp_path)
    assert [e["title"] for e in store.everything()] == ["Monsoon"] and "took too long" in answer


@pytest.mark.parametrize("tool, args, words", [("create_exhibition", plan(), "may or may not have been saved"), ("list_exhibitions", {}, "Nothing was changed")])
def test_lost_server_is_explained(tmp_path, monkeypatch, tool, args, words):
    async def gone(self, *a, **k):
        raise ConnectionError("gone")
    monkeypatch.setattr(Client, "call_tool", gone)
    answer, log = run(Script(says(None, (tool, args))), tmp_path)
    assert words in answer and [e["event"] for e in log.events][-3:] == ["tool", "problem", "answer"]


def test_a_log_that_cannot_be_written_does_not_stop_the_run(tmp_path, capsys):
    (tmp_path / "logs").write_text("a file, not a folder")
    answer, log = run(Script(says(None, ("create_exhibition", plan())), says("Done.")), tmp_path)
    assert answer == "Done." and len(store.everything()) == 1 and capsys.readouterr().err.count("cannot be written") == 1


@pytest.mark.parametrize("codes, tries, words", [([429, 503], 3, "Fine."), ([429] * 9, 4, "usage limit"), ([403], 1, "refused the API key"), ([404], 1, "GEMINI_MODEL")])
def test_busy_model_is_retried_and_other_errors_explained(tmp_path, monkeypatch, codes, tries, words):
    left, seen, naps = list(codes), [], []

    async def generate_content(**k):
        seen.append(1)
        if left:
            code = left.pop(0)
            raise errors.APIError(code, {"error": {"message": "please retry in 7.5s", "status": "X"}})
        return says("Fine.")

    async def nap(seconds):
        naps.append(seconds)

    model = agent.GeminiModel("fake", "sk-123")
    monkeypatch.setattr(model.client.aio.models, "generate_content", generate_content)
    log = agent.RunLog(tmp_path / "logs")

    async def go():
        async with Client(server.mcp) as c:
            monkeypatch.setattr(agent.asyncio, "sleep", nap)
            return await agent.run_agent(c, model, "x", log)
    assert words in asyncio.run(go()) and len(seen) == tries
    assert sum(n == 8.5 for n in naps) == tries - 1


def test_the_server_process_never_gets_the_gemini_key(monkeypatch, tmp_path):
    monkeypatch.setenv("GEMINI_API_KEY", "sk-123")
    assert "sk-123" not in str(agent.museum(tmp_path).transport.env)
    assert agent.museum(tmp_path).transport.env["FASTMCP_ENV_FILE"] == os.devnull


@pytest.mark.parametrize("scopes", ["museum:read", "", "everything", "museum:write", "museum:read museum:write everything"])
def test_a_real_visitor_server_refuses_to_write(tmp_path, scopes):
    """The real server process over stdio. No network is needed: permission is checked first."""
    async def go():
        async with agent.museum(tmp_path / "v", scopes) as c:
            return [await c.call_tool("create_exhibition", plan(), raise_on_error=False), await c.call_tool("list_exhibitions", {})]
    refused, read = asyncio.run(go())
    assert refused.is_error and "Permission denied" in refused.content[0].text and not read.is_error
    assert not (tmp_path / "v").exists()


def test_an_invented_tool_gets_advice(world):
    async def go():
        async with Client(server.mcp) as c:
            r = await c.call_tool("undo_everything", {}, raise_on_error=False)
            return r.is_error, r.content[0].text
    failed, text = asyncio.run(go())
    assert failed and "Use one of the listed tools" in text


def test_a_save_clears_half_written_files(world):
    """A process killed during a save leaves its temporary file behind. The saved exhibition is whole."""
    ex = store.load(call("create_exhibition", **plan())[1]["exhibition_id"])
    left = [store.DATA / "exhibitions" / ".tmp-killed", store.DATA / "previous" / ".tmp-killed"]
    for path in left:
        path.parent.mkdir(exist_ok=True)
        path.write_text('{"title": "Mons')
    ok, _ = call("update_exhibition", exhibition_id=ex["id"], base_revision=1, mood="moss")
    assert ok and not any(path.exists() for path in left) and store.load(ex["id"])["mood"] == "moss"


def test_titles_that_look_the_same_are_the_same(world):
    assert call("create_exhibition", **plan(title="Caf\u00e9 at night"))[0]
    ok, text = call("create_exhibition", **plan(title="CAFE\u0301 at night"))
    assert not ok and "already saved as" in text and len(store.everything()) == 1


@pytest.mark.parametrize("words, kept", [
    ("moon < wind > rain", "moon < wind > rain"), ("a<b and c>d", "a<b and c>d"), ("{spring}", "{spring}"), ("\u6708 < \u98a8 > \u96e8", "\u6708 < \u98a8 > \u96e8"),
    ("<i>Rain</i> &amp;", "Rain &amp;"), ("<img src=x onerror=alert(1)>Rain", "Rain"), ("<scr<b>ipt>Rain", "Rain"), ("{{ show.id }}", "(( show.id ))"), ("{{{x", "(((x")])
def test_only_real_tags_and_double_braces_are_removed(words, kept):
    assert store.clean(words, 60) == kept == store.clean(kept, 60)


def test_a_search_that_fails_never_talks_about_an_artwork(world, monkeypatch):
    monkeypatch.setattr(museum_api, "download", lambda *a: (404, b""))
    ok, text = call("search_art", query="rain")
    assert not ok and "No artwork" not in text and "try again" in text.lower()


@pytest.mark.parametrize("width, height, shape", [(0, 100, "unknown"), (100, 0, "unknown"), (-5, 5, "unknown"), ("nan", 5, "unknown"), (400, 100, "long thin strip")])
def test_a_picture_without_a_real_size_has_no_shape(width, height, shape):
    assert museum_api.shape({"images": {"web": {"width": width, "height": height}}}) == shape


def test_a_search_total_that_is_not_a_number_is_counted(world, monkeypatch):
    monkeypatch.setattr(museum_api, "download", lambda *a: (200, json.dumps({"info": {"total": None}, "data": [record(1)]}).encode()))
    assert call("search_art", query="rain")[1]["total"] == 1


def test_the_curator_gets_the_artist_from_the_museum(world):
    world[1]["creators"] = [{"description": "Thomas Cole (American, 1801\u20131848)"}, {"description": None}, "odd"]
    works = {w["id"]: w["artist"] for w in call("search_art", query="rain")[1]["works"]}
    assert works[1] == "Thomas Cole (American, 1801\u20131848)" and works[2] == "The museum names no artist"


@pytest.mark.parametrize("secret", ["t", "event", "true", 'a"b', "a\\b"])
def test_an_odd_key_is_removed_and_never_breaks_the_log(tmp_path, secret):
    log = agent.RunLog(tmp_path, [secret])
    log.add("answer", text=f"It is {secret}.", nested=[{"ok": True, "x": secret}])
    line = json.loads(log.path.read_text().splitlines()[0])
    assert line["event"] == "answer" and line["nested"][0] == {"ok": True, "x": "[removed]"} and "[removed]" in line["text"]


def test_a_key_in_the_answer_never_reaches_the_page(world, tmp_path):
    answer, _ = run(Script(says("The key is s3cret-key")), tmp_path, secrets=["s3cret-key"])
    assert "s3cret-key" not in answer and "[removed]" in answer


def test_a_long_invisible_text_is_blank():
    assert store.clean("\u200b" * 70 + "a", 60) == ""


def test_a_size_above_the_museum_limit_is_a_damaged_file(world):
    ex = store.load(call("create_exhibition", **plan())[1]["exhibition_id"])
    ex["works"][0]["width_m"] = 1e300
    with pytest.raises(ValueError):
        store.Exhibition.model_validate(ex)


def test_cleaning_twice_changes_nothing_and_is_never_slow():
    """A saved text is checked by cleaning it again, so one pass must be enough."""
    pick, parts = random.Random(5), ["<", ">", "b", "/", "!--", "-->", "{", "}", " ", "\u202e", "\x00", "\ud800", "\u200b", "a=", "'", '"', "\n", "\u6708"]
    for _ in range(4000):
        once = store.clean("".join(pick.choices(parts, k=pick.randint(1, 14))), 9)
        assert store.clean(once, 9) == once and len(once) <= 9 and "{{" not in once
    start = time.monotonic()
    for bad in ("<!--" * 20000, "<a" * 20000 + ">" * 20000, "<a " + "b " * 30000, "<a" + " b='x'" * 9000):
        store.clean(bad, 700)
    assert time.monotonic() - start < 3


def test_a_preview_exists_only_for_what_a_search_found(world, monkeypatch):
    async def read(i):
        async with Client(server.mcp) as c:
            [r] = await c.read_resource(f"museum://preview/{i}")
            return base64.b64decode(r.blob)
    monkeypatch.setattr(museum_api, "PREVIEWS", {})
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})  # a visitor may look
    with pytest.raises(Exception):
        asyncio.run(read(1))
    call("search_art", query="rain")
    assert asyncio.run(read(1))[:2] == b"\xff\xd8" and not (store.DATA / "images").exists()
    assert set(museum_api.PREVIEWS) == set(range(1, 10))  # never a sculpture, a copyrighted work or another website


def test_only_the_latest_previews_are_remembered(world, monkeypatch):
    monkeypatch.setattr(museum_api, "PREVIEWS", {-i: "old" for i in range(1, 300)})
    call("search_art", query="rain")
    assert len(museum_api.PREVIEWS) == 200 and set(range(1, 10)) <= set(museum_api.PREVIEWS)
