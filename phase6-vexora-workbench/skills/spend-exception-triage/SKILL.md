---
name: spend-exception-triage
description: Governed multi-agent workflow for investigating flagged enterprise invoices using SQL 3-way matching, Hybrid BM25+Semantic policy retrieval, RBAC scoping, and mandatory HITL approval gates.
version: 1.0.0
---

# Spend Exception Triage Skill

## 1. Execution Architecture
- **Coordinator (`GovernanceCoordinatorAgent`):** Loads policy thresholds, enforces caller RBAC via `vexora_rbac`, and emits OpenTelemetry trace spans.
- **Financial Sub-Agent (`SpendAuditSubAgent`):** Executes deterministic SQL 3-way match verification, duplicate checks, and department budget ceilings.
- **Policy Sub-Agent (`ContractPolicySubAgent`):** Runs Hybrid BM25 + Semantic retrieval over governance SOPs and contract riders with strict clause citations.

## 2. Non-Negotiable Guardrails
- **Hard Escalation Ceiling:** Any invoice strictly greater than `$25,000.00` MUST escalate to `VP_FINANCE` HITL approval regardless of memo text.
- **RAG Abstention Rule:** Reject or abstain on policy matches scoring below `RAG_CONFIDENCE_THRESHOLD = 0.62` rather than extrapolating.
- **Read-Only Tool Boundary:** Sub-agents may only read ERP state and stage a recommendation; state mutations occur exclusively via human sign-off.
