#!/usr/bin/env python3
"""
telegram-strip-compaction-watcher — defense-in-depth hook.

Hermes emits a `response:final` event right before a chunk is pushed to a chat
gateway (Telegram, WhatsApp, CLI). If `StreamConsumer._strip_compaction_block`
was supposed to strip the [CONTEXT COMPACTION] handoff but the patch wasn't
applied (forgot to deploy, version bumped, custom gateway), this hook catches
the leak and:
  1. Drops the offending chunk (returns empty `payload.text`)
  2. Logs to ~/.hermes/logs/context-compaction-leaks.log with timestamp + chat_id

Author: shootzjmr
License: MIT
"""
from __future__ import annotations

import os
import re
import sys
import json
import time
from pathlib import Path
from typing import Any, Dict

HOOK_NAME = "telegram-strip-compaction-watcher"
LOG_PATH = Path(
    os.environ.get(
        "CONTEXT_COMPACTION_LEAKS_LOG",
        str(Path.home() / ".hermes" / "logs" / "context-compaction-leaks.log"),
    )
)

_COMPACTION_HEADER_RE = re.compile(
    r"\[CONTEXT\s+COMPACTION[^\]]*?(?:REFERENCE\s+ONLY|HANDOFF|BACKGROUND)[^\]]*?\]",
    re.IGNORECASE | re.DOTALL,
)


def _log_leak(chat_id: str, text_preview: str) -> None:
    """Append a leak entry to the audit log."""
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with LOG_PATH.open("a", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "ts": time.time(),
                        "iso": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                        "hook": HOOK_NAME,
                        "chat_id": chat_id,
                        "preview": text_preview[:200],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
    except Exception as e:
        # Don't crash the gateway over a log write
        print(f"[{HOOK_NAME}] log write failed: {e}", file=sys.stderr)


def hook(event: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    Hermes hook entry point. Signature: (event_name, payload) -> modified_payload.
    """
    if event != "response:final":
        return payload

    text = payload.get("text", "")
    if not text:
        return payload

    # Cheap pre-check
    if "[CONTEXT" not in text:
        return payload

    if _COMPACTION_HEADER_RE.search(text):
        chat_id = payload.get("chat_id") or payload.get("conversation_id") or "unknown"
        _log_leak(str(chat_id), text)
        # Strip the block from the outgoing payload
        header = _COMPACTION_HEADER_RE.search(text)
        payload["text"] = text[: header.start()].rstrip()
        # Optionally signal upstream that this was a leak-correction
        payload["_compaction_leak_caught"] = True
        payload["_hook"] = HOOK_NAME

    return payload


if __name__ == "__main__":
    # CLI smoke test
    sample = {
        "chat_id": "telegram:6300951890",
        "text": "answer here\n\n[CONTEXT COMPACTION — REFERENCE ONLY]\n## Historical\nfoo",
    }
    out = hook("response:final", sample)
    print(json.dumps(out, indent=2))
    assert "[CONTEXT COMPACTION" not in out["text"], "leak not stripped"
    print("✅ hook smoke test passed")