# Báo cáo Hybrid Retrieval — VN-LABOR v0.1

Thử nghiệm Dense Search, BM25 và Hybrid Search trên bản tiếng Anh của Nghị định 145/2020/NĐ-CP (`145-2020-ND-CP-en`). Kết quả benchmark được ghi nhận ngày 19/12/2026.

## 1. Mục tiêu và phạm vi

Mục tiêu là đánh giá mức độ cải thiện chất lượng truy xuất căn cứ pháp luật khi kết hợp semantic search và keyword search, đồng thời xác định ảnh hưởng của chiến lược chunking đến từng phương pháp retrieval.

Thử nghiệm sử dụng cùng corpus, cùng câu hỏi và cùng bộ ground-truth với [báo cáo Dense Retrieval trước đó](report-145-2020-ND-CP-en.md).

| Thành phần | Cấu hình |
|---|---|
| Văn bản | `145-2020-ND-CP-en` |
| Ngôn ngữ | Tiếng Anh |
| Fixed-size | 84 chunk, tối đa 512 token, overlap 0 |
| Article-level | 115 chunk, mỗi Điều một chunk |
| Clause-level | 381 chunk, theo Khoản hoặc Điều không chia Khoản |
| Embedding model | `BAAI/bge-m3` (dense, 1.024 chiều) |
| Model revision | `5617a9f61b028005a4858fdac845db406aefb181` |
| Ground-truth | 20 câu hỏi có thể trả lời từ corpus, 62 đoạn căn cứ đã xác minh |
| Retrieval | Dense, BM25, Hybrid RRF, Hybrid Weighted |
| Top-K | 1, 3, 5, 10 |
| Context budget | 2.048 token theo `cl100k_base` |

Tổng cộng có 12 cấu hình (3 chiến lược chunking × 4 phương pháp retrieval), tương ứng 240 lượt đánh giá câu hỏi. Dữ liệu chi tiết nằm trong [file kết quả benchmark](../evaluation/results/retrieval-comparison/145-2020-ND-CP-en.json) và [ground-truth](../evaluation/ground-truth/145-2020-ND-CP/en.json).

## 2. Kiến trúc retrieval

```mermaid
flowchart TD
    Q[User query] --> A[BGE-M3 query embedding]
    Q --> B[Unicode tokenization]
    D[Chunk content] --> E[Dense vector index]
    D --> F[BM25 index]
    A --> G[Cosine similarity]
    E --> G
    B --> H[BM25 scoring]
    F --> H
    G --> I[Dense ranking]
    H --> J[BM25 ranking]
    I --> K[RRF]
    J --> K
    I --> L[Weighted score fusion]
    J --> L
    K --> M[Top-K chunks]
    L --> M
```

[`scripts/retrieval.py`](../scripts/retrieval.py) hỗ trợ Dense Search, BM25 Search và Hybrid Search qua tham số `--method`. Với hybrid, `--fusion` chọn RRF hoặc Weighted Score Fusion.

- Dense index được tạo trước bằng [`scripts/embedding.py`](../scripts/embedding.py), lưu dưới dạng ma trận NumPy `.npy` và JSON manifest chứa checksum, thứ tự `chunk_id` và model revision.
- BM25 index được xây dựng trong bộ nhớ từ trường `content` của các chunk. Index lưu tần suất từ, độ dài chunk và IDF của từ trong corpus tương ứng.
- Hybrid sử dụng cùng thứ tự chunk đã được xác minh trong dense index để hai retriever có thể hợp nhất kết quả theo chỉ số chunk.
- Dense xếp hạng toàn bộ chunk và BM25 xếp hạng các chunk có điểm dương. Hybrid thực hiện fusion trên các danh sách này trước khi chọn top-K.

RRF và Weighted Score Fusion tạo điểm xếp hạng cho mỗi chunk ở từng truy vấn. MRR, Evidence Recall và các metric tại mục 4 dùng để đo chất lượng của danh sách kết quả đó trên ground-truth.

## 3. Phương pháp tính điểm retrieval

### 3.1. Dense Semantic Search — Cosine Similarity

BGE-M3 mã hóa nội dung chunk $d$ và câu hỏi $q$ thành vector $\mathbf{v}_d$ và $\mathbf{v}_q$. Mức độ tương đồng ngữ nghĩa được tính bằng cosine similarity.

