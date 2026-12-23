from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
import sys

DB_PATH = Path("erp_ops.db")
REPORT_PATH = Path("executive_rca_report.html")


# --- 1. Seed Realistic Enterprise B2B Integration Database ---
def init_enterprise_db():
  conn = sqlite3.connect(DB_PATH)
  cur = conn.cursor()

  cur.execute("DROP TABLE IF EXISTS integration_incidents")
  cur.execute("DROP TABLE IF EXISTS connector_health")

  cur.execute("""
        CREATE TABLE integration_incidents (
            incident_id TEXT PRIMARY KEY,
            tenant_name TEXT NOT NULL,
            protocol TEXT NOT NULL,
            error_code TEXT NOT NULL,
            severity TEXT NOT NULL,
            blocked_spend_usd REAL NOT NULL,
            root_cause_summary TEXT NOT NULL,
            status TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

  cur.execute("""
        CREATE TABLE connector_health (
            connector_id TEXT PRIMARY KEY,
            erp_target TEXT NOT NULL,
            auth_mode TEXT NOT NULL,
            success_rate_pct REAL NOT NULL,
            p95_latency_ms INTEGER NOT NULL,
            last_incident_code TEXT
        )
    """)

  incidents = [
      (
          "INC-9401",
          "GlobalTech Manufacturing",
          "cXML",
          "CXML_406_SCHEMA_MISMATCH",
          "P1",
          142500.00,
          (
              "Supplier punchout invoice missing mandatory TaxDetail"
              " category='GST' element after ERP upgrade."
          ),
          "OPEN",
          "2026-12-22T02:15:00Z",
      ),
      (
          "INC-9402",
          "Apex BioPharma",
          "REST_API",
          "OAUTH2_REFRESH_REVOKED",
          "P1",
          89400.00,
          (
              "SAP S/4HANA integration service account token expired; 401"
              " Unauthorized blocking PO dispatch queue."
          ),
          "OPEN",
          "2026-12-22T03:05:00Z",
      ),
      (
          "INC-9403",
          "Nordic Retail Group",
          "SFTP_BATCH",
          "SFTP_PGP_DECRYPT_FAIL",
          "P2",
          31200.00,
          (
              "Nightly supplier master CSV batch rejected due to rotated PGP"
              " public key fingerprint mismatch."
          ),
          "OPEN",
          "2026-12-22T04:20:00Z",
      ),
      (
          "INC-9404",
          "Meridian Logistics",
          "SAML_SSO",
          "SAML_ASSERTION_CLOCK_SKEW",
          "P2",
          0.00,
          (
              "IdP NotBefore timestamp 95 seconds ahead of SP clock, causing"
              " infinite SSO redirect loop for approvers."
          ),
          "INVESTIGATING",
          "2026-12-22T05:10:00Z",
      ),
      (
          "INC-9405",
          "Summit Healthcare",
          "DB_SYNC",
          "PG_DEADLOCK_40P01",
          "P3",
          4800.00,
          (
              "Concurrent three-way receipt matching workers locked"
              " invoice_lines row during peak batch window."
          ),
          "MITIGATED",
          "2026-12-21T22:40:00Z",
      ),
  ]

  connectors = [
      ("CONN-SAP-01", "SAP S/4HANA", "OAuth2-JWT", 94.2, 1840, "OAUTH2_REFRESH_REVOKED"),
      ("CONN-NET-02", "Oracle NetSuite", "TBA-HMAC-SHA256", 99.6, 620, None),
      ("CONN-CXML-03", "Supplier cXML Gateway", "Mutual-TLS", 96.8, 910, "CXML_406_SCHEMA_MISMATCH"),
      ("CONN-SFTP-04", "Enterprise SFTP Hub", "SSH-Key+PGP", 97.5, 4200, "SFTP_PGP_DECRYPT_FAIL"),
  ]

  cur.executemany(
      "INSERT INTO integration_incidents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
      incidents,
  )
  cur.executemany(
      "INSERT INTO connector_health VALUES (?, ?, ?, ?, ?, ?)", connectors
  )
  conn.commit()
  conn.close()


init_enterprise_db()


# --- 2. Strict Read-Only SQL Security Guardrail ---
FORBIDDEN_SQL_PATTERN = re.compile(
    r"\b(INSERT|UPDATE|DELETE|DROP|ALTER|CREATE|REPLACE|TRUNCATE|ATTACH|DETACH|PRAGMA|VACUUM|GRANT|REVOKE)\b",
    re.IGNORECASE,
)


def validate_readonly_sql(query: str) -> tuple[bool, str]:
  cleaned = query.strip()
  if not cleaned:
    return False, "Empty SQL query."
  # Block stacked / multi-statement queries
  if ";" in cleaned.rstrip(";"):
    return False, "Security Guardrail: Multi-statement SQL is prohibited."
  if not re.match(r"^(SELECT|WITH)\b", cleaned, re.IGNORECASE):
    return (
        False,
        "Security Guardrail: Only read-only SELECT/WITH queries are permitted.",
    )
  match = FORBIDDEN_SQL_PATTERN.search(cleaned)
  if match:
    return (
        False,
        f"Security Guardrail: Forbidden SQL keyword '{match.group(1).upper()}' blocked.",
    )
  return True, "OK"


# --- 3. MCP Tool Implementations ---
def tool_list_tables() -> dict:
  conn = sqlite3.connect(DB_PATH)
  rows = conn.execute(
      "SELECT name, sql FROM sqlite_master WHERE type='table'"
  ).fetchall()
  conn.close()
  return {"tables": [{"name": r[0], "ddl": r[1]} for r in rows]}


def tool_run_readonly_sql(sql: str) -> dict:
  allowed, reason = validate_readonly_sql(sql)
  if not allowed:
    return {"error": reason, "blocked": True}

  conn = sqlite3.connect(DB_PATH)
  conn.row_factory = sqlite3.Row
  try:
    rows = conn.execute(sql).fetchall()
    return {"row_count": len(rows), "rows": [dict(r) for r in rows]}
  except sqlite3.Error as exc:
    return {"error": f"SQLite execution error: {exc}"}
  finally:
    conn.close()


def tool_generate_executive_rca_report(
    title: str, executive_summary: str, action_items: list[str]
) -> dict:
  generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
  items_html = "".join(f"<li>{item}</li>" for item in action_items)
  html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <title>{title}</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif; background: #f8fafc; color: #0f172a; padding: 32px; }}
    .card {{ max-width: 780px; margin: auto; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 10px; padding: 28px; box-shadow: 0 4px 12px rgba(15,23,42,0.06); }}
    .badge {{ display: inline-block; background: #fee2e2; color: #991b1b; font-weight: 700; font-size: 12px; padding: 4px 10px; border-radius: 999px; }}
    h1 {{ margin-top: 12px; font-size: 22px; }}
    .meta {{ color: #64748b; font-size: 13px; margin-bottom: 20px; }}
    .summary {{ background: #f1f5f9; padding: 16px; border-left: 4px solid #2563eb; border-radius: 6px; line-height: 1.5; }}
    ul {{ line-height: 1.7; padding-left: 20px; }}
  </style>
</head>
<body>
  <div class="card">
    <span class="badge">ENTERPRISE INTEGRATION RCA BRIEFING</span>
    <h1>{title}</h1>
    <div class="meta">Generated: {generated_at} • Protocol: Raw MCP JSON-RPC 2.0 (Read-Only Guarded)</div>
    <div class="summary">{executive_summary}</div>
    <h3>Prioritized Engineering Remediation Plan</h3>
    <ul>{items_html}</ul>
  </div>
</body>
</html>"""
  REPORT_PATH.write_text(html, encoding="utf-8")
  return {
      "status": "SUCCESS",
      "report_file": str(REPORT_PATH.resolve()),
      "action_items_count": len(action_items),
  }


TOOLS_MANIFEST = [
    {
        "name": "list_database_tables",
        "description": "Returns SQLite table names and schemas in erp_ops.db.",
        "inputSchema": {"type": "object", "properties": {}, "required": []},
    },
    {
        "name": "run_readonly_sql",
        "description": (
            "Executes a strictly validated read-only SELECT SQL query against"
            " erp_ops.db."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "Read-only SELECT query to run.",
                }
            },
            "required": ["sql"],
        },
    },
    {
        "name": "generate_executive_rca_report",
        "description": (
            "Generates a formatted HTML Executive Incident RCA report on disk."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "executive_summary": {"type": "string"},
                "action_items": {
                    "type": "array",
                    "items": {"type": "string"},
                },
            },
            "required": ["title", "executive_summary", "action_items"],
        },
    },
]


