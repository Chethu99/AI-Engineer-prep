import json
import math
import os
from pathlib import Path
import re
import sqlite3
import time
from dotenv import load_dotenv
import httpx

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
EMBED_MODEL = "gemini-embedding-001"
DB_PATH = Path("knowledge.db")


# --- 1. Embedding Helper with Retry & Backoff ---
def get_embedding(text: str, retries: int = 3) -> list[float]:
  for attempt in range(1, retries + 1):
    try:
      resp = httpx.post(
          EMBED_URL,
          headers={
              "Authorization": f"Bearer {API_KEY}",
              "Content-Type": "application/json",
          },
          json={"model": EMBED_MODEL, "input": text},
          timeout=30.0,
      )
      resp.raise_for_status()
      data = resp.json()
      if "data" not in data:
        raise RuntimeError(f"Unexpected embedding response: {data}")
      return data["data"][0]["embedding"]
    except (
        httpx.ReadError,
        httpx.ConnectError,
        httpx.TimeoutException,
        httpx.HTTPStatusError,
    ) as e:
      if attempt == retries:
        raise
      print(f"  [Retry {attempt}/{retries}] Network hiccup ({e}), retrying...")
      time.sleep(attempt * 1.5)


# --- 2. Pure Python Cosine Similarity ---
def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
  dot = sum(a * b for a, b in zip(vec_a, vec_b))
  norm_a = math.sqrt(sum(a * a for a in vec_a))
  norm_b = math.sqrt(sum(b * b for b in vec_b))
  if norm_a == 0 or norm_b == 0:
    return 0.0
  return dot / (norm_a * norm_b)


# --- 3. Search Engine A: BM25 Keyword Search (SQLite FTS5) ---
def search_bm25(query: str, top_k: int = 5) -> list[dict]:
  tokens = re.findall(r"[A-Za-z0-9_]+", query)
  if not tokens:
    return []
  fts_query = " OR ".join(tokens)

  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row
  rows = conn.execute(
      """
        SELECT c.id, c.doc_id, c.title, c.content, bm25(chunks_fts) AS score
        FROM chunks_fts
        JOIN chunks c ON chunks_fts.rowid = c.id
        WHERE chunks_fts MATCH ?
        ORDER BY score ASC
        LIMIT ?
        """,
      (fts_query, top_k),
  ).fetchall()
  conn.close()
  return [dict(r) for r in rows]


# --- 4. Search Engine B: Vector Semantic Search ---
def search_vector(query: str, top_k: int = 5) -> list[dict]:
  q_vec = get_embedding(query)
  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row
  rows = conn.execute(
      "SELECT id, doc_id, title, content, embedding_json FROM chunks"
  ).fetchall()
  conn.close()

  scored = []
  for r in rows:
    vec = json.loads(r["embedding_json"])
    score = cosine_similarity(q_vec, vec)
    scored.append({
        "id": r["id"],
        "doc_id": r["doc_id"],
        "title": r["title"],
        "content": r["content"],
        "score": round(score, 4),
    })

  scored.sort(key=lambda x: x["score"], reverse=True)
  return scored[:top_k]


# --- 5. Search Engine C: Hybrid Reciprocal Rank Fusion (RRF) ---
def search_hybrid_rrf(query: str, top_k: int = 3, k: int = 60) -> list[dict]:
  bm25_results = search_bm25(query, top_k=10)
  vec_results = search_vector(query, top_k=10)

  rrf_scores: dict[int, float] = {}
  chunk_map: dict[int, dict] = {}

  for rank, item in enumerate(bm25_results, start=1):
    cid = item["id"]
    chunk_map[cid] = item
    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k + rank)

  for rank, item in enumerate(vec_results, start=1):
    cid = item["id"]
    chunk_map[cid] = item
    rrf_scores[cid] = rrf_scores.get(cid, 0.0) + 1.0 / (k + rank)

  merged = []
  for cid, score in sorted(
      rrf_scores.items(), key=lambda x: x[1], reverse=True
  ):
    entry = dict(chunk_map[cid])
    entry["rrf_score"] = round(score, 5)
    merged.append(entry)

  return merged[:top_k]


# --- 6. Side-by-Side Comparison ---
def compare_query(query: str):
  print("=" * 70)
  print(f"QUERY: {query}")
  print("=" * 70)

  bm25 = search_bm25(query, top_k=3)
  vec = search_vector(query, top_k=3)
  hybrid = search_hybrid_rrf(query, top_k=3)

  print("\n[BM25 Keyword Top 3]")
  if not bm25:
    print("  (No keyword matches)")
  for i, r in enumerate(bm25, 1):
    print(f"  {i}. [{r['doc_id']}] {r['title']} (bm25={r['score']:.3f})")

  print("\n[Vector Semantic Top 3]")
  for i, r in enumerate(vec, 1):
    print(f"  {i}. [{r['doc_id']}] {r['title']} (cosine={r['score']})")

  print("\n[Hybrid RRF Top 3]")
  for i, r in enumerate(hybrid, 1):
    print(f"  {i}. [{r['doc_id']}] {r['title']} (rrf={r['rrf_score']})")
  print()


if __name__ == "__main__":
  compare_query("PG_DEADLOCK_40P01")
  compare_query("customers are complaining that buying stuff feels super sluggish")
  compare_query("Okta login keeps redirecting forever because of clock skew")
