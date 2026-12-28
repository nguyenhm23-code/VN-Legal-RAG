"""Extract the legal hierarchy from supported PDFs, DOC and HTML."""

import argparse
import json
import re
import tempfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from scripts.ocr_review import apply_approved, version


ROOT = Path(__file__).resolve().parents[2]
VARIANT_ID = "145-2020-ND-CP-en"
INPUT_PATH = ROOT / "data" / "processed" / "parsed" / f"{VARIANT_ID}.json"
OUTPUT_PATH = ROOT / "data" / "processed" / "structured" / f"{VARIANT_ID}.json"

# Measured on this PDF. Other layouts can supply their own rules later.
BODY_LEFT_PT = 85.03
FIRST_LINE_LEFT_PT = 113.8
INDENT_TOLERANCE_PT = 2.0
LINE_TOLERANCE_PT = 1.0

CHAPTER_PATTERN = re.compile(r"^Chapter\s+([IVXLCDM]+)$", re.IGNORECASE)
SECTION_PATTERN = re.compile(r"^Section\s+(\d+)$", re.IGNORECASE)
ARTICLE_PATTERN = re.compile(r"^Article\s+(\d+)[.:](?:\s+(.*)|$)", re.IGNORECASE)
CLAUSE_PATTERN = re.compile(r"^(\d+)\.(?:\s+(.*)|$)")
POINT_PATTERN = re.compile(r"^([a-z]|dd)[/.)](?:\s+(.*)|$)")


@dataclass
class Line:
    text: str
    page: int
    bbox: list
    starts_bold: bool
    unit_indices: list


def assemble_lines(units):
    """Rejoin PDF fragments on the same baseline and identify page furniture."""
    lines = []
    excluded = []
    for index, unit in enumerate(units, start=1):
        locator = unit["source_locator"]
        page = locator["pdf_page_1_based"]
        bbox = locator["bbox"]
        text = unit["content"]

        reason = None
        if text == str(page) and bbox[0] > 500 and bbox[1] > 700:
            reason = "page_number"
        elif page == 1 and bbox[1] > 700 and text.startswith("1 Công Báo Nos"):
            reason = "publication_footnote"
        if reason:
            excluded.append({"parsed_unit_index_1_based": index, "reason": reason})
            continue

        if lines:
            previous = lines[-1]
            if (previous.page == page
                    and abs(previous.bbox[1] - bbox[1]) <= LINE_TOLERANCE_PT
                    and bbox[0] >= previous.bbox[2] - LINE_TOLERANCE_PT):
                previous.text += " " + text
                previous.bbox[2] = max(previous.bbox[2], bbox[2])
                previous.bbox[3] = max(previous.bbox[3], bbox[3])
                previous.unit_indices.append(index)
                continue

        lines.append(Line(text, page, list(bbox), unit["starts_bold"], [index]))
    return lines, excluded


def is_indented(line):
    return abs(line.bbox[0] - FIRST_LINE_LEFT_PT) <= INDENT_TOLERANCE_PT


def classify(line):
    """Identify structure markers using the measured layout and numbering."""
    chapter = CHAPTER_PATTERN.fullmatch(line.text)
    if chapter:
        return "CHAPTER", chapter.group(1).upper(), ""

    section = SECTION_PATTERN.fullmatch(line.text)
    if section:
        return "SECTION", section.group(1), ""

    article = ARTICLE_PATTERN.match(line.text)
    if article and line.starts_bold and is_indented(line):
        return "ARTICLE", article.group(1), article.group(2) or ""

    if is_indented(line):
        clause = CLAUSE_PATTERN.match(line.text)
        if clause:
            return "CLAUSE", clause.group(1), clause.group(2) or ""
        point = POINT_PATTERN.match(line.text)
        if point:
            return "POINT", point.group(1), point.group(2) or ""

    return "TEXT", None, line.text


