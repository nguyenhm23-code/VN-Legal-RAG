"""Compare fixed-size, article-level and clause-level chunks for 145/2020 EN."""

import json
import os
import statistics
import tempfile
from collections import defaultdict
from pathlib import Path

import tiktoken


ROOT = Path(__file__).resolve().parents[1]
VARIANT_ID = "145-2020-ND-CP-en"
PROCESSED = ROOT / "data" / "processed"
STRUCTURED_PATH = PROCESSED / "structured" / f"{VARIANT_ID}.json"
CHUNKS_DIR = PROCESSED / "chunks"
TOKENIZER_NAME = "cl100k_base"
FIXED_TOKEN_SIZE = 512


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
    """Render the source units in reading order and track each unit's byte span."""
    parts = []
    spans = []
    offset = 0
    previous = None
    for index in indices:
        unit = units[index - 1]
        locator = unit["source_locator"]
        if previous is not None:
            old = previous["source_locator"]
            same_line = (locator["pdf_page_1_based"] == old["pdf_page_1_based"]
                         and abs(locator["bbox"][1] - old["bbox"][1]) <= layout["line_tolerance_pt"]
                         and locator["bbox"][0] >= old["bbox"][2] - layout["line_tolerance_pt"])
            indented = abs(locator["bbox"][0] - layout["first_line_left_pt"]) <= layout["indent_tolerance_pt"]
            separator = " " if same_line else ("\n\n" if indented else "\n")
            parts.append(separator)
            offset += len(separator.encode("utf-8"))

        text = unit["content"]
        start = offset
        offset += len(text.encode("utf-8"))
        parts.append(text)
        spans.append((start, offset, index))
        previous = unit
    return "".join(parts), spans


def make_chunk(strategy, index, content, unit_indices, anchor, structure, units, nodes, owners, encoding):
    node_ids = list(dict.fromkeys(owners[unit_index] for unit_index in unit_indices))
    context_nodes = [nodes[node_id] for node_id in node_ids]
    context = {}
    for field in ("chapter", "section", "article", "clause"):
        if anchor is not None:
            context[field] = anchor[field]
        else:
            values = {node[field] for node in context_nodes}
            context[field] = next(iter(values)) if len(values) == 1 else None

    article_node = nodes.get(f"{VARIANT_ID}:article:{context['article']}")
    pages = [units[i - 1]["source_locator"]["pdf_page_1_based"] for i in unit_indices]
    return {
        "chunk_id": f"{VARIANT_ID}:{strategy}:{index:04d}",
        "strategy": strategy,
        "document_id": structure["document_id"],
        "variant_id": structure["variant_id"],
        "language": structure["language"],
        **context,
        "point": None,
        "article_title": article_node["title"] if article_node else None,
        "anchor_node_id": anchor["node_id"] if anchor else None,
        "parent_node_id": anchor["parent_node_id"] if anchor else None,
        "node_ids": node_ids,
        "source_locator": {
            "pdf_page_start_1_based": min(pages),
            "pdf_page_end_1_based": max(pages),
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
        content, _ = render_units(unit_indices, units, structure["layout"])
        chunks.append(make_chunk(strategy, index, content, unit_indices, anchor,
                                 structure, units, nodes, owners, encoding))
    return chunks


def fixed_size_chunks(unit_indices, structure, units, nodes, owners, encoding):
    text, spans = render_units(unit_indices, units, structure["layout"])
    data = text.encode("utf-8")
    tokens = encoding.encode_ordinary(text)
    byte_offsets = [0]
    for token in tokens:
        byte_offsets.append(byte_offsets[-1] + len(encoding.decode_single_token_bytes(token)))

    chunks = []
    start = 0
    while start < len(tokens):
        end = min(start + FIXED_TOKEN_SIZE, len(tokens))
        # A token boundary can fall inside a UTF-8 character. Move the boundary
        # back until the chunk decodes cleanly and fits the standalone token budget.
        while end > start:
            byte_end = byte_offsets[end]
            if byte_end == len(data) or data[byte_end] & 0xC0 != 0x80:
                content = data[byte_offsets[start]:byte_end].decode("utf-8")
                if len(encoding.encode_ordinary(content)) <= FIXED_TOKEN_SIZE:
                    break
            end -= 1
        if end == start:
            raise ValueError("Could not find a valid fixed-size token boundary")

        byte_start = byte_offsets[start]
        touched = [index for unit_start, unit_end, index in spans
                   if unit_start < byte_end and unit_end > byte_start]
        chunks.append(make_chunk("fixed_size", len(chunks) + 1, content, touched, None,
                                 structure, units, nodes, owners, encoding))
        start = end

    if "".join(chunk["content"] for chunk in chunks) != text:
        raise ValueError("Fixed-size chunks do not reconstruct the original text")
    return chunks


def validate_coverage(chunks, expected_indices, allow_shared_units=False):
    indices = [index for chunk in chunks
               for index in chunk["source_locator"]["parsed_unit_indices_1_based"]]
    if set(indices) != set(expected_indices):
        raise ValueError("Chunk strategy lost or added source units")
    if not allow_shared_units and indices != expected_indices:
        raise ValueError("Structured chunks duplicated or reordered source units")


def write_chunks(strategy, chunks, structure):
    token_counts = [chunk["token_count"] for chunk in chunks]
    result = {
        "strategy": strategy,
        "document_id": structure["document_id"],
        "variant_id": structure["variant_id"],
        "structured_path": STRUCTURED_PATH.relative_to(ROOT).as_posix(),
        "tokenizer": TOKENIZER_NAME,
        "parameters": {"max_tokens": FIXED_TOKEN_SIZE, "overlap_tokens": 0} if strategy == "fixed_size" else {},
        "stats": {
            "chunk_count": len(chunks),
            "min_tokens": min(token_counts),
            "median_tokens": statistics.median(token_counts),
            "max_tokens": max(token_counts),
            "total_tokens": sum(token_counts),
            "chunks_over_512_tokens": sum(count > FIXED_TOKEN_SIZE for count in token_counts),
        },
        "chunks": chunks,
    }

    path = CHUNKS_DIR / strategy / f"{VARIANT_ID}.json"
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


def main():
    structure = json.loads(STRUCTURED_PATH.read_text(encoding="utf-8"))
    parsed = json.loads((ROOT / structure["parsed_path"]).read_text(encoding="utf-8"))
    if structure["source_sha256"] != parsed["source_sha256"]:
        raise ValueError("Structured and parsed inputs refer to different source versions")

    os.environ["TIKTOKEN_CACHE_DIR"] = str(ROOT / "models" / "tokenizers" / TOKENIZER_NAME)
    encoding = tiktoken.get_encoding(TOKENIZER_NAME)
    units = parsed["units"]
    nodes, owners, articles, clauses = collect_provision_groups(structure)
    expected_indices = sorted(owners)

    strategies = {
        "fixed_size": fixed_size_chunks(expected_indices, structure, units, nodes, owners, encoding),
        "article_level": structure_chunks("article_level", articles, structure, units, nodes, owners, encoding),
        "clause_level": structure_chunks("clause_level", clauses, structure, units, nodes, owners, encoding),
    }
    for strategy, chunks in strategies.items():
        validate_coverage(chunks, expected_indices, allow_shared_units=(strategy == "fixed_size"))
        write_chunks(strategy, chunks, structure)


if __name__ == "__main__":
    main()
