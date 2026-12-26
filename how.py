"""The "How it works" page. All of it is Prefab: the scene and the diagram follow the page state. tour.js only presses the step buttons while the visitor scrolls."""
from __future__ import annotations

from prefab_ui.actions import SetState
from prefab_ui.app import PrefabApp
from prefab_ui.components import H1, H2, H3, Accordion, AccordionItem, Alert, Button, Div, Image, Kbd, Link, Small, Span, Svg, Table, TableBody, TableCell, TableHead, TableHeader, TableRow, Text
from prefab_ui.components.control_flow import If

import layouts

INTRO = "You name a theme. An AI curator searches a real museum to build an exhibition for you."
TOUR = "One word, nine steps"
BEATS = [  # heading, story, the real term, what it means, the parts and the lines of the diagram that light up
    ("You name a theme", "You write one word on a card: Monsoon. It goes to the curator, an owl who knows a lot about art.",
     "Your page", "The browser page sends your word to the studio, the app that runs the curator.", "page studio", "page"),
    ("The curator cannot enter the archive", "The paintings are behind a wall. The curator can read, decide, and write requests, but cannot open a single drawer.",
     "AI model", "The curator is Gemini, an AI model. It can answer or ask for a tool, but it cannot search a museum or save a file itself.", "gemini", ""),
    ("The keeper shows what is offered", "A keeper looks after the archive. Before work starts, the keeper shares a list of services the curator may request.",
     "MCP server and tools", "The keeper is an MCP server, a separate program offering tools. Each tool is one service with a name and description.", "server studio", "mcp"),
    ("The curator writes a slip", "The curator picks one service and writes a slip: search the art for \"monsoon\". It goes through the hatch.",
     "Tool call", "The model writes which tool it wants. The studio sends that request to the server in the agreed MCP format.", "gemini studio server", "native mcp"),
    ("The keeper checks, then searches", "The keeper reads every slip first. If a slip breaks a rule, it returns with advice on what to do next. This one passes, so the drawers open.",
     "Rules on the server", "The server checks each request, then asks the Cleveland Museum of Art over the internet.", "server museum", "web"),
    ("Ten paintings come back", "There are 12 matches. The keeper returns the first ten with the museum's facts about each. The curator reads them and picks the next slip.",
     "Tool result", "The answer returns to the model, which picks the next step. This loop turns a model into an agent.", "museum server studio gemini", "web mcp native"),
    ("The curator asks you", "Which painting should open the exhibition? The curator holds up three, and you pick one.",
     "A tool that talks to you", "The ask_user tool sends a question for your page. The studio shows it, waits for your pick, and tells the model.", "gemini studio server page", "native mcp page"),
    ("The exhibition opens", "Two more slips go through the hatch. The first saves the exhibition as a file. The second puts it on the wall, and the lamps come on.",
     "Prefab page", "The show_exhibition tool returns a full web page, not just text. It uses Prefab, which describes pages in Python.", "server files studio page", "file mcp page"),
    ("Nothing comes down without you", "Later, you ask for a ship in a storm. The curator proposes a swap; the keeper waits for your decision. If you say no, the painting stays.",
     "Approval", "Only your click approves a swap, removal, or deletion. The server checks this, so the model cannot skip it.", "page studio server", "page mcp"),
]
TOUR_NOTE = "This story follows two real runs from our logs, with the real paintings. The owl and tortoise are invented."
FOUND = [154757, 314503, 107357, 147144, 314480, 145426, 156183, 130218, 148383, 86107]  # the search result of logs/final/1-theme-monsoon, in its order
OFFERED = [314503, 107357, 145426]  # what the curator held up; the first one was picked
HUNG = [314503, 107357, 154757, 147144, 130218]
STORM = 126243  # proposed in logs/final/2-swap-declined
NODES = [("page", "Your page", "in the browser"), ("gemini", "Gemini", "the AI model"), ("studio", "The studio", "the app"), ("server", "Museum server", "the MCP server"), ("museum", "Art museum", "in Cleveland, online"), ("files", "Saved files", "on this computer")]
WIRES = {"page": "M18 77H28", "native": "M36.5 42V58", "mcp": "M45 77H57", "web": "M75 70C79 70 79 23 83 23", "file": "M75 82H83"}
SENT = [  # step, what travels, whether it is a real tool name
    (1, "Monsoon", False), (3, "the list of tools", False), (4, 'search_art "monsoon"', True), (5, "monsoon?", False), (6, "10 paintings, with facts", False),
    (7, "ask_user", True), (8, "a saved file", False), (8, "a finished page", False), (9, "your answer: no", False)]

