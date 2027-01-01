[English](README.md) · **Tiếng Việt**

# VN-Legal-RAG

**VN-Legal-RAG** là chatbot giúp bạn tra cứu pháp luật lao động Việt Nam bằng cách đặt câu hỏi. Bạn có thể tìm trong một hoặc nhiều văn bản tiếng Việt hoặc tiếng Anh và mở từng đoạn trích để kiểm tra căn cứ của câu trả lời.

Chẳng hạn, khi hỏi *“Doanh nghiệp mới thành lập phải lập sổ quản lý lao động trong bao lâu?”*, bạn có thể xem ngay điều, khoản được trích dẫn để kiểm tra thời hạn và mốc bắt đầu tính.

## Chạy ứng dụng web

Sau khi cài đặt, mở Docker Desktop và chạy các lệnh sau trong PowerShell tại thư mục gốc dự án. Nếu PostgreSQL đã chạy, bạn chỉ cần lệnh thứ hai.

```powershell
docker compose up -d --wait
.\.venv\Scripts\python.exe -B -m uvicorn scripts.backend.main:app --reload
```

Mở [giao diện web](http://127.0.0.1:8000/) hoặc [tài liệu API](http://127.0.0.1:8000/docs). FastAPI phục vụ cả giao diện và API trong cùng một tiến trình. Giữ terminal mở và nhấn Ctrl+C để dừng Uvicorn. Lần hỏi đầu tiên cần thêm thời gian để nạp BGE-M3 vào bộ nhớ.

## Bộ tài liệu · VN-LABOR v0.1

[Bộ dữ liệu](metadata/dataset.json) gồm năm văn bản, mỗi văn bản có một bản tiếng Việt và một bản tiếng Anh, tổng cộng mười file. Phạm vi gồm hợp đồng lao động, tiền lương, thời giờ làm việc, nghỉ ngơi và chấm dứt hợp đồng.

| Văn bản | Nội dung | Nguồn tiếng Việt | Nguồn tiếng Anh |
| --- | --- | --- | --- |
| 10/2012/QH13 | Bộ luật Lao động 2012 | DOC · Cổng Chính phủ | PDF · ASEAN |
| 05/2015/NĐ-CP | Hướng dẫn thi hành Bộ luật Lao động 2012 | PDF · Cổng Chính phủ | HTML · Dữ liệu pháp luật |
| 148/2018/NĐ-CP | Sửa đổi, bổ sung Nghị định 05/2015/NĐ-CP | PDF · Cổng Chính phủ | HTML · Dữ liệu pháp luật |
| 45/2019/QH14 | Bộ luật Lao động 2019 | PDF · Cổng Chính phủ | PDF · ASEAN |
| 145/2020/NĐ-CP | Điều kiện lao động và quan hệ lao động | PDF · Cổng Chính phủ | PDF · Apolat Legal |

Bộ tài liệu phục vụ nghiên cứu lịch sử và chỉ bao quát một số văn bản. Khi áp dụng cho một thời điểm cụ thể, hãy kiểm tra bản gốc tiếng Việt và hiệu lực của từng quy định tại thời điểm đó. Bản dịch tiếng Anh dùng để tham khảo. Xem [thông tin văn bản](metadata/documents.json) và [nguồn, đường dẫn, mã SHA-256](metadata/sources.json).

## Cài đặt lần đầu

Chuẩn bị Windows PowerShell, Git, Python 3.10, Docker Desktop có Compose và API key Gemini. Sau khi clone, chạy lần lượt các khối lệnh tại thư mục gốc dự án. Ví dụ dùng PyTorch cho CPU. Nếu dùng CUDA, thay lệnh cài PyTorch CPU bằng bản tương thích với GPU.

### 1. Clone và cài thư viện

Checksum của index có sẵn yêu cầu file JSON chứa các đoạn trích dùng xuống dòng CRLF. Lệnh sau áp dụng cấu hình này riêng cho bản clone mới.

```powershell
git clone -c core.autocrlf=true https://github.com/nguyenhm23-code/VN-Legal-RAG.git
cd VN-Legal-RAG
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.5.1 --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install numpy==2.2.6 sentence-transformers==3.4.1 transformers==4.48.3 huggingface-hub==0.36.0
.\.venv\Scripts\python.exe -m pip install fastapi==0.128.0 uvicorn==0.40.0 pydantic==2.11.10 "psycopg[binary]>=3.2,<4" python-dotenv==1.1.1
```

### 2. Cấu hình PostgreSQL và Gemini

Tạo file `.env` cạnh [compose.yaml](compose.yaml). Thay cả hai vị trí `YOUR_PASSWORD` bằng cùng một mật khẩu ngẫu nhiên chỉ gồm chữ và số để dùng được trong URL. Điền key Gemini và mã model mà tài khoản của bạn có quyền sử dụng. Giữ key ở phía máy chủ. Yêu cầu gửi đến Gemini có thể phát sinh phí.

```dotenv
POSTGRES_PASSWORD=YOUR_PASSWORD
DATABASE_URL=postgresql://legal:YOUR_PASSWORD@127.0.0.1:55432/legal_rag
GEMINI_API_KEY=YOUR_API_KEY
GEMINI_MODEL=YOUR_MODEL_ID
```

Mở Docker Desktop. Compose dùng volume bên ngoài để lưu dữ liệu. Nếu đã có volume, dùng lại mật khẩu cũ vì PostgreSQL chỉ đọc mật khẩu khởi tạo khi volume còn trống.

```powershell
docker volume create vn_legal_pgdata
docker compose up -d --wait
docker compose ps
```

Chờ dịch vụ `db` báo `healthy`. PostgreSQL nhận kết nối local qua cổng `55432`.

### 3. Tải BGE-M3

Ứng dụng cần model local để mã hóa câu hỏi mới ngay cả khi có sẵn vector tài liệu. Lệnh dưới tải đúng phiên bản model ghi trong index. Trọng số chiếm khoảng 2,2 GB.
```powershell
@'
import json
import os
from pathlib import Path
from huggingface_hub import snapshot_download

repo_id = "BAAI/bge-m3"
revision = "5617a9f61b028005a4858fdac845db406aefb181"
model_dir = Path("models/bge-m3")
os.environ["HF_HUB_DISABLE_XET"] = "1"
os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = "120"
files = [
    "config.json", "config_sentence_transformers.json", "modules.json",
    "sentence_bert_config.json", "1_Pooling/config.json", "tokenizer.json",
    "tokenizer_config.json", "special_tokens_map.json", "sentencepiece.bpe.model",
    "README.md", "pytorch_model.bin",
]
snapshot_download(repo_id=repo_id, revision=revision, local_dir=str(model_dir), allow_patterns=files)
model_info = {"repo_id": repo_id, "revision": revision, "weights_file": "pytorch_model.bin", "files": files}
(model_dir / "model_revision.json").write_text(json.dumps(model_info, indent=2) + "\n", encoding="utf-8")
'@ | .\.venv\Scripts\python.exe -B -
```

### 4. Nhập index mẫu

Repo có sẵn vector của bản tiếng Anh Nghị định 145/2020/NĐ-CP. Lệnh nhập kiểm tra checksum và thứ tự đoạn trích, tạo extension pgvector cùng các bảng rồi nạp hai index vào PostgreSQL.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.rag.embedding --import-existing
```

Kết quả dự kiến gồm 115 vector cấp điều và 381 vector cấp khoản. Nếu checksum sai, tạo lại vector từ các đoạn trích local bằng lệnh sau.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.rag.embedding --batch-size 4
```

### 5. Mở web và đặt câu hỏi


```powershell
.\.venv\Scripts\python.exe -B -m uvicorn scripts.backend.main:app --reload
```

Mở [danh sách tài liệu](http://127.0.0.1:8000/api/documents) và tìm `145-2020-ND-CP-en`. Trên [trang chủ](http://127.0.0.1:8000/), chọn bản đó, nhập câu hỏi mẫu ở đầu trang rồi nhấn **Gửi câu hỏi**. Bấm từng nguồn để đọc đoạn trích và mở văn bản gốc.

Nếu danh sách trống, kiểm tra URL cơ sở dữ liệu và bước nhập index cấp khoản. Nếu Gemini gặp lỗi, xem thông báo trên web, kiểm tra mạng của máy chủ và cấu hình Gemini. Khởi động lại Uvicorn sau khi sửa `.env`.

## Lập chỉ mục cho văn bản khác

Mỗi mã phiên bản gồm mã văn bản và mã ngôn ngữ. Danh sách trên web lấy index cấp khoản mới nhất có dữ liệu và metadata tương ứng. Bước nhập mẫu thêm một lựa chọn. Để thêm bản tiếng Anh của Bộ luật Lao động 2019, mở PowerShell thứ hai tại thư mục gốc và chạy:

```powershell
.\.venv\Scripts\python.exe -m pip install PyMuPDF==1.26.7 beautifulsoup4==4.13.5 tiktoken==0.8.0
$variant = "45-2019-QH14-en"
.\.venv\Scripts\python.exe -B -m scripts.parse --variant $variant
.\.venv\Scripts\python.exe -B -m scripts.rag.extraction --variant $variant
.\.venv\Scripts\python.exe -B -m scripts.rag.chunking --variant $variant
.\.venv\Scripts\python.exe -B -m scripts.rag.embedding --variant $variant
```

Tải lại trang để thấy lựa chọn mới. Để tạo lại dữ liệu mẫu từ file gốc, dùng cùng các lệnh với `$variant = "145-2020-ND-CP-en"`. Nếu thiếu bộ nhớ GPU, thêm `--batch-size 1` vào lệnh embedding.

| Bước | Đầu ra |
| --- | --- |
| [`scripts.parse`](scripts/parse/) | `data/processed/parsed/` · đơn vị văn bản kèm vị trí nguồn |
| [`extraction`](scripts/rag/extraction.py) | `data/processed/structured/` · chương, điều, khoản và điểm |
| [`chunking`](scripts/rag/chunking.py) | `data/processed/chunks/` · đoạn cấp điều và cấp khoản kèm ngữ cảnh và số token |
| [`embedding`](scripts/rag/embedding.py) | PostgreSQL · vector BGE-M3 1.024 chiều cùng metadata |

Đọc file DOC tiếng Việt cần Windows, Microsoft Word và `pywin32`. Khi bỏ tham số `--variant`, `scripts.parse` xử lý toàn bộ nguồn, kể cả các PDF quét cần `models/tessdata/vie.traineddata`.

### Đối chiếu PDF quét

Chạy FastAPI bằng lệnh ở trên với một tiến trình rồi mở [Đối chiếu OCR](http://127.0.0.1:8000/ocr-review). Bạn có hai cách mở tài liệu.

- **Tài liệu có sẵn** — Sau khi chạy `scripts.parse`, chọn tài liệu và trang để đối chiếu trước khi chạy `scripts.rag.extraction`.
- **PDF mới** — Bấm **Tải PDF lên** và chọn PDF không có mật khẩu (tối đa 25 MiB và 100 trang). Khi OCR xong, ứng dụng tự mở trang đầu. Ứng dụng lưu PDF vào `data/raw/uploads/` và file JSON chứa kết quả OCR vào `data/processed/parsed/uploads/` với cùng mã riêng `upload-…`. Bước tách cấu trúc đọc file trực tiếp trong `data/processed/parsed/` nên PDF tải lên hiện chưa được đưa vào hệ thống hỏi đáp.

1. Bấm vào một dòng bên phải để xem vùng ảnh tương ứng trên PDF. Sửa chữ ngay tại dòng đó hoặc bấm **↶** để lấy lại chữ OCR gốc.
2. Bấm **×** để ẩn cả ô. Bấm **Hoàn tác bỏ dòng** để hiện lại dòng vừa bỏ gần nhất. Sau khi tải lại trang, thao tác hoàn tác sẽ khôi phục chữ OCR gốc.
3. Bấm **Lưu bản sửa** để lưu nháp trang hiện tại. Bước tách cấu trúc vẫn dùng OCR gốc cho trang nháp.
4. Bấm **Đánh dấu đã kiểm tra** để duyệt trang hiện tại. Với tài liệu trong hệ thống hỏi đáp, bước tách cấu trúc áp dụng các dòng đã sửa (`changes`). **Các dòng đã ẩn bằng × vẫn dùng chữ OCR gốc** vì bước này chưa xử lý danh sách mã dòng đã bỏ (`removed`).

Ứng dụng lưu bản đối chiếu theo từng trang trong `data/processed/ocr_reviews/<variant_id>/<sha256>.json`. Mỗi trang có nội dung đã sửa, mã dòng đã bỏ (nếu có) và trạng thái duyệt (`approved`). Mã SHA-256 được tính từ file JSON do bước phân tích tài liệu tạo ra. Khi mã thay đổi, ứng dụng giữ bản duyệt cũ và bạn cần duyệt lại phiên bản mới.

Với tài liệu trong hệ thống hỏi đáp, chạy lại `scripts.rag.extraction` rồi `scripts.rag.chunking` với cùng `--variant`. Trang đã duyệt dùng bản sửa, các trang khác dùng OCR gốc. Nếu gặp lỗi thứ tự điều, khoản hoặc tiêu đề, mở trang báo lỗi, đối chiếu, lưu duyệt rồi chạy lại. Bước chia chunk sẽ dừng nếu bản duyệt đã thay đổi kể từ lần tách cấu trúc. Muốn cập nhật kết quả hỏi đáp, cần tạo lại embedding và cập nhật chỉ mục theo quy trình của dự án.

## Truy xuất và đánh giá

Bạn có thể thử truy xuất độc lập với Gemini. Lệnh đầu tìm theo độ tương đồng cosine. Lệnh sau kết hợp tìm kiếm vector và BM25 bằng cách hợp nhất thứ hạng (RRF).

```powershell
$query = "How soon after commencing operations must an employer create employee management books?"
.\.venv\Scripts\python.exe -B -m scripts.rag.retrieval --strategy clause_level --query $query --top-k 5
.\.venv\Scripts\python.exe -B -m scripts.rag.retrieval --method hybrid --fusion rrf --query $query --top-k 5
```

Dùng [câu hỏi và căn cứ mẫu](evaluation/ground-truth/145-2020-ND-CP/en.json) để so sánh truy xuất cấp điều và cấp khoản. Lệnh mặc định đánh giá tìm kiếm vector. Thêm `--compare` để kiểm tra thêm BM25, RRF và kết hợp điểm có trọng số. Xem MRR và tỷ lệ tìm lại căn cứ trong `evaluation/results/`.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.evaluate.evaluate_retrieval
.\.venv\Scripts\python.exe -B -m scripts.evaluate.evaluate_retrieval --compare
```

## Bot Telegram tùy chọn

Thêm `TELEGRAM_BOT_TOKEN` vào `.env` rồi chạy bot ở terminal riêng. Bot dùng index cấp khoản của Nghị định 145/2020/NĐ-CP bản tiếng Anh. Khi Gemini không khả dụng, bot trả về các đoạn đã truy xuất.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.telegram_bot
```
