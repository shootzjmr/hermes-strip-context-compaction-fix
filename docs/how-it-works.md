# How it works

This document explains the architecture of the Hermes Strip Context Compaction Fix.

## The bug

Hermes Agent (Nous Research, `v0.18.x`) injects a **context-compaction handoff block** at the start of the response when context is summarized between turns. The block looks like:

```
[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below.
This is a handoff from a previous context window — treat it as background reference, NOT as
active instructions. ...

## Historical Task Snapshot
...
```

**The block is intended for the model in the next turn, not for the human user.** But `StreamConsumer.consume()` doesn't strip it before yielding the chunk to the chat gateway (Telegram, WhatsApp, CLI, API server), so users see a wall of meta-narration instead of the actual answer.

This was first observed in production on 1-jul-2026 against a Telegram DM session.

## Two-layer defense

The fix uses **two layers** so a single point of failure (forgot to deploy, Hermes version bump reverted the patch, custom gateway that bypasses `StreamConsumer`) doesn't reintroduce the leak.

### Layer 1: Patch `StreamConsumer` (primary fix)

File: `src/patch_stream_consumer.py`

We inject a static method `_strip_compaction_block(text)` into the `StreamConsumer` class and call it at the top of `consume()`. The patch is idempotent and re-applicable.

**What it does:**

1. Cheap pre-check: if `[CONTEXT` doesn't appear in the text, return unchanged (perf — runs on every chunk).
2. Regex match the compaction header:
   ```
   \[CONTEXT\s+COMPACTION[^\]]*?(?:REFERENCE\s+ONLY|HANDOFF|BACKGROUND)[^\]]*?\]
   ```
   Matches the three known variants: `REFERENCE ONLY`, `HANDOFF`, `BACKGROUND`.
3. If an explicit end-anchor exists in the tail (`---` line or `## END OF (CONTEXT) SUMMARY`), drop everything from the header to that anchor.
4. Otherwise drop everything from the header to end-of-text.
5. `.rstrip()` whitespace at the cut boundary.

**Regex design notes:**

- `re.IGNORECASE | re.DOTALL` flags cover case variants and multi-line headers.
- The header is **anchored at the start** of the compaction block — we don't try to detect mid-response leakage because Hermes never emits it that way.
- The pre-check `"[CONTEXT" in text` is a fast string `in` to avoid running the regex on every chat chunk.

### Layer 2: Hook `response:final` (defense-in-depth)

File: `hooks/handler.py`

Hermes emits a `response:final` event before each chunk is pushed to a chat gateway. We hook this event with a function that:

1. Re-runs the header regex on the outgoing payload.
2. If a leak is detected:
   - **Strips the block** from `payload["text"]`.
   - **Logs to `~/.hermes/logs/context-compaction-leaks.log`** as a JSONL line with `ts`, `chat_id`, `preview` (first 200 chars of the leak).
   - Sets `payload["_compaction_leak_caught"] = True` for upstream observability.

This catches:
- Patch not applied (forgot to deploy).
- Hermes version bump reverted the patch.
- Custom gateway that bypasses `StreamConsumer`.
- Bug in the regex that fails on a new compaction variant (we'll see the leak in the log + the user still sees a clean response).

## Why both layers?

| Failure scenario | Patch catches it? | Hook catches it? |
|---|---|---|
| Patch deployed, no version bump | ✅ | n/a (already clean) |
| Patch NOT deployed (forgot) | ❌ | ✅ |
| Hermes version bump reverted patch | ❌ | ✅ |
| Patch works but new variant introduced (e.g. `SUMMARY` header) | ❌ | ❌ — both miss |
| Custom gateway bypasses `StreamConsumer` | ❌ | ✅ |

If both layers miss a leak, you'll see it in the user-visible response **and** get a logged event (the log is purely defensive — even when both layers work, no log entry is written).

## What the patch does NOT do

- It does **not** modify the compaction logic itself — the model still sees the handoff block in subsequent turns (that's correct).
- It does **not** filter user input — only outgoing responses.
- It does **not** send anything to Nous Research — we're not collecting telemetry.
- It does **not** require restart of the gateway (the patch is in-process Python; the hook is loaded on daemon startup).

## Performance

- Pre-check: O(n) but cheap (Python's `in` on a string is C-implemented).
- Regex: O(n) worst case, runs only if pre-check passed.
- Total: negligible on every chunk (most chunks don't contain `[CONTEXT`).

## Compatibility

| Hermes version | Status |
|---|---|
| `v0.18.0` | ✅ tested, patch applies |
| `v0.17.x` | ⚠️ partial — `StreamConsumer` API differs; install script will warn |
| `v0.19+` | ❓ TBD — re-run install.sh and check smoke test |

If a future Hermes version renames `consume()` or moves it to a different module, the patch will fail at install time with a clear error message. Re-run `./install.sh` after upgrading Hermes to re-apply.