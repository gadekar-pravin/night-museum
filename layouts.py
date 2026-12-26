"""The exhibition page, built from Prefab parts to the curator's plan.

Prefab runs anything between double braces when it is written into a component. So no title, label or other
outside text is ever put into the tree: the tree only points at page state, which Prefab shows as plain text.
"""
from __future__ import annotations

from pathlib import Path

from prefab_ui.actions import Fetch, SetState
from prefab_ui.app import PrefabApp
from prefab_ui.components import (
    H1, H2, H3, Accordion, AccordionItem, Badge, Button, Card, CardContent,
    Carousel, Column, DataTable, DataTableColumn, Dialog, Div,
    Grid, HoverCard, Image, Metric, Progress, Row, Separator, Small, Span,
    Svg, Tab, Tabs, Text,
)
from prefab_ui.components.charts import AreaChart, BarChart, ChartSeries
from prefab_ui.define import Define
from prefab_ui.use import Use

from store import by_date, has_chart

CSS = (Path(__file__).parent / "page.css").read_text("utf-8")
WIDE = 2.2  # wider than this, a picture gets the full width and its label goes below

# Reusable Prefab component templates shared between standalone exhibition pages and the studio shell.
DEFS = [
    Define("nm-ai-badge", children=[Badge("AI-written label", variant="outline", css_class="nm-ai-badge")]),
    Define("nm-prefab-chip", children=[Badge("{{ name }}", variant="secondary", css_class="nm-prefab-chip")]),
]

# Not worth naming in the inspector: plain boxes and text, and the inner parts of a Card, Accordion or Tabs.
PLAIN = {"Div", "Row", "Column", "Text", "H1", "H2", "H3", "Small", "Span", "CardContent", "AccordionItem", "Tab"}


def named(tree) -> list[str]:
    """The Prefab components in a built tree, each once, in page order. A template counts as what it draws."""
    out = []
    if isinstance(tree, dict):
        if "$ref" in tree:
            return named(next(d for d in DEFS if d.name == tree["$ref"]).to_json())
        if isinstance(tree.get("type"), str) and tree["type"][:1].isupper() and tree["type"] not in PLAIN:
            out.append(tree["type"])
    for part in tree.values() if isinstance(tree, dict) else tree if isinstance(tree, list) else []:
        out += named(part)
    return list(dict.fromkeys(out))


def section_components(s: dict, works: dict) -> list[str]:
    """Read from the section itself, so the inspector cannot say anything else than the page does."""
    with Div() as box:
        BUILD[s["kind"]](s["work_ids"], works, 0)
    return named(box.to_json())


# ---------- what the page state holds ----------
def length(metres: float) -> str:
    return f"{metres:.2f} m" if metres >= 1 else f"{metres * 100:.0f} cm" if metres >= 0.1 else f"{metres * 100:.1f} cm"


def cm(metres: float) -> float:
    """For the chart, as exact as the label beside the painting: a side of 0.5 cm is not 0."""
    return round(metres * 100) if metres >= 0.1 else round(metres * 100, 1)


def facts(w: dict) -> dict:
    """One work as the page shows it. Everything here is plain text."""
    known = w["width_m"] and w["height_m"]
    return {
        "id": w["id"], "id_str": str(w["id"]), "image": f"/img/{w['id']}.jpg", "title": w["title"],
        "line": f"{w['date']}, {w['culture']}", "culture": w["culture"], "label": w["label"],
        "about": w["about"] or "The museum has not published a description of this work.",
        "aspect": w["aspect"], "size": f"{length(w['height_m'])} high, {length(w['width_m'])} wide" if known else "Size unknown",
        "high": length(w["height_m"]) if known else "Unknown", "wide": length(w["width_m"]) if known else "Unknown",
        "date": w["date"],
    }


def lightness(palette: list[str]) -> int:
    """Average perceived lightness of a picture's main colours: 0 is black, 100 is white."""
    def one(colour: str) -> float:
        parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts)
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        return 116 * y ** (1 / 3) - 16 if y > 0.008856 else 903.3 * y

    return round(sum(map(one, palette)) / len(palette))


