"""
Hermes Strip Context Compaction Fix — patch + installer helper.

Drop-in addition to hermes_core/stream_consumer.py:

    from hermes_core.stream_consumer import StreamConsumer
    StreamConsumer._strip_compaction_block  # injected static method

Detects and removes the internal context-compaction handoff block that Hermes
injects when summarizing older turns. The block begins with:

    [CONTEXT COMPACTION — REFERENCE ONLY]
    [CONTEXT COMPACTION — HANDOFF]
    [CONTEXT COMPACTION — BACKGROUND]

and extends to either an explicit `---` separator, an `## END OF (CONTEXT) SUMMARY`
anchor, or end-of-text. Everything from the header onwards is stripped.

Usage:
    # Standalone smoke test
    python3 src/patch_stream_consumer.py

    # Install mode (called by install.sh)
    python3 src/patch_stream_consumer.py --apply-to /path/to/stream_consumer.py

Author: shootzjmr (https://github.com/shootzjmr/hermes-strip-context-compaction-fix)
License: MIT
"""
from __future__ import annotations

import argparse
import re
import sys
from typing import Optional, Tuple


# ---------- Detection ----------

_COMPACTION_HEADER_RE = re.compile(
    r"\[CONTEXT\s+COMPACTION[^\]]*?(?:REFERENCE\s+ONLY|HANDOFF|BACKGROUND)[^\]]*?\]",
    re.IGNORECASE | re.DOTALL,
)


def _find_end_anchor(tail: str) -> Optional[Tuple[int, int]]:
    """
    Find the earliest end-of-summary marker in `tail`.

    Handles '---', '--- ', '--- \\n', '--- \\r\\n', ' ---- ', etc.
    Returns (start, end) or None.
    """
    # --- pattern: dash-dash-dash (possibly surrounded by whitespace on the line)
    for m in re.finditer(r"^[ \t]*-{3,}[ \t]*$", tail, re.MULTILINE):
        return (m.start(), m.end())
    # ## END OF ... SUMMARY
    for m in re.finditer(
        r"##\s*END\s+OF\s+(?:CONTEXT\s+)?SUMMARY", tail, re.IGNORECASE
    ):
        return (m.start(), m.end())
    return None


def strip_compaction_block(text: str) -> str:
    """
    Strip Hermes's internal context-compaction handoff block from `text`.

    Args:
        text: User-visible response text, possibly containing a compaction block.

    Returns:
        `text` with the compaction block removed. If no block is present, returns
        `text` unchanged. Whitespace at the cut boundary is trimmed.
    """
    if not text:
        return text
    if "[CONTEXT" not in text:
        return text

    header = _COMPACTION_HEADER_RE.search(text)
    if not header:
        return text

    tail = text[header.start():]
    end = _find_end_anchor(tail)
    if end:
        # Anchor found: the compaction block is header→anchor.
        # Cut at header.start() (drop everything from header to anchor inclusive).
        cut_at = header.start()
    else:
        # No explicit anchor — strip everything from the header onwards.
        cut_at = header.start()

    return text[:cut_at].rstrip()


# ---------- Installer helper ----------


