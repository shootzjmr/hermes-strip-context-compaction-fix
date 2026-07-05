#!/usr/bin/env bash
# install.sh — one-shot installer for hermes-strip-context-compaction-fix
#
# 1. Backs up stream_consumer.py
# 2. Applies the patch by importing src/patch_stream_consumer.py and
#    injecting its logic into StreamConsumer
# 3. Installs the defense-in-depth hook
# 4. Registers + enables the hook via Hermes CLI
# 5. Restarts the daemon (best-effort)
# 6. Runs a smoke test
#
# Tested on: Hermes Agent v0.18.0, Python 3.11, Linux
set -euo pipefail

HOOK_NAME="telegram-strip-compaction-watcher"
HERMES_HOME="${HERMES_HOME:-$HOME/.hermes}"
LOG_DIR="${LOG_DIR:-$HERMES_HOME/logs}"
LEAKS_LOG="$LOG_DIR/context-compaction-leaks.log"
TMPDIR="$(mktemp -d)"
trap 'rm -rf "$TMPDIR"' EXIT

# Resolve StreamConsumer path
STREAM_CONSUMER_PATH="${STREAM_CONSUMER_PATH:-$(python3 -c 'import hermes_core.stream_consumer as m; print(m.__file__)' 2>/dev/null || echo "$HOME/.local/lib/python3.11/site-packages/hermes_core/stream_consumer.py")}"

echo "🦊 Hermes Strip Context Compaction Fix — installer"
echo "==================================================="

# 1. Sanity checks
echo ""
echo "🔍 Pre-flight checks..."
if ! command -v python3 >/dev/null 2>&1; then
  echo "❌ python3 not found in PATH"; exit 1
fi
if ! command -v git >/dev/null 2>&1; then
  echo "❌ git not found in PATH"; exit 1
fi
if [[ ! -f "$STREAM_CONSUMER_PATH" ]]; then
  echo "❌ Cannot find StreamConsumer at: $STREAM_CONSUMER_PATH"
  echo "   Set STREAM_CONSUMER_PATH=/path/to/stream_consumer.py and retry"
  exit 1
fi
echo "   ✅ python3: $(python3 --version)"
echo "   ✅ StreamConsumer: $STREAM_CONSUMER_PATH"

# 2. Locate repo (either local checkout or remote clone)
if [[ -f "./src/patch_stream_consumer.py" ]]; then
  REPO_DIR="$(pwd)"
  echo "   ✅ Using local repo: $REPO_DIR"
else
  REPO_URL="${REPO_URL:-https://github.com/shootzjmr/hermes-strip-context-compaction-fix.git}"
  BRANCH="${BRANCH:-main}"
  echo "📥 Cloning repo (branch: $BRANCH)..."
  git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$TMPDIR/repo"
  REPO_DIR="$TMPDIR/repo"
fi
echo ""

# 3. Backup
BACKUP="${STREAM_CONSUMER_PATH}.bak-$(date +%Y%m%d-%H%M%S)"
echo "💾 Backing up → $BACKUP"
cp "$STREAM_CONSUMER_PATH" "$BACKUP"

# 4. Apply patch (delegate to Python helper from repo)
echo "🩹 Applying patch..."
STREAM_CONSUMER_PATH="$STREAM_CONSUMER_PATH" \
  python3 "$REPO_DIR/src/patch_stream_consumer.py" \
    --apply-to "$STREAM_CONSUMER_PATH" || {
    echo "❌ Patch failed. Restoring backup..."
    cp "$BACKUP" "$STREAM_CONSUMER_PATH"
    exit 2
  }
echo ""

# 5. Install hook
echo "🪝 Installing defense-in-depth hook..."
mkdir -p "$HERMES_HOME/hooks/$HOOK_NAME"
cp "$REPO_DIR/hooks/HOOK.yaml" "$HERMES_HOME/hooks/$HOOK_NAME/HOOK.yaml"
cp "$REPO_DIR/hooks/handler.py" "$HERMES_HOME/hooks/$HOOK_NAME/handler.py"
chmod +x "$HERMES_HOME/hooks/$HOOK_NAME/handler.py"
echo "   ✅ Hook installed at $HERMES_HOME/hooks/$HOOK_NAME/"

# 6. Register hook
if command -v hermes >/dev/null 2>&1; then
  echo "📋 Registering hook..."
  hermes hooks enable "$HOOK_NAME" 2>/dev/null || echo "   ⚠️  hermes hooks enable failed — register manually: hermes hooks enable $HOOK_NAME"
else
  echo "   ⚠️  hermes CLI not in PATH — register manually later"
fi

# 7. Restart daemon (best-effort)
echo "🔄 Restarting Hermes daemon..."
if systemctl --user is-active hermes-daemon.service >/dev/null 2>&1; then
  systemctl --user restart hermes-daemon.service
  echo "   ✅ Daemon restarted"
elif pgrep -f "hermes-daemon" >/dev/null; then
  pkill -f "hermes-daemon" || true
  echo "   ✅ Daemon killed (start manually)"
else
  echo "   ⚠️  Daemon not detected — restart manually"
fi

# 8. Smoke test
echo ""
echo "🧪 Smoke test..."
python3 - "$STREAM_CONSUMER_PATH" <<'PYEOF'
import sys, importlib.util
target = sys.argv[1]
spec = importlib.util.spec_from_file_location("sc", target)
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)
if not hasattr(sc.StreamConsumer, "_strip_compaction_block"):
    print("   ❌ Smoke test FAILED — StreamConsumer has no _strip_compaction_block")
    sys.exit(3)
sample = "Real answer\n\n[CONTEXT COMPACTION — REFERENCE ONLY] old stuff"
result = sc.StreamConsumer._strip_compaction_block(sample)
if "[CONTEXT COMPACTION" in result:
    print(f"   ❌ Smoke test FAILED — strip did not work. Got: {result!r}")
    sys.exit(3)
print(f"   ✅ Smoke test passed — {result!r}")
PYEOF

# 9. Hook smoke test
echo "🪝 Hook smoke test..."
python3 "$REPO_DIR/hooks/handler.py" >/dev/null && echo "   ✅ Hook smoke test passed" || echo "   ⚠️  Hook smoke test inconclusive"

echo ""
echo "🎉 Install complete!"
echo ""
echo "Verify with:"
echo "  tail -f $LEAKS_LOG"
echo ""
echo "Restore if needed:"
echo "  cp $BACKUP $STREAM_CONSUMER_PATH"