"""Create article-level and clause-level chunks from a structured variant."""

import argparse
import json
import os
import statistics
import tempfile
from collections import defaultdict
from pathlib import Path

import tiktoken

from scripts.ocr_review import apply_approved, version


ROOT = Path(__file__).resolve().parents[2]
VARIANT_ID = "145-2020-ND-CP-en"
PROCESSED = ROOT / "data" / "processed"
STRUCTURED_PATH = PROCESSED / "structured" / f"{VARIANT_ID}.json"
CHUNKS_DIR = PROCESSED / "chunks"
TOKENIZER_NAME = "cl100k_base"


def collect_provision_groups(structure):
    """Collect the original text units assigned to articles, clauses and points."""
    owners = {}
    article_groups = []
    clause_groups = []
    nodes = {node["node_id"]: node for node in structure["nodes"]}
    clauses_by_article = defaultdict(list)
    for node in nodes.values():
        if node["node_type"] == "CLAUSE":
            clauses_by_article[node["parent_node_id"]].append(node)

    def collect_units(node):
        indices = list(node["source_locator"]["parsed_unit_indices_1_based"])
        for index in indices:
            owners[index] = node["node_id"]

        for point in node["points"]:
            point_indices = point["source_locator"]["parsed_unit_indices_1_based"]
            indices.extend(point_indices)
            for index in point_indices:
                owners[index] = node["node_id"]
        return sorted(indices)

    for article in nodes.values():
        if article["node_type"] != "ARTICLE":
            continue

        intro_indices = collect_units(article)
        article_indices = list(intro_indices)
        clauses = clauses_by_article[article["node_id"]]
        if clauses:
            for index, clause in enumerate(clauses):
                clause_indices = collect_units(clause)
                article_indices.extend(clause_indices)
                # Keep the article heading and its introductory text with the first clause.
                chunk_indices = sorted(intro_indices + clause_indices) if index == 0 else clause_indices
                clause_groups.append((clause, chunk_indices))
        else:
            # An article without numbered clauses remains a complete chunk.
            clause_groups.append((article, intro_indices))

        article_groups.append((article, sorted(article_indices)))

    return nodes, owners, article_groups, clause_groups


def render_units(indices, units, layout):
    """Render the source units in reading order."""
    parts = []
    previous = None
    for index in indices:
        unit = units[index - 1]
        locator = unit["source_locator"]
        if previous is not None:
            old = previous["source_locator"]
            if "first_line_left_pt" not in layout:
                separator = "\n\n"
            else:
                same_line = (locator["pdf_page_1_based"] == old["pdf_page_1_based"]
                             and abs(locator["bbox"][1] - old["bbox"][1]) <= layout["line_tolerance_pt"]
                             and locator["bbox"][0] >= old["bbox"][2] - layout["line_tolerance_pt"])
                indented = abs(locator["bbox"][0] - layout["first_line_left_pt"]) <= layout["indent_tolerance_pt"]
                separator = " " if same_line else ("\n\n" if indented else "\n")
            parts.append(separator)

        text = unit["content"]
        parts.append(text)
        previous = unit
    return "".join(parts)


def make_chunk(strategy, index, content, unit_indices, anchor, structure, units, nodes, owners, encoding):
    node_ids = list(dict.fromkeys(owners[unit_index] for unit_index in unit_indices))
    context = {field: anchor[field] for field in ("chapter", "section", "article", "clause")}

    variant = structure["variant_id"]
    article_node = nodes.get(f"{variant}:article:{context['article']}")
    pages = [units[i - 1]["source_locator"].get("pdf_page_1_based") for i in unit_indices]
    return {
        "chunk_id": f"{variant}:{strategy}:{index:04d}",
        "strategy": strategy,
        "document_id": structure["document_id"],
        "variant_id": structure["variant_id"],
        "language": structure["language"],
        **context,
        "point": None,
        "article_title": article_node["title"] if article_node else None,
        "anchor_node_id": anchor["node_id"],
        "parent_node_id": anchor["parent_node_id"],
        "node_ids": node_ids,
        "source_locator": {
            "pdf_page_start_1_based": min(pages) if pages[0] is not None else None,
            "pdf_page_end_1_based": max(pages) if pages[0] is not None else None,
            "parsed_unit_indices_1_based": unit_indices,
        },
        "effective_from": None,
        "effective_to_exclusive": None,
        "token_count": len(encoding.encode_ordinary(content)),
        "content": content,
    }


