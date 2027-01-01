import json
import re
from threading import Lock
from uuid import uuid4

import pymupdf
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StrictBool

from scripts import ocr_review as store
from scripts.parse.__main__ import parse_document, write_document

router = APIRouter()
save_lock = Lock()
pdf_lock = Lock()
MAX_UPLOAD_BYTES = 25 * 1024 * 1024


def parsed_dir(variant):
    return store.PARSED / "uploads" if variant.startswith("upload-") else store.PARSED


def process_upload(raw):
    variant = f"upload-{uuid4().hex}"
    path = store.DATA / "raw" / "uploads" / f"{variant}.pdf"
    path.parent.mkdir(parents=True, exist_ok=True)
    file = path.open("xb")
    try:
        with file:
            file.write(raw)
        source = {
            "variant_id": variant, "document_id": variant, "language": "vi",
            "path": path.relative_to(store.DATA).as_posix(), "sha256": store.version(raw),
            "format": "pdf", "scan_candidate": True, "legal_role": None, "source_url": None,
        }
        with pdf_lock:
            with pymupdf.open(path) as pdf:
                if not pdf.is_pdf or pdf.needs_pass or not len(pdf):
                    raise HTTPException(422, "Cần PDF có trang và không có mật khẩu.")
                if len(pdf) > 100 or any(max(page.rect) > 2000 for page in pdf):
                    raise HTTPException(413, "PDF vượt giới hạn 100 trang hoặc kích thước trang.")
            doc = parse_document(source)
        write_document(doc, parsed_dir(variant))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return {"id": variant, "pages": doc["page_count"], "old": False}


@router.post("/api/ocr", status_code=201)
async def upload_pdf(request: Request):
    if request.headers.get("content-type", "").split(";")[0].strip().lower() != "application/pdf":
        raise HTTPException(415, "Chỉ nhận file PDF.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "PDF vượt quá 25 MiB.")
        raw.extend(chunk)
    if not raw.startswith(b"%PDF-"):
        raise HTTPException(422, "File rỗng hoặc sai định dạng PDF.")
    try:
        return await run_in_threadpool(process_upload, raw)
    except (pymupdf.FileDataError, ValueError) as error:
        raise HTTPException(422, "PDF bị lỗi hoặc OCR không đọc được chữ.") from error
    except (OSError, RuntimeError) as error:
        raise HTTPException(500, "Không thể chạy OCR hoặc lưu tài liệu.") from error


@router.get("/ocr-review", include_in_schema=False)
def review_ui():
    return FileResponse(store.DATA.parent / "scripts/UI/review.html")


@router.get("/api/ocr")
def documents():
    result = []
    uploads = (store.PARSED / "uploads").glob("upload-*.json")
    for path in sorted(store.PARSED.glob("*.json")) + sorted(uploads):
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
    path = parsed_dir(variant) / f"{variant}.json"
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
    with pdf_lock, pymupdf.open(stream=raw, filetype="pdf") as pdf:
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
            "removed": state.get("removed", []),
            "checked": [int(n) for n, value in pages.items() if value["approved"]]}


class Review(BaseModel):
    revision: str
    changes: dict[str, str]
    removed: list[str] = Field(default_factory=list)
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
        if len(set(review.removed)) != len(review.removed) or any(
            index not in units or index in review.changes for index in review.removed
        ):
            raise HTTPException(422, "Danh sách dòng đã bỏ không hợp lệ.")
        for index, content in review.changes.items():
            if index not in units or "\n" in content or "\r" in content:
                raise HTTPException(422, "Dòng sửa không hợp lệ.")
        state = {"approved": review.approved, "changes": review.changes}
        if review.removed:
            state["removed"] = review.removed
        pages[key] = state
        store.write_reviews(variant, digest, pages)
        return {"revision": revision(digest, state)}
