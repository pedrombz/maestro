"""Executor de pipelines com isolamento por subprocesso, timeout e retentativas."""

from __future__ import annotations

import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import config
from core import alerts, db
from core.security import redact_secrets


def _last_non_empty_line(log_path: Path) -> str | None:
    """Retorna a última linha não vazia do arquivo de log."""
    if not log_path.is_file():
        return None
    try:
        lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines):
        stripped = line.strip()
        if stripped:
            return stripped
    return None


def _append_log(log_path: Path, message: str) -> None:
    """Acrescenta uma linha ao arquivo de log com flush imediato."""
    with log_path.open("a", encoding="utf-8", errors="replace") as log_fh:
        log_fh.write(message)
        if not message.endswith("\n"):
            log_fh.write("\n")
        log_fh.flush()


def execute(
    cfg: dict[str, Any],
    trigger: str,
    input_file: str | Path | None = None,
) -> bool:
    """Executa um pipeline em subprocesso isolado e registra o resultado no SQLite."""
    pipeline_name = cfg["name"]
    run_id = db.create_run(
        pipeline=pipeline_name,
        trigger=trigger,
        input_file=input_file,
        attempts=0,
    )

    config.LOGS_DIR.mkdir(parents=True, exist_ok=True)
    log_path = config.LOGS_DIR / f"run_{run_id}.log"

    retries = max(0, int(cfg.get("retries", 0)))
    total_attempts = retries + 1
    retry_delay = max(0, int(cfg.get("retry_delay", 30)))
    timeout = max(1, int(cfg.get("timeout", 600)))

    started_label = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    header_parts = [
        f"Execução #{run_id}",
        f"Pipeline: {pipeline_name}",
        f"Origem: {trigger}",
        f"Início: {started_label}",
    ]
    if input_file:
        header_parts.append(f"Arquivo: {Path(input_file).name}")
    _append_log(log_path, f"=== {' | '.join(header_parts)} ===")

    cmd = [
        sys.executable,
        "-m",
        "core.worker",
        pipeline_name,
        str(run_id),
        str(input_file) if input_file else "",
    ]

    t_start = time.monotonic()
    final_status = "failed"
    attempts_done = 0

    for attempt in range(1, total_attempts + 1):
        attempts_done = attempt
        db.update_run(run_id, attempts=attempts_done)

        with log_path.open("a", encoding="utf-8", errors="replace") as log_fh:
            log_fh.write(f"--- tentativa {attempt}/{total_attempts} ---\n")
            log_fh.flush()

            try:
                proc = subprocess.run(
                    cmd,
                    cwd=str(config.BASE_DIR),
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    timeout=timeout,
                    check=False,
                )
                if proc.returncode == 0:
                    final_status = "success"
                    break
                final_status = "failed"
                log_fh.write(f"[ERRO] Worker finalizou com código {proc.returncode}.\n")
                log_fh.flush()
            except subprocess.TimeoutExpired:
                log_fh.write(
                    f"\n[TIMEOUT] Execução excedeu o limite de {timeout} segundos.\n"
                )
                log_fh.flush()
                final_status = "timeout"
            except Exception as exc:
                log_fh.write(f"\n[ERRO INTERNO] Falha ao iniciar worker: {exc}\n")
                log_fh.flush()
                final_status = "failed"

        if attempt < total_attempts and retry_delay > 0:
            _append_log(
                log_path,
                f"[RETRY] Aguardando {retry_delay}s antes da tentativa {attempt + 1}/{total_attempts}...",
            )
            time.sleep(retry_delay)

    duration = round(time.monotonic() - t_start, 3)
    finished_at = datetime.now().isoformat(timespec="seconds")
    raw_error = None if final_status == "success" else _last_non_empty_line(log_path)
    error_msg = redact_secrets(raw_error) if raw_error else None

    _append_log(
        log_path,
        f"=== Finalizado: {final_status} | Duração: {duration:.3f}s | Tentativas: {attempts_done} ===",
    )

    db.update_run(
        run_id=run_id,
        status=final_status,
        finished_at=finished_at,
        duration=duration,
        attempts=attempts_done,
        error=error_msg,
    )

    if final_status != "success":
        alerts.notify(pipeline_name, run_id, final_status, error_msg)

    return final_status == "success"