def structure_chunks(strategy, groups, structure, units, nodes, owners, encoding):
    chunks = []
    for index, (anchor, unit_indices) in enumerate(groups, start=1):
        content = render_units(unit_indices, units, structure["layout"])
        chunks.append(make_chunk(strategy, index, content, unit_indices, anchor,
                                 structure, units, nodes, owners, encoding))
    return chunks


def validate_coverage(chunks, expected_indices):
    indices = [index for chunk in chunks
               for index in chunk["source_locator"]["parsed_unit_indices_1_based"]]
    if set(indices) != set(expected_indices):
        raise ValueError("Chunk strategy lost or added source units")
    if indices != expected_indices:
        raise ValueError("Structured chunks duplicated or reordered source units")


def write_chunks(strategy, chunks, structure):
    variant = structure["variant_id"]
    token_counts = [chunk["token_count"] for chunk in chunks]
    result = {
        "strategy": strategy,
        "document_id": structure["document_id"],
        "variant_id": structure["variant_id"],
        "structured_path": STRUCTURED_PATH.with_name(f"{variant}.json").relative_to(ROOT).as_posix(),
        "tokenizer": TOKENIZER_NAME,
        "parameters": {},
        "stats": {
            "chunk_count": len(chunks),
            "min_tokens": min(token_counts),
            "median_tokens": statistics.median(token_counts),
            "max_tokens": max(token_counts),
            "total_tokens": sum(token_counts),
            "chunks_over_512_tokens": sum(count > 512 for count in token_counts),
        },
        "chunks": chunks,
    }

    path = CHUNKS_DIR / strategy / f"{variant}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump(result, temp_file, ensure_ascii=False, indent=2)
            temp_file.write("\n")
        temp_path.replace(path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    print(strategy, result["stats"], "->", path.relative_to(ROOT))


def load_parsed(structure):
    raw = (ROOT / structure["parsed_path"]).read_bytes()
    parsed = json.loads(raw)
    if structure["source_sha256"] != parsed["source_sha256"]:
        raise ValueError("Structured and parsed inputs refer to different source versions")
    if parsed["extraction_method"] == "pymupdf_ocr":
        digest = version(raw)
        approved = apply_approved(parsed, digest)
        if structure.get("ocr_review") != {"parsed_sha256": digest, "approved_sha256": approved}:
            raise ValueError("OCR or approved edits changed. Run extraction again before chunking.")
    return parsed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", default=VARIANT_ID)
    variant = parser.parse_args().variant
    structure = json.loads(STRUCTURED_PATH.with_name(f"{variant}.json").read_text(encoding="utf-8"))
    parsed = load_parsed(structure)

    os.environ["TIKTOKEN_CACHE_DIR"] = str(ROOT / "models" / "tokenizers" / TOKENIZER_NAME)
    encoding = tiktoken.get_encoding(TOKENIZER_NAME)
    units = parsed["units"]
    nodes, owners, articles, clauses = collect_provision_groups(structure)
    expected_indices = sorted(owners)

    strategies = {
        "article_level": structure_chunks("article_level", articles, structure, units, nodes, owners, encoding),
        "clause_level": structure_chunks("clause_level", clauses, structure, units, nodes, owners, encoding),
    }
    for strategy, chunks in strategies.items():
        validate_coverage(chunks, expected_indices)
        write_chunks(strategy, chunks, structure)


if __name__ == "__main__":
    main()