$$
s_{dense}(q,d)=\frac{\mathbf{v}_q\cdot\mathbf{v}_d}{\lVert\mathbf{v}_q\rVert_2\lVert\mathbf{v}_d\rVert_2}
$$

Vector được chuẩn hóa L2, nên cosine similarity tương đương tích vô hướng giữa hai vector chuẩn hóa. Hàm `cosine_search()` tính điểm cho toàn bộ ma trận vector và sắp xếp giảm dần. Phương pháp này giúp tìm nội dung có nghĩa tương đồng ngay cả khi cách diễn đạt khác nhau. Từ khóa cụ thể và số hiệu pháp lý có thể cần thêm tín hiệu lexical để được xếp hạng chính xác.

### 3.2. Keyword Search — BM25

BM25 là phương pháp truy xuất dựa trên mức độ trùng khớp từ khóa. Mỗi từ khóa đóng góp vào điểm chunk theo tần suất xuất hiện (TF), độ hiếm trong corpus (IDF) và độ dài chunk.

Phiên bản được triển khai trong `BM25Index.search()` sử dụng công thức BM25 với IDF dương.

$$
s_{BM25}(q,d)=\sum_{t\in Q} IDF(t)\frac{f(t,d)(k_1+1)}{f(t,d)+k_1\left(1-b+b\frac{|d|}{avgdl}\right)}
$$

$$
IDF(t)=\ln\left(1+\frac{N-df(t)+0.5}{df(t)+0.5}\right)
$$

| Ký hiệu | Ý nghĩa |
|---|---|
| $Q$ | Tập từ khóa khác nhau trong truy vấn, có trong từ vựng của corpus |
| $f(t,d)$ | Số lần từ $t$ xuất hiện trong chunk $d$ |
| $N$ | Tổng số chunk của chiến lược chunking đang xét |
| $df(t)$ | Số chunk chứa từ $t$ |
| $\lvert d\rvert$ | Độ dài chunk theo tokenizer BM25 |
| $avgdl$ | Độ dài trung bình của các chunk trong corpus |
| $k_1=1.5$ | Điều chỉnh mức bão hòa của tần suất từ |
| $b=0.75$ | Điều chỉnh mức chuẩn hóa theo độ dài chunk |

Từ hiếm xuất hiện trong ít chunk có IDF cao hơn. Tăng số lần lặp từ trong một chunk có thể làm tăng điểm, nhưng mức tăng giảm dần do thành phần bão hòa TF. Tham số $b$ điều chỉnh ảnh hưởng của độ dài, giúp giảm thiên lệch có lợi cho chunk dài chứa nhiều từ khóa.

Hàm `tokenize()` chuẩn hóa Unicode NFC, chuyển chữ hoa/thường bằng `casefold()` và tách các chuỗi chữ, số bằng biểu thức chính quy. Số hiệu có dấu phân cách sẽ được tách thành các token số. Thử nghiệm dùng tokenizer này cho cả chunk và query, giữ dấu tiếng Việt và giữ các từ thường gặp. IDF và độ dài trung bình được tính riêng cho từng chiến lược chunking. Nếu query không có từ khóa khớp, BM25 trả về danh sách rỗng.

### 3.3. Hybrid — Reciprocal Rank Fusion (RRF)

Cosine và BM25 có thang điểm khác nhau. RRF dùng vị trí của chunk trong từng danh sách xếp hạng để kết hợp hai nguồn tín hiệu.

$$
s_{RRF}(q,d)=\sum_{m\in M_d}\frac{1}{c+r_m(d)}
$$

Trong đó $M_d$ là tập retriever trả về chunk $d$, $r_m(d)$ là thứ hạng của chunk trong danh sách của retriever $m$ (bắt đầu từ 1), và $c=60$ là hằng số làm giảm độ nhạy đối với chênh lệch thứ hạng (`rank_constant`). $c$ thường được ký hiệu là $k$ trong công thức RRF, còn top-K là số lượng chunk lấy ra cuối cùng.

Ví dụ minh họa với $c=60$.

| Chunk | Dense rank | BM25 rank | RRF score |
|---|---:|---:|---:|
| A | 1 | 10 | 0.030679 |
| B | 3 | 2 | **0.032002** |
| C | 10 | 1 | 0.030679 |

