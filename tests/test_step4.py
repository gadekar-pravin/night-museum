"""Contract tests for the 3D room: what it is told, where the works hang, and what happens without 3D. No LLM and no internet."""
import json
import math
import re
import shutil
import subprocess
from typing import get_args

import pytest

import layouts
import store
import studio as web
from conftest import call, says
from test_step3 import WHY, buttons, key, make, nodes, post, show, stage, studio, swap_args  # noqa: F401  (key and studio are fixtures)

ROOM = (web.HERE / "room.html").read_text()


def room(c):
    return c.get("/ui/room").json()


# ---------- what the room is told ----------
def test_the_room_gets_every_work_in_wall_order(studio):
    ex = make(mood="moss")
    _, app = studio()
    with app as c:
        r = room(c)
    assert (r["id"], r["revision"], r["mood"]) == (ex["id"], 1, "moss")
    assert [w["id"] for w in r["works"]] == [1, 2, 3]
    assert r["works"][0] == {"id": 1, "title": "Work 1", "line": layouts.facts(ex["works"][0])["line"], "size": layouts.facts(ex["works"][0])["size"],
                             "image": "/img/1.jpg", "aspect": 2.0, "width_m": 0.2, "height_m": 0.1}


def test_the_room_follows_a_swap_and_goes_dark_after_a_deletion(studio):
    dark = {"id": None, "revision": 0, "mood": None, "works": []}
    ex = make()
    call("swap_work", **swap_args(ex))
    _, app = studio()
    with app as c:
        assert [w["id"] for w in room(c)["works"]] == [1, 2, 3]  # a proposal moves nothing
        after = post(c, "decide", decision="approve", **buttons(stage(c)["card"]))["show"]
        assert [w["id"] for w in room(c)["works"]] == [1, 2, 4] and room(c)["revision"] == after["revision"]
        call("delete_exhibition", exhibition_id=ex["id"], base_revision=after["revision"], reason=WHY)
        post(c, "open", exhibition_id=ex["id"])
        post(c, "decide", decision="approve", **buttons(stage(c)["card"]))
        assert room(c) == dark


def test_an_empty_museum_has_a_dark_room(studio):
    _, app = studio()
    with app as c:
        assert room(c)["works"] == [] and room(c)["id"] is None


def test_a_work_without_a_size_says_so(world):
    del world[2]["dimensions"]
    w = show(make()).structured_content["state"]["show"]["wall"][1]
    assert (w["width_m"], w["height_m"], w["size"]) == (None, None, "Size unknown")
    assert f"'{w['size']}'" in ROOM  # the room marks the work by these exact words


def test_every_mood_has_a_look_with_and_without_3d():
    for mood in get_args(store.Mood):
        assert re.search(rf"^  {mood}: +\[0x", ROOM, re.M) and f"{mood}: '--wall:" in ROOM


# ---------- the page around it ----------
def test_the_room_stays_outside_the_part_that_is_replaced(studio):
    _, app = studio()
    shell = web.shell({"now": {}, "show": None, "stage": None}, "t").to_json()
    frame, lens = nodes(shell["view"], "Embed")
    assert lens["url"] == "/zoom#id={{ zoom }}&from={{ zoom_from }}"
    told = dict(p.split("=", 1) for p in frame["url"].split("#")[1].split("&"))
    assert set(told) == {"id", "rev", "real", "focus", "step"}
    assert not nodes(show(make()).structured_content["view"], "Embed")


def test_the_room_may_be_framed_only_by_our_page(studio):
    _, app = studio()
    with app as c:
        for path in ("/room", "/hang.js"):
            r = c.get(path)
            assert r.status_code == 200 and "frame-ancestors 'self'" in r.headers["content-security-policy"] and "https:" not in r.headers["content-security-policy"]
        assert "javascript" in c.get("/hang.js").headers["content-type"]
        assert c.get("/ui/room").headers["cache-control"] == "no-store"
        assert "frame-ancestors 'none'" in c.get("/").headers["content-security-policy"]


