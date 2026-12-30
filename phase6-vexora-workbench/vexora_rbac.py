ROLE_POLICIES = {
    "AP_SPECIALIST": {"allowed_cost_centers": ["*"], "max_approval_usd": 5000.0, "can_approve_hitl": False, "can_view_audit_pii": False},
    "DEPT_LEAD_CLOUD": {"allowed_cost_centers": ["Cloud Infrastructure", "AI & Data Platform"], "max_approval_usd": 25000.0, "can_approve_hitl": True, "can_view_audit_pii": False},
    "DEPT_LEAD_SECURITY": {"allowed_cost_centers": ["Enterprise Security"], "max_approval_usd": 25000.0, "can_approve_hitl": True, "can_view_audit_pii": False},
    "VP_FINANCE": {"allowed_cost_centers": ["*"], "max_approval_usd": 10000000.0, "can_approve_hitl": True, "can_view_audit_pii": True},
}

def resolve_identity(caller_role: str = "VP_FINANCE", caller_id: str = "usr_exec_01") -> dict:
    role = (caller_role or "").strip().upper()
    policy = ROLE_POLICIES.get(role)
    if not policy:
        return {"authenticated": False, "caller_id": caller_id, "caller_role": role, "reason": f"UNKNOWN_ROLE: {role}"}
    return {"authenticated": True, "caller_id": caller_id, "caller_role": role, **policy}

def authorize_record_access(caller_role: str, cost_center: str, amount: float = 0.0, action: str = "READ") -> dict:
    ident = resolve_identity(caller_role)
    if not ident.get("authenticated"):
        return {"allowed": False, "reason": ident["reason"]}
    allowed_cc = [c.lower() for c in ident["allowed_cost_centers"]]
    cc_norm = (cost_center or "").strip().lower()
    if "*" not in allowed_cc and cc_norm not in allowed_cc:
        return {"allowed": False, "reason": f"RBAC_DENIED: {ident["caller_role"]} cannot {action} cost center {cost_center}"}
    if action.upper() == "APPROVE":
        if not ident["can_approve_hitl"]:
            return {"allowed": False, "reason": f"RBAC_DENIED: {ident["caller_role"]} lacks HITL approval permission"}
        if float(amount) > float(ident["max_approval_usd"]):
            return {"allowed": False, "reason": f"AUTHORITY_CEILING_EXCEEDED: ${float(amount):,.2f} exceeds ${ident["max_approval_usd"]:,.2f} limit"}
    return {"allowed": True, "reason": "AUTHORIZED", "caller_role": ident["caller_role"]}

def filter_records_by_role(records: list, caller_role: str) -> list:
    ident = resolve_identity(caller_role)
    if not ident.get("authenticated"):
        return []
    allowed_cc = [c.lower() for c in ident["allowed_cost_centers"]]
    if "*" in allowed_cc:
        return list(records)
    out = []
    for r in records:
        cc = str(r.get("cost_center") or r.get("department") or r.get("dept") or "").strip().lower()
        if cc in allowed_cc:
            out.append(r)
    return out
