"""Contract tests for the page: the Prefab layouts, the live log, and the buttons. No LLM and no internet."""
import asyncio
import json
import re
import threading
import time

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

import agent
import layouts
import museum_api
import museum_server as server
import store
import studio as web
from conftest import Script, call, plan, says

KEY, TOKEN = "test-key", "page-token"
KINDS = {"journey": [1, 2, 3], "face_to_face": [1, 2], "timeline": [1, 2, 3], "colour_story": [1, 2, 3], "spotlight": [2]}
WHY = "It rains harder here"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(server, "APPROVAL_KEY", KEY)


def make(**over):
    return store.load(call("create_exhibition", **plan(**over))[1]["exhibition_id"])


def section(kind, **over):
    return {"kind": kind, "heading": f"The {kind}", "work_ids": KINDS[kind], "note": "A note"} | over


def show(ex):
    async def go():
        async with Client(server.mcp) as c:
            return await c.call_tool("show_exhibition", {"exhibition_id": ex["id"]})
    return asyncio.run(go())


def nodes(tree, kind=None):
    found = [tree] if isinstance(tree, dict) and (not kind or tree.get("type") == kind) else []
    for child in tree.values() if isinstance(tree, dict) else tree if isinstance(tree, list) else []:
        found += nodes(child, kind)
    return found


# ---------- the layouts ----------
PARTS = {"journey": "Carousel", "face_to_face": "Accordion", "timeline": "HoverCard", "colour_story": "Svg", "spotlight": "Metric"}


@pytest.mark.parametrize("kind", KINDS)
def test_every_section_kind_builds_from_its_own_parts(kind):
    r = show(make(sections=[section(kind)]))
    page = r.structured_content
    assert nodes(page["view"], PARTS[kind]) and f"nm-{kind}" in json.dumps(page["view"])
    pictures = {n["src"] for n in nodes(page["view"], "Image")}
    assert pictures == {f"{{{{ show.works.w{i}.image }}}}" for i in (1, 2, 3)}  # works the section leaves out are still on the wall
    assert page["state"]["show"]["works"]["w1"]["image"] == "/img/1.jpg"


def test_every_reference_on_the_page_has_a_value():
    page = show(make(sections=[section(k) for k in KINDS])).structured_content
    for ref in set(re.findall(r"{{ (show[\w.]+) }}", json.dumps(page["view"]))):
        value = page["state"]
        for step in ref.split("."):
            value = value[step]
        assert value not in (None, ""), ref


def test_outside_text_never_enters_the_component_tree():
    """Prefab evaluates double braces written into a component. State is shown as plain text, so everything must go there."""
    ex = make(sections=[section(k) for k in KINDS])
    marked = json.loads(json.dumps(ex))
    marked["title"] = "MARK {{ 1+1 }}"
    for w in marked["works"]:
        w |= dict.fromkeys(("title", "date", "culture", "about", "label"), "MARK {{ 1+1 }}")
    for s in marked["sections"]:
        s |= {"heading": "MARK {{ 1+1 }}", "note": "MARK {{ 1+1 }}"}
    marked["change"] = {"id": "0" * 32, "action": "swap", "work_id": 1, "new": marked["works"][1] | {"id": 9}, "sections": [], "reason": "MARK {{ 1+1 }}"}
    card = {"exhibition_id": ex["id"], "change_id": "0" * 32, "fingerprint": "f", "effects": ["MARK {{ 1+1 }}"]}
    page = layouts.build(marked, card).to_json()
    assert "MARK" not in json.dumps(page["view"]) and "MARK" in json.dumps(page["state"])


def test_different_plans_make_different_pages():
    a = show(make(sections=[section("journey")], mood="ember")).structured_content["view"]
    b = show(make(title="Two", sections=[section("spotlight"), section("timeline")], mood="ivory")).structured_content["view"]
    assert [n.get("type") for n in nodes(a)] != [n.get("type") for n in nodes(b)] and "nm-ember" in json.dumps(a) and "nm-ivory" in json.dumps(b)


def test_works_without_a_section_are_listed():
    ex = make(sections=[section("spotlight")])
    assert "Also on the wall" in json.dumps(show(ex).structured_content["view"])
    assert "Also on the wall" not in json.dumps(show(make(title="Two", sections=[section("journey")])).structured_content["view"])


def test_missing_facts_are_said_plainly(world):
    world[1] |= {"creation_date_earliest": None, "description": None, "dimensions": {}}
    world[2] |= {"creation_date_earliest": -500, "creation_date": "500s BCE"}
    page = show(make(sections=[section("timeline")])).structured_content
    w1, w2 = (page["state"]["show"]["works"][k] for k in ("w1", "w2"))
    assert (w1["size"], w2["date"]) == ("Size unknown", "500s BCE") and "not published" in w1["about"]
    lines = [n["style"]["left"] for n in nodes(page["view"], "Div") if "left" in (n.get("style") or {})]
    assert lines == ["0.0%", "100.0%"] and '"Undated"' in json.dumps(page["view"])


@pytest.mark.parametrize("years", [[0, .76, .865, .87, 1], [.5] * 8, [0, 0, 0, 1, 1, 1, 1, 1], [0, 1], [.5]])
def test_dots_on_the_timeline_never_cover_each_other(years):
    out = layouts.spread(years)
    assert all(b - a >= .0899 for a, b in zip(out, out[1:])) and 0 <= out[0] and out[-1] <= 1


def test_one_year_does_not_break_the_timeline():
    page = show(make(sections=[section("timeline")])).structured_content
    assert {n["style"]["left"] for n in nodes(page["view"], "Div") if "left" in (n.get("style") or {})} == {"50.0%", "59.0%", "68.0%"}


def test_the_model_gets_a_short_answer_not_the_page():
    r = show(make())
    assert len(r.content) == 1 and len(r.content[0].text) < 200 and "face_to_face" in r.content[0].text


