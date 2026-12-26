"""The "How it works" page must stay true."""
import asyncio
import json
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
    assert set(how.TOOLS) == every and {text.split()[0] for _, text, real in how.SENT if real} <= curators
    later = {t.name for t in tools() if agent.comes_after(t)}
    assert set(how.LATER) == later and set(how.START) == curators - later and (len(how.START), len(how.LATER)) == (6, 4)  # the text says six, four and ten


def run(name):
    return [json.loads(line) for line in (web.HERE / "logs" / name).read_text().splitlines()]


def test_the_story_is_the_run_in_the_logs():
    """The page says that the story follows two real runs."""
    calls = [e for e in run("final/1-theme-monsoon.jsonl") if e["event"] == "tool"]
    assert [c["tool"] for c in calls] == ["search_art", "ask_user", "create_exhibition", "show_exhibition"] and calls[0]["args"]["query"] == "monsoon"
    found = json.loads(calls[0]["result"])
    assert (found["total"], [w["id"] for w in found["works"]]) == (12, how.FOUND) and len(how.FOUND) == 10
    assert [o["id"] for o in calls[1]["args"]["options"]] == how.OFFERED and f"Its id is {how.OFFERED[0]}." in calls[1]["result"]
    assert [w["id"] for w in calls[2]["args"]["works"]] == how.HUNG
    swap = next(e for e in run("final/2-swap-declined.jsonl") if e["event"] == "tool" and e["tool"] == "swap_work")
    assert (swap["args"]["remove_id"], swap["args"]["add_id"]) == (how.HUNG[1], how.STORM)


def test_the_three_plans_are_real():
    for theme, name in (("Monsoon", "final/1-theme-monsoon.jsonl"), ("Longing", "step6/run_20261226_191930_135109.jsonl"), ("Winter", "tools/theme-flash-new-1.jsonl")):
        plan = next(e["args"] for e in run(name) if e["event"] == "tool" and e["tool"] == "create_exhibition" and e["ok"])
        assert how.PLANS[theme] == (plan["mood"], plan["title"], [(s["kind"], s["heading"], s["work_ids"]) for s in plan["sections"]])
        assert plan["mood"] in server.store.Mood.__args__ and {s["kind"] for s in plan["sections"]} <= set(layouts.BUILD)


def test_the_diagram_shows_the_route_of_every_step():
    page = how.build().to_json()["view"]
    drawn = {c.split("nm-at-")[1].split()[0] for n in nodes(page, "Div") if "nm-at-" in (c := n.get("cssClass", ""))}
    assert drawn == {n[0] for n in how.NODES}
    ends = {"page": {"page", "studio"}, "native": {"gemini", "studio"}, "mcp": {"studio", "server"}, "web": {"server", "museum"}, "file": {"server", "files"}}
    routes = [{"page"}, set(), {"mcp"}, {"native", "mcp"}, {"web"}, {"web", "mcp", "native"}, {"native", "mcp", "page"}, {"file", "mcp", "page"}, {"page", "mcp"}]
    assert set(ends) == set(how.WIRES) and [set(b[5].split()) for b in how.BEATS] == routes
    for beat, route in zip(how.BEATS, routes):
        assert set(beat[4].split()) == (set().union(*(ends[w] for w in route)) or {"gemini"})
    places = {9.0: {"page"}, 36.5: {"studio", "gemini"}, 66.0: {"server"}, 88.0: {"museum"}, 91.5: {"museum", "files"}}  # what travels starts and ends at a part that is lit
    for k, (step, _, _) in enumerate(how.SENT, 1):
        for x in re.search(rf"\.nm-sent-{k} {{ --from: ([\d.]+)%; --to: ([\d.]+)%", layouts.CSS).groups():
            assert places[float(x)] & set(how.BEATS[step - 1][4].split()), (k, x)


