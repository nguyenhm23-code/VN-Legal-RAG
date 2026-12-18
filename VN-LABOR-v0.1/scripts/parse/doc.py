"""Extract legacy Word DOC paragraphs and layout using Microsoft Word."""

import shutil
import tempfile
import unicodedata
from pathlib import Path


def normalize_word_text(text):
    # Word uses carriage returns for paragraphs and U+0007 for table cell ends.
    text = text.replace("\r", "\n").replace("\x07", "").replace("\v", "\n")
    text = text.replace("\f", "\n").replace("\xa0", " ")
    return unicodedata.normalize("NFC", text).strip()


def word_paragraph_layout(word_range, list_format, raw_text):
    paragraph_format = word_range.ParagraphFormat
    list_type = list_format.ListType
    layout = {
        "left_indent_pt": paragraph_format.LeftIndent,
        "right_indent_pt": paragraph_format.RightIndent,
        "first_line_indent_pt": paragraph_format.FirstLineIndent,
        "alignment_code": paragraph_format.Alignment,
        "list_level": list_format.ListLevelNumber if list_type not in (0, 9999999) else None,
        "leading_whitespace": raw_text[:len(raw_text) - len(raw_text.lstrip())],
    }
    # Word returns wdUndefined (9999999) when the formatting is indeterminate.
    return {key: None if value == 9999999 else value for key, value in layout.items()}


def extract_paragraphs(document):
    units = []
    paragraphs = document.Paragraphs
    for index in range(1, paragraphs.Count + 1):
        word_range = paragraphs.Item(index).Range
        raw_text = word_range.Text
        content = normalize_word_text(raw_text)
        if not content:
            continue

        list_format = word_range.ListFormat
        list_label = normalize_word_text(list_format.ListString or "")
        if list_label:
            content = f"{list_label} {content}"

        first_char_index = len(raw_text) - len(raw_text.lstrip()) + 1
        unit = {
            "unit_type": "table_cell_paragraph" if word_range.Information(12) else "paragraph",
            "content": content,
            "source_locator": {
                "doc_paragraph_1_based": index,
                "word_range_start": word_range.Start,
                "word_range_end_exclusive": word_range.End,
            },
            "starts_bold": word_range.Characters.Item(first_char_index).Font.Bold == -1,
            "layout": word_paragraph_layout(word_range, list_format, raw_text),
        }
        if list_label:
            unit["list_label"] = list_label
        units.append(unit)

    return units


def parse_doc(path):
    try:
        import pywintypes
        import win32com.client
    except ImportError as error:
        raise RuntimeError("Legacy DOC extraction requires Word and pywin32 on Windows") from error

    try:
        # Open a temporary copy so Word cannot create lock files in the raw dataset.
        with tempfile.TemporaryDirectory(prefix="vn-labor-doc-") as temp_dir:
            copy_path = Path(temp_dir) / path.name
            shutil.copy2(path, copy_path)

            word = win32com.client.DispatchEx("Word.Application")
            document = None
            try:
                word.Visible = False
                word.DisplayAlerts = 0
                word.AutomationSecurity = 3  # Disable document macros.
                document = word.Documents.Open(
                    FileName=str(copy_path),
                    ReadOnly=True,
                    AddToRecentFiles=False,
                    ConfirmConversions=False,
                    Visible=False,
                    NoEncodingDialog=True,
                )
                return None, extract_paragraphs(document)
            finally:
                try:
                    if document is not None:
                        document.Close(SaveChanges=False)
                finally:
                    word.Quit(SaveChanges=False)
    except pywintypes.com_error as error:
        raise RuntimeError(f"Word extraction failed: {error}") from error
