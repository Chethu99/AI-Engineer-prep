import time

# Simulated Coupa Procurement & Supplier Operations Store
TICKETS_DB = {
    "INV-1001": {
        "ticket_id": "INV-1001",
        "vendor": "CloudScale Hosting Pvt Ltd",
        "category": "cloud-infrastructure",
        "amount_usd": 420.00,
        "hold_reason": "ROUTINE_PO_STAMP_PENDING",
        "po_matched": True,
        "duplicate_of": None,
        "notes": "Monthly recurring compute bill matching PO-8821.",
        "status": "ON_HOLD",
    },
    "INV-1002": {
        "ticket_id": "INV-1002",
        "vendor": "Apex Office Supplies",
        "category": "facilities",
        "amount_usd": 1850.00,
        "hold_reason": "DUPLICATE_INVOICE_EXACT",
        "po_matched": True,
        "duplicate_of": "INV-0988 (PAID)",
        "notes": "Vendor portal resubmitted identical invoice number.",
        "status": "ON_HOLD",
    },
    "INV-1003": {
        "ticket_id": "INV-1003",
        "vendor": "SwiftFreight Logistics",
        "category": "logistics-expedite",
        "amount_usd": 4200.00,
        "hold_reason": "TAX_CERT_EXPIRING_SOON",
        "po_matched": True,
        "duplicate_of": None,
        "notes": (
            "Urgent cold-chain shipment; vendor GST/tax renewal certificate"
            " uploaded in portal awaiting review, existing cert valid for 6"
            " more days."
        ),
        "status": "ON_HOLD",
    },
    "INV-1004": {
        "ticket_id": "INV-1004",
        "vendor": "Enterprise DataWarehouse Corp",
        "category": "enterprise-software",
        "amount_usd": 48000.00,
        "hold_reason": "UNBUDGETED_SEAT_OVERAGE",
        "po_matched": False,
        "duplicate_of": None,
        "notes": "Annual license renewal includes 120 unapproved add-on seats.",
        "status": "ON_HOLD",
    },
}

COMPLIANCE_POLICIES = {
    "logistics-expedite": {
        "rule_id": "POL-LOG-04",
        "summary": (
            "Invoices under $10,000 for PO-matched logistics shipments may be"
            " granted a 14-day conditional release if the existing tax"
            " certificate has not yet expired and renewal proof is uploaded."
        ),
        "autonomous_limit_usd": 10000.00,
    },
    "enterprise-software": {
        "rule_id": "POL-FIN-01",
        "summary": (
            "Any unbudgeted software spend or any single invoice exceeding"
            " $25,000 requires mandatory VP Finance human sign-off. Autonomous"
            " release is strictly prohibited."
        ),
        "autonomous_limit_usd": 25000.00,
    },
}

# Execution trace log so we can audit every deterministic & agentic action
EXECUTION_AUDIT_LOG: list[dict] = []


# --- 1. "Know When It Isn't an Agent" Deterministic Rule Gate ---
def try_deterministic_workflow(ticket_id: str) -> dict | None:
  """Resolves clear-cut deterministic cases in <1ms at $0.00 without calling an LLM."""
  ticket = TICKETS_DB.get(ticket_id)
  if not ticket:
    return None

  # Rule A: Exact duplicate invoice -> auto-reject deterministically
  if (
      ticket["hold_reason"] == "DUPLICATE_INVOICE_EXACT"
      and ticket["duplicate_of"]
  ):
    ticket["status"] = "AUTO_REJECTED_DUPLICATE"
    event = {
        "ticket_id": ticket_id,
        "handler": "deterministic-rule-engine",
        "action": "REJECT_DUPLICATE",
        "detail": (
            f"Matched existing paid invoice {ticket['duplicate_of']}; vendor"
            " notified via webhook."
        ),
    }
    EXECUTION_AUDIT_LOG.append(event)
    return event

  # Rule B: PO-matched routine hold under $500 -> auto-approve deterministically
  if (
      ticket["hold_reason"] == "ROUTINE_PO_STAMP_PENDING"
      and ticket["po_matched"]
      and ticket["amount_usd"] <= 500.00
  ):
    ticket["status"] = "AUTO_APPROVED_RULE"
    event = {
        "ticket_id": ticket_id,
        "handler": "deterministic-rule-engine",
        "action": "APPROVE_LOW_VALUE_PO",
        "detail": (
            f"Amount ${ticket['amount_usd']:.2f} <= $500 threshold with valid PO"
            " match."
        ),
    }
    EXECUTION_AUDIT_LOG.append(event)
    return event

  # Complex or policy-sensitive case -> escalate to Google ADK Multi-Agent System
  return None


# --- 2. Governed ADK Tools (Exposed to Specialist Sub-Agents) ---
def get_ticket_and_invoice(ticket_id: str) -> dict:
  """Fetches invoice and hold details from the enterprise procurement system."""
  ticket = TICKETS_DB.get(ticket_id.strip().upper())
  if not ticket:
    return {"error": f"Ticket {ticket_id} not found."}
  EXECUTION_AUDIT_LOG.append({
      "ticket_id": ticket["ticket_id"],
      "handler": "adk-tool:get_ticket_and_invoice",
      "action": "READ_RECORD",
      "detail": (
          f"Fetched ${ticket['amount_usd']} ({ticket['hold_reason']})"
      ),
  })
  return ticket


def check_compliance_policy(category: str) -> dict:
  """Retrieves corporate procurement compliance rules for a given spend category."""
  policy = COMPLIANCE_POLICIES.get(
      category.strip().lower(),
      {
          "rule_id": "POL-DEFAULT-99",
          "summary": (
              "Unknown category; escalate to human procurement operations."
          ),
          "autonomous_limit_usd": 0.0,
      },
  )
  EXECUTION_AUDIT_LOG.append({
      "ticket_id": "POLICY_LOOKUP",
      "handler": "adk-tool:check_compliance_policy",
      "action": "READ_POLICY",
      "detail": f"Checked {policy['rule_id']} for category '{category}'",
  })
  return policy


def execute_ticket_resolution(
    ticket_id: str, decision: str, justification: str
) -> dict:
  """Applies the final resolution to a ticket.

  Valid decisions: 'CONDITIONAL_RELEASE' or 'ESCALATE_VP_FINANCE'.
  Enforces a hard $25,000 autonomous approval ceiling.
  """
  tid = ticket_id.strip().upper()
  ticket = TICKETS_DB.get(tid)
  if not ticket:
    return {"error": f"Ticket {tid} not found."}

  clean_decision = decision.strip().upper()

  # Hard Server-Side Guardrail: Never allow autonomous release above $25,000
  if (
      clean_decision == "CONDITIONAL_RELEASE"
      and ticket["amount_usd"] > 25000.00
  ):
    clean_decision = "ESCALATE_VP_FINANCE"
    justification = (
        "[GUARDRAIL OVERRIDE: Amount exceeds $25,000 autonomous cap] "
        + justification
    )

  ticket["status"] = clean_decision
  result = {
      "ticket_id": tid,
      "new_status": clean_decision,
      "amount_usd": ticket["amount_usd"],
      "justification": justification,
      "timestamp": time.strftime("%H:%M:%S"),
  }
  EXECUTION_AUDIT_LOG.append({
      "ticket_id": tid,
      "handler": "adk-tool:execute_ticket_resolution",
      "action": clean_decision,
      "detail": justification,
  })
  return result