WORDS = "MCP (Model Context Protocol) is an open standard for connecting AI apps to tools."
WHO = [("curator", "The curator is the AI model", "It decides what to do and asks for it, but does not do it itself."), ("slip", "The slip is a tool call", "It names one tool and gives the details."),
       ("keeper", "The keeper is the MCP server", "It offers tools, checks rules, and does the work."), ("hatch", "The hatch is MCP", "Slips go in and results come out, always in the same agreed format.")]
WHY = "Imagine three AI apps that each need three services. Press the two buttons to compare."
APPS, SERVICES = ("Night Museum", "A chat app", "A code editor"), ("Museum server", "A calendar", "A file store")
PLUGS = {
    "without": ("Without a standard", "Every app needs its own connection to every service. That is nine connections to build and repair."),
    "with": ("With MCP", "Each app and service learns MCP once. That is six parts, and all of them fit together."),
}
BOTH = "They work together. With built-in (native) tool calling, the model says which tool it wants. MCP is a standard way to carry that request to a server. The table compares tools built into one app with our setup."
COMPARE = [
    ("Where tools live", "Inside the app", "In their own server"),
    ("Who can use them", "This app", "Any app that uses MCP"),
    ("Who enforces rules", "Each app on its own", "The server, for every app"),
    ("To add a tool", "Change the app", "Change the server; the curator's code stays the same"),
    ("Who holds secrets", "One program holds everything", "The server never sees the Gemini key"),
]
MCP_PRICE = "We built one app and one server, so for us alone MCP is more work than it saves. It pays off when tools are shared or need firm rules."

GRADUAL = "The more tools an AI model has, the more text it must read before each step. Because of this, the curator starts with only the tools for a new exhibition. The other tools stay in a drawer until the curator has read a saved exhibition. This is called progressive tool disclosure."
START = {"search_art": 125, "list_exhibitions": 31, "get_exhibition": 111, "show_exhibition": 99, "ask_user": 255, "create_exhibition": 605}  # tokens, by Gemini's own count on 26 December 2026
LATER = {"update_exhibition": 910, "swap_work": 420, "remove_work": 193, "delete_exhibition": 158}
SHORT = {"search_art": "Find paintings", "list_exhibitions": "List saved shows", "get_exhibition": "Read a saved show", "show_exhibition": "Open a show", "ask_user": "Ask the visitor", "create_exhibition": "Save a new show",
         "update_exhibition": "Change a show", "swap_work": "Swap a painting", "remove_work": "Take one down", "delete_exhibition": "Delete a show"}
TOKEN = "A token is a small piece of text, often part of a word."
GRADUAL_HOW = "The museum server marks the four tools, and the curator's program holds them back. In the tool log, you can see when they arrive."
GRADUAL_GIVES = ["Fewer tokens per step. For the theme Winter, our tests used about one sixth fewer tokens (two runs each way).", "Fewer chances for a wrong choice, because the curator sees only the tools it can use.", "Room for many more tools."]
GRADUAL_PRICE = "With ten tools, the benefit is small. With dozens, it matters. One tool always stays hidden: the curator never sees the one that applies your decision."

PREFAB = "The curator sends a short plan, and Prefab turns it into a page. These are three real plans from our logs. Pick one."
PLANS = {  # real plans: wall colour, title, and per section its kind, heading and paintings
    "Monsoon": ("moss", "Under the Monsoon Sky", [("spotlight", "Welcoming the Season", [314503]), ("face_to_face", "Anticipation and Longing", [107357, 154757]), ("journey", "Earthly Shelters and Divine Skies", [147144, 130218])]),
    "Longing": ("charcoal", "Longing", [("face_to_face", "Words Across Distance", [159309, 152433]), ("spotlight", "Waiting in the Forest", [314365]), ("face_to_face", "Thresholds and Quiet Rooms", [159504, 87891])]),
    "Winter": ("ivory", "Winter Light and Silence", [("spotlight", "A Winter Sky", [109239]), ("face_to_face", "Figures in the Snow", [135382, 93015]), ("journey", "Across the Seasons of Snow", [109239, 135382, 93015, 159739, 153339])]),
}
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
DRAWINGS = "The drawings on this page were made with Gemini Nano Banana. The paintings are real, from the Cleveland Museum of Art's open collection."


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


