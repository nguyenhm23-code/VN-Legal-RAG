"""Extract PDF text, layout coordinates and formatting."""

import pymupdf

from . import normalize_text
from .ocr import extract_ocr_blocks


def parse_pdf(path, use_ocr=False):
    units = []
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES

    with pymupdf.open(path) as document:
        page_count = len(document)
        for page in document:
            page_has_text = False
            if use_ocr:
                blocks = extract_ocr_blocks(page, flags)
            else:
                blocks = page.get_text("dict", flags=flags, sort=True)["blocks"]
            for block_index, block in enumerate(blocks, start=1):
                for line_index, line in enumerate(block.get("lines", []), start=1):
                    spans = line["spans"]
                    content = normalize_text("".join(span["text"] for span in spans))
                    if not content:
                        continue

                    page_has_text = True
                    first_span = next(span for span in spans if normalize_text(span["text"]))
                    units.append({
                        "unit_type": "line",
                        "content": content,
                        "source_locator": {
                            "pdf_page_1_based": page.number + 1,
                            "pdf_block_1_based": block_index,
                            "pdf_line_1_based": line_index,
                            "bbox": [round(value, 2) for value in line["bbox"]],
                        },
                        # Tesseract's synthetic font does not describe the original typography.
                        "starts_bold": None if use_ocr else bool(first_span["flags"] & pymupdf.TEXT_FONT_BOLD),
                        "font_size": None if use_ocr else round(first_span["size"], 2),
                    })

            if not use_ocr and not page_has_text and page.get_images():
                raise ValueError(f"Page {page.number + 1} requires OCR")
            if use_ocr and ((page.number + 1) % 10 == 0 or page.number + 1 == page_count):
                print(f"OCR {path.name}: {page.number + 1}/{page_count} pages", flush=True)

    return page_count, units
