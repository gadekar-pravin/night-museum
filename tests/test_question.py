"""The curator asks the user: one question, a pick, and a run that carries on with it."""
import asyncio
import json
import time

import agent
import museum_server as server
import pytest
import studio as web
from conftest import Script, call, plan, says
from fastmcp import Client
from test_step3 import finish, nodes, post, studio  # noqa: F401  (studio is a fixture)

ASK = {"question": "Which painting should open it?", "options": [{"id": 1, "effect": "Begins calm"}, {"id": 3, "effect": "Begins with rain"}]}


def waiting(c):
    for _ in range(300):
        if (r := c.get("/ui/now").json())["choice"]:
            return r
        time.sleep(0.01)
    raise AssertionError("no question came")


def told(model):
    """What the model was told after its last call."""
    return [next(iter(p.function_response.response.values())) for p in model.seen[-1].parts if p.function_response]


# ---------- the tool ----------
def ask(**over):
    async def go():
        async with Client(server.mcp) as c:
            return await c.call_tool("ask_user", ASK | over, raise_on_error=False)
    return asyncio.run(go())


def test_the_tool_returns_a_page_and_takes_the_facts_from_the_museum(world):
    call("search_art", query="rain")
    r = ask(question="Which {{ page_token }} <b>one</b>?")
    page = r.structured_content
    choice = page["state"]["choice"]
    assert not r.is_error and choice["question"] == "Which (( page_token )) one?"
    assert [(o["id"], o["title"], o["line"], o["effect"]) for o in choice["options"]] == [(1, "Work 1", "c. 1800, India", "Begins calm"), (3, "Work 3", "c. 1800, India", "Begins with rain")]
    assert "Begins" not in json.dumps(page["view"]) and "page_token ))" not in json.dumps(page["view"])  # outside text only in the state
    assert "stop here and wait" in r.content[0].text and not (server.store.DATA / "exhibitions").exists()


@pytest.mark.parametrize("over, says_", [
    ({"options": [{"id": 1, "effect": "a"}, {"id": 1, "effect": "b"}]}, "painting 1 is offered twice"),
    ({"options": [{"id": 1, "effect": "a"}, {"id": 777, "effect": "b"}]}, "no recent search found painting 777"),
    ({"options": [{"id": 1, "effect": "a"}, {"id": 20, "effect": "b"}]}, "no recent search found painting 20"),
    ({"options": [{"id": 1, "effect": "a"}]}, "options"),
    ({"options": [{"id": i, "effect": "a"} for i in range(1, 6)]}, "options"),
    ({"question": " \n"}, "the question is blank"),
    ({"question": "x" * 91}, "question"),
])
def test_a_bad_question_reaches_nobody(world, over, says_):
    call("search_art", query="rain")
    r = ask(**over)
    assert r.is_error and says_ in r.content[0].text and "again" in r.content[0].text


def test_a_visitor_is_not_asked(world, monkeypatch):
    call("search_art", query="rain")
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    r = ask()
    assert r.is_error and "Do not ask again" in r.content[0].text


# ---------- a run that waits ----------
SEARCH = says(None, ("search_art", {"query": "rain"}))


def test_the_run_waits_and_builds_on_the_pick(world, studio):
    s, app = studio(SEARCH, says(None, ("ask_user", ASK)), says(None, ("create_exhibition", plan())), says("Done."))
    with app as c:
        post(c, "ask", prompt="Rain")
        r = waiting(c)
        assert r["now"]["running"] and r["now"]["status"] == "The curator asks you something" and 110 < r["choice"]["left"] <= 120
        assert r["question"] and [o["title"] for o in r["choice"]["options"]] == ["Work 1", "Work 3"]
        time.sleep(0.1)
        assert waiting(c)["choice"]["id"] == r["choice"]["id"] and len(s.model.replies) == 2  # it really waits, also for a second tab or a reload
        for bad in ({"choice_id": "old", "pick": 3}, {"choice_id": r["choice"]["id"], "pick": 2}, {"choice_id": r["choice"]["id"], "pick": "3"}, {"choice_id": r["choice"]["id"], "pick": True}, {"pick": 3}, {}):
            now = post(c, "choose", **bad)
            assert now["choice"] and now["now"]["notice"]
        assert post(c, "choose", token="wrong", choice_id=r["choice"]["id"], pick=3) == 403
        now = post(c, "choose", choice_id=r["choice"]["id"], pick=3)
        assert now["choice"] is None and now["question"] is None and not now["now"]["notice"]
        assert "no longer open" in post(c, "choose", choice_id=r["choice"]["id"], pick=1)["now"]["notice"]  # a double click, or another tab
        end = finish(c)
        assert end["show"]["title"] == "Monsoon" and end["now"]["events"][1]["result"] == "You picked 'Work 3'."
    log = "".join(p.read_text() for p in s.logs.glob("*.jsonl"))
    assert "The user picked 'Work 3'. Its id is 3." in log


