"""Hybrid Policy & Contract RAG Retriever (BM25 + Semantic Cosine Similarity)."""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

POLICY_CORPUS: list[dict[str, str]] = [
    {
        "doc_id": "POL-001",
        "title": "Tiered Autonomous & Executive Approval Matrix",
        "category": "Governance Policy",
        "text": (
            "Invoices at or below $500.00 USD with verified 3-way match qualify for autonomous "
            "fast-path clearance (AUTO_APPROVED). Invoices between $500.01 and $25,000.00 USD "
            "route to the Decision-Maker review queue (HUMAN_REVIEW_QUEUE) with email and Slack "
            "webhook dispatch. Any invoice exceeding $25,000.00 USD triggers the VP Finance "
            "escalation gate (VP_ESCALATION_GATE) and requires executive sign-off prior to ERP posting."
        ),
    },
    {
        "doc_id": "POL-002",
        "title": "3-Way Match & Goods Receipt Verification Standard",
        "category": "Procurement Controls",
        "text": (
            "Every supplier invoice must reconcile against an approved Purchase Order (PO) and a "
            "verified Goods Receipt (GR) record confirming quantity or service delivery. Variances "
            "above 2 percent or missing receipt confirmation place the invoice on hold until "
            "operations confirms service acceptance."
        ),
    },
    {
        "doc_id": "POL-003",
        "title": "W-9 Tax Compliance & Beneficial Ownership Hold Policy",
        "category": "Compliance & Tax",
        "text": (
            "Suppliers with expired annual W-9 tax forms, missing TIN records, or pending beneficial "
            "ownership attestations are placed in COMPLIANCE_HOLD regardless of invoice amount. "
            "Release requires verified tax documentation upload in Vendor Setup before payment."
        ),
    },
    {
        "doc_id": "POL-004",
        "title": "Idempotency, SHA-256 Replay Defense & Quarantine SOP",
        "category": "Security & Fraud",
        "text": (
            "Incoming cXML and JSON invoices are hashed using SHA-256 across invoice ID, PO number, "
            "and amount. Replayed payloads matching an existing fingerprint are blocked into "
            "DUPLICATE_QUARANTINED to prevent double disbursement and replay attacks."
        ),
    },
    {
        "doc_id": "POL-005",
        "title": "Pre-Egress Data Loss Prevention (DLP) & PII Scrubbing",
        "category": "AI Security",
        "text": (
            "All outbound payloads sent to external LLMs, SMTP relays, or webhook endpoints pass "
            "through deterministic DLP scrubbing to redact SSNs, bank routing numbers, tax IDs, "
            "and secret tokens, stamping dlp_scrubbed=true in the immutable audit log."
        ),
    },
    {
        "doc_id": "POL-006",
        "title": "Department Budget Ceiling & Cost-Center Reallocation",
        "category": "Financial Planning",
        "text": (
            "Cost centers exceeding 85 percent budget utilization trigger a soft advisory warning "
            "during approval triage. Commitments pushing a department past 100 percent allocated "
            "budget require CFO or VP Finance reallocation sign-off."
        ),
    },
    {
        "doc_id": "MSA-CLOUD-01",
        "title": "Apex Cloud & Datadog Observability Enterprise MSA",
        "category": "Vendor Contract",
        "text": (
            "Apex Cloud Services and Datadog Observability operate on Net 30 payment terms. "
            "Multi-region Kubernetes compute and APM log ingestion overages up to 15 percent are "
            "covered under annual committed spend tiers with 99.95 percent uptime SLA credits."
        ),
    },
    {
        "doc_id": "MSA-SEC-02",
        "title": "CrowdStrike, Okta & Palo Alto Security Master Rider",
        "category": "Vendor Contract",
        "text": (
            "Strategic security vendors (CrowdStrike Falcon, Okta Identity Cloud, Palo Alto Prisma) "
            "carry Net 45 or Net 30 enterprise terms and require valid SOC2 Type II and ISO 27001 "
            "attestations on file for renewals exceeding $25,000.00."
        ),
    },
    {
        "doc_id": "MSA-DATA-03",
        "title": "Snowflake & Vanguard GPU Compute Addendum",
        "category": "Vendor Contract",
        "text": (
            "Snowflake Data Cloud warehouse credits and Vanguard GPU inference node reservations "
            "require AI & Data Platform cost-center tagging and architecture lead sign-off when "
            "single-invoice compute bursts exceed $25,000.00."
        ),
    },
    {
        "doc_id": "POL-007",
        "title": "Bidirectional Webhook & ChatOps Approval Governance",
        "category": "Integration Standard",
        "text": (
            "Outbound JSON webhooks notify Slack finance channels and external ERPs. Inbound "
            "callbacks to POST /api/webhooks/callback must include invoice_id, decision, and source "
            "system identifier, recording a cryptographic audit event upon state transition."
        ),
    },
]

