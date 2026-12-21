import asyncio
import math
import time
import httpx

BASE_URL = "http://127.0.0.1:8001"

COLD_QUESTIONS = [
    "What causes PG_DEADLOCK_40P01 and how do we mitigate it?",
    "Why are enterprise users stuck in an infinite Okta login loop?",
    "What is the default REST API rate limit for Enterprise?",
    (
        "Webhooks are returning 401 Unauthorized and tripping the circuit"
        " breaker. Why?"
    ),
]

PARAPHRASED_QUESTIONS = [
    "How do you fix Postgres deadlock error 40P01?",
    "Enterprise customers keep looping infinitely on Okta SSO login—why?",
    "How many REST API requests per minute are allowed on the Enterprise plan?",
    "Why do webhooks fail with 401 Unauthorized and open the circuit breaker?",
]


def percentile(values: list[float], pct: float) -> float:
  if not values:
    return 0.0
  ordered = sorted(values)
  idx = min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1)
  return round(ordered[idx], 2)


async def send_ask(
    client: httpx.AsyncClient,
    question: str,
    client_id: str,
    use_cache: bool = True,
) -> dict:
  t0 = time.perf_counter()
  resp = await client.post(
      f"{BASE_URL}/ask",
      headers={"X-Client-Id": client_id},
      json={"question": question, "use_cache": use_cache},
      timeout=45.0,
  )
  wall_ms = round((time.perf_counter() - t0) * 1000, 2)
  body = resp.json()
  return {
      "status": resp.status_code,
      "wall_ms": wall_ms,
      "cache_tier": body.get("cache_tier", "n/a"),
      "tokens_used": body.get("tokens_used", 0),
      "retry_after": resp.headers.get("Retry-After"),
  }


async def run_wave(
    client: httpx.AsyncClient,
    title: str,
    questions: list[str],
    client_id: str,
) -> list[dict]:
  print("=" * 72)
  print(title)
  print("=" * 72)
  t0 = time.perf_counter()
  tasks = [send_ask(client, q, client_id=client_id) for q in questions]
  results = await asyncio.gather(*tasks)
  total_ms = round((time.perf_counter() - t0) * 1000, 1)

  latencies = [r["wall_ms"] for r in results if r["status"] == 200]
  ok_count = sum(1 for r in results if r["status"] == 200)
  limited_count = sum(1 for r in results if r["status"] == 429)

  for i, r in enumerate(results, 1):
    if r["status"] == 200:
      print(
          f"  Req #{i:02d} | HTTP 200 | {r['wall_ms']:>7.2f} ms | tier="
          f"{r['cache_tier']:<22} | tokens={r['tokens_used']}"
      )
    else:
      print(
          f"  Req #{i:02d} | HTTP {r['status']} | {r['wall_ms']:>7.2f} ms |"
          f" RATE LIMITED (Retry-After: {r['retry_after']}s)"
      )

  print(
      f"\n  Wave Wall Time: {total_ms}ms | Success: {ok_count}/{len(results)} |"
      f" 429 Blocked: {limited_count}"
  )
  if latencies:
    print(
        f"  Latency Percentiles -> p50: {percentile(latencies, 50)}ms | p95:"
        f" {percentile(latencies, 95)}ms | p99: {percentile(latencies, 99)}ms\n"
    )
  else:
    print()
  return results


async def main():
  async with httpx.AsyncClient() as client:
    try:
      await client.get(f"{BASE_URL}/metrics", timeout=5.0)
    except httpx.ConnectError:
      print(
          "ERROR: Gateway is not running on http://127.0.0.1:8001. Start"
          " Uvicorn in Terminal 1 first."
      )
      return

    # Wave 1: Cold Start (4 concurrent unique queries -> Cache Misses)
    await run_wave(
        client,
        "WAVE 1: COLD START (4 Concurrent Unique Queries -> Cache Misses)",
        COLD_QUESTIONS,
        client_id="client-wave-1",
    )

    # Wave 2: Exact Repeat (4 concurrent identical queries -> SHA-256 Cache Hits)
    await run_wave(
        client,
        "WAVE 2: EXACT REPEAT (4 Concurrent Identical Queries -> SHA-256 Hits)",
        COLD_QUESTIONS,
        client_id="client-wave-2",
    )

    # Wave 3: Paraphrased Queries (4 concurrent reworded queries -> Semantic Cache Hits)
    await run_wave(
        client,
        (
            "WAVE 3: PARAPHRASED QUERIES (4 Reworded Queries -> Semantic"
            " Vector Hits)"
        ),
        PARAPHRASED_QUESTIONS,
        client_id="client-wave-3",
    )

    # Wave 4: Burst Traffic (20 concurrent requests from 1 client -> Triggers 429 Rate Limiter)
    burst_batch = [COLD_QUESTIONS[0]] * 20
    await run_wave(
        client,
        (
            "WAVE 4: BURST TRAFFIC CHAOS TEST (20 Simultaneous Requests from 1"
            " Client)"
        ),
        burst_batch,
        client_id="burst-client",
    )

    # Fetch Final Gateway Telemetry
    metrics = (await client.get(f"{BASE_URL}/metrics")).json()
    print("=" * 72)
    print("FINAL GATEWAY TELEMETRY (/metrics)")
    print("=" * 72)
    for k, v in metrics.items():
      print(f"  {k:<24}: {v}")


if __name__ == "__main__":
  asyncio.run(main())
