"""Serve the current English legal retrieval pilot in a private Telegram chat."""

import json
import os
import sys
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import psycopg
from dotenv import load_dotenv

from scripts.rag.embedding import ROOT, VARIANT_ID, encode_texts, load_model
from scripts.rag.generation import GenerationError, generate_answer
from scripts.rag.vector_store import cosine_search, load_index


STRATEGY = "clause_level"
TOP_K = 3
MAX_MESSAGE_LENGTH = 4096
POLL_TIMEOUT = 25
START_MESSAGE = "Gửi câu hỏi bằng tiếng Anh để bot trả lời dựa trên Nghị định 145/2020/NĐ-CP."
GENERATION_UNAVAILABLE_MESSAGE = "Gemini tạm thời chưa trả lời được. Bạn vui lòng thử lại sau."
PDF_LINK_LABEL = "Mở bản PDF đã dùng"


class TelegramError(Exception):
    def __init__(self, method, status=None, retry_after=None):
        self.status = status
        self.retry_after = retry_after
        detail = f"mã lỗi {status}" if status else "lỗi kết nối hoặc phản hồi"
        super().__init__(f"Telegram {method} gặp {detail}.")


def telegram_request(token, method, payload, timeout=10):
    request = Request(
        f"https://api.telegram.org/bot{token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except HTTPError as error:
        with error:
            try:
                body = json.load(error)
            except (OSError, ValueError):
                body = {}
        retry_after = body.get("parameters", {}).get("retry_after")
        raise TelegramError(method, error.code, retry_after) from None
    except (OSError, ValueError):
        raise TelegramError(method) from None

    if not body.get("ok"):
        retry_after = body.get("parameters", {}).get("retry_after")
        raise TelegramError(method, body.get("error_code"), retry_after)
    return body["result"]


def load_source(variant_id):
    sources = json.loads((ROOT / "metadata" / "sources.json").read_text(encoding="utf-8"))
    source = next((item for item in sources if item["variant_id"] == variant_id), None)
    if source is None:
        raise ValueError(f"Missing source metadata for {variant_id}")

    documents = json.loads((ROOT / "metadata" / "documents.json").read_text(encoding="utf-8"))
    document = next((item for item in documents if item["document_id"] == source["document_id"]), None)
    if document is None:
        raise ValueError(f"Missing document metadata for {variant_id}")
    return document["document_number"], source["source_url"]


def split_reply(reply):
    while len(reply) > MAX_MESSAGE_LENGTH:
        end = reply.rfind("\n", 0, MAX_MESSAGE_LENGTH + 1)
        if end <= 0:
            end = reply.rfind(" ", 0, MAX_MESSAGE_LENGTH + 1)
        if end <= 0:
            end = MAX_MESSAGE_LENGTH
        yield reply[:end]
        reply = reply[end:].lstrip()
    if reply:
        yield reply


def run_bot(token, reply_to):
    offset = 0
    while True:
        try:
            updates = telegram_request(
                token, "getUpdates",
                {"offset": offset, "timeout": POLL_TIMEOUT, "allowed_updates": ["message"]},
                timeout=POLL_TIMEOUT + 10,
            )
        except TelegramError as error:
            if error.status == 409:
                raise SystemExit("Telegram báo xung đột. Kiểm tra webhook hoặc tiến trình bot khác.") from None
            if error.status is not None and error.status < 500 and error.status != 429:
                raise SystemExit(str(error)) from None
            print(error, file=sys.stderr)
            time.sleep(error.retry_after or 3)
            continue

        for update in updates:
            offset = update["update_id"] + 1
            message = update.get("message", {})
            chat = message.get("chat", {})
            query = message.get("text", "").strip()
            if chat.get("type") != "private" or not query:
                continue

            reply = START_MESSAGE if query.split(maxsplit=1)[0] == "/start" else reply_to(query)
            try:
                for part in split_reply(reply):
                    telegram_request(token, "sendMessage", {
                        "chat_id": chat["id"],
                        "text": part,
                        "link_preview_options": {"is_disabled": True},
                    })
            except TelegramError as error:
                print(f"Gửi phản hồi thất bại. {error}", file=sys.stderr)


def main():
    load_dotenv(ROOT / ".env", encoding="utf-8-sig")
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Hãy đặt TELEGRAM_BOT_TOKEN trong file .env ở thư mục gốc trước khi chạy bot.")
    gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "").strip()
    fallback_model = os.environ.get("GEMINI_FALLBACK_MODEL", "").strip()
    if not (gemini_api_key and gemini_model):
        print("Thiếu GEMINI_API_KEY hoặc GEMINI_MODEL.", file=sys.stderr)

    manifest, chunks, index_id = load_index(STRATEGY, VARIANT_ID)
    _, source_url = load_source(manifest["variant_id"])
    model, revision = load_model()
    if manifest["model_revision"] != revision["revision"]:
        raise SystemExit("Phiên bản model không khớp với index đã tạo.")

    def reply_to(query):
        if not (gemini_api_key and gemini_model):
            return GENERATION_UNAVAILABLE_MESSAGE

        query_vectors, _ = encode_texts(model, [query])
        try:
            ranked = cosine_search(index_id, query_vectors[0], top_k=TOP_K)
        except psycopg.Error as error:
            print(f"PostgreSQL error: {type(error).__name__}", file=sys.stderr)
            return "Tạm thời chưa tra cứu được văn bản. Bạn vui lòng thử lại sau."
        selected_chunks = [chunks[index] for index, _ in ranked]
        if not selected_chunks:
            return "Không tìm thấy đoạn trích để trả lời câu hỏi này."

        try:
            answer = generate_answer(
                query, selected_chunks, api_key=gemini_api_key,
                model=gemini_model, fallback_model=fallback_model,
            )
        except (GenerationError, ValueError) as error:
            print(f"Gemini gặp lỗi. {error}", file=sys.stderr)
            return GENERATION_UNAVAILABLE_MESSAGE

        return f"{answer}\n\n{PDF_LINK_LABEL}\n{source_url}"

    print("Bot đang nhận tin nhắn Telegram. Nhấn Ctrl+C để dừng.", flush=True)
    try:
        run_bot(token, reply_to)
    except KeyboardInterrupt:
        print("Đã dừng bot.")


if __name__ == "__main__":
    main()
