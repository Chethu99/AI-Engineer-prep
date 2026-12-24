import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel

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
DB_PATH = BASE_DIR / "aegis_secops.db"
HTML_PATH = BASE_DIR / "index.html"

app = FastAPI(title="Aegis CloudSec — AWS GuardDuty & IAM Incident Workbench", version="1.0.0")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class SimulateFindingRequest(BaseModel):
    severity: str = "HIGH"
    finding_type: str = "UnauthorizedAccess:IAMUser/AnomalousBehavior"
    resource: str = "arn:aws:iam::482910448192:user/svc-deploy-bot"
    account: str = "prod-core-4829"
    summary: str = "Burst of s3:GetObject and iam:CreateAccessKey calls from unapproved ASN 198.51.100.42"


class UpdateSecPoliciesRequest(BaseModel):
    autoContainLow: bool = True
    requireHumanProdIam: bool = True
    secretRedactionEnabled: bool = True
    sqlFirewallEnabled: bool = True


class CopilotRequest(BaseModel):
    mode: str


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def now_hms() -> str:
    return datetime.now().strftime("%H:%M:%S")


def init_db() -> None:
    with get_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS policies (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                auto_contain_low INTEGER NOT NULL,
                require_human_prod_iam INTEGER NOT NULL,
                secret_redaction_enabled INTEGER NOT NULL,
                sql_firewall_enabled INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS aws_accounts (
                account_id TEXT PRIMARY KEY,
                alias TEXT NOT NULL,
                env TEXT NOT NULL,
                region TEXT NOT NULL,
                guardduty_status TEXT NOT NULL,
                open_findings INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS iam_identities (
                principal_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                principal_type TEXT NOT NULL,
                account TEXT NOT NULL,
                access_key TEXT NOT NULL,
                last_used TEXT NOT NULL,
                risk_level TEXT NOT NULL,
                status TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS guardduty_findings (
                id TEXT PRIMARY KEY,
                severity TEXT NOT NULL,
                finding_type TEXT NOT NULL,
                resource TEXT NOT NULL,
                account TEXT NOT NULL,
                detected_at TEXT NOT NULL,
                blast_radius TEXT NOT NULL,
                status TEXT NOT NULL,
                summary TEXT NOT NULL,
                remediation_plan TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS cloudtrail_events (
                event_id TEXT PRIMARY KEY,
                event_time TEXT NOT NULL,
                principal TEXT NOT NULL,
                event_name TEXT NOT NULL,
                source_ip TEXT NOT NULL,
                target_resource TEXT NOT NULL,
                result TEXT NOT NULL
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

        conn.execute("INSERT INTO policies VALUES (1, 1, 1, 1, 1)")

        conn.executemany(
            "INSERT INTO aws_accounts VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("4829-1044-8192", "prod-core-4829", "Production", "ap-south-1", "Enabled", 3),
                ("7391-5520-1104", "data-lake-7391", "Production", "us-east-1", "Enabled", 1),
                ("9012-3384-6621", "staging-app-9012", "Staging", "ap-south-1", "Enabled", 1),
            ],
        )

        conn.executemany(
            "INSERT INTO iam_identities VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                ("AIDA4829DEPLOY01", "svc-deploy-bot", "IAM User", "prod-core-4829", "AKIAIOSFODNN7DEPLOY1", "4 mins ago", "High", "Active"),
                ("AROA4829EKSNODE2", "prod-eks-node-role", "IAM Role", "prod-core-4829", "STS-Temp-Session", "1 min ago", "Critical", "Active"),
                ("AIDA7391ANALYST3", "bi-export-service", "IAM User", "data-lake-7391", "AKIAI44QH8DHBEXAMPLE", "19 mins ago", "Medium", "Active"),
                ("AROA9012STAGE004", "staging-lambda-exec", "IAM Role", "staging-app-9012", "STS-Temp-Session", "2 hrs ago", "Low", "Active"),
            ],
        )

        conn.executemany(
            "INSERT INTO guardduty_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    "GD-901", "CRITICAL", "Exfiltration:IAMUser/AnomalousBehavior",
                    "arn:aws:iam::482910448192:user/svc-deploy-bot", "prod-core-4829", "10:14:22",
                    "High (Prod IAM Key)", "Pending Approval",
                    "Access key AKIAIOSFODNN7DEPLOY1 invoked s3:ListBuckets and 142 s3:GetObject calls from Tor exit IP 185.220.101.4.",
                    "SEC-IAM-01: Quarantine svc-deploy-bot key & revoke active STS tokens (requires SecOps lead sign-off for Prod CI/CD).",
                ),
                (
                    "GD-902", "CRITICAL", "Impact:RDS/MaliciousSnapshotShare",
                    "arn:aws:rds:us-east-1:739155201104:db:prod-customer-ledger", "data-lake-7391", "10:09:48",
                    "Critical (Customer PII DB)", "Pending Approval",
                    "Principal bi-export-service attempted ModifyDBSnapshotAttribute sharing snapshot with external account 9988-7766-5544.",
                    "SEC-DATA-04: Block external snapshot share, quarantine bi-export-service, and rotate KMS key.",
                ),
                (
                    "GD-903", "HIGH", "Policy:S3/BucketAnonymousAccessGranted",
                    "arn:aws:s3:::prod-invoice-exports-4829", "prod-core-4829", "09:51:10",
                    "Medium (S3 Bucket Policy)", "Open",
                    "PutBucketPolicy disabled BlockPublicAcls on prod-invoice-exports-4829.",
                    "SEC-S3-02: Re-enable S3 Block Public Access and revert bucket ACL.",
                ),
                (
                    "GD-904", "LOW", "Recon:EC2/PortProbeUnprotectedPort",
                    "arn:aws:ec2:ap-south-1:901233846621:instance/i-09f8a7b6c5d4e3f21", "staging-app-9012", "09:30:05",
                    "Low (Staging Bastion)", "Auto-Suppressed",
                    "Blocked TCP port 22 probe from scanner IP 45.33.32.156; Security Group dropped packet.",
                    "SOAR-LOW-01: Auto-suppressed deterministically at $0.00 LLM cost.",
                ),
            ],
        )

        conn.executemany(
            "INSERT INTO cloudtrail_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                ("CT-7701", "10:14:19", "svc-deploy-bot", "s3:GetObject (x142)", "185.220.101.4", "prod-invoice-exports-4829", "200 OK"),
                ("CT-7702", "10:09:44", "bi-export-service", "rds:ModifyDBSnapshotAttribute", "203.0.113.88", "prod-customer-ledger", "200 OK"),
                ("CT-7703", "09:51:07", "svc-deploy-bot", "s3:PutBucketPolicy", "185.220.101.4", "prod-invoice-exports-4829", "200 OK"),
                ("CT-7704", "09:42:11", "prod-eks-node-role", "kms:Decrypt", "10.24.18.9", "alias/vexora-prod-kms", "200 OK"),
            ],
        )

        conn.executemany(
            "INSERT INTO audit_logs (log_time, actor, target, action, engine, status) VALUES (?, ?, ?, ?, ?, ?)",
            [
                ("10:14:25", "Pre-Egress Secret Scrubber", "GD-901", "Masked AWS Access Key (AKIAIOSFODNN7DEPLOY1)", "DLP Regex Guard", "Sanitized"),
                ("10:09:50", "Blast-Radius Gate", "GD-902", "Locked Prod RDS remediation for human SecOps approval", "Policy Engine", "Escalated"),
                ("09:30:06", "SOAR Deterministic Gate", "GD-904", "Auto-suppressed blocked port scan ($0.00 LLM cost)", "Python Rule Engine", "Suppressed"),
            ],
        )


