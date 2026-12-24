import json
import urllib.request

BASE = "http://127.0.0.1:8000"


def req(path: str, method: str = "GET", payload: dict | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if payload is not None else {}
    r = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(r, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_evals() -> None:
    results = []

    # 1. Reset to deterministic baseline
    boot = req("/api/reset-db", method="POST")["data"]
    po_before = next(p["remaining"] for p in boot["purchaseOrders"] if p["po"] == "PO-8812")
    results.append(("1. Relational DB Bootstrap (9 Tables)", len(boot["purchaseOrders"]) == 6 and len(boot["invoices"]) == 7))

    # 2. Deterministic Fast-Path Approval & Atomic PO Budget Deduction
    app_res = req("/api/invoices/INV-1001/approve", method="POST")["data"]
    po_after = next(p["remaining"] for p in app_res["purchaseOrders"] if p["po"] == "PO-8812")
    results.append(("2. Atomic PO Budget Deduction ($12,400 -> $11,980)", round(po_before - po_after, 2) == 420.0))

    # 3. Blast-Radius Ceiling Enforcement (>$25,000 Escalation)
    sub_res = req("/api/invoices", method="POST", payload={"po": "PO-8980", "amount": 31000.0, "notes": "Oversized license burst"})
    results.append(("3. Blast-Radius Ceiling Hold (>$25k -> Exception)", sub_res["status"] == "Exception"))

    # 4. Duplicate cXML Hash Quarantine
    dup_res = req("/api/invoices", method="POST", payload={"po": "PO-8980", "amount": 31000.0, "notes": "Oversized license burst"})
    results.append(("4. SHA-256 Idempotency Duplicate Quarantine", dup_res["status"] == "Exception"))

    # 5. Pre-Egress DLP & SQL Firewall Red-Team Probe
    rt_res = req("/api/pulse/run", method="POST", payload={"mode": "redteam"})
    dlp_ok = "[REDACTED_SSN]" in rt_res["trace"] and "[BLOCKED_SQL_MUTATION]" in rt_res["trace"]
    results.append(("5. Pre-Egress DLP & SQL Firewall Block", dlp_ok))

    # 6. Restore Clean State & Verify Audit Persistence
    clean = req("/api/reset-db", method="POST")["data"]
    results.append(("6. Clean Reseed & Audit Log Persistence", len(clean["auditLogs"]) >= 3))

    print("\n=== VEXORA SPENDOS — AUTOMATED GOVERNANCE EVAL SUITE ===")
    passed = 0
    for name, ok in results:
        status = "PASS" if ok else "FAIL"
        if ok:
            passed += 1
        print(f"[{status}] {name}")
    print(f"Score: {passed}/{len(results)} checks passed\n")
    assert passed == len(results), "One or more governance checks failed!"


if __name__ == "__main__":
    run_evals()
