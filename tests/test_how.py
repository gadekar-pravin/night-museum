"""The "How it works" page must stay true."""
import asyncio
import re

import agent
import how
import layouts
import museum_server as server
import studio as web
from conftest import says
from fastmcp import Client
from test_step3 import nodes, studio  # noqa: F401  (studio is a fixture)


def tools():
    async def go():
        async with Client(server.mcp) as c:
            return await c.list_tools()
    return asyncio.run(go())


def test_it_names_exactly_the_tools_that_exist():
    every, curators = {t.name for t in tools()}, {t.name for t in tools() if not agent.page_only(t)}
    assert set(how.TOOLS) == every and {t for s in how.STEPS for t in s[4].split(", ") if t} <= every
    later = {t.name for t in tools() if agent.comes_after(t)}
    assert set(how.LATER) == later and set(how.START) == curators - later and (len(how.START), len(how.LATER)) == (6, 4)  # the text says six, four and ten


def test_its_facts_match_the_app():
    for mood, sections in how.PLANS.values():
        assert mood in server.store.Mood.__args__ and {k for k, _ in sections} <= set(layouts.BUILD)


def test_the_diagram_lights_up_only_what_it_draws():
    drawn = {c.split("nm-at-")[1].split()[0] for n in nodes(how.build().to_json()["view"], "Div") if "nm-at-" in (c := n.get("cssClass", ""))}
    assert {p for h in how.HOPS for p in h[2].split()} | {w[:-1] for h in how.HOPS for w in h[3].split()} == drawn


def test_it_opens_from_the_museum_and_leads_back(studio):
    s, app = studio(says("x"))
    with app as c:
        r = c.get("/how")
        assert r.status_code == 200 and "From a theme to an exhibition" in r.text and "frame-ancestors 'none'" in r.headers["content-security-policy"]
        links = [n for n in nodes(web.shell(s.snapshot(), "t").to_json()["view"], "Link") if n["href"] == "/how"]
        assert sorted(n["target"] for n in links) == ["_blank", "_blank", "_self", "_self"]  # panel and bar; a new tab during a run
        page = how.build().to_json()["view"]
        assert [n["href"] for n in nodes(page, "Link")] == ["/", "/"]
        pictures = [n["src"] for n in nodes(page, "Image")]
        assert len(pictures) == 11 and all(c.get(p).headers["content-type"] == "image/jpeg" for p in pictures)
        for bad in ("/pictures/none.jpg", "/pictures/..%2Fdata%2Fimages%2F1.jpg", "/pictures/A.jpg"):
            assert c.get(bad).status_code == 404


def test_the_example_does_not_recolour_the_page():
    """A mood inside the museum page recolours all of it (.nm-studio:has(...)); this page must win against that."""
    css = layouts.CSS
    last = max(css.index(f".nm-studio:has(.nm-{mood})") for mood in ("ember", "indigo", "moss", "ivory", "charcoal"))
    assert css.index(".nm-studio.nm-how { --night:") > last


def test_the_example_search_is_one_the_server_would_answer():
    """The diagram says 10 of 28: the server sends 10 unless it is asked for more."""
    limit = next(t for t in tools() if t.name == "search_art").input_schema["properties"]["limit"]
    assert limit["default"] == 10 and any("10 of 28" in h[1] for h in how.HOPS)


def test_nothing_moves_before_play():
    page = how.build().to_json()
    assert page["state"]["playing"] is False
    moving = [line for line in layouts.CSS.splitlines() if ".nm-spark" in line and re.search(r"animation(-name)?:", line)]
    assert moving and all(".nm-moving" in line for line in moving)


def test_the_owl_stands_where_the_curator_speaks(studio):
    s, app = studio(says("x"))
    owls = [n for n in nodes(web.shell(s.snapshot(), "t").to_json()["view"], "Image") if n["src"] == "/pictures/owl.jpg"]
    assert len(owls) >= 3 and all(n["alt"] == "" for n in owls)  # the name is written beside it, so a screen reader should not hear it twice
    with app as c:
        assert c.get("/pictures/owl.jpg").headers["content-type"] == "image/jpeg"
