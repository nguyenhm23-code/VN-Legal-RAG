"""Extract legal paragraphs and tables from the corpus HTML pages."""

import re

from bs4 import BeautifulSoup

from . import normalize_text


HTML_CONTENT_SELECTOR = "#printableContent"


def html_starts_bold(element):
    first_text = element.find(string=lambda value: bool(value.strip()))
    if first_text is None:
        return False

    parent = first_text.parent
    while parent is not None:
        style = parent.get("style", "").replace(" ", "").lower()
        if parent.name in ("b", "strong") or re.search(r"font-weight:(bold|[7-9]00)(?:;|$)", style):
            return True
        if parent is element:
            break
        parent = parent.parent
    return False


def parse_html(path):
    soup = BeautifulSoup(path.read_text(encoding="utf-8"), "html.parser")
    container = soup.select_one(HTML_CONTENT_SELECTOR)
    if container is None:
        raise ValueError(f"Missing HTML content: {HTML_CONTENT_SELECTOR}")

    # Preserve explicit line breaks without inserting spaces between inline spans.
    for line_break in container.find_all("br"):
        line_break.replace_with("\n")

    units = []
    for index, element in enumerate(container.find_all(recursive=False), start=1):
        locator = {
            "html_anchor": "printableContent",
            "html_selector": f"{HTML_CONTENT_SELECTOR} > :nth-child({index})",
        }
        if element.name == "table":
            for row_index, row in enumerate(element.find_all("tr"), start=1):
                cells = []
                for cell in row.find_all(["td", "th"], recursive=False):
                    for paragraph in cell.find_all("p"):
                        paragraph.append("\n")
                    cells.append(normalize_text(cell.get_text()))

                if any(cells):
                    units.append({
                        "unit_type": "table_row",
                        "content": " | ".join(cells),
                        "cells": cells,
                        "source_locator": {**locator, "html_table_row_1_based": row_index},
                    })
            continue

        text = normalize_text(element.get_text())
        if not text:
            continue
        if element.name != "p":
            raise ValueError(f"Unsupported content element: {element.name}")

        unit_type = "paragraph"
        if text.startswith("This document is handled by Vinas Doc."):
            unit_type = "publisher_note"
        elif re.fullmatch(r"-+", text):
            unit_type = "separator"

        units.append({
            "unit_type": unit_type,
            "content": text,
            "source_locator": locator,
            "starts_bold": html_starts_bold(element),
        })

    return None, units