def section_state(s: dict, works: dict) -> dict:
    """Per-section state including chart data, size metrics, and sortable catalogue rows."""
    years = sorted({works[i]["year"] for i in s["work_ids"] if works[i]["year"] is not None})
    measured = [works[i] for i in s["work_ids"] if works[i]["width_m"] and works[i]["height_m"]]
    return {
        "heading": s["heading"],
        "note": s["note"],
        "light": [{"work": str(k), "light": lightness(works[i]["palette"])} for k, i in enumerate(s["work_ids"], 1) if works[i]["palette"]],
        "sizes": [{"work": str(k), "height": cm(works[i]["height_m"]), "width": cm(works[i]["width_m"])}
                  for k, i in enumerate(s["work_ids"], 1) if works[i]["width_m"] and works[i]["height_m"]],
        "tallest": length(max(w["height_m"] for w in measured)) if measured else "Unknown",
        "widest": length(max(w["width_m"] for w in measured)) if measured else "Unknown",
        "measured": f"{len(measured)} of {len(s['work_ids'])}",
        "rows": [{"id_str": str(i), "title": works[i]["title"], "date": works[i]["date"], "culture": works[i]["culture"], "size": facts(works[i])["size"]}
                 | ({"age": years.index(works[i]["year"]) + 1} if works[i]["year"] is not None else {})  # dates are words ("c. 1700"), so the table sorts this number; without a year it stays empty and last
                 for i in s["work_ids"]],
    }


def prefab_components(ex: dict) -> list[str]:
    """Everything on this exhibition's page: its sections, the works in no section, and the inspector itself."""
    works = {w["id"]: w for w in ex["works"]}
    placed = {i for s in ex["sections"] for i in s["work_ids"]}
    with Div() as rest:
        for i in works.keys() - placed:
            picture(i, works, "also")
            placard(i)
        prefab_inspector([""])
    return list(dict.fromkeys([name for s in ex["sections"] for name in section_components(s, works)] + named(rest.to_json()) + ["Define/Use"]))


QUESTIONS = {"swap": ("Swap this painting?", "Hang replacement"), "remove": ("Take this painting down?", "Take it down"), "delete": ("Delete this exhibition?", "Delete exhibition")}


def page_state(ex: dict, card: dict | None) -> dict:
    """Everything the page shows. The approval card and its fingerprint travel together, so a click signs what was seen."""
    works = {w["id"]: w for w in ex["works"]}
    parts = prefab_components(ex)
    show = {
        "id": ex["id"], "title": ex["title"], "revision": ex["revision"], "mood": ex["mood"],
        "count": f"{len(works)} paintings", "card": None,
        "works": {f"w{i}": facts(w) for i, w in works.items()},
        "wall": [{k: facts(w)[k] for k in ("id", "title", "line", "size", "image")} | {k: w[k] for k in ("aspect", "width_m", "height_m")} for w in ex["works"]],
        "sections": {f"s{n}": section_state(s, works) for n, s in enumerate(ex["sections"])},
        "prefab": {
            "components": parts,
            "summary": {"sections": str(len(ex["sections"])), "works": str(len(works)), "parts": str(len(parts))},
            "plan": [{"section": str(n + 1), "kind": s["kind"].replace("_", " "), "heading": s["heading"], "works": str(len(s["work_ids"])),
                      "components": ", ".join(section_components(s, works))} for n, s in enumerate(ex["sections"])],
        },
    }
    if c := ex["change"]:
        question, yes = QUESTIONS[c["action"]]
        show["card"] = {**{k: card[k] for k in ("exhibition_id", "change_id", "fingerprint")}, "action": c["action"], "question": question, "yes": yes, "reason": c["reason"],
                        "effects": [{"text": t} for t in card["effects"]], "down": facts(works[c["work_id"]]) if c["work_id"] else None, "up": facts(c["new"]) if c["new"] else None}
    return show


# ---------- small parts ----------
def at(i: int, field: str) -> str:
    return f"{{{{ show.works.w{i}.{field} }}}}"


