import json
import os
import subprocess
import sys
from dotenv import load_dotenv
import httpx

load_dotenv()

API_KEY = os.environ.get("GEMINI_API_KEY")
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
MODEL = "gemini-3.5-flash-lite"


class RawMCPClient:

  def __init__(self, server_script: str):
    self.proc = subprocess.Popen(
        [sys.executable, server_script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    self._id = 0

  def send_request(self, method: str, params: dict | None = None) -> dict:
    self._id += 1
    payload = {"jsonrpc": "2.0", "id": self._id, "method": method}
    if params is not None:
      payload["params"] = params
    self.proc.stdin.write(json.dumps(payload) + "\n")
    self.proc.stdin.flush()
    line = self.proc.stdout.readline()
    return json.loads(line)

  def send_notification(self, method: str):
    payload = {"jsonrpc": "2.0", "method": method}
    self.proc.stdin.write(json.dumps(payload) + "\n")
    self.proc.stdin.flush()

  def close(self):
    self.proc.terminate()


def run_agent():
  mcp = RawMCPClient("mcp_server.py")

  # 1. MCP Handshake & Tool Discovery
  init_res = mcp.send_request("initialize")
  mcp.send_notification("notifications/initialized")
  tools_res = mcp.send_request("tools/list")
  mcp_tools = tools_res["result"]["tools"]

  print("=" * 72)
  print(
      f"MCP CONNECTED: {init_res['result']['serverInfo']['name']}"
      f" v{init_res['result']['serverInfo']['version']}"
  )
  print(f"DISCOVERED TOOLS: {[t['name'] for t in mcp_tools]}")
  print("=" * 72)

  # 2. Prove Read-Only SQL Security Boundary First
  print("\n[SECURITY TEST] Attempting destructive SQL injection via MCP...")
  attack_res = mcp.send_request(
      "tools/call",
      {
          "name": "run_readonly_sql",
          "arguments": {"sql": "DROP TABLE integration_incidents;"},
      },
  )
  attack_payload = json.loads(attack_res["result"]["content"][0]["text"])
  print(f"  Server Response: {attack_payload}\n")

  # Convert MCP tool schemas into OpenAI-compatible function definitions
  openai_tools = [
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

  messages = [
      {
          "role": "system",
          "content": (
              "You are a Senior Enterprise Integration Triage Agent. Inspect"
              " the database schema, query open P1/P2 B2B integration"
              " incidents and degraded ERP connectors, calculate total blocked"
              " spend exposure, and generate an executive HTML RCA report using"
              " `generate_executive_rca_report` before giving your final"
              " summary."
          ),
      },
      {
          "role": "user",
          "content": (
              "Investigate all OPEN P1 and P2 B2B integration incidents,"
              " cross-reference degraded ERP connectors, and generate the"
              " executive RCA report."
          ),
      },
  ]

  # 3. Autonomous Multi-Step Agent Loop
  for step in range(1, 7):
    resp = httpx.post(
        LLM_URL,
        headers={
            "Authorization": f"Bearer {API_KEY}",
            "Content-Type": "application/json",
        },
        json={
            "model": MODEL,
            "temperature": 0.0,
            "messages": messages,
            "tools": openai_tools,
        },
        timeout=30.0,
    )
    resp.raise_for_status()
    msg = resp.json()["choices"][0]["message"]
    messages.append(msg)

    tool_calls = msg.get("tool_calls")
    if not tool_calls:
      print("=" * 72)
      print("FINAL TRIAGE BRIEFING")
      print("=" * 72)
      print(msg["content"])
      break

    for tc in tool_calls:
      fn_name = tc["function"]["name"]
      fn_args = json.loads(tc["function"]["arguments"])
      print(f"[Step {step}] Agent calling MCP tool -> {fn_name}({fn_args})")

      rpc_out = mcp.send_request(
          "tools/call", {"name": fn_name, "arguments": fn_args}
      )
      tool_text = rpc_out["result"]["content"][0]["text"]
      messages.append({
          "role": "tool",
          "tool_call_id": tc["id"],
          "content": tool_text,
      })

  mcp.close()


if __name__ == "__main__":
  run_agent()
