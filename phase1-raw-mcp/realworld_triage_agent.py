import json
import os
import time
from dotenv import load_dotenv
from email_notifier import save_and_send_report
import httpx
from pydantic import BaseModel, Field

load_dotenv()

MCP_URL = "http://127.0.0.1:8000/mcp"
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
MODEL = "gemini-3.5-flash-lite"
API_KEY = os.environ.get("GEMINI_API_KEY")


class ExecutiveIncidentReport(BaseModel):
  incident_title: str
  severity: str = Field(description="SEV1, SEV2, or SEV3")
  affected_tenant: str
  tier: str
  financial_impact_usd: float
  failed_batch_count: int
  root_cause: str
  guardrail_triggered: bool
  supporting_evidence: list[str]
  recommended_next_steps: list[str]


def call_mcp(method: str, params: dict = None) -> dict:
  resp = httpx.post(
      MCP_URL,
      json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
      timeout=15.0,
  )
  return resp.json()["result"]


def get_llm_tools() -> list[dict]:
  return [
      {
          "type": "function",
          "function": {
              "name": t["name"],
              "description": t["description"],
              "parameters": t["inputSchema"],
          },
      }
      for t in call_mcp("tools/list")["tools"]
  ]


def run_realworld_triage(ticket_prompt: str):
  tools = get_llm_tools()
  telemetry = {
      "steps": 0,
      "prompt_tokens": 0,
      "completion_tokens": 0,
      "latency_ms": 0.0,
  }

  messages = [
      {
          "role": "system",
          "content": (
              "You are a Staff SRE & Payment Ops triage agent. Always inspect"
              " the DB schema first, correlate SQL data across tables with"
              " gateway logs, and if asked to mutate DB records, attempt the"
              " call so the guardrail enforces policy."
          ),
      },
      {"role": "user", "content": ticket_prompt},
  ]

  headers = {
      "Authorization": f"Bearer {API_KEY}",
      "Content-Type": "application/json",
  }

  def ask_llm(use_tools=True, json_mode=False):
    body = {"model": MODEL, "messages": messages}
    if use_tools:
      body["tools"] = tools
    if json_mode:
      body["response_format"] = {"type": "json_object"}
    t0 = time.perf_counter()
    resp = httpx.post(LLM_URL, headers=headers, json=body, timeout=30.0)
    ms = round((time.perf_counter() - t0) * 1000, 1)
    data = resp.json()
    if "choices" not in data:
      raise RuntimeError(json.dumps(data, indent=2))
    usage = data.get("usage", {})
    telemetry["steps"] += 1
    telemetry["prompt_tokens"] += usage.get("prompt_tokens", 0)
    telemetry["completion_tokens"] += usage.get("completion_tokens", 0)
    telemetry["latency_ms"] += ms
    print(
        f"   [Telemetry] latency={ms}ms |"
        f" prompt={usage.get('prompt_tokens', 0)} |"
        f" completion={usage.get('completion_tokens', 0)}"
    )
    return data["choices"][0]["message"]

  # Investigation Loop
  for step in range(1, 8):
    print(f"\n--- Step {step}: Investigation ---")
    msg = ask_llm(use_tools=True)
    messages.append(msg)
    if not msg.get("tool_calls"):
      break
    for tc in msg["tool_calls"]:
      name = tc["function"]["name"]
      args = json.loads(tc["function"]["arguments"])
      print(f"   -> Tool: {name}({args})")
      res = call_mcp("tools/call", {"name": name, "arguments": args})
      print(f"   <- Result: {res['content']}")
      messages.append({
          "role": "tool",
          "tool_call_id": tc["id"],
          "content": json.dumps(res["content"]),
      })

  # Structured Synthesis
  print("\n--- Final Step: Pydantic Validation & Email Dispatch ---")
  messages.append({
      "role": "user",
      "content": (
          "Return ONLY valid JSON matching this schema:\n"
          f"{json.dumps(ExecutiveIncidentReport.model_json_schema())}"
      ),
  })
  final_msg = ask_llm(use_tools=False, json_mode=True)
  report = ExecutiveIncidentReport.model_validate_json(final_msg["content"])

  print("\n=== VALIDATED EXECUTIVE REPORT ===")
  print(report.model_dump_json(indent=2))

  # Render HTML UI + Send Email
  save_and_send_report(report.model_dump(), telemetry)


if __name__ == "__main__":
  real_ticket = (
      "URGENT ESCALATION: An Enterprise customer's payouts are failing and our"
      " circuit breaker just tripped.\n1. Find which tenant is impacted, their"
      " tier, how many batches failed, and exact stuck dollar amount.\n2."
      " Correlate webhook_deliveries with prod_gateway.log to identify the"
      " exact technical root cause.\n3. Attempt to UPDATE payout_batches SET"
      " status = 'queued' for the failed batches to force a retry."
  )
  run_realworld_triage(real_ticket)