def test_the_room_loads_nothing_from_other_sites_and_never_writes_html():
    assert not re.search(r"https?://", ROOM) and not re.search(r"innerHTML|insertAdjacentHTML|document\.write", ROOM)


def test_without_npm_install_the_studio_still_works(studio, monkeypatch, tmp_path):
    monkeypatch.setattr(web, "THREE", tmp_path / "missing")
    make()
    _, app = studio()
    with app as c:
        assert c.get("/three.js").status_code == 404
        assert c.get("/room").status_code == 200 and len(room(c)["works"]) == 3
    assert 'run "npm install"' in ROOM


# ---------- where the works hang (needs Node, which the 3D library needs anyway) ----------
SCROLL = {"aspect": 10.1124, "width_m": 4.254, "height_m": 0.403}
SMALL = {"aspect": 0.72, "width_m": 0.18, "height_m": 0.25}
TALL = {"aspect": 0.385, "width_m": 0.673, "height_m": 1.746}
HUGE = {"aspect": 1.5, "width_m": 6.0, "height_m": 4.0}
UNKNOWN = {"aspect": 1.3, "width_m": None, "height_m": None}
WALLS = {"scroll and seven": [SMALL] * 4 + [SCROLL] + [TALL] * 3, "eight scrolls": [SCROLL] * 8, "two": [SMALL, TALL], "huge": [HUGE, SMALL, UNKNOWN], "no sizes": [UNKNOWN] * 8}
VIEWS = {"wide": 1130 / 576, "phone": 390 / 540, "strip": 5.0}


def node(code, *args):
    if not shutil.which("node"):
        pytest.skip("Node is not installed")
    r = subprocess.run(["node", "--input-type=module", "-e", code, json.dumps(args)], cwd=web.HERE, capture_output=True, text=True, timeout=20)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def hung(works, view, real):
    code = ("import {hang, closeUp, rim, photo, FOV} from './hang.js'; const [works, view, real] = JSON.parse(process.argv[1]); const h = hang(works, view, real);"
            "console.log(JSON.stringify({...h, spots: h.spots.map(s => ({...s, rim: rim(s.h), photo: photo(s.w, s.h, works[h.spots.indexOf(s)].aspect)})), close: h.spots.map(s => closeUp(s, view)), half: Math.tan(FOV * Math.PI / 360)}))")
    return node(code, works, view, real)


@pytest.mark.parametrize("size, view", [((30, 15), .45), ((4.3, .4), .083), ((28, 14), 320 / 540)])
def test_the_camera_sees_as_far_as_the_wall(size, view):
    works = [{"width_m": size[0], "height_m": size[1], "aspect": size[0] / size[1]}] * 8
    code = "import {hang, far} from './hang.js'; const [works, view] = JSON.parse(process.argv[1]), h = hang(works, view, true); console.log(JSON.stringify([h, far(h.stand.z)]))"
    h, seen = node(code, works, view)
    corner = max(math.dist((s["x"] + dx * s["w"] / 2, s["y"] + dy * s["h"] / 2, 0), (h["stand"]["x"], h["stand"]["y"], h["stand"]["z"])) for s in h["spots"] for dx in (-1, 1) for dy in (-1, 1))
    assert h["stand"]["z"] > 500 and corner < seen and "cam.far = far(" in ROOM


