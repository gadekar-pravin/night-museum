# Night Museum

Type one word, such as "Monsoon" or "Longing". An AI curator searches a real museum, asks you which painting should open the show, saves an exhibition to a file, designs a page for it and lights up a 3D gallery.

It is an agent (Gemini) with its own MCP server, and a user interface made with [Prefab](https://prefab.prefect.io).

![The gallery after the request "Monsoon"](docs/gallery.jpg)

## Run it

You need Python 3.12 or newer, [uv](https://docs.astral.sh/uv/), Node.js and a Gemini API key.

```bash
uv sync
npm ci                 # one library for the 3D room, served from this folder
cp .env.example .env   # then put your Gemini key in .env
uv run python studio.py
```

Open http://127.0.0.1:8970 and pick a theme. A new exhibition takes one to two minutes. The museum needs no key.

- `uv run python studio.py --visitor` starts the same page read-only.
- `uv run python agent.py "Monsoon"` runs the curator in the terminal.
- The page "How it works" (`/how`) explains one request step by step.

## One prompt, three kinds of tools

The prompt "Monsoon" makes the curator use all three. The full log is in [logs/final/1-theme-monsoon.md](logs/final/1-theme-monsoon.md).

| What the assignment asks for | Tools |
|---|---|
| Internet | `search_art` |
| Create, read, update and delete in a local file | `create_exhibition`, `get_exhibition`, `update_exhibition`, `delete_exhibition` and more; one JSON file per exhibition in `data/exhibitions/` |
| Talks back through a Prefab page | `show_exhibition`, `ask_user` |

## The tools

The MCP server is [museum_server.py](museum_server.py).

| Tool | What it does | Changes data |
|---|---|---|
| `search_art` | Searches the open-licence paintings of the Cleveland Museum of Art | no |
| `ask_user` | Shows 2 to 4 paintings on the page and waits for your pick | no |
| `list_exhibitions` | Lists the saved exhibitions | no |
| `get_exhibition` | Reads one exhibition | no |
| `show_exhibition` | Returns the exhibition as a Prefab page | no |
| `create_exhibition` | Saves a new exhibition | yes |
| `update_exhibition` | Changes the title, wall colour, labels, order or page design, or adds works | yes |
| `swap_work` | Proposes replacing a painting | after your approval |
| `remove_work` | Proposes taking a painting down | after your approval |
| `delete_exhibition` | Proposes deleting an exhibition | after your approval |
| `decide_change` | Applies your decision. The curator never sees this tool | yes, only with a signed click |

The curator starts with the first five tools and `create_exhibition`. It gets the four tools for changes only after it has read a saved exhibition (progressive tool disclosure).

## Safety

- **Approval.** Nothing is taken down until you approve it. The server checks a signature over exactly the card you saw, so neither the model nor an outdated page can approve anything. Example: [logs/final/2-swap-declined.md](logs/final/2-swap-declined.md).
- **Read-only visitors.** With `--visitor`, the server refuses every change. Example: [logs/final/3-visitor-refused.md](logs/final/3-visitor-refused.md).
- **Errors that help.** Every tool error says what to do next. In the swap log, a search for "shipwreck" finds nothing, the error suggests another word, and the curator finds a painting with "storm sea".
- **Keys.** The Gemini key stays in the studio process. The MCP server is started without it, and keys are removed from the logs.

## Tests

```bash
uv run pytest
```

483 tests, without an LLM or the internet. They cover the tool contracts, permissions, approval, damaged files, simultaneous edits and the page. Output: [logs/final/tests.txt](logs/final/tests.txt).

## Files

| File | Content |
|---|---|
| `museum_server.py`, `museum_api.py`, `store.py`, `approval.py` | MCP server: tools, museum search, files, signed decisions |
| `agent.py` | The curator: the loop around Gemini, which finds its tools on the MCP server |
| `studio.py`, `layouts.py`, `how.py`, `page.css` | The web page, made with Prefab |
| `room.html`, `hang.js`, `zoom.html`, `zoom.js` | The 3D room and the close-up view |
| `logs/final/` | Logs and test output of this version. The other folders in `logs/` are from earlier steps |
| [SPEC.md](SPEC.md) | The full specification, with corner cases and what is not proven |

## Limits

- It searches only open-licence paintings of one museum.
- The labels are written by AI and can contain mistakes. They are marked, and the museum's own text is one click away.
- It was checked in Chrome on a Mac, not in Safari, in Firefox or on a real phone.

## Credits

Paintings and texts: [Cleveland Museum of Art Open Access](https://www.clevelandart.org/open-access) (CC0). Fonts: Cormorant Garamond and Instrument Sans (SIL Open Font License, in `fonts/`). 3D: [three.js](https://threejs.org) (MIT). The drawings in `pictures/` were made with Gemini Nano Banana.
