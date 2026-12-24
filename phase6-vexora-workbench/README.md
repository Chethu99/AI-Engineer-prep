# Vexora SpendOS — Stateful Source-to-Pay & Governed AI Workbench

Enterprise Source-to-Pay (S2P) web application and bounded AI governance control plane built with **FastAPI**, **SQLite (9 normalized tables)**, and **Google Gemini (`gemini-2.5-flash`)**.

## Core Architecture
- **Multi-Module Procurement UI (`index.html`):** Coupa-inspired navigation across **Orders** (Purchase Orders, Requisitions, Receipts & 3-Way Match), **Invoices** (All Invoices, Exceptions & Holds, Payment Batches), **Reports** (Spend by Department, Supplier SLA & Risk, AI Governance & Audit), and **Setup** (Instant-filtered Setup Directory, Approval Rules & AI Guardrails, Budgets & Cost Centers).
- **Stateful Relational Backend (`vexora_server.py`):** Persists policies, department budgets, suppliers, purchase orders, requisitions, goods receipts, invoices, payment batches, and immutable audit logs in `vexora_erp.db`.
- **Bounded AI & Zero-Trust Controls (`Vexora Pulse AI`):**
  - **Deterministic Fast-Path:** Auto-clears 3-way matched invoices under the configured USD threshold at `$0.00` LLM token cost while atomically deducting PO and department budgets.
  - **Pre-Egress DLP & SQL Firewall:** Masks SSNs and emails (`[REDACTED_SSN]`, `[REDACTED_EMAIL]`) and blocks write SQL keywords (`DROP`, `DELETE`, `UPDATE`, `INSERT`) before model invocation.
  - **Blast-Radius Escalation Gate:** Quarantines disbursements exceeding `$25,000` or remaining PO balances for human VP Finance sign-off.
- **Automated Evaluation Suite (`eval_suite.py`):** End-to-end API verification suite testing atomic PO budget deductions, duplicate cXML hash quarantine, blast-radius holds, and DLP/SQL red-team blocks.

## Quick Start

    pip install fastapi uvicorn pydantic python-dotenv google-genai
    uvicorn vexora_server:app --reload --port 8000

Open `http://127.0.0.1:8000` in your browser, or run `python eval_suite.py` to execute the automated governance benchmark.
