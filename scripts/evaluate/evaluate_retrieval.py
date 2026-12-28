"""Evaluate retrieval against verified evidence for each selected document variant."""

import argparse
import hashlib
import json
import statistics
from pathlib import Path
from time import perf_counter
import unicodedata

from scripts.rag.embedding import ROOT, STRATEGIES, VARIANT_ID, encode_texts, load_model
from scripts.rag.retrieval import RERANK_DEPTH, RERANK_MODEL, load_reranker, rerank
from scripts.rag.retrieval import BM25Index, cosine_search, load_index, reciprocal_rank_fusion, weighted_score_fusion


GROUND_TRUTH = ROOT / "evaluation" / "ground-truth" / "145-2020-ND-CP" / "en.json"
OUTPUT_PATH = ROOT / "evaluation" / "results" / "bge-m3" / f"{VARIANT_ID}.json"
COMPARISON_PATH = ROOT / "evaluation" / "results" / "retrieval-comparison" / f"{VARIANT_ID}.json"
TOP_K = (1, 3, 5, 10)
CONTEXT_BUDGET = 2048
BM25_PARAMETERS = {"k1": 1.5, "b": 0.75}
RRF_PARAMETERS = {"rank_constant": 60}
WEIGHTED_PARAMETERS = {"alpha": 0.5}
HYBRID_METHODS = ("hybrid_rrf", "hybrid_weighted")
METHODS = ("dense", "bm25", *HYBRID_METHODS)


def reconstruct_text(chunks):
    separator = "\n\n"
    offset = 0
    intervals = []
    for index, chunk in enumerate(chunks):
        if index:
            offset += len(separator)
        start = offset
        offset += len(chunk["content"])
        intervals.append((start, offset))
    return separator.join(chunk["content"] for chunk in chunks), intervals


def normalize_with_offsets(text):
    """Collapse whitespace while retaining the original character positions."""
    if unicodedata.normalize("NFC", text) != text:
        raise ValueError("Canonical text must already be NFC-normalized")
    characters = []
    offsets = []
    for index, character in enumerate(text):
        if character.isspace():
            if not characters or characters[-1] == " ":
                continue
            character = " "
        characters.append(character)
        offsets.append(index)
    if characters and characters[-1] == " ":
        characters.pop()
        offsets.pop()
    return "".join(characters), offsets


def find_evidence(questions, canonical_text):
    normalized, offsets = normalize_with_offsets(canonical_text)
    result = {}
    for question in questions:
        evidence_intervals = []
        for evidence in question["expected_evidence"]:
            span = " ".join(unicodedata.normalize("NFC", evidence["verbatim_span"]).split())
            start = normalized.find(span)
            if not span or start < 0 or normalized.find(span, start + 1) >= 0:
                raise ValueError(f"Evidence missing or ambiguous for {question['id']}: {span[:100]}")
            evidence_intervals.append((offsets[start], offsets[start + len(span) - 1] + 1))
        result[question["id"]] = evidence_intervals
    return result


def required_chunks(evidence_intervals, chunk_intervals, canonical_text):
    """An evidence span is complete only if every overlapping text chunk is retrieved."""
    requirements = []
    for start, end in evidence_intervals:
        required = set()
        for index, (chunk_start, chunk_end) in enumerate(chunk_intervals):
            left, right = max(start, chunk_start), min(end, chunk_end)
            if left < right and canonical_text[left:right].strip():
                required.add(index)
        if not required:
            raise ValueError("No chunk contains the expected evidence")
        requirements.append(required)
    return requirements


def score_selection(ranked_indices, requirements, chunks):
    selected = set(ranked_indices)
    covered = sum(required <= selected for required in requirements)
    return {
        "evidence_recall": covered / len(requirements),
        "hit_rate": float(covered > 0),
        "all_evidence_rate": float(covered == len(requirements)),
        "context_tokens": sum(chunks[index]["token_count"] for index in ranked_indices),
    }


def select_token_budget(ranked_indices, chunks):
    selected = []
    tokens = 0
    for index in ranked_indices:
        tokens += chunks[index]["token_count"]
        if tokens > CONTEXT_BUDGET:
            break
        selected.append(index)
    return selected


