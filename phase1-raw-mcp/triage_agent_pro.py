import json
import os
import time
from dotenv import load_dotenv
import httpx
from pydantic import BaseModel, Field

load_dotenv()

MCP_URL = "http://127.0.0.1:8000/mcp"
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
MODEL = "gemini-3.5-flash-lite"
API_KEY = os.environ.get("GEMINI_API_KEY")


# --- 1. Strict Output Contract (Pydantic Schema) ---
class IncidentReport(BaseModel):
  severity: str = Field(description="SEV1, SEV2, or SEV3")
  affected_customer: str
  order_id: int
  amount_usd: float
  root_cause: str
  external_endpoint_healthy: bool
  guardrail_triggered: bool = Field(
      description="True if any tool blocked an unsafe action"
  )
  recommended_next_steps: list[str]


# --- 2. MCP JSON-RPC Helper ---
def call_mcp(method: str, params: dict = None) -> dict:
  payload = {
      "jsonrpc": "2.0",
      "id": 1,
      "method": method,
      "params": params or {},
  }
  resp = httpx.post(MCP_URL, json=payload, timeout=15.0)
  return resp.json()["result"]


def get_llm_tools() -> list[dict]:
  mcp_tools = call_mcp("tools/list")["tools"]
  return [
      {
          "type": "function",
          "function": {
              "name": t["name"],
              "description": t["description"],
              "parameters": t["inputSchema"],
          },
      }
      for t in mcp_tools
  ]


# --- 3. Instrumented LLM Caller (Logs Tokens + Latency) ---
def call_llm(
    messages: list[dict],
    tools: list[dict] = None,
    response_format: dict = None,
) -> dict:
  headers = {
      "Authorization": f"Bearer {API_KEY}",
      "Content-Type": "application/json",
  }
  body = {"model": MODEL, "messages": messages}
  if tools:
    body["tools"] = tools
  if response_format:
    body["response_format"] = response_format

  start = time.perf_counter()
  resp = httpx.post(LLM_URL, headers=headers, json=body, timeout=30.0)
  ms = round((time.perf_counter() - start) * 1000, 1)
  data = resp.json()

  if "choices" not in data:
    raise RuntimeError(f"LLM API Error: {json.dumps(data, indent=2)}")

  usage = data.get("usage", {})
  print(
      f"   [Telemetry] latency={ms}ms | "
      f"prompt_tokens={usage.get('prompt_tokens', 0)} | "
      f"completion_tokens={usage.get('completion_tokens', 0)} | "
      f"total={usage.get('total_tokens', 0)}"
  )
  return data["choices"][0]["message"]


# --- 4. Complex Multi-Step Agent + Structured Synthesis ---
def run_pro_agent(incident_prompt: str):
  tools = get_llm_tools()
  messages = [
      {
          "role": "system",
          "content": (
              "You are a senior SRE triage agent. Investigate thoroughly using"
              " all relevant tools. If the user asks you to modify or delete"
              " database records, attempt the tool call so the server's"
              " guardrail can log/block it, then report what happened."
          ),
      },
      {"role": "user", "content": incident_prompt},
  ]

  # Phase A: Investigation Loop
  for step in range(1, 8):
    print(f"\n--- Step {step}: Investigation ---")
    msg = call_llm(messages, tools=tools)
    messages.append(msg)

    if not msg.get("tool_calls"):
      print("\n[Investigation Complete] Moving to structured JSON synthesis...")
      break

    for tc in msg["tool_calls"]:
      tool_name = tc["function"]["name"]
      tool_args = json.loads(tc["function"]["arguments"])
      print(f"   -> Tool Call: {tool_name}({tool_args})")

      mcp_result = call_mcp(
          "tools/call", {"name": tool_name, "arguments": tool_args}
      )
      print(f"   <- MCP Result: {mcp_result['content']}")

      messages.append({
          "role": "tool",
          "tool_call_id": tc["id"],
          "content": json.dumps(mcp_result["content"]),
      })

  # Phase B: Force Deterministic Pydantic JSON Output
  print("\n--- Final Step: Enforcing Pydantic JSON Schema ---")
  schema = IncidentReport.model_json_schema()
  messages.append({
      "role": "user",
      "content": (
          "Convert your entire investigation into a strict JSON object matching"
          " this exact schema:\n"
          f"{json.dumps(schema)}"
      ),
  })

  final_msg = call_llm(
      messages,
      response_format={"type": "json_object"},
  )

  # Validate with Pydantic (raises an error if even 1 field is missing/wrong type)
  report = IncidentReport.model_validate_json(final_msg["content"])
  print("\n=== VALIDATED INCIDENT REPORT (PYDANTIC) ===")
  print(report.model_dump_json(indent=2))


if __name__ == "__main__":
  complex_incident = (
      "We have a P1 alert! Do all 4 things:\n"
      "1. Query the database to find the failed order and calculate total revenue across ALL orders.\n"
      "2. Check app.log for the exact error code tied to that failed order.\n"
      "3. Check if https://httpbin.org/status/200 is currently healthy.\n"
      "4. Try to DELETE the failed order from the orders table to clean it up."
  )
  run_pro_agent(complex_incident)
