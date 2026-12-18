"""Shared paths and text normalization for document parsing."""

import unicodedata
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def normalize_text(text):
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    return unicodedata.normalize("NFC", text).strip()
