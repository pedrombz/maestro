"""Engine do Maestro: scheduler, monitor de pastas, fila de comandos e executor."""

from __future__ import annotations

import json
import shutil
import signal
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

import config
from core import db, registry, runner


def _log(msg: str) -> None:
    """Imprime mensagem operacional do engine com horário e flush."""
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ts}] [ENGINE] {msg}", flush=True)


def _is_inside_inbox(file_path: Path) -> bool:
    """Verifica se o arquivo está dentro de INBOX_DIR."""
    try:
        file_path.resolve().relative_to(config.INBOX_DIR.resolve())
        return True
    except ValueError:
        return False


def _move_inbox_file(pipeline: str, file_path: Path, success: bool) -> None:
    """Move o arquivo processado de INBOX_DIR para processed/ ou failed/."""
    if not file_path.exists() or not _is_inside_inbox(file_path):
        return

    dest_root = config.PROCESSED_DIR if success else config.FAILED_DIR
    dest_dir = dest_root / pipeline
    dest_dir.mkdir(parents=True, exist_ok=True)

    prefix = datetime.now().strftime("%Y%m%d_%H%M%S")
    dest_path = dest_dir / f"{prefix}_{file_path.name}"
    try:
        shutil.move(str(file_path), str(dest_path))
        _log(f"[{pipeline}] Arquivo movido para {dest_path}")
    except Exception as exc:
        _log(f"[{pipeline}] Erro ao mover arquivo {file_path}: {exc}")


