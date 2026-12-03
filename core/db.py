"""Camada de persistência SQLite (modo WAL) para metadados e fila de comandos."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Iterator

import config


def _now_iso() -> str:
    """Retorna data/hora local atual em ISO 8601 sem microssegundos."""
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    """Abre conexão SQLite com commit automático e rollback em erro."""
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(config.DB_PATH), timeout=30.0)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA foreign_keys=ON")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    """Ativa modo WAL e cria tabelas e índices necessários caso não existam."""
    with get_conn() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pipeline TEXT NOT NULL,
                trigger TEXT NOT NULL,
                status TEXT NOT NULL,
                started_at TEXT NOT NULL,
                finished_at TEXT,
                duration REAL,
                attempts INTEGER NOT NULL DEFAULT 0,
                input_file TEXT,
                error TEXT
            );

            CREATE INDEX IF NOT EXISTS idx_runs_pipeline_id
                ON runs (pipeline, id DESC);
            CREATE INDEX IF NOT EXISTS idx_runs_started_at
                ON runs (started_at DESC);

            CREATE TABLE IF NOT EXISTS pipeline_state (
                name TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                pipeline TEXT NOT NULL,
                input_file TEXT,
                created_at TEXT NOT NULL,
                done INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS seen_files (
                path TEXT NOT NULL,
                mtime REAL NOT NULL,
                PRIMARY KEY (path, mtime)
            );

            CREATE TABLE IF NOT EXISTS kv (
                key TEXT PRIMARY KEY,
                value TEXT
            );
            """
        )


def create_run(
    pipeline: str,
    trigger: str,
    input_file: str | Path | None = None,
    attempts: int = 0,
) -> int:
    """Registra o início de uma execução e retorna seu ID."""
    file_str = str(input_file) if input_file else None
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO runs (pipeline, trigger, status, started_at, attempts, input_file)
            VALUES (?, ?, 'running', ?, ?, ?)
            """,
            (pipeline, trigger, _now_iso(), attempts, file_str),
        )
        return int(cur.lastrowid)


def update_run(
    run_id: int,
    status: str | None = None,
    finished_at: str | None = None,
    duration: float | None = None,
    attempts: int | None = None,
    error: str | None = None,
) -> None:
    """Atualiza campos de uma execução existente."""
    fields: list[str] = []
    values: list[object] = []
    if status is not None:
        fields.append("status = ?")
        values.append(status)
    if finished_at is not None:
        fields.append("finished_at = ?")
        values.append(finished_at)
    if duration is not None:
        fields.append("duration = ?")
        values.append(duration)
    if attempts is not None:
        fields.append("attempts = ?")
        values.append(attempts)
    if error is not None:
        fields.append("error = ?")
        values.append(error)

    if not fields:
        return

    values.append(run_id)
    sql = f"UPDATE runs SET {', '.join(fields)} WHERE id = ?"
    with get_conn() as conn:
        conn.execute(sql, values)


def get_run(run_id: int) -> sqlite3.Row | None:
    """Busca uma execução específica pelo seu ID."""
    with get_conn() as conn:
        return conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()


def get_runs(
    limit: int = 100,
    pipeline: str | None = None,
    status: str | None = None,
) -> list[sqlite3.Row]:
    """Lista execuções recentes com filtros opcionais de pipeline e status."""
    clauses: list[str] = []
    params: list[object] = []
    if pipeline:
        clauses.append("pipeline = ?")
        params.append(pipeline)
    if status:
        clauses.append("status = ?")
        params.append(status)

    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    params.append(limit)
    sql = f"SELECT * FROM runs {where} ORDER BY id DESC LIMIT ?"
    with get_conn() as conn:
        return list(conn.execute(sql, params).fetchall())


def get_runs_since(hours: int = 24) -> list[sqlite3.Row]:
    """Retorna execuções iniciadas nas últimas N horas."""
    cutoff = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
    with get_conn() as conn:
        return list(
            conn.execute(
                "SELECT * FROM runs WHERE started_at >= ? ORDER BY id DESC",
                (cutoff,),
            ).fetchall()
        )


def last_runs(
    limit: int = 20,
    pipeline: str | None = None,
) -> dict[str, list[sqlite3.Row]] | list[sqlite3.Row]:
    """Retorna as últimas execuções por pipeline (ou lista se pipeline informado)."""
    with get_conn() as conn:
        if pipeline is not None:
            return list(
                conn.execute(
                    "SELECT * FROM runs WHERE pipeline = ? ORDER BY id DESC LIMIT ?",
                    (pipeline, limit),
                ).fetchall()
            )

        rows = conn.execute(
            """
            SELECT * FROM (
                SELECT *, ROW_NUMBER() OVER (PARTITION BY pipeline ORDER BY id DESC) AS rn
                FROM runs
            )
            WHERE rn <= ?
            ORDER BY pipeline ASC, id DESC
            """,
            (limit,),
        ).fetchall()

    grouped: dict[str, list[sqlite3.Row]] = {}
    for row in rows:
        grouped.setdefault(row["pipeline"], []).append(row)
    return grouped


def count_running() -> int:
    """Retorna a quantidade de execuções com status 'running'."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS total FROM runs WHERE status = 'running'"
        ).fetchone()
        return int(row["total"]) if row else 0


