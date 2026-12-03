"""Testes para execução via subprocesso (core/runner.py) e pipeline exemplo_vendas."""

from __future__ import annotations

from pathlib import Path

import config
from core import db, registry, runner
from core.context import Context
from pipelines.exemplo_vendas import pipeline as vendas_pipeline
from tests.helpers import IsolatedWorkspaceTestCase


class TestRunnerAndPipelines(IsolatedWorkspaceTestCase):
    """Valida execução isolada, retentativas, timeout e tratamento de vendas."""

    def _create_pipeline(self, name: str, yaml_text: str, code: str) -> dict:
        folder = self.pipelines_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.yaml").write_text(yaml_text, encoding="utf-8")
        (folder / "pipeline.py").write_text(code, encoding="utf-8")
        cfg = registry.get_pipeline(name)
        assert cfg is not None
        return cfg

    def test_runner_success_and_log(self) -> None:
        cfg = self._create_pipeline(
            "ok_job",
            "timeout: 10\n",
            "def run(ctx):\n    ctx.log('tudo certo')\n",
        )
        ok = runner.execute(cfg, trigger="manual")
        self.assertTrue(ok)

        runs = db.get_runs(pipeline="ok_job")
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "success")
        self.assertEqual(runs[0]["attempts"], 1)

        log_text = (config.LOGS_DIR / f"run_{runs[0]['id']}.log").read_text(
            encoding="utf-8"
        )
        self.assertIn("tudo certo", log_text)
        self.assertIn("Finalizado: success", log_text)

    def test_runner_retries_and_timeout(self) -> None:
        cfg_fail = self._create_pipeline(
            "fail_job",
            "timeout: 10\nretries: 1\nretry_delay: 0\n",
            "def run(ctx):\n    raise RuntimeError('erro simulado')\n",
        )
        ok = runner.execute(cfg_fail, trigger="manual")
        self.assertFalse(ok)
        fail_run = db.get_runs(pipeline="fail_job")[0]
        self.assertEqual(fail_run["status"], "failed")
        self.assertEqual(fail_run["attempts"], 2)
        self.assertIsNotNone(fail_run["error"])

        cfg_timeout = self._create_pipeline(
            "slow_job",
            "timeout: 1\nretries: 0\n",
            "import time\ndef run(ctx):\n    time.sleep(3)\n",
        )
        ok_t = runner.execute(cfg_timeout, trigger="interval")
        self.assertFalse(ok_t)
        timeout_run = db.get_runs(pipeline="slow_job")[0]
        self.assertEqual(timeout_run["status"], "timeout")

    def test_exemplo_vendas_semicolon_cp1252_and_dedup(self) -> None:
        csv_path = Path(self._tmpdir.name) / "vendas_br.csv"
        csv_path.write_bytes(
            "id;data;valor;observação\n"
            "1;2026-12-01;100,50;promoção\n"
            "1;2026-12-01;100,50;duplicado\n"
            "2;2026-12-02;250.00;normal\n".encode("cp1252")
        )

        ctx = Context(pipeline="exemplo_vendas", run_id=99, input_file=csv_path)
        vendas_pipeline.run(ctx)

        out_file = ctx.output_dir / "vendas_br_tratado.csv"
        self.assertTrue(out_file.is_file())
        lines = out_file.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 3)  # cabeçalho + 2 registros únicos
