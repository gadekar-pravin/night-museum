"""The exhibition page, built from Prefab parts to the curator's plan.

Prefab runs anything between double braces when it is written into a component. So no title, label or other
outside text is ever put into the tree: the tree only points at page state, which Prefab shows as plain text.
"""
from __future__ import annotations

from pathlib import Path

from prefab_ui.actions import Fetch, SetState
from prefab_ui.app import PrefabApp
from prefab_ui.components import (H1, H2, H3, Accordion, AccordionItem, Button, Carousel, Column, Div, HoverCard, Image, Metric, Small, Span, Svg, Text)
from prefab_ui.components.charts import AreaChart, ChartSeries

CSS = (Path(__file__).parent / "page.css").read_text("utf-8")
WIDE = 2.2  # wider than this, a picture gets the full width and its label goes below


# ---------- what the page state holds ----------
def length(metres: float) -> str:
    return f"{metres:.2f} m" if metres >= 1 else f"{metres * 100:.0f} cm" if metres >= 0.1 else f"{metres * 100:.1f} cm"


def facts(w: dict) -> dict:
    """One work as the page shows it. Everything here is plain text."""
    known = w["width_m"] and w["height_m"]
    return {"id": w["id"], "image": f"/img/{w['id']}.jpg", "title": w["title"], "line": f"{w['date']}, {w['culture']}", "label": w["label"],
            "about": w["about"] or "The museum has not published a description of this work.",
            "aspect": w["aspect"], "size": f"{length(w['height_m'])} high, {length(w['width_m'])} wide" if known else "Size unknown",
            "high": length(w["height_m"]) if known else "Unknown", "wide": length(w["width_m"]) if known else "Unknown", "date": w["date"]}


def lightness(palette: list[str]) -> int:
    """Average perceived lightness of a picture's main colours: 0 is black, 100 is white."""
    def one(colour: str) -> float:
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return 116 * y ** (1 / 3) - 16 if y > 0.008856 else 903.3 * y

    return round(sum(map(one, palette)) / len(palette))


QUESTIONS = {"swap": ("Swap this painting?", "Hang replacement"), "remove": ("Take this painting down?", "Take it down"), "delete": ("Delete this exhibition?", "Delete exhibition")}


