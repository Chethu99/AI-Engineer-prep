import json
import math
import os
from pathlib import Path
import re
import sqlite3
from dotenv import load_dotenv
import httpx

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
EMBED_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
EMBED_MODEL = "gemini-embedding-001"
LLM_MODEL = "gemini-3.5-flash-lite"

DB_PATH = Path("knowledge.db")

# --- 1. Realistic B2B Spend & ERP Integration Engineering Runbooks ---
ENTERPRISE_RUNBOOKS = [
    {
        "doc_id": "RB-CXML-101",
        "title": "cXML 406 Schema Mismatch on Supplier Punchout Invoices",
        "content": (
            "Error CXML_406_SCHEMA_MISMATCH occurs when a supplier's cXML"
            " InvoiceDetailRequest payload fails DTD or XSD validation at the"
            " ingestion gateway. Following regional tax compliance upgrades,"
            " every InvoiceDetailItem must include a TaxDetail element with"
            " category='GST' or 'VAT' and an explicit TaxAmount node."
            " Remediation: Enable strict schema validation logging in the"
            " Supplier Portal, capture the rejected raw cXML payload ID, and"
            " apply the XSLT transformation patch v2.4 on the supplier's"
            " mapping profile before re-queuing the failed invoice."
        ),
    },
    {
        "doc_id": "RB-AUTH-204",
        "title": "SAP S/4HANA OAuth2 Refresh Token Revocation & 401 Loop",
        "content": (
            "Error OAUTH2_REFRESH_REVOKED triggers HTTP 401 Unauthorized on"
            " outbound Purchase Order (PO) dispatch calls to SAP S/4HANA."
            " This happens when the SAP BTP security administrator rotates the"
            " client certificate or revokes inactive refresh tokens after 90"
            " days. Remediation: Generate a new JWT bearer client assertion in"
            " the Integration Admin Console, update the credential vault secret"
            " for CONN-SAP-01, test the /oauth/token handshake, and drain the"
            " dead-letter PO queue with exponential backoff."
        ),
    },
    {
        "doc_id": "RB-SSO-309",
        "title": "SAML 2.0 Assertion Clock Skew Infinite Redirect Loop",
        "content": (
            "Error SAML_ASSERTION_CLOCK_SKEW causes enterprise approvers to"
            " bounce infinitely between the Identity Provider (Okta/Entra ID)"
            " and the Service Provider login endpoint. This occurs when the"
            " IdP's NotBefore timestamp is more than 60 seconds ahead of the"
            " application server's NTP clock. Remediation: Set the SAML"
            " ClockSkewTolerance parameter to 120 seconds in the tenant's SSO"
            " security policy and verify NTP synchronization across gateway"
            " nodes."
        ),
    },
    {
        "doc_id": "RB-PROC-412",
        "title": "Three-Way PO-Receipt-Invoice Matching Tolerance & Holds",
        "content": (
            "In enterprise procurement workflows, Three-Way Matching compares"
            " Purchase Order (PO) price/quantity, Goods Receipt (GR) quantity,"
            " and Supplier Invoice totals before payment release. By default,"
            " price variances within 2% (up to $250 USD) auto-clear, while"
            " quantity over-shipments exceeding 0% trigger a"
            " RECEIPT_QTY_MISMATCH hold. Invoices exceeding $25,000 USD with"
            " unbudgeted line items cannot be auto-released and must route to"
            " VP Finance approval."
        ),
    },
    {
        "doc_id": "RB-SFTP-505",
        "title": "Enterprise SFTP PGP Keyring Mismatch on Master Data Batches",
        "content": (
            "Error SFTP_PGP_DECRYPT_FAIL occurs when nightly supplier master"
            " or exchange-rate CSV batches arrive encrypted with an expired or"
            " unimported PGP subkey. Remediation: Inspect the GPG packet"
            " header using 'gpg --list-packets' to extract the 16-character"
            " key fingerprint, import the vendor's rotated ASCII-armored"
            " public key into the SFTP Hub keyring, and re-trigger ingestion."
        ),
    },
    {
        "doc_id": "RB-DB-601",
        "title": "PostgreSQL Deadlock 40P01 During Concurrent Receipt Matching",
        "content": (
            "Error PG_DEADLOCK_40P01 occurs during peak end-of-month batch runs"
            " when parallel three-way matching workers update invoice_lines"
            " and po_headers in opposite lock orders. Mitigation: Enforce"
            " deterministic row locking order (always lock po_headers before"
            " invoice_lines), keep transactions under 200ms, and configure"
            " application-level retry with 100ms-400ms jitter on SQLSTATE"
            " 40P01."
        ),
    },
]

