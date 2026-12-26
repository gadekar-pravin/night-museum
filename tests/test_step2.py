"""Contract tests for changing, approving and taking down. No LLM and no internet."""
import asyncio
import itertools
import json
import threading

import pytest
from fastmcp import Client

import agent
import approval
import museum_api
import museum_server as server
import store
from conftest import Script, call, plan, run, says

KEY = "test-key"
WHY = "It rains harder here"


@pytest.fixture(autouse=True)
def key(monkeypatch):
    monkeypatch.setattr(server, "APPROVAL_KEY", KEY)


@pytest.fixture
def ex():
    """Works 1, 2, 3 with a face_to_face of 1 and 3, at revision 1."""
    return store.load(call("create_exhibition", **plan())[1]["exhibition_id"])


def change(tool, ex, **args):
    return call(tool, exhibition_id=ex["id"], base_revision=ex["revision"], **args)


def shown(ex):
    return call("get_exhibition", exhibition_id=ex["id"])[1]["waiting"]


def decide(card, click="approve", key=KEY, **forged):
    """`forged` changes what is sent after signing, as an attacker would."""
    async def go():
        async with Client(server.mcp) as c:
            if not forged:
                r = await approval.decide(c, key, card, click)
            else:
                proof = {"fingerprint": card["fingerprint"], "signature": approval.sign(key, card["exhibition_id"], card["change_id"], click, card["fingerprint"])}
                args = {"exhibition_id": card["exhibition_id"], "change_id": card["change_id"], "decision": click}
                r = await c.call_tool("decide_change", {k: forged.get(k, v) for k, v in args.items()},
                                      meta={approval.META: {k: forged.get(k, v) for k, v in proof.items()}}, raise_on_error=False)
            return (not r.is_error, json.loads(r.content[0].text) if not r.is_error else r.content[0].text)
    return asyncio.run(go())


def ids(ex):
    return [w["id"] for w in store.load(ex["id"])["works"]]


NEW_WORDS = [{"section": 1, "heading": "New pair", "note": "Still and wild"}]
STAGE = {
    "swap_work": {"remove_id": 3, "add_id": 4, "label": "Harder rain", "reason": WHY, "section_texts": NEW_WORDS},
    "remove_work": {"work_id": 2, "reason": WHY},
    "delete_exhibition": {"reason": WHY},
}


# ---------- editing at once ----------
def test_update_changes_only_what_is_sent(ex):
    ok, done = change("update_exhibition", ex, labels=[{"id": 1, "label": "Shorter"}])
    now = store.load(ex["id"])
    assert ok and done["revision"] == now["revision"] == 2
    assert [w["label"] for w in now["works"]] == ["Shorter", "Label 2", "Label 3"]
    assert now | {"revision": 1, "works": ex["works"]} == ex
    assert json.loads((store.DATA / "previous" / f"{ex['id']}.json").read_text())["revision"] == 1


def test_update_everything_together(ex):
    ok, done = change("update_exhibition", ex, title="Big Rain", mood="ivory", add=[{"id": 4, "label": "New"}], order=[4, 3, 2, 1],
                      sections=[{"kind": "spotlight", "heading": "One", "work_ids": [4]}])
    now = store.load(ex["id"])
    assert ok and ids(ex) == [4, 3, 2, 1] and (now["title"], now["mood"], now["id"]) == ("Big Rain", "ivory", ex["id"])
    assert done["not_in_any_section"] == [3, 2, 1]


def test_added_works_go_last_and_empty_sections_mean_one_journey(ex):
    assert change("update_exhibition", ex, add=[{"id": 4, "label": "New"}], sections=[])[0]
    assert ids(ex) == [1, 2, 3, 4] and store.load(ex["id"])["sections"][0]["work_ids"] == [1, 2, 3, 4]


