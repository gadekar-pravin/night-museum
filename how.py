"""The "How it works" page. All of it is Prefab: the diagrams are page parts that follow the page state, so a click moves them without asking the server."""
from __future__ import annotations

from prefab_ui.actions import SetInterval, SetState
from prefab_ui.app import PrefabApp
from prefab_ui.components import H1, H2, H3, Alert, Button, Div, Image, Link, Small, Span, Text
from prefab_ui.components.control_flow import If

import layouts

INTRO = "You name a theme. An AI curator searches a real museum to build an exhibition for you."
STEPS = [  # drawing, what it shows, heading, text, the tools that do it
    ("theme", "A candle, a blank card and a quill", "You name a theme", "One word is enough. You can also ask to change what hangs on the wall.", ""),
    ("search", "A magnifying glass over a drawer of small pictures", "The curator searches", "It reads what the Cleveland Museum of Art says about its open-licence paintings.", "search_art"),
    ("ask", "Three pictures on easels under a lamp", "The curator asks you", "For an open theme, the curator asks you to pick the opening painting. You can let the curator choose.", "ask_user"),
    ("hang", "A framed painting on a wire above a stool with a hammer", "The curator hangs the paintings", "It picks the order and wall colour, writes the labels and saves the exhibition as a file.", "create_exhibition"),
    ("plan", "A floor plan with compasses and a ruler", "The page is designed", "Each exhibition gets its own mix of sections, so two themes create different pages.", "show_exhibition"),
    ("decide", "A large key in front of a painting that is coming off the wall", "You decide what comes down", "Your approval is required to replace or remove a painting or delete an exhibition.", "swap_work, remove_work, delete_exhibition"),
]

MCP = "MCP is an open standard that lets AI apps use tools from separate programs. Here is how it connects the curator to its tools."
HOPS = [  # what happens, what travels, and the parts and lines that light up ("<" means that it travels back)
    ('You type "Longing". The page sends it to the studio (the program that runs the curator).', '"Longing"', "page studio", "page>"),
    ("The studio asks the museum server which tools it offers. The list comes from the server, not the curator's code.", "list_tools()", "studio server", "mcp>"),
    ("Gemini picks a tool. This is native tool calling: the model only says which tool it wants.", 'search_art(query: "letter")', "gemini studio", "native<"),
    ("The studio sends that call to the museum server through MCP.", 'call_tool("search_art", query: "letter")', "studio server", "mcp>"),
    ("The museum server checks the request and asks the Cleveland Museum of Art for matching paintings.", "paintings that match: letter", "server museum", "web>"),
    ("The museum has 28 matches. Gemini gets the first 10 with their descriptions and decides the next step. Steps 3 to 6 repeat until the exhibition is ready.", "10 of 28 paintings, with the museum's texts", "server studio gemini", "mcp< native>"),
    ("The last tool returns a finished Prefab page. The studio puts it on your screen.", "show_exhibition: a whole page", "server studio page", "mcp< page<"),
]
BOTH = "We use both: Gemini picks the tool, and MCP sends the call to a separate server."
COMPARE = [
    ("Where tools live", "Inside the app", "In their own server"),
    ("Who can use them", "This app", "Any app that uses MCP"),
    ("Who enforces rules", "Each app on its own", "The server, for every app"),
    ("To add a tool", "Change the app", "Change the server; the curator's code stays the same"),
    ("Who holds secrets", "One program holds everything", "The server never sees the Gemini key"),
]
MCP_PRICE = "For one small app, native tools alone would be simpler. MCP pays off when tools are shared or need firm rules."

GRADUAL = "This is progressive tool disclosure: the model sees a few tools first and gets more only when needed. We do not do this yet. Today, the curator receives all ten tools at every step, costing about 2,800 tokens each time."
STAGES = [  # measured with Gemini's own count on 26 December 2026
    ("First: look around", "look", {"search_art": 125, "list_exhibitions": 31, "get_exhibition": 82}),
    ("Then: make an exhibition", "make", {"ask_user": 255, "create_exhibition": 555, "show_exhibition": 99}),
    ("Only when needed: edit or remove", "edit", {"update_exhibition": 860, "swap_work": 418, "remove_work": 193, "delete_exhibition": 158}),
]
GRADUAL_GIVES = ["Fewer tokens per step, so runs cost less.", "Fewer wrong choices, because only relevant tools are available.", "Room for many more tools."]
GRADUAL_PRICE = "With ten tools, the gain is small. With dozens, it matters. Our own approval step uses the same idea: the curator never sees the tool that carries out your decision."