def art(work: int) -> Image:
    return Image(src=f"/pictures/art-{work}.jpg", alt="")


def slip(css: str, tool: str, line: str) -> None:
    with Div(css_class=f"nm-slip {css}"):
        Span(tool, css_class="nm-call")
        Small(line)


def scene() -> None:
    """The museum at night. Everything that moves is placed by page.css, step by step."""
    with Div(css_class="nm-scene"):
        with Div(css_class="nm-cam"):
            Image(src="/pictures/scene.jpg", alt="A museum at night, cut open: an empty wall, an owl at a desk, a hatch in a stone wall, a tortoise with glasses behind a counter, and an archive full of drawers", css_class="nm-set")
            Div(css_class="nm-shade")
            Div(css_class="nm-drawers")
            Image(src="/pictures/lock.jpg", alt="", css_class="nm-lock")
            for n, work in enumerate([*FOUND, STORM]):
                hangs = f"nm-hang-{HUNG.index(work) + 1}" if work in HUNG else ""
                shown = f"nm-offer-{OFFERED.index(work) + 1}" if work in OFFERED else ""
                with Div(css_class=f"nm-art {'nm-storm' if work == STORM else f'nm-found-{n + 1}'} {hangs} {shown}", style={"--n": str(n)}):
                    art(work)
            Span("Monsoon", css_class="nm-word")
            with Div(css_class="nm-can"):
                Text("Can read, decide, ask")
                Text("Cannot search, save, show")
            with Div(css_class="nm-menu"):
                for tool, line in (("search_art", "find paintings"), ("ask_user", "ask the visitor"), ("create_exhibition", "save a show"), ("show_exhibition", "open a show")):
                    with Div():
                        Span(tool, css_class="nm-call")
                        Small(line)
            slip("nm-slip-search", "search_art", '"monsoon"')
            slip("nm-slip-ask", "ask_user", "which one first?")
            slip("nm-slip-save", "create_exhibition", "five paintings")
            slip("nm-slip-show", "show_exhibition", "lamps on")
            Span("Your pick", css_class="nm-tag")
            with Div(css_class="nm-swap"):
                Text("Swap these two?")
                Span("Hang replacement")
                Span("Keep as it is", css_class="nm-pressed")


def net() -> None:
    """The same step in real terms, under the matching part of the scene."""
    on = " ".join(f"{{{{ {lit([b[5] for b in BEATS], w)} ? 'nm-lit-{w}' : '' }}}}" for w in WIRES)
    with Div(css_class=f"nm-net {on}"):
        Svg('<svg viewBox="0 0 100 100" preserveAspectRatio="none">' + "".join(f'<path class="nm-w-{w}" d="{d}"/>' for w, d in WIRES.items()) + "</svg>")
        Small("MCP", css_class="nm-w-name")
        for key, name, line in NODES:
            with Div(css_class=f"nm-node nm-at-{key} {{{{ {lit([b[4] for b in BEATS], key)} ? 'nm-on' : '' }}}}"):
                Span(name)
                Small(line)
        for k, (n, text, real) in enumerate(SENT, 1):
            Span(text, css_class=f"nm-sent nm-in-{n} nm-sent-{k} {'nm-call' if real else ''}")


BACK = SetState("step", "{{ step > 1 ? step - 1 : 1 }}")
NEXT = SetState("step", f"{{{{ step < {len(BEATS)} ? step + 1 : {len(BEATS)} }}}}")


