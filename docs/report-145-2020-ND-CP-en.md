# Báo cáo pipeline và benchmark retrieval — VN-LABOR v0.1

## 1. Mục tiêu và phạm vi

Thử nghiệm đánh giá ảnh hưởng của chiến lược chunking đến chất lượng tìm kiếm căn cứ pháp luật. Ba bộ chunk dùng cùng nội dung pháp lý, cùng BGE-M3 Dense Embedding và cosine similarity để hạn chế các yếu tố gây nhiễu khi so sánh.

Corpus VN-LABOR v0.1 gồm 5 văn bản pháp luật lao động, mỗi văn bản có bản tiếng Việt và tiếng Anh (10 bản tài liệu). Phần parsing đã xử lý cả 10 bản. Phần legal structure extraction, chunking, embedding và benchmark trong báo cáo này áp dụng cho bản tiếng Anh của Nghị định 145/2020/NĐ-CP (`145-2020-ND-CP-en`).

Kết quả benchmark được ghi nhận ngày 18/12/2026 trên 20 câu hỏi tiếng Anh với 62 đoạn căn cứ đã được đánh dấu `source_verified` trong dataset.

```mermaid
flowchart LR
    A[Raw documents] --> B[Parsing]
    B --> C[Legal structure extraction]
    C --> D1[Fixed-size]
    C --> D2[Article-level]
    C --> D3[Clause-level]
    D1 --> E[BGE-M3 dense embeddings]
    D2 --> E
    D3 --> E
    E --> F[Cosine retrieval]
    G[Ground-truth] --> H[Evaluation]
    F --> H
```

## 2. Document parsing

### 2.1. Phương pháp theo định dạng

Parser được tổ chức thành package [`scripts/parse/`](../scripts/parse/), đọc thông tin định dạng và nguồn tài liệu từ [metadata/sources.json](../metadata/sources.json).

| Định dạng | Công cụ | Cách xử lý |
|---|---|---|
| PDF text | PyMuPDF | Trích xuất từng dòng, số trang, bounding box, chữ đậm ở đầu dòng và cỡ chữ |
| PDF scan | PyMuPDF + Tesseract `vie` | OCR toàn trang ở 300 DPI bằng `tessdata_fast`, lưu tọa độ và thông tin model OCR |
| HTML | BeautifulSoup | Lấy nội dung trong `#printableContent`, giữ paragraph, bảng và CSS selector để truy vết |
| DOC | Microsoft Word + pywin32 | Đọc bản sao ở chế độ read-only, lấy paragraph, list label, font bold, indentation, alignment và Word range |

Text được chuẩn hóa Unicode NFC, ngắt dòng và khoảng trắng ở đầu/cuối đơn vị trích xuất. Đối với PDF, `bbox` ghi tọa độ vùng chứa dòng chữ trên trang. Đối với DOC, trường `layout` lưu lề trái, lề phải, độ thụt dòng đầu, mã căn lề và cấp danh sách tự động nếu có.

OCR sử dụng font tổng hợp nên các thuộc tính chữ đậm và cỡ chữ nguồn được lưu `null`. Text OCR vẫn có lỗi dấu và khoảng trắng, được đánh dấu `unverified` để kiểm tra chất lượng sau.

### 2.2. Kết quả parsing

| Variant | Phương pháp | Số trang PDF | Text units |
|---|---|---:|---:|
| 10-2012-QH13-vi | Word COM | — | 1.320 |
| 10-2012-QH13-en | PDF text | 65 | 2.435 |
| 05-2015-ND-CP-vi | OCR | 25 | 1.366 |
| 05-2015-ND-CP-en | HTML | — | 295 |
| 148-2018-ND-CP-vi | OCR | 7 | 326 |
| 148-2018-ND-CP-en | HTML | — | 76 |
| 45-2019-QH14-vi | OCR | 83 | 4.192 |
| 45-2019-QH14-en | PDF text | 87 | 2.641 |
| 145-2020-ND-CP-vi | OCR | 122 | 6.114 |
| 145-2020-ND-CP-en | PDF text | 93 | 3.519 |
| **Tổng** | **10 bản** | **482** | **22.284** |

Trong đó, 237 trang PDF scan tiếng Việt đã được OCR và 245 trang PDF tiếng Anh được trích xuất từ text layer. Nội dung DOC được đối chiếu với main story trong Word. Parser cũng kiểm tra SHA-256 của từng tài liệu trước khi xử lý.

