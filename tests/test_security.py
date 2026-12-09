"""Testes da camada de segurança: path traversal, segredos, formula injection e SQL."""

from __future__ import annotations

import unittest
from pathlib import Path

import pandas as pd

from core import registry
from core.security import (
    redact_secrets,
    safe_resolve_under,
    sanitize_dataframe_for_export,
    sanitize_filename,
    sanitize_spreadsheet_cell,
    validate_pipeline_name,
    validate_sql_identifier,
    validate_upload_size,
)
from tests.helpers import IsolatedWorkspaceTestCase


class TestSecurityUnit(unittest.TestCase):
    """Testes unitários de core/security.py."""

    def test_validate_pipeline_name_blocks_traversal(self) -> None:
        self.assertEqual(validate_pipeline_name("classificador_retrancas"), "classificador_retrancas")
        self.assertEqual(validate_pipeline_name("etl-diario-1"), "etl-diario-1")
        for bad in ("../etc", "..\\windows", "a/b", "a b", ".hidden", ""):
            with self.assertRaises(ValueError):
                validate_pipeline_name(bad)

    def test_validate_sql_identifier_blocks_injection(self) -> None:
        self.assertEqual(validate_sql_identifier("retrancas_classificadas"), "retrancas_classificadas")
        for bad in ("vendas; DROP TABLE users;--", "1tabela", "a-b", ""):
            with self.assertRaises(ValueError):
                validate_sql_identifier(bad)

    def test_sanitize_filename_removes_paths_and_special_chars(self) -> None:
        self.assertEqual(sanitize_filename("../../evil.xlsx"), "evil.xlsx")
        self.assertEqual(sanitize_filename("C:\\Users\\x\\base (1).csv"), "base _1_.csv")
        self.assertEqual(sanitize_filename("..."), "arquivo")

    def test_validate_upload_size(self) -> None:
        validate_upload_size(1024, max_mb=1)
        with self.assertRaises(ValueError):
            validate_upload_size(2 * 1024 * 1024, max_mb=1)

    def test_redact_secrets_masks_keys_tokens_and_db_passwords(self) -> None:
        sample = (
            "Erro com chave AQ.DummyTestKey1234567890abcdefghijklmnop "
            "e AIzaSyD1234567890abcdefghijklmnop "
            "e url postgresql://admin:SuperSecret123@db.local:5432/prod "
            "e header Authorization: Bearer eyJhbGciOiJIUzI1NiJ9.abc.def "
            "e ?key=mysecretvalue123"
        )
        redacted = redact_secrets(sample)
        self.assertNotIn("AQ.DummyTest", redacted)
        self.assertNotIn("AIzaSyD123", redacted)
        self.assertNotIn("SuperSecret123", redacted)
        self.assertNotIn("eyJhbGciOi", redacted)
        self.assertNotIn("mysecretvalue123", redacted)
        self.assertIn("[REDACTED", redacted)

    def test_spreadsheet_formula_injection_sanitization(self) -> None:
        self.assertEqual(sanitize_spreadsheet_cell("=CMD|' /C calc'!A0"), "'=CMD|' /C calc'!A0")
        self.assertEqual(sanitize_spreadsheet_cell("+2+2"), "'+2+2")
        self.assertEqual(sanitize_spreadsheet_cell("@SUM(A1:A2)"), "'@SUM(A1:A2)")
        self.assertEqual(sanitize_spreadsheet_cell("ABERTURA"), "ABERTURA")
        self.assertEqual(sanitize_spreadsheet_cell(42), 42)

        df = pd.DataFrame({"retranca": ["=HYPERLINK(\"http://x\")", "NORMAL"], "min": [2, 3]})
        safe_df = sanitize_dataframe_for_export(df)
        self.assertTrue(str(safe_df.iloc[0]["retranca"]).startswith("'="))
        self.assertEqual(safe_df.iloc[1]["retranca"], "NORMAL")
        self.assertEqual(int(safe_df.iloc[0]["min"]), 2)


class TestSecurityIntegration(IsolatedWorkspaceTestCase):
    """Testes de integração de proteção contra path traversal."""

    def test_get_pipeline_rejects_path_traversal(self) -> None:
        self.assertIsNone(registry.get_pipeline("../data"))
        self.assertIsNone(registry.get_pipeline("..\\.."))

    def test_safe_resolve_under_blocks_escape(self) -> None:
        base = Path(self._tmpdir.name) / "sandbox"
        base.mkdir()
        inside = safe_resolve_under(base, base / "ok.csv")
        self.assertEqual(inside.parent, base.resolve())
        with self.assertRaises(ValueError):
            safe_resolve_under(base, base / ".." / "escape.csv")
