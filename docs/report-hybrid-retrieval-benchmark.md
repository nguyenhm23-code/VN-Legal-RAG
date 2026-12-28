# Benchmark Hybrid Retrieval trên sáu bản văn bản pháp luật lao động

**Chia theo điều + Weighted đạt Evidence Recall@3 cao nhất (99,10%)** và lấy đủ bằng chứng cho 117/120 câu. Chia theo điều + RRF đạt MRR cao nhất (0,9715) và lấy đủ bằng chứng cho 116/120 câu. Nếu hệ thống chỉ gửi ba đoạn cho bước sinh câu trả lời, Weighted theo điều là lựa chọn ưu tiên trên bộ câu hỏi này. Chênh lệch về số câu có đủ bằng chứng chỉ là một câu.

## 1. Thiết kế thí nghiệm

Câu hỏi nghiên cứu là khi đã biết văn bản và ngôn ngữ cần tra, cách chia đoạn và cách gộp kết quả tìm kiếm ảnh hưởng thế nào đến khả năng lấy đủ bằng chứng?

Bộ dữ liệu gồm 5 văn bản với 6 bản ngôn ngữ vì Bộ luật Lao động 2012 có cả bản Việt và Anh. Bốn PDF scan cần OCR nằm ngoài mẫu. Mỗi bản có 20 câu đã xác minh nguồn và có thể trả lời từ tài liệu. Tổng cộng có **120 câu, 166 đoạn bằng chứng và 720 lượt chấm** (120 × 3 cách chia × 2 cách gộp). Mỗi câu chỉ tìm trong bản nguồn đã xác định. Mỗi liên kết dưới đây mở kết quả chi tiết của một bản.

| Bản tài liệu | Câu | Bằng chứng | 512 token | Theo điều | Theo khoản |
|---|---:|---:|---:|---:|---:|
| [05-2015-ND-CP-en](../evaluation/results/hybrid/05-2015-ND-CP-en.json) | 20 | 20 | 20 | 39 | 124 |
| [10-2012-QH13-en](../evaluation/results/hybrid/10-2012-QH13-en.json) | 20 | 21 | 66 | 242 | 674 |
| [10-2012-QH13-vi](../evaluation/results/hybrid/10-2012-QH13-vi.json) | 20 | 21 | 155 | 242 | 674 |
| [145-2020-ND-CP-en](../evaluation/results/hybrid/145-2020-ND-CP-en.json) | 20 | 62 | 84 | 115 | 381 |
| [148-2018-ND-CP-en](../evaluation/results/hybrid/148-2018-ND-CP-en.json) | 20 | 20 | 5 | 3 | 18 |
| [45-2019-QH14-en](../evaluation/results/hybrid/45-2019-QH14-en.json) | 20 | 22 | 72 | 220 | 675 |

## 2. Kiến trúc benchmark

```mermaid
flowchart TD
    A[PDF có text, DOC, HTML] --> B[Đơn vị văn bản và vị trí nguồn]
    B --> C[Cấu trúc chương, mục, điều, khoản, điểm]
    C --> D[Ba bộ chunk cho từng bản]
    D --> E[BGE-M3 mã hóa nội dung]
    E --> F[(PostgreSQL + pgvector)]
    F --> G[Đọc chunk của một bản và một cách chia]
    G --> H[BM25 trong bộ nhớ]
    Q[Câu hỏi] --> H
    Q --> I[BGE-M3 mã hóa câu hỏi]
    I --> J[Cosine trên toàn index đã chọn]
    F --> J
    J --> K[Hai danh sách xếp hạng dùng chung]
    H --> K
    K --> L[RRF theo hạng]
    K --> M[Weighted theo điểm]
    D --> N[Ánh xạ bằng chứng sang ID chunk]
    O[Ground truth từng bản] --> N
    N --> P[Chấm theo từng câu]
    L --> P
    M --> P
    P --> R[JSON từng bản và bảng tổng hợp CSV]
```

