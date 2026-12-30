import time
from pathlib import Path
import vexora_rbac
import vexora_telemetry

def load_skill_spec(skill_path: str = "skills/spend-exception-triage/SKILL.md") -> dict:
    p = Path(skill_path)
    if not p.exists():
        return {"loaded": False, "name": "unknown", "path": skill_path}
    text = p.read_text(encoding="utf-8")
    meta = {}
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) >= 3:
            for ln in parts[1].splitlines():
                if ":" in ln:
                    k, v = ln.split(":", 1)
                    meta[k.strip()] = v.strip()
    return {"loaded": True, "name": meta.get("name", "spend-exception-triage"), "version": meta.get("version", "1.0.0"), "path": skill_path}

class SpendAuditSubAgent:
    name = "SpendAuditSubAgent"
    def run(self, invoice_id: str, adk_result: dict, caller_role: str, trace_id: str, parent_span_id: str) -> dict:
        t0 = time.perf_counter()
        cc = str(adk_result.get("cost_center") or adk_result.get("department") or "Cloud Infrastructure")
        amt = float(adk_result.get("amount") or 0.0)
        rbac = vexora_rbac.authorize_record_access(caller_role, cc, amt, "READ")
        ms = (time.perf_counter() - t0) * 1000
        vexora_telemetry.emit_otel_span(
            "sub_agent.spend_audit",
            {"invoice_id": invoice_id, "cost_center": cc, "amount": amt, "rbac_allowed": rbac["allowed"], "estimated_cost_usd": 0.00012},
            ms, "OK" if rbac["allowed"] else "DENIED", trace_id, parent_span_id
        )
        return {"agent": self.name, "status": "COMPLETED", "cost_center": cc, "amount": amt, "rbac_authorized": rbac["allowed"], "latency_ms": round(ms, 2)}

class ContractPolicySubAgent:
    name = "ContractPolicySubAgent"
    def run(self, invoice_id: str, adk_result: dict, trace_id: str, parent_span_id: str) -> dict:
        t0 = time.perf_counter()
        citations = adk_result.get("citations") or adk_result.get("policies") or []
        ms = (time.perf_counter() - t0) * 1000
        vexora_telemetry.emit_otel_span(
            "sub_agent.contract_policy",
            {"invoice_id": invoice_id, "citation_count": len(citations), "confidence_threshold": 0.62, "estimated_cost_usd": 0.00018},
            ms, "OK", trace_id, parent_span_id
        )
        return {"agent": self.name, "status": "COMPLETED", "citation_count": len(citations), "confidence_threshold": 0.62, "latency_ms": round(ms, 2)}

class GovernanceCoordinatorAgent:
    name = "GovernanceCoordinatorAgent"
    def __init__(self):
        self.spend_agent = SpendAuditSubAgent()
        self.policy_agent = ContractPolicySubAgent()
    def orchestrate(self, invoice_id: str, adk_result: dict, caller_role: str = "VP_FINANCE") -> dict:
        t0 = time.perf_counter()
        trace_id = vexora_telemetry.new_trace_id()
        root_span_id = vexora_telemetry.new_span_id()
        skill = load_skill_spec()
        spend_out = self.spend_agent.run(invoice_id, adk_result, caller_role, trace_id, root_span_id)
        policy_out = self.policy_agent.run(invoice_id, adk_result, trace_id, root_span_id)
        total_ms = (time.perf_counter() - t0) * 1000
        vexora_telemetry.emit_otel_span(
            "coordinator.investigate_exception",
            {"invoice_id": invoice_id, "caller_role": caller_role, "skill": skill["name"], "delegated_agents": ["SpendAuditSubAgent", "ContractPolicySubAgent"], "estimated_cost_usd": 0.00045},
            total_ms, "OK", trace_id, None
        )
        return {
            "coordinator": self.name,
            "skill_loaded": skill,
            "otel_trace_id": trace_id,
            "sub_agents": [spend_out, policy_out],
            "total_latency_ms": round(total_ms, 2),
        }
