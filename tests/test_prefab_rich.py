"""Contract tests for the expanded Prefab UI: new section kinds, studio primitives, /how widgets, and Defs/$ref."""
import json
import re

import pytest

import how
import layouts
import store
import studio as web
from conftest import call
from test_step3 import TOKEN, make, nodes, section, show, studio  # noqa: F401  (studio is a fixture)


def refs(tree):
    """All $ref template names referenced anywhere in a serialized Prefab tree."""
    found = [tree["$ref"]] if isinstance(tree, dict) and isinstance(tree.get("$ref"), str) else []
    for child in tree.values() if isinstance(tree, dict) else tree if isinstance(tree, list) else []:
        found += refs(child)
    return found


@pytest.mark.parametrize("kind, part", [
    ("face_to_face", "Grid"),
    ("face_to_face", "Card"),
    ("scale_story", "BarChart"),
    ("scale_story", "Metric"),
    ("catalogue", "DataTable"),
    ("catalogue", "Tabs"),
])
def test_exhibition_sections_compose_rich_prefab_components(kind, part):
    ex = make(sections=[{"kind": kind, "heading": f"The {kind}", "work_ids": [1, 2] if kind == "face_to_face" else [1, 2, 3], "note": "Note"}])
    page = show(ex).structured_content
    [box] = [d for d in nodes(page["view"], "Div") if d.get("cssClass") == f"nm-section nm-{kind}"]  # not the whole page: the inspector has a table and cards of its own
    assert nodes(box, part), f"{kind} should contain Prefab {part}"


def test_scale_story_handles_missing_dimensions_and_inspector_is_accurate(world):
    for i in (1, 2, 3):
        world[i]["dimensions"] = {}
    ex = make(sections=[{"kind": "scale_story", "heading": "Sizes", "work_ids": [1, 2, 3], "note": ""}])
    page = show(ex).structured_content
    assert not nodes(page["view"], "BarChart")
    assert page["state"]["show"]["sections"]["s0"]["tallest"] == "Unknown"
    assert page["state"]["show"]["sections"]["s0"]["measured"] == "0 of 3"
    assert "BarChart" not in page["state"]["show"]["prefab"]["components"]
    assert "BarChart" not in page["state"]["show"]["prefab"]["plan"][0]["components"]


def test_new_sections_keep_outside_text_in_state_and_resolve_all_refs(world):
    world[1]["culture"] = ["MARK {{ 1+1 }}"]
    ex = make(sections=[
        {"kind": "scale_story", "heading": "MARK {{ 1+1 }}", "work_ids": [1, 2, 3], "note": "MARK {{ 1+1 }}"},
        {"kind": "catalogue", "heading": "MARK {{ 1+1 }}", "work_ids": [1, 2, 3], "note": "MARK {{ 1+1 }}"},
    ])
    page = layouts.build(ex).to_json()
    view_json = json.dumps(page["view"])
    assert "MARK" not in view_json and "MARK" in json.dumps(page["state"])
    assert not [e for e in re.findall(r"\{\{(.*?)\}\}", view_json) if "[" in e]
    for ref in set(re.findall(r"\{\{ (show[\w.]+) \}\}", view_json)):
        value = page["state"]
        for step in ref.split("."):
            value = value[step]
        assert value not in (None, ""), ref


def test_new_sections_have_zoom_buttons_and_survive_remove_work():
    ex = make(sections=[
        {"kind": "scale_story", "heading": "Sizes", "work_ids": [1, 2], "note": ""},
        {"kind": "catalogue", "heading": "Index", "work_ids": [1, 2, 3], "note": ""},
    ])
    view = show(ex).structured_content["view"]
    frames = [n for n in nodes(view, "Div") if "nm-frame" in (n.get("cssClass") or "")]
    assert len(frames) == 5 and all(len(nodes(f, "Button")) == 1 for f in frames)
    ok, prop = call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason="Too similar")
    assert ok and any("Sizes" in e and "also goes" in e for e in prop["effects"])


