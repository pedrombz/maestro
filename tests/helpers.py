"""Utilitários de isolamento de diretórios temporários para os testes."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import config
from core import db


class IsolatedWorkspaceTestCase(unittest.TestCase):
    """Base de testes com diretórios e SQLite isolados em pasta temporária."""

    def setUp(self) -> None:
        super().setUp()
        self._tmpdir = tempfile.TemporaryDirectory()
        root = Path(self._tmpdir.name)
        self.data_dir = root / "data"
        self.pipelines_dir = root / "pipelines"
        self.pipelines_dir.mkdir(parents=True, exist_ok=True)

        self._patches = [
            patch.dict(
                os.environ,
                {
                    "MAESTRO_DATA_DIR": str(self.data_dir),
                    "MAESTRO_PIPELINES_DIR": str(self.pipelines_dir),
                    "TARGET_DB_URL": "",
                },
            ),
            patch.object(config, "DATA_DIR", self.data_dir),
            patch.object(config, "LOGS_DIR", self.data_dir / "logs"),
            patch.object(config, "OUTPUT_DIR", self.data_dir / "output"),
            patch.object(config, "PROCESSED_DIR", self.data_dir / "processed"),
            patch.object(config, "FAILED_DIR", self.data_dir / "failed"),
            patch.object(config, "INBOX_DIR", self.data_dir / "inbox"),
            patch.object(config, "PIPELINES_DIR", self.pipelines_dir),
            patch.object(config, "DB_PATH", self.data_dir / "maestro.db"),
            patch.object(config, "TARGET_DB_URL", ""),
        ]
        for p in self._patches:
            p.start()

        config.ensure_dirs()
        db.init_db()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        self._tmpdir.cleanup()
        super().tearDown()
