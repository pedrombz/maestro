"""Configurações centrais do Maestro (Orquestrador ETL)."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Carrega variáveis de ambiente do .env na raiz do projeto, se existir
load_dotenv(BASE_DIR / ".env")

_data_env = os.getenv("MAESTRO_DATA_DIR", "").strip()
DATA_DIR = (
    Path(_data_env).expanduser().resolve() if _data_env else (BASE_DIR / "data")
)
LOGS_DIR = DATA_DIR / "logs"
OUTPUT_DIR = DATA_DIR / "output"
PROCESSED_DIR = DATA_DIR / "processed"
FAILED_DIR = DATA_DIR / "failed"

_inbox_env = os.getenv("INBOX_DIR", "").strip()
if _inbox_env:
    _inbox_path = Path(_inbox_env).expanduser()
    INBOX_DIR = _inbox_path if _inbox_path.is_absolute() else (BASE_DIR / _inbox_path).resolve()
else:
    INBOX_DIR = DATA_DIR / "inbox"

_pipelines_env = os.getenv("MAESTRO_PIPELINES_DIR", "").strip()
PIPELINES_DIR = (
    Path(_pipelines_env).expanduser().resolve()
    if _pipelines_env
    else (BASE_DIR / "pipelines")
)
DB_PATH = DATA_DIR / "maestro.db"

TARGET_DB_URL = os.getenv("TARGET_DB_URL", "").strip()
MAX_WORKERS = max(1, int(os.getenv("MAX_WORKERS", "4")))
FILE_POLL_SECONDS = max(1, int(os.getenv("FILE_POLL_SECONDS", "10")))
MAX_UPLOAD_MB = max(1, int(os.getenv("MAX_UPLOAD_MB", "25")))
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"


def ensure_dirs() -> None:
    """Garante que todas as pastas necessárias existam."""
    for folder in (
        DATA_DIR,
        LOGS_DIR,
        OUTPUT_DIR,
        PROCESSED_DIR,
        FAILED_DIR,
        INBOX_DIR,
        PIPELINES_DIR,
    ):
        folder.mkdir(parents=True, exist_ok=True)


ensure_dirs()