def test_prefab_inspector_dialog_and_defs_resolve():
    ex = make(sections=[
        {"kind": "scale_story", "heading": "Sizes", "work_ids": [1, 2, 3], "note": ""},
        {"kind": "catalogue", "heading": "Index", "work_ids": [1, 2, 3], "note": ""},
    ])
    page = show(ex).structured_content
    assert nodes(page["view"], "Dialog")
    assert set(refs(page["view"])) <= set(page["defs"])
    assert {"BarChart", "DataTable", "Tabs", "Dialog", "Define/Use"} <= set(page["state"]["show"]["prefab"]["components"])


def test_tabs_have_explicit_non_colliding_names():
    shell_view = web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()["view"]
    ex = make(sections=[
        {"kind": "catalogue", "heading": "One", "work_ids": [1, 2], "note": ""},
        {"kind": "catalogue", "heading": "Two", "work_ids": [2, 3], "note": ""},
    ])
    stage_view = show(ex).structured_content["view"]
    shell_tabs = [t.get("name") for t in nodes(shell_view, "Tabs")]
    stage_tabs = [t.get("name") for t in nodes(stage_view, "Tabs")]
    assert shell_tabs == ["desk_tab"]
    assert stage_tabs == ["cat_tab_s0", "cat_tab_s1"]
    assert not (set(shell_tabs) & set(stage_tabs))


def test_ask_user_uses_card_badge_and_progress():
    choice = {
        "id": "abc12345",
        "question": "Which opens?",
        "left": 90,
        "options": [
            {"id": 1, "title": "One", "line": "1800, India", "effect": "Calm", "image": "/found/1.jpg", "aspect": 1.0},
            {"id": 2, "title": "Two", "line": "1850, Japan", "effect": "Storm", "image": "/found/2.jpg", "aspect": 0.8},
        ],
    }
    page = layouts.question(choice).to_json()
    assert len(nodes(page["view"], "Card")) == 2
    assert not nodes(page["view"], "ChoiceCard")
    assert nodes(page["view"], "Badge") and nodes(page["view"], "Progress")
    assert [b["label"] for b in nodes(page["view"], "Button")] == ["Pick this one", "Pick this one", "Let the curator choose"]


def test_studio_shell_primitives_saved_open_guard_and_approval_semantics():
    page = web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()
    view = page["view"]
    for part in ("Tabs", "Tab", "Card", "Badge", "Alert", "Dialog", "Kbd", "Loader"):
        assert nodes(view, part), f"studio shell should use Prefab {part}"
    assert set(refs(view)) <= set(page["defs"])
    assert {"Escape", "[", "0"} <= set(page["keyBindings"])
    raw = json.dumps(view)
    assert '"action": "focus"' in raw and '"action": "toggleState"' in raw
    assert '"action": "showToast"' not in raw  # no false-positive toasts on HTTP 200 rejections
    assert not [e for e in re.findall(r"\{\{(.*?)\}\}", raw) if "[" in e]
    # Saved tab keeps keyboard-accessible Open buttons gated on !$item.damaged and busy
    open_btns = [b for b in nodes(view, "Button") if b.get("label") == "Open" and "/ui/open" in json.dumps(b)]
    assert any(b.get("disabled") == "{{ busy }}" and b.get("ariaLabel") == "Open {{ $item.title }}" for b in open_btns)
    # Approval card keeps real H2 heading inside CardHeader
    approval = [n for n in nodes(view, "Card") if n.get("cssClass") == "nm-approval"]
    assert approval and any(h.get("content") == "{{ show.card.question }}" for h in nodes(approval[0], "H2"))


def test_how_page_uses_table_accordion_svg_kbd_and_key_bindings():
    page = how.build().to_json()
    view = page["view"]
    for part in ("Table", "Accordion", "Svg", "Kbd"):
        assert nodes(view, part), f"/how page should use Prefab {part}"
    assert set(refs(view)) <= set(page.get("defs", {}))
    assert {"ArrowLeft", "ArrowRight"} == set(page["keyBindings"])


def test_the_tool_log_opens_for_every_run():
    """Started here, started in another tab, or already running when the page loads."""
    first = lambda running: {"now": {"running": running}, "show": None, "stage": None}
    tab = lambda running: web.shell(first(running), TOKEN).to_json()["state"]["desk_tab"]
    assert (tab(True), tab(False)) == ("log", "curator")
    page = json.dumps(web.shell(first(False), TOKEN).to_json())
    assert "$result.now.running && !now.running" in page and "$result.now.notice ? desk_tab : 'log'" in page


