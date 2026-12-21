from datetime import datetime, timezone
import json
import os
import sqlite3
import time
import uuid
from dotenv import load_dotenv
from fastapi import FastAPI, Header, HTTPException
from governance import (
    GOV_DB,
    TENANT_REGISTRY,
    calculate_cost_usd,
    get_tenant_spend,
    record_audit_event,
    scrub_dlp,
)
import httpx
from pydantic import BaseModel

load_dotenv()

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")  # Optional

GEMINI_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"

SLO_LATENCY_TARGET_MS = 3000.0

app = FastAPI(title="Enterprise AI Platform Gateway (Gemini + Claude)")


# --- Structured JSON Logger (Datadog / GCP Cloud Logging Compatible) ---
def emit_structured_log(severity: str, event: str, **fields):
  log_record = {
      "timestamp": datetime.now(timezone.utc).isoformat(),
      "severity": severity,
      "service": "enterprise-ai-gateway",
      "event": event,
      **fields,
  }
  print(json.dumps(log_record), flush=True)


# --- Multi-Provider Execution Adapters ---
async def call_gemini(
    client: httpx.AsyncClient, prompt: str
) -> tuple[str, str, int, int]:
  resp = await client.post(
      GEMINI_URL,
      headers={
          "Authorization": f"Bearer {GEMINI_API_KEY}",
          "Content-Type": "application/json",
      },
      json={
          "model": "gemini-3.5-flash-lite",
          "temperature": 0.1,
          "messages": [
              {
                  "role": "system",
                  "content": "You are an enterprise AI platform assistant.",
              },
              {"role": "user", "content": prompt},
          ],
      },
      timeout=30.0,
  )
  resp.raise_for_status()
  data = resp.json()
  text = data["choices"][0]["message"]["content"]
  usage = data.get("usage", {})
  return (
      "google-gemini",
      "gemini-3.5-flash-lite",
      usage.get("prompt_tokens", 0),
      usage.get("completion_tokens", 0),
      text,
  )


async def call_claude_with_failover(
    client: httpx.AsyncClient, prompt: str, trace_id: str
) -> tuple[str, str, int, int, str]:
  """Routes to Anthropic Claude if configured; fails over cleanly to Gemini otherwise."""
  if ANTHROPIC_API_KEY:
    try:
      resp = await client.post(
          ANTHROPIC_URL,
          headers={
              "x-api-key": ANTHROPIC_API_KEY,
              "anthropic-version": "2023-06-01",
              "Content-Type": "application/json",
          },
          json={
              "model": "claude-sonnet-4-6",
              "max_tokens": 512,
              "messages": [{"role": "user", "content": prompt}],
          },
          timeout=30.0,
      )
      resp.raise_for_status()
      data = resp.json()
      text = data["content"][0]["text"]
      usage = data.get("usage", {})
      return (
          "anthropic-claude",
          "claude-sonnet-4-6",
          usage.get("input_tokens", 0),
          usage.get("output_tokens", 0),
          text,
      )
    except Exception as exc:
      emit_structured_log(
          "WARNING",
          "provider_failover",
          trace_id=trace_id,
          from_provider="anthropic-claude",
          to_provider="google-gemini",
          reason=str(exc),
      )

  else:
    emit_structured_log(
        "INFO",
        "provider_failover",
        trace_id=trace_id,
        from_provider="anthropic-claude",
        to_provider="google-gemini",
        reason="ANTHROPIC_API_KEY not configured in environment",
    )

  return await call_gemini(client, prompt)


# --- Request / Response Schemas ---
class PlatformChatRequest(BaseModel):
  prompt: str
  tier: str = "fast"  # "fast" -> Gemini | "reasoning" -> Claude (with Gemini failover)