### 2.1. Chuẩn bị dữ liệu và lập index

1. **Đọc nguồn.** Pipeline dùng lại các file đã parse. PDF có text cung cấp dòng và tọa độ, DOC cung cấp đoạn Word. Với HTML, parser lấy nội dung trong `#printableContent` và lưu vị trí phần tử. Extraction dựa vào ranh giới đoạn và ký hiệu điều, khoản, điểm, bỏ qua thụt lề HTML. Bản PDF 145 dùng quy tắc thụt lề riêng. Nội dung trích dẫn trong các khoản sửa đổi có thể chứa điều, khoản đánh số lại. Bộ trích xuất giữ phần trích dẫn trong khoản sửa đổi để tránh tạo điều trùng. [Parser HTML](../scripts/parse/html.py) · [Extraction](../scripts/extraction.py)
2. **Chia cùng văn bản theo ba cách.** `fixed_size` tối đa 512 token theo `cl100k_base`, không chồng lấn. `article_level` giữ trọn điều. `clause_level` gắn tiêu đề và mở đầu điều với khoản thứ nhất, giữ nguyên điều không có khoản đánh số. Mỗi chunk mang ID, thông tin điều khoản và chỉ số đơn vị nguồn. Bản tiếng Anh năm 2019 có hai nhãn điểm lặp. Bộ trích xuất giữ nguyên nhãn nguồn và cấp ID riêng cho từng vị trí. [Chunking](../scripts/chunking.py) · [Các vị trí cần rà soát](../data/processed/structured/45-2019-QH14-en.json)
3. **Lập 18 index logic.** Mỗi cặp bản tài liệu và cách chia có một index. BGE-M3 mã hóa trường `content` thành vector chuẩn hóa 1.024 chiều. PostgreSQL lưu vector và chunk cùng thông tin phiên bản. Khi đánh giá, chương trình kiểm tra phiên bản model và xác nhận ba cách chia tái tạo cùng văn bản. [Embedding](../scripts/embedding.py) · [Vector store](../scripts/vector_store.py)

### 2.2. Truy xuất và gộp kết quả

BGE-M3 mã hóa mỗi câu hỏi một lần rồi dùng lại vector cho ba cách chia. Với mỗi cách chia, code chạy lần lượt hai nhánh và dùng chung hai danh sách đầu vào để so sánh cách gộp. [Retrieval](../scripts/retrieval.py) · [Vòng lặp đánh giá](../scripts/evaluate/evaluate_retrieval.py)

- **Dense** xếp toàn bộ chunk của index theo độ tương đồng cosine giảm dần bằng pgvector.
- **BM25** xây trong bộ nhớ trên nội dung cùng tập chunk, chuẩn hóa Unicode NFC, dùng `casefold` rồi tách từ và số. Tham số `k1 = 1,5`, `b = 0,75`. Chỉ đoạn có điểm dương vào danh sách BM25.
- **Hybrid RRF** cộng `1 / (60 + hạng)` cho mỗi danh sách có chứa đoạn, hạng bắt đầu từ 1. Đoạn vắng mặt trong BM25 chỉ nhận phần điểm từ Dense.
- **Hybrid Weighted** gán điểm BM25 thô bằng 0 cho đoạn vắng mặt, chuẩn hóa min–max riêng từng nhánh trên toàn bộ chunk rồi tính `0,5 × Dense + 0,5 × BM25`. Nếu mọi điểm trong một nhánh bằng nhau, nhánh đó đóng góp 0.

Cả hai cách đều gộp trước khi cắt top k. Chế độ `--hybrid-only` chỉ chấm RRF và Weighted. Không chạy reranker hoặc gọi Gemini. Mốc k = 3 tương ứng số đoạn bot Telegram lấy ở cấu hình Dense theo khoản. Benchmark này chưa đo mức cải thiện trực tiếp so với bot. [Bot Telegram](../scripts/telegram_bot.py)