@pytest.mark.parametrize("args, hint", [
    ({}, "Nothing was sent"),
    ({"order": [1, 2]}, "missing [3]. To take a work down, use remove_work"),
    ({"order": [1, 2, 3, 9]}, "not in this exhibition [9]"),
    ({"order": [1, 2, 3, 3]}, "repeated [3]"),
    ({"order": []}, "missing [1, 2, 3]"),
    ({"labels": [{"id": 9, "label": "x"}]}, "labels names 9"),
    ({"labels": [{"id": 1, "label": "<i></i>"}]}, "label for 1 is blank"),
    ({"labels": [{"id": 1, "label": "a"}, {"id": 1, "label": "b"}]}, "[1] appears more than once"),
    ({"add": [{"id": 1, "label": "x"}]}, "1 is already on the wall"),
    ({"add": [{"id": 20, "label": "x"}]}, "Artwork 20 is not an open-licence painting"),
    ({"add": [{"id": i, "label": "x"} for i in range(4, 10)]}, "the most is 8"),
    ({"sections": [{"kind": "spotlight", "heading": "h", "work_ids": [9]}]}, "uses [9]"),
    ({"title": " "}, "title is blank"),
    ({"mood": "ember"}, "already looks exactly like that"),
    ({"works": []}, "works: Unexpected keyword argument"),
])
def test_bad_updates_change_nothing(ex, args, hint):
    ok, text = change("update_exhibition", ex, **args)
    assert not ok and hint in text and store.load(ex["id"]) == ex


def test_no_update_can_lose_a_work(ex):
    """Try many combinations of fields. Every work that was on the wall must still be there."""
    fields = {
        "title": ["T"], "labels": [[], [{"id": 1, "label": "x"}]], "add": [[], [{"id": 4, "label": "x"}]],
        "order": [[], [1], [3, 2, 1], [4, 3, 2, 1], [4, 1, 2]], "sections": [[], [{"kind": "spotlight", "heading": "h", "work_ids": [2]}]],
    }
    saved = 0
    for names in itertools.chain.from_iterable(itertools.combinations(fields, n) for n in (1, 2, 3)):
        for values in itertools.product(*(fields[n] for n in names)):
            now = store.load(ex["id"])
            saved += change("update_exhibition", now, **dict(zip(names, values)))[0]
            assert {w["id"] for w in now["works"]} <= set(ids(ex))
    assert saved > 5


def test_rename_keeps_titles_unique(ex):
    call("create_exhibition", **plan(title="Second"))
    ok, text = change("update_exhibition", ex, title=" second ")
    assert not ok and "already saved as second-" in text
    assert change("update_exhibition", ex, title="MONSOON")[0]  # its own title in capitals is fine


# ---------- old revisions, waiting changes and races ----------
@pytest.mark.parametrize("tool, args", [("update_exhibition", {"mood": "moss"}), *STAGE.items()])
def test_every_change_needs_the_latest_revision(ex, tool, args):
    assert change("update_exhibition", ex, mood="ivory")[0]
    ok, text = change(tool, ex, **args)
    assert not ok and "at revision 2, not 1" in text and "get_exhibition" in text and store.load(ex["id"])["revision"] == 2


@pytest.mark.parametrize("waiting", STAGE)
@pytest.mark.parametrize("tool, args", [("update_exhibition", {"mood": "moss"}), *STAGE.items()])
def test_nothing_else_changes_while_the_user_decides(ex, waiting, tool, args):
    assert change(waiting, ex, **STAGE[waiting])[0]
    now = store.load(ex["id"])
    ok, text = change(tool, now, **args)
    assert not ok and "waiting for the user" in text and store.load(ex["id"]) == now


def test_two_edits_at_once_save_only_one(ex, monkeypatch):
    real = store.load
    monkeypatch.setattr(store, "load", lambda i: (real(i), threading.Event().wait(0.02))[0])  # widen the gap

    async def go():
        async with Client(server.mcp) as c:
            return await asyncio.gather(*(c.call_tool("update_exhibition", {"exhibition_id": ex["id"], "base_revision": 1, "title": f"T{i}"}, raise_on_error=False) for i in range(6)))
    results = asyncio.run(go())
    assert sum(not r.is_error for r in results) == 1 and real(ex["id"])["revision"] == 2