def apply_patch(target_path: str) -> None:
    """
    Inject the strip logic into StreamConsumer in `target_path`.

    Idempotent: re-running on an already-patched file is a no-op.
    """
    with open(target_path, "r") as f:
        target = f.read()

    if "Hermes Strip Context Compaction Fix" in target:
        print("   ⏭️  Patch already applied, skipping")
        return

    cls_pattern = re.compile(r"^class\s+StreamConsumer\b[^:]*:\s*$", re.MULTILINE)

    # We hand-craft both pieces as Python source. Backslashes in the regex are
    # doubled because we're embedding in a non-raw Python string below.
    module_level_inject = (
        "\n"
        "# --- Hermes Strip Context Compaction Fix (module-level regex) ---\n"
        "_COMPACTION_HEADER_RE_GLOBAL = re.compile(\n"
        '    r"\\[CONTEXT\\s+COMPACTION[^\\]]*?(?:REFERENCE\\s+ONLY|HANDOFF|BACKGROUND)[^\\]]*?\\]",\n'
        "    re.IGNORECASE | re.DOTALL,\n"
        ")\n"
        "# --- end Hermes Strip Context Compaction Fix ---\n"
    )
    class_body_inject = (
        "    # --- Hermes Strip Context Compaction Fix (class-level method) ---\n"
        "    @staticmethod\n"
        "    def _strip_compaction_block(text):\n"
        "        if not text or \"[CONTEXT\" not in text:\n"
        "            return text\n"
        "        header = _COMPACTION_HEADER_RE_GLOBAL.search(text)\n"
        "        if not header:\n"
        "            return text\n"
        "        tail = text[header.start():]\n"
        "        for m in re.finditer(r\"^[ \\t]*-{3,}[ \\t]*$\", tail, re.MULTILINE):\n"
        "            return text[:header.start()].rstrip()\n"
        "        if re.search(r\"##\\s*END\\s+OF\\s+(?:CONTEXT\\s+)?SUMMARY\", tail, re.IGNORECASE):\n"
        "            return text[:header.start()].rstrip()\n"
        "        return text[:header.start()].rstrip()\n"
        "    # --- end Hermes Strip Context Compaction Fix ---\n"
    )

    if "Hermes Strip Context Compaction Fix" not in target:
        # Step A: inject module-level regex after `import re` line (string concat, no re.sub)
        if re.search(r"^import re\b", target, re.MULTILINE):
            target = re.sub(
                r"^(import re\b[^\n]*)$",
                lambda mm: mm.group(1) + module_level_inject,
                target,
                count=1,
                flags=re.MULTILINE,
            )
        else:
            target = module_level_inject.lstrip("\n") + "\n" + target

        # Step B: RE-FIND the class after the module-level injection (offsets changed)
        m2 = cls_pattern.search(target)
        if not m2:
            raise RuntimeError(
                f"Cannot relocate class StreamConsumer after module-level injection"
            )
        # m2.end() points just after the `:`. Inject at start of body.
        target = target[: m2.end()] + "\n" + class_body_inject + target[m2.end():]

    # Patch consume() to call _strip_compaction_block.
    # Strategy: find the first non-blank statement inside consume() and inject
    # the strip call BEFORE it (not after the return).
    def _patch_consume(match: "re.Match[str]") -> str:
        head = match.group(0)  # full def consume(...):\n + body up to first blank
        # Find the indentation of the body (from the first body line)
        body_lines = match.group(1).splitlines(keepends=True)
        if not body_lines:
            return head
        # Detect indent from first non-blank body line
        first = next((ln for ln in body_lines if ln.strip()), body_lines[0])
        indent = re.match(r"\s*", first).group(0)
        injection = (
            f"{indent}# Patch: strip compaction block (shootzjmr/hermes-strip-context-compaction-fix)\n"
            f"{indent}if text and self._strip_compaction_block(text) != text:\n"
            f"{indent}    text = self._strip_compaction_block(text)\n"
        )
        # Insert at the START of the body (right after the def line)
        # head looks like: "def consume(self, text=\"\"):\n    body..."
        lines = head.split("\n", 1)
        if len(lines) == 1:
            return head + "\n" + injection.rstrip()
        def_line, body = lines
        return def_line + "\n" + injection + body

    target = re.sub(
        r"def consume\(self[^\)]*\):\s*\n((?:\s{4,}\S.*\n)+)",
        _patch_consume,
        target,
        count=1,
    )

    # Ensure import re is at top
    if not re.search(r"^import re\b", target, re.MULTILINE):
        target = "import re\n" + target

    with open(target_path, "w") as f:
        f.write(target)
    print(f"   ✅ Patch applied to {target_path}")


# ---------- Backwards-compat decorator ----------

def patch_stream_consumer(cls) -> None:
    """Attach `strip_compaction_block` as a static method on `cls` (StreamConsumer)."""
    if hasattr(cls, "_strip_compaction_block"):
        return  # already patched
    cls._strip_compaction_block = staticmethod(strip_compaction_block)


# ---------- CLI ----------

def _smoke_test() -> int:
    samples = [
        ("plain text", "plain text", "no leak"),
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
            "strip --- anchor",
        ),
        (
            "[CONTEXT COMPACTION — REFERENCE ONLY]\n## end\nfoo\n## END OF CONTEXT SUMMARY\nbar",
            "",
            "strip END OF SUMMARY anchor",
        ),
        ("", "", "empty string"),
        (None, None, "None input"),
        ("no [context here either", "no [context here either", "lowercase — no match"),
        (
            "real answer here with [CONTEXT COMPACTION] not the right header",
            "real answer here with [CONTEXT COMPACTION] not the right header",
            "header without variant suffix — no match",
        ),
    ]
    failures = 0
    for i, (inp, expected, desc) in enumerate(samples, 1):
        got = strip_compaction_block(inp)
        ok = "✅" if got == expected else "❌"
        if got != expected:
            failures += 1
        print(f"{ok} [{i}] {desc}: in={inp!r} → out={got!r} (expected={expected!r})")
    return failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply-to",
        metavar="PATH",
        help="Apply the patch to the StreamConsumer at PATH (install mode)",
    )
    args = parser.parse_args()

    if args.apply_to:
        apply_patch(args.apply_to)
        sys.exit(0)

    failures = _smoke_test()
    sys.exit(1 if failures else 0)