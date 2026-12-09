"""Envio de alertas de falha ou timeout via Webhook e/ou E-mail."""

from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage

import requests

# Garante que o .env já foi carregado via config
import config  # noqa: F401
from core.security import redact_secrets


def notify(
    pipeline: str,
    run_id: int,
    status: str,
    error: str | None = None,
) -> None:
    """Dispara alertas configurados sem jamais lançar exceções para o engine."""
    resumo_erro = redact_secrets(error) or "Sem detalhes no log."
    mensagem = (
        f"[Maestro] Alerta de execução\n"
        f"Pipeline: {pipeline}\n"
        f"Run ID: #{run_id}\n"
        f"Status: {status}\n"
        f"Erro: {resumo_erro}"
    )

    webhook_url = os.getenv("ALERT_WEBHOOK_URL", "").strip()
    if webhook_url:
        try:
            resp = requests.post(webhook_url, json={"text": mensagem}, timeout=10)
            resp.raise_for_status()
        except Exception as exc:
            print(f"[ALERTS] Falha ao enviar webhook: {redact_secrets(str(exc))}", flush=True)

    smtp_host = os.getenv("SMTP_HOST", "").strip()
    email_to = os.getenv("ALERT_EMAIL_TO", "").strip()
    if smtp_host and email_to:
        try:
            smtp_port = int(os.getenv("SMTP_PORT", "587") or "587")
            smtp_user = os.getenv("SMTP_USER", "").strip()
            smtp_pass = os.getenv("SMTP_PASS", "").strip()
            smtp_from = os.getenv("SMTP_FROM", "").strip() or smtp_user or "maestro@localhost"

            recipients = [addr.strip() for addr in email_to.split(",") if addr.strip()]
            if recipients:
                msg = EmailMessage()
                msg["Subject"] = f"[Maestro] {pipeline} ({status}) - Run #{run_id}"
                msg["From"] = smtp_from
                msg["To"] = ", ".join(recipients)
                msg.set_content(mensagem)

                with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as server:
                    server.ehlo()
                    server.starttls()
                    server.ehlo()
                    if smtp_user and smtp_pass:
                        server.login(smtp_user, smtp_pass)
                    server.send_message(msg)
        except Exception as exc:
            print(f"[ALERTS] Falha ao enviar e-mail: {redact_secrets(str(exc))}", flush=True)