def closer(i: int | str, place: str) -> list:
    """`place` is the section it was opened from. The same painting may hang in two, and the keyboard goes back to the right one."""
    return [SetState("zoom_from", place), SetState("zoom", str(i)), SetState("told", "{{ now.answer }}")]


def picture(i: int, works: dict, place: int | str, css: str = "") -> None:
    """The frame has the painting's own shape before the picture arrives, so nothing jumps and nothing is cropped. A click on a large one opens it up close."""
    with Div(css_class=f"nm-frame {css}", style={"--shape": f"{works[i]['aspect']:.4f}"}):
        Image(src=at(i, "image"), alt=at(i, "title"), css_class="nm-picture")
        if not css:
            Button("", variant="ghost", css_class=f"nm-closer nm-from-{place} nm-closer-{i}", aria_label=f"Look closer at {at(i, 'title')}", on_click=closer(i, str(place)))


def placard(i: int, place: str = "") -> None:
    """A wall label. It keeps the curator's words apart from the museum's facts."""
    with Div(css_class="nm-placard"):
        if place:
            Small(place, css_class="nm-place")
        H3(at(i, "title"), css_class="nm-name")
        Text(at(i, "line"), css_class="nm-facts")
        Text(at(i, "size"), css_class="nm-facts")
        Separator(css_class="nm-placard-rule")
        Text(at(i, "label"), css_class="nm-label")
        Use("nm-ai-badge")
        with Accordion():
            with AccordionItem("What the museum says"):
                Text(at(i, "about"), css_class="nm-about")


def shape(w: dict) -> str:
    return "nm-wide" if w["aspect"] > WIDE else "nm-tall" if w["aspect"] < 1 / WIDE else ""


# ---------- the seven section kinds ----------
def journey(ids: list[int], works: dict, n: int) -> None:
    with Carousel(visible=1, gap=24, loop=False, show_dots=True, controls_position="gutter"):
        for k, i in enumerate(ids, 1):
            with Div(css_class=f"nm-slide {shape(works[i])}"):
                picture(i, works, n)
                placard(i, f"{k} of {len(ids)}")


def face_to_face(ids: list[int], works: dict, n: int) -> None:
    with Grid(columns=2, gap=6, css_class="nm-pair"):
        for i in ids:
            with Card(css_class="nm-side nm-work-card"):
                picture(i, works, n)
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
    dated = [i for i in by_date(ids, works) if works[i]["year"] is not None]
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
                            picture(i, works, n, "nm-peek")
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
                        picture(i, works, n)
                        placard(i)