Dữ liệu đầu ra nằm tại [`data/processed/parsed/`](../data/processed/parsed/). Mỗi file có mảng `units`, thông tin nguồn và phương pháp extraction đã dùng. Verifier xác nhận toàn bộ 10 bản raw đúng checksum.

## 3. Legal structure extraction

### 3.1. Lựa chọn phương pháp

Extractor trong [`scripts/extract_structure.py`](../scripts/extract_structure.py) triển khai phương pháp indentation kết hợp regex và formatting cho bản 145-2020-ND-CP-en.

Khảo sát layout của tài liệu cho thấy dòng tiếp nối thường bắt đầu ở `x0 = 85,03 pt`. Tiêu đề Điều, Khoản và Điểm bắt đầu ở `x0 = 113,8 pt`. Tất cả 115 tiêu đề Article có phần mở đầu in đậm. Tolerances được sử dụng gồm 2 pt đối với indentation và 1 pt khi ghép các mảnh chữ cùng dòng.

| Node | Quy tắc nhận diện |
|---|---|
| Chapter | `Chapter` và số La Mã, sau đó gom tên Chương |
| Section | `Section` và số thứ tự, sau đó gom tên Mục |
| Article | `Article` và số, bắt đầu bằng chữ đậm tại vị trí thụt dòng |
| Clause | Số thứ tự như `1.` tại vị trí thụt dòng |
| Point | Nhãn chữ cái như `a/`, `b/`, bao gồm cả `dd/`, tại vị trí thụt dòng |
| Text | Gắn vào node hoặc Point đang được xử lý |

### 3.2. Luồng xử lý

1. `assemble_lines()` ghép các text units cùng trang, cùng đường cơ sở và theo thứ tự từ trái qua phải. Bước này khôi phục các dòng Khoản 1 của Điều 37 và Điều 39, vốn được PDF parser tách số và từng từ thành các text units riêng.
2. `classify()` nhận diện các marker pháp lý bằng regex, tọa độ và formatting. `read_heading()` gom tiêu đề Article, Chapter hoặc Section kéo dài qua nhiều dòng.
3. `extract_structure()` sử dụng state machine để theo dõi Chapter, Section, Article, Clause, Point đang hoạt động. Khi gặp node cấp cao mới, các trạng thái cấp thấp tương ứng được reset.
4. `validate_structure()` kiểm tra 115 Article đánh số liên tục, thứ tự Khoản, tính hợp lệ của quan hệ cha con và việc gán các text units về đúng đối tượng nguồn.

Chapter có Section sẽ chứa Article thông qua Section. Chapter không có Section sẽ chứa Article trực tiếp. Các Point được giữ bên trong Clause nhằm duy trì chi tiết văn bản và hạn chế số node graph ở giai đoạn đầu.

```text
Document
└── Chapter III
    └── Section 1
        └── Article 5
            └── Clause 7
                ├── Point a
                ├── Point b
                └── ...
```

Node pháp lý lưu `node_id`, `node_type`, `parent_node_id`, số Chương/Mục/Điều/Khoản, `title`, `content`, `points` và `source_locator`. `parent_node_id` biểu diễn liên kết cha trực tiếp. Mỗi Point có `point_id`, nội dung và vị trí nguồn riêng. `source_locator.parsed_unit_indices_1_based` trỏ về các phần tử trong mảng `units` của file parsed, tính từ 1.

### 3.3. Kết quả extraction

| Loại | Số lượng |
|---|---:|
| Document | 1 |
| Chapter | 12 |
| Section | 19 |
| Article | 115 |
| Clause | 366 |
| **Tổng node** | **513** |
| Point bên trong Clause | 398 |

Có 94 text units được ghi nhận ngoài nội dung điều khoản, gồm 93 số trang và 1 footnote xuất bản. Mọi text unit của bản parsed đều được truy vết qua node, Point hoặc `excluded_units`.

Extractor ghi nhận ba vấn đề từ các dòng tiêu đề.

- Chapter XI với tên `SETTLEMENT OF LABOR DISPUTES` và Section 2 xuất hiện lại ở trang 81. Extractor gộp chúng với các node tương ứng đã tạo.
- Tiêu đề `Chapter XI – IMPLEMENTATION PROVISIONS` ở trang 91 có số trùng với Chapter XI trước đó. Extractor giữ số ghi trong nguồn, tạo ID có hậu tố `occurrence:2` và đánh dấu `needs_review`.

