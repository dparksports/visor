"""Append-only hash-chained journal. Frozen contract: SPEC.md.

Durability (SPEC v1): an append that returns is durable (fsync before
return). Durability (SPEC v3, edge profile): a ledger opened with
durability="window" batches fsyncs — records are durable within window_ms,
and any append(sync=True) flushes everything before it returns. The
unsynced tail of a window ledger is expected to be lost on power cut; the
torn-tail repair on open is the normal path, not an anomaly.

open() tolerates a torn trailing line (crash mid-write) by truncating to the
last good offset, then verifies the chain — an invalid journal is never
appended to.

Portability (SPEC v3): the cross-process advisory lock is fcntl where it
exists. On hosts without fcntl (win32) the no-op lock is only sound under
the edge profile's single-writer contract — one process owns one journal;
the in-process threading.Lock still serializes threads.
"""

import hashlib
import json
import os
import threading
import time
from datetime import datetime, timezone

from protocol import (GENESIS_PREV, JOURNAL_SNAPSHOT, PROTOCOL_VERSION,
                      redact,
                      record_hash, validate_record)

try:
    import fcntl

    def _lock_fd(fd) -> None:
        fcntl.flock(fd, fcntl.LOCK_EX)

    def _unlock_fd(fd) -> None:
        fcntl.flock(fd, fcntl.LOCK_UN)
except ImportError:  # win32: byte-range lock — see module docstring
    import msvcrt

    # POSIX flock is ADVISORY — bystander readers are never blocked.
    # win32 byte-range locks are MANDATORY, so the mutex byte lives
    # beyond EOF: writers contend on it, readers of [0, size) never
    # touch it. (Journals are compacted long before 1 GiB; even past
    # it, the lock stays a correct mutex — only that byte is guarded.)
    _LOCK_BYTE = 0x4000_0000

    def _lock_fd(fd) -> None:
        os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_LOCK, 1)

    def _unlock_fd(fd) -> None:
        os.lseek(fd, _LOCK_BYTE, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)


class ChainError(Exception):
    """Journal integrity violation; carries the offending seq."""


class LogicalClock:
    """Deterministic clock for canned runs: base epoch + seq*1000 ms.

    Bind to a ledger after open so ts is derived from the record's seq;
    falls back to an internal counter when unbound.
    """

    def __init__(self, base_ms: int):
        self.base_ms = base_ms
        self._ledger = None
        self._n = 0

    def bind(self, ledger) -> None:
        self._ledger = ledger

    def __call__(self) -> str:
        if self._ledger is not None:
            n = len(self._ledger.records)
        else:
            n = self._n
            self._n += 1
        return datetime.fromtimestamp(
            self.base_ms / 1000.0 + n, tz=timezone.utc
        ).isoformat()


def wall_clock() -> str:
    return datetime.now(timezone.utc).isoformat()