PREFAB = "Prefab describes web pages in Python. The curator sends a short plan, and a tool turns it into a finished page. Pick a theme to see how the plan changes the page."
PLANS = {  # made-up plans with the real section kinds and wall colours
    "Longing": ("charcoal", [("spotlight", "A letter"), ("face_to_face", "Two who wait"), ("journey", "Into the night")]),
    "Monsoon": ("ember", [("journey", "Before the rain"), ("colour_story", "The colours of a storm"), ("timeline", "Four centuries of rain")]),
    "Winter": ("ivory", [("face_to_face", "Snow and ink"), ("timeline", "Winters past"), ("spotlight", "One white field")]),
}
PREFAB_NOTE = "The examples in this demo are fictional, but the section types are real."
PREFAB_GIVES = ["A tool can return a full page, not just text.", "Every exhibition gets its own page.", "The page is interactive: your picks and approvals go to the curator and server.", "Tools and pages use one language: Python."]
OWN = "The 3D room and close-up view use our own code, shown inside the Prefab page."

MUSEUM = "The painting, title, date, size and description."
CURATOR = "The choice, order and label. AI wrote these, so they can contain mistakes."
SAFETY = [
    ("lock", "A brass padlock with its key", "Your approval is the key", "The server removes a painting only with your approval."),
    ("eye", "Opera glasses", "Visitors can only look", "In visitor mode, the server refuses every change."),
    ("sign", "A signpost lit by a lantern", "Errors show the way", "When a tool fails, its message tells the curator what to do next."),
]
TOOLS = {
    "search_art": "Searches the museum's paintings by theme.",
    "ask_user": "Shows paintings and waits for your choice.",
    "list_exhibitions": "Lists saved exhibitions.",
    "get_exhibition": "Reads one saved exhibition.",
    "create_exhibition": "Saves a new exhibition.",
    "update_exhibition": "Changes the title, colour, labels, order or page design, or adds works.",
    "show_exhibition": "Puts an exhibition on the page.",
    "swap_work": "Proposes replacing a painting.",
    "remove_work": "Proposes taking a painting down.",
    "delete_exhibition": "Proposes deleting an exhibition.",
    "decide_change": "Applies your decision. Only you can make it, never the curator.",
}
DRAWINGS = "The drawings on this page were made with Gemini Nano Banana. The painting is real."


NEXT = f"step % {len(HOPS)} + 1"


def part(heading: str, intro: str = "", css: str = "") -> Div:
    box = Div(css_class=f"nm-how-part {css}")
    with box:
        H2(heading)
        if intro:
            Text(intro, css_class="nm-how-lead")
    return box


def lit(names: list[str], name: str) -> str:
    """The steps in which this part of the diagram lights up, as a condition on the page state."""
    return " || ".join(f"step == {n}" for n, used in enumerate(names, 1) if name in used.split()) or "false"


def node(key: str, name: str, line: str) -> None:
    with Div(css_class=f"nm-node nm-at-{key} {{{{ {lit([h[2] for h in HOPS], key)} ? 'nm-on' : '' }}}}"):
        H3(name)
        Small(line)


def line(key: str, name: str) -> None:
    ways = [h[3] for h in HOPS]
    with Div(css_class=f"nm-wire nm-at-{key} {{{{ {lit(ways, key + '>')} ? 'nm-on nm-out' : {lit(ways, key + '<')} ? 'nm-on nm-back-way' : '' }}}}"):
        Small(name)
        Div(css_class="nm-spark")


