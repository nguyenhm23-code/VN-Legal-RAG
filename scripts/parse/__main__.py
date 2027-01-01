"""Command-line entry point for document parsing."""

import argparse
import hashlib
import json
import tempfile
from pathlib import Path

from . import ROOT
from .doc import parse_doc
from .html import parse_html
from .ocr import ocr_settings
from .pdf import parse_pdf


DATA_ROOT = ROOT / "data"
OUTPUT_DIR = DATA_ROOT / "processed" / "parsed"


def pending_reason(source):
    if source["format"] in ("pdf", "html", "doc"):
        return None
    return f"Unsupported format: {source['format']}"


def parse_document(source):
    reason = pending_reason(source)
    if reason:
        raise ValueError(reason)

    path = DATA_ROOT / source["path"]
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != source["sha256"]:
        raise ValueError("Source SHA-256 does not match metadata")

    ocr = None
    if source["format"] == "pdf":
        use_ocr = bool(source.get("scan_candidate"))
        if use_ocr:
            ocr = ocr_settings()
        page_count, units = parse_pdf(path, use_ocr=use_ocr)
        method = "pymupdf_ocr" if use_ocr else "pymupdf_text"
        if source.get("page_count") is not None and page_count != source["page_count"]:
            raise ValueError("PDF page count does not match metadata")
    elif source["format"] == "html":
        page_count, units = parse_html(path)
        method = "beautifulsoup_html"
    else:
        page_count, units = parse_doc(path)
        method = "word_com"

    if not units:
        raise ValueError("No text extracted")

    document = {
        "document_id": source["document_id"],
        "variant_id": source["variant_id"],
        "language": source["language"],
        "legal_role": source["legal_role"],
        "source_path": source["path"],
        "source_url": source["source_url"],
        "source_sha256": digest,
        "extraction_method": method,
        "page_count": page_count,
        "units": units,
    }
    if ocr is not None:
        extracted_pages = {unit["source_locator"]["pdf_page_1_based"] for unit in units}
        ocr["pages_without_text"] = sorted(set(range(1, page_count + 1)) - extracted_pages)
        document["ocr"] = ocr

    return document


def write_document(document, output_dir=OUTPUT_DIR):
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{document['variant_id']}.json"
    # Replace the output only after the complete JSON has been written.
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output_dir,
                                         suffix=".tmp", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            json.dump(document, temp_file, ensure_ascii=False, indent=2)
            temp_file.write("\n")
        temp_path.replace(output_path)
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)

    return output_path


def main():
    sources = json.loads((ROOT / "metadata" / "sources.json").read_text(encoding="utf-8"))
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--variant", choices=[source["variant_id"] for source in sources],
                        help="Parse one variant instead of all supported variants")
    args = parser.parse_args()

    parsed = skipped = failed = 0
    for source in sources:
        variant_id = source["variant_id"]
        if args.variant and variant_id != args.variant:
            continue

        reason = pending_reason(source)
        if reason:
            print(f"SKIP {variant_id}: {reason}")
            skipped += 1
            continue

        try:
            result = parse_document(source)
            output_path = write_document(result)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"ERROR {variant_id}: {error}")
            failed += 1
            continue

        print(f"OK {variant_id}: {len(result['units'])} units -> {output_path.relative_to(ROOT)}")
        parsed += 1

    print(f"{parsed} parsed, {skipped} pending, {failed} failed.")
    return int(failed > 0 or (bool(args.variant) and skipped > 0))


if __name__ == "__main__":
    raise SystemExit(main())
