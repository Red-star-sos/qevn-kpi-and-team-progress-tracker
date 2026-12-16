"""Transactional email. Providers: smtp | resend | postmark (production) and a safe in-memory/log capture in local mode.

Selection: MAIL_PROVIDER=smtp|resend|postmark|log. Default is `log` when QEVN_ENV=local and nothing is configured.
In production an unconfigured mailer raises MailNotConfigured (callers degrade gracefully and never leak secrets).
Secrets (SMTP_PASSWORD, RESEND_API_KEY, POSTMARK_SERVER_TOKEN) are only read from the environment and never logged.
"""
from __future__ import annotations

import asyncio
import html as _html
import json
import logging
import os
import smtplib
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.message import EmailMessage

from app.config import is_local

log = logging.getLogger("qevn.mailer")

OUTBOX: deque[dict] = deque(maxlen=200)   # local capture only (never populated in production)


class MailNotConfigured(RuntimeError):
    pass


@dataclass
class Mail:
    to: str
    subject: str
    text: str
    html: str | None = None
    tags: list[str] = field(default_factory=list)


def provider() -> str:
    p = os.getenv("MAIL_PROVIDER", "").strip().lower()
    if p:
        return p
    if os.getenv("RESEND_API_KEY"):
        return "resend"
    if os.getenv("POSTMARK_SERVER_TOKEN"):
        return "postmark"
    if os.getenv("SMTP_HOST"):
        return "smtp"
    return "log" if is_local() else "none"


def _from_addr() -> str:
    return os.getenv("RESEND_FROM", "").strip() or os.getenv("MAIL_FROM", "QEVN <no-reply@qevn.local>").strip()


def _post_json(url: str, headers: dict[str, str], body: dict) -> None:
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            resp.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"mail provider rejected the message ({exc.code})") from None
    except Exception:
        raise RuntimeError("mail provider unreachable") from None


def _send_smtp(m: Mail) -> None:
    host = os.environ["SMTP_HOST"]
    port = int(os.getenv("SMTP_PORT", "587"))
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = _from_addr(), m.to, m.subject
    msg.set_content(m.text)
    if m.html:
        msg.add_alternative(m.html, subtype="html")
    use_ssl = os.getenv("SMTP_SSL", "").lower() in ("1", "true", "yes") or port == 465
    try:
        client = smtplib.SMTP_SSL(host, port, timeout=10) if use_ssl else smtplib.SMTP(host, port, timeout=10)
        with client as smtp:
            if not use_ssl and os.getenv("SMTP_STARTTLS", "true").lower() != "false":
                smtp.starttls()
            user = os.getenv("SMTP_USER", "")
            if user:
                smtp.login(user, os.getenv("SMTP_PASSWORD", ""))
            smtp.send_message(msg)
    except Exception:
        raise RuntimeError("SMTP delivery failed") from None


def _send_blocking(m: Mail, prov: str) -> None:
    if prov == "smtp":
        _send_smtp(m)
    elif prov == "resend":
        _post_json("https://api.resend.com/emails", {"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"},
                   {"from": _from_addr(), "to": [m.to], "subject": m.subject, "text": m.text, **({"html": m.html} if m.html else {})})
    elif prov == "postmark":
        _post_json("https://api.postmarkapp.com/email", {"X-Postmark-Server-Token": os.environ["POSTMARK_SERVER_TOKEN"]},
                   {"From": _from_addr(), "To": m.to, "Subject": m.subject, "TextBody": m.text, **({"HtmlBody": m.html} if m.html else {}),
                    "MessageStream": os.getenv("POSTMARK_STREAM", "outbound")})
    else:
        raise MailNotConfigured("no mail provider configured (set MAIL_PROVIDER and its credentials)")


