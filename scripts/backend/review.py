import json
import re
from threading import Lock

import pymupdf
from fastapi import APIRouter, HTTPException, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, StrictBool

from scripts import ocr_review as store

router = APIRouter()
save_lock = Lock()


@router.get("/ocr-review", include_in_schema=False)
def review_ui():
    return FileResponse(store.DATA.parent / "scripts/UI/review.html")


@router.get("/api/ocr")
def documents():
    result = []
    for path in sorted(store.PARSED.glob("*.json")):
        raw = path.read_bytes()
        doc = json.loads(raw)
        if doc["extraction_method"] != "pymupdf_ocr":
            continue
        folder = store.REVIEWS / path.stem
        digest = store.version(raw)
        result.append({"id": path.stem, "pages": doc["page_count"],
                       "old": folder.exists() and not (folder / f"{digest}.json").exists()})
    return result


def load_page(variant, page):
    if not re.fullmatch(r"[A-Za-z0-9-]+", variant):
        raise HTTPException(404)
    path = store.PARSED / f"{variant}.json"
    if not path.is_file():
        raise HTTPException(404)
    raw = path.read_bytes()
    doc = json.loads(raw)
    if (doc["variant_id"] != variant or doc["extraction_method"] != "pymupdf_ocr"
            or not 1 <= page <= doc["page_count"]):
        raise HTTPException(404)
    return doc, store.version(raw)


def page_units(doc, page):
    return {str(i): unit for i, unit in enumerate(doc["units"], 1)
            if unit["source_locator"]["pdf_page_1_based"] == page}


@router.get("/api/ocr/{variant}/{page}/image")
def image(variant: str, page: int, digest: str):
    doc, current = load_page(variant, page)
    path = (store.DATA / doc["source_path"]).resolve()
    if not path.is_relative_to(store.DATA / "raw") or path.suffix.lower() != ".pdf":
        raise HTTPException(404)
    raw = path.read_bytes()
    if digest != current or store.version(raw) != doc["source_sha256"]:
        raise HTTPException(409, "PDF hoặc OCR đã thay đổi. Hãy kiểm tra lại nguồn.")
    with pymupdf.open(stream=raw, filetype="pdf") as pdf:
        pix = pdf[page - 1].get_pixmap(dpi=160)
        return Response(pix.tobytes("png"), media_type="image/png")


def revision(digest, state):
    return store.version((digest + json.dumps(state, sort_keys=True)).encode())


@router.get("/api/ocr/{variant}/{page}")
def read_page(variant: str, page: int):
    doc, digest = load_page(variant, page)
    pages = store.read_reviews(variant, digest)
    state = pages.get(str(page), {})
    lines = [{"id": key, "original": unit["content"], "bbox": unit["source_locator"]["bbox"]}
             for key, unit in page_units(doc, page).items()]
    return {"lines": lines, "digest": digest, "revision": revision(digest, state),
            "approved": state.get("approved", False), "changes": state.get("changes", {}),
            "checked": [int(n) for n, value in pages.items() if value["approved"]]}


class Review(BaseModel):
    revision: str
    changes: dict[str, str]
    approved: StrictBool


@router.put("/api/ocr/{variant}/{page}")
def save_page(variant: str, page: int, review: Review):
    with save_lock:
        doc, digest = load_page(variant, page)
        pages = store.read_reviews(variant, digest)
        key = str(page)
        if review.revision != revision(digest, pages.get(key, {})):
            raise HTTPException(409, "Trang hoặc OCR đã thay đổi. Sao chép phần sửa trước khi tải lại.")
        units = page_units(doc, page)
        for index, content in review.changes.items():
            if index not in units or "\n" in content or "\r" in content:
                raise HTTPException(422, "Dòng sửa không hợp lệ.")
        state = {"approved": review.approved, "changes": review.changes}
        pages[key] = state
        store.write_reviews(variant, digest, pages)
        return {"revision": revision(digest, state)}