Chunk B có điểm RRF cao nhất nhờ thứ hạng cao ở cả hai retriever. Khi một chunk chỉ xuất hiện trong dense ranking, điểm RRF của chunk được tính từ duy nhất thứ hạng dense. Hàm `reciprocal_rank_fusion()` cộng điểm theo chỉ số chunk, kết quả chỉ có một bản ghi cho mỗi chunk. Các kết quả đồng điểm được xếp theo chỉ số chunk tăng dần.

RRF có tính đơn giản và tránh vấn đề lệch thang điểm. Tuy nhiên, phép tính chỉ sử dụng thứ hạng nên độ chênh lệch điểm gốc giữa các chunk bị mất. Hằng số $c$ lớn làm đóng góp của các thứ hạng gần nhau tương đối giống nhau. Độ sâu của danh sách candidate cũng ảnh hưởng đến kết quả fusion.

### 3.4. Hybrid — Weighted Score Fusion

Weighted Score Fusion giữ thông tin về độ chênh lệch điểm retrieval, chuẩn hóa từng nguồn điểm rồi tính tổng có trọng số. Triển khai hiện tại dùng Min-Max Normalization theo từng query trên toàn bộ chunk của chiến lược đang xét.

$$
\widehat{s}_m(q,d)=\frac{s_m(q,d)-\min_{d'}s_m(q,d')}{\max_{d'}s_m(q,d')-\min_{d'}s_m(q,d')}
$$

Điểm chuẩn hóa thuộc khoảng $[0,1]$. Nếu mọi chunk có cùng điểm, hàm `minmax_normalize()` trả về các giá trị 0 vì nguồn điểm đó không phân biệt thứ hạng. Điểm BM25 của chunk không khớp từ khóa được quy về 0 trước phép chuẩn hóa.

$$
s_{weighted}(q,d)=\alpha\widehat{s}_{dense}(q,d)+(1-\alpha)\widehat{s}_{BM25}(q,d)
$$

$\alpha\in[0,1]$ là trọng số của dense search. Benchmark sử dụng $\alpha=0.5$, tương ứng mức đóng góp bằng nhau từ hai nguồn điểm đã chuẩn hóa. $\alpha=1$ chỉ lấy thứ hạng dựa trên dense, còn $\alpha=0$ chỉ lấy các chunk khớp BM25.

Ví dụ minh họa với $\alpha=0.5$.

| Chunk | Cosine | BM25 | Dense chuẩn hóa | BM25 chuẩn hóa | Weighted score |
|---|---:|---:|---:|---:|---:|
| A | 0.90 | 0 | 1.0000 | 0.00 | 0.5000 |
| B | 0.80 | 8 | 0.8333 | 0.80 | **0.8167** |
| C | 0.30 | 10 | 0.0000 | 1.00 | 0.5000 |

Chunk B nhận điểm cao nhất sau khi kết hợp cả semantic similarity và lexical matching. Hàm `weighted_score_fusion()` thực hiện phép tính trên các chunk thuộc dense ranking, gán điểm BM25 mặc định bằng 0 cho chunk không khớp và sắp xếp giảm dần. Khi BM25 không trả kết quả, với $\alpha>0$, thứ hạng weighted tuân theo dense search.

Weighted Fusion cho phép điều chỉnh trọng số tùy theo tính chất câu hỏi. Điểm Min-Max phụ thuộc vào phân bố điểm của toàn bộ các chunk ở mỗi truy vấn, vì vậy trọng số phù hợp cần được xác định bằng thực nghiệm.

## 4. Phương pháp đánh giá và metric

[`scripts/evaluate_retrieval.py`](../scripts/evaluate_retrieval.py) tái tạo văn bản chung từ các bộ chunk, chuẩn hóa khoảng trắng và xác định vị trí từng đoạn `verbatim_span` trong ground-truth. Đối với từng đoạn căn cứ, hệ thống xác định tập chunk chứa các phần văn bản của đoạn đó. Một đoạn căn cứ được tính là truy xuất đầy đủ khi tất cả chunk chứa phần nội dung cần thiết đều được lấy vào kết quả.

