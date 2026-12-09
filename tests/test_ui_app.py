"""Testes de interface Streamlit com AppTest (app.py e app_pages/*)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from streamlit.testing.v1 import AppTest

import config
from core import db
from tests.helpers import IsolatedWorkspaceTestCase


class TestStreamlitUI(IsolatedWorkspaceTestCase):
    """Garante que todas as páginas e filtros renderizam sem exceções."""

    def setUp(self) -> None:
        super().setUp()
        # Cria dois pipelines de exemplo no diretório temporário
        p1 = self.pipelines_dir / "etl_diario"
        p1.mkdir(parents=True, exist_ok=True)
        (p1 / "config.yaml").write_text(
            'description: "Carga diária"\nenabled: true\ntrigger:\n  type: interval\n  minutes: 5\n',
            encoding="utf-8",
        )
        (p1 / "pipeline.py").write_text("def run(ctx):\n    pass\n", encoding="utf-8")

        p2 = self.pipelines_dir / "etl_planilha"
        p2.mkdir(parents=True, exist_ok=True)
        (p2 / "config.yaml").write_text(
            'description: "Importa planilhas"\nenabled: false\ntrigger:\n  type: file\n  pattern: "*.csv"\n',
            encoding="utf-8",
        )
        (p2 / "pipeline.py").write_text("def run(ctx):\n    pass\n", encoding="utf-8")

        r1 = db.create_run("etl_diario", "interval", attempts=1)
        db.update_run(r1, status="success", duration=1.4, finished_at="2026-12-03T18:00:02")
        (config.LOGS_DIR / f"run_{r1}.log").write_text("ok\n", encoding="utf-8")

        r2 = db.create_run("etl_planilha", "manual", attempts=1)
        db.update_run(r2, status="failed", duration=0.8, error="Erro simulado")
        (config.LOGS_DIR / f"run_{r2}.log").write_text("Traceback...\n", encoding="utf-8")

        db.set_state("heartbeat", "2026-12-03T18:45:00")

    def test_navigation_and_filters_across_all_pages(self) -> None:
        app_path = str(Path(config.BASE_DIR) / "app.py")
        at = AppTest.from_file(app_path, default_timeout=15).run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.metric), 4)
        self.assertEqual(len(at.echarts_chart), 1)
        self.assertEqual(len(at.dataframe), 1)

        # Página Pipelines + busca
        at.switch_page("app_pages/pipelines.py").run()
        self.assertFalse(at.exception)
        at.text_input(key="pipelines_search").set_value("planilha").run()
        self.assertFalse(at.exception)

        # Página Execuções e logs + filtro de resultado
        at.switch_page("app_pages/execucoes_logs.py").run()
        self.assertFalse(at.exception)
        self.assertTrue(len(at.dataframe) >= 1)
        at.pills(key="logs_filter_status").set_value(["Falha"]).run()
        self.assertFalse(at.exception)

        # Página Classificador: carrega exemplo e executa agente com API mockada
        def _mock_classify(self, prompt_text: str):  # type: ignore[no-untyped-def]
            import json

            start = prompt_text.rfind("\n[")
            blocks = json.loads(prompt_text[start:].strip())
            return [
                {
                    "id": int(b["id"]),
                    "categoria": "Segurança",
                    "subcategoria": "Violência contra a mulher",
                    "pauta_id": "pauta-teste",
                    "confianca": 0.92,
                }
                for b in blocks
            ]

        with (
            patch.object(config, "GEMINI_API_KEY", ""),
            patch("core.retranca_agent.GeminiClassifierClient.classify_prompt", _mock_classify),
        ):
            at.switch_page("app_pages/classificador.py").run()
            self.assertFalse(at.exception)
            at.button(key="clf_load_sample_btn").click().run()
            self.assertFalse(at.exception)
            at.text_input(key="clf_api_key_input").set_value("fake-key").run()
            at.button(key="clf_run_btn").click().run()

        self.assertFalse(at.exception)
        self.assertEqual(len(at.metric), 4)
        self.assertEqual(len(at.echarts_chart), 1)
        self.assertEqual(len(at.data_editor), 1)