@pytest.mark.parametrize("how", ["leave", "late"])
def test_without_a_pick_the_curator_decides(world, studio, monkeypatch, how):
    monkeypatch.setattr(web, "CHOICE_SECONDS", 0.2 if how == "late" else 60)
    s, app = studio(SEARCH, says(None, ("ask_user", ASK)), says("Done."))
    with app as c:
        post(c, "ask", prompt="Rain")
        if how == "leave":
            post(c, "choose", choice_id=waiting(c)["choice"]["id"], pick=0)
        end = finish(c)
        assert end["choice"] is None and end["now"]["answer"] == "Done." and told(s.model)[0].startswith("The user let the curator choose.")
        assert end["now"]["events"][1]["result"] == "You let the curator choose."


def test_stop_ends_the_question(world, studio):
    s, app = studio(SEARCH, says(None, ("ask_user", ASK)), says("Done."))
    with app as c:
        post(c, "ask", prompt="Rain")
        waiting(c)
        i = s.question["state"]["choice"]["id"]
        assert post(c, "stop")["choice"] is None
        assert "no longer open" in post(c, "choose", choice_id=i, pick=1)["now"]["notice"]
        end = finish(c)
        assert end["choice"] is None and end["now"]["answer"] == agent.STOPPED


def loop(model, tmp_path, put):
    async def go():
        async with Client(server.mcp) as c:
            return await agent.run_agent(c, model, "Rain", agent.RunLog(tmp_path / "logs"), put=put)
    return asyncio.run(go())


@pytest.mark.parametrize("first", [True, False])
def test_calls_written_before_the_answer_are_not_carried_out(world, tmp_path, first):
    make, question = ("create_exhibition", plan()), ("ask_user", ASK)
    model = Script(SEARCH, says(None, *((question, make) if first else (make, question))), says(None, make), says("Done."))
    asked = []

    async def put(page):
        asked.append(page)
        assert not (server.store.DATA / "exhibitions").exists()
        return 1
    assert loop(model, tmp_path, put) == "Done." and len(asked) == 1
    events = [json.loads(x) for p in (tmp_path / "logs").glob("*.jsonl") for x in p.read_text().splitlines()]
    done = [(e["tool"], e["ok"]) for e in events if e["event"] == "tool"]
    assert sorted(done[1:3]) == [("ask_user", True), ("create_exhibition", False)] and done[3] == ("create_exhibition", True)  # the same call is allowed once the answer is known


def test_only_one_question_per_request(world, tmp_path):
    again = ASK | {"question": "And which one should close it?"}
    model = Script(SEARCH, says(None, ("ask_user", ASK)), says(None, ("ask_user", again)), says("Done."))
    asked = []

    async def put(page):
        asked.append(page)
        return None
    loop(model, tmp_path, put)
    assert len(asked) == 1 and "only once" in told(model)[0]


def test_a_curator_that_only_searches_is_told_to_finish(world, tmp_path):
    seen = []

    class Endless(Script):
        async def ask(self, contents, tools, log):
            seen.append([p.text for p in contents[-1].parts if p.text])
            return says(None, ("search_art", {"query": f"rain {len(seen)}"})) if not any("steps left" in t for t in seen[-1]) else says("Done.")
    assert loop(Endless(says("x")), tmp_path, None) == "Done." and len(seen) == agent.MAX_STEPS - agent.HURRY + 1


def test_the_time_for_the_answer_is_not_the_curators(world, tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "RUN_SECONDS", 0.5)

    async def put(page):
        await asyncio.sleep(0.8)
        return 1
    assert loop(Script(SEARCH, says(None, ("ask_user", ASK)), says("Done.")), tmp_path, put) == "Done."