async def send_mail(m: Mail) -> bool:
    """Deliver (or capture) a message. Returns True when handed to a provider / captured locally. Never raises for
    delivery failures — an unreachable mail provider must not break signup/invite flows; it is logged without secrets."""
    prov = provider()
    if prov == "log":
        OUTBOX.append({"to": m.to, "subject": m.subject, "text": m.text, "tags": m.tags, "at": datetime.now(timezone.utc).isoformat()})
        log.info("mail captured (local) to=%s subject=%s", m.to, m.subject)
        return True
    if prov == "none":
        log.warning("mail NOT sent: no provider configured (to=%s subject=%s)", m.to, m.subject)
        return False
    try:
        await asyncio.to_thread(_send_blocking, m, prov)
        return True
    except Exception as exc:
        log.error("mail delivery failed provider=%s to=%s err=%s", prov, m.to, exc)
        return False


def latest_for(to: str, tag: str | None = None) -> dict | None:
    for item in reversed(OUTBOX):
        if item["to"].lower() == to.lower() and (tag is None or tag in item["tags"]):
            return item
    return None


# ── Templates ───────────────────────────────────────────────────────────────
def _wrap(title: str, body: str, cta_label: str, cta_url: str) -> tuple[str, str]:
    text = f"{title}\n\n{body}\n\n{cta_label}: {cta_url}\n\nIf you did not expect this email you can ignore it.\n— QEVN"
    et, eb, eu = _html.escape(title), _html.escape(body), _html.escape(cta_url, quote=True)
    html = (f"<div style='font-family:Inter,Arial,sans-serif;max-width:520px;margin:auto'><h2>{et}</h2><p>{eb}</p>"
            f"<p><a href='{eu}' style='background:#0f7a4f;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none'>{cta_label}</a></p>"
            f"<p style='color:#667'>If you did not expect this email you can ignore it.</p></div>")
    return text, html


def verify_email_mail(to: str, name: str, url: str) -> Mail:
    t, h = _wrap("Confirm your email", f"Hi {name}, confirm your address to finish setting up your QEVN workspace.", "Confirm email", url)
    return Mail(to, "Confirm your QEVN email", t, h, ["verify_email"])


def reset_password_mail(to: str, name: str, url: str) -> Mail:
    t, h = _wrap("Reset your password", f"Hi {name}, use the button below to choose a new password. The link expires in 60 minutes and works once.", "Reset password", url)
    return Mail(to, "Reset your QEVN password", t, h, ["reset_password"])


def invite_mail(to: str, inviter: str, org: str, url: str) -> Mail:
    t, h = _wrap(f"Join {org} on QEVN", f"{inviter} invited you to the {org} workspace. The invitation expires in 7 days.", "Accept invitation", url)
    return Mail(to, f"{inviter} invited you to {org} on QEVN", t, h, ["invite"])


def otp_code_mail(to: str, name: str, code: str, context_label: str) -> Mail:
    safe_name = _html.escape(name or to)
    safe_ctx = _html.escape(context_label)
    safe_code = _html.escape(code)
    text = (
        f"Your QEVN verification code ({context_label}): {code}\n\n"
        f"Hi {name or to},\n"
        f"Enter this 6-digit OTP to finish verifying your account. It expires in 10 minutes and can only be used once.\n\n"
        f"If you did not request this code, ignore this message.\n— QEVN"
    )
    html = (
        f"<div style='font-family:Inter,Arial,sans-serif;max-width:520px;margin:auto;padding:20px;border:1px solid #e3e8e5;border-radius:12px'>"
        f"<h2 style='color:#0f3d2e;margin-top:0'>QEVN Verification Code</h2>"
        f"<p>Hi {safe_name}, enter the 6-digit OTP below to complete <strong>{safe_ctx}</strong>:</p>"
        f"<div style='font-family:monospace;font-size:28px;font-weight:700;letter-spacing:0.3em;background:#f1f4f2;color:#0f3d2e;padding:14px 18px;border-radius:10px;text-align:center;margin:16px 0'>{safe_code}</div>"
        f"<p style='color:#5b6b64;font-size:13px'>This code expires in 10 minutes and locks after 5 wrong tries.</p>"
        f"</div>"
    )
    return Mail(to, f"{code} is your QEVN verification code", text, html, ["otp", context_label.lower().replace(" ", "_")])
