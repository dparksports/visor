"""The registry: immutable, content-addressed, lineage-linked artifacts (M3).

Artifact ids are content addresses — `sha256:<hex>` of canonicalize({kind,
content}). Publishing is journaled (append-only, deduplicated); content lives
in the artifact store, the journal holds ids + lineage. Published content is
never mutated: its id is its identity.
"""

import hashlib
import hmac
import json
import os
import threading

from ledger import Ledger
from protocol import REGISTRY_PUBLISHED, canonicalize

ARTIFACT_KINDS = frozenset({
    "dataset", "arch_spec", "model", "adapter", "eval_suite", "eval_report",
    "router", "checkpoint", "skill", "fact", "rejected-claim", "workflow",
    "skill_package", "turn_cache", "model_policy", "workflow_cache",
    "policy", "agent", "agent_versions", "journal_index", "attestation",
    "budget", "retention",
})


class Registry:
    def __init__(self, runs_dir: str, signing_key: str = None):
        self.runs_dir = os.path.abspath(runs_dir)
        self.signing_key = signing_key
        os.makedirs(self.runs_dir, exist_ok=True)
        self.journal = Ledger(
            os.path.join(self.runs_dir, "registry.journal.jsonl"))
        self._lock = threading.Lock()
        self._open = False
        self._store_dir = os.path.join(self.runs_dir, "artifact-store")

    def _ensure_open(self):
        if not self._open:
            self.journal.open()
            self._open = True

    def close(self):
        """Release the journal fd; the next register reopens lazily.
        Records stay readable in memory after close (Ledger contract)."""
        if self._open:
            self.journal.close()
            self._open = False

    @staticmethod
    def artifact_id(kind: str, content) -> str:
        body = hashlib.sha256(
            canonicalize({"kind": kind, "content": content})).hexdigest()
        return f"sha256:{body}"

    def _store_path(self, artifact_id: str) -> str:
        return os.path.join(self._store_dir,
                            artifact_id.replace(":", "_") + ".json")

    def _write_content(self, artifact_id: str, content) -> None:
        os.makedirs(self._store_dir, exist_ok=True)
        path = self._store_path(artifact_id)
        if not os.path.exists(path):  # content-addressed: identical is identical
            with open(path, "w") as f:
                f.write(canonicalize(content).decode("utf-8"))

    def _validate_gate(self, kind: str, content, gate) -> None:
        """Publish-time validation. Routers may only reference verified
        models. Adapters must declare a suite that includes a regression
        check on the parent's training dataset — the catastrophic-forgetting
        gate."""
        if kind == "router":
            refs = [rule.get("model_name")
                    for rule in (content or {}).get("rules", [])]
            if content.get("default"):
                refs.append(content["default"])
            for ref in refs:
                if self.by_name(ref) is None or \
                        self.gate_status(ref) != "verified":
                    raise ValueError(
                        f"router references non-verified model {ref!r}")
            return
        if kind != "adapter" or not gate or not gate.get("suite_name"):
            return
        suite = self.by_name(gate["suite_name"])
        if suite is None or suite["kind"] != "eval_suite":
            raise ValueError(f"adapter gate suite {gate['suite_name']!r} "
                             f"not found")
        parent_id = (content or {}).get("parent_id")
        parent = self.by_id(parent_id) if parent_id else None
        if parent is None:
            raise ValueError("adapter content must reference its parent_id")
        parent_dataset = parent["content"].get("dataset_name")
        checks = suite["content"].get("checks", [])
        if parent_dataset and not any(c.get("dataset_name") == parent_dataset
                                      for c in checks):
            raise ValueError(
                f"adapter gate suite lacks a regression check on the "
                f"parent's training dataset {parent_dataset!r}")

    def _all_records(self) -> list:
        """Re-read the registry journal from disk on every read: multiple
        Registry instances (tests, RunManager, workers) share one file, and
        the file — not any instance's memory — is the truth.

        O10: a read racing another instance's append can see a torn final
        line (the write hasn't finished). Only a torn LAST line is skipped;
        a mid-file parse error still raises, because that is real
        corruption, not concurrency. Readers never truncate — crash repair
        belongs to the writer's own Ledger."""
        self._ensure_open()
        with open(self.journal.path) as f:
            lines = f.readlines()
        records = []
        for i, line in enumerate(lines):
            if not line.strip():
                continue
            try:
                records.append(json.loads(line))
            except json.JSONDecodeError:
                if i == len(lines) - 1:
                    break
                raise
        return records

    def register(self, kind: str, name: str, content, created_by: str,
                 parents=None, gate=None) -> dict:
        if kind not in ARTIFACT_KINDS:
            raise ValueError(f"unknown artifact kind: {kind!r}")
        if kind == "policy":
            # M25-2: a policy pack proves itself at birth — publication
            # runs the pack's own test vectors and refuses a failing pack
            from policy import validate_pack
            validate_pack(content)
        if kind == "agent":
            # M32-0: structural validation here; scenario PROOF happens
            # at deployment (agents.deploy)
            from agents import validate_agent
            validate_agent(content)
        self._validate_gate(kind, content, gate)
        with self._lock:
            self._ensure_open()
            self.journal.reload()  # seq/prev come from the file, not memory
            artifact_id = self.artifact_id(kind, content)
            for rec in self._all_records():
                payload = rec["payload"]
                if payload["artifact_id"] == artifact_id \
                        and payload["name"] == name:
                    return {"artifact_id": artifact_id, "deduped": True}
            self._write_content(artifact_id, content)
            self.journal.append(REGISTRY_PUBLISHED, {
                "artifact_id": artifact_id,
                "kind": kind,
                "name": name,
                "lineage": {"parents": list(parents or []),
                            "created_by": created_by},
                "gate": gate,
            })
            return {"artifact_id": artifact_id, "deduped": False}

    def _record_for(self, artifact_id: str, name: str = None):
        best = None
        for rec in self._all_records():
            payload = rec["payload"]
            if payload["artifact_id"] != artifact_id:
                continue
            if name is not None and payload["name"] != name:
                continue
            best = rec
        return best

    def _read_content(self, artifact_id: str):
        with open(self._store_path(artifact_id)) as f:
            return json.load(f)

    def by_id(self, artifact_id: str) -> dict:
        rec = self._record_for(artifact_id)
        if rec is None:
            return None
        payload = rec["payload"]
        content = self._read_content(artifact_id)
        return {"artifact_id": artifact_id, "kind": payload["kind"],
                "name": payload["name"], "content": content,
                "lineage": payload["lineage"], "gate": payload["gate"]}

    def gate_status(self, name: str) -> str:
        """'verified' iff the artifact declares a gate and its latest matching
        eval report passed; anything else is 'quarantined' (or 'unknown')."""
        art = self.by_name(name)
        if art is None:
            return "unknown"
        gate = art.get("gate") or {}
        suite_name = gate.get("suite_name")
        if not suite_name:
            return "quarantined"
        model_id = art["artifact_id"]
        latest = None
        for rec in self._all_records():
            payload = rec["payload"]
            if payload.get("kind") != "fact":
                continue
            content = self._read_content(payload["artifact_id"])
            if content.get("claim_kind") == "model-gate" \
                    and content.get("model_id") == model_id \
                    and content.get("suite_name") == suite_name:
                latest = content
        if latest is not None and latest.get("passed"):
            return "verified"
        return "quarantined"

    def by_name(self, name: str) -> dict:
        found = None
        for rec in self._all_records():
            if rec["payload"]["name"] == name:
                found = rec
        if found is None:
            return None
        return self.by_id(found["payload"]["artifact_id"])

    def fact_for_claim(self, claim_id: str):
        """M5-5: the verified-fact artifact for a claim id, if any."""
        for art in self.all("fact"):
            if art["content"].get("claim_id") == claim_id:
                return art
        return None

    def rejection_for_claim(self, claim_id: str):
        """M5-5: a prior rejection for a claim id blocks re-verification."""
        for art in self.all("rejected-claim"):
            if art["content"].get("claim_id") == claim_id:
                return art
        return None

    def install_package(self, package: dict, installer_run_id: str) -> dict:
        """M6-2 + M9-5: checksum-verified, signature-enforced installation."""
        if not isinstance(package, dict):
            raise ValueError("package must be an object")
        if self.signing_key:
            sig = package.get("signature", "")
            body = {k: v for k, v in package.items() if k != "signature"}
            expected = "hmac:" + hmac.new(
                self.signing_key.encode(),
                canonicalize(body), hashlib.sha256).hexdigest()
            if not sig or not hmac.compare_digest(
                    sig, expected):
                raise ValueError("package signature mismatch or missing")
        if not isinstance(package, dict):
            raise ValueError("package must be an object")
        skill_name = package.get("skill_name")
        skill = package.get("skill")
        checksum = package.get("checksum")
        if not isinstance(skill_name, str) or not skill_name:
            raise ValueError("package requires skill_name")
        if not isinstance(skill, dict):
            raise ValueError("package requires skill content")
        if not isinstance(checksum, str) or not checksum:
            raise ValueError("package requires a checksum")
        actual = "sha256:" + hashlib.sha256(
            canonicalize(skill)).hexdigest()
        if actual != checksum:
            raise ValueError(f"package checksum mismatch: declared "
                             f"{checksum!r}, content hashes to {actual!r}")
        result = self.register("skill", skill_name, skill,
                               created_by=installer_run_id)
        pkg = self.register(
            "skill_package", f"{skill_name}-{package.get('version', '1.0')}",
            package, created_by=installer_run_id,
            parents=[result["artifact_id"]])
        return {"skill_id": result["artifact_id"],
                "deduped": result["deduped"],
                "package_id": pkg["artifact_id"]}

    def export_package(self, skill_name: str) -> dict:
        art = self.by_name(skill_name)
        if art is None or art["kind"] != "skill":
            raise ValueError(f"unknown skill {skill_name!r}")
        return {"skill_name": skill_name, "version": "1.0",
                "checksum": "sha256:" + hashlib.sha256(
                    canonicalize(art["content"])).hexdigest(),
                "skill": art["content"]}

    def search(self, q, kind=None) -> list:
        """M49: find artifacts by name/kind substring and content
        substring, deterministic order (kind, name)."""
        q_lower = q.lower()
        out = []
        for art in self.all_artifacts():
            if kind and art["kind"] != kind:
                continue
            if q_lower in art["name"].lower() or \
                    q_lower in json.dumps(art["content"],
                                          default=str).lower():
                out.append({"name": art["name"], "kind": art["kind"],
                            "artifact_id": art["artifact_id"]})
        return sorted(out, key=lambda a: (a["kind"], a["name"]))

    def all_artifacts(self) -> list:
        """Every published artifact, one entry per (name, artifact_id)
        pair — the full universe for graph queries."""
        out = []
        seen = set()
        for rec in self._all_records():
            payload = rec["payload"]
            key = (payload["artifact_id"], payload["name"])
            if key in seen:
                continue
            seen.add(key)
            art = self.by_id(payload["artifact_id"])
            if art is not None:
                out.append(art)
        return out

    def all(self, kind: str) -> list:
        """One entry per published NAME. Content addressing means identical
        content shares one artifact id (two names may alias the same weights);
        names are the user-facing identity, so each gets its own entry."""
        out = []
        seen_names = set()
        for rec in self._all_records():
            payload = rec["payload"]
            if payload["kind"] != kind or payload["name"] in seen_names:
                continue
            seen_names.add(payload["name"])
            art = self.by_id(payload["artifact_id"])
            if art is None:
                continue
            out.append({"artifact_id": payload["artifact_id"],
                        "kind": kind, "name": payload["name"],
                        "content": art["content"],
                        "lineage": payload["lineage"],
                        "gate": payload["gate"]})
        return out
