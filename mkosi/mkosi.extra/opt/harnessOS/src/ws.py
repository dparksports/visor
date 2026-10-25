"""M43: the workspace diff — a run's side effects as comparable data.

`workspace_manifest` hashes every file in a run's workspace; `ws_diff`
compares two manifests into added/removed/changed. Pure, total, and
derived from disk only.
"""

import hashlib
import os


def workspace_manifest(runs_dir, run_id) -> dict:
    ws = os.path.join(runs_dir, run_id, "workspace")
    manifest = {}
    if not os.path.isdir(ws):
        return manifest
    for base, dirs, files in os.walk(ws):
        dirs[:] = [d for d in dirs if d not in ("artifacts",)]
        for name in files:
            full = os.path.join(base, name)
            rel = os.path.relpath(full, ws)
            digest = hashlib.sha256(open(full, "rb").read()).hexdigest()
            manifest[rel] = "sha256:" + digest
    return manifest


def ws_diff(a, b) -> dict:
    added = sorted(set(b) - set(a))
    removed = sorted(set(a) - set(b))
    changed = sorted(p for p in set(a) & set(b) if a[p] != b[p])
    return {"added": added, "removed": removed, "changed": changed,
            "same": len(a) == len(b) and not added and not removed
            and not changed}
