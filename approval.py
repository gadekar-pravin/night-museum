"""Proof that a person decided. The page signs exactly what it showed; the museum server checks it.

The signature travels in MCP request metadata, never as a tool argument, so no model or log sees it.
"""
from __future__ import annotations

import hashlib
import hmac
import json

META = "night-museum/approval"


def fingerprint(exhibition: dict) -> str:
    """Covers the whole saved record: its revision, the wall, the waiting change, the reason and the resulting page."""
    return hashlib.sha256(json.dumps(exhibition, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def sign(key: str, exhibition_id: str, change_id: str, decision: str, seen: str) -> str:
    message = json.dumps([exhibition_id, change_id, decision, seen])
    return hmac.new(key.encode(), message.encode(), hashlib.sha256).hexdigest()


async def decide(client, key: str, card: dict, decision: str):
    """Send one human decision. `card` holds the values that were on screen; never look up fresh ones here."""
    args = {"exhibition_id": card["exhibition_id"], "change_id": card["change_id"], "decision": decision}
    proof = {"fingerprint": card["fingerprint"], "signature": sign(key, *args.values(), card["fingerprint"])}
    return await client.call_tool("decide_change", args, meta={META: proof}, raise_on_error=False)
