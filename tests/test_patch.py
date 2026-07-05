"""
Unit tests for the patch + hook.

Run with:
    python3 -m pytest tests/test_patch.py -v
    python3 tests/test_patch.py            # standalone fallback
"""
from __future__ import annotations

import sys
from pathlib import Path

# Make src/ importable
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from patch_stream_consumer import strip_compaction_block  # noqa: E402

# Also import the hook
sys.path.insert(0, str(HERE.parent / "hooks"))
import importlib.util

_hook_spec = importlib.util.spec_from_file_location(
    "handler", HERE.parent / "hooks" / "handler.py"
)
handler = importlib.util.module_from_spec(_hook_spec)
_hook_spec.loader.exec_module(handler)


CASES = [
    # (input, expected_output, description)
    ("plain answer with no markers", "plain answer with no markers", "no leak"),
    (
        "answer\n\n[CONTEXT COMPACTION — REFERENCE ONLY]\n## Historical\nfoo",
        "answer",
        "strip after header",
    ),
    (
        "answer\n\n[CONTEXT COMPACTION — HANDOFF]\n## State\nbar",
        "answer",
        "HANDOFF variant",
    ),
    (
        "answer\n\n[CONTEXT COMPACTION — BACKGROUND]\nold",
        "answer",
        "BACKGROUND variant",
    ),
    (
        "x [CONTEXT COMPACTION — REFERENCE ONLY] junk\n\n--- \n## Last Dropped",
        "x",
        "strip --- anchor (rstrip removes trailing whitespace before ---)",
    ),
    (
        "[CONTEXT COMPACTION — REFERENCE ONLY]\n## end\nfoo\n## END OF CONTEXT SUMMARY\nbar",
        "",
        "strip END OF SUMMARY anchor (cuts at header.start, drops whole block)",
    ),
    ("", "", "empty string"),
    (None, None, "None input"),
    ("no [context here either", "no [context here either", "lowercase context — no match"),
    (
        "real answer here with [CONTEXT COMPACTION] not the right header",
        "real answer here with [CONTEXT COMPACTION] not the right header",
        "header without REFERENCE/HANDOFF/BACKGROUND — no match",
    ),
]


def test_patch():
    failures = 0
    for i, (inp, expected, desc) in enumerate(CASES, 1):
        got = strip_compaction_block(inp)
        ok = got == expected
        marker = "✅" if ok else "❌"
        print(f"{marker} [{i}] {desc}: in={inp!r} → out={got!r} (expected={expected!r})")
        if not ok:
            failures += 1
    assert failures == 0, f"{failures} test(s) failed"


HOOK_CASES = [
    # (payload, expected_text_contains, expected_text_not_contains, description)
    (
        {"chat_id": "telegram:1", "text": "real\n\n[CONTEXT COMPACTION — REFERENCE ONLY] junk"},
        "real",
        "[CONTEXT COMPACTION",
        "hook strips leak",
    ),
    (
        {"chat_id": "telegram:2", "text": "clean text"},
        "clean text",
        "[CONTEXT COMPACTION",
        "hook leaves clean text alone",
    ),
    (
        {"chat_id": "telegram:3", "text": ""},
        "",
        "[CONTEXT COMPACTION",
        "empty text passes through",
    ),
]


def test_hook():
    failures = 0
    for i, (payload, must_contain, must_not_contain, desc) in enumerate(HOOK_CASES, 1):
        out = handler.hook("response:final", dict(payload))
        text = out.get("text", "")
        ok = must_contain in text and must_not_contain not in text
        marker = "✅" if ok else "❌"
        print(f"{marker} [{i}] {desc}: out={out!r}")
        if not ok:
            failures += 1
    assert failures == 0, f"{failures} hook test(s) failed"


if __name__ == "__main__":
    try:
        import pytest

        if pytest.main([__file__, "-v"]) == 0:
            sys.exit(0)
    except ImportError:
        pass

    print("=== test_patch ===")
    test_patch()
    print()
    print("=== test_hook ===")
    test_hook()
    print()
    print("✅ All tests passed")