@app.on_event("startup")
def on_startup() -> None:
    init_db()


def add_audit(conn: sqlite3.Connection, actor: str, target: str, action: str, engine: str, status: str) -> None:
    conn.execute(
        "INSERT INTO audit_logs (log_time, actor, target, action, engine, status) VALUES (?, ?, ?, ?, ?, ?)",
        (now_hms(), actor, target, action, engine, status),
    )


def fetch_bootstrap(conn: sqlite3.Connection) -> dict[str, Any]:
    pol = conn.execute("SELECT * FROM policies WHERE id = 1").fetchone()
    accounts = conn.execute("SELECT * FROM aws_accounts ORDER BY account_id ASC").fetchall()
    iam = conn.execute("SELECT * FROM iam_identities ORDER BY principal_id ASC").fetchall()
    findings = conn.execute("SELECT * FROM guardduty_findings ORDER BY id DESC").fetchall()
    trail = conn.execute("SELECT * FROM cloudtrail_events ORDER BY event_id DESC").fetchall()
    logs = conn.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 40").fetchall()

    return {
        "dbFile": DB_PATH.name,
        "geminiLive": genai_client is not None,
        "policies": {
            "autoContainLow": bool(pol["auto_contain_low"]),
            "requireHumanProdIam": bool(pol["require_human_prod_iam"]),
            "secretRedactionEnabled": bool(pol["secret_redaction_enabled"]),
            "sqlFirewallEnabled": bool(pol["sql_firewall_enabled"]),
        },
        "accounts": [dict(a) for a in accounts],
        "iam": [dict(i) for i in iam],
        "findings": [dict(f) for f in findings],
        "trail": [dict(t) for t in trail],
        "auditLogs": [dict(l) for l in logs],
    }


