import asyncio
import inspect
import json
import os
from pathlib import Path
import time
from dotenv import load_dotenv

load_dotenv()

if os.environ.get("GEMINI_API_KEY") and not os.environ.get("GOOGLE_API_KEY"):
  os.environ["GOOGLE_API_KEY"] = os.environ["GEMINI_API_KEY"]

from enterprise_tools import (
    EXECUTION_AUDIT_LOG,
    TICKETS_DB,
    check_compliance_policy,
    execute_ticket_resolution,
    get_ticket_and_invoice,
    try_deterministic_workflow,
)
from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

try:
  from google.adk.agents.context_cache_config import ContextCacheConfig
  from google.adk.apps.app import App

  HAS_ADK_APP = True
except ImportError:
  HAS_ADK_APP = False

MODEL_ID = "gemini-3.5-flash-lite"
APP_NAME = "coupa_field_triage_app"
USER_ID = "procurement_ops_webhook"
AUDIT_FILE = Path("triage_audit_trail.json")

# --- 1. Specialized Google ADK Sub-Agents ---
policy_specialist = Agent(
    name="policy_compliance_agent",
    model=MODEL_ID,
    description=(
        "Checks corporate procurement compliance policies and determines"
        " whether an invoice hold qualifies for conditional release or"
        " requires human VP Finance escalation."
    ),
    instruction=(
        "You are the Procurement Compliance Specialist. Use"
        " `check_compliance_policy` for the ticket's category, evaluate the"
        " invoice amount and notes against policy limits, and return a clear"
        " verdict ('CONDITIONAL_RELEASE' or 'ESCALATE_VP_FINANCE') citing the"
        " policy rule ID."
    ),
    tools=[check_compliance_policy],
)

execution_specialist = Agent(
    name="resolution_execution_agent",
    model=MODEL_ID,
    description=(
        "Inspects invoice records and commits the verified resolution status"
        " into the enterprise procurement system."
    ),
    instruction=(
        "You are the ERP Resolution Execution Specialist. Inspect the ticket"
        " using `get_ticket_and_invoice`, then commit the verified decision"
        " using `execute_ticket_resolution` with a concise, audit-ready"
        " justification."
    ),
    tools=[get_ticket_and_invoice, execute_ticket_resolution],
)

# --- 2. Root Coordinator Agent ---
triage_coordinator = Agent(
    name="triage_coordinator_agent",
    model=MODEL_ID,
    description=(
        "Lead forward-deployed coordinator that triages complex procurement"
        " hold webhooks by delegating policy checks and ERP execution."
    ),
    instruction=(
        "You are the Lead Procurement Triage Coordinator. For an incoming"
        " invoice hold webhook:\n"
        "1. Retrieve ticket details via `get_ticket_and_invoice`.\n"
        "2. Delegate to `policy_compliance_agent` to verify compliance rules"
        " for the ticket's category and amount.\n"
        "3. Delegate to `resolution_execution_agent` to apply the final"
        " decision (`CONDITIONAL_RELEASE` or `ESCALATE_VP_FINANCE`).\n"
        "4. Provide a crisp 2-sentence operational summary."
    ),
    tools=[get_ticket_and_invoice],
    sub_agents=[policy_specialist, execution_specialist],
)


# --- 3. Event-Driven Webhook Processor ---
async def process_webhook_event(
    runner: Runner,
    session_service: InMemorySessionService,
    webhook_event: dict,
) -> dict:
  ticket_id = webhook_event["ticket_id"]
  t0 = time.perf_counter()

  print("=" * 74)
  print(
      f"WEBHOOK RECEIVED: event={webhook_event['event_type']} |"
      f" ticket={ticket_id}"
  )
  print("=" * 74)

  # Step A: Deterministic Gate ("Know When It Isn't an Agent")
  deterministic_result = try_deterministic_workflow(ticket_id)
  if deterministic_result:
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    print(
        f"  [DETERMINISTIC GATE] Resolved without LLM in {elapsed_ms}ms ($0.00"
        " spent)"
    )
    print(f"  Action : {deterministic_result['action']}")
    print(f"  Detail : {deterministic_result['detail']}\n")
    return {
        "ticket_id": ticket_id,
        "path": "deterministic",
        "latency_ms": elapsed_ms,
        "final_status": TICKETS_DB[ticket_id]["status"],
    }

  # Step B: Escalate Complex Exceptions to Google ADK Multi-Agent System
  print(
      "  [ESCALATED TO GOOGLE ADK] Invoking multi-agent coordinator +"
      " sub-agents..."
  )
  session_id = f"sess-{ticket_id.lower()}"
  maybe_coro = session_service.create_session(
      app_name=APP_NAME, user_id=USER_ID, session_id=session_id
  )
  if inspect.isawaitable(maybe_coro):
    await maybe_coro

  prompt = (
      f"Incoming ERP webhook alert: Ticket {ticket_id} is currently ON_HOLD."
      " Investigate the ticket, verify corporate compliance policy, execute"
      " the appropriate resolution, and report the outcome."
  )
  user_msg = types.Content(role="user", parts=[types.Part(text=prompt)])

  final_reply = ""
  async for event in runner.run_async(
      user_id=USER_ID, session_id=session_id, new_message=user_msg
  ):
    if event.is_final_response() and event.content and event.content.parts:
      for part in event.content.parts:
        if getattr(part, "text", None):
          final_reply += part.text

  elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
  print(
      f"  [ADK COMPLETE] Final ERP Status: {TICKETS_DB[ticket_id]['status']}"
      f" ({elapsed_ms}ms)"
  )
  print(f"  Coordinator Summary: {final_reply.strip()}\n")
  return {
      "ticket_id": ticket_id,
      "path": "google-adk-multi-agent",
      "latency_ms": elapsed_ms,
      "final_status": TICKETS_DB[ticket_id]["status"],
  }


