# Vexora SpendOS — Governed Enterprise AI Workbench

An end-to-end enterprise spend-governance and exception-triage workbench built on **synthetic ERP data**. Vexora pairs deterministic Python policy gates and SQL-grounded analytics with Hybrid BM25 + Semantic RAG, bounded multi-agent delegation, role-based access control (RBAC), OpenTelemetry tracing, and a Model Context Protocol (MCP) server.

---

## System Architecture

```text
+-----------------------------------------------------------------------------------+
|                     1. DETERMINISTIC POLICY GATEKEEPER (Python)                   |
|  Exact Math  |  Duplicate Detection  |  $25,000.00 Escalation Ceiling  |  Schema  |
+-----------------------------------------+-----------------------------------------+
                                          | Flagged Exceptions Only
                                          v
+-----------------------------------------------------------------------------------+
|               2. GOVERNANCE COORDINATOR AGENT (SKILL.md + RBAC + OTel)            |
|  Enforces Caller Scope (vexora_rbac.py) & Emits Trace Spans (vexora_telemetry.py) |
+-----------------------+-----------------------------------+-----------------------+
                        |                                   |
                        v                                   v
+---------------------------------------+   +---------------------------------------+
|  3A. SPEND AUDIT SUB-AGENT            |   |  3B. CONTRACT POLICY SUB-AGENT        |
|  - SQLite 3-Way Match (PO/GRN/INV)    |   |  - Hybrid BM25 + Semantic Retrieval   |
|  - Department Budget Ceiling Check    |   |  - Confidence Gate (>= 0.62) & Cites  |
+-----------------------+---------------+   +---------------+-----------------------+
                        |                                   |
                        +-----------------+-----------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|               4. HUMAN-IN-THE-LOOP (HITL) APPROVAL & AUDIT LEDGER                 |
|  Read-Only Investigation -> Staged Brief -> Mandatory Human Sign-Off for Writes   |
+-----------------------------------------+-----------------------------------------+
                                          |
                                          v
+-----------------------------------------------------------------------------------+
|               5. MODEL CONTEXT PROTOCOL (MCP) SERVER (JSON-RPC 2.0)               |
|  Exposes 5 Scoped Governance Tools to External AI Clients with RBAC Enforcement   |
+-----------------------------------------------------------------------------------+
```

---

## Core Engineering Patterns

* **Deterministic Gatekeeper First (`vexora_server.py`):** Hard financial ceilings (`> $25,000.00`), duplicate invoice checks, and schema validations execute in deterministic Python before any LLM invocation—preventing prompt injections in invoice memos from bypassing approval rules.
* **Hybrid Policy Retrieval (`vexora_rag.py`):** Combines lexical **BM25** scoring (for exact policy codes such as `POL-003` and contract addenda like `MSA-DATA-03`) with **semantic embeddings**, enforcing a calibrated `RAG_CONFIDENCE_THRESHOLD = 0.62` so out-of-domain queries cleanly abstain rather than hallucinate.
* **Bounded Multi-Agent Delegation (`vexora_subagents.py` & `skills/spend-exception-triage/SKILL.md`):** `GovernanceCoordinatorAgent` loads operational rules from `SKILL.md` and orchestrates `SpendAuditSubAgent` and `ContractPolicySubAgent` over a fixed, auditable execution path.
* **Delegated Identity & RBAC (`vexora_rbac.py`):** Enforces cost-center visibility and dollar approval limits across caller roles (`AP_SPECIALIST`, `DEPT_LEAD_CLOUD`, `DEPT_LEAD_SECURITY`, `VP_FINANCE`) with deny-by-default handling for unknown roles.
* **Step-Level OpenTelemetry Export (`vexora_telemetry.py`):** Emits structured OTel-compatible JSON spans (`trace_id`, `span_id`, `parent_span_id`, step latency, and estimated token cost) to `telemetry/otel_traces.jsonl`.
* **Governed MCP Tool Boundary (`vexora_mcp_server.py`):** Exposes 5 read-only governance tools over stdio JSON-RPC 2.0 and HTTP bridge endpoints without exposing raw database credentials.
* **Cloud Run & Vertex AI Ready (`Dockerfile`, `vertex_model_router.json`):** Containerized FastAPI runtime paired with latency- and risk-tiered model routing (`gemini-2.5-flash` for standard triage, `gemini-2.5-pro` for high-value escalations, and deterministic fallback on timeout/quota errors).

---

## Repository Structure

| File / Directory | Purpose |
| :--- | :--- |
| `vexora_server.py` | FastAPI backend, deterministic policy engine, HITL approval endpoints, and audit ledger |
| `vexora_adk_agent.py` | Stateful investigation agent with 4-step tool trajectory and coordinator integration |
| `vexora_subagents.py` | `GovernanceCoordinatorAgent`, `SpendAuditSubAgent`, and `ContractPolicySubAgent` |
| `vexora_rag.py` | Hybrid BM25 + semantic retrieval engine with `0.62` confidence abstention gate |
| `vexora_rbac.py` | Role-based access control, cost-center filtering, and approval ceiling enforcement |
| `vexora_telemetry.py` | OpenTelemetry-compatible JSON span emitter and latency/cost aggregator |
| `vexora_mcp_server.py` | Model Context Protocol (MCP) JSON-RPC 2.0 server with RBAC hook |
| `skills/spend-exception-triage/SKILL.md` | Portable skill specification defining triage rules and read-only guardrails |
| `evals/` & `run_evals.py` | 15-test golden evaluation harness covering gates, trajectories, RAG, RBAC, and OTel |
| `Dockerfile` & `vertex_model_router.json` | Cloud Run container definition and Vertex AI primary/fallback model routing config |

---

## Quick Start & Golden Evaluation Suite

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Run the 15-test Golden Evaluation Suite
python run_evals.py

# 3. Start the Vexora SpendOS workbench server
uvicorn vexora_server:app --host 0.0.0.0 --port 8080
```

### Verified Evaluation Coverage (`15/15 Passing`)
* **Deterministic Gates (`EVAL-01` to `EVAL-03`):** Exact `$25,000.00` vs. `$25,000.01` boundary enforcement and prompt-injection resistance.
* **ADK Tool Trajectory (`EVAL-04` to `EVAL-06`):** End-to-end 4-step tool execution across live synthetic invoices.
* **Hybrid RAG & Abstention (`EVAL-07` to `EVAL-09`):** Exact ID recall (`POL-003`, `MSA-DATA-03`) and low-confidence abstention (`< 0.62`).
* **RBAC & MCP Contract (`EVAL-10` to `EVAL-12`):** Cross-department read blocking, `$25k` approval ceiling enforcement, and JSON-RPC `tools/list` validation.
* **Multi-Agent, OTel & Cloud Run (`EVAL-13` to `EVAL-15`):** `SKILL.md` loading, sub-agent delegation, OTel span emission, and container/router validation.