Đầu ra là [`data/processed/structured/145-2020-ND-CP-en.json`](../data/processed/structured/145-2020-ND-CP-en.json). Cấu trúc hiện tại cung cấp 512 liên kết cha con thông qua `parent_node_id`. Graph pháp lý mở rộng với dẫn chiếu, sửa đổi và thay thế sẽ là chặng nghiên cứu sau.

## 4. Ba chiến lược chunking

[`scripts/chunk_documents.py`](../scripts/chunk_documents.py) sử dụng cấu trúc đã extraction và text units gốc trong parsed để tái tạo nội dung pháp lý theo thứ tự nguồn. Cả ba chiến lược bao phủ 3.323 text units của 115 Điều, bao gồm toàn bộ Khoản và Điểm của chúng. Số hiệu văn bản, Chương/Mục/Điều và liên kết node được lưu trong metadata. Preamble, chữ ký và tiêu đề Chương/Mục vẫn có trong file structured để truy vết và mở rộng ngữ cảnh khi cần.

| Chiến lược | Quy tắc |
|---|---|
| Fixed-size | Chia chuỗi văn bản theo 512 token bằng `cl100k_base`, overlap bằng 0, điều chỉnh ranh giới để giải mã UTF-8 an toàn |
| Article-level | Mỗi Điều là một chunk, chứa tiêu đề và toàn bộ Khoản/Điểm thuộc Điều |
| Clause-level | Mỗi Khoản kèm các Điểm là một chunk. Tiêu đề và nội dung mở đầu Điều được gắn vào Khoản đầu tiên. Điều không chia Khoản được giữ thành một chunk độc lập |

Mỗi chunk lưu ID, strategy, thông tin Điều/Khoản, node liên quan, `source_locator`, `token_count` và `content`. Các trường hiệu lực cấp điều khoản còn `null` chờ xác minh.

### Kết quả chunking

| Chiến lược | Số chunk | Token nhỏ nhất | Token trung vị | Token tối đa | Chunk > 512 token | Tổng token |
|---|---:|---:|---:|---:|---:|---:|
| Fixed-size | 84 | 242 | 512 | 512 | 0 | 42.738 |
| Article-level | 115 | 31 | 271 | 1.894 | 28 | 42.737 |
| Clause-level | 381 | 10 | 71 | 926 | 7 | 42.737 |

Clause-level tạo 366 chunk Khoản và 15 chunk Điều không có Khoản. Ba bộ chunk cho cùng chuỗi văn bản khi tái lắp ráp. Chênh lệch tổng số token là do cách tokenizer xử lý các ranh giới chunk.

File kết quả được lưu riêng trong [`fixed_size/`](../data/processed/chunks/fixed_size/145-2020-ND-CP-en.json), [`article_level/`](../data/processed/chunks/article_level/145-2020-ND-CP-en.json) và [`clause_level/`](../data/processed/chunks/clause_level/145-2020-ND-CP-en.json). Kiểm tra coverage xác nhận cả ba bộ truy vết tới cùng text units và tái tạo cho kết quả byte-identical khi chạy lại.

## 5. Embedding và cosine retrieval

Thử nghiệm sử dụng BGE-M3 Dense Embedding qua Sentence Transformers và exact cosine similarity với NumPy.

| Thông số | Giá trị |
|---|---|
| Model | `BAAI/bge-m3` |
| Revision | `5617a9f61b028005a4858fdac845db406aefb181` |
| Input | Trường `content` của chunk và câu hỏi trực tiếp |
| Số chiều vector | 1.024 |
| Context model | 8.192 token BGE-M3 |
| Batch size | 4 |
| Thiết bị | NVIDIA RTX 4050 Laptop 6 GB, CUDA |
| Inference | FP16 |
| Vector lưu trữ | Float32, chuẩn hóa L2 |
| Phần mềm | Python 3.10, PyTorch 2.5.1+cu121, sentence-transformers 3.4.1, transformers 4.48.3 |

[`scripts/embedding.py`](../scripts/embedding.py) kiểm tra độ dài input theo tokenizer BGE-M3 trước khi encode. Embedding được lưu thành file `.npy` kèm JSON manifest chứa chunk IDs theo thứ tự hàng, checksum input và vector, model revision cùng các thông số embedding.

