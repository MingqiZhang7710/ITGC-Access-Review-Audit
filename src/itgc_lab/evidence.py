"""Evidence capture: each export is written once, hashed and logged with its IPE metadata.

IPE stands for information produced by the entity. For every population used in a test,
the manifest records the source system, the query, when it ran, how many records it returned,
and the control total that the count was reconciled to. The workpapers cite these
records by SHA-256.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

MANIFEST = "manifest.json"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _dump(data, suffix: str) -> bytes:
    if suffix == ".json":
        return (json.dumps(data, indent=2, sort_keys=False, ensure_ascii=False, default=str) + "\n").encode("utf-8")
    if suffix == ".csv":
        buf = io.StringIO(newline="")
        rows = list(data)
        fields = list(rows[0].keys()) if rows else []
        for r in rows:
            for k in r:
                if k not in fields:
                    fields.append(k)
        w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r.get(k) is None else r.get(k)) for k in fields})
        return buf.getvalue().encode("utf-8")
    raise ValueError(f"unsupported export type: {suffix}")


@dataclass
class Capture:
    """A directory of raw exports for one test window, with a manifest of IPE records."""

    root: Path
    records: list[dict]

    @classmethod
    def new(cls, root: Path) -> "Capture":
        root.mkdir(parents=True, exist_ok=True)
        if any(root.iterdir()):
            raise FileExistsError(f"{root} is not empty; use a new capture directory")
        return cls(root, [])

    def write(self, relpath: str, data, *, source: str, query: str, record_count: int,
              control_total: int | None = None, control_total_source: str | None = None,
              extracted_at: str | None = None, notes: str = "") -> Path:
        path = self.root / relpath
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_dump(data, path.suffix))
        if control_total is None:
            completeness = "No independent control total; population re-derived from the full export"
        elif control_total == record_count:
            completeness = f"Agreed: {record_count} records = control total {control_total} ({control_total_source})"
        else:
            completeness = (f"DIFFERENCE: {record_count} records vs control total {control_total} "
                            f"({control_total_source})")
        self.records.append({
            "path": relpath.replace("\\", "/"),
            "sha256": sha256_file(path),
            "bytes": path.stat().st_size,
            "source_system": source,
            "query": query,
            "extracted_at": extracted_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "record_count": record_count,
            "control_total": control_total,
            "control_total_source": control_total_source,
            "completeness_check": completeness,
            "notes": notes,
        })
        return path

    def seal(self, meta: dict) -> Path:
        manifest = {"meta": meta, "files": sorted(self.records, key=lambda r: r["path"])}
        path = self.root / MANIFEST
        path.write_bytes(_dump(manifest, ".json"))
        return path


def load_manifest(root: Path) -> dict:
    return json.loads((root / MANIFEST).read_text(encoding="utf-8"))


def verify(root: Path) -> list[str]:
    """Return a list of problems: missing files, changed hashes or unlisted files."""
    manifest = load_manifest(root)
    problems = []
    listed = set()
    for rec in manifest["files"]:
        path = root / rec["path"]
        listed.add(rec["path"])
        if not path.exists():
            problems.append(f"missing: {rec['path']}")
        elif sha256_file(path) != rec["sha256"]:
            problems.append(f"hash mismatch: {rec['path']}")
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_file() and rel != MANIFEST and rel not in listed:
            problems.append(f"not in manifest: {rel}")
    return problems


class EvidenceReader:
    """Reads exports only after the manifest verifies, and remembers which files were used."""

    def __init__(self, root: Path):
        problems = verify(root)
        if problems:
            raise ValueError("evidence integrity check failed: " + "; ".join(problems))
        self.root = root
        self.manifest = load_manifest(root)
        self.by_path = {r["path"]: r for r in self.manifest["files"]}

    @property
    def meta(self) -> dict:
        return self.manifest["meta"]

    def has(self, relpath: str) -> bool:
        return relpath in self.by_path

    def json(self, relpath: str):
        return json.loads((self.root / relpath).read_text(encoding="utf-8"))

    def csv(self, relpath: str) -> list[dict]:
        with (self.root / relpath).open(encoding="utf-8", newline="") as fh:
            return [{k: (v if v != "" else None) for k, v in row.items()} for row in csv.DictReader(fh)]

    def ref(self, relpath: str) -> dict:
        """The IPE record for a file, cited in workpapers."""
        return self.by_path[relpath]