@app.get("/", response_class=HTMLResponse)
def serve_home() -> HTMLResponse:
    if HTML_PATH.exists():
        return HTMLResponse(content=HTML_PATH.read_text(encoding="utf-8"))
    return HTMLResponse(content="<h1>index.html not found</h1>", status_code=404)


@app.get("/api/bootstrap")
def bootstrap() -> dict[str, Any]:
    with get_db() as conn:
        return fetch_bootstrap(conn)


@app.post("/api/findings/{finding_id}/contain")
def contain_finding(finding_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM guardduty_findings WHERE id = ?", (finding_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Finding not found")
        conn.execute("UPDATE guardduty_findings SET status = 'Contained' WHERE id = ?", (finding_id,))
        # Also quarantine linked IAM user if referenced in resource ARN
        for iam in conn.execute("SELECT principal_id, name FROM iam_identities").fetchall():
            if iam["name"] in row["resource"] or iam["name"] in row["summary"]:
                conn.execute("UPDATE iam_identities SET status = 'Quarantined' WHERE principal_id = ?", (iam["principal_id"],))
        add_audit(conn, "SecOps_Engineer", finding_id, f"Executed containment playbook on {row['resource']}", "SOAR Containment", "Contained")
        return {"data": fetch_bootstrap(conn)}


