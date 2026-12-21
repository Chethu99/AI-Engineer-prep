import json
from platform_sdk import EnterpriseAIClient, PlatformClientError


def run_governance_tests():
  print("=" * 72)
  print("1. IAM AUTHENTICATION TEST (Invalid API Key -> Expect 401)")
  print("=" * 72)
  bad_client = EnterpriseAIClient(api_key="cp-key-invalid")
  try:
    bad_client.chat("Hello?")
  except PlatformClientError as e:
    print(f"  [PASS] Blocked as expected -> {e}\n")

  print("=" * 72)
  print("2. IAM RBAC TEST (Restricted Team requesting 'reasoning' -> Expect 403)")
  print("=" * 72)
  restricted_client = EnterpriseAIClient(api_key="cp-key-restricted")
  try:
    restricted_client.chat("Analyze Q4 procurement anomalies", tier="reasoning")
  except PlatformClientError as e:
    print(f"  [PASS] RBAC Policy Enforced -> {e}\n")

  print("=" * 72)
  print("3. DLP PII & SECRET SCRUBBING TEST (Expect Redaction Before LLM)")
  print("=" * 72)
  support_client = EnterpriseAIClient(api_key="cp-key-support")
  sensitive_prompt = (
      "Customer priya.nair@enterprise-client.com (SSN 123-45-6789) reported an"
      " auth failure using key sk-prod9876543210abcdef12. How do we rotate it?"
  )
  res = support_client.chat(sensitive_prompt, tier="fast")
  print(f"  Trace ID        : {res['trace_id']}")
  print(f"  DLP Detections  : {res['dlp_redactions']}")
  print(f"  Sanitized Prompt: {res['sanitized_prompt_sent']}")
  print(f"  Cost (USD)      : ${res['cost_usd']:.8f} | Latency: {res['latency_ms']}ms\n")

  print("=" * 72)
  print("4. MULTI-PROVIDER ROUTING ('reasoning' tier -> Claude / Gemini Failover)")
  print("=" * 72)
  res_reasoning = support_client.chat(
      "Give a 2-sentence explanation of why circuit breakers protect API gateways.",
      tier="reasoning",
  )
  print(
      f"  Provider Used   : {res_reasoning['provider']}"
      f" ({res_reasoning['model']})"
  )
  print(f"  Answer          : {res_reasoning['answer'].strip()}\n")

  print("=" * 72)
  print("5. FINOPS HARD BUDGET CAP TEST (Tiny $0.00005 Budget -> Expect 402)")
  print("=" * 72)
  pilot_client = EnterpriseAIClient(api_key="cp-key-tiny-budget")
  for attempt in range(1, 5):
    try:
      r = pilot_client.chat(
          "Explain zero-trust networking in 3 bullet points.", tier="fast"
      )
      print(
          f"  Call #{attempt}: HTTP 200 | Spent ${r['cost_usd']:.8f} (within cap)"
      )
    except PlatformClientError as e:
      print(f"  Call #{attempt}: [PASS] Hard Cutoff Triggered -> {e}\n")
      break

  print("=" * 72)
  print("6. LIVE FINOPS & SLO GOVERNANCE REPORT (/v1/governance/slo)")
  print("=" * 72)
  slo = support_client.get_slo_report()
  print(json.dumps(slo, indent=2))


if __name__ == "__main__":
  run_governance_tests()