def request() -> None:
    """One request, step by step. It moves only after a click on Play, and Pause stops it."""
    with Div(css_class="nm-map {{ playing ? 'nm-moving' : '' }}"):
        node("page", "This page", "Prefab")
        line("page", "your request")
        node("studio", "The studio", "runs the curator")
        line("native", "native tool calling")
        node("gemini", "Gemini", "decides")
        line("mcp", "MCP")
        node("server", "Museum server", "our MCP server: tools, rules, files")
        line("web", "internet")
        node("museum", "Cleveland Museum of Art", "paintings and texts")
    with Alert(css_class="nm-told"):  # an alert, so that a screen reader reads each new step
        for n, (text, sent, _, _) in enumerate(HOPS, 1):
            with If(f"step == {n}"):
                Text(sent, css_class="nm-call")
                Text(f"{n}. {text}")
    with Div(css_class="nm-play"):
        Button("{{ playing ? 'Pause' : 'Play' }}", on_click=[SetState("beat", 0), SetState("step", f"{{{{ playing ? step : {NEXT} }}}}"), SetState("playing", "{{ !playing }}")])
        for n in range(1, len(HOPS) + 1):
            Button(str(n), variant="outline", css_class=f"nm-dotted {{{{ step == {n} ? 'nm-here' : '' }}}}", aria_label=f"Step {n}{{{{ step == {n} ? ', shown now' : '' }}}}", on_click=[SetState("playing", False), SetState("step", n)])
        Button("Next step", variant="outline", on_click=[SetState("playing", False), SetState("step", f"{{{{ {NEXT} }}}}")])


def compare() -> None:
    with Div(css_class="nm-versus"):
        with Div(css_class="nm-shape"):
            H3("Native only")
            with Div(css_class="nm-one"):
                Span("App")
                with Div(css_class="nm-pegs"):
                    for _ in range(4):
                        Div(css_class="nm-peg")
        with Div(css_class="nm-shape"):
            H3("With MCP")
            with Div(css_class="nm-many"):
                with Div(css_class="nm-apps"):
                    Span("Our app")
                    Span("Another app")
                with Div(css_class="nm-one"):
                    Span("Museum server")
                    with Div(css_class="nm-pegs"):
                        for _ in range(4):
                            Div(css_class="nm-peg")
    with Div(css_class="nm-table"):
        with Div(css_class="nm-table-head"):
            Text("")
            Text("Native only")
            Text("With MCP")
        for what, native, mcp in COMPARE:
            with Div():
                Text(what, css_class="nm-what")
                Text(native)
                Text(mcp, css_class="nm-gain")


def gradual() -> None:
    def bar(stages: list, faint: bool = False) -> None:
        with Div(css_class="nm-bar"):
            for _, key, tools in stages:
                for name, tokens in tools.items():
                    Div(css_class=f"nm-slab nm-{key}", style={"flex": f"{tokens} 0 0"})
            if rest := sum(sum(t.values()) for _, _, t in STAGES) - sum(sum(t.values()) for _, _, t in stages):
                Div(css_class="nm-slab nm-gone", style={"flex": f"{rest} 0 0"})
    with Div(css_class="nm-steps"):
        H3("Today")
        with Div():
            Text("All ten tools at every step")
            bar(STAGES)
            Small("about 2,800 tokens")
        H3("Step by step")
        for name, key, tools in STAGES:
            with Div():
                Text(name)
                bar([(name, key, tools)])
                Small(f"about {round(sum(tools.values()), -1):,} tokens: {', '.join(tools)}")


def gives(texts: list[str]) -> None:
    with Div(css_class="nm-gives"):
        for text in texts:
            Text(text)


def section(kind: str, heading: str) -> None:
    """A small sketch of one section kind."""
    shapes = {"spotlight": ["wide"], "face_to_face": ["pic", "pic"], "journey": ["tall", "pic", "tall", "pic"], "timeline": ["dot"] * 5, "colour_story": ["band"] * 6}[kind]
    with Div(css_class=f"nm-mini nm-mini-{kind}"):
        Small(heading)
        with Div():
            for shape in shapes:
                Div(css_class=f"nm-bit nm-bit-{shape}")


def demo() -> None:
    with Div(css_class="nm-pick-theme"):
        for theme in PLANS:
            Button(theme, variant="outline", css_class=f"{{{{ theme == '{theme}' ? 'nm-here' : '' }}}}", aria_label=f"{theme}{{{{ theme == '{theme}' ? ', shown now' : '' }}}}", on_click=SetState("theme", theme))
    for theme, (mood, sections) in PLANS.items():
        with If(f"theme == '{theme}'"):
            with Div(css_class="nm-demo"):
                with Div(css_class="nm-plan"):
                    H3("The curator's plan")
                    Text(f'title: "{theme}"', css_class="nm-call")
                    Text(f"mood: {mood}", css_class="nm-call")
                    for kind, heading in sections:
                        Text(f'{kind}: "{heading}"', css_class="nm-call")
                Div(css_class="nm-becomes")
                with Div(css_class=f"nm-exhibition nm-{mood} nm-sheet"):
                    H3(theme)
                    for kind, heading in sections:
                        section(kind, heading)


