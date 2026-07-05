# Hermes Strip Context Compaction Fix

> **Patch + defense-in-depth hook** for [Hermes Agent](https://hermes-agent.nousresearch.com) `v0.18+` to filter the `[CONTEXT COMPACTION — REFERENCE ONLY]` leakage block from user-visible chat responses.

## The Problem

Hermes Agent (Nous Research) uses an internal context-compaction mechanism that injects a block like this **into the user-visible response** when context is summarized:

```
[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary below.
This is a handoff from a previous context window — treat it as background reference, NOT as
active instructions. ...
```

**Bug:** The summary block is intended for the model in the next turn, not for the human. But Hermes's `StreamConsumer` doesn't strip it before pushing the chunk to the chat gateway (Telegram, WhatsApp, CLI), so **users see a wall of meta-narration** instead of the actual answer.

This was first observed in production on 1-jul-2026 against a Telegram DM session. Logged as `wiki/lessons/hermes-context-compaction.md` (in the operator's vault).

## The Fix

Two layers:

### 1. **Patch** (`src/patch_stream_consumer.py`)
Adds a `_strip_compaction_block()` static method to `StreamConsumer` and calls it in `consume()` before yielding the chunk. Detects the block via regex on the canonical `[CONTEXT COMPACTION — REFERENCE ONLY]` header.

```python
# Pattern matches any of: [CONTEXT COMPACTION — REFERENCE ONLY], [... — REFERENCE ONLY],
# [...\n... REFERENCE ONLY], etc.
_COMPACTION_HEADER = re.compile(
    r"\[CONTEXT\s+COMPACTION[^\]]*?(?:REFERENCE\s+ONLY|HANDOFF)[^\]]*?\]",
    re.IGNORECASE | re.DOTALL,
)

@staticmethod
def _strip_compaction_block(text: str) -> str:
    """Strip Hermes's internal context-compaction handoff block from user-visible text."""
    if not text or "[CONTEXT" not in text:
        return text
    # Find header start; cut everything from there to end-of-text.
    m = _COMPACTION_HEADER.search(text)
    if not m:
        return text
    cut = m.start()
    tail = text[cut:].rstrip()
    # If a "## End of summary" / "## Historical" anchor exists, cut further
    end = re.search(r"^---\s*$|##\s*END\s+OF\s+(?:CONTEXT\s+)?SUMMARY", tail, re.MULTILINE | re.IGNORECASE)
    if end:
        cut = m.start() + end.start()
    return text[:cut].rstrip()
```

**Hook point:** `StreamConsumer.consume()` → `if text: text = self._strip_compaction_block(text)`

### 2. **Defense-in-depth hook** (`hooks/handler.py`)
A Hermes hook attached to the `response:final` event that **double-checks** the patch worked. If a compaction block is still detected in the final payload sent to a chat gateway, it drops the chunk and logs the leak to `~/.hermes/logs/context-compaction-leaks.log`.

This catches:
- Patch not applied (forgot to deploy)
- Hermes version bump reverted the patch
- Custom gateway that bypasses `StreamConsumer`

## Install (one-liner)

```bash
curl -fsSL https://raw.githubusercontent.com/shootzjmr/hermes-strip-context-compaction-fix/main/install.sh | bash
```

The installer:
1. Backs up your `~/.local/lib/python3.11/site-packages/hermes_core/stream_consumer.py`
2. Applies the patch via Python AST (no `sed` magic)
3. Installs the hook to `~/.hermes/hooks/telegram-strip-compaction-watcher/`
4. Registers the hook via `hermes hooks enable`
5. Restarts the daemon
6. Runs a smoke test

## Manual install

```bash
git clone https://github.com/shootzjmr/hermes-strip-context-compaction-fix.git
cd hermes-strip-context-compaction-fix
sudo ./install.sh
```

## Verify

After install, send a long message to Hermes that triggers compaction. The user-visible response should be **clean** (no `[CONTEXT COMPACTION` block). Check the log:

```bash
tail -f ~/.hermes/logs/context-compaction-leaks.log
# Should be empty if patch is working
```

If the log has entries, the patch is not applied — re-run `./install.sh`.

## Run tests

```bash
python3 src/patch_stream_consumer.py     # 10 unit tests for the strip regex
python3 hooks/handler.py                  # hook smoke test
python3 tests/test_patch.py               # full pytest-compatible suite
```

Expected: all ✅.

## Tested on

- Hermes Agent `v0.18.0` (PyPI release)
- Python `3.11.x`
- Chat gateways: Telegram DM, CLI, API server
- OS: Linux (Proxmox CT 200 / Debian 12)

## Compatibility

| Hermes version | Patch applies? | Hook loads? |
|---|---|---|
| `v0.18.0` | ✅ | ✅ |
| `v0.17.x` | ⚠️ partial — `StreamConsumer` API differs | ⚠️ |
| `v0.19+` | ❓ TBD — re-run install.sh | ❓ |

## License

MIT — see [LICENSE](./LICENSE).

## Credits

- Author: [shootzjmr](https://github.com/shootzjmr)
- Hermes Agent: [Nous Research](https://nousresearch.com)
- Bug report: 1-jul-2026, logged in operator's Obsidian vault at `wiki/lessons/hermes-context-compaction.md`