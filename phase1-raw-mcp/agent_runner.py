import json
import os
from dotenv import load_dotenv
import httpx

load_dotenv()  # Loads GEMINI_API_KEY from your .env file

MCP_URL = "http://127.0.0.1:8000/mcp"
LLM_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
API_KEY = os.environ.get("GEMINI_API_KEY")


# 1. Talk to your MCP server (raw JSON-RPC 2.0)
def call_mcp(method: str, params: dict = None) -> dict:
  payload = {
      "jsonrpc": "2.0",
      "id": 1,
      "method": method,
      "params": params or {},
  }
  resp = httpx.post(MCP_URL, json=payload, timeout=15.0)
  return resp.json()["result"]


# 2. Fetch tools from your MCP server and format them for the LLM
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


# 3. The Agent Loop
def run_agent(question: str):
  if not API_KEY:
    print("ERROR: GEMINI_API_KEY not found in .env file!")
    return

  tools = get_llm_tools()
  print(
      f"Discovered {len(tools)} tools from MCP:"
      f" {[t['function']['name'] for t in tools]}"
  )

  # Conversation history lives HERE on your machine, not inside the LLM
  messages = [
      {
          "role": "system",
          "content": (
              "You are a backend triage assistant. Use tools to check real"
              " data."
          ),
      },
      {"role": "user", "content": question},
  ]

  headers = {
      "Authorization": f"Bearer {API_KEY}",
      "Content-Type": "application/json",
  }

  for step in range(1, 6):  # Max 5 loops so it can never run forever
    print(f"\n--- Step {step}: Asking LLM ---")
    resp = httpx.post(
        LLM_URL,
        headers=headers,
        json={
            "model": "gemini-3.5-flash-lite",
            "messages": messages,
            "tools": tools,
        },
        timeout=30.0,
    )
    data = resp.json()

    if "choices" not in data:
      print("LLM API Error:", json.dumps(data, indent=2))
      return

    msg = data["choices"][0]["message"]
    messages.append(msg)  # Save LLM's reply into history

    # Case A: LLM gave a final answer (no tool calls)
    if not msg.get("tool_calls"):
      print("\n=== FINAL ANSWER ===")
      print(msg["content"])
      return

    # Case B: LLM asked us to run one or more tools
    for tc in msg["tool_calls"]:
      tool_name = tc["function"]["name"]
      tool_args = json.loads(tc["function"]["arguments"])
      print(f"-> LLM requested tool: {tool_name}({tool_args})")

      # Execute via your MCP server
      mcp_result = call_mcp(
          "tools/call", {"name": tool_name, "arguments": tool_args}
      )
      print(f"<- MCP Server returned: {mcp_result['content']}")

      # Feed the tool result back into the conversation history
      messages.append({
          "role": "tool",
          "tool_call_id": tc["id"],
          "content": json.dumps(mcp_result["content"]),
      })


if __name__ == "__main__":
  run_agent("Which order failed, and what does app.log say about it?")
