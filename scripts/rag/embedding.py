"""Create local, normalized BGE-M3 dense embeddings for article-level and clause-level chunks."""

import argparse
import hashlib
import io
import json
import os
import time
from pathlib import Path

import numpy as np
import torch

from scripts.rag.vector_store import initialize, save_index


ROOT = Path(__file__).resolve().parents[2]
VARIANT_ID = "145-2020-ND-CP-en"
DEFAULT_VARIANTS = (
    "10-2012-QH13-en",
    "05-2015-ND-CP-en",
    "148-2018-ND-CP-en",
    "45-2019-QH14-en",
    VARIANT_ID,
)
MODEL_DIR = ROOT / "models" / "bge-m3"
CHUNKS_DIR = ROOT / "data" / "processed" / "chunks"
INDEX_DIR = ROOT / "data" / "processed" / "index" / "bge-m3"
STRATEGIES = ("article_level", "clause_level")


def load_model():
    # This environment reuses the system's CUDA PyTorch. Select that backend
    # explicitly so unrelated TensorFlow/Keras installations are not imported.
    os.environ["USE_TF"] = "0"
    os.environ["USE_TORCH"] = "1"
    os.environ.setdefault("HF_HOME", str(ROOT / "models" / ".huggingface"))
    from sentence_transformers import SentenceTransformer

    revision = json.loads((MODEL_DIR / "model_revision.json").read_text(encoding="utf-8"))
    device = "cuda" if torch.cuda.is_available() else "cpu"
    dtype = torch.float16 if device == "cuda" else torch.float32
    model = SentenceTransformer(
        str(MODEL_DIR),
        device=device,
        model_kwargs={"torch_dtype": dtype},
        local_files_only=True,
        trust_remote_code=False,
    )
    if model.get_sentence_embedding_dimension() != 1024:
        raise ValueError("Expected BGE-M3 embeddings with 1024 dimensions")
    print(f"BGE-M3 revision {revision['revision']} on {model.device}; max length {model.max_seq_length}")
    return model, revision


def encode_texts(model, texts, batch_size=4, show_progress=False):
    """Encode complete texts and normalize the resulting float32 vectors."""
    if not texts or any(not text.strip() for text in texts):
        raise ValueError("Embedding inputs must contain nonempty text")

    token_lengths = [len(model.tokenizer.encode(text, add_special_tokens=True, truncation=False))
                     for text in texts]
    if max(token_lengths) > model.max_seq_length:
        raise ValueError(f"Input exceeds BGE-M3's configured limit of {model.max_seq_length} tokens")

    result = model.encode(texts, batch_size=batch_size, normalize_embeddings=True,
                          convert_to_numpy=True, show_progress_bar=show_progress)
    vectors = np.asarray(result, dtype=np.float32)
    if vectors.shape != (len(texts), 1024):
        raise ValueError(f"Unexpected embedding shape: {vectors.shape}")
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    if not np.isfinite(vectors).all() or np.any(norms <= 0):
        raise ValueError("Embedding model returned invalid vectors")
    # Normalize again in float32 because inference may have used float16.
    return vectors / norms, token_lengths


def import_index(strategy):
    """Validate the original on-disk artifacts before publishing them."""
    directory = INDEX_DIR / strategy
    manifest = json.loads((directory / f"{VARIANT_ID}.json").read_bytes())
    raw = (CHUNKS_DIR / strategy / f"{VARIANT_ID}.json").read_bytes()
    payload = json.loads(raw)
    for metadata in (manifest, payload):
        if metadata["strategy"] != strategy or metadata["variant_id"] != VARIANT_ID:
            raise ValueError(f"Unexpected strategy or variant for {strategy}")
    if hashlib.sha256(raw).hexdigest() != manifest["chunk_file_sha256"]:
        raise ValueError(f"Chunks for {strategy} have changed. Rebuild their embeddings.")
    binary = (directory / f"{VARIANT_ID}.npy").read_bytes()
    if hashlib.sha256(binary).hexdigest() != manifest["vector_sha256"]:
        raise ValueError(f"Invalid vector checksum for {strategy}")
    vectors = np.load(io.BytesIO(binary), allow_pickle=False)
    save_index(manifest, payload["chunks"], vectors)
    print(f"{strategy}: {len(vectors)} vectors in PostgreSQL")


def build_index(strategy, model, revision, batch_size, variant=VARIANT_ID):
    path = CHUNKS_DIR / strategy / f"{variant}.json"
    raw = path.read_bytes()
    payload = json.loads(raw)
    if payload["strategy"] != strategy or payload["variant_id"] != variant:
        raise ValueError(f"Unexpected strategy or variant in {path.name}")
    chunks = payload["chunks"]
    chunk_ids = [chunk["chunk_id"] for chunk in chunks]
    if len(set(chunk_ids)) != len(chunk_ids):
        raise ValueError(f"Duplicate chunk IDs in {strategy}")

    start = time.perf_counter()
    vectors, lengths = encode_texts(model, [chunk["content"] for chunk in chunks],
                                    batch_size=batch_size, show_progress=True)
    elapsed = time.perf_counter() - start
    manifest = {
        "strategy": strategy,
        "variant_id": variant,
        "model_id": revision["repo_id"],
        "model_revision": revision["revision"],
        "embedding_input": "content",
        "similarity": "cosine",
        "normalized": True,
        "dtype": str(vectors.dtype),
        "inference_dtype": str(next(model.parameters()).dtype),
        "device": str(model.device),
        "dimensions": vectors.shape[1],
        "chunk_count": len(chunks),
        "max_model_input_tokens": max(lengths),
        "model_max_seq_length": model.max_seq_length,
        "embedding_seconds": round(elapsed, 3),
        "chunk_file": path.relative_to(ROOT).as_posix(),
        "chunk_file_sha256": hashlib.sha256(raw).hexdigest(),
        "chunk_ids": chunk_ids,
    }
    manifest["vector_sha256"] = hashlib.sha256(vectors.tobytes()).hexdigest()
    save_index(manifest, chunks, vectors)
    print(f"{strategy}: {vectors.shape} in {elapsed:.2f}s; longest input {max(lengths)} tokens")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--strategy", choices=STRATEGIES, help="Embed just one strategy")
    parser.add_argument("--batch-size", type=int, default=5)
    parser.add_argument("--import-existing", action="store_true", help="Import existing JSON and NPY indexes")
    parser.add_argument("--variant", nargs="+", help="Text variants to embed (default: all five English documents)")
    args = parser.parse_args()
    if args.import_existing and args.variant and args.variant != [VARIANT_ID]:
        parser.error("Legacy indexes are available only for the original pilot")
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")

    initialize()
    strategies = [args.strategy] if args.strategy else STRATEGIES
    if args.import_existing:
        for strategy in strategies:
            import_index(strategy)
    else:
        model, revision = load_model()
        for variant in dict.fromkeys(args.variant or DEFAULT_VARIANTS):
            print(variant)
            for strategy in strategies:
                build_index(strategy, model, revision, args.batch_size, variant)


if __name__ == "__main__":
    main()
