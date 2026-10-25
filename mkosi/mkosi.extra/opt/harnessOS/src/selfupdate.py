"""Self-update as a governed effect (SPEC v3, M51).

The OS updating itself is the most dangerous effect a node can execute,
so it goes through the same door as everything else: an `update.apply`
intent, gated by `allow_update`, NON-idempotent (fenced — see fencing.py),
executed as an A/B slot flip with a journaled receipt and a rollback path.
The migration harness (M8) runs on boot inside the attestation framework;
this module is the effect side: which slot is active, what version it
holds, and how to flip back.

Slot state is one JSON file; flips are journaled by the caller (the agent
journals update.applied / update.rolled_back around the effect, exactly
like every other receipt).
"""

import json
import os
import re

_VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]*$")


def validate_manifest(manifest) -> str:
    """'' when the manifest is well-formed, else the reason. Pure."""
    if not isinstance(manifest, dict):
        return "manifest must be an object"
    version = manifest.get("version")
    if not isinstance(version, str) or not _VERSION_RE.match(version):
        return "manifest.version must be a sane version string"
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        return "manifest requires a non-empty artifacts list"
    for art in artifacts:
        if not isinstance(art, dict) or \
                not isinstance(art.get("name"), str) or not art.get("name"):
            return "each artifact requires a name"
        sha = art.get("sha256")
        if not isinstance(sha, str) or not re.fullmatch(
                r"[0-9a-f]{64}", sha):
            return f"artifact {art.get('name')!r} requires a hex sha256"
    return ""


def _load(state_path: str) -> dict:
    if os.path.exists(state_path):
        with open(state_path) as f:
            return json.load(f)
    return {"active": "A", "versions": {"A": None, "B": None}}


def _save(state_path: str, state: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
    with open(state_path, "w") as f:
        json.dump(state, f, sort_keys=True)


def apply_update(state_path: str, manifest: dict) -> dict:
    """Flip to the inactive slot and stamp it with the manifest version.
    The previously active slot is kept verbatim — that IS the rollback."""
    err = validate_manifest(manifest)
    if err:
        return {"kind": "update_apply", "error": err}
    state = _load(state_path)
    target = "B" if state["active"] == "A" else "A"
    state["versions"][target] = manifest["version"]
    state["active"] = target
    _save(state_path, state)
    return {"kind": "update_apply", "version": manifest["version"],
            "slot": target, "previous_slot": "A" if target == "B" else "B",
            "rollback": "A" if target == "B" else "B"}


def rollback(state_path: str) -> dict:
    """Flip back to the inactive slot. The old slot's version stays
    recorded — rolling back does not erase history."""
    state = _load(state_path)
    target = "B" if state["active"] == "A" else "A"
    state["active"] = target
    _save(state_path, state)
    return {"kind": "update_rollback", "slot": target,
            "version": state["versions"].get(target)}


def active_slot(state_path: str) -> dict:
    state = _load(state_path)
    return {"slot": state["active"],
            "version": state["versions"].get(state["active"])}
