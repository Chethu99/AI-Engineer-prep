"""Vexora SpendOS Model Context Protocol (MCP) Server (stdio JSON-RPC + FastAPI bridge)."""
from __future__ import annotations
import vexora_rbac

def _enforce_mcp_rbac(tool_name: str, args: dict):
    role = (args or {}).get('caller_role', 'VP_FINANCE')
    cc = (args or {}).get('cost_center') or (args or {}).get('department') or 'Cloud Infrastructure'
    amt = float((args or {}).get('amount') or 0.0)
    action = 'APPROVE' if 'approve' in (tool_name or '').lower() else 'READ'
    if (args or {}).get('caller_role'):
        return vexora_rbac.authorize_record_access(role, cc, amt, action)
    return {'allowed': True, 'reason': 'DEFAULT_INTERNAL_SESSION', 'caller_role': role}


import json
import sqlite3
import sys
from pathlib import Path
from typing import Any

from vexora_adk_agent import _find_po_row, investigate_invoice, tool_audit_invoice_3way
from vexora_rag import search_policies

BASE_DIR = Path(__file__).resolve().parent
DB_PATH = BASE_DIR / "vexora_erp.db"

MCP_TOOLS: list[dict[str, Any]] = [
    {
        "name": "list_routed_invoices",
        "description": "Query live SpendOS invoices filtered by routing lane (e.g. VP_ESCALATION_GATE, HUMAN_REVIEW_QUEUE, COMPLIANCE_HOLD).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "routing_lane": {"type": "string", "description": "Optional routing lane filter"},
                "limit": {"type": "integer", "default": 10},
            },
        },
    },
    {
        "name": "get_po_utilization",
        "description": "Inspect a Purchase Order 3-way match status, committed amount, and verified goods receipts.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "invoice_id": {"type": "string", "description": "Invoice ID linked to the PO (e.g. INV-1064)"},
            },
            "required": ["invoice_id"],
        },
    },
    {
        "name": "search_procurement_policy",
        "description": "Run Hybrid BM25 + Semantic RAG search across procurement SOPs, compliance policies, and vendor MSAs.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Policy or contract question"},
                "top_k": {"type": "integer", "default": 3},
            },
            "required": ["query"],
        },
    },
    {
        "name": "investigate_invoice_adk",
        "description": "Run the multi-step Google ADK Governance Agent to audit an invoice, check budget, and cite policy clauses.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "invoice_id": {"type": "string", "description": "Target invoice ID (e.g. INV-1064)"},
            },
            "required": ["invoice_id"],
        },
    },
    {
        "name": "trigger_webhook_approval",
        "description": "Approve or reject an invoice via the audited SpendOS webhook callback pipeline.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "invoice_id": {"type": "string", "description": "Target invoice ID"},
                "decision": {"type": "string", "enum": ["APPROVE", "REJECT"], "default": "APPROVE"},
            },
            "required": ["invoice_id"],
        },
    },
]


def get_mcp_manifest() -> dict[str, Any]:
    return {
        "protocolVersion": "2024-11-05",
        "serverInfo": {
            "name": "vexora-spendos-mcp",
            "version": "1.0.0",
            "transport": "stdio / http-bridge",
            "entryCommand": "python vexora_mcp_server.py",
        },
        "tools": MCP_TOOLS,
    }


def execute_mcp_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    args = arguments or {}
    if name == "list_routed_invoices":
        lane = str(args.get("routing_lane", "")).strip()
        limit = int(args.get("limit", 10))
        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        try:
            inv_cols = {c[1] for c in conn.execute("PRAGMA table_info(invoices)").fetchall()}
            if lane and "routing_lane" in inv_cols:
                rows = conn.execute(
                    "SELECT * FROM invoices WHERE routing_lane = ? LIMIT ?",
                    (lane, limit),
                ).fetchall()
            elif "routing_lane" in inv_cols:
                rows = conn.execute(
                    "SELECT * FROM invoices WHERE routing_lane != 'AUTO_APPROVED' LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM invoices WHERE status != 'AUTO_APPROVED' LIMIT ?",
                    (limit,),
                ).fetchall()

            formatted = []
            for r in rows:
                d = dict(r)
                po_num = str(d.get("po_number") or d.get("po") or "")
                po_row = _find_po_row(conn, po_num) if po_num else {}
                formatted.append({
                    "id": d.get("id"),
                    "po_number": po_num or "N/A",
                    "supplier": d.get("supplier") or d.get("supplier_name") or po_row.get("supplier") or "Unknown",
                    "department": d.get("department") or po_row.get("department") or "Cloud Infrastructure",
                    "amount": float(d.get("amount") or d.get("total_amount") or 0.0),
                    "status": d.get("status", "UNKNOWN"),
                    "routing_lane": d.get("routing_lane", "UNKNOWN"),
                })
            return {"count": len(formatted), "invoices": formatted}
        finally:
            conn.close()

    if name == "get_po_utilization":
        inv_id = str(args.get("invoice_id", "INV-1064")).strip()
        return tool_audit_invoice_3way(inv_id)

    if name == "search_procurement_policy":
        q = str(args.get("query", "VP escalation ceiling")).strip()
        top_k = int(args.get("top_k", 3))
        return {"query": q, "results": search_policies(query=q, top_k=top_k)}

    if name == "investigate_invoice_adk":
        inv_id = str(args.get("invoice_id", "INV-1064")).strip()
        return investigate_invoice(inv_id)

    if name == "trigger_webhook_approval":
        inv_id = str(args.get("invoice_id", "")).strip()
        decision = str(args.get("decision", "APPROVE")).upper().strip()
        if not inv_id:
            return {"ok": False, "error": "invoice_id is required"}
        new_status = "APPROVED_VIA_MCP_WEBHOOK" if decision == "APPROVE" else "REJECTED_VIA_MCP_WEBHOOK"
        new_lane = "WEBHOOK_APPROVED" if decision == "APPROVE" else "WEBHOOK_REJECTED"
        conn = sqlite3.connect(str(DB_PATH))
        try:
            inv_cols = {c[1] for c in conn.execute("PRAGMA table_info(invoices)").fetchall()}
            sets, vals = [], []
            if "status" in inv_cols:
                sets.append("status = ?")
                vals.append(new_status)
            if "routing_lane" in inv_cols:
                sets.append("routing_lane = ?")
                vals.append(new_lane)
            if "policy_note" in inv_cols:
                sets.append("policy_note = ?")
                vals.append(f"Signed off via MCP tool trigger_webhook_approval ({decision})")
            if sets:
                vals.append(inv_id)
                conn.execute(f"UPDATE invoices SET {', '.join(sets)} WHERE id = ?", tuple(vals))
            conn.commit()
        finally:
            conn.close()
        return {"ok": True, "invoice_id": inv_id, "status": new_status, "via": "vexora-spendos-mcp"}

    return {"ok": False, "error": f"Unknown MCP tool: {name}"}


def run_stdio_server() -> None:
    """Standard JSON-RPC 2.0 MCP server loop over stdin/stdout."""
    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            continue

        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if method == "initialize":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "serverInfo": {"name": "vexora-spendos-mcp", "version": "1.0.0"},
                    "capabilities": {"tools": {}},
                },
            }
        elif method == "tools/list":
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
        elif method == "tools/call":
            t_name = params.get("name", "")
            t_args = params.get("arguments") or {}
            out = execute_mcp_tool(t_name, t_args)
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, indent=2)}]},
            }
        else:
            resp = {"jsonrpc": "2.0", "id": req_id, "result": {}}

        if req_id is not None:
            sys.stdout.write(json.dumps(resp) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_server()