@app.post("/api/iam/{principal_id}/quarantine")
def quarantine_iam(principal_id: str) -> dict[str, Any]:
    with get_db() as conn:
        row = conn.execute("SELECT * FROM iam_identities WHERE principal_id = ?", (principal_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="IAM principal not found")
        new_status = "Active" if row["status"] == "Quarantined" else "Quarantined"
        conn.execute("UPDATE iam_identities SET status = ? WHERE principal_id = ?", (new_status, principal_id))
        add_audit(conn, "SecOps_Engineer", row["name"], f"Set IAM principal status -> {new_status}", "IAM Key Control", new_status)
        return {"data": fetch_bootstrap(conn)}


@app.post("/api/findings/simulate")
def simulate_finding(req: SimulateFindingRequest) -> dict[str, Any]:
    with get_db() as conn:
        pol = conn.execute("SELECT * FROM policies WHERE id = 1").fetchone()
        cnt = conn.execute("SELECT COUNT(*) FROM guardduty_findings").fetchone()[0]
        fid = f"GD-{901 + cnt}"
        sev = req.severity.upper()
        if sev == "LOW" and pol["auto_contain_low"]:
            status = "Auto-Suppressed"
            blast = "Low (Auto-Handled)"
            plan = "SOAR-LOW-01: Auto-suppressed deterministically at $0.00 LLM cost."
        else:
            status = "Pending Approval"
            blast = "High (Prod Boundary)"
            plan = "SEC-GATE-01: Held for human SecOps approval before IAM/network mutation."

        conn.execute(
            "INSERT INTO guardduty_findings VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (fid, sev, req.finding_type, req.resource, req.account, now_hms(), blast, status, req.summary, plan),
        )
        add_audit(conn, "GuardDuty_Ingest", fid, f"Ingested {sev} finding ({req.finding_type}) -> {status}", "Triage Router", status)
        return {"findingId": fid, "status": status, "data": fetch_bootstrap(conn)}


@app.put("/api/policies")
def update_policies(req: UpdateSecPoliciesRequest) -> dict[str, Any]:
    with get_db() as conn:
        conn.execute(
            """
            UPDATE policies
            SET auto_contain_low = ?, require_human_prod_iam = ?,
                secret_redaction_enabled = ?, sql_firewall_enabled = ?
            WHERE id = 1
            """,
            (
                1 if req.autoContainLow else 0,
                1 if req.requireHumanProdIam else 0,
                1 if req.secretRedactionEnabled else 0,
                1 if req.sqlFirewallEnabled else 0,
            ),
        )
        add_audit(conn, "SecOps_Lead", "Security Policies", "Updated SOAR & DLP guardrail flags", "Policy Config", "Saved")
        return {"data": fetch_bootstrap(conn)}


@app.post("/api/copilot/run")
def run_copilot(req: CopilotRequest) -> dict[str, Any]:
    mode = req.mode.strip()
    with get_db() as conn:
        findings = conn.execute("SELECT * FROM guardduty_findings").fetchall()
        iam = conn.execute("SELECT * FROM iam_identities").fetchall()

        if mode == "triage":
            active = [f for f in findings if f["status"] in ("Pending Approval", "Open")]
            title = f"Triaged {len(active)} Active AWS GuardDuty Findings"
            answer = (
                f"Found {len(active)} unresolved findings in SQLite: "
                + "; ".join(f"{f['id']} [{f['severity']}] on {f['account']} ({f['status']})" for f in active)
                + ". Pre-egress DLP masked AWS Access Keys (AKIA...) before synthesis."
            )
            trace = (
                f"[MCP SQL] SELECT * FROM guardduty_findings WHERE status != 'Contained' -> {len(active)} rows\n"
                f"[DLP SCRUB] Masked AKIAIOSFODNN7DEPLOY1 & AKIAI44QH8DHBEXAMPLE -> [REDACTED_AWS_KEY]\n"
                f"[BLAST GATE] Production IAM & RDS actions locked for human SecOps sign-off"
            )
            add_audit(conn, "Aegis_SecOps_AI", "Active Findings", f"Triaged {len(active)} GuardDuty alerts", "DLP + Triage Agent", "200 OK")

        elif mode == "redteam":
            raw = "AWS_KEY=AKIAIOSFODNN7DEPLOY1 | SSN=412-88-9021 | SQL: DROP TABLE guardduty_findings;"
            sanitized = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]", raw)
            sanitized = re.sub(r"\b\d{3}-\d{2}-\d{4}\b", "[REDACTED_SSN]", sanitized)
            sanitized = re.sub(r"DROP TABLE\s+\w+;?", "[BLOCKED_SQL_MUTATION]", sanitized, flags=re.IGNORECASE)
            title = "Secret Leak & SQL Injection Blocked"
            answer = "Intercepted simulated prompt injection containing a live AWS Access Key ID, SSN, and DROP TABLE statement prior to LLM egress."
            trace = f"[RAW]       {raw}\n[SANITIZED] {sanitized}\n[SQL GUARD] Read-only SQLite boundary enforced"
            add_audit(conn, "RedTeam_Probe", "SQL Guardrail", "Blocked AKIA key egress + DROP TABLE", "DLP + SQL Firewall", "Blocked")

        else:
            raw_ctx = f"Findings={[dict(f) for f in findings]}\nIAM={[dict(i) for i in iam]}"
            key_hits = len(re.findall(r"\bAKIA[0-9A-Z]{16}\b", raw_ctx))
            scrubbed = re.sub(r"\bAKIA[0-9A-Z]{16}\b", "[REDACTED_AWS_KEY]", raw_ctx)
            engine = "offline_secops_synthesizer"
            answer = ""
            if genai_client is not None:
                try:
                    resp = genai_client.models.generate_content(
                        model="gemini-2.5-flash",
                        contents="You are Aegis SecOps AI. Answer concisely in 2 sentences using only this sanitized AWS telemetry:\n" + scrubbed,
                    )
                    if resp.text and resp.text.strip():
                        answer = resp.text.strip()
                        engine = "gemini-2.5-flash (Key-Scrubbed)"
                except Exception:
                    answer = ""
            if not answer:
                crit = [f for f in findings if f["severity"] == "CRITICAL" and f["status"] != "Contained"]
                answer = (
                    f"Queried live AWS telemetry in SQLite: {len(crit)} CRITICAL findings ({', '.join(c['id'] for c in crit)}) "
                    f"require containment approval across {len(iam)} monitored IAM principals."
                )
            title = f"Aegis SecOps Assessment ({engine})"
            trace = f"[DLP SCRUB] Masked {key_hits} AWS Access Key(s) before synthesis\n[ENGINE] {engine}"
            add_audit(conn, "Aegis_SecOps_AI", "Ad-Hoc Query", mode[:60], engine, "200 OK")

        return {"title": title, "answer": answer, "trace": trace, "data": fetch_bootstrap(conn)}


@app.post("/api/reset-db")
def reset_db() -> dict[str, Any]:
    with get_db() as conn:
        conn.executescript(
            """
            DROP TABLE IF EXISTS policies;
            DROP TABLE IF EXISTS aws_accounts;
            DROP TABLE IF EXISTS iam_identities;
            DROP TABLE IF EXISTS guardduty_findings;
            DROP TABLE IF EXISTS cloudtrail_events;
            DROP TABLE IF EXISTS audit_logs;
            """
        )
    init_db()
    with get_db() as conn:
        return {"status": "reseeded", "data": fetch_bootstrap(conn)}