Gọi $n=20$ là số câu hỏi, $m_i$ là số đoạn căn cứ cần truy xuất cho câu hỏi $i$, $G_{ij}$ là tập chunk cần cho đoạn căn cứ $j$, và $S_i$ là tập chunk được chọn. Số đoạn căn cứ được truy xuất đầy đủ là

$$
C_i=\sum_{j=1}^{m_i}\mathbb{1}[G_{ij}\subseteq S_i]
$$

### 4.1. Mean Reciprocal Rank (MRR)

MRR đo mức độ xuất hiện sớm của chunk liên quan đầu tiên trong danh sách xếp hạng.

$$
MRR=\frac{1}{n}\sum_{i=1}^{n}RR_i,\qquad
RR_i=\begin{cases}\frac{1}{r_i},&\text{tìm thấy chunk liên quan}\\0,&\text{không tìm thấy}\end{cases}
$$

$r_i$ là thứ hạng của chunk đầu tiên giao với ít nhất một đoạn căn cứ trong ground-truth. MRR của thử nghiệm được tính trên toàn bộ danh sách ứng viên. BM25 có thể trả về ít chunk hơn corpus, do đó trường hợp không tìm thấy chunk liên quan nhận $RR_i=0$.

MRR bằng 1 nghĩa là mọi câu hỏi đều có chunk liên quan tại rank 1. Chất lượng bao phủ toàn bộ các căn cứ được phản ánh thêm bằng Evidence Recall và All Evidence Rate.

### 4.2. Evidence Recall@K

$$
EvidenceRecall@K=\frac{1}{n}\sum_{i=1}^{n}\frac{C_i}{m_i}
$$

$S_i$ ở đây gồm tối đa K chunk đứng đầu. Metric dùng macro-average, nghĩa là tính tỷ lệ bao phủ riêng cho từng câu hỏi rồi lấy trung bình. Câu hỏi có nhiều đoạn căn cứ vẫn có trọng số tương đương câu hỏi chỉ có một đoạn căn cứ.

### 4.3. Hit Rate và All Evidence Rate

$$
HitRate@K=\frac{1}{n}\sum_{i=1}^{n}\mathbb{1}[C_i>0]
$$

$$
AllEvidenceRate@K=\frac{1}{n}\sum_{i=1}^{n}\mathbb{1}[C_i=m_i]
$$

Hit Rate đo tỷ lệ câu hỏi có ít nhất một đoạn căn cứ được truy xuất đầy đủ. All Evidence Rate đo tỷ lệ câu hỏi có toàn bộ căn cứ cần thiết. Hai metric này giúp phân tích các câu hỏi yêu cầu tổng hợp nhiều điều khoản.

### 4.4. Context Token Budget

Mỗi chunk có `token_count` được đo bằng tokenizer `cl100k_base`. Tổng số token context của một câu hỏi được tính như sau.

$$
ContextTokens_i=\sum_{d\in S_i}tokens(d)
$$

Với ngân sách 2.048 token, hệ thống lấy chunk từ hạng cao xuống thấp cho đến khi chunk kế tiếp làm tổng vượt quá giới hạn, sau đó dừng. Evidence Recall, Hit Rate và All Evidence Rate được tính lại trên danh sách đã chọn; Context Tokens là tổng token thực tế trung bình qua 20 câu hỏi. Cách đánh giá này giúp so sánh các chiến lược có độ dài chunk khác nhau.

## 5. Kết quả benchmark

### 5.1. MRR và Evidence Recall theo top-K

Giá trị in đậm là kết quả cao nhất của mỗi metric trong cùng chiến lược chunking, bao gồm các kết quả đồng hạng.