class Ledger:
    def __init__(self, path: str, clock=None, durability: str = "fsync",
                 window_ms: float = 50.0):
        self.path = path
        self.clock = clock or wall_clock
        self.fd = None
        self.records = []
        self._known_size = 0
        if durability not in ("fsync", "window"):
            raise ValueError(f"unknown durability mode: {durability!r}")
        self._durability = durability
        self._window_ms = float(window_ms)
        self._unsynced = 0     # appends written but not yet fsynced
        self._last_sync = time.monotonic()
        # Internal serialization: open/reload/append race each other when
        # several threads share one Ledger (lazy open from readers while a
        # writer appends). Without this, a concurrent _load duplicates or
        # drops records from the in-memory view and the chain diverges
        # from the file.
        self._lock = threading.Lock()

    def open(self) -> "Ledger":
        with self._lock:
            return self._open_locked()

    def _open_locked(self) -> "Ledger":
        if self.fd is not None:
            return self
        parent = os.path.dirname(os.path.abspath(self.path))
        os.makedirs(parent, exist_ok=True)
        # O_APPEND is load-bearing: multiple Ledger instances (and
        # processes) share one journal file — every write must
        # atomically land at EOF, never at a stale fd offset (which
        # would overwrite sibling records).
        # O_BINARY (win32) is load-bearing too: without it the CRT
        # translates \n -> \r\n on write and \r\n -> \n on read, so
        # byte offsets in _load diverge from the file and the chain
        # breaks. Found by running the suite on win32 (M51) — the
        # fcntl import had always crashed before this path could run.
        flags = os.O_RDWR | os.O_CREAT | os.O_APPEND
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        self.fd = os.open(self.path, flags, 0o644)
        try:
            self._load()
        except BaseException:
            # a failed open leaks no descriptor — on win32 a leaked
            # fd blocks file deletion; everywhere it holds a lock
            os.close(self.fd)
            self.fd = None
            raise
        return self

    def reload(self) -> "Ledger":
        """Re-read records from disk. Required before appending when other
        Ledger instances (or processes) may have appended — seq/prev must be
        derived from the file, never from a stale in-memory view."""
        with self._lock:
            self.records = []
            self._load()
        return self

    def close(self) -> None:
        with self._lock:
            if self.fd is not None:
                if self._unsynced:
                    os.fsync(self.fd)
                    self._unsynced = 0
                os.close(self.fd)
                self.fd = None
                # records stay readable after close: the scheduler
                # inspects a run's journal after the agent closes it

    def flush(self) -> int:
        """Make every appended record durable. Returns the durable seq + 1.
        Under durability="fsync" this is a no-op (already durable); under
        "window" it is the explicit boundary an operator or a fencing
        commit calls before trusting the journal."""
        with self._lock:
            if self.fd is not None and self._unsynced:
                os.fsync(self.fd)
                self._unsynced = 0
                self._last_sync = time.monotonic()
            return len(self.records)

    @property
    def cursor(self) -> int:
        """Resume cursor: number of durable records."""
        return len(self.records)

    @property
    def durable_seq(self) -> int:
        """Number of records guaranteed durable (the edge-profile resume
        cursor: anything past this may be lost to a power cut)."""
        with self._lock:
            return len(self.records) - self._unsynced

    def append(self, type: str, payload: dict, sync: bool = False) -> dict:
        with self._lock:
            if self.fd is None:
                raise ValueError("ledger is not open")
            # M22-4: secret-shaped strings are redacted on write, so the
            # journal — the system of record — can never hold a credential
            payload = redact(payload)
            # M29-3: cross-writer correctness. The advisory lock
            # serializes appends across processes; the size check makes a
            # stale in-memory view impossible — if anyone else extended
            # the file, seq/prev are re-derived from disk first.
            _lock_fd(self.fd)
            try:
                size = os.fstat(self.fd).st_size
                if size != self._known_size:
                    self._load()
                record = {
                    "v": PROTOCOL_VERSION,
                    "seq": len(self.records),
                    "ts": self.clock(),
                    "type": type,
                    "payload": payload,
                    "prev": self.records[-1]["hash"] if self.records
                    else GENESIS_PREV,
                }
                record["hash"] = record_hash(record)
                line = json.dumps(record, sort_keys=True,
                                  separators=(",", ":"),
                                  ensure_ascii=False) + "\n"

                # write-all: a short write must never silently truncate a
                # record — the torn-tail repair assumes whole missing lines
                data = memoryview(line.encode("utf-8"))
                while data:
                    written = os.write(self.fd, data)
                    data = data[written:]
                self.records.append(record)
                self._known_size = os.fstat(self.fd).st_size
                self._unsynced += 1
                # Durability policy: fsync mode keeps the v1 invariant
                # (every append durable on return); window mode batches —
                # sync=True (a fencing commit) or an expired window
                # flushes everything pending, including earlier appends.
                if sync or self._durability == "fsync" or (
                        self._durability == "window" and
                        time.monotonic() - self._last_sync >= self._window_ms):
                    os.fsync(self.fd)
                    self._unsynced = 0
                    self._last_sync = time.monotonic()
            finally:
                _unlock_fd(self.fd)
            return record

    def _load(self) -> None:
        """Parse the file into self.records. The caller holds self._lock.
        Always rebuilds the list from scratch, so concurrent open() calls
        converge on the same view instead of duplicating records."""
        self.records = []
        size = os.fstat(self.fd).st_size
        self._known_size = size
        self._unsynced = 0
        self._last_sync = time.monotonic()
        if size == 0:
            return
        os.lseek(self.fd, 0, os.SEEK_SET)  # reads always start at byte 0
        data = os.read(self.fd, size)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            # torn mid-codepoint: journals are ensure_ascii=false, so a
            # cut inside a multi-byte character is a NORMAL torn tail
            # (found by the M51 byte-granularity power-cut trials).
            # Repair to the last full line; verify_chain judges the rest.
            last_nl = data.rfind(b"\n")
            keep = last_nl + 1 if last_nl >= 0 else 0
            os.ftruncate(self.fd, keep)
            os.fsync(self.fd)
            text = data[:keep].decode("utf-8")
            print(f"[ledger] warning: truncated torn tail at offset "
                  f"{keep} (partial codepoint)", file=os.sys.stderr)
        offset = 0
        for line in text.split("\n"):
            if line == "":
                break
            try:
                self.records.append(json.loads(line))
            except json.JSONDecodeError:
                if offset + len(line.encode("utf-8")) >= size:
                    # torn tail: crash mid-write; truncate to last good
                    os.ftruncate(self.fd, offset)
                    os.fsync(self.fd)
                    print(f"[ledger] warning: truncated torn tail at "
                          f"offset {offset}", file=os.sys.stderr)
                    break
                raise ChainError(f"corrupt journal line at offset {offset}")
            offset += len(line.encode("utf-8")) + 1
        self._known_size = size
        verify_chain(self.records)

    @staticmethod
    def verify_file(path: str) -> None:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8")
        records = [json.loads(line) for line in text.split("\n") if line]
        verify_chain(records)


