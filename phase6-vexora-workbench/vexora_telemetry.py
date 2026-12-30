import json, time, uuid
from datetime import datetime, timezone
from pathlib import Path

TRACE_FILE = Path("telemetry/otel_traces.jsonl")

def new_trace_id() -> str:
    return uuid.uuid4().hex

def new_span_id() -> str:
    return uuid.uuid4().hex[:16]

def emit_otel_span(name: str, attributes: dict, duration_ms: float, status: str = "OK", trace_id: str | None = None, parent_span_id: str | None = None) -> dict:
    TRACE_FILE.parent.mkdir(parents=True, exist_ok=True)
    span = {
        "trace_id": trace_id or new_trace_id(),
        "span_id": new_span_id(),
        "parent_span_id": parent_span_id,
        "name": name,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "duration_ms": round(float(duration_ms), 2),
        "status": status,
        "resource": {"service.name": "vexora-spendos", "deployment.environment": "gcp-cloud-run"},
        "attributes": attributes or {},
    }
    with TRACE_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(span) + "\n")
    return span

def get_telemetry_summary() -> dict:
    if not TRACE_FILE.exists():
        return {"total_spans": 0, "avg_latency_ms": 0.0, "total_estimated_cost_usd": 0.0}
    lines = [json.loads(ln) for ln in TRACE_FILE.read_text(encoding="utf-8").splitlines() if ln.strip()]
    total = len(lines)
    avg_ms = round(sum(x.get("duration_ms", 0.0) for x in lines) / max(total, 1), 2)
    cost = round(sum(float(x.get("attributes", {}).get("estimated_cost_usd", 0.0)) for x in lines), 6)
    return {"total_spans": total, "avg_latency_ms": avg_ms, "total_estimated_cost_usd": cost}