def evaluate_ranking(question_id, ranked, requirements, chunks):
    ranked_indices = [index for index, _ in ranked]
    relevant = set().union(*requirements)
    first_rank = next((rank for rank, index in enumerate(ranked_indices, start=1) if index in relevant), None)
    return {
        "question_id": question_id,
        "mrr": 1 / first_rank if first_rank is not None else 0.0,
        "metrics_at_k": {str(k): score_selection(ranked_indices[:k], requirements, chunks) for k in TOP_K},
        "metrics_at_token_budget": score_selection(select_token_budget(ranked_indices, chunks), requirements, chunks),
        "required_chunk_ids": [[chunks[index]["chunk_id"] for index in sorted(required)]
                               for required in requirements],
        "top_results": [{"chunk_id": chunks[index]["chunk_id"], "score": round(score, 6)}
                        for index, score in ranked[:max(TOP_K)]],
    }


def summarize_results(results):
    def average(rows):
        return {key: statistics.fmean(row[key] for row in rows) for key in rows[0]}

    summary = {
        "mrr": statistics.fmean(row["mrr"] for row in results),
        "metrics_at_k": {str(k): average([row["metrics_at_k"][str(k)] for row in results]) for k in TOP_K},
        "metrics_at_token_budget": average([row["metrics_at_token_budget"] for row in results]),
    }
    return {"summary": summary, "questions": results}