def test_a_decision_elsewhere_is_said_above_every_tab():
    view = web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()["view"]
    parts = {name: json.dumps([n for n in nodes(view, "Div") if n.get("cssClass") == name]) for name in ("nm-now", "nm-desk", "nm-strip")}
    assert "{{ now.waiting.title }}" in parts["nm-now"] and "now.waiting" not in parts["nm-desk"] + parts["nm-strip"]


def test_the_approval_card_says_when_a_chart_goes(world):
    world[4]["dimensions"] = {}
    sizes = lambda ids: [{"kind": "scale_story", "heading": "Sizes", "work_ids": ids, "note": ""}, {"kind": "journey", "heading": "All", "work_ids": [1, 2, 3], "note": ""}]
    lost = "Section 1 'Sizes' loses its size chart, because it needs 2 works with known sizes."
    swap = lambda title, ids: call("swap_work", exhibition_id=make(title=title, sections=sizes(ids))["id"], base_revision=1, remove_id=2, add_id=4, label="New", reason="Calmer")
    ok, two = swap("Two", [1, 2])
    assert ok and lost in two["effects"], two
    ok, three = swap("Three", [1, 2, 3])
    assert ok and lost not in three["effects"]


def test_a_removal_says_when_a_chart_goes(world):
    world[1]["dimensions"] = {}
    ex = make(sections=[{"kind": "scale_story", "heading": "Sizes", "work_ids": [1, 2, 3], "note": ""}])
    ok, prop = call("remove_work", exhibition_id=ex["id"], base_revision=1, work_id=2, reason="Too similar")
    assert ok and any("loses its size chart" in e for e in prop["effects"])


def works(**fields):
    base = {"title": "T", "culture": "C", "label": "L", "about": "", "aspect": 1.0, "palette": [], "width_m": None, "height_m": None}
    return {i: base | {"id": i, "date": date, "year": year} for i, (date, year) in enumerate((("1850", 1850), ("c. 1700", 1690), ("Date unknown", None), ("1850", 1850)), 1)}


def test_the_catalogue_sorts_by_age_and_not_by_the_words_of_a_date():
    state = layouts.section_state({"kind": "catalogue", "heading": "", "note": "", "work_ids": [1, 2, 3, 4]}, works())
    assert [r.get("age") for r in state["rows"]] == [2, 1, None, 2] and "age" not in state["rows"][2]
    ex = make(sections=[{"kind": "catalogue", "heading": "Index", "work_ids": [1, 2, 3], "note": ""}])
    columns = {c["key"]: c.get("sortable", False) for c in next(t for t in nodes(show(ex).structured_content["view"], "DataTable") if "nm-cat-table" in t["cssClass"])["columns"]}
    assert columns["age"] and not columns["date"]


def test_every_catalogue_painting_also_opens_from_a_button():
    """Prefab draws the table's cells anew every second, so a button in a row would lose the keyboard focus. The framed gallery has the buttons."""
    ex = make(sections=[{"kind": "catalogue", "heading": "Index", "work_ids": [1, 2, 3], "note": ""}])
    [gallery] = [t for t in nodes(show(ex).structured_content["view"], "Tab") if t.get("value") == "cards"]
    assert [b["cssClass"].split()[-1] for b in nodes(gallery, "Button")] == ["nm-closer-1", "nm-closer-2", "nm-closer-3"]


def test_a_very_small_side_is_not_zero_in_the_chart():
    small = works()
    small[1] |= {"height_m": 0.005, "width_m": 0.213}
    [bar] = layouts.section_state({"kind": "scale_story", "heading": "", "note": "", "work_ids": [1, 2]}, small)["sizes"]
    assert (bar["height"], bar["width"]) == (0.5, 21)


def test_shortcuts_leave_the_page_behind_an_open_painting_alone():
    keys = json.dumps(web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()["keyBindings"])
    for kept in (f"{{{{ zoom || !({web.FILLED}) ? panel : !panel }}}}", "{{ zoom ? focus : '' }}", "{{ zoom ? step : step + 1 }}"):
        assert kept in keys