@app.post("/v1/chat")
async def platform_chat(
    req: PlatformChatRequest, x_api_key: str = Header(default="")
):
  t0 = time.perf_counter()
  trace_id = f"tr-{uuid.uuid4().hex[:12]}"

  # 1. IAM Authentication Check
  tenant = TENANT_REGISTRY.get(x_api_key)
  if not tenant:
    emit_structured_log(
        "WARNING", "iam_auth_failed", trace_id=trace_id, status_code=401
    )
    raise HTTPException(
        status_code=401, detail="Invalid or missing X-Api-Key."
    )

  tenant_id = tenant["tenant_id"]

  # 2. IAM RBAC Model Tier Check
  if req.tier not in tenant["allowed_tiers"]:
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    record_audit_event(
        trace_id, tenant_id, "blocked", "none", 0, 0, 0.0, 0, latency_ms, True, 403
    )
    emit_structured_log(
        "WARNING",
        "iam_rbac_denied",
        trace_id=trace_id,
        tenant_id=tenant_id,
        requested_tier=req.tier,
        allowed_tiers=tenant["allowed_tiers"],
    )
    raise HTTPException(
        status_code=403,
        detail=(
            f"IAM Policy Denied: Tenant '{tenant_id}' is not authorized for"
            f" tier '{req.tier}'."
        ),
    )

  # 3. FinOps Hard Budget Gate
  current_spend = get_tenant_spend(tenant_id)
  if current_spend >= tenant["monthly_budget_usd"]:
    latency_ms = round((time.perf_counter() - t0) * 1000, 2)
    record_audit_event(
        trace_id, tenant_id, "blocked", "none", 0, 0, 0.0, 0, latency_ms, True, 402
    )
    emit_structured_log(
        "ERROR",
        "budget_cap_exceeded",
        trace_id=trace_id,
        tenant_id=tenant_id,
        current_spend_usd=current_spend,
        budget_usd=tenant["monthly_budget_usd"],
    )
    raise HTTPException(
        status_code=402,
        detail=(
            f"Budget Exceeded: Tenant '{tenant_id}' has spent"
            f" ${current_spend:.6f} of ${tenant['monthly_budget_usd']:.6f}"
            " monthly cap."
        ),
    )

  # 4. Data Loss Prevention (DLP) Redaction
  sanitized_prompt, dlp_findings = scrub_dlp(req.prompt)
  dlp_total = sum(dlp_findings.values())
  if dlp_total > 0:
    emit_structured_log(
        "WARNING",
        "dlp_redaction_triggered",
        trace_id=trace_id,
        tenant_id=tenant_id,
        redactions=dlp_findings,
    )

  # 5. Multi-Provider Routing (Gemini vs. Claude)
  async with httpx.AsyncClient() as client:
    if req.tier == "reasoning":
      provider, model, p_tok, c_tok, answer = await call_claude_with_failover(
          client, sanitized_prompt, trace_id
      )
    else:
      provider, model, p_tok, c_tok, answer = await call_gemini(
          client, sanitized_prompt
      )

  latency_ms = round((time.perf_counter() - t0) * 1000, 2)
  cost_usd = calculate_cost_usd(model, p_tok, c_tok)
  slo_met = latency_ms <= SLO_LATENCY_TARGET_MS

  # 6. Record Cost & Observability Telemetry
  record_audit_event(
      trace_id,
      tenant_id,
      provider,
      model,
      p_tok,
      c_tok,
      cost_usd,
      dlp_total,
      latency_ms,
      slo_met,
      200,
  )
  emit_structured_log(
      "INFO",
      "inference_completed",
      trace_id=trace_id,
      tenant_id=tenant_id,
      provider=provider,
      model=model,
      dlp_redactions=dlp_findings,
      prompt_tokens=p_tok,
      completion_tokens=c_tok,
      cost_usd=cost_usd,
      latency_ms=latency_ms,
      slo_met=slo_met,
  )

  return {
      "trace_id": trace_id,
      "tenant_id": tenant_id,
      "provider": provider,
      "model": model,
      "dlp_redactions": dlp_findings,
      "sanitized_prompt_sent": sanitized_prompt,
      "answer": answer,
      "cost_usd": cost_usd,
      "latency_ms": latency_ms,
      "slo_met": slo_met,
  }


@app.get("/v1/governance/slo")
async def governance_slo_report():
  """Returns FinOps spend per tenant, DLP blocks, and SLO compliance rate."""
  conn = sqlite3.connect(GOV_DB)
  conn.row_factory = sqlite3.Row

  tenant_rows = conn.execute("""
        SELECT
            tenant_id,
            COUNT(*) AS total_calls,
            SUM(dlp_redactions) AS total_dlp_redactions,
            ROUND(SUM(cost_usd), 8) AS total_spend_usd,
            ROUND(AVG(latency_ms), 2) AS avg_latency_ms
        FROM audit_ledger
        GROUP BY tenant_id
    """).fetchall()

  slo_row = conn.execute("""
        SELECT
            COUNT(*) AS total,
            SUM(slo_met) AS met
        FROM audit_ledger
        WHERE status_code = 200
    """).fetchone()
  conn.close()

  total_ok = slo_row["total"] or 0
  met_ok = slo_row["met"] or 0
  slo_pct = round((met_ok / total_ok * 100), 2) if total_ok > 0 else 100.0

  return {
      "slo_target_ms": SLO_LATENCY_TARGET_MS,
      "slo_compliance_pct": slo_pct,
      "tenants": [dict(r) for r in tenant_rows],
  }