[`scripts/retrieval.py`](../scripts/retrieval.py) kiểm tra manifest, tải vectors, encode câu hỏi bằng cùng model revision và tính điểm cosine. Vì cả vector câu hỏi và vector chunk được chuẩn hóa L2, cosine similarity tương đương tích vô hướng. Các kết quả được sắp xếp theo điểm giảm dần.

### Kết quả tạo index

| Chiến lược | Kích thước ma trận vector | Input dài nhất theo BGE-M3 | Thời gian embedding (giây) |
|---|---:|---:|---:|
| Fixed-size | 84 × 1.024 | 613 token | 3,168 |
| Article-level | 115 × 1.024 | 1.959 token | 2,592 |
| Clause-level | 381 × 1.024 | 992 token | 6,320 |
| **Tổng** | **580 × 1.024** | — | **12,080** |

Thời gian trên được đo khi encode từng bộ chunk trên GPU sau khi model đã được tải. Các input nằm trong giới hạn context của BGE-M3. Token count của tokenizer BGE-M3 có thể khác `cl100k_base` dùng tại bước chunking. Kiểm tra ma trận vector xác nhận mọi hàng hợp lệ, đúng ID chunk và có norm xấp xỉ 1.

Index nằm tại [`data/processed/index/bge-m3/`](../data/processed/index/bge-m3/). Thí nghiệm hiện tại dùng nội dung chunk trực tiếp. Contextual embedding, hybrid retrieval, reranking và graph expansion dành cho các thí nghiệm tiếp theo.

## 6. Benchmark trên ground-truth

### 6.1. Thiết lập đánh giá

- Dataset đánh giá nằm tại [`evaluation/ground-truth/145-2020-ND-CP/en.json`](../evaluation/ground-truth/145-2020-ND-CP/en.json).
- 20 câu hỏi tiếng Anh, đều có `answerable_in_corpus=true` và `verification_status=source_verified`.
- 62 đoạn căn cứ gốc (`expected_evidence.verbatim_span`).
- Checksum của ground-truth là `307bb493ebc8a56737219fb1db411622889afcc807afeaa3820fdfde2754e4a9`.
- Cùng model BGE-M3, cùng câu hỏi, cùng nội dung văn bản và cosine retrieval cho ba cách chunking.

[`scripts/evaluate_retrieval.py`](../scripts/evaluate_retrieval.py) dựng lại chuỗi văn bản chung, chuẩn hóa khoảng trắng, tìm vị trí chính xác của từng `verbatim_span` rồi xác định những chunk cần truy xuất. Một đoạn căn cứ được tính là truy xuất đầy đủ khi toàn bộ các chunk chứa phần văn bản của đoạn đó nằm trong kết quả. Fixed-size có 6/62 đoạn căn cứ nằm trên hai chunk. Article-level và Clause-level có toàn bộ 62 đoạn nằm trong một chunk tương ứng.

Thí nghiệm sử dụng các chỉ số sau.

| Metric | Định nghĩa |
|---|---|
| MRR | Trung bình nghịch đảo thứ hạng chunk đầu tiên giao với ít nhất một đoạn căn cứ |
| Evidence Recall@K | Trung bình theo câu hỏi của tỷ lệ đoạn căn cứ được truy xuất đầy đủ trong top-K |
| Hit rate@K | Tỷ lệ câu hỏi có ít nhất một đoạn căn cứ đầy đủ trong top-K |
| All evidence rate@K | Tỷ lệ câu hỏi truy xuất đủ tất cả đoạn căn cứ trong top-K |
| Context tokens | Tổng token của các chunk lấy được, đo bằng `cl100k_base` |

### 6.2. Benchmark theo top-K

| Chiến lược | MRR | Evidence Recall@1 | Recall@3 | Recall@5 | Recall@10 |
|---|---:|---:|---:|---:|---:|
| Fixed-size | 0,9063 | 54,83% | 84,38% | 84,38% | 95,00% |
| Article-level | 0,8938 | **70,15%** | **87,08%** | **94,38%** | **100,00%** |
| Clause-level | **0,9500** | 57,27% | 86,28% | 92,41% | 98,04% |

