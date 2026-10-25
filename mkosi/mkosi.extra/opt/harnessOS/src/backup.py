"""Backup and restore (M8-1): a namespace survives the machine.

A backup is a directory containing the copied namespace tree plus a
MANIFEST.json listing every file with its sha256 and size. Derived caches
(memory index) are excluded — they rebuild on demand. Restore is
all-or-nothing: every file is hash-verified before anything is copied.
"""

import hashlib
import json
import os
import shutil

EXCLUDED = {"memory-index.json"}


def _hash_file(path: str) -> str:
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def backup_namespace(src: str, dest_parent: str) -> dict:
    ts = "latest"
    bdir = os.path.join(dest_parent, f"harnessos-backup-{ts}")
    if os.path.exists(bdir):
        n = 2
        while os.path.exists(f"{bdir}-{n}"):
            n += 1
        bdir = f"{bdir}-{n}"
    entries = []
    for root, dirs, files in os.walk(src):
        # never back up the backups directory into itself
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "backups")]
        for name in files:
            if name in EXCLUDED:
                continue
            src_path = os.path.join(root, name)
            rel = os.path.relpath(src_path, src)
            digest = _hash_file(src_path)
            entries.append({"path": rel, "sha256": digest,
                            "size": os.path.getsize(src_path)})
            dst_path = os.path.join(bdir, rel)
            os.makedirs(os.path.dirname(dst_path), exist_ok=True)
            shutil.copy2(src_path, dst_path)
    manifest = {"files": entries, "source": os.path.abspath(src)}
    with open(os.path.join(bdir, "MANIFEST.json"), "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True)
    return {"backup_dir": bdir, "files": len(entries)}


def restore_namespace(backup_dir: str, dest: str) -> dict:
    manifest_path = os.path.join(backup_dir, "MANIFEST.json")
    with open(manifest_path) as f:
        manifest = json.load(f)
    # verify everything before touching the destination
    for entry in manifest["files"]:
        path = os.path.join(backup_dir, entry["path"])
        if _hash_file(path) != entry["sha256"]:
            raise ValueError(f"backup corrupt: {entry['path']}")
    restored = []
    for entry in manifest["files"]:
        dst_path = os.path.join(dest, entry["path"])
        os.makedirs(os.path.dirname(dst_path), exist_ok=True)
        shutil.copy2(os.path.join(backup_dir, entry["path"]), dst_path)
        restored.append(entry["path"])
    return {"restored": len(restored), "dest": os.path.abspath(dest),
            "note": "derived caches rebuild on demand"}
