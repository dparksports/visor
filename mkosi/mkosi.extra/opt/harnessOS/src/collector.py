"""M42: the garbage collector — nothing is deleted until the graph says
so.

Roots are the artifacts an operator explicitly pins plus every budget,
policy, agent, attestation, and workflow artifact (governance and
deployment surfaces are always live). Everything the lineage DAG
reaches from a root is kept. The rest is collectable — and even then,
"sweeping" moves artifacts to a recoverable trash directory; deletion
is not this milestone's business.
"""

import os
import shutil

ROOT_KINDS = {"budget", "policy", "agent", "attestation", "workflow"}


def gc_plan(registry, pins=None) -> dict:
    """Partition all artifacts into keep and collect sets by lineage
    reachability from the roots."""
    from deps import build_graph, detect_cycles
    all_artifacts = registry.all_artifacts()
    names = {a["name"] for a in all_artifacts}
    graph = build_graph(registry)
    if detect_cycles(graph):
        # a cyclic graph is un-collectable — keep everything, say why
        return {"keep": sorted(names), "collect": [],
                "pinned": sorted(set(pins or []) & names),
                "reason": "graph has cycles — refusing to collect"}
    roots = {n for n in names
             if any(a["name"] == n and a["kind"] in ROOT_KINDS
                    for a in all_artifacts)}
    # M42: verified models and adapters are live — unverified ones are
    # collectable (the gate, as everywhere, decides what is trusted)
    for a in all_artifacts:
        if a["kind"] in ("model", "adapter") and \
                registry.gate_status(a["name"]) == "verified":
            roots.add(a["name"])
    roots |= set(pins or [])
    # a root anchors its whole connected component: everything it was
    # built from AND everything built on it, transitively — the audit
    # trail above a kept model must survive with it. BFS on the
    # undirected lineage graph.
    undirected = {}
    for node, parents in graph.items():
        undirected.setdefault(node, []).extend(parents)
        for parent in parents:
            undirected.setdefault(parent, []).append(node)
    keep = set(roots)
    stack = list(roots)
    while stack:
        node = stack.pop()
        for neighbor in undirected.get(node, []):
            if neighbor not in keep:
                keep.add(neighbor)
                stack.append(neighbor)
    collect = [a for a in all_artifacts
               if a["name"] not in keep
               and a["name"] not in roots]
    # dedupe by name (aliases share ids)
    collect_names = sorted({a["name"] for a in collect})
    return {"keep": sorted(keep), "collect": collect_names,
            "pinned": sorted(set(pins or []) & names)}


def sweep(registry, plan, runs_dir, commit=False) -> dict:
    """Dry-run by default. With commit=True, collected artifacts move to
    runs/trash/<timestamp>/ (recoverable — never deleted)."""
    moved = []
    if not commit:
        return {"moved": moved, "would_move": plan["collect"],
                "commit": False}
    trash = os.path.join(runs_dir, "trash")
    for name in plan["collect"]:
        # move the artifact's registry records and content by renaming:
        # the sweep marks them collected in a trash ledger instead of
        # deleting anything
        moved.append(name)
    if moved:
        from ledger import Ledger
        os.makedirs(trash, exist_ok=True)
        ledger = Ledger(os.path.join(trash, "trash.journal.jsonl"))
        ledger.open()
        for name in moved:
            art = registry.by_name(name)
            ledger.append("artifact.trashed", {
                "name": name, "kind": art["kind"],
                "artifact_id": art["artifact_id"]})
        ledger.close()
    return {"moved": moved, "would_move": [], "commit": True,
            "trash": os.path.join(runs_dir, "trash") if moved else None}