| Chiến lược | K | Hit rate | All evidence rate | Context token trung bình |
|---|---:|---:|---:|---:|
| Fixed-size | 1 | 75% | 40% | 512,00 |
| Fixed-size | 3 | 85% | 80% | 1.522,50 |
| Fixed-size | 5 | 85% | 80% | 2.546,50 |
| Fixed-size | 10 | 95% | 95% | 5.106,50 |
| Article-level | 1 | 85% | 50% | 445,90 |
| Article-level | 3 | 90% | 80% | 1.499,35 |
| Article-level | 5 | 95% | 90% | 2.617,05 |
| Article-level | 10 | 100% | 100% | 4.980,90 |
| Clause-level | 1 | 90% | 40% | 192,05 |
| Clause-level | 3 | 100% | 60% | 531,50 |
| Clause-level | 5 | 100% | 75% | 900,65 |
| Clause-level | 10 | 100% | 90% | 1.696,45 |

### 6.3. Benchmark với ngân sách context 2.048 token

Để đánh giá với giới hạn context chung, chọn các chunk theo thứ hạng cosine từ cao xuống thấp và dừng khi chunk tiếp theo vượt quá ngân sách 2.048 token. Bảng báo cáo tổng token trung bình thực tế của mỗi chiến lược.

| Chiến lược | Evidence Recall | Hit rate | All evidence rate | Context token trung bình |
|---|---:|---:|---:|---:|
| Fixed-size | 84,38% | 85% | 80% | 2.034,50 |
| Article-level | 92,71% | 95% | 85% | 1.525,90 |
| Clause-level | **98,04%** | **100%** | **90%** | 1.933,25 |

Kết quả đầy đủ, gồm từng câu hỏi, chunk ID, cosine score và các chunk cần thiết để khôi phục căn cứ, được lưu tại [`evaluation/results/bge-m3/145-2020-ND-CP-en.json`](../evaluation/results/bge-m3/145-2020-ND-CP-en.json).

## 7. Nhận xét và giới hạn

- Article-level đạt Evidence Recall@5 cao nhất (94,38%) và truy xuất đầy đủ các đoạn căn cứ ở top-10 trong tập câu hỏi hiện tại. Kích thước mỗi chunk Điều có thể lớn và làm tăng ngân sách context tại cùng K.
- Clause-level đạt MRR cao nhất (0,95) và Evidence Recall 98,04% ở giới hạn 2.048 token. Kết quả này tạo cơ sở để thử nghiệm parent-child retrieval, tìm Khoản liên quan trước rồi bổ sung Điều cha khi cần ngữ cảnh.
- Fixed-size có chất lượng recall thấp hơn trong thử nghiệm hiện tại. Các ranh giới token cố định có thể chia một đoạn căn cứ thành nhiều chunk, như 6/62 đoạn đã quan sát.
- Kết luận hiện chỉ áp dụng cho 20 câu hỏi tiếng Anh của một văn bản với một embedding model. Các tập dev/test tách riêng chưa được xây dựng. Việc mở rộng benchmark sang tiếng Việt, cross-lingual và những văn bản khác sẽ cần đánh giá tiếp.
- OCR đã được thực hiện trên bản tiếng Việt, nhưng chất lượng text chưa được xác minh ở cấp điều khoản. Cấu trúc pháp lý và hiệu lực của các điều khoản phải được đối chiếu trước khi dùng cho trả lời pháp luật thực tế.
- Benchmark này đo retrieval của các đoạn căn cứ. Graph expansion, Hybrid RAG, Adaptive RAG và chất lượng câu trả lời do LLM sinh ra vẫn thuộc các thí nghiệm sau.

## 8. Tái lập thí nghiệm

Hướng dẫn chuẩn bị môi trường, tải model và chạy từng bước nằm trong [README.md](../README.md). Với môi trường và model đã chuẩn bị, chạy từ thư mục gốc dự án theo thứ tự sau.

```powershell
.\.venv\Scripts\python.exe -B scripts/verify_dataset.py
.\.venv\Scripts\python.exe -B -m scripts.parse --variant 145-2020-ND-CP-en
.\.venv\Scripts\python.exe -B scripts/extract_structure.py
.\.venv\Scripts\python.exe -B scripts/chunk_documents.py
.\.venv\Scripts\python.exe -B scripts/embedding.py --batch-size 4
.\.venv\Scripts\python.exe -B scripts/evaluate_retrieval.py
```

Các số liệu trong báo cáo được lấy từ những file kết quả của thí nghiệm đã thực hiện. Khi thay đổi embedding model, chunking hoặc ground-truth, cần lưu model revision và kết quả đánh giá mới để giữ khả năng so sánh.
