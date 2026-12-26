"""Contract tests for the page: the Prefab layouts, the live log, and the buttons. No LLM and no internet."""
import asyncio
import json
import re
import time

import pytest
from fastmcp import Client
from starlette.testclient import TestClient

import agent
import layouts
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
    assert all(b - a >= .0499 for a, b in zip(out, out[1:])) and 0 <= out[0] and out[-1] <= 1


def test_one_year_does_not_break_the_timeline():
    page = show(make(sections=[section("timeline")])).structured_content
    assert {n["style"]["left"] for n in nodes(page["view"], "Div") if "left" in (n.get("style") or {})} == {"50.0%", "55.0%", "60.0%"}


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
        assert c.get("/img/..%2F..%2Fx.jpg").status_code == 404


def test_visitor_mode(studio, monkeypatch):
    ex = make()
    call("swap_work", **swap_args(ex))
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    before = store.load(ex["id"])
    _, app = studio(says(None, ("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 2, "mood": "moss"})), says("Refused."), visitor=True)
    with app as c:
        card = stage(c)["card"]
        after = post(c, "decide", decision="approve", **{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")})
        assert "Permission denied" in after["now"]["notice"] and after["now"]["visitor"]
        post(c, "ask", prompt="Change the mood")
        events = finish(c)["now"]["events"]
        assert not events[0]["ok"] and "Permission denied" in events[0]["result"] and store.load(ex["id"]) == before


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
        post(c, "stop")
        assert "You stopped this run" in finish(c)["now"]["answer"]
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
    assert len(themes) == 6 and all(" " not in b["label"] and '"/ui/ask"' in json.dumps(b["onClick"]) for b in themes)
    form = nodes(page["view"], "Form")[0]
    assert "$result.now.notice ? prompt : ''" in json.dumps(form["onSubmit"])
    assert [(b["label"], b["buttonType"]) for b in nodes(form, "Button")] == [("Stop", "button"), ("Ask the curator", "submit")]


def test_a_reload_catches_up(studio):
    s, app = studio(says("x"))
    s.model = Slow(says(None, ("create_exhibition", plan())), says(None, ("search_art", {"query": "rain"})))
    with app as c:
        post(c, "ask", prompt="Make Monsoon")
        for _ in range(200):
            if len(s.events) == 2:
                break
            time.sleep(0.01)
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


def test_messages_are_for_people():
    assert web.plain("It is damaged. Do not try to overwrite it. Tell the user to repair or remove it; see data/previous/x.json.") == "It is damaged. Repair or remove it; see data/previous/x.json."
    assert web.plain("Not confirmed. Do not try again yet. Call a or b to check, then tell the user to check disk space.") == "Not confirmed. Check disk space."
