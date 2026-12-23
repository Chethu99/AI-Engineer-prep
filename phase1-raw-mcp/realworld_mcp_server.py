from pathlib import Path
import sqlite3
from typing import Any
from fastapi import FastAPI, Request

app = FastAPI(title="Production SaaS Ops MCP Server")

DB_PATH = Path("prod_ops.db")
LOG_PATH = Path("prod_gateway.log")


def init_prod_environment():
  if DB_PATH.exists():
    DB_PATH.unlink()  # Fresh realistic dataset on each restart

  conn = sqlite3.connect(DB_PATH)
  conn.executescript("""
        CREATE TABLE tenants (
            tenant_id TEXT PRIMARY KEY,
            company_name TEXT,
            tier TEXT,
            webhook_url TEXT
        );
        CREATE TABLE payout_batches (
            batch_id TEXT PRIMARY KEY,
            tenant_id TEXT,
            amount_usd REAL,
            status TEXT,
            failure_reason TEXT,
            created_at TEXT
        );
        CREATE TABLE webhook_deliveries (
            delivery_id INTEGER PRIMARY KEY,
            tenant_id TEXT,
            event_type TEXT,
            http_status INTEGER,
            retry_count INTEGER,
            timestamp TEXT
        );

        INSERT INTO tenants VALUES
            ('TNT-101', 'Apex Logistics', 'Enterprise', 'https://hooks.apexlogistics.io/payouts'),
            ('TNT-102', 'Northstar Retail', 'Enterprise', 'https://api.northstar.com/v2/webhooks'),
            ('TNT-103', 'PixelCraft Studio', 'Growth', 'https://pixelcraft.dev/hooks');

        INSERT INTO payout_batches VALUES
            ('BAT-9001', 'TNT-101', 42500.00, 'settled', NULL, '2026-12-20 11:00:00'),
            ('BAT-9002', 'TNT-102', 118400.00, 'failed', 'WEBHOOK_ACK_TIMEOUT', '2026-12-20 14:15:00'),
            ('BAT-9003', 'TNT-102', 64200.50, 'failed', 'WEBHOOK_ACK_TIMEOUT', '2026-12-20 14:45:00'),
            ('BAT-9004', 'TNT-103', 3100.00, 'settled', NULL, '2026-12-20 15:00:00');

        INSERT INTO webhook_deliveries VALUES
            (1, 'TNT-101', 'payout.settled', 200, 0, '2026-12-20 11:00:02'),
            (2, 'TNT-102', 'payout.initiated', 401, 3, '2026-12-20 14:15:05'),
            (3, 'TNT-102', 'payout.initiated', 401, 5, '2026-12-20 14:45:08'),
            (4, 'TNT-102', 'payout.failed', 429, 5, '2026-12-20 14:52:11');
    """)
  conn.commit()
  conn.close()

  LOG_PATH.write_text(
      "2026-12-20 14:14:59 INFO  [payout-worker] Dispatching batch BAT-9002"
      " for TNT-102 ($118,400.00)\n"
      "2026-12-20 14:15:05 ERROR [webhook-dispatcher] TNT-102 rejected payload:"
      " HTTP 401 Unauthorized (HMAC signature mismatch - signing secret"
      " rotated?)\n"
      "2026-12-20 14:45:08 ERROR [webhook-dispatcher] TNT-102 rejected payload"
      " for BAT-9003: HTTP 401 Unauthorized\n"
      "2026-12-20 14:52:11 WARN  [webhook-dispatcher] TNT-102 endpoint"
      " returning HTTP 429 Too Many Requests after aggressive retry storm\n"
      "2026-12-20 14:53:00 ERROR [payout-worker] Circuit breaker tripped for"
      " TNT-102; holding $182,600.50 in failed batches\n",
      encoding="utf-8",
  )


init_prod_environment()


# --- Tools ---
def list_db_tables() -> dict:
  conn = sqlite3.connect(DB_PATH)
  rows = conn.execute(
      "SELECT name, sql FROM sqlite_master WHERE type='table'"
  ).fetchall()
  conn.close()
  return {"tables": [{"name": r[0], "schema": r[1]} for r in rows]}


def run_readonly_sql(query: str) -> dict:
  cleaned = query.strip().lower()
  if not cleaned.startswith("select"):
    return {"error": "Blocked: Only SELECT queries are permitted."}
  try:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    rows = [dict(row) for row in conn.execute(query).fetchall()]
    conn.close()
    return {"row_count": len(rows), "rows": rows}
  except Exception as e:
    return {"error": str(e)}


def read_gateway_logs(lines: int = 10) -> dict:
  all_lines = LOG_PATH.read_text(encoding="utf-8").splitlines()
  return {"lines": all_lines[-lines:]}


TOOL_DEFINITIONS = [
    {
        "name": "list_db_tables",
        "description": (
            "Returns all table names and CREATE TABLE schemas in prod_ops.db."
            " Call this first before writing SQL."
        ),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "run_readonly_sql",
        "description": (
            "Executes a read-only SQL SELECT query against prod_ops.db."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "read_gateway_logs",
        "description": "Reads the last N lines of prod_gateway.log.",
        "inputSchema": {
            "type": "object",
            "properties": {"lines": {"type": "integer", "default": 10}},
        },
    },
]

TOOL_HANDLERS = {
    "list_db_tables": list_db_tables,
    "run_readonly_sql": run_readonly_sql,
    "read_gateway_logs": read_gateway_logs,
}


@app.post("/mcp")
async def mcp_endpoint(request: Request) -> dict[str, Any]:
  payload = await request.json()
  req_id = payload.get("id")
  method = payload.get("method")
  params = payload.get("params", {})

  if method == "tools/list":
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {"tools": TOOL_DEFINITIONS},
    }

  if method == "tools/call":
    name = params.get("name")
    args = params.get("arguments", {})
    if name not in TOOL_HANDLERS:
      return {
          "jsonrpc": "2.0",
          "id": req_id,
          "error": {"code": -32601, "message": f"Unknown tool: {name}"},
      }
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {"content": TOOL_HANDLERS[name](**args)},
    }

  return {
      "jsonrpc": "2.0",
      "id": req_id,
      "error": {"code": -32601, "message": f"Unsupported method: {method}"},
  }
