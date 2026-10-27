#!/bin/sh
# publish_release.sh — ship the locally verified build to a rolling GitHub
# Release (rig-latest). Release assets do not consume the Actions artifact
# quota, so this channel survives CI outages and billing blocks; rig users
# fetch it via scripts/rig_session.sh (release first, CI artifacts second).
#
# Prereqs: build/session/local-* + a green build/local-verify.log
# (the script refuses to publish an unwitnessed build).
set -eu
cd "$(dirname "$0")/.."
S=build/session
for f in "$S/local-visor-g2.img" "$S/local-vmlinuz" "$S/local-initrd"; do
  [ -f "$f" ] || { echo "missing $f (run scripts/wsl_setup.sh)" >&2; exit 2; }
done
grep -aq "LOCAL VERIFY: PASS" build/local-verify.log \
  || { echo "refusing: build/local-verify.log has no PASS - witness the build first" >&2; exit 2; }

command -v gh >/dev/null 2>&1 || { echo "gh not installed" >&2; exit 2; }

echo "compressing image (release assets cap at 2 GiB per file)..."
rm -f "$S/local-visor-g2.img.gz"
gzip -c "$S/local-visor-g2.img" > "$S/local-visor-g2.img.gz"
SZ=$(wc -c <"$S/local-visor-g2.img.gz")
echo "gz size: $((SZ / 1048576)) MiB"
[ "$SZ" -lt 2147483648 ] || { echo "still over the 2 GiB asset cap - split needed" >&2; exit 1; }

COMMIT=$(git rev-parse --short HEAD)
DATE=$(date -u +%Y-%m-%dT%H:%MZ)
BUDGET=$(grep -ao 'in-use: [0-9]* MiB' build/local-verify.log | tail -1)
NOTES=$(mktemp)
{
  echo "Rolling locally verified build of visorOS."
  echo ""
  echo "- commit: $COMMIT ($DATE)"
  echo "- verify: marker boot + live smoke PASS ($BUDGET)"
  echo "- built by: local CI (WSL2 mkosi), witnessed by scripts/local_verify.sh"
  echo ""
  echo "Assets: local-visor-g2.img.gz (gunzip to visor-g2.img), local-vmlinuz, local-initrd."
  echo "Rig users: scripts/rig_session.sh picks this release up automatically."
} > "$NOTES"

gh release delete rig-latest --yes 2>/dev/null || true
gh release create rig-latest \
  "$S/local-visor-g2.img.gz" "$S/local-vmlinuz" "$S/local-initrd" \
  --title "rig-latest ($COMMIT)" --notes-file "$NOTES" --prerelease
rm -f "$NOTES"
echo "RELEASE PUBLISHED: rig-latest @ $COMMIT"