def page_state(ex: dict, card: dict | None) -> dict:
    """Everything the page shows. The approval card and its fingerprint travel together, so a click signs what was seen."""
    works = {w["id"]: w for w in ex["works"]}
    show = {"id": ex["id"], "title": ex["title"], "revision": ex["revision"], "mood": ex["mood"], "count": f"{len(works)} paintings", "card": None,
            "works": {f"w{i}": facts(w) for i, w in works.items()},
            "wall": [{k: facts(w)[k] for k in ("id", "title", "line", "size", "image")} | {k: w[k] for k in ("aspect", "width_m", "height_m")} for w in ex["works"]],
            "sections": {f"s{n}": {"heading": s["heading"], "note": s["note"], "light": [{"work": str(k), "light": lightness(works[i]["palette"])} for k, i in enumerate(s["work_ids"], 1) if works[i]["palette"]]}
                         for n, s in enumerate(ex["sections"])}}
    if c := ex["change"]:
        question, yes = QUESTIONS[c["action"]]
        show["card"] = {**{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")}, "action": c["action"], "question": question, "yes": yes, "reason": c["reason"],
                        "effects": [{"text": t} for t in card["effects"]], "down": facts(works[c["work_id"]]) if c["work_id"] else None, "up": facts(c["new"]) if c["new"] else None}
    return show


# ---------- small parts ----------
def at(i: int, field: str) -> str:
    return f"{{{{ show.works.w{i}.{field} }}}}"


def picture(i: int, works: dict, css: str = "") -> None:
    """The frame has the painting's own shape before the picture arrives, so nothing jumps and nothing is cropped. A click on a large one opens it up close."""
    with Div(css_class=f"nm-frame {css}", style={"--shape": f"{works[i]['aspect']:.4f}"}):
        Image(src=at(i, "image"), alt=at(i, "title"), css_class="nm-picture")
        if not css:
            Button("", variant="ghost", css_class=f"nm-closer nm-closer-{i}", aria_label=f"Look closer at {at(i, 'title')}", on_click=[SetState("zoom", str(i)), SetState("told", "{{ now.answer }}")])


def placard(i: int, place: str = "") -> None:
    """A wall label. It keeps the curator's words apart from the museum's facts."""
    with Div(css_class="nm-placard"):
        if place:
            Small(place, css_class="nm-place")
        H3(at(i, "title"), css_class="nm-name")
        Text(at(i, "line"), css_class="nm-facts")
        Text(at(i, "size"), css_class="nm-facts")
        Text(at(i, "label"), css_class="nm-label")
        Small("AI-written label", css_class="nm-ai")
        with Accordion():
            with AccordionItem("What the museum says"):
                Text(at(i, "about"), css_class="nm-about")


def shape(w: dict) -> str:
    return "nm-wide" if w["aspect"] > WIDE else "nm-tall" if w["aspect"] < 1 / WIDE else ""


# ---------- the five section kinds ----------
def journey(ids: list[int], works: dict, n: int) -> None:
    with Carousel(visible=1, gap=24, loop=False, show_dots=True, controls_position="gutter"):
        for k, i in enumerate(ids, 1):
            with Div(css_class=f"nm-slide {shape(works[i])}"):
                picture(i, works)
                placard(i, f"{k} of {len(ids)}")


def face_to_face(ids: list[int], works: dict, n: int) -> None:
    with Div(css_class="nm-pair"):
        for i in ids:
            with Div(css_class="nm-side"):
                picture(i, works)
                placard(i)


def spread(along: list[float], gap: float = 0.09) -> list[float]:
    """Push dots apart that would cover each other. The order stays, and both ends stay on the line."""
    out = []
    for x in along:
        out.append(max(x, out[-1] + gap) if out else x)
    end = 1.0
    for k in reversed(range(len(out))):
        out[k] = end = min(out[k], end)
        end -= gap
    return out


def timeline(ids: list[int], works: dict, n: int) -> None:
    dated = sorted((i for i in ids if works[i]["year"] is not None), key=lambda i: works[i]["year"])
    undated = [i for i in ids if works[i]["year"] is None]
    if dated:
        first, last = works[dated[0]]["year"], works[dated[-1]]["year"]
        with Div(css_class="nm-line"):
            places = spread([(works[i]["year"] - first) / (last - first) if last > first else 0.5 for i in dated])
            for k, (i, along) in enumerate(zip(dated, places), 1):
                with Div(css_class="nm-stop", style={"left": f"{along * 100:.1f}%"}):
                    with HoverCard(open_delay=0, side="top"):
                        Button(str(k), css_class="nm-dot", variant="ghost", aria_label=f"{k}. {at(i, 'title')}, {at(i, 'date')}")  # a button, so the keyboard can open the card
                        with Column(gap=2):
                            picture(i, works, "nm-peek")
                            Text(at(i, "title"))
                            Small(at(i, "date"))
        with Div(css_class="nm-ends"):
            Span(at(dated[0], "date"))
            if last > first:
                Span(at(dated[-1], "date"))
    for group, name in ((dated, ""), (undated, "Undated")):
        if group:
            if name and dated:
                H3(name, css_class="nm-group")
            with Div(css_class="nm-shelf"):
                for i in group:
                    with Div(css_class="nm-side"):
                        Span(at(i, "date"), css_class="nm-year")
                        picture(i, works)
                        placard(i)


def colour_story(ids: list[int], works: dict, n: int) -> None:
    with Div(css_class="nm-cloth"):
        for i in ids:
            colours = works[i]["palette"]  # checked on load: only #rrggbb gets this far
            bars = "".join(f'<rect x="0" y="{k}" width="1" height="1.02" fill="{c}"/>' for k, c in enumerate(colours))
            with Div(css_class="nm-band"):
                Svg(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 {len(colours) or 1}" preserveAspectRatio="none" width="100%" height="100%">{bars}</svg>', width="100%", height="240px")
                picture(i, works, "nm-thumb")
                Text(at(i, "title"), css_class="nm-caption")
                Text(at(i, "label"), css_class="nm-caption nm-quiet")
                Small("AI-written label", css_class="nm-ai")
    if sum(bool(works[i]["palette"]) for i in ids) >= 3:
        Text("How light each painting is, in the order above. 0 is black and 100 is white, averaged over its five main colours.", css_class="nm-note")
        AreaChart(data=f"{{{{ show.sections.s{n}.light }}}}", series=[ChartSeries(data_key="light", label="Lightness", color="var(--accent-light)")], x_axis="work", height=180, show_legend=False)


def spotlight(ids: list[int], works: dict, n: int) -> None:
    [i] = ids
    with Div(css_class=f"nm-spot {shape(works[i])}"):
        picture(i, works)
        with Column(gap=5):
            with Div(css_class="nm-measures"):
                Metric(label="Height", value=at(i, "high"))
                Metric(label="Width", value=at(i, "wide"))
            placard(i)


BUILD = {"journey": journey, "face_to_face": face_to_face, "timeline": timeline, "colour_story": colour_story, "spotlight": spotlight}


# ---------- talking to the studio ----------
def take() -> list:
    """Put a server answer into the page state. An answer that is older than what is shown changes nothing."""
    newer = "$result.now.seq > now.seq"
    return [SetState("show", f"{{{{ $result.fresh && {newer} ? $result.show : show }}}}"), SetState("stage", f"{{{{ $result.fresh && {newer} ? $result.stage : stage }}}}"),
            SetState("choice", f"{{{{ {newer} ? $result.choice : choice }}}}"), SetState("question", f"{{{{ {newer} ? $result.question : question }}}}"),
            SetState("now", f"{{{{ {newer} ? $result.now : now }}}}"), SetState("lost", False)]


def send(path: str, then: list | None = None, **body) -> list:
    return [SetState("busy", True), Fetch.post(path, headers={"X-Page-Token": "{{ page_token }}"}, body=body, on_success=[*take(), *(then or []), SetState("busy", False), SetState("stale", False), SetState("read", "")],
                                               on_error=[SetState("busy", False), SetState("stale", True)])]


# ---------- a question from the curator ----------
def option(w: dict, effect: str) -> dict:
    """One painting to pick from. The facts are the museum's; only the effect is the curator's."""
    return {"id": w["id"], "title": w["title"], "line": f"{w['date']}, {w['culture']}", "effect": effect, "image": f"/found/{w['id']}.jpg", "aspect": w["aspect"] or 1.0}


def question(choice: dict) -> PrefabApp:
    """The curator's question, with the paintings to pick from. Like the exhibition page, it is made here and shown by the studio."""
    with PrefabApp(title="Night Museum", mode="dark", state={"choice": choice}, css=[CSS]) as app:
        with Div(css_class="nm-question"):
            H2("{{ choice.question }}")
            with Div(css_class=f"nm-options nm-of-{len(choice['options'])}"):
                for n, o in enumerate(choice["options"]):
                    part = lambda field: f"{{{{ choice.options.{n}.{field} }}}}"
                    with Div(css_class="nm-option", style={"--shape": f"{min(max(o['aspect'], 0.25), 2.4):.4f}"}):
                        with Div(css_class="nm-frame"):
                            Image(src=part("image"), alt=part("title"), css_class="nm-picture")
                        with Div(css_class="nm-placard"):
                            H3(part("title"), css_class="nm-name")
                            Text(part("line"), css_class="nm-facts")
                            Text(part("effect"), css_class="nm-label")
                            Button("Pick this one", css_class="nm-pick", disabled="{{ busy }}", aria_label=f"Pick {part('title')}", on_click=send("/ui/choose", choice_id="{{ choice.id }}", pick=part("id")))
            with Div(css_class="nm-leave"):
                Button("Let the curator choose", variant="outline", disabled="{{ busy }}", on_click=send("/ui/choose", choice_id="{{ choice.id }}", pick=0))
                Text("If you do not pick, the curator will choose in {{ choice.left }} seconds.", css_class="nm-dim")
    return app


# ---------- the whole page ----------
NAMES = {"journey": "a journey", "face_to_face": "a face-to-face", "timeline": "a timeline", "colour_story": "a colour story", "spotlight": "a spotlight"}


def design(sections: list[dict]) -> str:
    """The plan that the curator made for this page, in words."""
    *most, last = dict.fromkeys(NAMES[s["kind"]] for s in sections)
    return f"The curator designed this page for these paintings: {', '.join(most) + ' and ' if most else ''}{last}."


def build(ex: dict, card: dict | None = None) -> PrefabApp:
    works = {w["id"]: w for w in ex["works"]}
    placed = {i for s in ex["sections"] for i in s["work_ids"]}
    also = [i for i in works if i not in placed]
    with PrefabApp(title="Night Museum", mode="dark", state={"show": page_state(ex, card)}, css=[CSS]) as app:
        with Div(css_class=f"nm-exhibition nm-{ex['mood']}"):
            with Div(css_class="nm-title"):
                H1("{{ show.title }}")
                Text("{{ show.count }} from the open collection of the Cleveland Museum of Art. Version {{ show.revision }}.", css_class="nm-facts")
                Text(design(ex["sections"]), css_class="nm-facts")
            for n, s in enumerate(ex["sections"]):
                with Div(css_class=f"nm-section nm-{s['kind']}"):
                    H2(f"{{{{ show.sections.s{n}.heading }}}}")
                    if s["note"]:
                        Text(f"{{{{ show.sections.s{n}.note }}}}", css_class="nm-note")
                    BUILD[s["kind"]](s["work_ids"], works, n)
            if also:
                with Div(css_class="nm-section"):
                    H2("Also on the wall")
                    with Div(css_class="nm-shelf"):
                        for i in also:
                            with Div(css_class="nm-side"):
                                picture(i, works)
                                placard(i)
    return app
