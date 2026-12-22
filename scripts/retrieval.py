"""Search legal chunks using dense, BM25 or hybrid retrieval."""

import argparse
import hashlib
import io
import json
import math
import re
import unicodedata
from collections import Counter

import numpy as np

from embedding import CHUNKS_DIR, INDEX_DIR, ROOT, STRATEGIES, VARIANT_ID, encode_texts, load_model


def load_chunks(strategy):
    path = CHUNKS_DIR / strategy / f"{VARIANT_ID}.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload["strategy"] != strategy or payload["variant_id"] != VARIANT_ID:
        raise ValueError(f"Unexpected strategy or variant in {path.name}")
    return payload["chunks"]


def load_index(strategy):
    path = INDEX_DIR / strategy / f"{VARIANT_ID}.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))

    raw_chunks = (ROOT / manifest["chunk_file"]).read_bytes()
    if hashlib.sha256(raw_chunks).hexdigest() != manifest["chunk_file_sha256"]:
        raise ValueError(f"Chunks for {strategy} have changed. Rebuild their embeddings.")
    chunks = json.loads(raw_chunks)["chunks"]
    if [chunk["chunk_id"] for chunk in chunks] != manifest["chunk_ids"]:
        raise ValueError(f"Chunk order does not match the {strategy} index")

    raw_vectors = (ROOT / manifest["vector_file"]).read_bytes()
    if hashlib.sha256(raw_vectors).hexdigest() != manifest["vector_sha256"]:
        raise ValueError(f"Vector file checksum does not match the {strategy} manifest")
    vectors = np.load(io.BytesIO(raw_vectors), allow_pickle=False)
    if vectors.shape != (len(chunks), manifest["dimensions"]):
        raise ValueError(f"Vector shape does not match the {strategy} index")
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5):
        raise ValueError(f"Vectors in {strategy} are not L2-normalized")
    return manifest, chunks, vectors


def cosine_search(vectors, query_vector, top_k=5):
    """Return (chunk index, cosine score) for the highest-scoring vectors."""
    if top_k < 1:
        raise ValueError("top_k must be positive")
    query = np.asarray(query_vector, dtype=np.float32)
    norm = np.linalg.norm(query)
    if query.shape != (vectors.shape[1],) or not np.isfinite(norm) or norm <= 0:
        raise ValueError("Invalid query vector")

    # Indexed vectors are unit length, so a dot product gives cosine similarity.
    scores = vectors @ (query / norm)
    indices = np.argsort(-scores, kind="stable")[:top_k]
    return [(int(index), float(scores[index])) for index in indices]


def tokenize(text):
    """Extract case-insensitive Unicode words and numbers."""
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFC", text).casefold())


class BM25Index:
    def __init__(self, chunks, k1=1.5, b=0.75):
        if not math.isfinite(k1) or k1 < 0 or not 0 <= b <= 1:
            raise ValueError("BM25 requires k1 >= 0 and 0 <= b <= 1")
        self.k1 = k1
        self.b = b
        self.term_frequencies = [Counter(tokenize(chunk["content"])) for chunk in chunks]
        self.document_lengths = [sum(frequencies.values()) for frequencies in self.term_frequencies]
        document_count = len(chunks)
        total_length = sum(self.document_lengths)
        if not document_count or not total_length:
            raise ValueError("BM25 requires a corpus containing searchable tokens")
        self.average_length = total_length / document_count

        document_frequencies = Counter()
        for frequencies in self.term_frequencies:
            document_frequencies.update(frequencies.keys())
        self.idf = {
            term: math.log1p((document_count - count + 0.5) / (count + 0.5))
            for term, count in document_frequencies.items()
        }

    def search(self, query, top_k=5):
        """Return (chunk index, BM25 score) for chunks matching query terms."""
        if top_k < 1:
            raise ValueError("top_k must be positive")
        query_terms = [term for term in dict.fromkeys(tokenize(query)) if term in self.idf]
        if not query_terms:
            return []

        results = []
        for index, (frequencies, length) in enumerate(zip(self.term_frequencies, self.document_lengths)):
            normalization = self.k1 * (1 - self.b + self.b * length / self.average_length)
            score = 0.0
            for term in query_terms:
                frequency = frequencies[term]
                if frequency:
                    score += self.idf[term] * frequency * (self.k1 + 1) / (frequency + normalization)
            if score > 0:
                results.append((index, score))

        results.sort(key=lambda result: result[1], reverse=True)
        return results[:top_k]