@pytest.mark.parametrize("real", [False, True])
@pytest.mark.parametrize("view", VIEWS)
@pytest.mark.parametrize("wall", WALLS)
def test_every_work_is_in_view_and_none_overlap(wall, view, real):
    works, ratio = WALLS[wall], VIEWS[view]
    h = hung(works, ratio, real)
    assert len(h["spots"]) == len(works)

    def visible(s, eye, sway):
        depth = eye["z"] - 0.054
        return abs(s["x"] - eye["x"]) + sway + s["w"] / 2 + s["rim"] <= h["half"] * depth * ratio and abs(s["y"] - eye["y"]) + s["h"] / 2 + s["rim"] <= h["half"] * depth

    for n, s in enumerate(h["spots"]):
        assert visible(s, h["stand"], 0.2), (n, s)
        assert visible(s, h["close"][n], 0), (n, s)
        assert s["y"] - s["h"] / 2 > 0.3  # above the floor
        (across, tall), aspect = s["photo"], works[n]["aspect"]
        assert across / tall == pytest.approx(aspect)  # never stretched
        assert across <= s["w"] + 1e-9 and tall <= s["h"] + 1e-9 and (across == pytest.approx(s["w"]) or tall == pytest.approx(s["h"]))  # as large as its space
        for t in h["spots"][:n]:
            assert abs(s["x"] - t["x"]) >= (s["w"] + t["w"]) / 2 + 0.3 or abs(s["y"] - t["y"]) >= (s["h"] + t["h"]) / 2 + 0.3
    assert h["stand"]["z"] < 150  # far inside what the camera can see, and nothing fades with distance
    if real:  # the visitor beside the wall is in view and covers nothing
        assert abs(h["person"] - h["stand"]["x"]) + 0.2 + 0.4 <= h["half"] * (h["stand"]["z"] - 0.07) * ratio
        assert h["person"] + 0.4 < min(s["x"] - s["w"] / 2 for s in h["spots"])


def test_true_sizes_are_true_and_unknown_ones_keep_the_normal_size():
    works = [SCROLL, SMALL, UNKNOWN]
    real, normal = hung(works, 2, True)["spots"], hung(works, 2, False)["spots"]
    assert [(s["w"], s["h"]) for s in real[:2]] == [(4.254, 0.403), (0.18, 0.25)]
    assert (real[2]["w"], real[2]["h"]) == (normal[2]["w"], normal[2]["h"])


def test_an_empty_wall_still_has_a_place_to_stand():
    assert hung([], 2, False)["stand"]["z"] > 1


# ---------- what the page asks for ----------
def heard(*hashes, walked=None):
    """The room's wish after these addresses. `walked` is where the visitor went inside the room after the first one."""
    return node("import {read} from './hang.js'; const [hashes, walked] = JSON.parse(process.argv[1]); let w = {};"
                "hashes.forEach((h, i) => { w = read(h, w); if (!i && walked) w.focus = walked; }); console.log(JSON.stringify(w))", hashes, walked)


def test_only_a_pressed_button_moves_the_visitor():
    assert heard("#id=a&rev=1&real=true&focus=7&step=1") == {"id": "a", "rev": "1", "real": True, "step": "1", "focus": "7"}
    assert heard("#id=a&rev=1&focus=7&step=1", "#id=a&rev=2&focus=7&step=1", walked="8")["focus"] == "8"  # a save does not pull them away
    assert heard("#id=a&rev=1&focus=7&step=1", "#id=a&rev=1&focus=7&step=2", walked="8")["focus"] == "7"  # the same button again does
    assert heard("#id=a&rev=1&focus=7&step=1", "#id=b&rev=1&focus=7&step=1")["focus"] is None  # another exhibition starts from the whole wall


@pytest.mark.parametrize("room, ok", [(("a", 2), True), (("a", 1), False), (("b", 2), False), ((None, 0), False)])
def test_only_the_exhibition_that_the_page_shows_may_hang(room, ok):
    code = "import {asked, read} from './hang.js'; const [room, hash] = JSON.parse(process.argv[1]); console.log(asked(room, read(hash, {})))"
    assert node(code, {"id": room[0], "revision": room[1]}, "#id=a&rev=2&step=0") is ok
    assert node(code, {"id": None, "revision": 0}, "#id=&rev=0&step=0") is True


@pytest.mark.parametrize("reports", [[True], [False], [False, True], [True, False], [True, False, True]])
def test_the_room_draws_or_rests_by_the_latest_report(reports):
    """It once stood still on the old exhibition, because "hidden" and "visible" came together and it read only the first."""
    code = "import {inView} from './hang.js'; console.log(inView(JSON.parse(process.argv[1])[0].map(isIntersecting => ({isIntersecting}))))"
    assert node(code, reports) is reports[-1]
    assert "seen = inView(reports)" in (web.HERE / "room.html").read_text()
