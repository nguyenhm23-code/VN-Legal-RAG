"""Store versioned BGE-M3 indexes and run exact cosine search in PostgreSQL."""

import os
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv
from psycopg.types.json import Jsonb


def connect():
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", encoding="utf-8-sig")
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("Set DATABASE_URL in .env before accessing PostgreSQL.")
    return psycopg.connect(url, connect_timeout=5)


def initialize():
    with connect() as conn:
        conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS legal_indexes (
                id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                variant_id text NOT NULL,
                strategy text NOT NULL,
                manifest jsonb NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS legal_chunks (
                index_id bigint REFERENCES legal_indexes(id),
                position integer NOT NULL,
                chunk jsonb NOT NULL,
                embedding vector(1024) NOT NULL,
                PRIMARY KEY (index_id, position)
            )
        """)


def vector_literal(vector):
    return "[" + ",".join(map(str, vector.tolist())) + "]"


def save_index(manifest, chunks, vectors):
    ids = [chunk["chunk_id"] for chunk in chunks]
    if not ids or ids != manifest["chunk_ids"] or len(set(ids)) != len(ids):
        raise ValueError("Invalid chunk IDs or order")
    if manifest["chunk_count"] != len(ids) or manifest["dimensions"] != 1024 or vectors.shape != (len(ids), 1024):
        raise ValueError("Unexpected BGE-M3 index shape")
    if not np.allclose(np.linalg.norm(vectors, axis=1), 1.0, atol=1e-5):
        raise ValueError("Expected L2-normalized vectors")

    # Publish the complete batch atomically. Existing readers keep their index ID.
    key = (manifest["variant_id"], manifest["strategy"])
    with connect() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext(%s), hashtext(%s))", key)
        current = conn.execute("""
            SELECT manifest FROM legal_indexes WHERE variant_id = %s AND strategy = %s
            ORDER BY id DESC LIMIT 1
        """, key).fetchone()
        if current and current[0] == manifest:
            return
        index_id = conn.execute("""
            INSERT INTO legal_indexes (variant_id, strategy, manifest)
            VALUES (%s, %s, %s) RETURNING id
        """, (*key, Jsonb(manifest))).fetchone()[0]
        with conn.cursor() as cursor:
            cursor.executemany("""
                INSERT INTO legal_chunks (index_id, position, chunk, embedding)
                VALUES (%s, %s, %s, %s::vector)
            """, ((index_id, i, Jsonb(chunk), vector_literal(vectors[i]))
                  for i, chunk in enumerate(chunks)))


def list_indexes(strategy):
    with connect() as conn:
        return conn.execute("""
            SELECT latest.id, latest.variant_id, latest.model_revision
            FROM (
                SELECT DISTINCT ON (variant_id) id, variant_id,
                    manifest->>'model_revision' AS model_revision
                FROM legal_indexes
                WHERE strategy = %s
                ORDER BY variant_id, id DESC
            ) AS latest
            WHERE EXISTS (
                SELECT 1 FROM legal_chunks WHERE index_id = latest.id
            )
        """, (strategy,)).fetchall()


def load_index(strategy, variant_id):
    with connect() as conn:
        row = conn.execute("""
            SELECT id, manifest FROM legal_indexes WHERE variant_id = %s AND strategy = %s
            ORDER BY id DESC LIMIT 1
        """, (variant_id, strategy)).fetchone()
        if not row:
            raise ValueError(f"Missing index for {variant_id}/{strategy}. Run embedding.py first.")
        index_id, manifest = row
        rows = conn.execute("""
            SELECT position, chunk FROM legal_chunks WHERE index_id = %s ORDER BY position
        """, (index_id,)).fetchall()
    chunks = [chunk for _, chunk in rows]
    if len(rows) != manifest["chunk_count"] or any(
        position != i or chunk["chunk_id"] != manifest["chunk_ids"][i]
        for i, (position, chunk) in enumerate(rows)
    ):
        raise ValueError("Stored chunks do not match the index manifest")
    return manifest, chunks, index_id


def query_literal(query_vector):
    query = np.asarray(query_vector, dtype=np.float32)
    norm = np.linalg.norm(query)
    if query.shape != (1024,) or not np.isfinite(norm) or norm <= 0:
        raise ValueError("Invalid query vector")
    return vector_literal(query)


def load_scored_chunks(index_ids, query_vector):
    """Keep a stable row order for BM25 ties across selected indexes."""
    with connect() as conn:
        return conn.execute("""
            SELECT index_id, chunk, 1 - (embedding <=> %s::vector) AS score
            FROM legal_chunks WHERE index_id = ANY(%s)
            ORDER BY index_id, position
        """, (query_literal(query_vector), index_ids)).fetchall()


def cosine_search(index_id, query_vector, top_k=5):
    if top_k < 1:
        raise ValueError("top_k must be positive")
    with connect() as conn:
        return conn.execute("""
            SELECT position, 1 - (embedding <=> %s::vector) AS score
            FROM legal_chunks WHERE index_id = %s
            ORDER BY score DESC, position LIMIT %s
        """, (query_literal(query_vector), index_id, top_k)).fetchall()
