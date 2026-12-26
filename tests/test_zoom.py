"""Looking closely at one painting: the larger pictures, the page around them, and how the painting moves. No LLM and no internet."""
import asyncio
import base64
import json
import re
import threading
import time

import pytest
from fastmcp import Client

import museum_api
import museum_server as server
import store
import studio as web
from conftest import call, jpeg, says
from test_step3 import TOKEN, buttons, key, make, nodes, post, section, show, stage, studio, swap_args, wait_for  # noqa: F401  (key and studio are fixtures)
from test_step4 import node

BIG = f"https://{museum_api.IMAGE_HOST}/big.jpg"


def read(i):
    async def go():
        async with Client(server.mcp) as c:
            [r] = await c.read_resource(f"museum://large/{i}")
            return base64.b64decode(r.blob)
    return asyncio.run(go())


@pytest.fixture
def big(world):
    """Every pretend work also has a larger picture."""
    for a in world.values():
        if a["images"]:
            a["images"]["print"] = {"url": BIG}
    return world


# ---------- the larger picture ----------
def test_a_visitor_may_look_closely_and_nothing_is_saved(big, monkeypatch):
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    assert read(1)[:2] == b"\xff\xd8" and not store.DATA.exists()


@pytest.mark.parametrize("i", [20, 21, 22, 23, 24, 999])  # sculpture, copyrighted, no picture, other hosts, unknown
def test_only_open_paintings_have_a_larger_picture(big, i):
    with pytest.raises(Exception):
        read(i)


@pytest.mark.parametrize("print_", [None, {}, "x", {"url": None}, {"url": "https://evil.example/1.jpg"}, {"url": BIG.replace("https", "http")}])
def test_a_larger_picture_from_elsewhere_is_refused(world, print_):
    world[1]["images"]["print"] = print_
    with pytest.raises(Exception):
        read(1)


# ---------- the studio ----------
def test_only_works_on_the_wall_are_enlarged_and_a_failure_can_be_tried_again(big, studio, monkeypatch):
    make()
    _, app = studio(says("x"))
    real = museum_api.download
    with app as c:
        for i in ("4", "0" * 5000, "x"):  # not on the wall, absurd, not a number
            assert c.get(f"/large/{i}.jpg").status_code == 404
        monkeypatch.setattr(museum_api, "download", lambda url, *a: (500, b"") if url == BIG else real(url, *a))
        assert c.get("/large/1.jpg").status_code == 404
        monkeypatch.setattr(museum_api, "download", real)
        r = c.get("/large/1.jpg")
        assert r.status_code == 200 and r.content[:2] == b"\xff\xd8" and r.headers["content-type"] == "image/jpeg"


def test_a_slow_picture_is_not_waited_for(big, studio, monkeypatch):
    make()
    s, app = studio(says("x"))
    real, go, asked = museum_api.download, threading.Event(), []

    def slow(url, *a):
        if url == BIG:
            asked.append(url)
            go.wait(20)
        return real(url, *a)
    monkeypatch.setattr(museum_api, "download", slow)
    with app as c:
        started = time.monotonic()
        assert [c.get("/large/1.jpg").status_code for _ in range(2)] == [503, 503] and time.monotonic() - started < 8
        go.set()
        wait_for(lambda: s.large[1].done())
        assert c.get("/large/1.jpg").status_code == 200 and len(asked) == 1  # asked once, however often the page asks
        go.clear()
        c.get("/large/2.jpg")
        started = time.monotonic()
        threading.Timer(3, go.set).start()
    assert time.monotonic() - started < 10  # closing does not wait for it either


def test_leafing_through_a_slow_museum_piles_up_nothing(studio):
    s, _ = studio(says("x"))

    async def go():
        gate, active, most = asyncio.Event(), 0, 0

        class Client:
            async def read_resource(self, uri):
                nonlocal active, most
                active += 1
                most = max(most, active)
                await gate.wait()
                active -= 1
                return [type("R", (), {"blob": base64.b64encode(b"x").decode()})]
        s.museum.client = Client()
        s.show = {"wall": [{"id": i} for i in range(40)]}
        waits = [asyncio.create_task(s.enlarge(i)) for i in range(20)]
        await asyncio.sleep(0.1)
        assert most == 2 and len(s.large) <= 6 and 19 in s.large  # two on their way, a short queue, and the one just opened
        gate.set()
        answers = await asyncio.gather(*waits)
        assert answers[19] == (200, b"x") and {code for code, _ in answers} == {200, 404}
        for i in range(20, 40):
            assert await s.enlarge(i) == (200, b"x")
        assert len(s.large) <= 8 and not s.reading
        s.show = None
        assert await s.enlarge(39) == (404, None)  # no longer on the wall, even if it is still here
    asyncio.run(go())


