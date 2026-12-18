"""Recognize scanned PDF pages with PyMuPDF's integrated Tesseract OCR."""

import hashlib

from . import ROOT

TESSDATA_DIR = ROOT / "models" / "tessdata"
OCR_LANGUAGE = "vie"
OCR_DPI = 300
MODEL_PATH = TESSDATA_DIR / f"{OCR_LANGUAGE}.traineddata"


def ocr_settings():
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Missing OCR language data: {MODEL_PATH}")

    return {
        "language": OCR_LANGUAGE,
        "dpi": OCR_DPI,
        "model_path": MODEL_PATH.relative_to(ROOT).as_posix(),
        "model_sha256": hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest(),
        "verification_status": "unverified",
    }


def extract_ocr_blocks(page, flags):
    # Use full OCR because the signed PDFs also contain a small signature text layer.
    text_page = page.get_textpage_ocr(
        flags=flags,
        language=OCR_LANGUAGE,
        dpi=OCR_DPI,
        full=True,
        tessdata=str(TESSDATA_DIR),
    )
    return page.get_text("dict", textpage=text_page, sort=True)["blocks"]
