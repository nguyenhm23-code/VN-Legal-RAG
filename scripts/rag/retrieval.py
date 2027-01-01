"""Search legal chunks using dense, BM25 or hybrid retrieval."""

import argparse
import json
import math
import re
import unicodedata
from collections import Counter

import numpy as np

from scripts.rag.embedding import STRATEGIES, VARIANT_ID, encode_texts, load_model
from scripts.rag.vector_store import cosine_search, load_index, load_scored_chunks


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


def search_chunks(index_ids, query, query_vector, top_k=3):
    """Fuse dense and BM25 rankings across all selected documents."""
    rows = load_scored_chunks(index_ids, query_vector)
    if not rows:
        return []

    chunks = [chunk for _, chunk, _ in rows]
    dense_ranked = [(i, score) for i, (_, _, score) in enumerate(rows)]
    dense_ranked.sort(key=lambda item: item[1], reverse=True)
    bm25_ranked = BM25Index(chunks).search(query, top_k=len(chunks))
    ranked = reciprocal_rank_fusion(dense_ranked, bm25_ranked, top_k)
    return [(rows[i][0], chunks[i]) for i, _ in ranked]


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
    parser.add_argument("--variant", default=VARIANT_ID)
    parser.add_argument("--strategy", choices=STRATEGIES, default="clause_level")
    parser.add_argument("--method", choices=("dense", "bm25", "hybrid"), default="hybrid")
    parser.add_argument("--fusion", choices=("rrf", "weighted"), default="rrf", help="Hybrid fusion method")
    parser.add_argument("--alpha", type=float, default=0.5, help="Dense weight for weighted fusion")
    parser.add_argument("--query", required=True)
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    if args.top_k < 1:
        parser.error("--top-k must be positive")
    if not 0 <= args.alpha <= 1:
        parser.error("--alpha must be between 0 and 1")

    manifest, chunks, index_id = load_index(args.strategy, args.variant)
    if args.method == "bm25":
        ranked = BM25Index(chunks).search(args.query, args.top_k)
    else:
        model, revision = load_model()
        if manifest["model_revision"] != revision["revision"]:
            raise ValueError("Query model revision does not match the indexed embeddings")
        query_vectors, _ = encode_texts(model, [args.query])
        if args.method == "hybrid":
            dense_ranked = cosine_search(index_id, query_vectors[0], top_k=len(chunks))
            bm25_ranked = BM25Index(chunks).search(args.query, top_k=len(chunks))
            if args.fusion == "rrf":
                ranked = reciprocal_rank_fusion(dense_ranked, bm25_ranked, args.top_k)
            else:
                ranked = weighted_score_fusion(dense_ranked, bm25_ranked, args.top_k, args.alpha)
        else:
            ranked = cosine_search(index_id, query_vectors[0], args.top_k)

    for rank, (index, score) in enumerate(ranked, start=1):
        chunk = chunks[index]
        result = {"rank": rank, "score": round(score, 6), "chunk_id": chunk["chunk_id"],
                  "article": chunk["article"], "clause": chunk["clause"],
                  "source_locator": chunk["source_locator"], "content": chunk["content"]}
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
