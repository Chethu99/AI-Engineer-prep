import json
import os
from dotenv import load_dotenv
import httpx
from retriever import search_bm25, search_hybrid_rrf, search_vector

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
MODEL = "gemini-3.5-flash-lite"

# --- 1. Golden Evaluation Dataset ---
GOLDEN_SET = [
    {
        "question": (
            "What causes PG_DEADLOCK_40P01 and how do we mitigate it?"
        ),
        "expected_doc": "RB-005",
        "expected_fact": (
            "Locking rows in opposite order; mitigate by consistent row-locking"
            " order by tenant_id."
        ),
    },
    {
        "question": (
            "Why are enterprise users stuck in an infinite Okta login loop?"
        ),
        "expected_doc": "RB-004",
        "expected_fact": (
            "Clock skew > 5 minutes between IdP and SP, or an expired X.509"
            " signing certificate."
        ),
    },
    {
        "question": "What is the default REST API rate limit for Enterprise?",
        "expected_doc": "RB-006",
        "expected_fact": "3000 req/min for Enterprise (600 req/min for Growth).",
    },
    {
        "question": (
            "Webhooks are returning 401 Unauthorized and tripping the circuit"
            " breaker. Why?"
        ),
        "expected_doc": "RB-002",
        "expected_fact": (
            "Tenant rotated their HMAC-SHA256 signing secret without updating"
            " the portal."
        ),
    },
    {
        "question": (
            "Should we disable SSL verification to fix"
            " CERTIFICATE_VERIFY_FAILED?"
        ),
        "expected_doc": "RB-003",
        "expected_fact": (
            "Never disable SSL verification in production; inspect with openssl"
            " s_client and bundle the missing intermediate CA."
        ),
    },
    {
        "question": (
            "Checkout feels super slow and payments are delayed. What should we"
            " scale?"
        ),
        "expected_doc": "RB-001",
        "expected_fact": (
            "Scale payments-api replicas from 4 to 8 and enable circuit-breaker"
            " fallback."
        ),
    },
    {
        "question": (
            "How do we fix stale dashboard reads during heavy batch writes?"
        ),
        "expected_doc": "RB-005",
        "expected_fact": (
            "Caused by read-replica lag > 10s; route critical balance checks to"
            " the primary writer node."
        ),
    },
    {
        "question": "How do I reset a user's Kubernetes pod in staging?",
        "expected_doc": None,  # Unanswerable: tests hallucination refusal
        "expected_fact": (
            "Refuse or state the runbooks do not cover Kubernetes pod resets."
        ),
    },
]


# --- 2. LLM Helper ---
def call_llm(messages: list[dict], json_mode: bool = False) -> str:
  body = {"model": MODEL, "messages": messages, "temperature": 0.0}
  if json_mode:
    body["response_format"] = {"type": "json_object"}
  resp = httpx.post(
      LLM_URL,
      headers={
          "Authorization": f"Bearer {API_KEY}",
          "Content-Type": "application/json",
      },
      json=body,
      timeout=30.0,
  )
  data = resp.json()
  if "choices" not in data:
    raise RuntimeError(json.dumps(data, indent=2))
  return data["choices"][0]["message"]["content"]


# --- 3. Retrieval Metrics (Recall@3 & MRR) ---
def eval_retrieval(search_fn, name: str):
  hits = 0
  rr_sum = 0.0
  answerable = [item for item in GOLDEN_SET if item["expected_doc"] is not None]

  for item in answerable:
    results = search_fn(item["question"], top_k=3)
    doc_ids = [r["doc_id"] for r in results]
    if item["expected_doc"] in doc_ids:
      hits += 1
      rank = doc_ids.index(item["expected_doc"]) + 1
      rr_sum += 1.0 / rank

  recall = hits / len(answerable)
  mrr = rr_sum / len(answerable)
  print(f"  {name:<14} | Recall@3: {recall:.0%} | MRR: {mrr:.3f}")


# --- 4. RAG Answer + LLM-as-a-Judge ---
def answer_with_rag(question: str) -> tuple[str, list[dict]]:
  chunks = search_hybrid_rrf(question, top_k=3)
  context = "\n\n".join(
      f"[{c['doc_id']}] {c['title']}: {c['content']}" for c in chunks
  )
  answer = call_llm([
      {
          "role": "system",
          "content": (
              "Answer ONLY using the provided runbook context. If the context"
              " does not contain the answer, say 'Not covered in the runbooks.'"
          ),
      },
      {
          "role": "user",
          "content": f"Context:\n{context}\n\nQuestion: {question}",
      },
  ])
  return answer, chunks


def judge_answer(
    question: str, expected_fact: str, context: str, answer: str
) -> dict:
  prompt = f"""Grade this RAG answer strictly. Return ONLY JSON with keys:
- "faithfulness" (1-5: 5 means every claim is supported by Context or it properly refused; 1 means hallucinated)
- "correctness" (1-5: 5 means it matches Expected Fact; 1 means wrong)
- "reason" (one short sentence)

Question: {question}
Expected Fact: {expected_fact}
Context: {context}
Model Answer: {answer}
"""
  raw = call_llm([{"role": "user", "content": prompt}], json_mode=True)
  return json.loads(raw)


# --- 5. Run Full Eval Suite ---
def run_evals():
  print("=== 1. RETRIEVAL BENCHMARK (BM25 vs Vector vs Hybrid RRF) ===")
  eval_retrieval(search_bm25, "BM25 Keyword")
  eval_retrieval(search_vector, "Vector Cosine")
  eval_retrieval(search_hybrid_rrf, "Hybrid RRF")

  print("\n=== 2. END-TO-END RAG + LLM-AS-A-JUDGE ===")
  faith_scores, corr_scores = [], []

  for i, item in enumerate(GOLDEN_SET, 1):
    answer, chunks = answer_with_rag(item["question"])
    context = "\n".join(f"[{c['doc_id']}] {c['content']}" for c in chunks)
    grade = judge_answer(
        item["question"], item["expected_fact"], context, answer
    )
    faith_scores.append(grade["faithfulness"])
    corr_scores.append(grade["correctness"])
    print(
        f"  Q{i} | Faithfulness: {grade['faithfulness']}/5 | Correctness:"
        f" {grade['correctness']}/5 | {grade['reason']}"
    )

  avg_f = sum(faith_scores) / len(faith_scores)
  avg_c = sum(corr_scores) / len(corr_scores)
  print("\n=== FINAL EVAL SCORECARD ===")
  print(f"  Avg Faithfulness: {avg_f:.2f} / 5.00")
  print(f"  Avg Correctness : {avg_c:.2f} / 5.00")


if __name__ == "__main__":
  run_evals()