SYNONYM_GROUPS: list[set[str]] = [
    {"vp", "executive", "escalation", "ceiling", "25000", "threshold", "high"},
    {"duplicate", "replay", "sha256", "hash", "quarantine", "idempotency", "double"},
    {"tax", "w9", "compliance", "attestation", "hold", "tin", "ownership"},
    {"budget", "cost", "center", "allocated", "spend", "utilization", "overrun"},
    {"dlp", "pii", "scrub", "redact", "security", "privacy", "secret"},
    {"webhook", "slack", "callback", "erp", "notification", "integration"},
    {"match", "receipt", "gr", "po", "three", "3way", "variance"},
    {"contract", "msa", "sla", "terms", "net", "vendor", "supplier"},
]


def _tokenize(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _expand_concepts(tokens: list[str]) -> Counter[str]:
    vec: Counter[str] = Counter()
    for tok in tokens:
        vec[tok] += 1.0
        for i in range(len(tok) - 2):
            vec[f"tri:{tok[i:i+3]}"] += 0.35
        for group in SYNONYM_GROUPS:
            if tok in group:
                for syn in group:
                    if syn != tok:
                        vec[f"syn:{syn}"] += 0.65
    return vec


def _cosine_sim(v1: Counter[str], v2: Counter[str]) -> float:
    if not v1 or not v2:
        return 0.0
    common = set(v1.keys()) & set(v2.keys())
    dot = sum(v1[k] * v2[k] for k in common)
    n1 = math.sqrt(sum(val * val for val in v1.values()))
    n2 = math.sqrt(sum(val * val for val in v2.values()))
    if n1 == 0.0 or n2 == 0.0:
        return 0.0
    return dot / (n1 * n2)


class HybridPolicyRetriever:
    """Combines BM25 sparse lexical retrieval with concept-expanded semantic cosine scoring."""

    def __init__(self, docs: list[dict[str, str]] | None = None) -> None:
        self.docs = docs or POLICY_CORPUS
        self.doc_tokens = [_tokenize(f"{d['title']} {d['category']} {d['text']}") for d in self.docs]
        self.doc_tf = [Counter(toks) for toks in self.doc_tokens]
        self.doc_vecs = [_expand_concepts(toks) for toks in self.doc_tokens]
        self.avgdl = sum(len(t) for t in self.doc_tokens) / max(1, len(self.doc_tokens))
        self.df: Counter[str] = Counter()
        for tf in self.doc_tf:
            for term in tf:
                self.df[term] += 1

    def _bm25(self, query_tokens: list[str], idx: int, k1: float = 1.5, b: float = 0.75) -> float:
        n_docs = len(self.docs)
        tf = self.doc_tf[idx]
        dl = len(self.doc_tokens[idx])
        score = 0.0
        for term in query_tokens:
            if term not in tf:
                continue
            df_t = self.df[term]
            idf = math.log(1.0 + (n_docs - df_t + 0.5) / (df_t + 0.5))
            freq = tf[term]
            denom = freq + k1 * (1.0 - b + b * (dl / max(1.0, self.avgdl)))
            score += idf * ((freq * (k1 + 1.0)) / denom)
        return score

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        q_tokens = _tokenize(query)
        if not q_tokens:
            return [
                {
                    "doc_id": d["doc_id"],
                    "title": d["title"],
                    "category": d["category"],
                    "hybrid_score": 1.0,
                    "bm25_score": 1.0,
                    "semantic_score": 1.0,
                    "excerpt": d["text"],
                }
                for d in self.docs[:top_k]
            ]

        q_vec = _expand_concepts(q_tokens)
        raw_bm25 = [self._bm25(q_tokens, i) for i in range(len(self.docs))]
        max_bm25 = max(raw_bm25) if max(raw_bm25) > 0 else 1.0

        scored = []
        for i, doc in enumerate(self.docs):
            bm25_norm = raw_bm25[i] / max_bm25
            sem_sim = _cosine_sim(q_vec, self.doc_vecs[i])
            hybrid = round(0.55 * bm25_norm + 0.45 * sem_sim, 4)
            scored.append({
                "doc_id": doc["doc_id"],
                "title": doc["title"],
                "category": doc["category"],
                "hybrid_score": hybrid,
                "bm25_score": round(bm25_norm, 4),
                "semantic_score": round(sem_sim, 4),
                "excerpt": doc["text"],
            })

        scored.sort(key=lambda x: x["hybrid_score"], reverse=True)
        return scored[:top_k]


RETRIEVER = HybridPolicyRetriever()


def search_policies(query: str, top_k: int = 4) -> list[dict[str, Any]]:
    return RETRIEVER.search(query=query, top_k=top_k)