def test_an_edit_during_the_download_is_noticed(ex, monkeypatch):
    real = museum_api.fetch_work

    def slow(*a):
        now = store.load(ex["id"])
        store.save(now | {"mood": "ivory", "revision": 2})
        return real(*a)
    monkeypatch.setattr(museum_api, "fetch_work", slow)
    for tool, args in (("swap_work", STAGE["swap_work"]), ("update_exhibition", {"add": [{"id": 5, "label": "x"}]})):
        store.save(ex)
        assert "at revision 2, not 1" in change(tool, ex, **args)[1]


# ---------- proposing ----------
@pytest.mark.parametrize("tool", STAGE)
def test_a_proposal_changes_nothing_on_the_wall(ex, tool):
    ok, said = change(tool, ex, **STAGE[tool])
    now = store.load(ex["id"])
    assert ok and said["status"] == "waiting_for_user" and said["effects"] and now["revision"] == 2
    assert now | {"revision": 1, "change": None} == ex
    assert shown(ex)["effects"] == said["effects"]


@pytest.mark.parametrize("tool, args, hint", [
    ("swap_work", {"remove_id": 9}, "Work 9 is not in this exhibition"),
    ("swap_work", {"add_id": 2}, "Work 2 is already in this exhibition"),
    ("swap_work", {"remove_id": 2, "add_id": 20, "section_texts": []}, "Artwork 20 is not"),
    ("swap_work", {"remove_id": 2, "add_id": 99, "section_texts": []}, "No artwork has id 99"),
    ("swap_work", {"label": "\u200b"}, "label for 4 is blank"),
    ("swap_work", {"reason": " "}, "reason was blank"),
    ("swap_work", {"section_texts": []}, "section 1 ('Two skies') was written about work 3"),
    ("swap_work", {"section_texts": NEW_WORDS + [{"section": 2, "heading": "h"}]}, "there is no section 2; this page has 1"),
    ("swap_work", {"section_texts": NEW_WORDS * 2}, "repeats section [1]"),
    ("swap_work", {"section_texts": [{"section": 1, "heading": " "}]}, "heading for section 1 is blank"),
    ("swap_work", {"remove_id": 3, "add_id": 3}, "Work 3 is already in this exhibition"),
    ("remove_work", {"work_id": 9}, "Use one of these ids"),
    ("remove_work", {"reason": "<b></b>"}, "reason was blank"),
    ("delete_exhibition", {"reason": ""}, "reason: String should have at least 1"),
])
def test_bad_proposals_are_refused(ex, tool, args, hint):
    ok, text = change(tool, ex, **STAGE[tool] | args)
    assert not ok and hint in text and store.load(ex["id"]) == ex


def test_two_works_cannot_lose_one(ex):
    small = store.load(call("create_exhibition", **plan(title="Pair", works=plan()["works"][:2], sections=[]))[1]["exhibition_id"])
    ok, text = change("remove_work", small, work_id=1, reason=WHY)
    assert not ok and "at least 2 works" in text


# ---------- deciding ----------
def test_approved_swap_takes_the_same_place(ex):
    change("swap_work", ex, **STAGE["swap_work"])
    assert shown(ex)["effects"][1:] == ["Section 1 'Two skies' will be called 'New pair'.", "The text of section 1 will be: Still and wild"]
    ok, done = decide(shown(ex))
    now = store.load(ex["id"])
    assert ok and done["status"] == "approved" and ids(ex) == [1, 2, 4] and now["works"][2]["label"] == "Harder rain"
    assert now["revision"] == 3 and now["change"] is None and now["sections"] == [{"kind": "face_to_face", "heading": "New pair", "work_ids": [1, 4], "note": "Still and wild"}]