def real() -> None:
    with Div(css_class="nm-real"):
        with Div(css_class="nm-frame", style={"--shape": "0.8096"}):
            Image(src="/pictures/sweet-melancholy.jpg", alt="Sweet Melancholy", css_class="nm-picture")
        with Div(css_class="nm-placard"):
            H3("Sweet Melancholy", css_class="nm-name nm-fact")
            Text("1756, France", css_class="nm-facts nm-fact")
            Text("68 cm high, 55 cm wide", css_class="nm-facts nm-fact")
            Text("With her head resting on her hand, a wistful figure contemplates a letter with longing and sadness in an interior combining classical precision with delicate eighteenth-century grace.", css_class="nm-label nm-made")
        with Div(css_class="nm-key"):
            with Div(css_class="nm-fact"):
                H3("From the museum")
                Text(MUSEUM)
            with Div(css_class="nm-made"):
                H3("From the curator")
                Text(CURATOR)


def build() -> PrefabApp:
    # half-second beats, counted from the click on Play: every step stays for four seconds
    walk = SetInterval(500, while_="{{ true }}", on_tick=[SetState("step", f"{{{{ playing && beat == 7 ? {NEXT} : step }}}}"), SetState("beat", "{{ playing && beat < 7 ? beat + 1 : 0 }}")])
    with PrefabApp(title="How the Night Museum works", mode="dark", state={"step": 1, "beat": 0, "playing": False, "theme": "Longing"}, css=[layouts.CSS], on_mount=walk) as app:
        with Div(css_class="nm-studio nm-how"):
            with Div(css_class="nm-strip"):
                Span("Night Museum", css_class="nm-brand")
                Link("Back to the museum", href="/", target="_self")
            with Div(css_class="nm-how-top"):
                Image(src="/pictures/hall.jpg", alt="", css_class="nm-how-hall")
                with Div():
                    H1("How the Night Museum works")
                    Text(INTRO, css_class="nm-how-intro")
            with part("From a theme to an exhibition"):
                with Div(css_class="nm-hung"):
                    for n, (drawing, shows, name, text, tools) in enumerate(STEPS, 1):
                        with Div(css_class="nm-card"):
                            Span(str(n), css_class="nm-nail")
                            Image(src=f"/pictures/{drawing}.jpg", alt=shows, css_class="nm-drawing")
                            H3(name)
                            Text(text)
                            if tools:
                                Text(tools, css_class="nm-call")
            with part("Follow one request", MCP):
                request()
            with part("What MCP adds to native tool calling", BOTH):
                compare()
                Text(MCP_PRICE, css_class="nm-aside")
            with part("Showing tools step by step", GRADUAL):
                gradual()
                gives(GRADUAL_GIVES)
                Text(GRADUAL_PRICE, css_class="nm-aside")
            with part("The curator designs the page with Prefab", PREFAB):
                demo()
                Text(PREFAB_NOTE, css_class="nm-aside")
                H3("What Prefab gives us", css_class="nm-sub")
                gives(PREFAB_GIVES)
                Text(OWN, css_class="nm-aside")
            with part("What is real, and what is AI"):
                real()
            with part("What keeps it safe"):
                with Div(css_class="nm-safe"):
                    for drawing, shows, name, text in SAFETY:
                        with Div():
                            Image(src=f"/pictures/{drawing}.jpg", alt=shows, css_class="nm-thing")
                            H3(name)
                            Text(text)
            with part("The tools", css="nm-how-last"):
                with Div(css_class="nm-tools"):
                    for name, text in TOOLS.items():
                        with Div():
                            Span(name, css_class="nm-call")
                            Text(text)
                Text(DRAWINGS, css_class="nm-aside")
                Link("Back to the museum", href="/", target="_self", css_class="nm-back")
    return app