def test_lightness():
    assert [layouts.lightness([c]) for c in ("#000000", "#777777", "#ffffff")] == [0, 50, 100]


# ---------- the studio ----------
@pytest.fixture
def studio(tmp_path):
    def build(*replies, visitor=False, model=True):
        s = web.Studio(lambda: Client(server.mcp), Script(*replies) if model else None, tmp_path / "logs", KEY, visitor=visitor)
        return s, TestClient(web.create_app(s, TOKEN, store.DATA / "images"), base_url="http://127.0.0.1:8970")
    return build


def post(c, path, token=TOKEN, headers=None, **body):
    r = c.post(f"/ui/{path}", json=body, headers={"X-Page-Token": token} | (headers or {}))
    return r.json() if r.status_code == 200 else r.status_code


def finish(c, seen=0):
    for _ in range(300):
        if not (r := c.get(f"/ui/now?seen={seen}").json())["now"]["running"]:
            return r
        time.sleep(0.01)
    raise AssertionError("the run did not end")


def stage(c):
    return c.get("/ui/now?seen=0").json()["show"]


def make_and_show(**over):
    """Replies for a whole run: create, open, answer. The id is known only after the first call, so it is read from the store."""
    class Late(Script):
        async def ask(self, contents, tools, log):
            reply = await super().ask(contents, tools, log)
            for p in reply.candidates[0].content.parts:
                if p.function_call and p.function_call.name == "show_exhibition":
                    p.function_call.args = {"exhibition_id": store.everything()[0]["id"]}
            return reply
    return Late(says(None, ("search_art", {"query": "rain"})), says(None, ("create_exhibition", plan(**over))), says(None, ("show_exhibition", {})), says("Three *rainy* works."))


def test_one_prompt_uses_all_three_kinds_of_tool(studio):
    s, app = studio(says("x"))
    s.model = make_and_show()
    with app as c:
        assert stage(c) is None
        first = post(c, "ask", prompt="Make Monsoon")
        assert first["now"]["running"] and first["now"]["asked"] == "Make Monsoon"
        end = finish(c)
    assert [(e["tool"], e["ok"]) for e in end["now"]["events"]] == [("search_art", True), ("create_exhibition", True), ("show_exhibition", True)]
    assert end["show"]["title"] == "Monsoon" and end["stage"]["type"] == "Div" and end["now"]["answer"] == "Three rainy works."
    assert end["now"]["saved"][0]["line"] == "3 works, version 1"


def test_a_change_the_curator_forgot_to_open_is_opened(studio):
    s, app = studio(says(None, ("create_exhibition", plan())), says("Done."))
    with app as c:
        post(c, "ask", prompt="Make Monsoon")
        assert finish(c)["show"]["title"] == "Monsoon"


def swap_args(ex):
    return {"exhibition_id": ex["id"], "base_revision": ex["revision"], "remove_id": 3, "add_id": 4, "label": "Harder rain", "reason": WHY,
            "section_texts": [{"section": 1, "heading": "New pair"}]}


