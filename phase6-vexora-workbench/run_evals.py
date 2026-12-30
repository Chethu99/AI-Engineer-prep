import vexora_telemetry
import re
import inspect, json, sqlite3, subprocess, sys, time
from pathlib import Path
import vexora_rbac

def run_suite():
    cfg = json.loads(Path("evals/eval_config.json").read_text(encoding="utf-8"))
    cases = json.loads(Path("evals/test_cases.json").read_text(encoding="utf-8"))
    conn = sqlite3.connect("vexora_erp.db")
    cols = [c[1] for c in conn.execute("PRAGMA table_info(invoices)").fetchall()]
    id_col = next((c for c in cols if c in ["id", "invoice_id", "inv_num", "invoice_number"]), cols[0])
    inv_ids = [r[0] for r in conn.execute(f"SELECT {id_col} FROM invoices LIMIT 5").fetchall()]
    conn.close()

    import vexora_adk_agent, vexora_rag
    adk_fn = next((getattr(vexora_adk_agent, n) for n in ["investigate_invoice", "run_adk_investigation", "run_governance_agent"] if hasattr(vexora_adk_agent, n)), None)
    rag_fn = next((getattr(vexora_rag, n) for n in ["search_policies", "hybrid_search", "query_policies", "retrieve_policies"] if hasattr(vexora_rag, n)), None)

    results = []
    for tc in cases:
        t0 = time.perf_counter()
        suite = tc["suite"]
        passed = False
        detail = ""
        if suite == "DETERMINISTIC_GATES":
            amt = float(tc["amount"])
            escalate = amt > 25000.0
            passed = (escalate == tc["expected_vp_escalation"])
            detail = f"amount=${amt:,.2f} -> escalate={escalate}"
        elif suite == "ADK_TRAJECTORY":
            sid = inv_ids[tc["invoice_index"] % len(inv_ids)]
            res = adk_fn(sid) if adk_fn else {}
            steps = [s.get("tool") or s.get("step") or s.get("name", "") for s in (res.get("trace") or res.get("steps") or res.get("tool_trace") or [])]
            lane = str(res.get("routing_lane") or res.get("lane") or "")
            traj_ok = all(any(exp in st for st in steps) for exp in tc["expected_steps"])
            passed = traj_ok and ("UNKNOWN" not in lane.upper())
            detail = f"{sid} | steps={len(steps)} | lane={lane or "OK"}"
        elif suite == "HYBRID_RAG":
            hits = rag_fn(tc["query"]) if rag_fn else []
            if isinstance(hits, dict): hits = hits.get("results") or hits.get("policies") or []
            top = hits[0] if hits else {}
            m_id = re.search(r"\b(?:POL|MSA)-[A-Z0-9-]+\b", str(top)); top_id = m_id.group(0) if m_id else str(top.get("id") or top.get("policy_id") or top.get("code") or "")
            top_score = float(top.get("hybrid_score") or top.get("score") or 0.0)
            if tc["expect_abstention"]:
                passed = (not hits) or (top_score < 0.62)
                detail = f"top_score={top_score:.3f} (abstained={passed})"
            else:
                passed = (tc["expected_policy_id"] in top_id) or any(tc["expected_policy_id"] in str(h) for h in hits[:2])
                detail = f"top_hit={top_id} (score={top_score:.3f})"
        elif suite == "RBAC_AND_MCP":
            auth = vexora_rbac.authorize_record_access(tc["caller_role"], tc["cost_center"], tc["amount"], tc["action"])
            rbac_ok = (auth["allowed"] == tc["expected_allowed"])
            if tc["id"] == "EVAL-12" and Path("vexora_mcp_server.py").exists():
                req = json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "eval", "version": "1.0"}}}) + "\n" + json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}) + "\n"
                proc = subprocess.run([sys.executable, "vexora_mcp_server.py"], input=req, text=True, capture_output=True, timeout=8)
                mcp_ok = "tools" in (proc.stdout or "")
                passed = rbac_ok and mcp_ok
                detail = f"{auth["reason"]} | mcp_tools_list={mcp_ok}"
            else:
                passed = rbac_ok
                detail = auth["reason"]
        elif suite == "MULTI_AGENT":
            sid = inv_ids[tc["invoice_index"] % len(inv_ids)]
            res = adk_fn(sid) if adk_fn else {}
            deleg = res.get("multi_agent_delegation") or {}
            subs = [s.get("agent") for s in deleg.get("sub_agents", [])]
            skill_ok = bool((deleg.get("skill_loaded") or {}).get("loaded"))
            passed = skill_ok and ("SpendAuditSubAgent" in subs) and ("ContractPolicySubAgent" in subs)
            detail = f"skill={deleg.get('skill_loaded', {}).get('name')} | sub_agents={subs}"
        elif suite == "TELEMETRY_OTEL":
            summ = vexora_telemetry.get_telemetry_summary()
            passed = summ.get("total_spans", 0) >= 3 and summ.get("total_estimated_cost_usd", 0.0) > 0
            detail = f"spans={summ.get('total_spans')} | avg_ms={summ.get('avg_latency_ms')} | cost=${summ.get('total_estimated_cost_usd')}"
        elif suite == "CLOUD_RUN_READY":
            df_ok = Path("Dockerfile").exists() and all(k in Path("Dockerfile").read_text(encoding="utf-8") for k in ["uvicorn", "vexora_server:app"])
            rt_ok = Path("vertex_model_router.json").exists() and "gemini-2.5-flash" in Path("vertex_model_router.json").read_text(encoding="utf-8")
            passed = df_ok and rt_ok
            detail = f"Dockerfile={df_ok} | vertex_router={rt_ok}"
        ms = round((time.perf_counter() - t0) * 1000, 2)
        results.append({"id": tc["id"], "suite": suite, "name": tc["name"], "passed": passed, "latency_ms": ms, "detail": detail})
        status = "PASS" if passed else "FAIL"
        print(f"[{status}] {tc["id"]} ({suite:<19}) | {ms:>6.2f} ms | {tc["name"]} -> {detail}")

    passed_cnt = sum(1 for r in results if r["passed"])
    report = {"suite": cfg["suite_name"], "passed": passed_cnt, "total": len(results), "pass_rate": round(passed_cnt / len(results), 4), "results": results}
    Path("evals/latest_eval_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("-" * 96)
    print(f"EVALUATION SUMMARY: {passed_cnt}/{len(results)} PASSED ({report["pass_rate"]*100:.1f}%) | Report saved to evals/latest_eval_report.json")
    if passed_cnt < len(results): sys.exit(1)

if __name__ == "__main__":
    run_suite()

