"""Delivery channels: e-mail (SMTP, PDF attached) and Slack incoming webhook. Credentials come from env vars."""
from __future__ import annotations

import smtplib
from email.message import EmailMessage
from pathlib import Path


def slack_blocks(report: dict) -> dict:
    p = report["portfolio"]
    lines = [f"*{report['headline']}*", report["narrative"].get("lede", "")]
    for a in report["actions"][:5]:
        lines.append(f"• {a['text']} — _{a['owner']}, {a['due_label']}_")
    return {"text": report["headline"], "blocks": [
        {"type": "section", "text": {"type": "mrkdwn", "text": "\n".join(lines)}},
        {"type": "context", "elements": [{"type": "mrkdwn", "text": f"{p['at_risk']} at risk · {p['watch']} watch · {p['on_track']} on track · run {report['run_id']}"}]}]}


def deliver_report(cfg, report: dict, paths: dict, channels: tuple[str, ...]) -> list[dict]:
    out = []
    d = cfg.get("delivery", {})
    for ch in channels:
        try:
            if ch == "slack":
                url = d.get("slack", {}).get("webhook_url")
                if not url:
                    out.append({"channel": "slack", "status": "skipped", "reason": "SLACK_WEBHOOK_URL not set"})
                    continue
                import requests
                r = requests.post(url, json=slack_blocks(report), timeout=20)
                out.append({"channel": "slack", "status": "sent" if r.ok else "failed", "http": r.status_code})
            elif ch == "email":
                e = d.get("email", {})
                if not e.get("smtp_host"):
                    out.append({"channel": "email", "status": "skipped", "reason": "SMTP_HOST not set"})
                    continue
                msg = EmailMessage()
                msg["Subject"] = f"[Delivery insight] {report['headline']}"
                msg["From"], msg["To"] = e["sender"], ", ".join(e["recipients"])
                msg.set_content(report["narrative"].get("lede", "") + "\n\n" + "\n".join(
                    f"- {a['text']} ({a['owner']}, {a['due_label']})" for a in report["actions"][:8]))
                if "pdf" in paths:
                    msg.add_attachment(Path(paths["pdf"]).read_bytes(), maintype="application", subtype="pdf",
                                       filename=f"insight-{report['as_of'][:10]}.pdf")
                with smtplib.SMTP(e["smtp_host"], int(e.get("smtp_port", 587)), timeout=30) as s:
                    s.starttls()
                    if e.get("username"):
                        s.login(e["username"], e.get("password", ""))
                    s.send_message(msg)
                out.append({"channel": "email", "status": "sent", "recipients": len(e["recipients"])})
        except Exception as ex:
            out.append({"channel": ch, "status": "failed", "error": str(ex)[:200]})
    return out