| Chunking | Retrieval | MRR | Recall@1 | Recall@3 | Recall@5 | Recall@10 |
|---|---|---:|---:|---:|---:|---:|
| Fixed-size | Dense | 0.9062 | 54.83% | 84.38% | 84.38% | 95.00% |
| Fixed-size | BM25 | 0.9500 | 66.70% | 98.38% | **99.38%** | **100.00%** |
| Fixed-size | Hybrid RRF | 0.9417 | 64.20% | 89.38% | **99.38%** | **100.00%** |
| Fixed-size | Hybrid Weighted | **1.0000** | **74.20%** | **99.38%** | **99.38%** | **100.00%** |
| Article-level | Dense | 0.8938 | 70.15% | 87.08% | 94.38% | **100.00%** |
| Article-level | BM25 | 0.9250 | 69.01% | **98.75%** | **98.75%** | 99.38% |
| Article-level | Hybrid RRF | **1.0000** | **83.01%** | 97.08% | **98.75%** | 99.38% |
| Article-level | Hybrid Weighted | 0.9750 | 79.01% | 97.08% | **98.75%** | **100.00%** |
| Clause-level | Dense | 0.9500 | 57.27% | **86.28%** | 92.41% | **98.04%** |
| Clause-level | BM25 | 0.9071 | 50.35% | 75.98% | 81.90% | 91.07% |
| Clause-level | Hybrid RRF | 0.9375 | 57.68% | 79.61% | 93.45% | 96.79% |
| Clause-level | Hybrid Weighted | **0.9600** | **60.35%** | 77.65% | **94.70%** | 97.20% |

### 5.2. Hit Rate, All Evidence Rate và context tại top-5

| Chunking | Retrieval | Hit Rate@5 | All Evidence Rate@5 | Context tokens trung bình |
|---|---|---:|---:|---:|
| Fixed-size | Dense | 85.00% | 80.00% | 2546.50 |
| Fixed-size | BM25 | 100.00% | 95.00% | 2560.00 |
| Fixed-size | Hybrid RRF | 100.00% | 95.00% | 2560.00 |
| Fixed-size | Hybrid Weighted | 100.00% | 95.00% | 2560.00 |
| Article-level | Dense | 95.00% | 90.00% | 2617.05 |
| Article-level | BM25 | 100.00% | 95.00% | 3474.90 |
| Article-level | Hybrid RRF | 100.00% | 95.00% | 3116.45 |
| Article-level | Hybrid Weighted | 100.00% | 95.00% | 3219.65 |
| Clause-level | Dense | 100.00% | 75.00% | 900.65 |
| Clause-level | BM25 | 95.00% | 60.00% | 1136.90 |
| Clause-level | Hybrid RRF | 100.00% | 75.00% | 1057.25 |
| Clause-level | Hybrid Weighted | 100.00% | 80.00% | 1031.40 |

### 5.3. Benchmark với ngân sách context 2.048 token

Giá trị Evidence Recall cao nhất trong mỗi chiến lược chunking được in đậm.

| Chunking | Retrieval | Evidence Recall | Hit Rate | All Evidence Rate | Context tokens trung bình |
|---|---|---:|---:|---:|---:|
| Fixed-size | Dense | 84.38% | 85.00% | 80.00% | 2034.50 |
| Fixed-size | BM25 | **99.38%** | 100.00% | 95.00% | 2048.00 |
| Fixed-size | Hybrid RRF | 94.38% | 95.00% | 90.00% | 2048.00 |
| Fixed-size | Hybrid Weighted | **99.38%** | 100.00% | 95.00% | 2048.00 |
| Article-level | Dense | 92.71% | 95.00% | 85.00% | 1525.90 |
| Article-level | BM25 | **98.75%** | 100.00% | 95.00% | 1556.90 |
| Article-level | Hybrid RRF | **98.75%** | 100.00% | 95.00% | 1566.75 |
| Article-level | Hybrid Weighted | **98.75%** | 100.00% | 95.00% | 1546.00 |
| Clause-level | Dense | **98.04%** | 100.00% | 90.00% | 1933.25 |
| Clause-level | BM25 | 93.57% | 100.00% | 80.00% | 1808.15 |
| Clause-level | Hybrid RRF | 96.79% | 100.00% | 85.00% | 1883.40 |
| Clause-level | Hybrid Weighted | **98.04%** | 100.00% | 90.00% | 1901.55 |

Kết quả đầy đủ cho từng câu hỏi, chunk ID, điểm retrieval và các metric tại mọi K được lưu trong [benchmark JSON](../evaluation/results/retrieval-comparison/145-2020-ND-CP-en.json). Các bảng làm tròn MRR đến bốn chữ số thập phân và tỷ lệ phần trăm đến hai chữ số thập phân.

## 6. Phân tích kết quả

### 6.1. Ảnh hưởng của chiến lược chunking

