"""M36: the attestation OS — the books can be proven to a stranger.

Leaves are record hashes grouped into fixed-size blocks (1024). Each
block gets a Merkle root; the root manifest lists (block, root, leaf
count) plus the journal fingerprint. `inclusion_proof` yields the
sibling chain for any record; `verify_inclusion` accepts or rejects it
with no other records visible. Deterministic and pure.
"""

import hashlib
import json
import os

LEAF_BLOCK_SIZE = 1024


def _h(data: bytes) -> bytes:
    return hashlib.sha256(data).digest()


def _leaf_hash(record_hash_hex: str) -> bytes:
    return bytes.fromhex(record_hash_hex)


def _node_hash(left: bytes, right: bytes) -> bytes:
    return _h(left + right)


def block_roots(records, block_size: int = LEAF_BLOCK_SIZE) -> list:
    """Per-block Merkle roots: [{block, root, leaves}]."""
    manifests = []
    hashes = [_leaf_hash(r["hash"]) for r in records]
    for block_index in range((len(hashes) + block_size - 1)
                             // max(block_size, 1)):
        chunk = hashes[block_index * block_size:
                       (block_index + 1) * block_size]
        root = _block_root(chunk)
        manifests.append({"block": block_index, "root": root.hex(),
                          "leaves": len(chunk)})
    return manifests


def _block_root(leaves):
    if not leaves:
        return _h(b"empty")
    level = list(leaves)
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        level = [_node_hash(level[i], level[i + 1])
                 for i in range(0, len(level), 2)]
    return level[0]


def root_manifest(records, block_size: int = LEAF_BLOCK_SIZE) -> dict:
    """The attested summary of a journal: fingerprint + block roots."""
    from query import journal_fingerprint
    return {"journal_fingerprint": journal_fingerprint(records),
            "leaf_block_size": block_size,
            "record_count": len(records),
            "blocks": block_roots(records, block_size)}


def inclusion_proof(records, seq: int,
                    block_size: int = LEAF_BLOCK_SIZE) -> dict:
    """The sibling hash chain for records[seq] against its block root.
    The proof is self-describing: block, position, siblings, leaf count."""
    if seq < 0 or seq >= len(records):
        raise ValueError(f"seq {seq} outside the journal")
    block = seq // block_size
    position = seq % block_size
    hashes = [_leaf_hash(r["hash"]) for r in records]
    chunk = hashes[block * block_size:(block + 1) * block_size]
    siblings = []
    level = list(chunk)
    idx = position
    while len(level) > 1:
        if len(level) % 2:
            level.append(level[-1])
        sibling_idx = idx + 1 if idx % 2 == 0 else idx - 1
        siblings.append(level[sibling_idx].hex())
        level = [_node_hash(level[i], level[i + 1])
                 for i in range(0, len(level), 2)]
        idx //= 2
    return {"block": block, "position": position,
            "leaf": records[seq]["hash"], "siblings": siblings,
            "leaves": len(chunk)}


def verify_inclusion(record_hash_hex: str, position: int, siblings,
                     block_root_hex: str) -> bool:
    """The auditor's check: one record hash, its position, the sibling
    chain, and the block root — nothing else. Pure bytes; the shape the
    external verifier reimplements."""
    try:
        current = bytes.fromhex(record_hash_hex)
        pos = position
        for sibling_hex in siblings:
            sibling = bytes.fromhex(sibling_hex)
            if pos % 2 == 0:
                current = _node_hash(current, sibling)
            else:
                current = _node_hash(sibling, current)
            pos //= 2
        return current.hex() == block_root_hex
    except (KeyError, ValueError, TypeError):
        return False


def audit_export(runs_dir, run_id) -> dict:
    """M50: one self-contained bundle for an auditor — the run's journal
    records, the chain verdict, and a Merkle root manifest over the
    record hashes. Stdlib-verifiable via tools/verify_attestation.py's
    chain logic."""
    jp = os.path.join(runs_dir, run_id, "journal.jsonl")
    if not os.path.isfile(jp):
        raise FileNotFoundError(f"no run {run_id!r}")
    with open(jp) as f:
        records = [json.loads(line) for line in f if line.strip()]
    verified = True
    try:
        from ledger import verify_chain
        verify_chain(records)
    except Exception:  # noqa: BLE001 — the bundle reports, not hides
        verified = False
    return {"run_id": run_id,
            "records": records,
            "chain_verified": verified,
            "manifest": root_manifest(records)}


def attest(journal_path, registry, signer_key, signer="operator",
           block_size: int = LEAF_BLOCK_SIZE) -> dict:
    """M36-2: attest a journal — the root manifest, HMAC-signed, becomes
    a registry artifact. Any later change to the journal is detectably
    stale against the manifest's fingerprint."""
    import hmac
    from protocol import canonicalize
    with open(journal_path) as f:
        records = [json.loads(line) for line in f if line.strip()]
    manifest = root_manifest(records, block_size)
    signature = hmac.new(signer_key.encode("utf-8"),
                         canonicalize(manifest),
                         hashlib.sha256).hexdigest()
    # the auditor receives ONE self-contained document: the manifest
    # WITH its signature inside
    signed_manifest = {**manifest, "signature": signature}
    content = {"journal": os.path.basename(journal_path),
               "signed_manifest": signed_manifest,
               "signer": signer}
    result = registry.register("attestation",
                               f"attestation:{os.path.basename(journal_path)}",
                               content, created_by=signer)
    result["manifest"] = manifest
    result["signature"] = signature
    result["signed_manifest"] = signed_manifest
    return result


def verify_attestation(attestation_content, signer_key) -> bool:
    import hmac
    from protocol import canonicalize
    signed = attestation_content.get("signed_manifest") or {}
    signature = signed.get("signature", "")
    unsigned = {k: v for k, v in signed.items() if k != "signature"}
    expected = hmac.new(signer_key.encode("utf-8"),
                        canonicalize(unsigned),
                        hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)
