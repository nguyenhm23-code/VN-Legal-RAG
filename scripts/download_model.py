"""Download the BGE-M3 files used for indexing and retrieval."""

import json
import os
from pathlib import Path


MODEL_DIR = Path(__file__).resolve().parents[1] / "models" / "bge-m3"
REPO_ID = "BAAI/bge-m3"
REVISION = "5617a9f61b028005a4858fdac845db406aefb181"
WEIGHTS_FILE = "pytorch_model.bin"
FILES = [
    "config.json",
    "config_sentence_transformers.json",
    "modules.json",
    "sentence_bert_config.json",
    "1_Pooling/config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "sentencepiece.bpe.model",
    "README.md",
    WEIGHTS_FILE,
]


def main():
    os.environ["HF_HUB_DISABLE_XET"] = "1"
    os.environ["HF_HUB_DOWNLOAD_TIMEOUT"] = "120"
    from huggingface_hub import snapshot_download

    snapshot_download(
        repo_id=REPO_ID,
        revision=REVISION,
        local_dir=str(MODEL_DIR),
        allow_patterns=FILES,
    )
    model_info = {
        "repo_id": REPO_ID,
        "revision": REVISION,
        "weights_file": WEIGHTS_FILE,
        "files": FILES,
    }
    (MODEL_DIR / "model_revision.json").write_text(
        json.dumps(model_info, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main()