def test_swap_outside_a_pair_needs_no_new_page(ex):
    change("update_exhibition", ex, sections=[{"kind": "journey", "heading": "All", "work_ids": [3, 2, 1]}])
    assert change("swap_work", store.load(ex["id"]), remove_id=2, add_id=5, label="x", reason=WHY)[0]
    assert decide(shown(ex))[0] and store.load(ex["id"])["sections"][0]["work_ids"] == [3, 5, 1]


@pytest.mark.parametrize("gone, page", [(2, ("face_to_face", [1, 3])), (3, ("journey", [1, 2]))])
def test_approved_removal_repairs_the_page(ex, gone, page):
    _, said = change("remove_work", ex, work_id=gone, reason=WHY)
    assert said["effects"] == {2: ["The sections stay as they are. The work leaves 'Also on the wall', and that part goes with it."],
                               3: ["Section 1 'Two skies' also goes, because it needs 2 works.", "One carousel of the remaining works replaces the page."]}[gone]
    assert decide(shown(ex))[0]
    now = store.load(ex["id"])
    assert gone not in ids(ex) and [(s["kind"], s["work_ids"]) for s in now["sections"]] == [page]


def test_approved_deletion_keeps_a_copy_and_frees_the_title(ex):
    change("delete_exhibition", ex, reason=WHY)
    card = shown(ex)
    ok, done = decide(card)
    assert ok and done["status"] == "deleted" and store.everything() == []
    assert "list_exhibitions" in call("get_exhibition", exhibition_id=ex["id"])[1]
    copy = store.DATA / "previous" / f"{ex['id']}.json"
    kept = store.Exhibition.model_validate_json(copy.read_text())
    assert kept.change is None and kept.revision == 3 and len(kept.works) == 3
    again = call("create_exhibition", **plan())[1]["exhibition_id"]
    assert again != ex["id"] and not decide(card)[0] and len(store.everything()) == 1
    copy.rename(store.folder() / copy.name)  # the user puts the copy back by hand: the old click must not delete it again
    assert "out of date" in decide(card)[1] and store.load(ex["id"])


@pytest.mark.parametrize("tool", STAGE)
def test_rejecting_keeps_everything(ex, tool):
    change(tool, ex, **STAGE[tool])
    ok, done = decide(shown(ex), "reject")
    now = store.load(ex["id"])
    assert ok and done["status"] == "rejected" and now == ex | {"revision": 3}
    assert change(tool, now, **STAGE[tool])[0]  # and it can be proposed again


@pytest.mark.parametrize("tool", STAGE)
@pytest.mark.parametrize("decision", ["approve", "reject"])
def test_only_a_signed_click_decides(ex, monkeypatch, tool, decision):
    change(tool, ex, **STAGE[tool])
    card, before = shown(ex), store.load(ex["id"])
    other = "reject" if decision == "approve" else "approve"
    tries = [
        call("decide_change", exhibition_id=ex["id"], change_id=card["change_id"], decision=decision),  # no proof
        decide(card, decision, key="wrong"), decide(card, decision, key=""),
        decide(card, decision, signature=""), decide(card, decision, signature=None), decide(card, decision, signature="é"),
        decide(card, decision, decision=other), decide(card, decision, fingerprint="0" * 64),
        decide(card, decision, change_id="0" * 32), decide(card, decision, exhibition_id="other-12345678"),
    ]
    monkeypatch.setattr(server, "APPROVAL_KEY", "")
    tries += [decide(card, decision, key=""), decide(card, decision)]
    assert all(not ok and "Only the user can decide" in text for ok, text in tries)
    assert store.load(ex["id"]) == before


def test_a_card_that_is_no_longer_true_is_refused(ex):
    change("swap_work", ex, **STAGE["swap_work"])
    card, saved = shown(ex), store.load(ex["id"])
    for edit in (lambda e: e["change"].update(reason="Another reason"), lambda e: e["change"]["new"].update(label="Another label"),
                 lambda e: e["works"][0].update(label="Another label"), lambda e: e.update(revision=3)):
        altered = json.loads(json.dumps(saved))
        edit(altered)
        store.save(altered)
        ok, text = decide(card)
        assert not ok and "out of date" in text and store.load(ex["id"]) == altered
    store.save(saved)
    assert "out of date" in decide(card | {"change_id": "0" * 32})[1]  # signed, but for another change
    assert decide(card)[0]


