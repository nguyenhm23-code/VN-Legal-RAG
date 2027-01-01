**English** · [Tiếng Việt](README.vi.md)

# VN-Legal-RAG

**VN-Legal-RAG** is a chatbot that helps you explore Vietnamese labour law by asking questions. You can search one or more documents in Vietnamese or English and open each excerpt to see which provisions support the answer.

## Run the web app

After setup, start Docker Desktop and run these commands in PowerShell at the repository root. If PostgreSQL is already running, only the second command is needed.

```powershell
docker compose up -d --wait
.\.venv\Scripts\python.exe -B -m uvicorn scripts.backend.main:app --reload
```

Open [the web app](http://127.0.0.1:8000/) or [API docs](http://127.0.0.1:8000/docs). FastAPI serves both the UI and the API in one process. Leave the terminal open. Press Ctrl+C to stop Uvicorn. The first question loads BGE-M3 into memory.

## Corpus · VN-LABOR v0.1

The [dataset](metadata/dataset.json) contains five legal instruments in Vietnamese and English (ten files). It covers employment contracts, wages, working hours, rest periods and termination.

| Document | Subject | Vietnamese source | English source |
| --- | --- | --- | --- |
| 10/2012/QH13 | Labour Code 2012 | DOC · Government Portal | PDF · ASEAN |
| 05/2015/NĐ-CP | Implementation of the 2012 Labour Code | PDF · Government Portal | HTML · Dữ liệu pháp luật |
| 148/2018/NĐ-CP | Amendments to Decree 05/2015/NĐ-CP | PDF · Government Portal | HTML · Dữ liệu pháp luật |
| 45/2019/QH14 | Labour Code 2019 | PDF · Government Portal | PDF · ASEAN |
| 145/2020/NĐ-CP | Working conditions and labour relations | PDF · Government Portal | PDF · Apolat Legal |

This historical research collection covers selected legislation. Check the Vietnamese original and the provisions in force on the date in question. English translations are for reference. See [document metadata](metadata/documents.json) and [sources, URLs and SHA-256 checksums](metadata/sources.json).

## First-time setup

Use Windows PowerShell, Git, Python 3.10, Docker Desktop with Compose and a Gemini API key. After cloning, run the following commands in order from the repository root.

### 1. Clone and install dependencies

```powershell
git clone -c core.autocrlf=true https://github.com/nguyenhm23-code/VN-Legal-RAG.git
cd VN-Legal-RAG
py -3.10 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirement.txt
```

[requirement.txt](requirement.txt) pins PyTorch to 2.5.1. If you need a specific CPU or CUDA build, install that build of PyTorch 2.5.1 in `.venv` before running the pip command above.

### 2. Configure PostgreSQL and Gemini

Create `.env` beside [compose.yaml](compose.yaml). Replace both occurrences of `YOUR_PASSWORD` with the same random, URL-safe password. Enter your Gemini key and a model ID available to your account. Keep the key on the server. Gemini requests may incur charges.

```dotenv
POSTGRES_PASSWORD=YOUR_PASSWORD
DATABASE_URL=postgresql://legal:YOUR_PASSWORD@127.0.0.1:55432/legal_rag
GEMINI_API_KEY=YOUR_API_KEY
GEMINI_MODEL=YOUR_MODEL_ID
```

Start Docker Desktop. Compose uses an external volume. On an existing installation, reuse the original database password. The container reads the initial password only when the volume is empty.

```powershell
docker volume create vn_legal_pgdata
docker compose up -d --wait
docker compose ps
```

Wait for service `db` to become healthy. PostgreSQL listens locally on port `55432`.

### 3. Download BGE-M3

BGE-M3 embeds both document chunks and questions. The download requires about 2.2 GB for the weights.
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

### 4. Build index

The repository includes JSON chunks for all five English documents. This command uses BGE-M3 to embed articles and clauses and stores the vectors in PostgreSQL. You can skip parsing, extraction and chunking.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.rag.embedding
```

The default batch size is 5 chunks. If GPU memory is limited, append `--batch-size 1` to the command.

### 5. Start the server and ask a question

```powershell
.\.venv\Scripts\python.exe -B -m uvicorn scripts.backend.main:app --reload
```

Open [the document list](http://127.0.0.1:8000/api/documents) and look for `145-2020-ND-CP-en`. At [the home page](http://127.0.0.1:8000/), select that version, enter the example question above and submit. Expand a source to read its text and follow the original link.

If the list is empty, check the database URL and the clause-level index. If generation fails, check the message on screen, the server’s network access and the Gemini settings. Restart Uvicorn after editing `.env`.

## Review scanned PDFs

Run the local FastAPI app with one worker and open [OCR review](http://127.0.0.1:8000/ocr-review). Choose how to open a document.

- **Existing document** — After running `scripts.parse`, select a document and page before running `scripts.rag.extraction`.
- **New PDF** — Click **Tải PDF lên** and choose a PDF without a password (up to 25 MiB and 100 pages). The app opens the first page after OCR finishes. It saves the PDF in `data/raw/uploads/` and the OCR JSON in `data/processed/parsed/uploads/` under a unique `upload-…` ID. Extraction reads directly from `data/processed/parsed/`, so uploaded files currently stay outside the Q&A pipeline.

1. Click a line on the right to highlight it on the scan. Edit the text or click **↶** to restore the original OCR.
2. Click **×** to hide the entire row. Click **Hoàn tác bỏ dòng** to restore the last hidden row. After you reload the page, undo restores the original OCR text.
3. Click **Lưu bản sửa** to save a draft of the current page. Extraction uses the original OCR for drafts.
4. Click **Đánh dấu đã kiểm tra** to approve the current page. For documents in the Q&A pipeline, extraction applies approved edits (`changes`). **It still uses the original OCR text for rows hidden with ×** because it ignores the hidden row IDs (`removed`).

The app saves reviews by page in `data/processed/ocr_reviews/<variant_id>/<sha256>.json`. Each page records its edits, hidden row IDs (if any) and approval status (`approved`). The SHA-256 hash identifies the parsed JSON file. If the hash changes, the app keeps the previous reviews and you need to review the new version.

For documents in the Q&A pipeline, run `scripts.rag.extraction` followed by `scripts.rag.chunking` with the same `--variant`. If validation fails, check headings and numbering against the scan, correct the lines and approve the page again. If approved content changes between the two commands, chunking stops. Rerun extraction before retrying chunking. Refresh embeddings and the search index to update answers.

## Retrieval and evaluation

Run retrieval independently of Gemini. The first command searches by cosine similarity. The second combines dense retrieval and BM25 using reciprocal rank fusion (RRF).

```powershell
$query = "How soon after commencing operations must an employer create employee management books?"
.\.venv\Scripts\python.exe -B -m scripts.rag.retrieval --strategy clause_level --query $query --top-k 5
.\.venv\Scripts\python.exe -B -m scripts.rag.retrieval --method hybrid --fusion rrf --query $query --top-k 5
```

Use the [pilot questions and evidence](evaluation/ground-truth/145-2020-ND-CP/en.json) to compare article and clause retrieval. Run the default benchmark for dense search or add `--compare` for BM25, RRF and weighted fusion. Inspect `evaluation/results/` for MRR and evidence recall.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.evaluate.evaluate_retrieval
.\.venv\Scripts\python.exe -B -m scripts.evaluate.evaluate_retrieval --compare
```

## Optional Telegram bot

Add `TELEGRAM_BOT_TOKEN` to `.env` and run the bot in a separate terminal. It uses the English clause index of Decree 145/2020/NĐ-CP. If Gemini is unavailable, the bot returns retrieved excerpts.

```powershell
.\.venv\Scripts\python.exe -B -m scripts.telegram_bot
```