## 3. Từ bằng chứng chuẩn đến điểm số

Script chuẩn hóa khoảng trắng, giữ ánh xạ về vị trí ký tự gốc rồi tìm từng trích đoạn chuẩn. Nếu trích đoạn bị thiếu hoặc xuất hiện nhiều lần, chương trình dừng để tránh chấm nhầm. Với từng cách chia, script xác định mọi chunk cần thiết để bao phủ trọn trích đoạn. Bằng chứng chuẩn chỉ tham gia bước chấm điểm. [Mã chấm điểm](../scripts/evaluate/evaluate_retrieval.py)

- **Evidence Recall@k** là số trích đoạn được bao phủ trọn vẹn trong top k chia cho tổng số trích đoạn của câu hỏi, sau đó lấy trung bình trên các câu. Một bằng chứng vắt qua hai chunk cần cả hai. Mỗi câu có trọng số như nhau.
- **All evidence@3** là tỷ lệ câu có đủ toàn bộ bằng chứng trong top 3.
- **MRR** là trung bình nghịch đảo thứ hạng của chunk đầu tiên giao với bất kỳ bằng chứng nào. Chỉ cần giao một phần đã được tính, nên MRR cao vẫn có thể đi kèm thiếu bằng chứng.
- **Recall theo ngân sách** lấy các đoạn từ đầu danh sách và dừng ngay khi thêm đoạn tiếp theo sẽ vượt 2.048 token. Số token chỉ tính nội dung truy xuất, chưa tính prompt và câu hỏi.

### Ví dụ từ một câu hỏi thật

Câu `05-2015-ND-CP-en-006` hỏi về việc tạm giao công việc khác khi xảy ra dịch bệnh. Khi chia theo khoản, bằng chứng nằm trong chunk **0022**. Bảng rút gọn ID còn bốn chữ số cuối. [Câu hỏi và bằng chứng](../evaluation/ground-truth/05-2015-ND-CP/en.json) · [Kết quả truy xuất](../evaluation/results/hybrid/05-2015-ND-CP-en.json)

| Phương pháp | Hạng 1 | Hạng 2 | Hạng 3 | Hạng 4 | Hạng 5 | Recall@3 | Nghịch đảo hạng |
|---|---|---|---|---|---|---:|---:|
| RRF | 0023 | 0106 | 0099 | 0024 | **0022** | 0% | 1/5 |
| Weighted | 0023 | 0106 | **0022** | 0099 | 0098 | 100% | 1/3 |

Hai cách cùng đạt Recall@5 bằng 100% cho câu này. Với câu `10-2012-QH13-en-012` về tính tiền làm thêm giờ, chiều thay đổi đảo lại. RRF xếp chunk 0272 ở hạng 3, Weighted xếp ở hạng 5. [Kết quả Bộ luật 2012 tiếng Anh](../evaluation/results/hybrid/10-2012-QH13-en.json)

## 4. Kết quả trên 120 câu

| Chia đoạn | Gộp | MRR | Recall@3 | Recall@5 | Đủ bằng chứng@3 | Token TB@3 | Recall với 2.048 token |
|---|---|---:|---:|---:|---:|---:|---:|
| fixed_size | RRF | 0.8818 | 91.98% | 95.73% | 90.83% | 1534 | 94.06% |
| fixed_size | Weighted | 0.9159 | 94.90% | 97.40% | 94.17% | 1534 | 96.56% |
| article_level | RRF | 0.9715 | 98.26% | 99.79% | 96.67% | 1213 | 99.79% |
| article_level | Weighted | 0.9528 | 99.10% | 99.79% | 97.50% | 1196 | 99.79% |
| clause_level | RRF | 0.9394 | 90.77% | 95.58% | 85.83% | 376 | 96.96% |
| clause_level | Weighted | 0.9451 | 91.27% | 95.78% | 86.67% | 378 | 97.17% |