# --- 2. Golden Evaluation Suite (Realistic Support & Engineering Queries) ---
EVAL_DATASET = [
    {
        "question": (
            "Why does CXML_406_SCHEMA_MISMATCH happen after tax upgrades and"
            " how do we fix it?"
        ),
        "expected_doc": "RB-CXML-101",
    },
    {
        "question": (
            "SAP S/4HANA PO dispatch is failing with OAUTH2_REFRESH_REVOKED"
            " 401 errors. What is the recovery procedure?"
        ),
        "expected_doc": "RB-AUTH-204",
    },
    {
        "question": (
            "Approvers are stuck in an infinite Okta SAML redirect loop due to"
            " clock skew. What setting fixes this?"
        ),
        "expected_doc": "RB-SSO-309",
    },
    {
        "question": (
            "What are the default price and quantity variance tolerances in"
            " Three-Way Matching, and when is VP Finance required?"
        ),
        "expected_doc": "RB-PROC-412",
    },
    {
        "question": (
            "How do we fix PostgreSQL deadlock error 40P01 during peak receipt"
            " matching?"
        ),
        "expected_doc": "RB-DB-601",
    },
]


# --- 3. API & Math Helpers ---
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
  resp.raise_for_status()
  return resp.json()["data"][0]["embedding"]


def call_llm(system_prompt: str, user_prompt: str) -> str:
  resp = httpx.post(
      LLM_URL,
      headers={
          "Authorization": f"Bearer {API_KEY}",
          "Content-Type": "application/json",
      },
      json={
          "model": LLM_MODEL,
          "temperature": 0.0,
          "messages": [
              {"role": "system", "content": system_prompt},
              {"role": "user", "content": user_prompt},
          ],
      },
      timeout=30.0,
  )
  resp.raise_for_status()
  return resp.json()["choices"][0]["message"]["content"]


def cosine_similarity(a: list[float], b: list[float]) -> float:
  dot = sum(x * y for x, y in zip(a, b))
  na = math.sqrt(sum(x * x for x in a))
  nb = math.sqrt(sum(y * y for y in b))
  return 0.0 if (na == 0 or nb == 0) else dot / (na * nb)


# --- 4. Build Hybrid FTS5 + Vector Knowledge Base ---
def build_knowledge_base():
  print("Building enterprise knowledge.db (SQLite FTS5 + Dense Vectors)...")
  conn = sqlite3.connect(DB_PATH)
  cur = conn.cursor()
  cur.execute("DROP TABLE IF EXISTS chunks_fts")
  cur.execute("DROP TABLE IF EXISTS chunks")

  cur.execute("""
        CREATE TABLE chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT NOT NULL,
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            embedding_json TEXT NOT NULL
        )
    """)
  cur.execute("""
        CREATE VIRTUAL TABLE chunks_fts USING fts5(
            title, content, content='chunks', content_rowid='id'
        )
    """)

  for doc in ENTERPRISE_RUNBOOKS:
    full_text = f"{doc['title']}\n{doc['content']}"
    vec = get_embedding(full_text)
    cur.execute(
        "INSERT INTO chunks (doc_id, title, content, embedding_json) VALUES (?,"
        " ?, ?, ?)",
        (doc["doc_id"], doc["title"], doc["content"], json.dumps(vec)),
    )
    row_id = cur.lastrowid
    cur.execute(
        "INSERT INTO chunks_fts (rowid, title, content) VALUES (?, ?, ?)",
        (row_id, doc["title"], doc["content"]),
    )

  conn.commit()
  conn.close()
  print(f"Indexed {len(ENTERPRISE_RUNBOOKS)} enterprise runbooks.\n")


