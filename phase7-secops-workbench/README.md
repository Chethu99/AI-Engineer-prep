# Aegis CloudSec — Stateful AWS GuardDuty & IAM Incident Workbench

Local-first Cloud Security Operations (SecOps) and bounded AI triage console built with **FastAPI**, **SQLite (6 normalized tables)**, and **Google Gemini (`gemini-2.5-flash`)**.

## Core Architecture
- **Multi-Module SecOps UI (`index.html`):** Full-stack navigation across **Findings** (Active GuardDuty Alerts, CloudTrail Forensics, Contained & Suppressed), **Playbooks** (Pending Blast-Radius Approvals, Deterministic SOAR Rules, Simulate GuardDuty Event), **Assets & IAM** (IAM Identities & Keys, AWS Account Boundaries, Blast-Radius Tiering), and **Governance** (SecOps & AI Guardrails, Immutable Security Audit, LLM FinOps & Latency).
- **Stateful Relational Backend (`secops_server.py`):** Persists security policies, AWS account boundaries, IAM principals/keys, GuardDuty findings, CloudTrail API logs, and immutable audit entries in `aegis_secops.db`.
- **Bounded SecOps AI Controls (`Aegis SecOps AI`):**
  - **Deterministic Noise Suppression:** Auto-suppresses `LOW` severity perimeter recon events at `$0.00` LLM token cost.
  - **Pre-Egress Secret Scrubber & SQL Firewall:** Redacts AWS Access Key IDs (`AKIA...` -> `[REDACTED_AWS_KEY]`) and SSNs before model egress, and blocks write SQL keywords (`DROP`, `DELETE`, `UPDATE`, `INSERT`).
  - **Blast-Radius Approval Gate:** Locks high-impact production IAM key revocations and RDS snapshot remediations behind human SecOps approval.
- **Automated Security Eval Suite (`eval_suite.py`):** End-to-end verification suite testing database bootstrap, atomic finding containment + IAM quarantine, deterministic low-severity suppression, and DLP/SQL red-team blocks.

## Quick Start

    powershell -ExecutionPolicy Bypass -File .\start_demo.ps1

Open `http://127.0.0.1:8001` in your browser, or run `python eval_suite.py` to execute the automated security benchmark.
