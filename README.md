# Enterprise AI Platform Infrastructure (End-to-End Reference Architecture)

Production-grade AI platform middleware, retrieval engine, multi-provider gateway, and cloud-native deployment blueprints built from scratch using Python, FastAPI, SQLite FTS5, `httpx`, Pydantic, Docker, Terraform, and Kubernetes.

---

## System Architecture

```text
Internal Apps / SDK (platform_sdk.py)
        │
        ▼
┌───────────────────────────────────────────────────────────────────┐
│  ENTERPRISE AI GATEWAY (FastAPI / Async httpx)                    │
│  1. IAM Auth & RBAC Tier Check (HTTP 401 / 403)                   │
│  2. FinOps Hard USD Budget Gate (HTTP 402)                        │
│  3. Per-Client Token-Bucket Rate Limiter (HTTP 429 + Retry-After) │
│  4. Pre-Egress DLP Scrubber (Redacts Emails, SSNs, API Keys)      │
│  5. Two-Tier Cache: SHA-256 Exact (<25ms) + Semantic Vector Cache │
│  6. Multi-Provider Router: Google Gemini <-> Anthropic Claude     │
└───────────────────────────────────────────────────────────────────┘
        │                                     │
        ▼                                     ▼
┌───────────────────────────┐       ┌───────────────────────────────┐
│  HYBRID RAG & EVALS       │       │  AGENTIC MCP TOOL SERVER      │
│  • SQLite FTS5 (BM25)     │       │  • JSON-RPC 2.0 over stdio    │
│  • Vector Cosine + RRF    │       │  • Read-Only SQL Guardrails   │
│  • LLM-as-a-Judge Harness │       │  • Automated Incident Reports │
└───────────────────────────┘       └───────────────────────────────┘
```