def test_double_click_and_opposite_clicks_decide_once(ex, monkeypatch):
    change("remove_work", ex, **STAGE["remove_work"])
    card, real = shown(ex), store.load
    monkeypatch.setattr(store, "load", lambda i: (real(i), threading.Event().wait(0.02))[0])  # widen the gap

    async def go():
        async with Client(server.mcp) as c:
            return await asyncio.gather(*(approval.decide(c, KEY, card, d) for d in ("approve", "approve", "reject", "approve")))
    assert sum(not r.is_error for r in asyncio.run(go())) == 1 and store.load(ex["id"])["revision"] == 3
    assert "out of date" in decide(card)[1]


@pytest.mark.parametrize("spoil", [
    lambda c: c.update(work_id=9), lambda c: c.update(work_id=None), lambda c: c.update(new=None), lambda c: c.update(action="remove"),
    lambda c: c.update(action="burn"), lambda c: c["new"].update(id=1), lambda c: c.update(sections=[]), lambda c: c["sections"][0].update(work_ids=[1, 3]),
    lambda c: c.update(id="x"), lambda c: c.update(reason="{{ x }}"),
    lambda c: c["new"].update(id=3), lambda c: c["sections"][0].update(kind="journey"), lambda c: c["sections"].append({"kind": "spotlight", "heading": "h", "work_ids": [1], "note": ""}),
])
def test_an_impossible_waiting_change_counts_as_damage(ex, spoil):
    change("swap_work", ex, **STAGE["swap_work"])
    saved = json.loads((path := store.folder() / f"{ex['id']}.json").read_text())
    spoil(saved["change"])
    path.write_text(json.dumps(saved))
    assert "damaged" in call("get_exhibition", exhibition_id=ex["id"])[1]


def test_a_removal_cannot_carry_a_hidden_new_page(ex):
    change("remove_work", ex, **STAGE["remove_work"])
    saved = json.loads((path := store.folder() / f"{ex['id']}.json").read_text())
    card = shown(ex)
    saved["change"]["sections"] = [{"kind": "spotlight", "heading": "Surprise", "work_ids": [1], "note": ""}]
    path.write_text(json.dumps(saved))
    assert "damaged" in decide(card)[1] and json.loads(path.read_text()) == saved


@pytest.mark.parametrize("tool", STAGE)
@pytest.mark.parametrize("click", ["approve", "reject"])
def test_putting_the_copy_back_never_revives_a_decision(ex, tool, click):
    change(tool, ex, **STAGE[tool])
    card = shown(ex)
    assert decide(card, click)[0]
    name = f"{ex['id']}.json"
    (store.folder() / name).write_bytes((store.DATA / "previous" / name).read_bytes())
    now = store.load(ex["id"])
    assert now["change"] is None and ids(ex) == [1, 2, 3] and "out of date" in decide(card)[1]


def test_an_old_click_does_not_fit_the_same_proposal_made_again(ex):
    change("swap_work", ex, **STAGE["swap_work"])
    old = shown(ex)
    decide(old, "reject")
    change("swap_work", store.load(ex["id"]), **STAGE["swap_work"])
    assert "out of date" in decide(old)[1] and ids(ex) == [1, 2, 3] and decide(shown(ex))[0]


def test_a_file_busy_for_a_moment_is_tried_again(ex, monkeypatch):
    real, busy = store.os.replace, [1, 1]
    monkeypatch.setattr(store.os, "replace", lambda *a: (_ for _ in ()).throw(PermissionError(13, "in use")) if busy and busy.pop() else real(*a))
    assert change("update_exhibition", ex, mood="ivory")[0] and not busy