@pytest.mark.parametrize("decision, works, notice", [("approve", ["w1", "w2", "w4"], "Replacement hung"), ("reject", ["w1", "w2", "w3"], "Kept as it is")])
def test_the_buttons_decide_what_the_card_shows(studio, decision, works, notice):
    ex = make()
    call("swap_work", **swap_args(ex))
    s, app = studio(says("Hello"))
    s.answer = "It is waiting for your approval."
    with app as c:
        card = stage(c)["card"]
        assert (card["question"], card["yes"], card["reason"], card["down"]["title"], card["up"]["label"]) == ("Swap this painting?", "Hang replacement", WHY, "Work 3", "Harder rain")
        assert {"text": "Section 1 'Two skies' will be called 'New pair'."} in card["effects"]
        after = post(c, "decide", decision=decision, **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert after["fresh"] and list(after["show"]["works"]) == works and after["show"]["card"] is None and notice in after["now"]["notice"]
        assert after["now"]["answer"] == ""  # nothing on the page still says that it is waiting
        again = post(c, "decide", decision=decision, **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert "out of date" in again["now"]["notice"] and list(again["show"]["works"]) == works
        post(c, "ask", prompt="Hi")
        finish(c)
        assert ("approved" if decision == "approve" else "said no to") in s.model.seen[0].parts[0].text  # the curator hears about it


def test_the_studio_signs_what_was_shown_not_what_is_saved(studio):
    ex = make()
    call("swap_work", **swap_args(ex))
    s, app = studio(says("x"))
    with app as c:
        card = stage(c)["card"]
        changed = store.load(ex["id"])
        changed["change"]["reason"] = "Something else"
        store.save(changed)
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert "out of date" in after["now"]["notice"] and "w3" in after["show"]["works"]
        assert after["show"]["card"]["reason"] == "Something else"  # and the page now shows the true card


def test_approved_deletion_darkens_the_page(studio):
    ex = make()
    call("delete_exhibition", exhibition_id=ex["id"], base_revision=1, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card = stage(c)["card"]
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert after["fresh"] and after["show"] is None and after["stage"] is None and after["now"]["saved"] == [] and "data/previous/" in after["now"]["notice"]


# ---------- safety ----------
@pytest.mark.parametrize("path", ["ask", "stop", "open", "decide"])
def test_other_websites_cannot_press_our_buttons(studio, path):
    s, app = studio(says("x"))
    body = {"prompt": "hi", "exhibition_id": "x", "change_id": "x", "fingerprint": "x", "decision": "approve"}
    with app as c:
        assert post(c, path, token="", **body) == post(c, path, token="wrong", **body) == 403
        assert post(c, path, headers={"Origin": "https://evil.example"}, **body) == 403
        assert post(c, path, headers={"Origin": "http://127.0.0.1:9999"}, **body) == 403
        assert post(c, path, headers={"Origin": "null"}, **body) == 403
        assert c.post(f"/ui/{path}", json=body, headers={"X-Page-Token": TOKEN, "Host": "evil.example"}).status_code == 400
        assert c.get(f"/ui/{path}").status_code == 405 and s.task is None
        assert isinstance(post(c, path, headers={"Origin": "http://127.0.0.1:8970"}, **body), dict)


@pytest.mark.parametrize("raw, code", [(b"{", 400), (b"[]", 400), (b"\xff", 400), (b"[" * 9000, 400), (b"x" * 30_000, 413)])
def test_odd_requests_are_refused(studio, raw, code):
    _, app = studio(says("x"))
    with app as c:
        assert c.post("/ui/ask", content=raw, headers={"X-Page-Token": TOKEN}).status_code == code


def test_half_an_emoji_does_not_end_the_connection(studio):
    s, app = studio(says("Hello"))
    with app as c:
        client = s.museum.client
        headers = {"X-Page-Token": TOKEN}
        assert "No exhibition has that id" in c.post("/ui/open", content=b'{"exhibition_id": "\\ud83d"}', headers=headers).json()["now"]["notice"] and s.museum.client is client
        c.post("/ui/ask", content=b'{"prompt": "Rain \\ud83d"}', headers=headers)
        assert finish(c)["now"]["asked"] == "Rain ?"


@pytest.mark.parametrize("body", [{}, {"decision": "maybe"}, {"decision": "approve", "exhibition_id": 5, "change_id": "x", "fingerprint": "x"}, {"decision": "approve", "exhibition_id": "../../x", "change_id": "x", "fingerprint": "x"}])
def test_odd_decisions_change_nothing(studio, body):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    before = store.load(ex["id"])
    _, app = studio(says("x"))
    with app as c:
        assert post(c, "decide", **body)["now"]["notice"] and store.load(ex["id"]) == before


def test_the_page_holds_no_secret_and_cannot_be_framed(studio):
    make()
    s, app = studio(says("x"))
    s.hide.append("gemini-secret")
    with app as c:
        r = c.get("/")
    assert r.status_code == 200 and KEY not in r.text and "gemini-secret" not in r.text and TOKEN in r.text
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"] and r.headers["cache-control"] == "no-store"


def test_the_shell_keeps_outside_text_out_of_components(studio):
    s, _ = studio(says("x"))
    s.asked = s.answer = s.notice = s.status = "MARK {{ 1+1 }}"
    s.events, s.saved = [{"tool": "MARK", "args": "MARK", "result": "MARK", "ok": True}], [{"id": "x", "title": "MARK", "line": "MARK", "damaged": False}]
    page = web.shell(s.snapshot(), TOKEN).to_json()
    assert "MARK" not in json.dumps(page["view"]) and TOKEN not in json.dumps(page["view"])


def test_pictures_come_only_from_the_picture_folder(studio):
    make()
    _, app = studio(says("x"))
    with app as c:
        assert c.get("/img/1.jpg").headers["content-type"] == "image/jpeg" and c.get("/img/999.jpg").status_code == 404
        assert c.get(f"/img/{'9' * 5000}.jpg").status_code == 404
        assert c.get("/img/..%2F..%2Fx.jpg").status_code == 404


def test_visitor_mode(studio, monkeypatch):
    ex = make()
    call("swap_work", **swap_args(ex))
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    before = store.load(ex["id"])
    _, app = studio(says(None, ("get_exhibition", {"exhibition_id": ex["id"]})), says(None, ("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 2, "mood": "moss"})), says("Refused."), visitor=True)
    with app as c:
        card = stage(c)["card"]
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert "Permission denied" in after["now"]["notice"] and after["now"]["visitor"]
        post(c, "ask", prompt="Change the mood")
        events = finish(c)["now"]["events"]
        assert not events[1]["ok"] and "Permission denied" in events[1]["result"] and store.load(ex["id"]) == before


# ---------- when things go wrong ----------
@pytest.mark.parametrize("prompt, hint", [("", "1 to 500"), ("   ", "1 to 500"), ("x" * 501, "Yours has 501"), (None, "1 to 500"), (["a"], "1 to 500")])
def test_bad_prompts_are_explained(studio, prompt, hint):
    s, app = studio(says("x"))
    with app as c:
        assert hint in post(c, "ask", prompt=prompt)["now"]["notice"] and s.task is None


def test_without_a_key_saved_exhibitions_still_open(studio):
    make()
    _, app = studio(model=False)
    with app as c:
        assert stage(c)["title"] == "Monsoon" and "GEMINI_API_KEY is missing" in post(c, "ask", prompt="Hi")["now"]["notice"]


class Slow(Script):
    """A model that never answers, until it is stopped."""
    async def ask(self, contents, tools, log):
        self.seen = list(contents)
        if self.replies:
            return self.replies.pop(0)
        await asyncio.sleep(60)


def test_one_run_at_a_time_and_stop(studio):
    s, app = studio(says("x"))
    s.model = Slow()
    with app as c:
        post(c, "ask", prompt="First")
        assert "still working" in post(c, "ask", prompt="Second")["now"]["notice"]
        assert c.get("/ui/now").json()["now"]["asked"] == "First"
        post(c, "ask", prompt="Again")
        s.stop.set()  # a press on Stop would clear the notice by itself
        end = finish(c)["now"]
        assert "You stopped this run" in end["answer"] and "still working" not in end["notice"]
        s.model = Script(says("Hello"))
        post(c, "ask", prompt="Third")  # a stopped run does not stop the next one
        assert finish(c)["now"]["answer"] == "Hello"


def test_stop_lets_a_save_finish(studio, monkeypatch):
    s, app = studio(says("x"))
    s.model = Slow(says(None, ("create_exhibition", plan()), ("create_exhibition", plan(title="Second"))))
    real = store.save

    def slow(ex):
        s.stop.set()  # pressed in the middle of the save
        real(ex)
    monkeypatch.setattr(store, "save", slow)
    with app as c:
        post(c, "ask", prompt="Two")
        end = finish(c)
        assert "You stopped" in end["now"]["answer"] and [e["title"] for e in end["now"]["saved"]] == ["Monsoon"] and end["show"]["title"] == "Monsoon"


def test_a_decision_during_a_run_counts(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    s, app = studio(says("x"))
    s.model = Slow()
    with app as c:
        post(c, "ask", prompt="Something")
        card = stage(c)["card"]
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert after["now"]["running"] and list(after["show"]["works"]) == ["w1", "w3"]
        post(c, "stop")
        finish(c)


def buttons(card):
    return {k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")}


def test_closing_words_from_before_a_decision_are_marked(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    s, app = studio(says("x"))

    class Writing(Script):
        async def ask(self, contents, tools, log):
            while not s.decided:
                await asyncio.sleep(0.01)
            return says("It is waiting for your approval.")
    s.model = Writing()
    with app as c:
        post(c, "ask", prompt="Something")
        post(c, "decide", decision="approve", **buttons(stage(c)["card"]))
        assert "may be out of date: It is waiting" in finish(c)["now"]["answer"]


def test_a_request_is_about_the_wall_that_the_user_sees(studio):
    one, two = make(), make(title="Second")
    s, app = studio(says("Hello"))
    with app as c:
        post(c, "open", exhibition_id=one["id"])
        seen = c.get("/ui/now").json()["now"]["version"]
        post(c, "open", exhibition_id=two["id"])  # another tab
        late = post(c, "ask", prompt="Rewrite the second label", seen=seen)
        assert "wall changed just now" in late["now"]["notice"] and s.task is None and late["show"]["id"] == two["id"]
        post(c, "ask", prompt="Rewrite the second label", seen=late["now"]["version"])
        finish(c)
        assert two["id"] in s.model.seen[0].parts[0].text


def test_a_slow_open_cannot_bring_back_a_deleted_exhibition(studio):
    ex = make()
    s, app = studio(says("x"))
    with app as c:
        old, before = show(ex), time.monotonic()
        change = call("delete_exhibition", exhibition_id=ex["id"], base_revision=1, reason=WHY)
        post(c, "open", exhibition_id=ex["id"])
        saved = store.load(ex["id"])
        post(c, "decide", decision="approve", **buttons(stage(c)["card"]))
        s.noticed("show_exhibition", old, before)
        assert stage(c) is None
        store.save(saved | {"change": None})  # put back by hand
        assert post(c, "open", exhibition_id=ex["id"])["show"]["id"] == ex["id"]


def test_a_decision_does_not_disturb_what_the_curator_left_unshown(studio):
    a = make()
    call("delete_exhibition", exhibition_id=a["id"], base_revision=1, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card = stage(c)["card"]
        s.unseen = "other"
        post(c, "decide", decision="reject", **buttons(card))
        assert s.unseen == "other"


def test_a_lost_server_never_hides_that_a_save_is_uncertain(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card = stage(c)["card"]

        class Dead:
            reads = set()
            async def call_tool(self, *a, **k):
                raise ConnectionError("gone")
            async def close(self):
                pass
        s.museum = Dead()
        said = post(c, "decide", decision="approve", **buttons(card))["now"]["notice"]
        assert "may or may not have been saved" in said and "could not be opened" in said and "Nothing was changed" not in said


def test_a_restarted_studio_sends_a_new_wall_and_the_page_keeps_the_warning(studio):
    make()
    s, app = studio(says("x"))
    with app as c:
        old = c.get("/ui/now").json()["now"]["version"]
    time.sleep(0.01)
    s, app = studio(says("x"))
    with app as c:
        assert c.get(f"/ui/now?seen={old}").json()["fresh"]
    page = web.shell(s.snapshot(), TOKEN).to_json()
    assert "stale" in json.dumps(web.send("/ui/stop")[1].model_dump(mode="json", by_alias=True)["onError"]) and page["state"]["stale"] is False
    assert not any("stale" in json.dumps(a.model_dump(mode="json", by_alias=True)) for a in web.take())


def test_a_theme_is_one_click_and_a_refused_request_keeps_the_words():
    page = web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()
    themes = [b for b in nodes(page["view"], "Button") if b["label"] in web.EXAMPLES]
    assert {b["label"] for b in themes} == set(web.EXAMPLES) and all(" " not in b["label"] and '"/ui/ask"' in json.dumps(b["onClick"]) for b in themes)
    for form in nodes(page["view"], "Form"):  # one in the dark room, one in the panel
        assert "$result.now.notice ? prompt : ''" in json.dumps(form["onSubmit"])
        assert [(b["label"], b["buttonType"]) for b in nodes(form, "Button")] == [("Ask the curator", "submit")]


def test_a_reload_catches_up(studio):
    s, app = studio(says("x"))
    s.model = Slow(says(None, ("create_exhibition", plan())), says(None, ("search_art", {"query": "rain"})))
    with app as c:
        post(c, "ask", prompt="Make Monsoon")
        for _ in range(200):
            if len(s.events) == 2:
                break
            threading.Event().wait(0.01)  # the pretend museum switches time.sleep off
        page = c.get("/").text
        assert "Make Monsoon" in page and "create_exhibition" in page
        post(c, "stop")
        finish(c)


def test_the_stage_is_sent_only_when_it_changed(studio):
    make()
    s, app = studio(says("x"))
    with app as c:
        full = c.get("/ui/now?seen=0").json()
        same = c.get(f"/ui/now?seen={full['now']['version']}").json()
        assert full["fresh"] and not same["fresh"] and "stage" not in same and same["now"]["seq"] > full["now"]["seq"]
        assert c.get("/ui/now?seen=nonsense").json()["fresh"]


def test_a_damaged_file_does_not_hide_the_others(studio):
    good, bad = make(), make(title="Second")
    (store.folder() / f"{bad['id']}.json").write_text("{")
    _, app = studio(says("x"))
    with app as c:
        r = c.get("/ui/now?seen=0").json()
        lines = {e["id"]: (e["damaged"], e["line"]) for e in r["now"]["saved"]}
        assert r["show"]["id"] == good["id"] and lines[bad["id"]][0] and f"data/exhibitions/{bad['id']}.json" in lines[bad["id"]][1]
        after = post(c, "open", exhibition_id=bad["id"])
        assert "is damaged" in after["now"]["notice"] and "Tell the user" not in after["now"]["notice"] and stage(c)["id"] == good["id"]


class Broken:
    """A connection that dies on the first use of one tool."""
    def __init__(self, tool):
        self.tool, self.starts, self.sent = tool, 0, []

    def __call__(self):
        self.starts += 1
        outer, inner = self, Client(server.mcp)
        real = inner.call_tool

        async def call_tool(name, *a, **k):
            outer.sent.append(name)
            result = await real(name, *a, **k)
            if name == outer.tool and outer.sent.count(name) == 1:
                raise ConnectionError("gone")  # after the work was done, the worst moment
            return result
        inner.call_tool = call_tool
        return inner


def test_a_lost_server_is_started_again_and_reads_are_repeated(studio):
    make()
    s, app = studio(says("x"))
    s.museum.factory = Broken("show_exhibition")
    with app as c:
        assert stage(c)["title"] == "Monsoon" and s.museum.factory.starts == 2


def test_a_change_is_never_sent_twice(studio):
    s, app = studio(says(None, ("create_exhibition", plan())), says("Done."))
    s.museum.factory = Broken("create_exhibition")
    with app as c:
        post(c, "ask", prompt="Make Monsoon")
        end = finish(c)
        assert s.museum.factory.sent.count("create_exhibition") == 1
        assert "may or may not have been saved" in end["now"]["answer"] and [e["title"] for e in end["now"]["saved"]] == ["Monsoon"]


def test_a_decision_with_a_lost_answer_shows_the_truth(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    s, app = studio(says("x"))
    s.museum.factory = Broken("decide_change")
    with app as c:
        card = stage(c)["card"]
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert s.museum.factory.sent.count("decide_change") == 1 and "may or may not" in after["now"]["notice"] and list(after["show"]["works"]) == ["w1", "w3"]


@pytest.mark.parametrize("tool, change", [("update_exhibition", lambda ex: {"mood": "ember"}), ("remove_work", lambda ex: {"work_id": 2, "reason": WHY})])
def test_a_save_with_a_lost_answer_still_reaches_the_wall(studio, tool, change):
    ex = make(mood="moss")
    s, app = studio(says(None, ("get_exhibition", {"exhibition_id": ex["id"]})), says(None, (tool, {"exhibition_id": ex["id"], "base_revision": 1} | change(ex))), says("Done."))
    s.museum.factory = Broken(tool)
    with app as c:
        assert stage(c)["revision"] == 1
        post(c, "ask", prompt="Change it")
        finish(c)
        saved, shown = store.load(ex["id"]), stage(c)
        assert shown["revision"] == saved["revision"] == 2 and bool(shown["card"]) == bool(saved["change"])


def test_opening_a_vanished_exhibition_refreshes_the_page(studio):
    """Someone deleted the files by hand, or the data folder is gone."""
    ex = make()
    _, app = studio(says("x"))
    with app as c:
        assert stage(c)["title"] == "Monsoon"
        for path in (store.DATA / "exhibitions").glob("*.json"):
            path.unlink()
        after = post(c, "open", exhibition_id=ex["id"])
        assert "No exhibition has that id" in after["now"]["notice"] and after["show"] is None and after["now"]["saved"] == []


def test_the_wall_may_go_dark_while_a_decision_is_saved(studio):
    """A second tab or a finished run can clear the wall in the middle of a click."""
    ex = make()
    call("delete_exhibition", exhibition_id=ex["id"], base_revision=1, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card, real = stage(c)["card"], s.museum.call_tool

        async def call_tool(name, *a, **k):
            result = await real(name, *a, **k)
            s.darken()
            return result
        s.museum.call_tool = call_tool
        assert "Deleted" in post(c, "decide", decision="approve", **buttons(card))["now"]["notice"]
        assert "deleting the exhibition 'Monsoon'" in s.last_decision and f"a copy is in data/previous/{ex['id']}.json" in s.last_decision


def test_an_unreadable_list_is_said_and_an_old_one_never_wins(studio):
    make()
    s, app = studio(says("x"))
    real, gate = s.museum.call_tool, asyncio.Event()

    async def go():
        await s.begin()

        async def slow(name, *a, **k):
            result = await real(name, *a, **k)
            await gate.wait()
            return result
        s.museum.call_tool = slow
        old = asyncio.create_task(s.recount())
        await asyncio.sleep(.1)
        s.museum.call_tool = real
        await real("create_exhibition", plan(title="Second"))
        await s.recount()
        gate.set()
        await old
        assert len(s.saved) == 2

        async def gone(*a, **k):
            raise ConnectionError("gone")
        s.museum.call_tool = gone
        await s.settle()
        assert "may be out of date" in s.notice and len(s.saved) == 2
        await s.museum.close()
    asyncio.run(go())


def outside(name, **args):
    """Another program changes the same folder."""
    ok, r = call(name, **args)
    assert ok, r
    return r


def test_a_request_never_means_a_wall_that_the_user_has_not_seen(studio):
    """The order changed elsewhere, so "the second painting" would be another one."""
    ex = make()
    s, app = studio(says(None, ("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 2, "labels": [{"id": 1, "label": "Wrong one"}]})), says("Done."))
    with app as c:
        assert [w["id"] for w in stage(c)["wall"]] == [1, 2, 3]
        outside("update_exhibition", exhibition_id=ex["id"], base_revision=1, order=[3, 1, 2])
        post(c, "ask", prompt="Label the second work")
        end = finish(c)
        assert "did not start" in end["now"]["notice"] and not end["now"]["events"] and [w["id"] for w in stage(c)["wall"]] == [3, 1, 2]
        assert "Wrong one" not in json.dumps(store.load(ex["id"]))


def test_a_copy_put_back_by_hand_is_shown(studio):
    """The copy has the same revision number as the wall that replaced it."""
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    _, app = studio(says("x"))
    with app as c:
        assert len(post(c, "decide", decision="approve", **buttons(stage(c)["card"]))["show"]["wall"]) == 2
        (store.DATA / "exhibitions" / f"{ex['id']}.json").write_bytes((store.DATA / "previous" / f"{ex['id']}.json").read_bytes())
        post(c, "open", exhibition_id=ex["id"])
        assert len(stage(c)["wall"]) == 3


class Held:
    """Holds back the answer of one call after the server has done the work."""
    def __init__(self, s, tool):
        self.real, self.tool, self.gate, self.held = s.museum._try, tool, asyncio.Event(), False
        s.museum._try = self

    async def __call__(self, use, again):
        name = next((c.cell_contents for c in use.__closure__ or () if isinstance(c.cell_contents, str)), "")
        result = await self.real(use, again)
        if name == self.tool and not self.held:
            self.held = True
            await self.gate.wait()
        return result


def play(s, scene):
    async def go():
        await s.begin()
        await scene()
        await s.museum.close()
    asyncio.run(go())


def test_a_late_answer_never_replaces_what_was_read_or_chosen_after_it(studio):
    ex = make()
    s, _ = studio(says("x"))

    async def scene():
        for later in ("change", "choice"):
            held = Held(s, "show_exhibition")
            late = asyncio.create_task(s.open(ex["id"]))
            await asyncio.sleep(.05)
            if later == "change":  # saved, but this page never got the answer
                await elsewhere("update_exhibition", exhibition_id=ex["id"], base_revision=1, order=[3, 2, 1])
                await s.settle()
                assert s.show["revision"] == 2
            else:
                other = await elsewhere("create_exhibition", **plan(title="Sun"))
                await s.open(other["exhibition_id"])
            held.gate.set()
            await late
            s.museum._try = held.real
            assert (s.show["title"], s.show["revision"]) == (("Monsoon", 2) if later == "change" else ("Sun", 1))
    play(s, scene)


async def elsewhere(name, **args):
    async with Client(server.mcp) as c:
        return (await c.call_tool(name, args)).structured_content


def test_an_old_list_or_a_refresh_never_closes_what_was_opened_meanwhile(studio):
    first = make()
    s, _ = studio(says("x"))

    async def scene():
        for tool in ("list_exhibitions", "show_exhibition"):
            held = Held(s, tool)
            slow = asyncio.create_task(s.settle())
            await asyncio.sleep(.05)
            new = await elsewhere("create_exhibition", **plan(title=f"New {tool}"))
            await s.open(new["exhibition_id"])
            held.gate.set()
            await slow
            s.museum._try = held.real
            assert s.show and s.show["id"] == new["exhibition_id"] != first["id"]
    play(s, scene)


def test_reading_the_wall_again_never_undoes_a_click(studio):
    """A click on Sun, then the refresh of Monsoon starts, Sun arrives, and at last the refresh arrives."""
    s, _ = studio(says("x"))

    async def scene():
        seen, s.museum.seen = [], lambda *a: seen.append(a)
        one, two = (await elsewhere("create_exhibition", **plan()))["exhibition_id"], (await elsewhere("create_exhibition", **plan(title="Sun")))["exhibition_id"]
        for i in (one, two):
            await s.museum.call_tool("show_exhibition", {"exhibition_id": i})
        (tool, monsoon, *_), (_, sun, *_) = seen
        s.noticed(tool, monsoon, 1.0)
        s.noticed(tool, sun, 2.0)
        s.noticed(tool, monsoon, 3.0, True)
        assert s.show["title"] == "Sun"
    play(s, scene)


def test_the_latest_choice_counts_even_when_a_refresh_answers_first(studio):
    """Click Sun, click Monsoon (already on the wall), then a refresh of Monsoon. The answers arrive in reverse."""
    s, _ = studio(says("x"))

    async def scene():
        seen, s.museum.seen = [], lambda *a: seen.append(a)
        for title in ("Monsoon", "Sun"):
            made = await elsewhere("create_exhibition", **plan(title=title))
            await s.museum.call_tool("show_exhibition", {"exhibition_id": made["exhibition_id"]})
        (tool, monsoon, *_), (_, sun, *_) = seen
        for result, started, refresh in ((monsoon, 1.0, False), (monsoon, 4.0, True), (monsoon, 3.0, False), (sun, 2.0, False)):
            s.noticed(tool, result, started, refresh)
        assert s.show["title"] == "Monsoon"
    play(s, scene)


@pytest.mark.parametrize("listed", [False, True])
def test_a_wall_that_cannot_be_read_stays_only_if_it_is_still_saved(studio, listed):
    ex = make()
    s, _ = studio(says("x"))

    async def scene():
        real = s.museum.call_tool
        if not listed:
            (store.DATA / "exhibitions" / f"{ex['id']}.json").unlink()

        async def broken(name, *a, **k):
            if name == "show_exhibition":
                raise ConnectionError("gone")
            return await real(name, *a, **k)
        s.museum.call_tool = broken
        await s.settle()
        assert bool(s.show) == listed and "could not be opened" in s.notice
    play(s, scene)


def test_an_old_error_never_closes_a_newer_reading(studio):
    ex = make()
    s, _ = studio(says("x"))

    async def scene():
        path = store.DATA / "exhibitions" / f"{ex['id']}.json"
        whole = path.read_bytes()
        path.write_text("{")
        held = Held(s, "show_exhibition")
        late = asyncio.create_task(s.open(ex["id"], refresh=True))
        await asyncio.sleep(.05)
        path.write_bytes(whole)
        await s.open(ex["id"])
        held.gate.set()
        await late
        assert s.show and s.show["id"] == ex["id"]
    play(s, scene)


def test_a_lost_decision_keeps_its_warning_and_drops_the_old_words(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card, settle = stage(c)["card"], s.settle
        s.answer, s.last_decision = "It is waiting for your approval.", "the user said no to taking down Work 2"
        s.museum.factory, s.museum.client = Broken("decide_change"), None

        async def another_tab():
            s.notice = ""  # every request starts with this
            await settle()
        s.settle = another_tab
        now = post(c, "decide", decision="approve", **buttons(card))["now"]
        assert "may or may not have been saved" in now["notice"] and now["answer"] == "" and "not known" in s.last_decision


def test_a_decision_from_an_old_tab_is_remembered_too(studio):
    ex, other = make(), make(title="Sun")
    call("delete_exhibition", exhibition_id=ex["id"], base_revision=1, reason=WHY)
    s, app = studio(says("x"))
    with app as c:
        card = post(c, "open", exhibition_id=ex["id"])["show"]["card"]
        post(c, "open", exhibition_id=other["id"])
        s.last_decision = "the user said no to something else"
        post(c, "decide", decision="approve", **buttons(card))
        assert "approved deleting" in s.last_decision and ex["id"] in s.last_decision and stage(c)["title"] == "Sun"


def test_the_keyboard_reaches_every_dot_on_the_timeline():
    page = show(make(sections=[section("timeline")])).structured_content["view"]
    dots = [b for b in nodes(page, "Button") if "nm-dot" in json.dumps(b)]
    assert len(dots) == 3 and all("show.works" in json.dumps(b) for b in dots)


def test_a_half_started_server_is_closed():
    closed = []

    class Half:
        async def __aenter__(self): return self
        async def list_tools(self): raise ConnectionError("gone")
        async def close(self): closed.append(1)
    museum = web.Museum(Half)
    with pytest.raises(ConnectionError):
        asyncio.run(museum.connected())
    assert closed and museum.client is None


def test_starting_reads_only_what_waits(studio):
    for n in range(4):
        make(title=f"Number {n}")
    s, app = studio(says("x"))
    read, real = [], s.museum.call_tool

    async def counted(name, args, **k):
        read.append(name)
        return await real(name, args, **k)
    s.museum.call_tool = counted
    with app as c:
        assert stage(c)["title"] == "Number 3" and read.count("get_exhibition") == 1


def test_messages_are_for_people():
    assert web.plain("It is damaged. Do not try to overwrite it. Tell the user to repair or remove it; see data/previous/x.json.") == "It is damaged. Repair or remove it; see data/previous/x.json."
    assert web.plain("Not confirmed. Do not try again yet. Call a or b to check, then tell the user to check disk space.") == "Not confirmed. Check disk space."


# ---------- the new page (step 6) ----------
def looking(s, *searches):
    """A run that is still thinking after these searches."""
    s.model = Slow(says(None, *(("search_art", {"query": q}) for q in searches)))


def wait_for(ready):
    for _ in range(400):
        if ready():
            return
        threading.Event().wait(0.01)
    raise AssertionError("it never happened")


def test_found_paintings_appear_while_the_curator_works(studio):
    s, app = studio(says("x"))
    looking(s, "rain", "clouds", "quantum computing")
    with app as c:
        post(c, "ask", prompt="Rain")
        wait_for(lambda: len(s.events) == 3)
        found = c.get("/ui/now").json()["now"]["found"]
        assert [f["line"] for f in found] == ["rain: 14 paintings in the museum"]  # the second search found nothing new, the third nothing at all
        assert [w["id"] for w in found[0]["works"]] == list(range(1, 10)) and not any(w["chosen"] for w in found[0]["works"])
        wait_for(lambda: 3 in s.prints)
        assert c.get("/ui/now").json()["now"]["found"][0]["works"][2]["image"] == "/found/3.jpg?ready"
        r = c.get("/found/3.jpg?ready")
        assert r.headers["content-type"] == "image/jpeg" and r.content[:2] == b"\xff\xd8" and not (store.DATA / "images").exists()  # nothing is saved
        s.heard({"event": "model", "thoughts": "", "calls": [{"tool": "create_exhibition", "args": plan()}]})
        assert [w["id"] for w in s.found[0]["works"] if w["chosen"]] == [w["id"] for w in plan()["works"]]
        post(c, "stop")
        assert finish(c)["now"]["found"] == []


def test_a_picture_that_fails_never_disturbs_the_curator(studio, monkeypatch):
    s, app = studio(says("x"))
    looking(s, "rain")
    real = museum_api.download
    monkeypatch.setattr(museum_api, "download", lambda url, *a: real(url, *a) if url.startswith(museum_api.API) else (500, b""))
    with app as c:
        post(c, "ask", prompt="Rain")
        wait_for(lambda: len(s.tried) == 9)
        client = s.museum.client
        for i in ("3", "999", "0" * 5000, "x"):  # broken, never found, absurd, not a number
            r = c.get(f"/found/{i}.jpg")
            assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg") and r.headers["cache-control"] == "no-store"
        assert s.museum.client is client and s.running and not s.prints
        post(c, "stop")
        finish(c)


def test_slow_pictures_hold_up_nothing(studio, monkeypatch):
    """Not the page, not Stop, not the next request, and a lost connection is not restarted for them."""
    s, app = studio(says("x"))
    looking(s, "rain")
    real, go, asked = museum_api.download, threading.Event(), []

    def slow(url, *a):
        if not url.startswith(museum_api.API):
            asked.append(url)
            go.wait(20)
        return real(url, *a)
    monkeypatch.setattr(museum_api, "download", slow)
    with app as c:
        post(c, "ask", prompt="Rain")
        wait_for(lambda: len(asked) == 3)
        started = time.monotonic()
        assert c.get("/found/1.jpg").headers["content-type"].startswith("image/svg")
        post(c, "stop")
        finish(c)
        assert time.monotonic() - started < 5 and len(asked) == 3
        go.set()
        s.model = Script(says("Fine"))
        post(c, "ask", prompt="Again")
        assert finish(c)["now"]["answer"] == "Fine"


@pytest.mark.parametrize("args", [{}, {"works": None}, {"works": [None, 3, {"id": "4"}, {"id": True}, {}]}, {"add": "all", "add_id": "7"}, {"works": {"id": 3}}])
def test_odd_arguments_from_the_model_choose_nothing(args):
    assert web.picks(args) == set() and isinstance(web.short(args), str)


def test_the_log_line_is_readable():
    line = web.short(plan() | {"base_revision": 2})
    assert "works: 3 items" in line and 'title: "Monsoon"' in line and "base_revision: 2" in line and "[{" not in line and len(web.short({"x": "y" * 900})) == 163


def test_at_most_forty_paintings_are_considered(studio):
    s, _ = studio(says("x"))
    for k in range(6):
        s.consider("rain", json.dumps({"total": 60, "works": [{"id": k * 10 + i, "title": "T"} for i in range(10)]}))
    s.consider("odd", "not json")
    s.consider("odd", "[1]")
    assert sum(len(f["works"]) for f in s.found) == 40 and len(s.found) == 4


def test_fonts_come_from_our_own_folder(studio):
    _, app = studio(says("x"))
    names = set(re.findall(r"url\(/fonts/([a-z-]+)\.woff2\)", web.layouts.CSS + (web.HERE / "room.html").read_text() + (web.HERE / "zoom.html").read_text()))
    with app as c:
        assert names and all(c.get(f"/fonts/{n}.woff2").content[:4] == b"wOF2" for n in names)
        assert c.get("/fonts/..%2Fpage.woff2").status_code == 404 and c.get("/fonts/none.woff2").status_code == 404
    assert "http" not in re.sub(r"/\*.*?\*/", "", web.layouts.CSS, flags=re.S)


def test_what_needs_attention_is_never_inside_the_panel():
    view = web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()["view"]
    bar, up_close = [n for n in nodes(view, "Div") if n.get("cssClass") == "nm-now"]  # the second one is for the view of one painting
    assert "nm-zoom" in json.dumps(view) and all(p in json.dumps(up_close) for p in ("{{ now.status }}", "{{ now.notice }}", '"Stop"', "Close this painting to see it", "The studio is not answering", "{{ now.answer }}", "{{ now.waiting.title }}"))
    for part in ("{{ now.status }}", "{{ now.notice }}", '"Stop"', "A change waits for your decision", "The studio is not answering", "no clear answer"):
        assert part in json.dumps(bar), part
    for n in nodes(view, "Div"):
        assert n.get("cssClass") not in ("nm-desk", "nm-strip") or "nm-now" not in json.dumps(n)


def test_a_decision_that_waits_elsewhere_is_said(studio):
    ex = make()
    call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=ex["works"][0]["id"], reason="Too calm")
    s, app = studio(says("x"))
    with app as c:
        c.get("/")
        assert s.snapshot()["now"]["waiting"] is None  # it is the one on the wall
        s.darken()
        assert s.snapshot()["now"]["waiting"]["id"] == ex["id"]


def test_refused_choices_go_dark(studio):
    s, _ = studio(says("x"))
    s.consider("rain", json.dumps({"total": 9, "works": [{"id": i, "title": "T"} for i in range(1, 6)]}))
    lit = lambda: {w["id"] for f in s.found for w in f["works"] if w["chosen"]}
    pick = lambda *ids: s.heard({"event": "model", "thoughts": "", "calls": [{"tool": "create_exhibition", "args": {"works": [{"id": i} for i in ids]}}]})
    pick(1, 2)
    assert lit() == {1, 2}
    s.heard({"event": "tool", "tool": "create_exhibition", "args": {"works": [{"id": 1}, {"id": 2}]}, "ok": False, "result": "No"})
    assert lit() == set()
    pick(2, 3)
    s.heard({"event": "model", "thoughts": "", "calls": []})
    assert lit() == {2, 3}


def contrast(a, b):
    def light(c):
        r, g, b = (int(c[i:i + 2], 16) / 255 for i in (1, 3, 5))
        r, g, b = (x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4 for x in (r, g, b))
        return .2126 * r + .7152 * g + .0722 * b
    one, two = sorted((light(a), light(b)), reverse=True)
    return (one + .05) / (two + .05)


@pytest.mark.parametrize("mood", ["ember", "indigo", "moss", "ivory", "charcoal"])
def test_every_mood_is_easy_to_read(mood):
    rule = re.search(rf"\.nm-{mood}, [^{{]+{{(.+?)}}", web.layouts.CSS)[1]
    c = dict(re.findall(r"--([a-z-]+): (#[0-9a-f]{6})", rule))
    for ink, ground in (("ink", "wall"), ("soft", "wall"), ("accent-light", "wall"), ("lamp", "night")):
        assert contrast(c[ink], c[ground]) >= 4.5, (ink, ground)
    assert min(contrast(x, c["night"]) for x in ("#efece4", "#b9b6bd", "#ffab84", "#f2eee5", "#bab5aa")) >= 4.5
