"""Sends email through the firm's own mailbox. Made for Gmail, which needs an app password."""

import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import get_settings


def send(to: str, subject: str, text: str) -> None:
    """Raises smtplib.SMTPException or OSError when the message is not accepted."""
    settings = get_settings()
    message = EmailMessage()
    message["From"] = f"InvoicePilot AI <{settings.email_address.strip()}>"
    message["To"], message["Subject"] = to, subject
    message.set_content(text)
    # Google shows the app password in groups of four; the spaces are not part of it.
    password = settings.email_app_password.get_secret_value().replace(" ", "")
    with smtplib.SMTP_SSL(settings.email_host, 465, timeout=20,
                          context=ssl.create_default_context()) as server:
        server.login(settings.email_address.strip(), password)
        server.send_message(message)