def read_heading(lines, index, kind, first_title):
    """Collect a heading and any wrapped title lines before its body."""
    heading = [lines[index]]
    title_parts = [first_title] if first_title else []
    index += 1
    while index < len(lines):
        line = lines[index]
        if classify(line)[0] != "TEXT":
            break
        # Article titles wrap at the body margin. The next first-line indent
        # begins the article's actual content, even when it is unnumbered.
        if kind == "ARTICLE" and abs(line.bbox[0] - BODY_LEFT_PT) > INDENT_TOLERANCE_PT:
            break
        title_parts.append(line.text)
        heading.append(line)
        index += 1

    if not title_parts:
        raise ValueError(f"Missing title at parsed unit {heading[0].unit_indices[0]}")
    return " ".join(title_parts), heading, index


def add_source_lines(node, lines):
    for line in lines:
        node["_unit_indices"].extend(line.unit_indices)


def add_content(node, line, text):
    if text:
        if is_indented(line) and node["_content_lines"]:
            node["_content_lines"].append("")
        node["_content_lines"].append(text)
    add_source_lines(node, [line])


def make_node(document, node_id, kind, number=None, parent=None, title=None):
    context = {key: parent[key] if parent else None for key in ("chapter", "section", "article", "clause")}
    if number is not None:
        context[kind.lower()] = number
    return {
        "node_id": node_id,
        "node_type": kind,
        "parent_node_id": parent["node_id"] if parent else None,
        "document_id": document["document_id"],
        "variant_id": document["variant_id"],
        **context,
        "title": title,
        "points": [],
        "_content_lines": [],
        "_unit_indices": [],
    }


def add_heading_node(document, nodes, issues, parent, kind, number, title, heading):
    """Reuse repeated chapter/section headings while retaining conflicting labels."""
    field = kind.lower()
    existing = [node for node in nodes.values()
                if node["node_type"] == kind and node["parent_node_id"] == parent["node_id"]
                and node[field] == number]
    for node in existing:
        if node["title"] == title:
            add_source_lines(node, heading)
            issues.append({"type": "repeated_heading", "node_id": node["node_id"],
                           "parsed_unit_index_1_based": heading[0].unit_indices[0]})
            return node, True

    node_id = f"{parent['node_id']}:{field}:{number}"
    if existing:
        node_id += f":occurrence:{len(existing) + 1}"
        issues.append({"type": "conflicting_heading_label", "node_id": node_id,
                       "previous_node_id": existing[0]["node_id"],
                       "parsed_unit_index_1_based": heading[0].unit_indices[0],
                       "verification_status": "needs_review"})
    node = make_node(document, node_id, kind, number, parent, title)
    add_source_lines(node, heading)
    nodes[node_id] = node
    return node, False


def source_locator(indices, units):
    if "pdf_page_1_based" not in units[0]["source_locator"]:
        return {"parsed_unit_indices_1_based": indices}
    pages = [units[index - 1]["source_locator"]["pdf_page_1_based"] for index in indices]
    return {
        "pdf_page_start_1_based": min(pages),
        "pdf_page_end_1_based": max(pages),
        "parsed_unit_indices_1_based": indices,
    }


def finish_content(node, units):
    for point in node["points"]:
        point["content"] = "\n".join(point.pop("_content_lines"))
        point["source_locator"] = source_locator(point.pop("_unit_indices"), units)
    node["content"] = "\n".join(node.pop("_content_lines"))
    node["source_locator"] = source_locator(node.pop("_unit_indices"), units)


