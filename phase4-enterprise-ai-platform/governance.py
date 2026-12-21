from pathlib import Path
import re
import sqlite3
import time

GOV_DB = Path("platform_governance.db")

# --- 1. Enterprise IAM & Tenant Policy Registry ---
# Maps internal team API keys to identity, RBAC model tiers, and monthly USD caps
TENANT_REGISTRY = {
    "cp-key-support": {
        "tenant_id": "support-engineering",
        "role": "platform-consumer",
        "allowed_tiers": ["fast", "reasoning"],
        "monthly_budget_usd": 10.00,
    },
    "cp-key-restricted": {
        "tenant_id": "compliance-sandbox",
        "role": "restricted-consumer",
        "allowed_tiers": ["fast"],  # Blocked from expensive reasoning models
        "monthly_budget_usd": 5.00,
    },
    "cp-key-tiny-budget": {
        "tenant_id": "intern-pilot",
        "role": "pilot-consumer",
        "allowed_tiers": ["fast"],
        "monthly_budget_usd": (
            0.00005
        ),  # Tiny cap so we can test live budget cutoffs
    },
}

# --- 2. Model Pricing Table (USD per 1,000,000 tokens) ---
MODEL_PRICING = {
    "gemini-3.5-flash-lite": {"input_per_1m": 0.075, "output_per_1m": 0.30},
    "claude-sonnet-4-6": {"input_per_1m": 3.00, "output_per_1m": 15.00},
}


# --- 3. Initialize Governance & Audit Database ---
def init_governance_db():
  conn = sqlite3.connect(GOV_DB)
  conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_ledger (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            trace_id TEXT,
            tenant_id TEXT,
            provider TEXT,
            model TEXT,
            prompt_tokens INTEGER,
            completion_tokens INTEGER,
            cost_usd REAL,
            dlp_redactions INTEGER,
            latency_ms REAL,
            slo_met INTEGER,
            status_code INTEGER,
            created_at REAL
        )
    """)
  conn.commit()
  conn.close()


init_governance_db()


# --- 4. Data Loss Prevention (DLP) PII & Secret Scrubber ---
DLP_RULES = [
    (
        "SECRET_KEY",
        re.compile(
            r"\b(?:sk-[A-Za-z0-9]{16,}|AIza[0-9A-Za-z\-_]{20,}|ghp_[A-Za-z0-9]{20,})\b"
        ),
    ),
    (
        "EMAIL",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    ),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("CREDIT_CARD", re.compile(r"\b(?:\d[ -]*?){13,16}\b")),
]


def scrub_dlp(text: str) -> tuple[str, dict[str, int]]:
  """Redacts PII and credentials before prompts leave the internal network."""
  sanitized = text
  findings: dict[str, int] = {}
  for label, pattern in DLP_RULES:
    sanitized, count = pattern.subn(f"[REDACTED_{label}]", sanitized)
    if count > 0:
      findings[label] = count
  return sanitized, findings


# --- 5. Cost Calculation & Budget Enforcement ---
def calculate_cost_usd(
    model: str, prompt_tokens: int, completion_tokens: int
) -> float:
  rates = MODEL_PRICING.get(
      model, {"input_per_1m": 0.10, "output_per_1m": 0.40}
  )
  cost = (prompt_tokens / 1_000_000) * rates["input_per_1m"] + (
      completion_tokens / 1_000_000
  ) * rates["output_per_1m"]
  return round(cost, 8)


def get_tenant_spend(tenant_id: str) -> float:
  conn = sqlite3.connect(GOV_DB)
  row = conn.execute(
      "SELECT COALESCE(SUM(cost_usd), 0.0) FROM audit_ledger WHERE tenant_id"
      " = ?",
      (tenant_id,),
  ).fetchone()
  conn.close()
  return round(float(row[0]), 8)


def record_audit_event(
    trace_id: str,
    tenant_id: str,
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    cost_usd: float,
    dlp_redactions: int,
    latency_ms: float,
    slo_met: bool,
    status_code: int,
):
  conn = sqlite3.connect(GOV_DB)
  conn.execute(
      """
        INSERT INTO audit_ledger (
            trace_id, tenant_id, provider, model, prompt_tokens, completion_tokens,
            cost_usd, dlp_redactions, latency_ms, slo_met, status_code, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """,
      (
          trace_id,
          tenant_id,
          provider,
          model,
          prompt_tokens,
          completion_tokens,
          cost_usd,
          dlp_redactions,
          latency_ms,
          1 if slo_met else 0,
          status_code,
          time.time(),
      ),
  )
  conn.commit()
  conn.close()
