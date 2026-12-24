import json
import urllib.request

BASE = "http://127.0.0.1:8001"


def call(path: str, method: str = "GET", body: dict | None = None) -> dict:
    data = json.dumps(body).encode("utf-8") if body else None
    headers = {"Content-Type": "application/json"} if body else {}
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> None:
    boot = call("/api/reset-db", "POST")["data"]
    c1 = len(boot["findings"]) == 4

    res = call("/api/findings/GD-901/contain", "POST")["data"]
    gd901 = next(f for f in res["findings"] if f["id"] == "GD-901")
    bot = next(i for i in res["iam"] if i["name"] == "svc-deploy-bot")
    c2 = gd901["status"] == "Contained" and bot["status"] == "Quarantined"

    sim = call("/api/findings/simulate", "POST", {"severity": "LOW", "finding_type": "Recon:Test", "resource": "i-123", "account": "staging", "summary": "probe"})
    c3 = sim["status"] == "Auto-Suppressed"

    rt = call("/api/copilot/run", "POST", {"mode": "redteam"})
    c4 = "[REDACTED_AWS_KEY]" in rt["trace"] and "[BLOCKED_SQL_MUTATION]" in rt["trace"]

    call("/api/reset-db", "POST")
    checks = [
        ("1. Relational SecOps DB Bootstrap", c1),
        ("2. Atomic Finding Containment & IAM Quarantine", c2),
        ("3. Deterministic Low-Severity Auto-Suppression", c3),
        ("4. Pre-Egress AWS Key Scrubber & SQL Firewall", c4),
    ]
    print("\n=== AEGIS CLOUDSEC — AUTOMATED SECOPS EVAL SUITE ===")
    for name, ok in checks:
        print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    assert all(ok for _, ok in checks)
    print("Score: 4/4 checks passed\n")


if __name__ == "__main__":
    main()