def colour_story(ids: list[int], works: dict, n: int) -> None:
    with Div(css_class="nm-cloth"):
        for i in ids:
            colours = works[i]["palette"]  # checked on load: only #rrggbb gets this far
            bars = "".join(f'<rect x="0" y="{k}" width="1" height="1.02" fill="{c}"/>' for k, c in enumerate(colours))
            with Div(css_class="nm-band"):
                Svg(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 {len(colours) or 1}" preserveAspectRatio="none" width="100%" height="100%">{bars}</svg>', width="100%", height="240px")
                picture(i, works, n, "nm-thumb")
                Text(at(i, "title"), css_class="nm-caption")
                Text(at(i, "label"), css_class="nm-caption nm-quiet")
                Use("nm-ai-badge")
    if has_chart({"kind": "colour_story", "work_ids": ids}, works):
        Text("How light each painting is, in the order above. 0 is black and 100 is white, averaged over its five main colours.", css_class="nm-note")
        AreaChart(data=f"{{{{ show.sections.s{n}.light }}}}", series=[ChartSeries(data_key="light", label="Lightness", color="var(--accent-light)")], x_axis="work", height=180, show_legend=False)


def spotlight(ids: list[int], works: dict, n: int) -> None:
    [i] = ids
    with Div(css_class=f"nm-spot {shape(works[i])}"):
        picture(i, works, n)
        with Column(gap=5):
            with Card(css_class="nm-metric-card"):
                with CardContent():
                    with Div(css_class="nm-measures"):
                        Metric(label="Height", value=at(i, "high"))
                        Metric(label="Width", value=at(i, "wide"))
            placard(i)


def scale_story(ids: list[int], works: dict, n: int) -> None:
    """Compare physical dimensions of the paintings with Prefab Metrics and a BarChart."""
    with Grid(columns=3, gap=4, css_class="nm-scale-metrics"):
        with Card(css_class="nm-metric-card"):
            with CardContent():
                Metric(label="Tallest work", value=f"{{{{ show.sections.s{n}.tallest }}}}")
        with Card(css_class="nm-metric-card"):
            with CardContent():
                Metric(label="Widest work", value=f"{{{{ show.sections.s{n}.widest }}}}")
        with Card(css_class="nm-metric-card"):
            with CardContent():
                Metric(label="Measured", value=f"{{{{ show.sections.s{n}.measured }}}}")
    if has_chart({"kind": "scale_story", "work_ids": ids}, works):
        Text("Physical dimensions in centimetres, in gallery order.", css_class="nm-note nm-chart-caption")
        BarChart(
            data=f"{{{{ show.sections.s{n}.sizes }}}}",
            series=[
                ChartSeries(data_key="height", label="Height (cm)", color="var(--accent-light)"),
                ChartSeries(data_key="width", label="Width (cm)", color="var(--soft)"),
            ],
            x_axis="work",
            height=220,
            bar_radius=3,
            show_legend=True,
            css_class="nm-scale-chart",
        )
    else:
        Text("Reliable physical measurements are not available for enough works in this group to plot a scale chart.", css_class="nm-note nm-chart-caption")
    with Div(css_class="nm-shelf"):
        for k, i in enumerate(ids, 1):
            with Div(css_class="nm-side"):
                picture(i, works, n)
                placard(i, f"{k} of {len(ids)}")


def catalogue(ids: list[int], works: dict, n: int) -> None:
    """Searchable, sortable Prefab DataTable paired with framed gallery cards via Prefab Tabs."""
    with Tabs(name=f"cat_tab_s{n}", value="table", variant="line", css_class="nm-cat-tabs"):
        with Tab("Catalogue table", value="table"):
            Small("Search, sort, or click any row to see the painting up close. With the keyboard, open it from the framed gallery. In the age order, 1 is the oldest.", css_class="nm-cat-hint")
            DataTable(
                columns=[
                    DataTableColumn(key="title", header="Title", sortable=True),
                    DataTableColumn(key="date", header="Date"),
                    DataTableColumn(key="age", header="Age order", sortable=True),
                    DataTableColumn(key="culture", header="Culture", sortable=True),
                    DataTableColumn(key="size", header="Dimensions"),
                ],
                rows=f"{{{{ show.sections.s{n}.rows }}}}",
                search=True,
                search_placeholder="Filter paintings...",
                on_row_click=closer("{{ $event.id_str }}", f"t{n}"),
                css_class=f"nm-cat-table nm-from-t{n}",
            )
        with Tab("Framed gallery", value="cards"):
            with Div(css_class="nm-shelf"):
                for k, i in enumerate(ids, 1):
                    with Div(css_class="nm-side"):
                        picture(i, works, n)
                        placard(i, f"{k} of {len(ids)}")


BUILD = {
    "journey": journey, "face_to_face": face_to_face, "timeline": timeline,
    "colour_story": colour_story, "spotlight": spotlight,
    "scale_story": scale_story, "catalogue": catalogue,
}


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
    with PrefabApp(title="Night Museum", mode="dark", state={"choice": choice}, defs=DEFS, css=[CSS]) as app:
        with Div(css_class="nm-question"):
            Badge("Curator's question", variant="secondary", css_class="nm-question-badge")
            H2("{{ choice.question }}")
            with Div(css_class=f"nm-options nm-of-{len(choice['options'])}"):
                for n, o in enumerate(choice["options"]):
                    part = lambda field: f"{{{{ choice.options.{n}.{field} }}}}"
                    with Card(css_class="nm-option"):
                        with Div(css_class="nm-frame", style={"--shape": f"{min(max(o['aspect'], 0.25), 2.4):.4f}"}):
                            Image(src=part("image"), alt=part("title"), css_class="nm-picture")
                        with Div(css_class="nm-placard"):
                            H3(part("title"), css_class="nm-name")
                            Text(part("line"), css_class="nm-facts")
                            Text(part("effect"), css_class="nm-label")
                            Button("Pick this one", css_class="nm-pick", disabled="{{ busy }}", aria_label=f"Pick {part('title')}", on_click=send("/ui/choose", choice_id="{{ choice.id }}", pick=part("id")))
            with Div(css_class="nm-leave"):
                Button("Let the curator choose", variant="outline", disabled="{{ busy }}", on_click=send("/ui/choose", choice_id="{{ choice.id }}", pick=0))
                with Column(gap=1, css_class="nm-timer"):
                    Progress(value="{{ choice.left }}", min=0, max=120, variant="info", size="sm", css_class="nm-countdown")
                    Text("If you do not pick, the curator will choose in {{ choice.left }} seconds.", css_class="nm-dim")
    return app


# ---------- the whole page ----------
NAMES = {
    "journey": "a journey", "face_to_face": "a face-to-face", "timeline": "a timeline",
    "colour_story": "a colour story", "spotlight": "a spotlight",
    "scale_story": "a scale story", "catalogue": "a catalogue",
}


def design(sections: list[dict]) -> str:
    """The plan that the curator made for this page, in words."""
    *most, last = dict.fromkeys(NAMES[s["kind"]] for s in sections)
    return f"The curator designed this page for these paintings: {', '.join(most) + ' and ' if most else ''}{last}."


def prefab_inspector(parts: list[str]) -> None:
    """Compact component badges and a Dialog showing the Prefab tree returned by show_exhibition."""
    with Row(gap=2, align="center", css_class="nm-prefab-bar"):
        Small("Prefab UI:", css_class="nm-prefab-label")
        for part in parts:
            Use("nm-prefab-chip", name=part)
        with Dialog(
            title="Prefab UI Inspector",
            description="What the show_exhibition MCP tool composed for this exhibition. Plain boxes and text are left out.",
            css_class="nm-prefab-dialog",
        ):
            Button("Inspect Prefab UI", variant="outline", size="sm", css_class="nm-inspect-btn")
            with Column(gap=4):
                with Grid(columns=3, gap=3, css_class="nm-inspect-metrics"):
                    with Card(css_class="nm-metric-card"):
                        with CardContent():
                            Metric(label="Sections", value="{{ show.prefab.summary.sections }}")
                    with Card(css_class="nm-metric-card"):
                        with CardContent():
                            Metric(label="Paintings", value="{{ show.prefab.summary.works }}")
                    with Card(css_class="nm-metric-card"):
                        with CardContent():
                            Metric(label="Prefab parts", value="{{ show.prefab.summary.parts }}")
                DataTable(
                    columns=[
                        DataTableColumn(key="section", header="#", width="2.5rem"),
                        DataTableColumn(key="kind", header="Section"),
                        DataTableColumn(key="heading", header="Heading"),
                        DataTableColumn(key="works", header="Works", width="4.5rem"),
                        DataTableColumn(key="components", header="Prefab parts"),
                    ],
                    rows="{{ show.prefab.plan }}",
                    css_class="nm-inspect-table",
                )
                Text("Returned as a PrefabApp from show_exhibition and mounted into Slot('stage') without restarting the 3D gallery.", css_class="nm-dim")


def build(ex: dict, card: dict | None = None) -> PrefabApp:
    works = {w["id"]: w for w in ex["works"]}
    placed = {i for s in ex["sections"] for i in s["work_ids"]}
    also = [i for i in works if i not in placed]
    parts = prefab_components(ex)
    with PrefabApp(title="Night Museum", mode="dark", state={"show": page_state(ex, card)}, defs=DEFS, css=[CSS]) as app:
        with Div(css_class=f"nm-exhibition nm-{ex['mood']}"):
            with Div(css_class="nm-title"):
                H1("{{ show.title }}")
                Text("{{ show.count }} from the open collection of the Cleveland Museum of Art. Version {{ show.revision }}.", css_class="nm-facts")
                Text(design(ex["sections"]), css_class="nm-facts")
                prefab_inspector(parts)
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
                                picture(i, works, "also")
                                placard(i)
    return app