def evaluate_strategy(strategy, index_data, query_vectors, questions, evidence, canonical_text, compare=False, reranker=None, hybrid_only=False):
    _, chunks, index_id = index_data
    text, intervals = reconstruct_text(chunks)
    if canonical_text != text:
        raise ValueError(f"{strategy} does not reconstruct the common source text")
    if len(questions) != len(query_vectors):
        raise ValueError("Each question must have exactly one query vector")

    compare = compare or hybrid_only
    methods = METHODS if compare else ("dense",)
    if hybrid_only:
        methods = HYBRID_METHODS
    if reranker is not None:
        methods = (*methods, "hybrid_rrf_reranked")
    results = {method: [] for method in methods}
    bm25_index = BM25Index(chunks, **BM25_PARAMETERS) if compare else None
    for question, query_vector in zip(questions, query_vectors):
        requirements = required_chunks(evidence[question["id"]], intervals, canonical_text)
        dense_ranked = cosine_search(index_id, query_vector, top_k=len(chunks))
        rankings = {"dense": dense_ranked}
        if compare:
            bm25_ranked = bm25_index.search(question["question"], top_k=len(chunks))
            rankings.update({
                "bm25": bm25_ranked,
                "hybrid_rrf": reciprocal_rank_fusion(dense_ranked, bm25_ranked, len(chunks), **RRF_PARAMETERS),
                "hybrid_weighted": weighted_score_fusion(dense_ranked, bm25_ranked, len(chunks), **WEIGHTED_PARAMETERS),
            })
        if reranker is not None:
            started = perf_counter()
            rankings["hybrid_rrf_reranked"] = rerank(reranker, question["question"], rankings["hybrid_rrf"], chunks)
            elapsed = perf_counter() - started
        for method in methods:
            ranked = rankings[method]
            results[method].append(evaluate_ranking(question["id"], ranked, requirements, chunks))

        if reranker is not None:
            results["hybrid_rrf_reranked"][-1]["rerank_seconds"] = elapsed

    summaries = {method: summarize_results(rows) for method, rows in results.items()}
    return summaries if compare else summaries["dense"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", action="store_true", help="Benchmark all four retrieval methods")
    parser.add_argument("--rerank", action="store_true", help="Compare hybrid RRF before and after reranking")
    parser.add_argument("--limit", type=int, help="Use the first N verified, answerable questions")
    parser.add_argument("--hybrid-only", action="store_true", help="Evaluate only RRF and weighted fusion")
    parser.add_argument("--variant", nargs="+", default=[VARIANT_ID], help="Document-language IDs")
    args = parser.parse_args()
    if args.hybrid_only and args.rerank:
        parser.error("--hybrid-only excludes reranking")
    if args.hybrid_only:
        args.compare = True
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.rerank:
        args.compare = True

    model, revision = load_model()
    for variant in dict.fromkeys(args.variant):
        run_benchmark(args, variant, model, revision)


def run_benchmark(args, variant, model, revision):
    if Path(variant).name != variant:
        raise ValueError("Expected a document-language ID")
    document, language = variant.rsplit("-", 1)
    ground_truth = GROUND_TRUTH.parents[1] / document / f"{language}.json"
    raw = ground_truth.read_bytes()
    questions = [question for question in json.loads(raw)
                 if question["answerable_in_corpus"] and question["verification_status"] == "source_verified"]
    questions = questions[:args.limit]
    if any(item["variant_id"] != variant for q in questions for item in q["expected_evidence"]):
        raise ValueError(f"Evidence from another variant in {ground_truth}")
    if not questions:
        raise ValueError("No verified, answerable questions to evaluate")

    indexes = {strategy: load_index(strategy, variant) for strategy in STRATEGIES}
    canonical_text, _ = reconstruct_text(indexes["article_level"][1])
    evidence = find_evidence(questions, canonical_text)

    if any(index[0]["model_revision"] != revision["revision"] for index in indexes.values()):
        raise ValueError("Query model revision does not match all indexes")
    query_vectors, _ = encode_texts(model, [question["question"] for question in questions])
    reranker = load_reranker() if args.rerank else None
    results = {
        strategy: evaluate_strategy(strategy, indexes[strategy], query_vectors, questions, evidence,
                                    canonical_text, compare=args.compare, reranker=reranker,
                                    hybrid_only=args.hybrid_only)
        for strategy in STRATEGIES
    }
    output = {
        "variant_id": variant,
        "model_id": revision["repo_id"],
        "model_revision": revision["revision"],
        "similarity": "cosine",
        "ground_truth_path": ground_truth.relative_to(ROOT).as_posix(),
        "ground_truth_sha256": hashlib.sha256(raw).hexdigest(),
        "question_count": len(questions),
        "evidence_span_count": sum(len(question["expected_evidence"]) for question in questions),
        "context_token_budget": CONTEXT_BUDGET,
        "metric_definitions": {
            "mrr": "Reciprocal rank of the first chunk overlapping any expected evidence span.",
            "evidence_recall": "Fraction of expected evidence spans fully covered by the retrieved chunks (macro-average).",
            "hit_rate": "Fraction of questions with at least one complete evidence span retrieved.",
            "all_evidence_rate": "Fraction of questions with every expected evidence span retrieved.",
            "context_tokens": "Sum of cl100k_base token counts of retrieved chunks.",
        },
        "strategies": results,
    }
    output_path = COMPARISON_PATH if args.compare else OUTPUT_PATH
    if args.compare:
        output.pop("similarity")
        output["retrieval_methods"] = {
            "dense": {"similarity": "cosine", "candidates": "all chunks"},
            "bm25": {**BM25_PARAMETERS, "tokenizer": "NFC casefolded Unicode words and numbers",
                     "candidates": "positive BM25 scores only"},
            "hybrid_rrf": {**RRF_PARAMETERS, "fusion": "reciprocal rank fusion"},
            "hybrid_weighted": {**WEIGHTED_PARAMETERS, "normalization": "min-max over all chunks",
                                "missing_bm25_score": 0.0},
        }
        output["top_k"] = list(TOP_K)
        output["indexes"] = {
            strategy: {key: manifest[key] for key in ("chunk_count", "chunk_file_sha256", "vector_sha256")}
            for strategy, (manifest, _, _) in indexes.items()
        }
    if args.rerank:
        output["retrieval_methods"]["hybrid_rrf_reranked"] = {
            "model": RERANK_MODEL, "depth": RERANK_DEPTH, "tail": "original RRF order"
        }
        output_path = ROOT / "evaluation" / "results" / "rerank" / output_path.name
    if args.hybrid_only:
        output["retrieval_methods"] = {key: value for key, value in output["retrieval_methods"].items()
                                       if key in HYBRID_METHODS}
        output["candidate_methods"] = {"dense": "cosine", "bm25": BM25_PARAMETERS}
        output_path = ROOT / "evaluation" / "results" / "hybrid" / output_path.name
    output_path = output_path.with_name(f"{variant}.json")
    if args.limit:
        output_path = output_path.with_stem(f"{output_path.stem}-first-{args.limit}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    for strategy, result in results.items():
        if args.compare:
            for method, method_result in result.items():
                summary = method_result["summary"]
                print(strategy, method, f"MRR={summary['mrr']:.4f}",
                      f"Recall@5={summary['metrics_at_k']['5']['evidence_recall']:.2%}",
                      f"Budget recall={summary['metrics_at_token_budget']['evidence_recall']:.2%}")
        else:
            print(strategy, json.dumps(result["summary"], indent=2))
    print(output_path.relative_to(ROOT))


if __name__ == "__main__":
    main()