@pytest.mark.parametrize("kinds", [["journey", "timeline"], ["face_to_face", "colour_story"], ["spotlight"], ["scale_story"], ["catalogue"]])
def test_the_inspector_lists_what_the_page_is_made_of(kinds):
    ids = {"face_to_face": [1, 2], "spotlight": [1]}
    ex = make(sections=[{"kind": k, "heading": k, "work_ids": ids.get(k, [1, 2, 3]), "note": ""} for k in kinds])
    page = layouts.build(ex).to_json()
    said = page["state"]["show"]["prefab"]
    assert set(said["components"]) == set(layouts.named(page["view"])) | {"Define/Use"}
    for n, k in enumerate(kinds):
        [box] = [d for d in nodes(page["view"], "Div") if d.get("cssClass") == f"nm-section nm-{k}"]
        assert said["plan"][n]["components"].split(", ") == layouts.named(box)


def test_the_approval_card_says_when_a_chart_comes(world):
    world[1]["dimensions"] = {}
    ex = make(sections=[{"kind": "scale_story", "heading": "Sizes", "work_ids": [1, 2], "note": ""}])
    ok, prop = call("swap_work", exhibition_id=ex["id"], base_revision=1, remove_id=1, add_id=4, label="New", reason="Known size")
    assert ok and "Section 1 'Sizes' gets a size chart, because 2 of its works now have known sizes." in prop["effects"]


@pytest.mark.parametrize("year, moves", [(9999, True), ("same", False)])
def test_the_approval_card_says_when_a_timeline_changes_its_order(world, year, moves):
    ex = make(sections=[{"kind": "timeline", "heading": "Years", "work_ids": [1, 2, 3], "note": ""}])
    first = min(ex["works"], key=lambda w: w["year"])
    change = {"action": "swap", "work_id": first["id"], "new": first | {"id": 7, "year": first["year"] if year == "same" else year}, "sections": store.sections_with(ex, first["id"], 7), "reason": "x", "id": "c"}
    said = store.effects(ex | {"change": change})
    assert any("ordered by date" in e for e in said) == moves and "same place on the wall" in said[0] and "page" not in said[0]


def test_every_way_to_open_a_painting_says_where_it_was_opened():
    """One painting in two sections: the keyboard must go back to the section it came from."""
    ex = make(sections=[{"kind": "journey", "heading": "A", "work_ids": [1, 2], "note": ""}, {"kind": "catalogue", "heading": "B", "work_ids": [1, 2], "note": ""}])
    view = show(ex).structured_content["view"]
    doors = [b for b in nodes(view, "Button") if "nm-closer " in b.get("cssClass", "")]
    where = [(b["cssClass"].split()[-2:], next(a["value"] for a in b["onClick"] if a["key"] == "zoom_from")) for b in doors]
    assert len({tuple(c) for c, _ in where}) == len(doors) and all(c[0] == f"nm-from-{place}" for c, place in where)
    [table] = [t for t in nodes(view, "DataTable") if "nm-cat-table" in t["cssClass"]]
    assert "nm-from-t1" in table["cssClass"] and '"value": "t1"' in json.dumps(table["onRowClick"])


@pytest.mark.parametrize("gone, says", [(True, "no known year, so it is not on the date line"), (False, "a known year, so it goes onto the date line")])
def test_the_approval_card_says_when_a_work_leaves_or_joins_the_date_line(world, gone, says):
    """The order of the works can stay the same here: a work without a year always comes last."""
    ex = make(sections=[{"kind": "timeline", "heading": "Years", "work_ids": [1, 2, 3], "note": ""}])
    last = max(ex["works"], key=lambda w: w["year"])
    fresh = last | {"id": 7, "year": None if gone else last["year"]}
    if not gone:
        last["year"] = None
    change = {"action": "swap", "work_id": last["id"], "new": fresh, "sections": store.sections_with(ex, last["id"], 7), "reason": "x", "id": "c"}
    said = [e for e in store.effects(ex | {"change": change}) if "date line" in e]
    assert said == [f"Section 1 'Years' is ordered by date. The new work has {says}."]