def verify_chain(records) -> None:
    prev = GENESIS_PREV
    for i, rec in enumerate(records):
        try:
            validate_record(rec)
        except ValueError as e:
            raise ChainError(f"envelope violation at seq {i}: {e}")
        if rec["seq"] != i:
            raise ChainError(f"bad seq numbering at {i}: got {rec['seq']}")
        if rec["prev"] != prev:
            raise ChainError(f"broken prev link at seq {i}")
        if record_hash(rec) != rec["hash"]:
            raise ChainError(f"hash mismatch at seq {i}")
        prev = rec["hash"]


def compact_journal(path: str, keep_tail: int = 1) -> dict:
    """M8-0: manage journal growth. Verify, archive records 0..N-keep_tail-1
    verbatim (a self-verifying chain segment), then rewrite the live file as
    a `journal.snapshot` record plus the re-chained tail. Nothing is lost:
    the archive digest is bound into the snapshot record. Offline operation —
    run while no Ledger instance holds the file open."""
    with open(path, "rb") as f:
        raw = f.read()
    lines = [l for l in raw.split(b"\n") if l.strip()]
    records = [json.loads(l) for l in lines]
    verify_chain(records)
    if len(records) <= keep_tail:
        return {"compacted": False, "records": len(records),
                "archived": 0, "archive": None}
    cut = len(records) - keep_tail
    archived_lines = lines[:cut]
    tail = records[cut:]
    n = 1
    archive_path = f"{path}.archive-{n}.jsonl"
    while os.path.exists(archive_path):
        n += 1
        archive_path = f"{path}.archive-{n}.jsonl"
    archive_bytes = b"\n".join(archived_lines) + b"\n"
    with open(archive_path, "wb") as f:
        f.write(archive_bytes)
    archive_digest = "sha256:" + hashlib.sha256(archive_bytes).hexdigest()
    last_archived = json.loads(archived_lines[-1])
    snapshot = {
        "v": PROTOCOL_VERSION, "seq": 0,
        "ts": wall_clock(), "type": JOURNAL_SNAPSHOT,
        "payload": {"covers_seq": last_archived["seq"],
                    "records": cut,
                    "archived_path": os.path.basename(archive_path),
                    "digest": archive_digest},
        "prev": GENESIS_PREV,
    }
    snapshot["hash"] = record_hash(snapshot)
    new_records = [snapshot]
    prev_hash = snapshot["hash"]
    for i, rec in enumerate(tail):
        new_rec = dict(rec)
        new_rec["seq"] = i + 1
        new_rec["prev"] = prev_hash
        new_rec["hash"] = record_hash(new_rec)
        prev_hash = new_rec["hash"]
        new_records.append(new_rec)
    tmp = path + ".new"
    with open(tmp, "wb") as f:
        for rec in new_records:
            f.write(json.dumps(rec, sort_keys=True, separators=(",", ":"),
                               ensure_ascii=False).encode("utf-8") + b"\n")
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return {"compacted": True, "records": len(new_records),
            "archived": cut, "archive": archive_path,
            "digest": archive_digest}
