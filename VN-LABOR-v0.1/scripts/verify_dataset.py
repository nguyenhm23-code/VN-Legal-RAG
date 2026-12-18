"""Verify file integrity and basic document/graph references (Python 3, no dependencies)."""
from pathlib import Path
import hashlib
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT = ROOT / "data"
def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))

def main():
    sources = load("metadata/sources.json")
    docs = load("metadata/documents.json")
    nodes = load("graph/nodes.json")
    edges = load("graph/edges.json")
    errors = []
    document_ids = {d["document_id"] for d in docs}
    variant_ids = {s["variant_id"] for s in sources}
    node_ids = {n["node_id"] for n in nodes}
    for s in sources:
        p = DATA_ROOT / s["path"]
        if s["document_id"] not in document_ids:
            errors.append(f"Unknown document: {s['document_id']}")
        if not p.is_file():
            errors.append(f"Missing: {s['path']}")
            continue
        data = p.read_bytes()
        if len(data) != s["size_bytes"] or hashlib.sha256(data).hexdigest() != s["sha256"]:
            errors.append(f"Integrity mismatch: {s['path']}")
        else:
            print("OK", s["path"])
    for d in docs:
        if not set(d["variant_ids"]) <= variant_ids:
            errors.append(f"Unknown variant for {d['document_id']}")
    for e in edges:
        if not {e["source_id"], e["target_id"]} <= node_ids:
            errors.append(f"Missing graph node in {e['edge_id']}")
    for name in ("ground-truth", "dev", "test"):
        if not isinstance(load(f"evaluation/{name}.json"), list):
            errors.append(f"Invalid evaluation list: {name}")
    for error in errors:
        print("ERROR", error, file=sys.stderr)
    print(f"{len(sources)} variants, {len(docs)} documents, {len(edges)} seed edges; {len(errors)} error(s).")
    return int(bool(errors))

if __name__ == "__main__":
    raise SystemExit(main())
