"""Testes para o motor de orquestração (engine.py)."""

from __future__ import annotations

import os
import time
from unittest.mock import patch

import config
from core import db
from engine import OrchestratorEngine
from tests.helpers import IsolatedWorkspaceTestCase


class TestOrchestratorEngine(IsolatedWorkspaceTestCase):
    """Valida sincronização dinâmica de agendas, trava e processamento de comandos."""

    def _create_pipeline(self, name: str, yaml_text: str) -> None:
        folder = self.pipelines_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.yaml").write_text(yaml_text, encoding="utf-8")
        (folder / "pipeline.py").write_text(
            "def run(ctx):\n    ctx.log('ok')\n", encoding="utf-8"
        )

    def test_sync_schedules_add_update_and_remove(self) -> None:
        engine = OrchestratorEngine()
        try:
            self._create_pipeline(
                "p1",
                "trigger:\n  type: interval\n  minutes: 5\n",
            )
            self.assertTrue(engine.sync_schedules())
            self.assertIsNotNone(engine.scheduler.get_job("pipeline:p1"))
            # Segunda chamada sem mudanças retorna False
            self.assertFalse(engine.sync_schedules())

            # Atualiza para fixed com 2 horários
            self._create_pipeline(
                "p1",
                'trigger:\n  type: fixed\n  times: ["08:00", "18:00"]\n',
            )
            self.assertTrue(engine.sync_schedules())
            self.assertIsNone(engine.scheduler.get_job("pipeline:p1"))
            self.assertIsNotNone(engine.scheduler.get_job("pipeline:p1:0"))
            self.assertIsNotNone(engine.scheduler.get_job("pipeline:p1:1"))

            # Remove pipeline
            (self.pipelines_dir / "p1" / "config.yaml").unlink()
            self.assertTrue(engine.sync_schedules())
            self.assertIsNone(engine.scheduler.get_job("pipeline:p1:0"))
        finally:
            engine.executor.shutdown(wait=True)

    def test_submit_prevents_concurrent_same_pipeline(self) -> None:
        engine = OrchestratorEngine()
        try:
            engine._active_pipelines.add("p_busy")
            accepted = engine.submit({"name": "p_busy"}, trigger="manual")
            self.assertFalse(accepted)
        finally:
            engine._active_pipelines.discard("p_busy")
            engine.executor.shutdown(wait=True)

    def test_process_commands_and_poll_files(self) -> None:
        self._create_pipeline(
            "p_file",
            'trigger:\n  type: file\n  pattern: "*.csv"\n',
        )
        inbox = config.INBOX_DIR / "p_file"
        inbox.mkdir(parents=True, exist_ok=True)
        temp_file = inbox / "~$ignoravel.csv"
        temp_file.write_text("a\n", encoding="utf-8")
        real_file = inbox / "dados.csv"
        real_file.write_text("id,data,valor\n", encoding="utf-8")
        old_ts = time.time() - 30
        os.utime(real_file, (old_ts, old_ts))

        engine = OrchestratorEngine()
        try:
            with patch.object(engine, "submit", return_value=True) as mock_submit:
                engine.poll_files()
                mock_submit.assert_called_once()
                _, kwargs = mock_submit.call_args
                self.assertEqual(kwargs["trigger"], "file")
                self.assertEqual(kwargs["input_file"], real_file)

                # Arquivo já marcado como visto não é reenviado
                mock_submit.reset_mock()
                engine.poll_files()
                mock_submit.assert_not_called()

                db.add_command("p_file")
                engine.process_commands()
                mock_submit.assert_called_once()
                self.assertEqual(mock_submit.call_args.kwargs["trigger"], "manual")
        finally:
            engine.executor.shutdown(wait=True)
