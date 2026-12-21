import asyncio
from collections import defaultdict
import hashlib
import json
import math
import os
from pathlib import Path
import random
import re
import sqlite3
import time
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
import httpx
from pydantic import BaseModel

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
EMBED_MODEL = "gemini-embedding-001"
LLM_MODEL = "gemini-3.5-flash-lite"

KNOWLEDGE_DB = Path("knowledge.db")
CACHE_DB = Path("semantic_cache.db")
SEMANTIC_THRESHOLD = 0.92

app = FastAPI(title="Production Async RAG Gateway")

# Bound max simultaneous outbound calls to upstream LLM/Embedding APIs
UPSTREAM_SEMAPHORE = asyncio.Semaphore(5)

# Live operational telemetry
STATS = {
    "total_requests": 0,
    "exact_cache_hits": 0,
    "semantic_cache_hits": 0,
    "llm_generations": 0,
    "rate_limited_429": 0,
    "tokens_spent": 0,
    "estimated_tokens_saved": 0,
}


# --- 1. Initialize SQLite Cache Store ---
def init_cache_db():
  conn = sqlite3.connect(CACHE_DB)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS response_cache (
            query_hash TEXT PRIMARY KEY,
            question TEXT,
            embedding_json TEXT,
            answer TEXT,
            sources_json TEXT,
            tokens_used INTEGER,
            created_at REAL
        )
    """)
  conn.commit()
  conn.close()


init_cache_db()


# --- 2. Per-Client Token Bucket Rate Limiter ---
class TokenBucketLimiter:

  def __init__(self, capacity: int = 15, refill_rate_per_sec: float = 1.5):
    self.capacity = capacity
    self.refill_rate = refill_rate_per_sec
    self.buckets: dict[str, dict] = defaultdict(
        lambda: {"tokens": float(capacity), "last_refill": time.monotonic()}
    )

  def allow(self, client_id: str) -> tuple[bool, float]:
    now = time.monotonic()
    bucket = self.buckets[client_id]
    elapsed = now - bucket["last_refill"]
    bucket["tokens"] = min(
        self.capacity, bucket["tokens"] + elapsed * self.refill_rate
    )
    bucket["last_refill"] = now

    if bucket["tokens"] >= 1.0:
      bucket["tokens"] -= 1.0
      return True, 0.0

    retry_after = round((1.0 - bucket["tokens"]) / self.refill_rate, 2)
    return False, retry_after


rate_limiter = TokenBucketLimiter(capacity=15, refill_rate_per_sec=1.5)


# --- 3. Math & Hybrid Retrieval Helpers ---
def cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
  dot = sum(a * b for a, b in zip(vec_a, vec_b))
  norm_a = math.sqrt(sum(a * a for a in vec_a))
  norm_b = math.sqrt(sum(b * b for b in vec_b))
  return 0.0 if (norm_a == 0 or norm_b == 0) else dot / (norm_a * norm_b)


def retrieve_hybrid(query: str, q_vec: list[float], top_k: int = 3) -> list[dict]:
  conn = sqlite3.connect(KNOWLEDGE_DB)
  conn.row_factory = sqlite3.Row

  # BM25 via FTS5
  tokens = re.findall(r"[A-Za-z0-9_]+", query)
  bm25_rows = []
  if tokens:
    fts_query = " OR ".join(tokens)
    bm25_rows = conn.execute(
        """
            SELECT c.id, c.doc_id, c.title, c.content
            FROM chunks_fts
            JOIN chunks c ON chunks_fts.rowid = c.id
            WHERE chunks_fts MATCH ?
            ORDER BY bm25(chunks_fts) ASC
            LIMIT 10
            """,
        (fts_query,),
    ).fetchall()

  # Vector similarity
  all_chunks = conn.execute(
      "SELECT id, doc_id, title, content, embedding_json FROM chunks"
  ).fetchall()
  conn.close()

  vec_scored = []
  for r in all_chunks:
    sim = cosine_similarity(q_vec, json.loads(r["embedding_json"]))
    vec_scored.append((sim, dict(r)))
  vec_scored.sort(key=lambda x: x[0], reverse=True)

  # Reciprocal Rank Fusion
  rrf: dict[int, float] = {}
  chunk_map: dict[int, dict] = {}
  for rank, r in enumerate(bm25_rows, 1):
    d = dict(r)
    chunk_map[d["id"]] = d
    rrf[d["id"]] = rrf.get(d["id"], 0.0) + 1.0 / (60 + rank)

  for rank, (_, d) in enumerate(vec_scored[:10], 1):
    chunk_map[d["id"]] = d
    rrf[d["id"]] = rrf.get(d["id"], 0.0) + 1.0 / (60 + rank)

  ranked_ids = sorted(rrf.keys(), key=lambda cid: rrf[cid], reverse=True)
  return [chunk_map[cid] for cid in ranked_ids[:top_k]]


# --- 4. Async Upstream Callers with Exponential Backoff + Jitter ---
async def post_with_retry(
    client: httpx.AsyncClient, url: str, payload: dict, retries: int = 3
) -> dict:
  headers = {
      "Authorization": f"Bearer {API_KEY}",
      "Content-Type": "application/json",
  }
  async with UPSTREAM_SEMAPHORE:
    for attempt in range(1, retries + 1):
      try:
        resp = await client.post(url, headers=headers, json=payload, timeout=30.0)
        if resp.status_code in (429, 500, 502, 503, 504):
          raise httpx.HTTPStatusError(
              f"Upstream HTTP {resp.status_code}",
              request=resp.request,
              response=resp,
          )
        resp.raise_for_status()
        return resp.json()
      except (
          httpx.ReadError,
          httpx.ConnectError,
          httpx.TimeoutException,
          httpx.HTTPStatusError,
      ) as exc:
        if attempt == retries:
          raise HTTPException(
              status_code=502, detail=f"Upstream failure after retries: {exc}"
          )
        backoff = (0.5 * (2 ** (attempt - 1))) + random.uniform(0.05, 0.25)
        await asyncio.sleep(backoff)


# --- 5. API Schemas & Endpoints ---
class AskRequest(BaseModel):
  question: str
  use_cache: bool = True


@app.post("/ask")
async def ask_runbook(
    req: AskRequest, x_client_id: str = Header(default="default-client")
):
  t0 = time.perf_counter()
  STATS["total_requests"] += 1

  # Rate limit check
  allowed, retry_after = rate_limiter.allow(x_client_id)
  if not allowed:
    STATS["rate_limited_429"] += 1
    raise HTTPException(
        status_code=429,
        detail="Rate limit exceeded",
        headers={"Retry-After": str(retry_after)},
    )

  normalized = " ".join(req.question.strip().lower().split())
  q_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()

  # Tier 1: Exact Hash Cache (Zero API calls, <2ms)
  if req.use_cache:
    conn = sqlite3.connect(CACHE_DB)
    conn.row_factory = sqlite3.Row
    exact = conn.execute(
        "SELECT answer, sources_json, tokens_used FROM response_cache WHERE"
        " query_hash = ?",
        (q_hash,),
    ).fetchone()
    conn.close()
    if exact:
      STATS["exact_cache_hits"] += 1
      STATS["estimated_tokens_saved"] += exact["tokens_used"]
      return {
          "answer": exact["answer"],
          "sources": json.loads(exact["sources_json"]),
          "cache_tier": "exact",
          "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
          "tokens_used": 0,
      }

  async with httpx.AsyncClient() as client:
    # Generate embedding for semantic cache check + retrieval
    emb_data = await post_with_retry(
        client, EMBED_URL, {"model": EMBED_MODEL, "input": req.question}
    )
    q_vec = emb_data["data"][0]["embedding"]

    # Tier 2: Semantic Vector Cache (Skips LLM generation)
    if req.use_cache:
      conn = sqlite3.connect(CACHE_DB)
      conn.row_factory = sqlite3.Row
      cached_rows = conn.execute(
          "SELECT embedding_json, answer, sources_json, tokens_used FROM"
          " response_cache"
      ).fetchall()
      conn.close()

      best_sim = 0.0
      best_row = None
      for row in cached_rows:
        sim = cosine_similarity(q_vec, json.loads(row["embedding_json"]))
        if sim > best_sim:
          best_sim = sim
          best_row = row

      if best_row and best_sim >= SEMANTIC_THRESHOLD:
        STATS["semantic_cache_hits"] += 1
        STATS["estimated_tokens_saved"] += best_row["tokens_used"]
        return {
            "answer": best_row["answer"],
            "sources": json.loads(best_row["sources_json"]),
            "cache_tier": f"semantic (sim={best_sim:.3f})",
            "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
            "tokens_used": 0,
        }

    # Cache Miss: Full Hybrid RAG + LLM Generation
    chunks = retrieve_hybrid(req.question, q_vec, top_k=3)
    context = "\n\n".join(
        f"[{c['doc_id']}] {c['title']}: {c['content']}" for c in chunks
    )
    sources = [f"{c['doc_id']}: {c['title']}" for c in chunks]

    llm_data = await post_with_retry(
        client,
        LLM_URL,
        {
            "model": LLM_MODEL,
            "temperature": 0.0,
            "messages": [
                {
                    "role": "system",
                    "content": (
                        "Answer concisely using ONLY the provided runbook"
                        " context."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Context:\n{context}\n\nQuestion: {req.question}"
                    ),
                },
            ],
        },
    )

    answer = llm_data["choices"][0]["message"]["content"]
    tokens_used = llm_data.get("usage", {}).get("total_tokens", 0)
    STATS["llm_generations"] += 1
    STATS["tokens_spent"] += tokens_used

    # Store in SQLite Cache
    conn = sqlite3.connect(CACHE_DB)
    conn.execute(
        """
            INSERT OR REPLACE INTO response_cache
            (query_hash, question, embedding_json, answer, sources_json, tokens_used, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            q_hash,
            req.question,
            json.dumps(q_vec),
            answer,
            json.dumps(sources),
            tokens_used,
            time.time(),
        ),
    )
    conn.commit()
    conn.close()

    return {
        "answer": answer,
        "sources": sources,
        "cache_tier": "miss",
        "latency_ms": round((time.perf_counter() - t0) * 1000, 2),
        "tokens_used": tokens_used,
    }


@app.get("/metrics")
async def get_metrics():
  total = STATS["total_requests"]
  hits = STATS["exact_cache_hits"] + STATS["semantic_cache_hits"]
  hit_rate = round((hits / total * 100), 1) if total > 0 else 0.0
  return {
      **STATS,
      "cache_hit_rate_pct": hit_rate,
  }
