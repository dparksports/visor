#!/bin/sh
# install_hooks.sh — put the tracked hooks into .git/hooks (which is not
# versioned). Idempotent.
cd "$(dirname "$0")/.."
for h in pre-push; do
  src="scripts/hooks/$h"
  [ -f "$src" ] || { echo "missing $src" >&2; exit 2; }
  cp "$src" ".git/hooks/$h" && chmod +x ".git/hooks/$h" && echo "installed: $h"
done