def test_without_a_page_the_curator_is_told_to_stop(world, tmp_path):
    model = Script(SEARCH, says(None, ("ask_user", ASK), ("create_exhibition", plan())), says(None, ("ask_user", ASK | {"question": "Again?"})), says("Please pick."))
    assert loop(model, tmp_path, None) == "Please pick." and "only once" in told(model)[0]
    assert not (server.store.DATA / "exhibitions").exists()
    model = Script(SEARCH, says(None, ("ask_user", ASK)), says("Please pick."))
    assert loop(model, tmp_path, None) == "Please pick." and "wait for their next message" in told(model)[0]


def test_a_refused_question_may_be_corrected(world, tmp_path):
    bad = ASK | {"options": [{"id": 1, "effect": "a"}, {"id": 777, "effect": "b"}]}
    asked = []

    async def put(page):
        asked.append(page)
        return 3
    assert loop(Script(SEARCH, says(None, ("ask_user", bad)), says(None, ("ask_user", ASK)), says("Done.")), tmp_path, put) == "Done." and len(asked) == 1


@pytest.mark.parametrize("typed, pick", [("2", 3), ("", None), ("9", None), ("²", None), (EOFError, None)])
def test_the_command_line_asks_too(world, monkeypatch, typed, pick):
    call("search_art", query="rain")

    def answer(_):
        if typed is EOFError:
            raise EOFError
        return typed
    monkeypatch.setattr("builtins.input", answer)
    assert asyncio.run(agent.choose(ask().structured_content)) == pick


def test_the_page_shows_the_question_above_everything(world):
    call("search_art", query="rain")
    page = web.shell({"now": {}, "show": None, "stage": None}, "t").to_json()
    assert [n["name"] for n in nodes(page["view"], "Slot")] == ["question", "stage"]
    buttons = nodes(ask().structured_content["view"], "Button")
    assert [b["label"] for b in buttons] == ["Pick this one", "Pick this one", "Let the curator choose"]


# ---------- the tool log and the design line ----------
def test_the_log_shows_plain_words_and_the_real_call(world, studio):
    s, app = studio(says(None, ("search_art", {"query": "rain", "limit": 5}), ("search_art", {"query": "quantum computing"})), says("Done."))
    with app as c:
        post(c, "ask", prompt="Rain")
        good, bad = finish(c)["now"]["events"]
    assert (good["title"], good["call"]) == ("Searched the museum", 'search_art(query: "rain", limit: 5)') and json.loads(good["sent"]) == {"query": "rain", "limit": 5}
    assert good["got"].startswith('{"note"') and len(good["got"]) <= 1203 and good["at"].endswith(" s")
    assert bad["title"] == "Searching the museum did not work" and not bad["ok"] and "No open-licence paintings" in bad["result"]


def test_every_tool_has_plain_words():
    async def go():
        async with Client(server.mcp) as c:
            return {t.name for t in await c.list_tools() if not agent.page_only(t)}
    assert asyncio.run(go()) == set(web.DOING) == set(web.DONE)


def test_the_design_line_names_each_kind_once():
    kinds = lambda *k: web.layouts.design([{"kind": x} for x in k])
    assert kinds("journey").endswith(": a journey.") and kinds("journey", "spotlight", "journey", "timeline").endswith(": a journey, a spotlight and a timeline.")


@pytest.mark.parametrize("result, line", [
    ("The user picked 'St. Jerome in the Desert. A Study'. Its id is 7. Build on it, and do not ask again.", "You picked 'St. Jerome in the Desert. A Study'."),
    ("The user picked 'The user. A portrait'. Its id is 7. Build on it, and do not ask again.", "You picked 'The user. A portrait'."),
    ("The user let the curator choose. Decide yourself, and do not ask again.", "You let the curator choose."),
])
def test_the_log_shows_the_whole_title_that_was_picked(result, line):
    assert web.brief("ask_user", True, result) == line


def test_the_reminder_to_finish_survives_an_empty_reply(tmp_path):
    """The reply at the very step of the reminder may be blank. The curator must still be told, once."""
    turn, told = [0], []

    class Blank(Script):
        async def ask(self, contents, tools, log):
            turn[0] += 1
            told[:] = [p.text for c in contents for p in c.parts if p.text and "steps left" in p.text]
            if turn[0] == agent.MAX_STEPS - agent.HURRY:
                return says()
            return says("Done.") if turn[0] == agent.MAX_STEPS else says(None, ("search_art", {"query": f"rain {turn[0]}"}))
    assert loop(Blank(says("x")), tmp_path, None) == "Done."
    assert len(told) == 1 and f"You have {agent.HURRY - 1} steps left" in told[0]
