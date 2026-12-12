"""Outgoing email.

EMAIL_PROVIDER=console (the default) writes each message to the log, which is
enough to copy a reset link during development. EMAIL_PROVIDER=smtp sends
through SMTP_HOST. Sending happens on a background thread so a slow mail
server never delays an API response; failures are logged, not raised.
"""
from __future__ import annotations

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from email.message import EmailMessage
from html import escape
import logging
import smtplib
import ssl

from app.core.config import settings

logger = logging.getLogger(__name__)

_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="email")
# The last messages handed to the console provider (inspected by tests).
outbox: deque["OutgoingEmail"] = deque(maxlen=50)


@dataclass(frozen=True)
class OutgoingEmail:
    to: str
    subject: str
    text: str
    html: str | None = None


def _build(message: OutgoingEmail) -> EmailMessage:
    email = EmailMessage()
    email["From"] = settings.email_from
    email["To"] = message.to
    email["Subject"] = message.subject
    email.set_content(message.text)
    if message.html:
        email.add_alternative(message.html, subtype="html")
    return email


def _send_smtp(message: OutgoingEmail) -> None:
    if not settings.smtp_host:
        raise RuntimeError("EMAIL_PROVIDER=smtp needs SMTP_HOST")
    context = ssl.create_default_context()
    if settings.smtp_use_ssl:
        server: smtplib.SMTP = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, context=context, timeout=20)
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=20)
    with server:
        if settings.smtp_use_tls and not settings.smtp_use_ssl:
            server.starttls(context=context)
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(_build(message))


def _deliver(message: OutgoingEmail) -> None:
    provider = settings.email_provider.strip().lower()
    try:
        if provider == "smtp":
            _send_smtp(message)
            logger.info("Email sent", extra={"email_subject": message.subject})
        else:
            outbox.append(message)
            logger.info("Email (console provider) to %s: %s\n%s", message.to, message.subject, message.text)
    except Exception:
        logger.exception("Email delivery failed", extra={"email_subject": message.subject})


def send_email(to: str, subject: str, text: str, html: str | None = None, *, wait: bool = False) -> None:
    message = OutgoingEmail(to=to, subject=subject, text=text, html=html)
    if wait or settings.email_provider.strip().lower() != "smtp":
        _deliver(message)  # the console provider is instant; keep it in order
        return
    _executor.submit(_deliver, message)


def email_configured() -> bool:
    return settings.email_provider.strip().lower() == "smtp" and bool(settings.smtp_host)


# ----------------------------------------------------------------- templates
def _html(title: str, paragraphs: list[str], action_label: str | None = None, action_url: str | None = None) -> str:
    body = "".join(f'<p style="margin:0 0 14px;line-height:1.55">{escape(item)}</p>' for item in paragraphs)
    button = ""
    if action_label and action_url:
        button = (
            f'<p style="margin:22px 0"><a href="{escape(action_url, quote=True)}" '
            'style="background:#4f46e5;color:#fff;padding:11px 20px;border-radius:8px;'
            f'text-decoration:none;font-weight:600">{escape(action_label)}</a></p>'
            f'<p style="font-size:12px;color:#6b7280;word-break:break-all">{escape(action_url)}</p>'
        )
    return (
        '<div style="font-family:Segoe UI,Arial,sans-serif;max-width:560px;margin:0 auto;padding:24px;color:#111827">'
        f'<h2 style="margin:0 0 18px">{escape(title)}</h2>{body}{button}'
        f'<p style="font-size:12px;color:#9ca3af;margin-top:28px">{escape(settings.app_name)}</p></div>'
    )


def send_password_reset(to: str, name: str, reset_url: str) -> None:
    minutes = settings.password_reset_token_minutes
    lines = [
        f"Hi {name or 'there'},",
        f"Someone asked to reset the password of your {settings.app_name} account. "
        f"The link below works once and expires in {minutes} minutes.",
        "If you didn't ask for this, ignore this email; your password stays the same.",
    ]
    send_email(
        to,
        f"Reset your {settings.app_name} password",
        "\n\n".join(lines[:2] + [reset_url] + lines[2:]),
        _html("Reset your password", lines, "Choose a new password", reset_url),
    )


def send_invitation(to: str, organization: str, inviter: str, role: str, accept_url: str) -> None:
    days = settings.invitation_expire_days
    lines = [
        f"{inviter} invited you to join {organization} on {settings.app_name} as {role.lower()}.",
        f"The invitation expires in {days} days.",
    ]
    send_email(
        to,
        f"You're invited to {organization} on {settings.app_name}",
        "\n\n".join(lines + [accept_url]),
        _html(f"Join {organization}", lines, "Accept invitation", accept_url),
    )


def send_notification_email(to: str, title: str, body: str, link: str | None) -> None:
    url = f"{settings.frontend_url.rstrip('/')}{link}" if link and link.startswith("/") else link
    send_email(
        to,
        title,
        "\n\n".join(filter(None, [body, url])),
        _html(title, [body] if body else [], "Open" if url else None, url),
    )