Theo điều + Weighted lấy đủ bằng chứng cho **117/120 câu**, so với **116/120 câu** của RRF. Nếu ưu tiên tiết kiệm ngữ cảnh, Weighted theo khoản dùng trung bình 378 token trong top 3, giảm khoảng 68% so với 1.196 token theo điều. Recall@3 giảm 7,82 điểm phần trăm.

### Kết quả theo bản khi chia theo điều

| Bản | Gộp | MRR | Recall@3 | Recall@5 | Đủ bằng chứng@3 | Token TB@3 | Recall với 2.048 token |
|---|---|---:|---:|---:|---:|---:|---:|
| 05-2015-ND-CP-en | RRF | 0.9667 | 100.00% | 100.00% | 100.00% | 1040 | 100.00% |
| 05-2015-ND-CP-en | Weighted | 1.0000 | 100.00% | 100.00% | 100.00% | 1005 | 100.00% |
| 10-2012-QH13-en | RRF | 0.9250 | 100.00% | 100.00% | 100.00% | 489 | 100.00% |
| 10-2012-QH13-en | Weighted | 0.8417 | 100.00% | 100.00% | 100.00% | 475 | 100.00% |
| 10-2012-QH13-vi | RRF | 1.0000 | 97.50% | 100.00% | 95.00% | 1179 | 100.00% |
| 10-2012-QH13-vi | Weighted | 0.9500 | 97.50% | 100.00% | 95.00% | 1235 | 100.00% |
| 145-2020-ND-CP-en | RRF | 1.0000 | 97.08% | 98.75% | 90.00% | 2012 | 98.75% |
| 145-2020-ND-CP-en | Weighted | 0.9750 | 97.08% | 98.75% | 90.00% | 1921 | 98.75% |
| 148-2018-ND-CP-en | RRF | 1.0000 | 100.00% | 100.00% | 100.00% | 2053 | 100.00% |
| 148-2018-ND-CP-en | Weighted | 1.0000 | 100.00% | 100.00% | 100.00% | 2053 | 100.00% |
| 45-2019-QH14-en | RRF | 0.9375 | 95.00% | 100.00% | 95.00% | 507 | 100.00% |
| 45-2019-QH14-en | Weighted | 0.9500 | 100.00% | 100.00% | 100.00% | 485 | 100.00% |

Bản 148 chỉ có 3 điều. Khi chia theo điều, top 3 lấy toàn bộ văn bản được index, nên Recall@3 đạt 100% cho cả hai phương pháp theo thiết kế. Cần xem thêm MRR và số chunk của từng bản. Chỉ một trong sáu bản là tiếng Việt. Kết quả chưa đo khả năng chọn đúng văn bản trong toàn kho, truy vấn xuyên ngôn ngữ, chất lượng câu trả lời sinh ra hoặc độ trễ đầu cuối.

## 5. Chạy lại và kiểm tra

Chạy PowerShell tại thư mục gốc với môi trường Python của dự án, BGE-M3 local và PostgreSQL có đủ 18 index. Lệnh dùng mọi câu hợp lệ.

```powershell
$env:PYTHONPATH = "scripts"
.venv\Scripts\python.exe -B scripts/evaluate/evaluate_retrieval.py --hybrid-only --variant 05-2015-ND-CP-en 148-2018-ND-CP-en 10-2012-QH13-en 10-2012-QH13-vi 45-2019-QH14-en 145-2020-ND-CP-en
```

Script ghi lại 6 JSON theo từng bản trong [thư mục kết quả](../evaluation/results/hybrid). Mỗi file chứa phiên bản model, checksum dữ liệu, cấu hình gộp, điểm và danh sách đoạn theo từng câu. [summary.csv](../evaluation/results/hybrid/summary.csv) được tổng hợp riêng từ các JSON của lượt chạy này. Để kiểm tra dòng `ALL`, lấy trung bình theo số câu của từng bản cho cùng cặp chiến lược và phương pháp. Mỗi bản có 20 câu nên sáu bản có trọng số bằng nhau.
