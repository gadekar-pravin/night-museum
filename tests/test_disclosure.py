"""Progressive tool disclosure: the curator starts with the tools for finding and making, and gets the rest after reading an exhibition."""
import asyncio

import agent
import museum_server as server
import pytest
import store
from conftest import Script, run, says
from fastmcp import Client
from test_step2 import STAGE, ex  # noqa: F401  (ex is a fixture)
from test_step3 import finish, post, studio  # noqa: F401  (studio is a fixture)

START = ["search_art", "list_exhibitions", "get_exhibition", "show_exhibition", "ask_user", "create_exhibition"]
LATER = ["update_exhibition", "swap_work", "remove_work", "delete_exhibition"]


class Watch(Script):
    """A scripted model that remembers which tools it was offered at every step."""

    def __init__(self, *replies):
        super().__init__(*replies)
        self.offers = []

    async def ask(self, contents, tools, log):
        self.offers.append([t.name for t in tools])
        return await super().ask(contents, tools, log)


def read(ex):
    return ("get_exhibition", {"exhibition_id": ex["id"]})


def test_the_server_lists_every_tool_and_marks_the_later_ones():
    async def go():
        async with Client(server.mcp) as c:
            return await c.list_tools()
    listed = {t.name: agent.comes_after(t) for t in asyncio.run(go())}
    assert {n for n, first in listed.items() if first} == set(LATER) and {listed[n] for n in LATER} == {"get_exhibition"}
    assert set(listed) == {*START, *LATER, "decide_change"}  # other MCP apps still find all of them


def test_the_later_tools_come_after_a_read_and_stay(tmp_path, ex):
    m = Watch(says(None, ("list_exhibitions", {})), says(None, read(ex)), says(None, ("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 1, "mood": "ember"})), says("Done."))
    _, log = run(m, tmp_path)
    assert [sorted(o) for o in m.offers] == [sorted(START), sorted(START), sorted(START + LATER), sorted(START + LATER)]
    assert store.load(ex["id"])["mood"] == "ember"
    assert set(log.events[0]["tools"]) == set(START)
    assert [e["added"] for e in log.events if e["event"] == "tools"] == [LATER] and [e["tools"] for e in log.events if e["event"] == "model"] == [6, 6, 10, 10]


def test_every_run_starts_small_again(tmp_path, ex):
    run(Watch(says(None, read(ex)), says("Read.")), tmp_path)
    second = Watch(says("Hello."))
    run(second, tmp_path)
    assert sorted(second.offers[0]) == sorted(START)


@pytest.mark.parametrize("tool", LATER)
def test_a_guessed_tool_is_refused_with_advice_and_works_after_the_read(tmp_path, ex, tool):
    """The model may know the name, for example from a tool description. The same call must work once it has read the exhibition."""
    args = {"exhibition_id": ex["id"], "base_revision": 1} | ({"title": "Rain at last"} if tool == "update_exhibition" else STAGE[tool])
    m = Watch(says(None, (tool, args)), says(None, read(ex)), says(None, (tool, args)), says("Done."))
    _, log = run(m, tmp_path)
    first, _, last = [e for e in log.events if e["event"] == "tool"]
    assert not first["ok"] and f"You did not have {tool} yet. Call get_exhibition" in first["result"]
    assert last["ok"], last["result"]


def test_a_change_in_the_same_reply_as_the_read_waits(tmp_path, ex):
    """The curator wrote it before it saw the exhibition."""
    change = ("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 1, "title": "Rain at last"})
    m = Watch(says(None, read(ex), change), says(None, change), says("Done."))
    _, log = run(m, tmp_path)
    assert [e["ok"] for e in log.events if e["event"] == "tool"] == [True, False, True] and store.load(ex["id"])["title"] == "Rain at last"


def test_an_invented_tool_gets_only_the_names_it_may_use(tmp_path, ex):
    _, log = run(Watch(says(None, ("paint", {})), says("Sorry.")), tmp_path)
    [event] = [e for e in log.events if e["event"] == "tool"]
    assert all(t in event["result"] for t in START) and not any(t in event["result"] for t in LATER)


def test_a_failed_read_brings_nothing(tmp_path, ex):
    m = Watch(says(None, ("get_exhibition", {"exhibition_id": "no-such-one-00000000"})), says("Not found."))
    _, log = run(m, tmp_path)
    assert sorted(m.offers[1]) == sorted(START) and not [e for e in log.events if e["event"] == "tools"]


def test_a_mark_that_names_no_tool_hides_nothing(tmp_path, ex, monkeypatch):
    """If a server renames or drops the first tool, the marked ones must not become unreachable."""
    monkeypatch.setattr(agent, "comes_after", lambda tool: "gone" if tool.name in LATER else "")
    m = Watch(says("Hello."))
    run(m, tmp_path)
    assert sorted(m.offers[0]) == sorted(START + LATER)


def test_the_page_says_which_tools_were_added(studio, ex):  # noqa: F811
    _, app = studio(says(None, read(ex)), says("Read."))
    with app as c:
        post(c, "ask", prompt="What is here?")
        [event] = finish(c)["now"]["events"]
    assert event["ok"] and all(tool in event["result"] for tool in LATER)