def validate_structure(nodes, excluded, unit_count, article_count=115, show_pages=False):
    """Verify article numbering, parent references and accounting of parsed units."""
    articles = [int(node["article"]) for node in nodes.values() if node["node_type"] == "ARTICLE"]
    if articles != list(range(1, article_count + 1)):
        raise ValueError(f"Expected consecutive articles 1 through {article_count}")

    allowed_parents = {
        "CHAPTER": {"DOCUMENT"}, "SECTION": {"CHAPTER"},
        "ARTICLE": {"DOCUMENT", "CHAPTER", "SECTION"}, "CLAUSE": {"ARTICLE"},
    }
    counts = Counter()
    ownership = Counter(item["parsed_unit_index_1_based"] for item in excluded)
    point_ids = set()
    for node in nodes.values():
        kind = node["node_type"]
        counts[kind] += 1
        if kind != "DOCUMENT":
            parent = nodes[node["parent_node_id"]]
            if parent["node_type"] not in allowed_parents[kind]:
                raise ValueError(f"Invalid parent of {node['node_id']}")
        ownership.update(node["source_locator"]["parsed_unit_indices_1_based"])
        for point in node["points"]:
            if point["point_id"] in point_ids:
                raise ValueError(f"Duplicate point ID: {point['point_id']}")
            point_ids.add(point["point_id"])
            counts["POINT"] += 1
            ownership.update(point["source_locator"]["parsed_unit_indices_1_based"])

    for article in articles:
        clauses = [int(node["clause"]) for node in nodes.values()
                   if node["node_type"] == "CLAUSE" and int(node["article"]) == article]
        if clauses != list(range(1, len(clauses) + 1)):
            location = ""
            if show_pages:
                node = next(n for n in nodes.values() if n["node_type"] == "ARTICLE"
                            and int(n["article"]) == article)
                location = f" from PDF page {node['source_locator']['pdf_page_start_1_based']}"
            raise ValueError(f"Nonconsecutive clauses in Article {article}{location}: {clauses}")

    if ownership != Counter(range(1, unit_count + 1)):
        raise ValueError("Some parsed units are missing or assigned more than once")
    return dict(counts)


# Validate that the complete sequence is present before publishing chunks.
OCR_LAYOUTS = {
    "05-2015-ND-CP-vi": 39,
    "145-2020-ND-CP-vi": 115,
    "148-2018-ND-CP-vi": 3,
    "45-2019-QH14-vi": 220,
}
TEXT_LAYOUTS = {
    **OCR_LAYOUTS,
    "05-2015-ND-CP-en": 39,
    "148-2018-ND-CP-en": 3,
    "10-2012-QH13-en": 242,
    "10-2012-QH13-vi": 242,
    "45-2019-QH14-en": 220,
}