def tour() -> None:
    with Div(css_class="nm-tour nm-s{{ step }}"):
        with Div(css_class="nm-stage"):
            scene()
            net()
            with Div(css_class="nm-play"):
                Button("Back", variant="outline", on_click=BACK)
                for n, beat in enumerate(BEATS, 1):
                    Button(str(n), variant="outline", css_class=f"nm-dotted {{{{ step == {n} ? 'nm-here' : '' }}}}", aria_label=f"Step {n}, {beat[0]}{{{{ step == {n} ? ', shown now' : '' }}}}", on_click=SetState("step", n))
                Button("Next", on_click=NEXT)
                with Div(css_class="nm-keys"):
                    Kbd("←")
                    Kbd("→")
                with Alert(css_class="nm-count"):  # an alert, so that a screen reader hears that the step changed
                    with If("step == 0"):
                        Text("Scroll, or press Next")
                    for n, beat in enumerate(BEATS, 1):
                        with If(f"step == {n}"):
                            Text(f"Step {n} of {len(BEATS)}")
                            Small(beat[0], css_class="nm-heard")  # heard, not seen: the heading stands beside the picture
        with Div(css_class="nm-beats"):
            for n, (name, story, term, means, _, _) in enumerate(BEATS, 1):
                with Div(css_class=f"nm-beat {{{{ step == {n} ? 'nm-told' : '' }}}}"):
                    H3(name)
                    Text(story, css_class="nm-story")
                    with Div(css_class="nm-term"):
                        Span(term)
                        Text(means)


def words() -> None:
    with Div(css_class="nm-who"):
        for key, name, text in WHO:
            with Div():
                with Div(css_class=f"nm-crop nm-crop-{key}"):
                    if key == "slip":
                        slip("", "search_art", '"monsoon"')
                H3(name)
                Text(text)


def plugs() -> None:
    """Three apps and three services, joined one by one or through MCP."""
    ys = (16, 50, 84)
    lines = {"without": [f"M30 {a}C50 {a} 50 {b} 70 {b}" for a in ys for b in ys], "with": [f"M30 {y}H45" for y in ys] + [f"M70 {y}H55" for y in ys]}
    with Div(css_class="nm-pick-theme"):
        for key, (name, _) in PLUGS.items():
            Button(name, variant="outline", css_class=f"{{{{ plug == '{key}' ? 'nm-here' : '' }}}}", aria_label=f"{name}{{{{ plug == '{key}' ? ', shown now' : '' }}}}", on_click=SetState("plug", key))
    for key, (_, text) in PLUGS.items():
        with If(f"plug == '{key}'"):
            with Div(css_class=f"nm-plugs nm-{key}"):
                Svg('<svg viewBox="0 0 100 100" preserveAspectRatio="none">' + "".join(f'<path d="{d}"/>' for d in lines[key]) + "</svg>")
                for side, names in (("app", APPS), ("service", SERVICES)):
                    for y, name in zip(ys, names):
                        Span(name, css_class=f"nm-end nm-{side} {'nm-ours' if y == 16 else ''}", style={"top": f"{y}%"})
                if key == "with":
                    Span("MCP", css_class="nm-bus")
            Text(text, css_class="nm-how-lead")


def compare() -> None:
    with Table(css_class="nm-compare-table"):
        with TableHeader():
            with TableRow():
                for name in ("", "Tools inside the app", "Our MCP server"):
                    TableHead(name)
        with TableBody():
            for what, native, mcp in COMPARE:
                with TableRow():
                    TableCell(what, css_class="nm-what")
                    TableCell(native)
                    TableCell(mcp)


def gradual() -> None:
    """The same ten tools twice: what lies on the curator's desk, and what still waits in the drawer."""
    first, every = sum(START.values()), sum((START | LATER).values())

    def cards(name: str, tools: dict, look: str) -> None:
        with Div(css_class=f"nm-tray {look}"):
            Text(name, css_class="nm-tray-name")
            for tool in tools:
                with Div(css_class="nm-tool-card"):
                    Text(SHORT[tool])
                    Text(tool, css_class="nm-call")

    def cost(tokens: int, later: int) -> None:
        with Div(css_class="nm-cost"):
            Text(f"Text read before each step: about {round(tokens, -2):,} tokens")
            with Div(css_class="nm-cost-line"):
                Div(css_class="nm-cost-first", style={"width": f"{first / every * 100:.1f}%"})
                if later:
                    Div(css_class="nm-cost-later", style={"width": f"{later / every * 100:.1f}%"})

    with Div(css_class="nm-desks"):
        with Div(css_class="nm-one-desk"):
            H3("Creating a new exhibition")
            cards("On the desk", START, "nm-out")
            cards("Still in the drawer", LATER, "nm-shut")
            cost(first, 0)
        with Div(css_class="nm-one-desk"):
            H3("Changing a saved exhibition")
            cards("On the desk", START, "nm-out")
            cards("Also on the desk now", LATER, "nm-out nm-added")
            cost(every, every - first)
    Small(TOKEN, css_class="nm-token")


