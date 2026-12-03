"""Testes unitários para descoberta e validação de pipelines (core/registry.py)."""

from __future__ import annotations

from core import registry
from tests.helpers import IsolatedWorkspaceTestCase


class TestRegistry(IsolatedWorkspaceTestCase):
    """Valida leitura de config.yaml, padrões e tratamento de erros."""

    def _create_pipeline(self, name: str, yaml_text: str) -> None:
        folder = self.pipelines_dir / name
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "config.yaml").write_text(yaml_text, encoding="utf-8")
        (folder / "pipeline.py").write_text(
            "def run(ctx):\n    pass\n", encoding="utf-8"
        )

    def test_loads_valid_pipeline_with_defaults(self) -> None:
        self._create_pipeline(
            "etl_alpha",
            'description: "Carga diária"\ntrigger:\n  type: interval\n  minutes: 5\n',
        )
        pipelines, errors = registry.load_pipelines_with_errors()
        self.assertEqual(errors, [])
        self.assertEqual(len(pipelines), 1)
        cfg = pipelines[0]
        self.assertEqual(cfg["name"], "etl_alpha")
        self.assertEqual(cfg["timeout"], 600)
        self.assertEqual(cfg["retries"], 0)
        self.assertEqual(cfg["warnings"], [])

    def test_invalid_yaml_does_not_crash_other_pipelines(self) -> None:
        self._create_pipeline("bom", "enabled: true\n")
        self._create_pipeline("quebrado", "trigger: [sem_fechar\n")

        pipelines, errors = registry.load_pipelines_with_errors()
        self.assertEqual([p["name"] for p in pipelines], ["bom"])
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["pipeline"], "quebrado")

    def test_trigger_validation_warnings(self) -> None:
        self._create_pipeline(
            "cron_invalido",
            'trigger:\n  type: cron\n  expression: "0 7 *"\n',
        )
        self._create_pipeline(
            "fixed_invalido",
            'trigger:\n  type: fixed\n  times: ["25:99"]\n',
        )
        pipelines, errors = registry.load_pipelines_with_errors()
        self.assertEqual(errors, [])
        by_name = {p["name"]: p for p in pipelines}
        self.assertTrue(by_name["cron_invalido"]["warnings"])
        self.assertTrue(by_name["fixed_invalido"]["warnings"])