# --- 5. Hybrid Retrieval (BM25 + Vector Cosine + Reciprocal Rank Fusion) ---
def retrieve_hybrid(query: str, top_k: int = 2) -> list[dict]:
  q_vec = get_embedding(query)
  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row

  tokens = re.findall(r"[A-Za-z0-9_]+", query)
  bm25_rows = []
  if tokens:
    fts_q = " OR ".join(tokens)
    bm25_rows = conn.execute(
        """
            SELECT c.id, c.doc_id, c.title, c.content
            FROM chunks_fts
            JOIN chunks c ON chunks_fts.rowid = c.id
            WHERE chunks_fts MATCH ?
            ORDER BY bm25(chunks_fts) ASC
            LIMIT 6
        """,
        (fts_q,),
    ).fetchall()

  all_rows = conn.execute(
      "SELECT id, doc_id, title, content, embedding_json FROM chunks"
  ).fetchall()
  conn.close()

  vec_ranked = []
  for r in all_rows:
    sim = cosine_similarity(q_vec, json.loads(r["embedding_json"]))
    vec_ranked.append((sim, dict(r)))
  vec_ranked.sort(key=lambda x: x[0], reverse=True)

  rrf: dict[int, float] = {}
  chunk_map: dict[int, dict] = {}
  for rank, r in enumerate(bm25_rows, 1):
    d = dict(r)
    chunk_map[d["id"]] = d
    rrf[d["id"]] = rrf.get(d["id"], 0.0) + 1.0 / (60 + rank)

  for rank, (_, d) in enumerate(vec_ranked[:6], 1):
    chunk_map[d["id"]] = d
    rrf[d["id"]] = rrf.get(d["id"], 0.0) + 1.0 / (60 + rank)

  ordered_ids = sorted(rrf.keys(), key=lambda i: rrf[i], reverse=True)
  return [chunk_map[i] for i in ordered_ids[:top_k]]


# --- 6. Automated LLM-as-a-Judge Evaluation Harness ---
def run_eval_suite():
  build_knowledge_base()
  print("=" * 74)
  print("RUNNING AUTOMATED HYBRID RAG & LLM-AS-A-JUDGE EVALUATION SUITE")
  print("=" * 74)

  faithfulness_scores = []
  relevance_scores = []
  recall_hits = 0

  for idx, item in enumerate(EVAL_DATASET, 1):
    q = item["question"]
    expected = item["expected_doc"]
    retrieved = retrieve_hybrid(q, top_k=2)
    retrieved_ids = [r["doc_id"] for r in retrieved]
    hit = expected in retrieved_ids
    if hit:
      recall_hits += 1

    context = "\n\n".join(
        f"[{r['doc_id']}] {r['title']}: {r['content']}" for r in retrieved
    )
    answer = call_llm(
        "Answer concisely and accurately using ONLY the provided runbook"
        " context. Cite the runbook ID.",
        f"Context:\n{context}\n\nQuestion: {q}",
    )

    judge_raw = call_llm(
        "You are a strict RAG quality auditor. Score the Answer against the"
        " Context on two metrics from 1 to 5: 'faithfulness' (every claim is"
        " strictly supported by Context, no hallucinations) and 'relevance'"
        " (directly answers the Question). Return ONLY valid JSON:"
        ' {"faithfulness": int, "relevance": int, "reason": "short note"}.',
        f"Question: {q}\n\nContext:\n{context}\n\nAnswer:\n{answer}",
    )

    cleaned_json = re.sub(r"```json|```", "", judge_raw).strip()
    scores = json.loads(cleaned_json)
    f_score = scores["faithfulness"]
    r_score = scores["relevance"]
    faithfulness_scores.append(f_score)
    relevance_scores.append(r_score)

    print(f"Case #{idx}: Expected={expected} | Retrieved={retrieved_ids} | Recall@2={'PASS' if hit else 'MISS'}")
    print(f"  Judge -> Faithfulness: {f_score}/5 | Relevance: {r_score}/5 | {scores['reason']}\n")

  avg_f = round(sum(faithfulness_scores) / len(faithfulness_scores), 2)
  avg_r = round(sum(relevance_scores) / len(relevance_scores), 2)
  recall_pct = round((recall_hits / len(EVAL_DATASET)) * 100, 1)

  print("=" * 74)
  print("FINAL RAG BENCHMARK SCORECARD")
  print("=" * 74)
  print(f"  Recall@2 Retrieval Accuracy : {recall_pct}% ({recall_hits}/{len(EVAL_DATASET)})")
  print(f"  Mean Faithfulness Score     : {avg_f} / 5.00")
  print(f"  Mean Answer Relevance Score : {avg_r} / 5.00")


if __name__ == "__main__":
  run_eval_suite()
