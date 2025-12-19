from __future__ import annotations

import pathlib
import smtplib
import ssl
from email.mime.application import MIMEApplication
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from .config import SMTPConfig


def send_email(cfg: SMTPConfig, attachment: pathlib.Path | None) -> None:
    msg = MIMEMultipart()
    msg["From"] = cfg.user
    msg["To"] = cfg.to
    msg["Subject"] = cfg.subject
    msg.attach(MIMEText(cfg.body or "", "plain", "utf-8"))

    if attachment:
        if not attachment.exists():
            raise FileNotFoundError(f"Attachment not found: {attachment}")
        part = MIMEApplication(attachment.read_bytes(), _subtype="octet-stream")
        part.add_header("Content-Disposition", "attachment", filename=attachment.name)
        msg.attach(part)

    context = ssl.create_default_context()
    with smtplib.SMTP_SSL(cfg.host, cfg.port, context=context) as server:
        server.login(cfg.user, cfg.password)
        server.sendmail(cfg.user, [cfg.to], msg.as_string())