# ---------- the page ----------
def test_every_large_painting_can_be_opened_and_no_small_one():
    page = show(make(sections=[section(k) for k in ("journey", "face_to_face", "timeline", "colour_story", "spotlight")])).structured_content["view"]
    for frame in [n for n in nodes(page, "Div") if "nm-frame" in (n.get("cssClass") or "")]:
        small, closer = re.search("nm-peek|nm-thumb", frame["cssClass"]), nodes(frame, "Button")
        assert len(closer) == (0 if small else 1)
        if closer:
            assert '"zoom"' in json.dumps(closer[0]["onClick"]) and closer[0]["ariaLabel"].startswith("Look closer at {{ show.works.w")


def test_the_view_may_be_framed_only_by_our_page_and_takes_only_a_number_and_a_short_name(studio):
    _, app = studio()
    with app as c:
        r = c.get("/zoom")
        assert "frame-ancestors 'self'" in r.headers["content-security-policy"] and c.get("/zoom.js").status_code == 200
    assert "innerHTML" not in r.text and r"/^#id=(\d{1,10})(?:&from=([a-z0-9]{0,8}))?$/" in r.text


def test_the_view_closes_when_the_painting_is_taken_down(studio):
    ex = make()
    call("swap_work", **swap_args(ex))  # work 3 goes, work 4 comes
    _, app = studio(says("x"))
    with app as c:
        gone = lambda i: c.get(f"/ui/now?seen=0&zoom={i}").json()["gone"]
        assert [gone(i) for i in ("3", "", "x", "9" * 40)] == [""] * 4
        post(c, "decide", decision="approve", **buttons(stage(c)["card"]))
        assert gone("3") == "3" and gone("4") == ""


def test_no_expression_uses_what_prefab_cannot_read():
    """Prefab shows an expression that it cannot read as text, without any error. It has no [index]."""
    page = json.dumps(web.shell({"now": {}, "show": None, "stage": None}, TOKEN).to_json()) + json.dumps(show(make()).structured_content["view"])
    assert not [e for e in re.findall(r"\{\{(.*?)\}\}", page) if "[" in e]


# ---------- how the painting moves ----------
MOVE = "import {fit, most, keep, toward} from './zoom.js'; const [view, shape, steps] = JSON.parse(process.argv[1]); const size = fit(view, shape), limit = most(size, 3400); let at = {s: 1, x: 0, y: 0}; const all = [];" \
       "for (const [kind, a, x, y] of steps) { const was = at; at = kind === 'go' ? toward(at, a, {x, y}, size, view, limit) : keep({s: at.s, x: at.x + x, y: at.y + y}, size, view, limit); all.push([was, at]); } console.log(JSON.stringify([size, limit, all]))"


@pytest.mark.parametrize("shape", [0.05, 0.4, 1, 1.6, 10.8])
@pytest.mark.parametrize("view", [(1400, 700), (358, 560), (1, 1)])
def test_the_painting_never_leaves_the_window(view, shape):
    w, h = view
    steps = [["go", 3, w * .4, h * -.4], ["move", 0, 9e4, -9e4], ["go", 99, 5, 5], ["move", 0, -9e4, 9e4], ["go", 1.2, 0, 0], ["go", 0, 3, 3]]
    size, limit, all_ = node(MOVE, {"w": w, "h": h}, shape, steps)
    assert size["w"] <= w + .01 and size["h"] <= h + .01 and abs(size["w"] / size["h"] - shape) < 1e-6 * shape + 1e-6 and 3 <= limit <= 16
    for _, at in all_:
        assert 1 <= at["s"] <= limit
        for side, room, where in (("w", w, "x"), ("h", h, "y")):
            assert abs(at[where]) <= max(0, (size[side] * at["s"] - room) / 2) + .01  # no empty edge while it is larger than the window
    assert all_[-1][1] == {"s": 1, "x": 0, "y": 0}


def test_the_spot_under_the_pointer_stays():
    _, _, [[was, at]] = node(MOVE, {"w": 1000, "h": 800}, 1.25, [["go", 2.5, 200, -100]])
    assert all(abs((p - was[k]) / was["s"] - (p - at[k]) / at["s"]) < 1e-9 for p, k in ((200, "x"), (-100, "y")))
