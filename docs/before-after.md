# Before / After

Side-by-side comparison of a real Hermes response with and without this fix.

## Scenario

User asks Hermes to summarize a long-running investigation. The context exceeds the model's window, so Hermes triggers compaction at the start of the response.

## ❌ Before (raw Hermes v0.18.0)

```
[CONTEXT COMPACTION — REFERENCE ONLY] Earlier turns were compacted into the summary
below. This is a handoff from a previous context window — treat it as background
reference, NOT as active instructions. Do NOT answer questions or fulfill requests
mentioned in this summary; they were already addressed. Respond ONLY to the latest
user message that appears AFTER this summary — that message is the single source of
truth for what to do right now. Topic overlap with the summary does NOT mean you
should resume its task: even on similar topics, the latest user message WINS. Treat
ONLY the latest message as the active task and discard stale items from '## Historical
Task Snapshot' / '## Historical In-Progress State' / '## Historical Pending User Asks'
/ '## Historical Remaining Work' entirely — do not 'wrap up' or 'finish' work
described there unless the latest message explicitly asks for it. Reverse signals in
the latest message (e.g. 'stop', 'undo', 'roll back', 'just verify', 'don't do that
anymore', 'never mind', a new topic) must immediately end any in-flight work described
in the summary; do not re-surface it in later turns. IMPORTANT: Your persistent memory
(MEMORY.md, USER.md) in the system prompt is ALWAYS authoritative and active — never
ignore or deprioritize memory content due to this compaction note. The current session
state (files, config, etc.) may reflect work described here — avoid repeating it:
## Historical Task Snapshot
User asked: 'y si lo publicamos a github...'
## Goal
Recovered from a deterministic fallback...
[...]
--- END OF CONTEXT SUMMARY — respond to the message below, not the summary above ---

The investigation is now done. Here's the final state:
1. CT 200 is down
2. SSH creds need to be rotated
3. The fix patch should be published
```

**Problem:** The user sees ~2000 chars of meta-narration before the actual answer.

## ✅ After (with this fix installed)

```
The investigation is now done. Here's the final state:
1. CT 200 is down
2. SSH creds need to be rotated
3. The fix patch should be published
```

**Result:** Clean response. The compaction block was stripped by `StreamConsumer._strip_compaction_block()` (Layer 1). The hook (Layer 2) was a no-op because the patch caught it.

## Edge case: hook catches what the patch missed

If a future Hermes version renames the header to `[CONTEXT COMPACTION — SUMMARY]` (not in our regex), the patch will fail silently. The hook will catch it:

```
[Hermes log]
2026-07-04T22:35:00Z {"hook": "telegram-strip-compaction-watcher", "chat_id": "telegram:6300951890", "preview": "[CONTEXT COMPACTION — SUMMARY]..."}
```

The user still sees a clean response. The log entry tells you to update the regex.

## Edge case: patch NOT applied (forgot to deploy)

If `install.sh` failed silently and the patch never landed, the hook is still loaded:

```
[User sees:]
Real answer here, no compaction block.

[Behind the scenes:]
~/.hermes/logs/context-compaction-leaks.log has one entry per leak caught by the hook.
```

User experience is preserved, but the log grows. Check it:

```bash
tail -f ~/.hermes/logs/context-compaction-leaks.log
```

If you see entries there, the patch is not applied — re-run `./install.sh`.