def test_every_step_has_its_place_in_the_scene():
    """The steps live in how.py, their places in page.css and the buttons in both."""
    page = how.build().to_json()
    count = len(how.BEATS)
    buttons = [n for n in nodes(page["view"], "Button") if "nm-dotted" in n.get("cssClass", "")]
    assert page["state"]["step"] == 0 and [b["label"] for b in buttons] == [str(n) for n in range(1, count + 1)]
    for n in range(1, count + 1):
        assert f".nm-s{n} .nm-shade" in layouts.CSS
    assert f".nm-s{count + 1}" not in layouts.CSS and {n for n, _, _ in how.SENT} <= set(range(1, count + 1))
    for k in range(1, len(how.SENT) + 1):
        assert f".nm-sent-{k} {{ --from:" in layouts.CSS


def test_it_opens_from_the_museum_and_leads_back(studio):
    s, app = studio(says("x"))
    with app as c:
        r = c.get("/how")
        assert r.status_code == 200 and how.TOUR in r.text and 'src="/tour.js"' in r.text and "frame-ancestors 'none'" in r.headers["content-security-policy"]
        links = [n for n in nodes(web.shell(s.snapshot(), "t").to_json()["view"], "Link") if n["href"] == "/how"]
        assert sorted(n["target"] for n in links) == ["_blank", "_blank", "_self", "_self"]  # panel and bar; a new tab during a run
        page = how.build().to_json()["view"]
        assert [n["href"] for n in nodes(page, "Link")] == ["/", "/"]
        pictures = [n["src"] for n in nodes(page, "Image")]
        assert len(set(pictures)) == 27 and all(c.get(p).headers["content-type"] == "image/jpeg" for p in pictures)
        assert c.get("/tour.js").headers["content-type"].startswith("text/javascript") and "tour.js" not in c.get("/").text
        for bad in ("/pictures/none.jpg", "/pictures/..%2Fdata%2Fimages%2F1.jpg", "/pictures/A.jpg"):
            assert c.get(bad).status_code == 404


def test_the_example_does_not_recolour_the_page():
    """A mood inside the museum page recolours all of it (.nm-studio:has(...)); this page must win against that."""
    css = layouts.CSS
    last = max(css.index(f".nm-studio:has(.nm-{mood})") for mood in ("ember", "indigo", "moss", "ivory", "charcoal"))
    assert css.index(".nm-studio.nm-how { --night:") > last


def test_the_search_result_is_one_the_server_would_send():
    limit = next(t for t in tools() if t.name == "search_art").input_schema["properties"]["limit"]
    assert limit["default"] == len(how.FOUND)


def test_nothing_repeats_and_calm_visitors_see_no_motion():
    """The scene moves once per step, and not at all for people who switched motion off."""
    css = layouts.CSS[layouts.CSS.index("/* how it works"):layouts.CSS.index("/* the curator's question")]
    assert "infinite" not in css
    calm = layouts.CSS[layouts.CSS.rindex("@media (prefers-reduced-motion: reduce)"):]
    for part in (".nm-scene *", ".nm-net *", ".nm-plugs *", ".nm-shade", ".nm-cam::before"):
        assert part in calm


def test_the_owl_stands_where_the_curator_speaks(studio):
    s, app = studio(says("x"))
    owls = [n for n in nodes(web.shell(s.snapshot(), "t").to_json()["view"], "Image") if n["src"] == "/pictures/owl.jpg"]
    assert len(owls) >= 3 and all(n["alt"] == "" for n in owls)  # the name is written beside it, so a screen reader should not hear it twice
    with app as c:
        assert c.get("/pictures/owl.jpg").headers["content-type"] == "image/jpeg"


def test_the_desk_and_the_drawer_hold_every_tool_by_name():
    page = how.build().to_json()["view"]
    trays = [(n["cssClass"], [c["content"] for c in nodes(n, "Text") if c.get("cssClass") == "nm-call"]) for n in nodes(page, "Div") if n.get("cssClass", "").startswith("nm-tray ")]
    assert trays == [("nm-tray nm-out", list(how.START)), ("nm-tray nm-shut", list(how.LATER)), ("nm-tray nm-out", list(how.START)), ("nm-tray nm-out nm-added", list(how.LATER))]
    assert set(how.SHORT) == {*how.START, *how.LATER}
    said = json.dumps(page)
    assert "about 1,200 tokens" in said and "about 2,900 tokens" in said
