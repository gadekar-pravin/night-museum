"""A pretend museum shared by all tests. Only the download is faked: retries, checks and storage are the real code."""
import asyncio
import io
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastmcp import Client
from google.genai import types
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))
import agent
import museum_api
import museum_server as server
import store


def record(i, **over):
    return {"id": i, "title": f"Work {i}", "type": "Painting", "creation_date": "c. 1800", "creation_date_earliest": 1790,
            "culture": ["India"], "share_license_status": "CC0", "description": "Rain <i>falls</i>. {{ secret }}",
            "images": {"web": {"url": f"https://{museum_api.IMAGE_HOST}/{i}.jpg", "width": "900", "height": "450"}},
            "dimensions": {"image": {"width": 0.2, "height": 0.1}}} | over


def jpeg(size=(200, 100)):
    out = io.BytesIO()
    Image.new("RGB", size, "teal").save(out, "JPEG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def world(tmp_path, monkeypatch):
    """A pretend museum. Only the download itself is faked, so retries, checks and storage are the real code."""
    art = {i: record(i) for i in range(1, 10)}
    art[20] = record(20, type="Sculpture")
    art[21] = record(21, share_license_status="Copyrighted")
    art[22] = record(22, images=None)
    art[23] = record(23, images={"web": {"url": "https://evil.example/23.jpg"}})
    art[24] = record(24, images={"web": {"url": f"http://{museum_api.IMAGE_HOST}/24.jpg"}})

    def download(url, params, max_bytes):
        if not url.startswith(museum_api.API):
            assert url.startswith(f"https://{museum_api.IMAGE_HOST}/"), f"downloaded from {url}"
            return 200, jpeg()
        if path := url.removeprefix(museum_api.API):
            return (200, json.dumps({"data": art[int(path)]}).encode()) if int(path) in art else (404, b"")
        hits = [] if params["q"] == "quantum computing" else list(art.values())
        return 200, json.dumps({"data": hits, "info": {"total": len(hits)}}).encode()

    monkeypatch.setattr(store, "DATA", tmp_path / "data")
    monkeypatch.setattr(museum_api, "download", download)
    monkeypatch.setattr(museum_api, "time", SimpleNamespace(sleep=lambda s: None, monotonic=time.monotonic))  # only there: the tests' own waits must stay real
    monkeypatch.setattr(server, "SCOPES", {"museum:read", "museum:write"})
    return art


def call(name, **args):
    async def go():
        async with Client(server.mcp) as c:
            r = await c.call_tool(name, args, raise_on_error=False)
            text = r.content[0].text
            return (False, text) if r.is_error else (True, json.loads(text))
    return asyncio.run(go())


def plan(**over):
    return {"title": "Monsoon", "mood": "ember", "works": [{"id": i, "label": f"Label {i}"} for i in (1, 2, 3)],
            "sections": [{"kind": "face_to_face", "heading": "Two skies", "work_ids": [1, 3], "note": "Calm and storm"}]} | over


# ---------- a scripted model for the agent tests ----------
def says(text=None, *calls):
    parts = ([types.Part(text=text)] if text else []) + [types.Part(function_call=types.FunctionCall(id=str(n), name=c, args=a)) for n, (c, a) in enumerate(calls)]
    return types.GenerateContentResponse(candidates=[types.Candidate(content=types.Content(role="model", parts=parts))])


class Script:
    name = "scripted"

    def __init__(self, *replies):
        self.replies, self.seen, self.tools = list(replies), [], []

    async def ask(self, contents, tools, log):
        self.seen, self.tools = list(contents), [t.name for t in tools]
        await asyncio.sleep(0)  # a real model always waits for the network
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


def run(model, tmp_path, secrets=()):
    log = agent.RunLog(tmp_path / "logs", list(secrets))

    async def go():
        async with Client(server.mcp) as c:
            return await agent.run_agent(c, model, "Make Monsoon", log)
    return asyncio.run(go()), log
