import json
import os
from pathlib import Path
import sqlite3
from dotenv import load_dotenv
import httpx

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
EMBED_MODEL = "gemini-embedding-001"
DB_PATH = Path("knowledge.db")

# --- 1. Realistic Engineering Runbooks (Mix of exact error codes + concepts) ---
RUNBOOKS = [
    {
        "doc_id": "RB-001",
        "title": "Payment Gateway Latency & Checkout Slowness",
        "text": (
            "When customers report slow checkout or delayed payment"
            " confirmations, first inspect the Stripe and Adyen gateway p95"
            " latency metrics. High payment latency above 800ms usually"
            " indicates connection pool exhaustion on the payments-api worker"
            " nodes or downstream bank throttling. Mitigation: scale"
            " payments-api replicas from 4 to 8 and enable circuit-breaker"
            " fallback to the secondary processor."
        ),
    },
    {
        "doc_id": "RB-002",
        "title": "Webhook Delivery Failures & HMAC Mismatch",
        "text": (
            "If webhook_deliveries logs show HTTP 401 Unauthorized or"
            " WEBHOOK_ACK_TIMEOUT, the tenant likely rotated their HMAC-SHA256"
            " signing secret without updating our portal. Aggressive retries"
            " will trigger HTTP 429 Too Many Requests and trip the tenant"
            " circuit breaker. Mitigation: pause the retry queue, verify the"
            " signing secret with the tenant admin, and replay failed batches"
            " via the admin control plane."
        ),
    },
    {
        "doc_id": "RB-003",
        "title": "SSL Handshake & Certificate Errors",
        "text": (
            "Error code ERR_SSL_PROTOCOL_ERROR or CERTIFICATE_VERIFY_FAILED"
            " occurs when an upstream proxy injects a self-signed certificate"
            " or when the intermediate TLS chain is missing on the load"
            " balancer. Never disable SSL verification in production."
            " Mitigation: run openssl s_client to inspect the chain and bundle"
            " the missing intermediate CA certificate."
        ),
    },
    {
        "doc_id": "RB-004",
        "title": "SAML / SSO Login Loop Troubleshooting",
        "text": (
            "Enterprise users stuck in an infinite login redirect loop during"
            " SAML 2.0 SSO authentication usually have a clock skew exceeding 5"
            " minutes between the Identity Provider (Okta/Azure AD) and our"
            " Service Provider, or an expired X.509 signing certificate."
            " Mitigation: check the SAMLResponse XML assertion timestamps and"
            " verify the active certificate fingerprint."
        ),
    },
    {
        "doc_id": "RB-005",
        "title": "Database Deadlocks & Read-Replica Lag",
        "text": (
            "Error code PG_DEADLOCK_40P01 happens when two concurrent payout"
            " workers lock rows in opposite order. Meanwhile, stale dashboard"
            " reads are caused by PostgreSQL read-replica replication lag"
            " exceeding 10 seconds during heavy batch writes. Mitigation:"
            " enforce consistent row-locking order by tenant_id and route"
            " critical balance checks to the primary writer node."
        ),
    },
    {
        "doc_id": "RB-006",
        "title": "API Rate Limiting & Token Bucket Exhaustion",
        "text": (
            "Tenants hitting HTTP 429 on public REST endpoints have exhausted"
            " their per-minute token bucket quota (default: 600 req/min for"
            " Growth, 3000 req/min for Enterprise). Check the"
            " X-RateLimit-Remaining header. Mitigation: advise the client to"
            " implement exponential backoff with jitter or request a temporary"
            " quota bump in Redis."
        ),
    },
]


# --- 2. Overlapping Word Chunker ---
def chunk_text(text: str, chunk_size: int = 80, overlap: int = 15) -> list[str]:
  words = text.split()
  chunks = []
  start = 0
  while start < len(words):
    end = start + chunk_size
    chunks.append(" ".join(words[start:end]))
    if end >= len(words):
      break
    start += chunk_size - overlap
  return chunks



# --- 3. Raw HTTP Embedding Caller ---
def get_embedding(text: str) -> list[float]:
  resp = httpx.post(
      EMBED_URL,
      headers={
          "Authorization": f"Bearer {API_KEY}",
          "Content-Type": "application/json",
      },
      json={"model": EMBED_MODEL, "input": text},
      timeout=30.0,
  )
  data = resp.json()
  if "data" not in data:
    raise RuntimeError(f"Embedding API Error: {json.dumps(data, indent=2)}")
  return data["data"][0]["embedding"]


# --- 4. Build SQLite Database (Vectors + FTS5 BM25) ---
def build_index():
  if not API_KEY:
    print("ERROR: GEMINI_API_KEY missing in .env")
    return

  if DB_PATH.exists():
    DB_PATH.unlink()

  conn = sqlite3.connect(DB_PATH)
  conn.executescript("""
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT,
            title TEXT,
            content TEXT,
            embedding_json TEXT
        );

        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            content,
            title,
            content='chunks',
            content_rowid='id'
        );
    """)

  total_chunks = 0
  for doc in RUNBOOKS:
    pieces = chunk_text(doc["text"])
    for piece in pieces:
      vector = get_embedding(f"{doc['title']}: {piece}")
      cur = conn.execute(
          "INSERT INTO chunks (doc_id, title, content, embedding_json) VALUES"
          " (?, ?, ?, ?)",
          (doc["doc_id"], doc["title"], piece, json.dumps(vector)),
      )
      row_id = cur.lastrowid
      conn.execute(
          "INSERT INTO chunks_fts (rowid, content, title) VALUES (?, ?, ?)",
          (row_id, piece, doc["title"]),
      )
      total_chunks += 1
      print(
          f"Indexed [{doc['doc_id']}] chunk #{row_id} (vector dims:"
          f" {len(vector)})"
      )

  conn.commit()
  conn.close()
  print(f"\nDone! Indexed {total_chunks} chunks into {DB_PATH}")


if __name__ == "__main__":
  build_index()
