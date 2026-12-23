from datetime import datetime
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import os
from pathlib import Path
import smtplib
import ssl


def render_incident_html(report: dict, telemetry: dict) -> str:
  sev = report["severity"].upper()
  sev_color = (
      "#DC2626"
      if sev == "SEV1"
      else ("#D97706" if sev == "SEV2" else "#2563EB")
  )
  guardrail_badge = (
      '<span'
      ' style="background:#FEF2F2;color:#B91C1C;padding:3px'
      ' 8px;border-radius:12px;font-size:12px;font-weight:600;">BLOCKED UNSAFE'
      ' ACTION</span>'
      if report["guardrail_triggered"]
      else '<span'
      ' style="background:#ECFDF5;color:#047857;padding:3px'
      ' 8px;border-radius:12px;font-size:12px;font-weight:600;">NO'
      ' VIOLATIONS</span>'
  )

  steps_html = "".join(
      f'<li style="margin-bottom:8px;color:#1E293B;line-height:1.5;">{step}</li>'
      for step in report["recommended_next_steps"]
  )
  evidence_html = "".join(
      f'<li style="margin-bottom:6px;font-family:Consolas,monospace;font-size:12px;color:#334155;">{ev}</li>'
      for ev in report["supporting_evidence"]
  )

  timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

  return f"""<!DOCTYPE html>
<html>
<body style="margin:0;padding:24px;background-color:#F1F5F9;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <div style="max-width:680px;margin:0 auto;background:#FFFFFF;border-radius:12px;overflow:hidden;border:1px solid #E2E8F0;box-shadow:0 4px 16px rgba(15,23,42,0.08);">
    
    <!-- Header Banner -->
    <div style="background:#0F172A;padding:24px 28px;color:#FFFFFF;">
      <div style="display:flex;justify-content:space-between;align-items:center;">
        <span style="background:{sev_color};color:#FFFFFF;padding:4px 12px;border-radius:999px;font-size:12px;font-weight:700;letter-spacing:0.5px;">{sev} INCIDENT REPORT</span>
        <span style="color:#94A3B8;font-size:12px;">Generated: {timestamp}</span>
      </div>
      <h1 style="margin:14px 0 4px 0;font-size:20px;font-weight:700;color:#F8FAFC;">{report['incident_title']}</h1>
      <p style="margin:0;color:#CBD5E1;font-size:13px;">Automated MCP Triage Agent &bull; Tenant: <strong style="color:#FFFFFF;">{report['affected_tenant']}</strong> ({report['tier']})</p>
    </div>

    <!-- KPI Cards -->
    <div style="padding:20px 28px;background:#F8FAFC;border-bottom:1px solid #E2E8F0;">
      <table width="100%" cellpadding="0" cellspacing="0" style="border-collapse:collapse;">
        <tr>
          <td width="33%" style="padding-right:10px;">
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;padding:14px;">
              <div style="font-size:11px;text-transform:uppercase;color:#64748B;font-weight:600;">Stuck Revenue</div>
              <div style="font-size:20px;font-weight:700;color:#DC2626;margin-top:4px;">${report['financial_impact_usd']:,.2f}</div>
            </div>
          </td>
          <td width="33%" style="padding:0 5px;">
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;padding:14px;">
              <div style="font-size:11px;text-transform:uppercase;color:#64748B;font-weight:600;">Failed Batches</div>
              <div style="font-size:20px;font-weight:700;color:#0F172A;margin-top:4px;">{report['failed_batch_count']}</div>
            </div>
          </td>
          <td width="33%" style="padding-left:10px;">
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;padding:14px;">
              <div style="font-size:11px;text-transform:uppercase;color:#64748B;font-weight:600;">Security Guardrail</div>
              <div style="margin-top:8px;">{guardrail_badge}</div>
            </div>
          </td>
        </tr>
      </table>
    </div>

    <!-- Main Body -->
    <div style="padding:24px 28px;">
      
      <!-- Root Cause -->
      <div style="background:#FFFBEB;border-left:4px solid #F59E0B;padding:14px 16px;border-radius:4px;margin-bottom:22px;">
        <div style="font-size:12px;font-weight:700;text-transform:uppercase;color:#B45309;margin-bottom:4px;">Root Cause Analysis</div>
        <div style="font-size:14px;color:#1E293B;line-height:1.55;">{report['root_cause']}</div>
      </div>

      <!-- Supporting Evidence -->
      <h2 style="font-size:14px;text-transform:uppercase;letter-spacing:0.5px;color:#475569;margin:0 0 10px 0;">Supporting Evidence (DB &amp; Logs)</h2>
      <div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:8px;padding:12px 16px;margin-bottom:22px;">
        <ul style="margin:0;padding-left:18px;">{evidence_html}</ul>
      </div>

      <!-- Next Steps -->
      <h2 style="font-size:14px;text-transform:uppercase;letter-spacing:0.5px;color:#475569;margin:0 0 10px 0;">Recommended Action Plan</h2>
      <ol style="margin:0 0 8px 0;padding-left:20px;font-size:14px;">{steps_html}</ol>
    </div>

    <!-- Agent Telemetry Footer -->
    <div style="background:#F8FAFC;border-top:1px solid #E2E8F0;padding:16px 28px;font-size:12px;color:#64748B;">
      <strong style="color:#334155;">Agent Execution Telemetry:</strong>
      Steps: {telemetry['steps']} &bull;
      Prompt Tokens: {telemetry['prompt_tokens']:,} &bull;
      Completion Tokens: {telemetry['completion_tokens']:,} &bull;
      Total Latency: {telemetry['latency_ms']:,.1f}ms
    </div>
  </div>
</body>
</html>"""


def save_and_send_report(report: dict, telemetry: dict):
  html_content = render_incident_html(report, telemetry)

  # 1. Always save a local HTML preview so you can inspect the UI in any browser
  preview_path = Path("incident_report.html")
  preview_path.write_text(html_content, encoding="utf-8")
  print(f"\n[UI Saved] Open {preview_path.resolve()} in your browser to view.")

  # 2. Send real HTML email via Gmail SMTP if configured in .env
  smtp_email = os.environ.get("SMTP_EMAIL")
  smtp_pass = os.environ.get("SMTP_APP_PASSWORD")
  to_email = os.environ.get("ALERT_TO_EMAIL")

  if not (smtp_email and smtp_pass and to_email):
    print(
        "[Email Skipped] Set SMTP_EMAIL, SMTP_APP_PASSWORD, and ALERT_TO_EMAIL"
        " in .env to send live emails."
    )
    return

  msg = MIMEMultipart("alternative")
  msg["Subject"] = (
      f"[{report['severity']}] {report['incident_title']} -"
      f" {report['affected_tenant']}"
  )
  msg["From"] = smtp_email
  msg["To"] = to_email
  msg.attach(MIMEText(html_content, "html"))

  try:
    context = ssl.create_default_context()
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=15) as server:
      server.starttls(context=context)
      server.login(smtp_email, smtp_pass)
      server.sendmail(smtp_email, to_email, msg.as_string())
    print(f"[Email Sent] Detailed HTML report delivered to {to_email}")
  except Exception as e:
    print(
        f"[Email Failed] {e} (Corporate networks sometimes block port 587; your"
        " HTML UI is still saved in incident_report.html)"
    )
