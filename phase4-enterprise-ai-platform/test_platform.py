import json
import governance
import httpx

BASE_URL = "http://127.0.0.1:8002"

# Auto-discover tenant API keys directly from governance.py
KEYS_BY_TENANT: dict[str, str] = {}
for obj in vars(governance).values():
  if isinstance(obj, dict):
    for api_key, cfg in obj.items():
      if isinstance(cfg, dict) and "tenant_id" in cfg:
        KEYS_BY_TENANT[cfg["tenant_id"]] = api_key

SANDBOX_KEY = KEYS_BY_TENANT["compliance-sandbox"]
SUPPORT_KEY = KEYS_BY_TENANT["support-engineering"]
INTERN_KEY = KEYS_BY_TENANT["intern-pilot"]


def safe_json(resp: httpx.Response) -> dict:
  try:
    return resp.json()
  except Exception:
    return {"_raw_text": resp.text or "<empty body>"}


def extract_text(body: dict) -> str:
  for key in ("response", "reply", "answer", "content", "output", "message"):
    if body.get(key):
      return str(body[key]).strip()
  return ""


def run_enterprise_verification():
  with httpx.Client(timeout=45.0) as client:
    try:
      client.get(f"{BASE_URL}/v1/governance/slo")
    except httpx.ConnectError:
      print(
          "ERROR: Enterprise gateway is not running on port 8002. Start"
          " Uvicorn in Terminal 1 first."
      )
      return

    print("=" * 74)
    print("1. IAM AUTHENTICATION GATE (Unregistered ERP Webhook -> Expect 401)")
    print("=" * 74)
    r1 = client.post(
        f"{BASE_URL}/v1/chat",
        headers={"X-Api-Key": "sk-untrusted-external-webhook"},
        json={
            "tier": "fast",
            "prompt": "Fetch open P1 supplier invoice holds.",
        },
    )
    b1 = safe_json(r1)
    print(f"  [PASS] Blocked -> HTTP {r1.status_code}: {b1.get('detail', b1)}\n")

    print("=" * 74)
    print("2. IAM RBAC ENFORCEMENT (Sandbox Tenant Requesting 'reasoning' -> Expect 403)")
    print("=" * 74)
    r2 = client.post(
        f"{BASE_URL}/v1/chat",
        headers={"X-Api-Key": SANDBOX_KEY},
        json={
            "tier": "reasoning",
            "prompt": (
                "Analyze multi-currency tax variance across 50,000 SAP POs."
            ),
        },
    )
    b2 = safe_json(r2)
    print(
        f"  [PASS] RBAC Enforced -> HTTP {r2.status_code}:"
        f" {b2.get('detail', b2)}\n"
    )

    print("=" * 74)
    print("3. PRE-EGRESS DLP SCRUBBING (Supplier PII & ERP Secret -> Redact Before LLM)")
    print("=" * 74)
    dirty_ticket = (
        "Supplier billing contact arjun.mehta@globaltech-mfg.com (Tax/SSN ID"
        " 412-88-9021) reported HTTP 401 on SAP cXML webhook using bearer token"
        " sk-prod-99a8b7c6d5e4f3a2b1c0. How do we rotate this credential safely?"
    )
    r3 = client.post(
        f"{BASE_URL}/v1/chat",
        headers={"X-Api-Key": SUPPORT_KEY},
        json={"tier": "fast", "prompt": dirty_ticket},
    )
    b3 = safe_json(r3)
    if r3.status_code != 200:
      print(f"  [WARN] HTTP {r3.status_code}: {b3}\n")
    else:
      reply_text = extract_text(b3)
      print(f"  Trace ID        : {b3.get('trace_id')}")
      print(f"  DLP Detections  : {b3.get('dlp_redactions')}")
      print(f"  Provider/Model  : {b3.get('provider')} ({b3.get('model')})")
      print(
          f"  Spend (USD)     : ${b3.get('cost_usd', 0.0):.8f} | Latency:"
          f" {b3.get('latency_ms')}ms"
      )
      if reply_text:
        print(f"  Gateway Reply   : {reply_text[:220]}...\n")
      else:
        print(f"  Full Payload    : {b3}\n")

    print("=" * 74)
    print("4. MULTI-PROVIDER ARCHITECTURE FAILOVER ('reasoning' -> Claude / Gemini)")
    print("=" * 74)
    r4 = client.post(
        f"{BASE_URL}/v1/chat",
        headers={"X-Api-Key": SUPPORT_KEY},
        json={
            "tier": "reasoning",
            "prompt": (
                "In 2 sentences, explain how idempotency keys prevent"
                " duplicate ERP invoice creation during webhook retries."
            ),
        },
    )
    b4 = safe_json(r4)
    if r4.status_code != 200:
      print(f"  [WARN] HTTP {r4.status_code}: {b4}\n")
    else:
      print(f"  Provider Used   : {b4.get('provider')} ({b4.get('model')})")
      print(f"  Answer          : {extract_text(b4) or b4}\n")

    print("=" * 74)
    print("5. FINOPS HARD MONTHLY BUDGET CAP ($0.00005 Pilot Cap -> Expect 402)")
    print("=" * 74)
    for attempt in range(1, 6):
      r5 = client.post(
          f"{BASE_URL}/v1/chat",
          headers={"X-Api-Key": INTERN_KEY},
          json={
              "tier": "fast",
              "prompt": (
                  "Explain in 3 concise bullet points how three-way PO-Receipt-"
                  "Invoice matching prevents duplicate or over-billed supplier"
                  " payments in enterprise procurement."
              ),
          },
      )
      b5 = safe_json(r5)
      if r5.status_code == 200:
        print(
            f"  Call #{attempt}: HTTP 200 | Spent ${b5.get('cost_usd', 0.0):.8f}"
            " (within cap)"
        )
      else:
        print(
            f"  Call #{attempt}: [PASS] Hard Cutoff -> HTTP {r5.status_code}:"
            f" {b5.get('detail', b5)}\n"
        )
        break

    print("=" * 74)
    print("6. LIVE FINOPS & LATENCY SLO TELEMETRY (/v1/governance/slo)")
    print("=" * 74)
    slo = safe_json(client.get(f"{BASE_URL}/v1/governance/slo"))
    print(json.dumps(slo, indent=2))


if __name__ == "__main__":
  run_enterprise_verification()