# --- 4. Raw JSON-RPC 2.0 Over stdio Loop ---
def handle_rpc(request: dict) -> dict | None:
  req_id = request.get("id")
  method = request.get("method")
  params = request.get("params", {})

  if method == "initialize":
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "protocolVersion": "2024-11-05",
            "serverInfo": {"name": "erp-integration-mcp", "version": "2.0.0"},
            "capabilities": {"tools": {}},
        },
    }

  if method == "notifications/initialized":
    return None

  if method == "tools/list":
    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {"tools": TOOLS_MANIFEST},
    }

  if method == "tools/call":
    tool_name = params.get("name")
    args = params.get("arguments", {})

    if tool_name == "list_database_tables":
      output = tool_list_tables()
    elif tool_name == "run_readonly_sql":
      output = tool_run_readonly_sql(args.get("sql", ""))
    elif tool_name == "generate_executive_rca_report":
      output = tool_generate_executive_rca_report(
          args.get("title", "Incident RCA"),
          args.get("executive_summary", ""),
          args.get("action_items", []),
      )
    else:
      output = {"error": f"Unknown tool: {tool_name}"}

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "result": {
            "content": [{"type": "text", "text": json.dumps(output)}]
        },
    }

  return {
      "jsonrpc": "2.0",
      "id": req_id,
      "error": {"code": -32601, "message": f"Method not found: {method}"},
  }


def main():
  for line in sys.stdin:
    line = line.strip()
    if not line:
      continue
    req = json.loads(line)
    resp = handle_rpc(req)
    if resp is not None:
      sys.stdout.write(json.dumps(resp) + "\n")
      sys.stdout.flush()


if __name__ == "__main__":
  main()
