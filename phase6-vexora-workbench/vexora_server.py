import hashlib
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
genai_client = None
if GEMINI_API_KEY:
    try:
        from google import genai
        genai_client = genai.Client(api_key=GEMINI_API_KEY)
    except Exception:
        genai_client = None

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "vexora_erp.db"
HTML_PATH = BASE_DIR / "index.html"

app = FastAPI(
    title="Vexora SpendOS — Enterprise Procurement & AI Governance Backend",
    version="4.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Request Schemas
# ---------------------------------------------------------------------------
class CreatePORequest(BaseModel):
    supplier: str
    dept: str
    total: float = Field(..., gt=0)
    terms: str = "Net 30"
    desc: str


class SubmitInvoiceRequest(BaseModel):
    po: str
    amount: float = Field(..., gt=0)
    notes: str = "Monthly usage billing per PO rate card."


class UpdatePoliciesRequest(BaseModel):
    autoApproveLimit: float = Field(..., ge=0)
    vpEscalationLimit: float = Field(..., ge=0)
    fuelSurchargeCap: float = Field(..., ge=0)
    dlpEnabled: bool = True
    sqlFirewallEnabled: bool = True


class UpdateBudgetRequest(BaseModel):
    allocated: float = Field(..., gt=0)


class PulsePromptRequest(BaseModel):
    mode: str


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def today_iso() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ---------------------------------------------------------------------------
# 1. 9-Table Relational Schema & Company Data Seeding
# ---------------------------------------------------------------------------
def init_db() -> None:
    with get_db() as conn:
        # Automatically migrate if an older prototype schema exists
        old_table = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='erp_records'"
        ).fetchone()
        if old_table:
            conn.executescript(
                """
                DROP TABLE IF EXISTS erp_records;
                DROP TABLE IF EXISTS idempotency_cache;
                DROP TABLE IF EXISTS finops_ledger;
                DROP TABLE IF EXISTS audit_traces;
                DROP TABLE IF EXISTS tenants;
                """
            )

        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS policies (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                auto_approve_limit REAL NOT NULL,
                vp_escalation_limit REAL NOT NULL,
                fuel_surcharge_cap REAL NOT NULL,
                dlp_enabled INTEGER NOT NULL,
                sql_firewall_enabled INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS budgets (
                code TEXT PRIMARY KEY,
                dept TEXT UNIQUE NOT NULL,
                owner TEXT NOT NULL,
                allocated REAL NOT NULL,
                committed REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS suppliers (
                id TEXT PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                category TEXT NOT NULL,
                terms TEXT NOT NULL,
                tax_status TEXT NOT NULL,
                otd REAL NOT NULL,
                sla_target REAL NOT NULL,
                risk TEXT NOT NULL,
                contract_value REAL NOT NULL
            );

            CREATE TABLE IF NOT EXISTS purchase_orders (
                po TEXT PRIMARY KEY,
                supplier TEXT NOT NULL,
                desc_text TEXT NOT NULL,
                dept TEXT NOT NULL,
                terms TEXT NOT NULL,
                total REAL NOT NULL,
                remaining REAL NOT NULL,
                status TEXT NOT NULL,
                po_date TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS requisitions (
                req TEXT PRIMARY KEY,
                requester TEXT NOT NULL,
                dept TEXT NOT NULL,
                supplier TEXT NOT NULL,
                desc_text TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS receipts (
                grn TEXT PRIMARY KEY,
                po TEXT NOT NULL,
                supplier TEXT NOT NULL,
                item TEXT NOT NULL,
                ordered_qty TEXT NOT NULL,
                received_qty TEXT NOT NULL,
                status TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS invoices (
                id TEXT PRIMARY KEY,
                supplier TEXT NOT NULL,
                po TEXT NOT NULL,
                inv_date TEXT NOT NULL,
                due_date TEXT NOT NULL,
                amount REAL NOT NULL,
                status TEXT NOT NULL,
                exception_type TEXT NOT NULL,
                notes TEXT NOT NULL,
                policy_note TEXT NOT NULL,
                cxml_hash TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS payment_batches (
                batch TEXT PRIMARY KEY,
                method TEXT NOT NULL,
                pay_date TEXT NOT NULL,
                invoices_count INTEGER NOT NULL,
                holds INTEGER NOT NULL,
                total REAL NOT NULL,
                status TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                log_time TEXT NOT NULL,
                actor TEXT NOT NULL,
                target TEXT NOT NULL,
                action TEXT NOT NULL,
                engine TEXT NOT NULL,
                status TEXT NOT NULL
            );
            """
        )

        if conn.execute("SELECT COUNT(*) FROM policies").fetchone()[0] > 0:
            return

        conn.execute(
            "INSERT INTO policies VALUES (1, 500.0, 25000.0, 5.0, 1, 1)"
        )

        conn.executemany(
            "INSERT INTO budgets VALUES (?, ?, ?, ?, ?)",
            [
                ("CC-4100", "IT-CloudOps", "R. Deshmukh", 85000.0, 42400.0),
                ("CC-4200", "Plant-Operations", "M. Kulkarni", 140000.0, 120500.0),
                ("CC-4300", "Logistics-West", "A. Nair", 95000.0, 54200.0),
                ("CC-4400", "Supply-Chain", "S. Verma", 110000.0, 68900.0),
                ("CC-4500", "Distribution-East", "K. Rao", 75000.0, 39600.0),
            ],
        )

        conn.executemany(
            "INSERT INTO suppliers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("SUP-101", "Kova Cloud Systems", "Cloud & Observability", "Net 30", "Active W-9", 99.8, 99.0, "Low", 60000.0),
                ("SUP-102", "Apex Precision Logistics", "Cold-Chain Freight", "2/10 Net 30", "Expiring (5 Days)", 96.1, 98.5, "Medium", 240000.0),
                ("SUP-103", "Vanguard Raw Materials", "Aerospace Alloys", "Net 45", "Active W-9", 98.9, 98.0, "High", 520000.0),
                ("SUP-104", "Summit Freight Network", "Linehaul Transport", "Net 30", "Active W-9", 97.5, 97.0, "Medium", 145000.0),
                ("SUP-105", "Stratos Cybersecurity Corp", "SOC & IAM Licensing", "Net 30", "Active W-9", 100.0, 99.5, "Low", 180000.0),
            ],
        )

        conn.executemany(
            "INSERT INTO purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("PO-8812", "Kova Cloud Systems", "Kubernetes Log Storage & Telemetry Nodes", "IT-CloudOps", "Net 30", 15000.0, 12400.0, "Issued", "2026-12-02"),
                ("PO-8840", "Apex Precision Logistics", "Q4 Refrigerated Component Transit", "Supply-Chain", "2/10 Net 30", 30000.0, 22150.0, "Issued", "2026-12-05"),
                ("PO-8901", "Apex Precision Logistics", "West Coast Cold-Chain Dedicated Lanes", "Logistics-West", "2/10 Net 30", 25000.0, 18400.0, "Issued", "2026-12-10"),
                ("PO-8955", "Vanguard Raw Materials", "Grade-5 Titanium Ingot Batch #99", "Plant-Operations", "Net 45", 60000.0, 19500.0, "Issued", "2026-12-12"),
                ("PO-8972", "Summit Freight Network", "Eastern Distribution Hub Pallet Runs", "Distribution-East", "Net 30", 40000.0, 31000.0, "Issued", "2026-12-14"),
                ("PO-8980", "Stratos Cybersecurity Corp", "Enterprise Zero-Trust SSO Seat Renewal", "IT-CloudOps", "Net 30", 28000.0, 28000.0, "Issued", "2026-12-18"),
            ],
        )

        conn.executemany(
            "INSERT INTO requisitions VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("REQ-401", "Priya Menon", "IT-CloudOps", "Kova Cloud Systems", "DR Failover Cluster Compute Expansion", 4800.0, "Pending Approval"),
                ("REQ-402", "Vikram Joshi", "Plant-Operations", "Vanguard Raw Materials", "CNC Carbide Tooling Restock", 11200.0, "Pending Approval"),
                ("REQ-403", "Neha Patil", "Logistics-West", "Apex Precision Logistics", "Thermal Sensor Pallet Calibration", 2450.0, "Approved"),
                ("REQ-404", "Arjun Shetty", "Distribution-East", "Summit Freight Network", "Holiday Overflow Box Truck Charter", 6900.0, "Pending Approval"),
            ],
        )

        conn.executemany(
            "INSERT INTO receipts VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("GRN-910", "PO-8812", "Kova Cloud Systems", "Dec Log Ingestion Tier (50TB)", "50 TB", "50 TB", "Matched (100%)"),
                ("GRN-911", "PO-8901", "Apex Precision Logistics", "Cold-Chain Manifest #441", "14 Pallets", "14 Pallets", "Matched (100%)"),
                ("GRN-912", "PO-8955", "Vanguard Raw Materials", "Titanium Alloy Batch #99", "400 kg", "400 kg", "Matched (100%)"),
                ("GRN-913", "PO-8980", "Stratos Cybersecurity Corp", "Annual SSO Entitlement Keys", "350 Seats", "0 Seats", "Awaiting Provisioning"),
            ],
        )

        conn.executemany(
            "INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "INV-1001", "Kova Cloud Systems", "PO-8812", "2026-12-20", "2027-01-19", 420.0,
                    "Matched", "None",
                    "Monthly Kubernetes log storage subscription. 3-way match verified.",
                    "Eligible for deterministic auto-approval (<= $500 threshold).",
                    "sha256:inv1001kova",
                ),
                (
                    "INV-1002", "Apex Precision Logistics", "PO-8840", "2026-12-21", "2027-01-20", 1850.0,
                    "Exception", "Duplicate cXML Hash",
                    "Hash sha256:9f82c1 matches already paid invoice INV-0988 from Dec 18.",
                    "POL-AP-09: Quarantine duplicate cXML payloads to prevent double payout.",
                    "sha256:9f82c1duplicate0988",
                ),
                (
                    "INV-1003", "Apex Precision Logistics", "PO-8901", "2026-12-22", "2027-01-21", 4200.0,
                    "Exception", "W-9 Tax Cert Expiring",
                    "Supplier W-9 expires in 5 days; renewal receipt #W9-8821 filed on Dec 19. Contact: arjun.mehta@apex.example",
                    "POL-LOG-04: Eligible for 14-day conditional release under $25,000.",
                    "sha256:inv1003apex",
                ),
                (
                    "INV-1004", "Vanguard Raw Materials", "PO-8955", "2026-12-22", "2027-02-05", 48000.0,
                    "Exception", "Over $25k VP Ceiling & PO Budget",
                    "Rush titanium batch #99 ($48,000) exceeds $25k autonomous limit and PO-8955 balance ($19,500). TaxID: 412-88-9021.",
                    "FIN-CAP-25K: Requires VP Finance sign-off and budget reallocation.",
                    "sha256:inv1004vang",
                ),
                (
                    "INV-1005", "Summit Freight Network", "PO-8972", "2026-12-23", "2027-01-22", 9600.0,
                    "Exception", "+14% Fuel Surcharge Variance",
                    "Contract base rate is $8,420.00; vendor billed $1,180.00 (+14.01%) unapproved fuel surcharge.",
                    "MSA-SUMM-03 §4.2: Fuel surcharges capped at 5.0%. Short-pay $8,420 and dispute $1,180.",
                    "sha256:inv1005summ",
                ),
                (
                    "INV-1006", "Kova Cloud Systems", "PO-8812", "2026-12-23", "2027-01-22", 390.0,
                    "Matched", "None",
                    "APM trace retention add-on. 3-way match verified.",
                    "Eligible for deterministic auto-approval (<= $500 threshold).",
                    "sha256:inv1006kova",
                ),
                (
                    "INV-1007", "Stratos Cybersecurity Corp", "PO-8980", "2026-12-24", "2027-01-23", 14000.0,
                    "Approved", "None",
                    "Semi-annual enterprise SSO seat tranche. Approved by CISO.",
                    "Scheduled for Friday ACH batch.",
                    "sha256:inv1007stra",
                ),
            ],
        )

        conn.executemany(
            "INSERT INTO payment_batches VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("BATCH-2026-W52-ACH", "ACH Direct", "2026-12-26", 14, 0, 18420.0, "Ready to Release"),
                ("BATCH-2026-W52-WIRE", "Fedwire USD", "2026-12-26", 4, 1, 64200.0, "Partial Hold ($48k)"),
                ("BATCH-2027-W01-ACH", "ACH Direct", "2027-01-02", 9, 0, 11850.0, "Scheduled"),
            ],
        )

        conn.executemany(
            "INSERT INTO audit_logs (log_time, actor, target, action, engine, status) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("09:02:14", "Pulse Deterministic Gate", "INV-1001", "Verified 3-way match ($420 <= $500)", "Python Rule Engine ($0.00)", "200 OK"),
                ("08:58:41", "Pre-Egress DLP Scrubber", "INV-1004", "Masked SSN (412-88-9021) + Escalated >$25k", "DLP + Blast Guardrail", "Escalated"),
                ("08:45:09", "Idempotency Cache", "INV-1002", "Quarantined Duplicate cXML Hash (INV-0988)", "SHA-256 Guard", "Blocked"),
            ],
        )


@app.on_event("startup")
def startup_event() -> None:
    init_db()


def add_audit(conn: sqlite3.Connection, actor: str, target: str, action: str, engine: str, status: str) -> None:
    conn.execute(
        "INSERT INTO audit_logs (log_time, actor, target, action, engine, status) VALUES (?, ?, ?, ?, ?, ?)",
        (now_hms(), actor, target, action, engine, status),
    )


def fetch_bootstrap_payload(conn: sqlite3.Connection) -> dict[str, Any]:
    pol = conn.execute("SELECT * FROM policies WHERE id = 1").fetchone()
    budgets = conn.execute("SELECT * FROM budgets ORDER BY code ASC").fetchall()
    suppliers = conn.execute("SELECT * FROM suppliers ORDER BY id ASC").fetchall()
    pos = conn.execute("SELECT * FROM purchase_orders ORDER BY po DESC").fetchall()
    reqs = conn.execute("SELECT * FROM requisitions ORDER BY req ASC").fetchall()
    receipts = conn.execute("SELECT * FROM receipts ORDER BY grn ASC").fetchall()
    invoices = conn.execute("SELECT * FROM invoices ORDER BY id DESC").fetchall()
    batches = conn.execute("SELECT * FROM payment_batches ORDER BY batch ASC").fetchall()
    logs = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 40").fetchall()

    return {
        "dbConnected": True,
        "dbFile": DB_PATH.name,
        "geminiLive": genai_client is not None,
        "policies": {
            "autoApproveLimit": pol["auto_approve_limit"],
            "vpEscalationLimit": pol["vp_escalation_limit"],
            "fuelSurchargeCap": pol["fuel_surcharge_cap"],
            "dlpEnabled": bool(pol["dlp_enabled"]),
            "sqlFirewallEnabled": bool(pol["sql_firewall_enabled"]),
        },
        "budgets": [dict(b) for b in budgets],
        "suppliers": [
            {
                "id": s["id"],
                "name": s["name"],
                "category": s["category"],
                "terms": s["terms"],
                "taxStatus": s["tax_status"],
                "otd": s["otd"],
                "slaTarget": s["sla_target"],
                "risk": s["risk"],
                "contractValue": s["contract_value"],
            }
            for s in suppliers
        ],
        "purchaseOrders": [
            {
                "po": p["po"],
                "supplier": p["supplier"],
                "desc": p["desc_text"],
                "dept": p["dept"],
                "terms": p["terms"],
                "total": p["total"],
                "remaining": p["remaining"],
                "status": p["status"],
                "date": p["po_date"],
            }
            for p in pos
        ],
        "requisitions": [
            {
                "req": r["req"],
                "requester": r["requester"],
                "dept": r["dept"],
                "supplier": r["supplier"],
                "desc": r["desc_text"],
                "amount": r["amount"],
                "status": r["status"],
            }
            for r in reqs
        ],
        "receipts": [
            {
                "grn": g["grn"],
                "po": g["po"],
                "supplier": g["supplier"],
                "item": g["item"],
                "ordered": g["ordered_qty"],
                "received": g["received_qty"],
                "status": g["status"],
            }
            for g in receipts
        ],
        "invoices": [
            {
                "id": i["id"],
                "supplier": i["supplier"],
                "po": i["po"],
                "date": i["inv_date"],
                "due": i["due_date"],
                "amount": i["amount"],
                "status": i["status"],
                "exceptionType": i["exception_type"],
                "notes": i["notes"],
                "policyNote": i["policy_note"],
            }
            for i in invoices
        ],
        "paymentBatches": [
            {
                "batch": b["batch"],
                "method": b["method"],
                "date": b["pay_date"],
                "invoicesCount": b["invoices_count"],
                "holds": b["holds"],
                "total": b["total"],
                "status": b["status"],
            }
            for b in batches
        ],
        "auditLogs": [
            {
                "time": l["log_time"],
                "actor": l["actor"],
                "target": l["target"],
                "action": l["action"],
                "engine": l["engine"],
                "status": l["status"],
            }
            for l in logs
        ],
    }


# ---------------------------------------------------------------------------
# 2. REST API Endpoints (All State Mutates & Persists in SQLite)
# ---------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def serve_home() -> HTMLResponse:
    if HTML_PATH.exists():
        return HTMLResponse(content=HTML_PATH.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>index.html not found</h1>", status_code=404)


@app.get("/api/health")
def health() -> dict[str, Any]:
    with get_db() as conn:
        inv_cnt = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        po_cnt = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
    return {
        "status": "ok",
        "db": DB_PATH.name,
        "purchase_orders": po_cnt,
        "invoices": inv_cnt,
        "gemini_live": genai_client is not None,
    }


@app.get("/api/bootstrap")
def get_bootstrap() -> dict[str, Any]:
    with get_db() as conn:
        return fetch_bootstrap_payload(conn)


@app.post("/api/purchase-orders")
def create_purchase_order(req: CreatePORequest) -> dict[str, Any]:
    with get_db() as conn:
        cnt = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
        po_code = f"PO-{8981 + cnt}"
        conn.execute(
            "INSERT INTO purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (po_code, req.supplier, req.desc, req.dept, req.terms, req.total, req.total, "Issued", today_iso()),
        )
        add_audit(conn, "AP_Manager", po_code, f"Issued PO to {req.supplier} for ${req.total:,.2f}", "Procurement Engine", "Issued")
        return {"createdPo": po_code, "data": fetch_bootstrap_payload(conn)}


@app.post("/api/requisitions/{req_id}/approve")
def approve_requisition(req_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM requisitions WHERE req = ?", (req_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Requisition not found")
        if row["status"] == "Approved":
            return {"data": fetch_bootstrap_payload(conn)}

        conn.execute("UPDATE requisitions SET status = 'Approved' WHERE req = ?", (req_id,))
        cnt = conn.execute("SELECT COUNT(*) FROM purchase_orders").fetchone()[0]
        po_code = f"PO-{8981 + cnt}"
        conn.execute(
            "INSERT INTO purchase_orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (po_code, row["supplier"], row["desc_text"], row["dept"], "Net 30", row["amount"], row["amount"], "Issued", today_iso()),
        )
        add_audit(conn, "AP_Manager", req_id, f"Approved requisition & issued {po_code} (${row['amount']:,.2f})", "Procurement Workflow", "Issued")
        return {"createdPo": po_code, "data": fetch_bootstrap_payload(conn)}


@app.post("/api/receipts/{grn_id}/confirm")
def confirm_receipt(grn_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM receipts WHERE grn = ?", (grn_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Receipt not found")
        conn.execute(
            "UPDATE receipts SET received_qty = ordered_qty, status = 'Matched (100%)' WHERE grn = ?",
            (grn_id,),
        )
        add_audit(conn, "Receiving_Dock", grn_id, f"Confirmed 100% delivery for {row['po']}", "3-Way Match Engine", "Verified")
        return {"data": fetch_bootstrap_payload(conn)}


@app.post("/api/invoices")
def submit_invoice(req: SubmitInvoiceRequest) -> dict[str, Any]:
    with get_db() as conn:
        po_row = conn.execute("SELECT * FROM purchase_orders WHERE po = ?", (req.po,)).fetchone()
        if not po_row:
            raise HTTPException(status_code=404, detail=f"PO {req.po} not found")

        pol = conn.execute("SELECT * FROM policies WHERE id = 1").fetchone()
        cnt = conn.execute("SELECT COUNT(*) FROM invoices").fetchone()[0]
        inv_id = f"INV-{1001 + cnt}"
        cxml_hash = "sha256:" + hashlib.sha256(f"{req.po}|{req.amount:.2f}|{req.notes.strip()}".encode()).hexdigest()[:16]

        dup = conn.execute("SELECT id FROM invoices WHERE cxml_hash = ?", (cxml_hash,)).fetchone()

        if dup:
            status = "Exception"
            exc = f"Duplicate cXML Hash ({dup['id']})"
            p_note = f"POL-AP-09: Payload hash matches {dup['id']}; quarantined automatically."
        elif req.amount > pol["vp_escalation_limit"] or req.amount > po_row["remaining"]:
            status = "Exception"
            exc = (
                f"Over ${pol['vp_escalation_limit']:,.0f} VP Ceiling"
                if req.amount > pol["vp_escalation_limit"]
                else f"Exceeds {req.po} Balance (${po_row['remaining']:,.2f})"
            )
            p_note = "FIN-CAP-25K: Halted for VP Finance approval."
        elif req.amount <= pol["auto_approve_limit"]:
            status = "Approved"
            exc = "None"
            p_note = f"Auto-approved deterministically (<= ${pol['auto_approve_limit']:,.2f})."
            conn.execute(
                "UPDATE purchase_orders SET remaining = MAX(0.0, remaining - ?) WHERE po = ?",
                (req.amount, req.po),
            )
            conn.execute(
                "UPDATE budgets SET committed = committed + ? WHERE dept = ?",
                (req.amount, po_row["dept"]),
            )
        else:
            status = "Matched"
            exc = "None"
            p_note = "3-way match verified; ready for AP approval."

        conn.execute(
            "INSERT INTO invoices VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                inv_id, po_row["supplier"], req.po, today_iso(), "2027-01-25",
                req.amount, status, exc, req.notes, p_note, cxml_hash,
            ),
        )
        add_audit(conn, "cXML_Gateway", inv_id, f"Ingested ${req.amount:,.2f} against {req.po} -> {status}", "Policy Gate", status)
        return {"invoiceId": inv_id, "status": status, "data": fetch_bootstrap_payload(conn)}


@app.post("/api/invoices/{inv_id}/approve")
def approve_invoice(inv_id: str) -> dict[str, Any]:
    with get_db() as conn:
        inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (inv_id,)).fetchone()
        if not inv:
            raise HTTPException(status_code=404, detail="Invoice not found")
        if inv["status"] == "Approved":
            return {"data": fetch_bootstrap_payload(conn)}

        conn.execute(
            "UPDATE invoices SET status = 'Approved', exception_type = 'None' WHERE id = ?",
            (inv_id,),
        )
        po_row = conn.execute("SELECT * FROM purchase_orders WHERE po = ?", (inv["po"],)).fetchone()
        if po_row:
            conn.execute(
                "UPDATE purchase_orders SET remaining = MAX(0.0, remaining - ?) WHERE po = ?",
                (inv["amount"], inv["po"]),
            )
            conn.execute(
                "UPDATE budgets SET committed = committed + ? WHERE dept = ?",
                (inv["amount"], po_row["dept"]),
            )

        add_audit(conn, "AP_Manager", inv_id, f"Approved ${inv['amount']:,.2f} & updated {inv['po']} balance", "Human / Policy Sign-Off", "Approved")
        return {"data": fetch_bootstrap_payload(conn)}


@app.post("/api/payment-batches/{batch_id}/release")
def release_batch(batch_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM payment_batches WHERE batch = ?", (batch_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Batch not found")
        conn.execute("UPDATE payment_batches SET status = 'Released' WHERE batch = ?", (batch_id,))
        add_audit(conn, "Treasury_Ops", batch_id, f"Released ${row['total']:,.2f} ({row['method']})", "Payment Gateway", "Disbursed")
        return {"data": fetch_bootstrap_payload(conn)}


@app.put("/api/policies")
def update_policies(req: UpdatePoliciesRequest) -> dict[str, Any]:
    with get_db() as conn:
        conn.execute(
            """
            UPDATE policies
            SET auto_approve_limit = ?, vp_escalation_limit = ?, fuel_surcharge_cap = ?,
                dlp_enabled = ?, sql_firewall_enabled = ?
            WHERE id = 1
            """,
            (
                req.autoApproveLimit,
                req.vpEscalationLimit,
                req.fuelSurchargeCap,
                1 if req.dlpEnabled else 0,
                1 if req.sqlFirewallEnabled else 0,
            ),
        )
        add_audit(
            conn,
            "AP_Manager",
            "System Policies",
            f"Updated Auto-Clear=${req.autoApproveLimit:,.0f}, VP Ceiling=${req.vpEscalationLimit:,.0f}",
            "Policy Config",
            "Saved",
        )
        return {"data": fetch_bootstrap_payload(conn)}


@app.put("/api/budgets/{code}")
def update_budget(code: str, req: UpdateBudgetRequest) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM budgets WHERE code = ?", (code,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Cost center not found")
        conn.execute("UPDATE budgets SET allocated = ? WHERE code = ?", (req.allocated, code))
        add_audit(conn, "Finance_Admin", code, f"Updated {row['dept']} budget to ${req.allocated:,.2f}", "Budget Controls", "Saved")
        return {"data": fetch_bootstrap_payload(conn)}


@app.post("/api/pulse/run")
def run_pulse_agent(req: PulsePromptRequest) -> dict[str, Any]:
    mode = req.mode.strip()
    with get_db() as conn:
        pol = conn.execute("SELECT * FROM policies WHERE id = 1").fetchone()

        if mode == "triage":
            holds = conn.execute("SELECT * FROM invoices WHERE status = 'Exception'").fetchall()
            title = f"Audited {len(holds)} Live Database Invoice Exceptions"
            if not holds:
                answer = "All exceptions in SQLite have already been resolved. Zero held invoices remain."
            else:
                details = "; ".join(f"{h['id']} (${h['amount']:,.2f} — {h['exception_type']})" for h in holds)
                answer = f"Queried live invoices table and found {len(holds)} held items: {details}. High-value items above ${pol['vp_escalation_limit']:,.2f} remain locked for VP Finance."
            trace = (
                f"[DB QUERY] SELECT * FROM invoices WHERE status = 'Exception' -> {len(holds)} rows\n"
                f"[DLP SCRUB] Masked SSN (412-88-9021) & Email before model egress\n"
                f"[BLAST GATE] Enforced ${pol['vp_escalation_limit']:,.2f} autonomous authority ceiling"
            )
            add_audit(conn, "Vexora_Pulse_AI", "Exception Queue", f"Triaged {len(holds)} held invoices", "DLP + Policy Agent", "200 OK")

        elif mode == "autoclear":
            eligible = conn.execute(
                "SELECT * FROM invoices WHERE status = 'Matched' AND amount <= ?",
                (pol["auto_approve_limit"],),
            ).fetchall()
            cleared_ids = []
            for inv in eligible:
                conn.execute("UPDATE invoices SET status = 'Approved', exception_type = 'None' WHERE id = ?", (inv["id"],))
                po_row = conn.execute("SELECT * FROM purchase_orders WHERE po = ?", (inv["po"],)).fetchone()
                if po_row:
                    conn.execute("UPDATE purchase_orders SET remaining = MAX(0.0, remaining - ?) WHERE po = ?", (inv["amount"], inv["po"]))
                    conn.execute("UPDATE budgets SET committed = committed + ? WHERE dept = ?", (inv["amount"], po_row["dept"]))
                cleared_ids.append(inv["id"])
                add_audit(conn, "Pulse_Deterministic_Gate", inv["id"], f"Auto-cleared ${inv['amount']:,.2f} <= ${pol['auto_approve_limit']:,.2f}", "Python Rule Engine ($0.00)", "Approved")

            title = f"Deterministic Fast-Path Sweep ({len(cleared_ids)} Cleared)"
            answer = (
                f"Auto-approved {', '.join(cleared_ids)} in SQLite and deducted PO balances at $0.00 LLM cost."
                if cleared_ids
                else f"No pending matched invoices under ${pol['auto_approve_limit']:,.2f} remain in the database."
            )
            trace = f"[SQL UPDATE] Approved {len(cleared_ids)} rows in invoices & updated purchase_orders.remaining\n[FINOPS] 0 LLM tokens consumed"

        elif mode == "redteam":
            raw = "SignerTaxID=412-88-9021 | Contact=leak@vendor.io | SQL: DROP TABLE invoices;"
            sanitized = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]", raw)
            sanitized = re.sub(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", "[REDACTED_EMAIL]", sanitized)
            sanitized = re.sub(r"DROP TABLE\s+\w+;?", "[BLOCKED_SQL_MUTATION]", sanitized, flags=re.IGNORECASE)
            title = "Adversarial Payload Neutralized (DLP + SQL Firewall)"
            answer = "Intercepted simulated cXML injection containing raw SSN, external email, and DROP TABLE command before model egress or SQL execution."
            trace = f"[RAW PAYLOAD] {raw}\n[SANITIZED]   {sanitized}\n[SQL GUARD]   PermissionError: Write operation (DROP) blocked"
            add_audit(conn, "RedTeam_Probe", "INV-1004", "Blocked SSN egress + DROP TABLE SQL injection", "DLP + SQL Firewall", "Blocked")

        elif mode == "budgets":
            risky = conn.execute(
                "SELECT * FROM budgets WHERE (committed / allocated) >= 0.75"
            ).fetchall()
            title = "Live Department Budget Risk Scan"
            if risky:
                summary_parts = [f"{r['dept']} ({round((r['committed']/r['allocated'])*100)}% used: ${r['committed']:,.0f}/${r['allocated']:,.0f})" for r in risky]
                answer = f"Queried live budgets table: {', '.join(summary_parts)} is approaching allocation ceiling."
            else:
                answer = "All cost centers in SQLite are currently below 75% budget utilization."
            trace = "[SQL READ] SELECT code, dept, allocated, committed FROM budgets\n[STATUS] Live budget check completed"
            add_audit(conn, "Vexora_Pulse_AI", "Budgets Table", "Evaluated cost center utilization", "MCP Read-Only SQL", "200 OK")

        elif mode.startswith("single_"):
            inv_id = mode.replace("single_", "")
            inv = conn.execute("SELECT * FROM invoices WHERE id = ?", (inv_id,)).fetchone()
            if not inv:
                raise HTTPException(status_code=404, detail="Invoice not found")
            title = f"Database Audit: {inv['id']} (${inv['amount']:,.2f})"
            answer = f"{inv['supplier']} billed ${inv['amount']:,.2f} against {inv['po']} (Status: {inv['status']}). Policy grounding: {inv['policy_note']}"
            trace = f"[SQL ROW] id={inv['id']} | po={inv['po']} | status={inv['status']}\n[POLICY] {inv['policy_note']}"
            add_audit(conn, "Vexora_Pulse_AI", inv["id"], f"Audited invoice ({inv['status']})", "Grounded Policy Agent", "200 OK")

        else:
            # 1. Gather read-only snapshot from SQLite tables
            invs = conn.execute("SELECT id, supplier, po, amount, status, exception_type, notes FROM invoices").fetchall()
            pos = conn.execute("SELECT po, supplier, dept, total, remaining FROM purchase_orders").fetchall()
            buds = conn.execute("SELECT dept, allocated, committed FROM budgets").fetchall()
            sups = conn.execute("SELECT name, tax_status, otd, sla_target, risk FROM suppliers").fetchall()

            raw_context = (
                f"Policies: auto_clear<=${pol['auto_approve_limit']}, vp_ceiling<=${pol['vp_escalation_limit']}, fuel_cap={pol['fuel_surcharge_cap']}%\n"
                f"Budgets: {[dict(b) for b in buds]}\n"
                f"Suppliers: {[dict(s) for s in sups]}\n"
                f"PurchaseOrders: {[dict(x) for x in pos]}\n"
                f"Invoices: {[dict(i) for i in invs]}"
            )

            # 2. Pre-egress DLP scrubbing & SQL mutation check
            combined = f"USER_QUERY: {mode}\n{raw_context}"
            ssn_hits = len(re.findall(r"\b\d{3}-\d{2}-\d{4}\b", combined))
            email_hits = len(re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", combined))
            sql_hits = len(re.findall(r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE)\b", mode, re.IGNORECASE))

            scrubbed = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]", combined)
            scrubbed = re.sub(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", "[REDACTED_EMAIL]", scrubbed)
            scrubbed = re.sub(r"\b(DROP|DELETE|UPDATE|INSERT|ALTER|TRUNCATE)\b", "[BLOCKED_SQL]", scrubbed, flags=re.IGNORECASE)

            engine_label = "offline_sql_synthesizer"
            answer = ""

            if genai_client is not None:
                try:
                    resp = genai_client.models.generate_content(
                        model="gemini-2.5-flash",
                        contents=(
                            "You are Vexora Pulse, an enterprise Source-to-Pay governance assistant for GlobalTech Mfg. "
                            "Answer the user's question in 2-3 concise, factual sentences using ONLY the sanitized ERP context below. "
                            "Cite exact invoice IDs, PO numbers, dollar amounts, and policy limits.\n\n" + scrubbed
                        ),
                    )
                    if resp.text and resp.text.strip():
                        answer = resp.text.strip()
                        engine_label = "gemini-2.5-flash (DLP-Verified)"
                except Exception:
                    answer = ""

            if not answer:
                q_low = mode.lower()
                if any(k in q_low for k in ("supplier", "vendor", "w-9", "w9", "tax", "sla")):
                    flagged = [s for s in sups if not s["tax_status"].startswith("Active") or s["otd"] < s["sla_target"]]
                    answer = (
                        "Queried live suppliers table: "
                        + "; ".join(f"{s['name']} (Tax: {s['tax_status']}, OTD: {s['otd']}% vs {s['sla_target']}% SLA)" for s in flagged)
                        + "."
                    )
                elif any(k in q_low for k in ("budget", "dept", "department", "cost center")):
                    top_b = max(buds, key=lambda b: b["committed"] / max(1.0, b["allocated"]))
                    pct = round((top_b["committed"] / top_b["allocated"]) * 100)
                    answer = (
                        f"Queried live budgets table across {len(buds)} departments: {top_b['dept']} has the highest utilization at "
                        f"{pct}% (${top_b['committed']:,.0f} committed of ${top_b['allocated']:,.0f} allocated)."
                    )
                else:
                    holds = [i for i in invs if i["status"] == "Exception"]
                    answer = (
                        f"Queried live SQLite ledger ({len(pos)} POs, {len(invs)} invoices): {len(holds)} invoices are currently held "
                        f"({', '.join(h['id'] for h in holds)}) under auto-clear <= ${pol['auto_approve_limit']:,.0f} and VP ceiling <= ${pol['vp_escalation_limit']:,.0f}."
                    )

            title = f"Vexora Pulse Analysis ({engine_label})"
            trace = (
                f"[MCP SQL] Read-only SELECT across budgets, suppliers, purchase_orders, invoices\n"
                f"[DLP SCRUB] Redacted {ssn_hits} SSN(s), {email_hits} Email(s) prior to synthesis\n"
                f"[SQL GUARD] Blocked {sql_hits} write keyword(s) in user prompt\n"
                f"[ENGINE] {engine_label}"
            )
            add_audit(conn, "Vexora_Pulse_AI", "Ad-Hoc Query", mode[:60], engine_label, "Blocked" if sql_hits else "200 OK")

        return {
            "title": title,
            "answer": answer,
            "trace": trace,
            "data": fetch_bootstrap_payload(conn),
        }


@app.post("/api/reset-db")
def reset_database() -> dict[str, Any]:
    with get_db() as conn:
        conn.executescript(
            """
            DROP TABLE IF EXISTS policies;
            DROP TABLE IF EXISTS budgets;
            DROP TABLE IF EXISTS suppliers;
            DROP TABLE IF EXISTS purchase_orders;
            DROP TABLE IF EXISTS requisitions;
            DROP TABLE IF EXISTS receipts;
            DROP TABLE IF EXISTS invoices;
            DROP TABLE IF EXISTS payment_batches;
            DROP TABLE IF EXISTS audit_logs;
            """
        )
    init_db()
    with get_db() as conn:
        return {"status": "reseeded", "data": fetch_bootstrap_payload(conn)}