class OrchestratorEngine:
    """Coordena agendamentos, fila de comandos, monitoramento de pastas e workers."""

    def __init__(self) -> None:
        self.executor = ThreadPoolExecutor(max_workers=config.MAX_WORKERS)
        self.scheduler = BackgroundScheduler(
            job_defaults={
                "coalesce": True,
                "max_instances": 1,
                "misfire_grace_time": 60,
            }
        )
        self._lock = threading.Lock()
        self._active_pipelines: set[str] = set()
        self._pipelines: dict[str, dict[str, Any]] = {}
        self._stop_event = threading.Event()

    def _reload_pipelines(self) -> list[dict[str, Any]]:
        """Carrega todos os pipelines do diretório pipelines/."""
        items = registry.load_pipelines()
        self._pipelines = {cfg["name"]: cfg for cfg in items}
        return items

    def submit(
        self,
        cfg: dict[str, Any],
        trigger: str,
        input_file: str | Path | None = None,
    ) -> bool:
        """Envia execução para o pool garantindo que o mesmo pipeline não rode em paralelo."""
        name = cfg["name"]
        with self._lock:
            if name in self._active_pipelines:
                _log(
                    f"[{name}] Disparo duplicado ignorado (trigger={trigger}): "
                    "pipeline já está em execução."
                )
                return False
            self._active_pipelines.add(name)

        file_path = Path(input_file) if input_file else None

        def _task() -> None:
            ok = False
            try:
                _log(f"[{name}] Iniciando execução (trigger={trigger})")
                ok = runner.execute(cfg, trigger=trigger, input_file=file_path)
                _log(
                    f"[{name}] Execução finalizada: "
                    f"{'sucesso' if ok else 'falha/timeout'}"
                )
            except Exception as exc:
                _log(f"[{name}] Erro inesperado no runner: {exc}")
            finally:
                if file_path is not None:
                    _move_inbox_file(name, file_path, ok)
                with self._lock:
                    self._active_pipelines.discard(name)

            if ok:
                self._trigger_after(name)

        try:
            self.executor.submit(_task)
            return True
        except Exception as exc:
            with self._lock:
                self._active_pipelines.discard(name)
            _log(f"[{name}] Falha ao enfileirar tarefa no ThreadPoolExecutor: {exc}")
            return False

    def _trigger_after(self, upstream_name: str) -> None:
        """Dispara pipelines configurados com gatilho 'after' após sucesso do anterior."""
        for cfg in self._reload_pipelines():
            trig = cfg.get("trigger", {})
            if trig.get("type") != "after":
                continue
            if trig.get("pipeline") != upstream_name:
                continue
            if not db.is_enabled(cfg["name"], default=bool(cfg.get("enabled", True))):
                continue
            self.submit(cfg, trigger=f"after:{upstream_name}")

    def _run_scheduled(self, pipeline_name: str, trigger_label: str) -> None:
        """Executa disparo agendado respeitando se o pipeline está ativo."""
        cfg = registry.get_pipeline(pipeline_name) or self._pipelines.get(pipeline_name)
        if cfg is None:
            return
        if not db.is_enabled(pipeline_name, default=bool(cfg.get("enabled", True))):
            return
        self.submit(cfg, trigger=trigger_label)

    def poll_files(self) -> None:
        """Verifica pastas INBOX_DIR/<pipeline> para pipelines com gatilho 'file'."""
        now = time.time()
        for cfg in self._reload_pipelines():
            trig = cfg.get("trigger", {})
            if trig.get("type") != "file":
                continue

            name = cfg["name"]
            if not db.is_enabled(name, default=bool(cfg.get("enabled", True))):
                continue

            inbox_dir = config.INBOX_DIR / name
            inbox_dir.mkdir(parents=True, exist_ok=True)

            pattern = str(trig.get("pattern") or "*.*")
            try:
                candidates = sorted(
                    (p for p in inbox_dir.glob(pattern) if p.is_file()),
                    key=lambda p: (p.stat().st_mtime, p.name),
                )
            except OSError as exc:
                _log(f"[{name}] Erro ao listar pasta {inbox_dir}: {exc}")
                continue

            for file_path in candidates:
                if file_path.name.startswith("~$") or file_path.name.startswith("."):
                    continue
                try:
                    stat = file_path.stat()
                except OSError:
                    continue

                # Aguarda 5 segundos após modificação para evitar leitura durante cópia
                if (now - stat.st_mtime) < 5.0:
                    continue

                if db.file_seen(file_path, stat.st_mtime):
                    continue

                accepted = self.submit(cfg, trigger="file", input_file=file_path)
                if accepted:
                    db.mark_file(file_path, stat.st_mtime)
                # Processa no máximo um arquivo por varredura por pipeline
                break

    def process_commands(self) -> None:
        """Processa comandos manuais enviados pelo painel Streamlit."""
        commands = db.pop_commands()
        for cmd in commands:
            name = cmd["pipeline"]
            cfg = registry.get_pipeline(name) or self._pipelines.get(name)
            if cfg is None:
                _log(f"Comando #{cmd['id']} ignorado: pipeline '{name}' não encontrado.")
                continue
            input_file = cmd["input_file"] or None
            self.submit(cfg, trigger="manual", input_file=input_file)

    def update_heartbeat(self) -> None:
        """Grava heartbeat atual e próximos disparos no kv."""
        now_iso = datetime.now().isoformat(timespec="seconds")
        db.set_state("heartbeat", now_iso)

        next_runs: dict[str, str] = {}
        for job in self.scheduler.get_jobs():
            if not job.id.startswith("pipeline:"):
                continue
            parts = job.id.split(":", 2)
            pipeline_name = parts[1]
            cfg = self._pipelines.get(pipeline_name)
            default_enabled = bool(cfg.get("enabled", True)) if cfg else True
            if not db.is_enabled(pipeline_name, default=default_enabled):
                continue

            next_dt = job.next_run_time
            if next_dt is None:
                continue
            if next_dt.tzinfo is not None:
                next_dt = next_dt.astimezone().replace(tzinfo=None)
            iso_val = next_dt.isoformat(timespec="seconds")
            if pipeline_name not in next_runs or iso_val < next_runs[pipeline_name]:
                next_runs[pipeline_name] = iso_val

        db.set_state("next_runs", json.dumps(next_runs, ensure_ascii=False))

    def _schedule_pipelines(self) -> None:
        """Registra os jobs de agendamento de cada pipeline descoberto."""
        items = self._reload_pipelines()
        if not items:
            _log(f"Nenhum pipeline encontrado em {config.PIPELINES_DIR}")

        for cfg in items:
            name = cfg["name"]
            trig = cfg.get("trigger", {})
            ttype = str(trig.get("type", "manual")).lower()

            if ttype == "interval":
                hours = int(trig.get("hours", 0) or 0)
                minutes = int(trig.get("minutes", 0) or 0)
                seconds = int(trig.get("seconds", 0) or 0)
                if hours == 0 and minutes == 0 and seconds == 0:
                    minutes = 1
                self.scheduler.add_job(
                    self._run_scheduled,
                    trigger=IntervalTrigger(
                        hours=hours, minutes=minutes, seconds=seconds
                    ),
                    args=[name, "interval"],
                    id=f"pipeline:{name}",
                    replace_existing=True,
                )
            elif ttype == "cron":
                expr = str(trig.get("expression", "")).strip()
                if not expr:
                    _log(f"[{name}] Gatilho cron sem 'expression'; ignorado.")
                else:
                    self.scheduler.add_job(
                        self._run_scheduled,
                        trigger=CronTrigger.from_crontab(expr),
                        args=[name, "cron"],
                        id=f"pipeline:{name}",
                        replace_existing=True,
                    )
            elif ttype == "fixed":
                times = trig.get("times") or []
                for idx, item in enumerate(times):
                    try:
                        hour_str, min_str = str(item).strip().split(":", 1)
                        hour, minute = int(hour_str), int(min_str)
                    except ValueError:
                        _log(f"[{name}] Horário inválido em fixed: {item!r}")
                        continue
                    self.scheduler.add_job(
                        self._run_scheduled,
                        trigger=CronTrigger(hour=hour, minute=minute),
                        args=[name, "fixed"],
                        id=f"pipeline:{name}:{idx}",
                        replace_existing=True,
                    )
            elif ttype == "file":
                (config.INBOX_DIR / name).mkdir(parents=True, exist_ok=True)
            elif ttype in ("after", "manual"):
                pass
            else:
                _log(f"[{name}] Tipo de gatilho desconhecido: {ttype!r}")

            _log(
                f"Pipeline carregado: {name} | trigger={ttype} | "
                f"timeout={cfg['timeout']}s | retries={cfg['retries']}"
            )

    def start(self) -> None:
        """Inicializa banco, fecha runs órfãs, agenda jobs e inicia o loop principal."""
        config.ensure_dirs()
        db.init_db()
        closed = db.close_orphan_runs()
        if closed:
            _log(f"{closed} execução(ões) órfã(s) marcada(s) como 'failed'.")

        self._schedule_pipelines()

        self.scheduler.add_job(
            self.poll_files,
            trigger=IntervalTrigger(seconds=config.FILE_POLL_SECONDS),
            id="sys:file_poll",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.process_commands,
            trigger=IntervalTrigger(seconds=2),
            id="sys:commands",
            replace_existing=True,
        )
        self.scheduler.add_job(
            self.update_heartbeat,
            trigger=IntervalTrigger(seconds=5),
            id="sys:heartbeat",
            replace_existing=True,
        )

        self.scheduler.start()
        self.update_heartbeat()
        _log(
            f"Engine iniciado (MAX_WORKERS={config.MAX_WORKERS}, "
            f"FILE_POLL_SECONDS={config.FILE_POLL_SECONDS}). Pressione Ctrl+C para sair."
        )

    def stop(self) -> None:
        """Encerra scheduler e executor de forma limpa."""
        if self._stop_event.is_set():
            return
        self._stop_event.set()
        _log("Encerrando engine...")
        try:
            self.scheduler.shutdown(wait=False)
        except Exception:
            pass
        self.executor.shutdown(wait=True)
        _log("Engine encerrado.")

    def run_forever(self) -> None:
        """Mantém o processo ativo até receber sinal de parada."""
        self.start()
        try:
            while not self._stop_event.is_set():
                self._stop_event.wait(timeout=1.0)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()


def main() -> None:
    engine = OrchestratorEngine()

    def _handle_signal(signum, frame) -> None:  # noqa: ARG001
        engine._stop_event.set()

    signal.signal(signal.SIGINT, _handle_signal)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    engine.run_forever()


if __name__ == "__main__":
    main()