- **Fixed-size.** Hybrid Weighted đạt MRR 1,0000 và Evidence Recall 99,38% trong ngân sách 2.048 token. Mức recall này cao hơn dense 15 điểm phần trăm. BM25 cũng đạt recall 99,38% với cùng ngân sách, cho thấy tín hiệu từ khóa có đóng góp đáng kể trong cấu hình này. Hybrid Weighted cải thiện thêm thứ hạng chunk liên quan đầu tiên so với BM25.
- **Article-level.** Hybrid RRF đạt MRR 1,0000 và Recall@1 cao nhất trong 12 cấu hình (83,01%). RRF và Weighted đều đạt Evidence Recall 98,75% trong giới hạn 2.048 token. Weighted sử dụng trung bình 1.546 token, giúp giảm chi phí context so với các kết quả có recall tương đương tại Article-level.
- **Clause-level.** Dense đạt Recall@3, Recall@10 tốt và Evidence Recall 98,04% trong ngân sách context. Hybrid Weighted cải thiện MRR lên 0,9600 và Recall@5 lên 94,70%, đồng thời đạt cùng mức recall 98,04% với trung bình 1.901,55 token. BM25 riêng lẻ có Recall@5 thấp hơn dense trong thí nghiệm này. Do số chunk và độ dài chunk khác nhau, phân bố tần suất từ và IDF có thể góp phần giải thích sự khác biệt giữa các chiến lược; cần thử nghiệm kiểm soát thêm để xác định nguyên nhân.

### 6.2. RRF và Weighted Fusion

| Tiêu chí quan sát | Hybrid RRF | Hybrid Weighted |
|---|---|---|
| Cách hợp nhất | Theo vị trí của chunk trong các danh sách xếp hạng | Theo độ lớn điểm đã chuẩn hóa |
| Tham số benchmark | $c=60$ | $\alpha=0.5$ |
| MRR cao nhất | 1,0000 (Article-level) | 1,0000 (Fixed-size) |
| Recall trong 2.048 token cao nhất | 98,75% (Article-level) | 99,38% (Fixed-size) |
| Đánh đổi | Ít phụ thuộc thang điểm gốc, giảm thông tin về độ chênh lệch điểm | Giữ độ chênh lệch điểm tương đối, phụ thuộc phép chuẩn hóa và trọng số |

Trong dữ liệu hiện tại, Weighted Fusion đạt recall trong context budget cao nhất hoặc đồng hạng cao nhất ở cả ba chiến lược chunking. Article-level + RRF thể hiện ưu thế ở vị trí đầu của danh sách, với MRR và Recall@1 cao nhất cho Article-level. Do các metric phản ánh những khía cạnh khác nhau của retrieval, việc lựa chọn cấu hình cần gắn với ngân sách context và nhu cầu truy xuất nhiều đoạn căn cứ.

### 6.3. Ví dụ thực tế về cách hai phương pháp fusion xếp hạng

Câu hỏi `145-2020-ND-CP-en-001` hỏi thời hạn người sử dụng lao động phải lập sổ quản lý lao động sau khi bắt đầu hoạt động. Cả bốn phương pháp trên bộ Clause-level đều trả về chunk `145-2020-ND-CP-en:clause_level:0014` (Điều 3, Khoản 1) ở hạng đầu.

| Retrieval | Rank | Score từ benchmark |
|---|---:|---:|
| Dense | 1 | 0.785770 |
| BM25 | 1 | 21.301126 |
| Hybrid RRF | 1 | 0.032787 |
| Hybrid Weighted | 1 | 1.000000 |

RRF tính điểm $1/(60+1)+1/(60+1)\approx0.032787$. Với Weighted Fusion, chunk này có điểm lớn nhất ở cả dense và BM25 nên mỗi điểm chuẩn hóa bằng 1, cho kết quả $0.5\times1+0.5\times1=1$. Cùng một chunk có các thang điểm retrieval khác nhau, vì vậy khi so sánh phương pháp cần sử dụng thứ hạng và metric dựa trên ground-truth.

### 6.4. Vì sao MRR bằng 1 vẫn có thể thiếu căn cứ?

