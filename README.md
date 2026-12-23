# Enterprise Agentic AI & Platform Engineering Portfolio

An end-to-end, five-phase engineering portfolio demonstrating production AI architecture for **B2B spend management, procurement workflows, and ERP/cXML/SSO integrations**. Built with Python, FastAPI, SQLite (FTS5 + Dense Vectors), Google Gemini, Google ADK, Docker, Terraform, and Kubernetes.

---

## Architecture & Progression Across 5 Phases

| Phase            | Directory                                             | Core Engineering Focus                                                                                                                                                                                                                                                           | Verified Local Benchmark                                                                                                                                    |
| :--------------- | :---------------------------------------------------- | :------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | :---------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **Phase 1**      | `phase1-raw-mcp`                                      | **Raw JSON-RPC 2.0 MCP Server & Triage Agent:** Custom `stdio` MCP tool server inspecting P1/P2 B2B integration incidents (`cXML 406`, `SAP OAuth2 401`, `SFTP PGP`) across `$263,100` blocked spend with AST/regex `SELECT`-only SQL guardrails and HTML RCA report generation. | Blocked `DROP TABLE` injection pre-execution; autonomous 4-step RCA generation.                                                                             |
| **Phase 2 & 2b** | `phase2-hybrid-rag-evals`<br>`phase2b-image-pipeline` | **Hybrid RAG & Automated LLM-as-a-Judge Evals:** Combines SQLite FTS5 (BM25) + `gemini-embedding-001` cosine similarity via Reciprocal Rank Fusion (RRF) over B2B integration runbooks, plus a 3-tier multimodal failover pipeline.                                              | **100.0% (5/5) Recall@2**; **5.00/5.00** mean Faithfulness and Answer Relevance.                                                                            |
| **Phase 3**      | `phase3-prod-gateway`                                 | **High-Concurrency AI Support Gateway:** Async FastAPI gateway with two-tier caching (SHA-256 exact match + vector semantic cache) and per-tenant token-bucket rate limiting (`HTTP 429` + `Retry-After`).                                                                       | **`25.33 ms` (`p50`)** exact cache hit, semantic hits at `0.937`–`0.973` similarity, **~79% token reduction**, and burst shedding (`15` allowed, `5` shed). |
| **Phase 4**      | `phase4-enterprise-ai-platform`                       | **Multi-Tenant Enterprise AI Control Plane:** Enforces IAM API keys, RBAC model-tier policies, pre-egress PII/secret DLP redaction, hard monthly USD FinOps caps (`HTTP 402`), multi-provider routing (`Gemini` / `Claude`), and Docker/Terraform/K8s IaC.                       | Verified `401` perimeter gate, `403` RBAC enforcement, `EMAIL`/`SSN` scrubbing, `402` budget cutoff, and `/v1/governance/slo` telemetry.                    |
| **Phase 5**      | `phase5-google-adk-agent`                             | **Event-Driven Procurement Hold Triage (`Google ADK`):** Pairs a sub-millisecond deterministic rule gate (_"know when it isn't an agent"_) with a 3-agent Google ADK hierarchy (`App` + `ContextCacheConfig`), a `$25,000` autonomous approval ceiling, and JSON audit export.   | **75.0% autonomous deflection**, **`0.28 ms`** deterministic fast-path, **1.25 hours** ops capacity returned per batch.                                     |

---

## Repository Layout

```text
AI-Engineer/
├── .gitignore
├── README.md
├── phase1-raw-mcp/                  # Raw JSON-RPC 2.0 MCP server + read-only SQL guardrails
├── phase2-hybrid-rag-evals/         # Hybrid BM25 + Vector RRF search + LLM-as-a-Judge suite
├── phase2b-image-pipeline/          # Multimodal generation with content guardrails & failover
├── phase3-prod-gateway/             # Async FastAPI gateway, semantic cache & 429 rate limiter
├── phase4-enterprise-ai-platform/   # IAM/RBAC, pre-egress DLP, FinOps caps, Docker/TF/K8s
└── phase5-google-adk-agent/         # Google ADK Coordinator + Policy & Execution sub-agents
```