def close_orphan_runs(
    error: str = "Execução interrompida por queda ou reinício do engine.",
) -> int:
    """Marca como 'failed' execuções que ficaram presas em 'running'."""
    now = _now_iso()
    with get_conn() as conn:
        cur = conn.execute(
            """
            UPDATE runs
            SET status = 'failed',
                finished_at = ?,
                error = COALESCE(error, ?)
            WHERE status = 'running'
            """,
            (now, error),
        )
        return cur.rowcount


def is_enabled(name: str, default: bool = True) -> bool:
    """Consulta se um pipeline está ativo no banco (usa default se não registrado)."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT enabled FROM pipeline_state WHERE name = ?",
            (name,),
        ).fetchone()
        if row is None:
            return default
        return bool(row["enabled"])


def set_enabled(name: str, enabled: bool) -> None:
    """Ativa ou desativa um pipeline no banco."""
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO pipeline_state (name, enabled)
            VALUES (?, ?)
            ON CONFLICT(name) DO UPDATE SET enabled = excluded.enabled
            """,
            (name, 1 if enabled else 0),
        )


def add_command(pipeline: str, input_file: str | Path | None = None) -> int:
    """Enfileira um comando manual para execução pelo engine."""
    file_str = str(input_file) if input_file else None
    with get_conn() as conn:
        cur = conn.execute(
            """
            INSERT INTO commands (pipeline, input_file, created_at, done)
            VALUES (?, ?, ?, 0)
            """,
            (pipeline, file_str, _now_iso()),
        )
        return int(cur.lastrowid)


def pop_commands() -> list[sqlite3.Row]:
    """Busca e marca como concluídos todos os comandos pendentes de forma atômica."""
    with get_conn() as conn:
        conn.execute("BEGIN IMMEDIATE")
        rows = list(
            conn.execute(
                "SELECT * FROM commands WHERE done = 0 ORDER BY id ASC"
            ).fetchall()
        )
        if rows:
            ids = [row["id"] for row in rows]
            placeholders = ",".join("?" for _ in ids)
            conn.execute(
                f"UPDATE commands SET done = 1 WHERE id IN ({placeholders})",
                ids,
            )
        return rows


def cleanup_old_commands(days: int = 7) -> int:
    """Remove comandos já processados mais antigos que N dias."""
    cutoff = (datetime.now() - timedelta(days=max(1, days))).isoformat(
        timespec="seconds"
    )
    with get_conn() as conn:
        cur = conn.execute(
            "DELETE FROM commands WHERE done = 1 AND created_at < ?",
            (cutoff,),
        )
        return cur.rowcount


def file_seen(path: str | Path, mtime: float) -> bool:
    """Verifica se um arquivo com o mesmo mtime já foi processado."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM seen_files WHERE path = ? AND mtime = ?",
            (str(path), float(mtime)),
        ).fetchone()
        return row is not None


def mark_file(path: str | Path, mtime: float) -> None:
    """Registra um arquivo como já visto/submetido."""
    with get_conn() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO seen_files (path, mtime) VALUES (?, ?)",
            (str(path), float(mtime)),
        )


def set_state(key: str, value: str | None) -> None:
    """Grava um par chave/valor na tabela kv."""
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO kv (key, value)
            VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )


def get_state(key: str, default: str | None = None) -> str | None:
    """Lê um valor da tabela kv."""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT value FROM kv WHERE key = ?",
            (key,),
        ).fetchone()
        if row is None or row["value"] is None:
            return default
        return str(row["value"])
