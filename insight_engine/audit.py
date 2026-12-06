"""Append-only JSONL audit trail, hash-chained so any edit or deleted line is detectable.

One record per run: input snapshot hashes (raw payloads archived content-addressed), config + playbook hashes,
data-quality results, model version + holdout scores, every finding's rules / evidence / model contributions,
the action it produced, the narrative mode (and the exact LLM prompt + response when used), output file hashes.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Iterator


def canonical(obj) -> bytes:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str).encode()


class AuditLog:
    def __init__(self, path: str | Path, snapshot_dir: str | Path | None = None) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.snap_dir = Path(snapshot_dir) if snapshot_dir else self.path.parent / "snapshots"

    def archive(self, raw: bytes) -> tuple[str, str]:
        """Store a raw source payload once, addressed by its SHA-256 (replays re-read exactly these bytes)."""
        sha = hashlib.sha256(raw).hexdigest()
        self.snap_dir.mkdir(parents=True, exist_ok=True)
        p = self.snap_dir / f"{sha}.json.gz"
        if not p.exists():
            with gzip.open(p, "wb") as f:
                f.write(raw)
        return sha, str(p)

    def records(self) -> Iterator[dict]:
        if not self.path.exists():
            return
        with self.path.open() as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)

    def last_hash(self) -> str:
        last = None
        for r in self.records():
            last = r
        return last["sha256"] if last else "0" * 64

    def append(self, record: dict) -> dict:
        n = sum(1 for _ in self.records())
        body = {"seq": n + 1, **record, "prev_sha256": self.last_hash()}
        body["sha256"] = hashlib.sha256(canonical(body)).hexdigest()
        with self.path.open("a") as f:
            f.write(json.dumps(body, ensure_ascii=False, default=str) + "\n")
        return body

    def verify(self) -> dict:
        prev, n = "0" * 64, 0
        for r in self.records():
            n += 1
            claimed = r.get("sha256")
            body = {k: v for k, v in r.items() if k != "sha256"}
            if r.get("prev_sha256") != prev:
                return {"ok": False, "records": n, "error": f"chain broken before seq {r.get('seq')}"}
            if hashlib.sha256(canonical(body)).hexdigest() != claimed:
                return {"ok": False, "records": n, "error": f"record seq {r.get('seq')} was modified"}
            prev = claimed
        return {"ok": True, "records": n, "head": prev}

    def find(self, run_id: str) -> dict | None:
        return next((r for r in self.records() if r.get("run_id") == run_id), None)
