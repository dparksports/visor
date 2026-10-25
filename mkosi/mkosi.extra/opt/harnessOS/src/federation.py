"""The federation protocol (M13): independent harnessOS instances exchange
verified facts and packaged skills via a shared gossip directory.

Each instance writes its public artifacts (facts, skills) to a shared
federation directory. Other instances scan the directory and import new
artifacts. The protocol is eventual-consistency gossip: no coordinator,
no locks — each instance is autonomous and merges what it sees.
"""

import json
import os
import shutil

from ledger import verify_chain
from protocol import canonicalize


class Federation:
    def __init__(self, local_runs_dir: str, gossip_dir: str,
                 instance_name: str):
        self.local_dir = os.path.abspath(local_runs_dir)
        self.gossip_dir = os.path.abspath(gossip_dir)
        self.instance_name = instance_name
        os.makedirs(self.gossip_dir, exist_ok=True)
        self._inbox = os.path.join(self.gossip_dir, instance_name)
        os.makedirs(self._inbox, exist_ok=True)

    def _stamp(self, content: dict) -> dict:
        """M31-0: learning artifacts carry their provenance — the node
        that published, when, and the content checksum so a peer can
        detect tampering before trusting anything."""
        import hashlib
        from datetime import datetime, timezone
        stamped = dict(content)
        stamped["provenance"] = {
            "node": self.instance_name,
            "published_at": datetime.now(timezone.utc).isoformat()}
        stamped["content_sha256"] = "sha256:" + hashlib.sha256(
            canonicalize(
                {k: v for k, v in stamped.items()
                 if k != "content_sha256"})).hexdigest()
        return stamped

    def publish_fact(self, fact_content: dict) -> str:
        """Publish a verified fact to the federation for other instances."""
        cid = fact_content.get("claim_id", "unknown")
        payload = {"instance": self.instance_name, "kind": "fact",
                   "claim_id": cid, "content": self._stamp(fact_content)}
        # content ids contain ':' (sha256:...) — illegal in win32 filenames
        # (NTFS reads it as an alternate-data-stream separator and the
        # bytes vanish into a stream nothing reads). M51: sanitize.
        safe_cid = cid.replace(":", "-")[:24]
        path = os.path.join(self._inbox, f"fact-{safe_cid}.json")
        with open(path, "w") as f:
            json.dump(payload, f, sort_keys=True)
        return path

    def publish_skill(self, skill_name: str, skill_content: dict) -> str:
        """Publish a skill for other instances to install."""
        payload = {"instance": self.instance_name, "kind": "skill",
                   "skill_name": skill_name,
                   "content": self._stamp(skill_content)}
        safe_name = str(skill_name).replace(":", "-")
        path = os.path.join(self._inbox, f"skill-{safe_name}.json")
        with open(path, "w") as f:
            json.dump(payload, f, sort_keys=True)
        return path

    def scan(self) -> list:
        """Scan the gossip directory for artifacts from other instances."""
        results = []
        if not os.path.isdir(self.gossip_dir):
            return results
        for name in sorted(os.listdir(self.gossip_dir)):
            peer_dir = os.path.join(self.gossip_dir, name)
            if not os.path.isdir(peer_dir) or name == self.instance_name:
                continue
            for fname in sorted(os.listdir(peer_dir)):
                if not fname.endswith(".json"):
                    continue
                path = os.path.join(peer_dir, fname)
                try:
                    with open(path) as f:
                        data = json.load(f)
                    results.append(data)
                except (json.JSONDecodeError, OSError):
                    continue
        return results

    def _verify_checksum(self, content: dict, ref: str, refusals: list):
        """M31-1: an arrival that cannot prove its own integrity is
        refused, with the refusal registered as evidence."""
        import hashlib
        expected = content.get("content_sha256")
        if not expected:
            refusals.append({"ref": ref,
                             "reason": "no content checksum — "
                                       "unverifiable arrival"})
            return False
        actual = "sha256:" + hashlib.sha256(canonicalize(
            {k: v for k, v in content.items()
             if k != "content_sha256"})).hexdigest()
        if actual != expected:
            refusals.append({"ref": ref,
                             "reason": "content checksum mismatch — "
                                       "tampered or corrupted in transit"})
            return False
        return True

    def _record_refusal(self, registry, ref: str, reason: str,
                        instance: str) -> None:
        registry.register(
            "rejected-claim", f"rejected-import:{ref[:40]}",
            {"claim_id": f"import:{ref[:40]}", "source_ref": ref,
             "method": "federation-arrival-check",
             "instance": instance, "reason": reason},
            created_by=f"federation:{instance}")

    def import_facts(self, registry) -> int:
        """M31-1: import facts from other instances — but never on
        trust. An arrival proves its checksum locally; anything else is
        quarantined as a registered rejection."""
        imported = 0
        refusals = []
        for item in self.scan():
            if item.get("kind") != "fact":
                continue
            cid = item.get("claim_id", "")
            ref = f"fact:{cid[:24]}"
            existing = registry.fact_for_claim(cid)
            if existing is not None:
                continue
            content = item.get("content", {})
            if not self._verify_checksum(content, ref, refusals):
                for refusal in refusals[-1:]:
                    self._record_refusal(registry, ref, refusal["reason"],
                                         item.get("instance", "?"))
                continue
            registry.register(
                "fact", f"federated-fact:{cid[:24]}", content,
                created_by=f"federation:{item.get('instance', '?')}")
            imported += 1
        self.last_refusals = refusals
        return imported

    def import_skills(self, registry) -> int:
        """M31-1: import skills from other instances — proven locally:
        checksum first, then a coverage dry-run where every inner intent
        must pass the monitor under the skill's own declared
        capabilities. Incoherent arrivals are refused, not installed."""
        imported = 0
        refusals = []
        for item in self.scan():
            if item.get("kind") != "skill":
                continue
            name = item.get("skill_name", "")
            ref = f"skill:{name}"
            if registry.by_name(name) is not None:
                continue
            content = item.get("content", {})
            if not self._verify_checksum(content, ref, refusals):
                self._record_refusal(registry, ref, refusals[-1]["reason"],
                                     item.get("instance", "?"))
                continue
            from monitor import decide
            caps = content.get("required_capabilities") or {}
            incoherent = []
            for step in content.get("steps", []):
                intent = step.get("intent")
                if intent is None:
                    continue
                result = decide(intent, caps)
                if result["decision"] != "admit":
                    incoherent.append(
                        f"{intent.get('kind')}: {result['reason']}")
            if incoherent:
                reason = ("skill's own capabilities cannot cover its "
                          "steps: " + "; ".join(incoherent[:2]))
                refusals.append({"ref": ref, "reason": reason})
                self._record_refusal(registry, ref, reason,
                                     item.get("instance", "?"))
                continue
            registry.register("skill", name, content,
                              created_by=f"federation:{item.get('instance', '?')}")
            imported += 1
        self.last_refusals = refusals
        return imported