def extract_provisions(document):
    """Read provision markers directly from paragraphs or lines without indentation."""
    variant = document["variant_id"]
    expected = TEXT_LAYOUTS[variant]
    closing = False
    units = document["units"]
    root = make_node(document, variant, "DOCUMENT", title=document["document_id"])
    nodes = {variant: root}
    issues = []
    chapter = section = article = clause = point = None
    for index, unit in enumerate(units, 1):
        text = unit["content"]
        location = f"unit {index}"
        if variant in OCR_LAYOUTS:
            location += f" (PDF page {unit['source_locator']['pdf_page_1_based']})"
        line = Line(text, None, None, unit.get("starts_bold", False), [index])
        if variant in OCR_LAYOUTS:
            # Ignore stray margin marks for matching only. Keep reviewed text for citations.
            text = text.lstrip(" \t_-|")
        quoted = False
        heading = re.match(r"^(Chapter|Ch\u01b0\u01a1ng|Section|M\u1ee5c)\s+([IVXLCDM]+|\d+)(?:[.:]\s*(.*))?$", text, re.I)
        match = re.match(r"^(?:Article|\u0110i\u1ec1u)\s+(\d+)[.:]\s*(.*)$", text)
        marker = re.match(r"^(\d+)\.(?!\d)", text)
        if variant in OCR_LAYOUTS and re.fullmatch(r"\d+\.", text):
            marker = None
        label = re.match(r"^([a-z\u0111]|dd)[/.)]", text)
        if variant in OCR_LAYOUTS and article and int(article["article"]) == expected:
            compact = "".join(text.split())
            if compact.startswith(("Nơinhận:", "TM.CHÍNHPHỦ", "BộluậtnàyđượcQuốchội")):
                closing = True
        if article and int(article["article"]) == expected and text.lstrip().startswith((
                "| PP.THE GOVERNMENT", "| ON BEHALF OF THE GOVERNMENT", "This Code was passed",
                "This Labor Code is ratified", "B\u1ed9 lu\u1eadt n\u00e0y \u0111\u00e3 \u0111\u01b0\u1ee3c")):
            closing = True
        if closing:
            add_source_lines(root, [line])
            root["_content_lines"].append(text)
            continue
        if heading:
            kind = "CHAPTER" if heading[1].casefold() in ("chapter", "ch\u01b0\u01a1ng") else "SECTION"
            parent = root if kind == "CHAPTER" else chapter
            if not parent or (not heading[3] and index == len(units)):
                raise ValueError(f"Incomplete heading at {location}")
            title = heading[3] or units[index]["content"]
            node, _ = add_heading_node(document, nodes, issues, parent, kind, heading[2], title, [line])
            if kind == "CHAPTER":
                chapter, section = node, None
            else:
                section = node
            article = clause = point = None
            continue
        # The unquoted Article 32 inside the 2019 amendment is replacement text.
        if match and article and article["article"] == "219" and match[1] == "32":
            match = None
        if match:
            node_id = f"{variant}:article:{match[1]}"
            if node_id in nodes:
                raise ValueError(f"Duplicate article at {location}")
            article = make_node(document, node_id, "ARTICLE", match[1], section or chapter or root, match[2])
            nodes[node_id] = article
            clause = point = None
        elif article:
            # Quoted replacements have their own numbering inside an amendment.
            quoted = ((variant == "148-2018-ND-CP-en" and article["article"] == "1"
                       and not re.match(r"^\d+\. (?:Clause|Article)", text))
                      or ((variant, article["article"]) in {
                          ("148-2018-ND-CP-vi", "1"), ("45-2019-QH14-vi", "219")}
                          and not re.match(r"^\d+\.\s*(Sửa|B[ổồố] ?sung|Bãi)", text))
                      or (variant == "45-2019-QH14-en" and article["article"] == "219"
                          and not re.match(r"^\d+\. Amendments to", text)))
            number = marker[1] if marker else None
            if variant == "10-2012-QH13-en" and article["article"] == "176" and text.startswith("l. "):
                number = "1"
            if number and not quoted:
                node_id = f"{article['node_id']}:clause:{number}"
                if node_id in nodes:
                    raise ValueError(f"Duplicate clause at {location}")
                clause = make_node(document, node_id, "CLAUSE", number, article)
                nodes[node_id] = clause
                point = None
            elif label and not quoted:
                owner = clause or article
                point_id = f"{owner['node_id']}:point:{label[1]}"
                if any(item["point_id"] == point_id for item in owner["points"]):
                    issues.append({"type": "repeated_point_label", "parsed_unit_index_1_based": index})
                    point_id += f":unit:{index}"
                point = {"point_id": point_id, "point": label[1],
                         "_content_lines": [], "_unit_indices": []}
                owner["points"].append(point)
        owner = point or clause or article or section or chapter or root
        add_source_lines(owner, [line])
        if not match and (variant in OCR_LAYOUTS or quoted or not (marker or label)):
            owner["_content_lines"].append(unit["content"])

    if not closing:
        raise ValueError(f"Missing signature or publication boundary for {variant}")
    for node in nodes.values():
        finish_content(node, units)
    counts = validate_structure(nodes, [], len(units), expected, show_pages=variant in OCR_LAYOUTS)
    return {
        **{key: document[key] for key in ("document_id", "variant_id", "language", "source_path", "source_sha256")},
        "parsed_path": f"data/processed/parsed/{variant}.json",
        "layout": {"method": document["extraction_method"]},
        "counts": counts, "issues": issues, "excluded_units": [], "nodes": list(nodes.values()),
    }