Fixed-size + Hybrid Weighted có MRR 1,0000, nhưng Evidence Recall trong ngân sách context chỉ đạt 99,38%. Cụ thể, câu hỏi `145-2020-ND-CP-en-009` về thời gian nghỉ giữa ca và giới hạn giờ làm thêm có tám đoạn căn cứ cần truy xuất. Kết quả có chunk liên quan ở rank 1, nhưng chỉ bao phủ đầy đủ bảy trong tám đoạn căn cứ với 2.048 token.

| Metric của câu hỏi 009 | Giá trị |
|---|---:|
| Reciprocal Rank | 1,0000 |
| Evidence Recall | 87,50% |
| Hit Rate | 100,00% |
| All Evidence Rate | 0,00% |
| Context Tokens | 2048 |

19 câu hỏi còn lại đạt Evidence Recall 100% trong cùng cấu hình và ngân sách. Do phép macro-average, recall tổng hợp là $(19+7/8)/20=0.99375$ (99,38%). Ví dụ này minh họa giá trị của việc đo cả thứ hạng đầu tiên lẫn khả năng bao phủ đầy đủ các căn cứ, đặc biệt với truy vấn pháp luật liên quan đến nhiều điều khoản.

## 7. Giới hạn thí nghiệm

- Benchmark sử dụng 20 câu hỏi tiếng Anh của một văn bản. Kết luận thực nghiệm cần được đánh giá thêm trên các văn bản khác, truy vấn tiếng Việt và truy vấn đa văn bản.
- Các tham số $k_1=1.5$, $b=0.75$, $c=60$ và $\alpha=0.5$ được cố định trong lần thử nghiệm này. Chưa có kết quả tối ưu tham số trên tập validation độc lập.
- BM25 dùng tokenizer Unicode đơn giản theo chữ và số. Tác động của tách từ tiếng Việt, stemming và xử lý số hiệu pháp lý cần được kiểm chứng riêng.
- Hybrid thực hiện tìm kiếm exhaustive trên toàn bộ chunk trong dense index và các chunk khớp BM25. Thời gian truy vấn và bộ nhớ khi mở rộng corpus chưa được đo trong benchmark này.
- Các metric đánh giá chất lượng truy xuất căn cứ. Chất lượng câu trả lời do LLM sinh ra và hiệu quả của graph expansion, reranking hoặc parent-child retrieval thuộc các thí nghiệm riêng.

## 8. Tái lập thử nghiệm

Chạy từ thư mục gốc `VN-Legal-RAG` với môi trường và model local đã được chuẩn bị theo [README](../README.md). Các lệnh sau kiểm tra lần lượt bốn phương pháp trên cùng truy vấn và chiến lược Clause-level.

```powershell
$query = "How soon after commencing operations must an employer create employee management books?"
.\.venv\Scripts\python.exe -B scripts/retrieval.py --method dense --strategy clause_level --query $query --top-k 5
.\.venv\Scripts\python.exe -B scripts/retrieval.py --method bm25 --strategy clause_level --query $query --top-k 5
.\.venv\Scripts\python.exe -B scripts/retrieval.py --method hybrid --fusion rrf --strategy clause_level --query $query --top-k 5
.\.venv\Scripts\python.exe -B scripts/retrieval.py --method hybrid --fusion weighted --alpha 0.5 --strategy clause_level --query $query --top-k 5
```

Đánh giá toàn bộ 12 cấu hình bằng lệnh sau.

```powershell
.\.venv\Scripts\python.exe -B scripts/evaluate_retrieval.py --compare
```

Kết quả được lưu vào [`evaluation/results/retrieval-comparison/145-2020-ND-CP-en.json`](../evaluation/results/retrieval-comparison/145-2020-ND-CP-en.json). JSON chứa model revision, checksum ground-truth, checksum chunk/vector index, tham số retrieval, metric tổng hợp và kết quả theo từng câu hỏi. Checksum của ground-truth dùng cho thí nghiệm là `307bb493ebc8a56737219fb1db411622889afcc807afeaa3820fdfde2754e4a9`.

Lệnh `scripts/evaluate_retrieval.py` ở chế độ mặc định đánh giá dense riêng và xuất ra [file baseline dense](../evaluation/results/bge-m3/145-2020-ND-CP-en.json). Kết quả dense trong benchmark so sánh đã được đối chiếu với các metric tổng hợp của baseline và khớp trên cả ba chiến lược chunking.