@pytest.mark.parametrize("broken", ["write_atomic", "unlink"])
def test_a_deletion_that_fails_is_not_reported_as_done(ex, monkeypatch, broken):
    change("delete_exhibition", ex, reason=WHY)
    card = shown(ex)

    def fail(*a, **k):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(store if broken == "write_atomic" else store.Path, broken, fail)
    ok, text = decide(card)
    assert not ok and "not confirmed" in text and store.load(ex["id"])["change"]


def test_a_failed_save_keeps_the_old_wall_and_the_card(ex, monkeypatch):
    change("swap_work", ex, **STAGE["swap_work"])
    card = shown(ex)
    with monkeypatch.context() as m:
        m.setattr(store, "write_atomic", lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device")))
        assert "not confirmed" in decide(card)[1]
    assert ids(ex) == [1, 2, 3] and decide(card)[0] and ids(ex) == [1, 2, 4]


# ---------- visitors ----------
def test_visitors_are_refused_by_every_changing_tool(ex, monkeypatch):
    change("swap_work", ex, **STAGE["swap_work"])
    card = shown(ex)
    monkeypatch.setattr(server, "SCOPES", {"museum:read"})
    files = {p: p.read_bytes() for p in store.DATA.rglob("*") if p.is_file()}
    now = store.load(ex["id"])

    async def go():
        async with Client(server.mcp) as c:
            return [t.name for t in await c.list_tools() if not t.annotations.read_only_hint]
    writers = asyncio.run(go())
    assert len(writers) == 6
    tries = [change(t, now, **STAGE.get(t, {})) for t in writers] + [decide(card), decide(card, "reject")]
    assert all(not ok and "Permission denied" in text for ok, text in tries)
    assert call("get_exhibition", exhibition_id=ex["id"])[0] and {p: p.read_bytes() for p in store.DATA.rglob("*") if p.is_file()} == files


# ---------- the agent ----------
def test_a_removal_says_which_work_loses_its_section(ex):
    page = [{"kind": "spotlight", "heading": "Star", "work_ids": [2]}, {"kind": "face_to_face", "heading": "Pair", "work_ids": [1, 3]}]
    change("update_exhibition", ex, sections=page)
    _, said = change("remove_work", store.load(ex["id"]), work_id=3, reason=WHY)
    assert said["effects"] == ["Section 2 'Pair' also goes, because it needs 2 works.", "'Work 1' stays on the wall but is in no section."]


def test_the_card_names_every_change_even_between_equal_headings(ex):
    page = [{"kind": "journey", "heading": "Sky", "work_ids": [1, 2, 3], "note": "Old words"}, {"kind": "journey", "heading": "Sky", "work_ids": [1, 2]}]
    change("update_exhibition", ex, sections=page)
    now = store.load(ex["id"])
    assert change("remove_work", now, work_id=3, reason=WHY)[1]["effects"] == ["Section 1 'Sky' keeps its text and its other 2 works."]
    decide(shown(ex), "reject")
    _, said = change("swap_work", store.load(ex["id"]), remove_id=3, add_id=4, label="x", reason=WHY, section_texts=[{"section": 1, "heading": "Sky"}])
    assert said["effects"][1:] == ["Section 1 loses its text: Old words"]


def test_a_removal_waiting_on_two_works_counts_as_damage(ex):
    small = store.load(call("create_exhibition", **plan(title="Pair", works=plan()["works"][:2], sections=[]))[1]["exhibition_id"])
    small["change"] = {"id": "0" * 32, "action": "remove", "work_id": 1, "new": None, "sections": [], "reason": WHY}
    (store.folder() / f"{small['id']}.json").write_text(json.dumps(small))
    assert "damaged" in call("get_exhibition", exhibition_id=small["id"])[1]


def test_a_file_without_the_change_field_still_opens(ex):
    path = store.folder() / f"{ex['id']}.json"
    path.write_text(json.dumps({k: v for k, v in ex.items() if k != "change"}))
    assert store.load(ex["id"]) == ex


def test_a_waiting_change_is_found_behind_newer_exhibitions(ex):
    change("remove_work", ex, **STAGE["remove_work"])
    newer = call("create_exhibition", **plan(title="Newer"))[1]["exhibition_id"]
    store.os.utime(store.folder() / f"{newer}.json", (4e9, 4e9))

    async def go():
        async with Client(server.mcp) as c:
            return [(await agent.newest(c, waiting=w))["id"] for w in (False, True)]
    assert asyncio.run(go()) == [newer, ex["id"]]


def test_hidden_codes_never_reach_the_terminal(capsys):
    agent.say("a\x1b[8mb\x9b2J\r\u202ec\nd é")
    agent.show({"event": "tool", "ok": True, "tool": "x", "args": {"q": "\x9b8m"}, "result": "\x1b[2J"})
    out = capsys.readouterr().out
    assert out.startswith("a[8mb2Jc\nd é\n") and not set(out) & set("\x1b\x9b\r\u202e")


def test_the_agent_can_propose_but_never_decide(tmp_path, ex, monkeypatch):
    sent, real = [], Client.call_tool
    monkeypatch.setattr(Client, "call_tool", lambda self, name, *a, **k: (sent.append(name), real(self, name, *a, **k))[1])
    swap = {"exhibition_id": ex["id"], "base_revision": 1} | STAGE["swap_work"]
    m = Script(says(None, ("get_exhibition", {"exhibition_id": ex["id"]})), says(None, ("swap_work", swap)), says(None, ("decide_change", {"exhibition_id": ex["id"], "change_id": "0" * 32, "decision": "approve"})), says("It is waiting for you."))
    _, log = run(m, tmp_path)
    tools = [e for e in log.events if e["event"] == "tool"]
    assert tools[1]["ok"] and "Only the user can decide" in tools[2]["result"] and ids(ex) == [1, 2, 3]
    assert "decide_change" not in sent + m.tools and "decide_change" not in log.events[0]["tools"]


def test_the_agent_is_told_what_is_on_screen(ex):
    text = agent.on_screen(ex, "you kept painting 3")
    assert ex["id"] in text and "2. 2 Work 2" in text and "revision 1" in text and "you kept painting 3" in text
    change("delete_exhibition", ex, reason=WHY)
    assert "A delete is waiting" in agent.on_screen(store.load(ex["id"])) and "Nothing" in agent.on_screen(None)
    assert "a copy is in" in agent.on_screen(None, "the user approved deleting it, so it is gone; a copy is in data/previous/x.json")  # "bring it back" needs this


@pytest.mark.parametrize("answer, works", [("y", [1, 2, 4]), ("n", [1, 2, 3]), ("", [1, 2, 3])])
def test_the_command_line_card(ex, monkeypatch, capsys, answer, works):
    change("swap_work", ex, **STAGE["swap_work"])
    monkeypatch.setattr("builtins.input", lambda _: answer)

    async def go():
        async with Client(server.mcp) as c:
            await agent.settle(c, KEY, ex["id"])
    asyncio.run(go())
    out = capsys.readouterr().out
    assert ids(ex) == works and "Down: Work 3" in out and "Up:   Work 4" in out and WHY in out
    assert (store.load(ex["id"])["change"] is None) == bool(answer)


def test_approval_works_with_the_real_server(tmp_path, ex):
    """The real process over stdio: the key arrives by environment and the proof in metadata."""
    async def go():
        async with agent.museum(store.DATA, key="real-key") as c:
            args = {"exhibition_id": ex["id"], "base_revision": 1, **STAGE["remove_work"]}
            assert not (await c.call_tool("remove_work", args)).is_error
            card = (await agent.read(c, "get_exhibition", exhibition_id=ex["id"]))["waiting"]
            return [(await approval.decide(c, k, card, "approve")).is_error for k in ("wrong", "real-key")]
    assert asyncio.run(go()) == [True, False] and ids(ex) == [1, 3]
