"""Version OCR reviews by parsed input. Keep original unit positions for citations."""

import hashlib
import json
import tempfile
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
PARSED = DATA / "processed" / "parsed"
REVIEWS = DATA / "processed" / "ocr_reviews"


def version(raw):
    return hashlib.sha256(raw).hexdigest()


def read_reviews(variant, digest):
    path = REVIEWS / variant / f"{digest}.json"
    if not path.exists():
        return {}
    return json.loads(path.read_bytes())


def write_reviews(variant, digest, pages):
    folder = REVIEWS / variant
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, mode="w", encoding="utf-8") as file:
        temp = Path(file.name)
        json.dump(pages, file, indent=2, ensure_ascii=False)
    try:
        temp.replace(folder / f"{digest}.json")
    finally:
        temp.unlink(missing_ok=True)


def apply_approved(document, digest):
    pages = read_reviews(document["variant_id"], digest)
    approved = {}
    for number, page in pages.items():
        if page["approved"]:
            approved[number] = page["changes"]
            for index, content in page["changes"].items():
                unit = document["units"][int(index) - 1]
                if unit["source_locator"]["pdf_page_1_based"] != int(number):
                    raise ValueError("OCR correction references the wrong page")
                unit["content"] = content
    return version(json.dumps(approved, sort_keys=True).encode())