def extract_structure(document):
    if document["variant_id"] in TEXT_LAYOUTS:
        return extract_provisions(document)
    if document["variant_id"] != VARIANT_ID or document["extraction_method"] != "pymupdf_text":
        raise ValueError(f"This layout is configured for {VARIANT_ID} only")

    units = document["units"]
    lines, excluded = assemble_lines(units)
    root = make_node(document, VARIANT_ID, "DOCUMENT", title=document["document_id"])
    nodes = {root["node_id"]: root}
    issues = []
    chapter = section = article = clause = point = None
    closing = False

    index = 0
    while index < len(lines):
        line = lines[index]
        kind, number, text = classify(line)

        if kind in ("CHAPTER", "SECTION", "ARTICLE"):
            title, heading, index = read_heading(lines, index, kind, text)
            if kind == "CHAPTER":
                previous_chapter = chapter
                chapter, repeated = add_heading_node(document, nodes, issues, root, kind, number, title, heading)
                if not repeated or chapter is not previous_chapter:
                    section = None
                article = clause = point = None
            elif kind == "SECTION":
                if chapter is None:
                    raise ValueError("Section without a chapter")
                section, _ = add_heading_node(document, nodes, issues, chapter, kind, number, title, heading)
                article = clause = point = None
            else:
                if chapter is None:
                    raise ValueError("Article without a chapter")
                node_id = f"{VARIANT_ID}:article:{number}"
                if node_id in nodes:
                    raise ValueError(f"Duplicate article ID: {node_id}")
                article = make_node(document, node_id, kind, number, section or chapter, title)
                add_source_lines(article, heading)
                nodes[node_id] = article
                clause = point = None
            continue

        if kind == "CLAUSE":
            if article is None:
                raise ValueError(f"Clause without an article at unit {line.unit_indices[0]}")
            node_id = f"{article['node_id']}:clause:{number}"
            if node_id in nodes:
                raise ValueError(f"Duplicate clause ID: {node_id}")
            clause = make_node(document, node_id, kind, number, article)
            nodes[node_id] = clause
            point = None
            add_content(clause, line, text)
        elif kind == "POINT":
            owner = clause or article
            if owner is None:
                raise ValueError(f"Point without a provision at unit {line.unit_indices[0]}")
            point = {
                "point_id": f"{owner['node_id']}:point:{number}",
                "point": number,
                "_content_lines": [],
                "_unit_indices": [],
            }
            owner["points"].append(point)
            add_content(point, line, text)
        else:
            if article and article["article"] == "115" and line.text == "On behalf of the Government":
                closing = True
            target = root if closing else (point or clause or article or section or chapter or root)
            add_content(target, line, text)
        index += 1

    for node in nodes.values():
        finish_content(node, units)
    counts = validate_structure(nodes, excluded, len(units))
    return {
        "document_id": document["document_id"],
        "variant_id": document["variant_id"],
        "language": document["language"],
        "source_path": document["source_path"],
        "source_sha256": document["source_sha256"],
        "parsed_path": INPUT_PATH.relative_to(ROOT).as_posix(),
        "layout": {"body_left_pt": BODY_LEFT_PT, "first_line_left_pt": FIRST_LINE_LEFT_PT,
                   "indent_tolerance_pt": INDENT_TOLERANCE_PT, "line_tolerance_pt": LINE_TOLERANCE_PT},
        "counts": counts,
        "issues": issues,
        "excluded_units": excluded,
        "nodes": list(nodes.values()),
    }


def load_structure(path):
    raw = path.read_bytes()
    document = json.loads(raw)
    if document["variant_id"] not in OCR_LAYOUTS:
        return extract_structure(document)
    digest = version(raw)
    approved = apply_approved(document, digest)
    try:
        structure = extract_structure(document)
    except ValueError as error:
        raise ValueError(f"{error}. Check OCR headings and numbering in /ocr-review") from error
    structure["ocr_review"] = {"parsed_sha256": digest, "approved_sha256": approved}
    return structure


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", default=VARIANT_ID, choices=[VARIANT_ID, *TEXT_LAYOUTS])
    variant = parser.parse_args().variant
    output_path = OUTPUT_PATH.with_name(f"{variant}.json")
    structure = load_structure(INPUT_PATH.with_name(f"{variant}.json"))
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_path.parent,
                                         suffix=".tmp", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump(structure, temp_file, ensure_ascii=False, indent=2)
            temp_file.write("\n")
        temp_path.replace(output_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    print("Extracted:", structure["counts"])
    print(f"{len(structure['issues'])} heading issue(s); {len(structure['excluded_units'])} excluded nonbody units.")
    print(output_path.relative_to(ROOT))


if __name__ == "__main__":
    main()
