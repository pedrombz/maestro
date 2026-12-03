"""Testes unitários para a camada de persistência SQLite (core/db.py)."""

from __future__ import annotations

from datetime import datetime, timedelta

from core import db
from tests.helpers import IsolatedWorkspaceTestCase


class TestDatabase(IsolatedWorkspaceTestCase):
    """Valida operações CRUD, fila de comandos e recuperação de execuções."""

    def test_create_update_and_get_run(self) -> None:
        run_id = db.create_run("etl_a", "manual", input_file="vendas.csv", attempts=1)
        row = db.get_run(run_id)
        self.assertIsNotNone(row)
        self.assertEqual(row["pipeline"], "etl_a")
        self.assertEqual(row["status"], "running")
        self.assertEqual(db.count_running(), 1)

        db.update_run(
            run_id,
            status="success",
            finished_at="2026-12-03T10:00:05",
            duration=2.5,
            attempts=1,
        )
        updated = db.get_run(run_id)
        self.assertEqual(updated["status"], "success")
        self.assertEqual(updated["duration"], 2.5)
        self.assertEqual(db.count_running(), 0)

    def test_close_orphan_runs(self) -> None:
        r1 = db.create_run("etl_a", "interval", attempts=1)
        r2 = db.create_run("etl_b", "manual", attempts=1)
        db.update_run(r2, status="success")

        closed = db.close_orphan_runs()
        self.assertEqual(closed, 1)
        self.assertEqual(db.get_run(r1)["status"], "failed")
        self.assertEqual(db.get_run(r2)["status"], "success")

    def test_filters_and_last_runs(self) -> None:
        r1 = db.create_run("etl_a", "interval", attempts=1)
        db.update_run(r1, status="success")
        r2 = db.create_run("etl_a", "manual", attempts=1)
        db.update_run(r2, status="failed", error="boom")
        r3 = db.create_run("etl_b", "file", attempts=1)
        db.update_run(r3, status="timeout")

        self.assertEqual(len(db.get_runs(pipeline="etl_a")), 2)
        self.assertEqual(len(db.get_runs(status="timeout")), 1)

        grouped = db.last_runs(limit=1)
        self.assertIsInstance(grouped, dict)
        self.assertEqual(grouped["etl_a"][0]["id"], r2)
        self.assertEqual(grouped["etl_b"][0]["id"], r3)

    def test_commands_atomic_pop_and_cleanup(self) -> None:
        cmd1 = db.add_command("etl_a")
        cmd2 = db.add_command("etl_b", input_file="arquivo.csv")
        self.assertGreater(cmd2, cmd1)

        popped = db.pop_commands()
        self.assertEqual([c["pipeline"] for c in popped], ["etl_a", "etl_b"])
        self.assertEqual(db.pop_commands(), [])

        old_iso = (datetime.now() - timedelta(days=15)).isoformat(timespec="seconds")
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO commands (pipeline, input_file, created_at, done) VALUES (?, ?, ?, 1)",
                ("antigo", None, old_iso),
            )
        removed = db.cleanup_old_commands(days=7)
        self.assertEqual(removed, 1)

    def test_pipeline_state_kv_and_seen_files(self) -> None:
        self.assertTrue(db.is_enabled("etl_novo", default=True))
        db.set_enabled("etl_novo", False)
        self.assertFalse(db.is_enabled("etl_novo", default=True))

        db.set_state("heartbeat", "2026-12-03T18:00:00")
        self.assertEqual(db.get_state("heartbeat"), "2026-12-03T18:00:00")

        self.assertFalse(db.file_seen("inbox/a.csv", 123.0))
        db.mark_file("inbox/a.csv", 123.0)
        self.assertTrue(db.file_seen("inbox/a.csv", 123.0))