def gives(texts: list[str]) -> None:
    with Div(css_class="nm-gives"):
        for text in texts:
            Text(text)


def section(kind: str, heading: str, works: list[int]) -> None:
    with Div(css_class=f"nm-mini nm-mini-{kind}"):
        Small(heading)
        with Div():
            for work in works:
                art(work)


def demo() -> None:
    with Div(css_class="nm-pick-theme"):
        for theme in PLANS:
            Button(theme, variant="outline", css_class=f"{{{{ theme == '{theme}' ? 'nm-here' : '' }}}}", aria_label=f"{theme}{{{{ theme == '{theme}' ? ', shown now' : '' }}}}", on_click=SetState("theme", theme))
    for theme, (mood, title, sections) in PLANS.items():
        with If(f"theme == '{theme}'"):
            with Div(css_class="nm-demo"):
                with Div(css_class="nm-plan"):
                    H3("The curator's plan")
                    Text(f'title: "{title}"', css_class="nm-call")
                    Text(f"mood: {mood}", css_class="nm-call")
                    for kind, heading, works in sections:
                        Text(f"{kind}: {len(works)} painting{'s' if len(works) > 1 else ''}", css_class="nm-call nm-planned")
                Div(css_class="nm-becomes")
                with Div(css_class=f"nm-exhibition nm-{mood} nm-sheet"):
                    H3(title)
                    for kind, heading, works in sections:
                        section(kind, heading, works)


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
    with PrefabApp(title="How the Night Museum works", mode="dark", state={"step": 0, "theme": "Monsoon", "plug": "without"}, key_bindings={"ArrowLeft": BACK, "ArrowRight": NEXT}, css=[layouts.CSS]) as app:
        with Div(css_class="nm-studio nm-how"):
            with Div(css_class="nm-strip"):
                Span("Night Museum", css_class="nm-brand")
                Link("Back to the museum", href="/", target="_self")
            with Div(css_class="nm-how-top"):
                Image(src="/pictures/hall.jpg", alt="", css_class="nm-how-hall")
                with Div():
                    H1("How the Night Museum works")
                    Text(INTRO, css_class="nm-how-intro")
            with part(TOUR, css="nm-how-wide"):
                tour()
                Text(TOUR_NOTE, css_class="nm-aside")
            with part("The same story in real terms", WORDS):
                words()
            with part("Why one shared format?", WHY):
                plugs()
                Text(MCP_PRICE, css_class="nm-aside")
            with part("The curator also designs the page", PREFAB):
                demo()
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
            with part("For the curious", css="nm-how-last"):
                with Accordion(multiple=True, css_class="nm-folds"):
                    with AccordionItem("How MCP differs from built-in tool calling"):
                        Text(BOTH, css_class="nm-how-lead")
                        compare()
                    with AccordionItem("Why the curator does not get every tool at once"):
                        Text(GRADUAL, css_class="nm-how-lead")
                        gradual()
                        Text(GRADUAL_HOW, css_class="nm-aside")
                        gives(GRADUAL_GIVES)
                        Text(GRADUAL_PRICE, css_class="nm-aside")
                    with AccordionItem("All 11 tools"):
                        with Div(css_class="nm-tools"):
                            for name, text in TOOLS.items():
                                with Div():
                                    Span(name, css_class="nm-call")
                                    Text(text)
                Text(DRAWINGS, css_class="nm-aside")
                Link("Back to the museum", href="/", target="_self", css_class="nm-back")
    return app
