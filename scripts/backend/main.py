import json
import os
from threading import Lock

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt, field_validator

from scripts.rag.embedding import ROOT, encode_texts, load_model
from scripts.rag.generation import GenerationError, generate_answer
from scripts.rag.retrieval import search_chunks
from scripts.rag.vector_store import list_indexes
from .review import router as review_router

app = FastAPI(title="VN Legal RAG")
app.include_router(review_router)
UI = ROOT / "scripts" / "UI"
app.mount("/static", StaticFiles(directory=UI), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(UI / "index.html")


METADATA = ROOT / "metadata"
load_dotenv(ROOT / ".env", encoding="utf-8-sig")
model_lock = Lock()


class Document(BaseModel):
    index_id: int
    variant_id: str
    document_number: str
    language: str
    source_url: str


def catalog():
    try:
        indexes = list_indexes("clause_level")
    except (psycopg.Error, RuntimeError) as error:
        raise HTTPException(503, "Không thể tải danh sách tài liệu.") from error

    sources = json.loads((METADATA / "sources.json").read_text(encoding="utf-8-sig"))
    documents = json.loads((METADATA / "documents.json").read_text(encoding="utf-8-sig"))
    variants = {source["variant_id"]: source for source in sources}
    numbers = {doc["document_id"]: doc["document_number"] for doc in documents}

    result = {}
    for index_id, variant_id, revision in indexes:
        source = variants.get(variant_id)
        if source and source["document_id"] in numbers:
            document = Document(
                index_id=index_id,
                variant_id=variant_id,
                document_number=numbers[source["document_id"]],
                language=source["language"],
                source_url=source["source_url"],
            )
            result[index_id] = (document, revision)
    return result


@app.get("/api/documents")
def list_documents() -> list[Document]:
    return [document for document, _ in catalog().values()]


class Question(BaseModel):
    question: str
    index_ids: list[StrictInt] = Field(min_length=1)

    @field_validator("question")
    @classmethod
    def validate_question(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Câu hỏi không được để trống.")
        return value.strip()


class Source(Document):
    chunk_id: str
    article: str | None
    clause: str | None
    content: str


class Answer(BaseModel):
    answer: str
    sources: list[Source]


@app.post("/api/ask")
def ask(payload: Question, request: Request) -> Answer:
    documents = catalog()
    if any(index_id not in documents for index_id in payload.index_ids):
        raise HTTPException(422, "Index không hợp lệ hoặc đã được cập nhật. Hãy chọn lại.")

    with model_lock:
        if not hasattr(request.app.state, "encoder"):
            request.app.state.encoder = load_model()
        model, revision = request.app.state.encoder
        if any(documents[i][1] != revision["revision"] for i in payload.index_ids):
            raise HTTPException(409, "Phiên bản index không khớp với model.")
        try:
            vectors, _ = encode_texts(model, [payload.question])
        except ValueError as error:
            raise HTTPException(422, "Câu hỏi vượt giới hạn mã hóa.") from error

    try:
        rows = search_chunks(payload.index_ids, payload.question, vectors[0])
    except psycopg.Error as error:
        raise HTTPException(503, "Không thể truy vấn tài liệu.") from error
    if not rows:
        raise HTTPException(404, "Không tìm thấy đoạn trích.")

    sources = [
        Source(
            **documents[index_id][0].model_dump(),
            chunk_id=chunk["chunk_id"],
            article=chunk.get("article"),
            clause=chunk.get("clause"),
            content=chunk["content"],
        )
        for index_id, chunk in rows
    ]
    try:
        answer = generate_answer(
            payload.question, [source.model_dump() for source in sources],
            api_key=os.getenv("GEMINI_API_KEY", ""),
            model=os.getenv("GEMINI_MODEL", ""),
            fallback_model=os.getenv("GEMINI_FALLBACK_MODEL", ""),
        )
    except GenerationError as error:
        if error.status is None:
            raise HTTPException(502, str(error)) from error
        messages = {
            400: "Kiểm tra API key và nội dung yêu cầu.",
            401: "Kiểm tra GEMINI_API_KEY.",
            403: "Kiểm tra quyền sử dụng model của API key.",
            404: "Kiểm tra tên model trong GEMINI_MODEL.",
            429: "Đã chạm giới hạn yêu cầu hoặc hạn mức. Hãy kiểm tra quota.",
        }
        detail = messages.get(error.status, "Vui lòng thử lại sau.")
        raise HTTPException(503, f"Gemini trả về HTTP {error.status}. {detail}") from error
    except ValueError as error:
        raise HTTPException(503, "Kiểm tra GEMINI_API_KEY, GEMINI_MODEL và đoạn trích đầu vào.") from error
    return Answer(answer=answer, sources=sources)