async def main():
  session_service = InMemorySessionService()

  if HAS_ADK_APP:
    triage_app = App(
        name=APP_NAME,
        root_agent=triage_coordinator,
        context_cache_config=ContextCacheConfig(
            min_tokens=1024,
            ttl_seconds=600,
            cache_intervals=10,
        ),
    )
    runner = Runner(app=triage_app, session_service=session_service)
  else:
    runner = Runner(
        agent=triage_coordinator,
        app_name=APP_NAME,
        session_service=session_service,
    )

  incoming_webhooks = [
      {"event_type": "invoice.hold.created", "ticket_id": "INV-1001"},
      {"event_type": "invoice.hold.created", "ticket_id": "INV-1002"},
      {"event_type": "invoice.hold.created", "ticket_id": "INV-1003"},
      {"event_type": "invoice.hold.created", "ticket_id": "INV-1004"},
  ]

  outcomes = []
  for wh in incoming_webhooks:
    res = await process_webhook_event(runner, session_service, wh)
    outcomes.append(res)

  # Persist structured compliance & governance audit trail to disk
  AUDIT_FILE.write_text(
      json.dumps(
          {"outcomes": outcomes, "execution_audit_log": EXECUTION_AUDIT_LOG},
          indent=2,
      ),
      encoding="utf-8",
  )

  total_tickets = len(outcomes)
  deterministic_count = sum(
      1 for o in outcomes if o["path"] == "deterministic"
  )
  agentic_count = sum(
      1 for o in outcomes if o["path"] == "google-adk-multi-agent"
  )
  autonomous_resolved = sum(
      1 for o in outcomes if o["final_status"] != "ESCALATE_VP_FINANCE"
  )

  manual_minutes_baseline = total_tickets * 25
  automated_seconds = sum(o["latency_ms"] for o in outcomes) / 1000.0
  hours_returned = round((autonomous_resolved * 25) / 60.0, 2)
  deflection_pct = round((autonomous_resolved / total_tickets) * 100, 1)

  print("=" * 74)
  print("STAKEHOLDER BUSINESS IMPACT & GOVERNANCE SCORECARD")
  print("=" * 74)
  print(f"  Total Webhook Events Processed : {total_tickets}")
  print(
      f"  Deterministic Rule Resolutions : {deterministic_count} (<5ms, $0.00"
      " LLM spend)"
  )
  print(
      f"  Google ADK Multi-Agent Runs    : {agentic_count} (Policy +"
      " Execution sub-agents)"
  )
  print(
      f"  Autonomous Deflection Rate     : {deflection_pct}%"
      f" ({autonomous_resolved}/{total_tickets} cleared without human ops)"
  )
  print(
      f"  Human-in-the-Loop Escalations  : {total_tickets - autonomous_resolved}"
      " (>$25k policy guardrail)"
  )
  print(
      f"  Cycle-Time Comparison          : {manual_minutes_baseline} mins"
      f" manual baseline -> {automated_seconds:.2f}s automated"
  )
  print(
      f"  Ops Capacity Returned          : {hours_returned} hours saved in"
      " this batch"
  )
  print(f"  Audit Trail Saved              : {AUDIT_FILE.resolve()}")


if __name__ == "__main__":
  asyncio.run(main())