def reciprocal_rank_fusion(dense_ranked, bm25_ranked, top_k=5, rank_constant=60):
    """Combine rankings using the reciprocal rank of each chunk."""
    if top_k < 1:
        raise ValueError("top_k must be positive")
    if not math.isfinite(rank_constant) or rank_constant < 0:
        raise ValueError("rank_constant must be nonnegative and finite")

    scores = Counter()
    for ranked in (dense_ranked, bm25_ranked):
        for rank, (index, _) in enumerate(ranked, start=1):
            scores[index] += 1 / (rank_constant + rank)

    return sorted(scores.items(), key=lambda item: (-item[1], item[0]))[:top_k]


def minmax_normalize(scores):
    minimum, maximum = scores.min(), scores.max()
    if maximum == minimum:
        return np.zeros_like(scores)
    return (scores - minimum) / (maximum - minimum)


def weighted_score_fusion(dense_ranked, bm25_ranked, top_k=5, alpha=0.5):
    """Combine min-max normalized scores over the complete dense ranking."""
    if top_k < 1:
        raise ValueError("top_k must be positive")
    if not 0 <= alpha <= 1:
        raise ValueError("alpha must be between 0 and 1")

    dense_scores = dict(dense_ranked)
    bm25_scores = dict(bm25_ranked)
    if not bm25_scores.keys() <= dense_scores.keys():
        raise ValueError("Dense ranking must contain all BM25 candidates")
    if not dense_scores:
        return []

    indices = sorted(dense_scores)
    dense_values = np.array([dense_scores[index] for index in indices])
    # BM25 only returns matches. Every other chunk has a raw BM25 score of zero.
    bm25_values = np.array([bm25_scores.get(index, 0.0) for index in indices])
    scores = alpha * minmax_normalize(dense_values) + (1 - alpha) * minmax_normalize(bm25_values)

    results = [(index, float(score)) for index, score in zip(indices, scores)
               if alpha > 0 or index in bm25_scores]
    results.sort(key=lambda item: item[1], reverse=True)
    return results[:top_k]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strategy", choices=STRATEGIES, default="clause_level")
    parser.add_argument("--method", choices=("dense", "bm25", "hybrid"), default="dense")
    parser.add_argument("--fusion", choices=("rrf", "weighted"), default="rrf", help="Hybrid fusion method")
    parser.add_argument("--alpha", type=float, default=0.5, help="Dense weight for weighted fusion")
    parser.add_argument("--query", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be positive")
    if not 0 <= args.alpha <= 1:
        parser.error("--alpha must be between 0 and 1")

    if args.method == "bm25":
        chunks = load_chunks(args.strategy)
        ranked = BM25Index(chunks).search(args.query, args.top_k)
    else:
        manifest, chunks, vectors = load_index(args.strategy)
        model, revision = load_model()
        if manifest["model_revision"] != revision["revision"]:
            raise ValueError("Query model revision does not match the indexed embeddings")
        query_vectors, _ = encode_texts(model, [args.query])
        if args.method == "hybrid":
            dense_ranked = cosine_search(vectors, query_vectors[0], top_k=len(chunks))
            bm25_ranked = BM25Index(chunks).search(args.query, top_k=len(chunks))
            if args.fusion == "rrf":
                ranked = reciprocal_rank_fusion(dense_ranked, bm25_ranked, args.top_k)
            else:
                ranked = weighted_score_fusion(dense_ranked, bm25_ranked, args.top_k, args.alpha)
        else:
            ranked = cosine_search(vectors, query_vectors[0], args.top_k)

    for rank, (index, score) in enumerate(ranked, start=1):
        chunk = chunks[index]
        result = {"rank": rank, "score": round(score, 6), "chunk_id": chunk["chunk_id"],
                  "article": chunk["article"], "clause": chunk["clause"],
                  "source_locator": chunk["source_locator"], "content": chunk["content"]}
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
