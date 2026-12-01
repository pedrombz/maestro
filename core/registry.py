"""Descoberta e carregamento de configurações dos pipelines."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

import config

DEFAULTS: dict[str, Any] = {
    "description": "",
    "enabled": True,
    "timeout": 600,
    "retries": 0,
    "retry_delay": 30,
    "trigger": {"type": "manual"},
    "params": {},
}


def _merge_config(raw: dict[str, Any], name: str, folder: Path) -> dict[str, Any]:
    """Mescla o config.yaml do pipeline com os valores padrão."""
    cfg = deepcopy(DEFAULTS)
    for key in ("description", "enabled", "timeout", "retries", "retry_delay"):
        if key in raw and raw[key] is not None:
            cfg[key] = raw[key]

    if isinstance(raw.get("trigger"), dict):
        cfg["trigger"] = deepcopy(raw["trigger"])
        cfg["trigger"].setdefault("type", "manual")

    if isinstance(raw.get("params"), dict):
        cfg["params"] = deepcopy(raw["params"])

    cfg["name"] = name
    cfg["path"] = folder
    return cfg


def load_pipelines() -> list[dict[str, Any]]:
    """Varre pipelines/*/ com config.yaml e pipeline.py e retorna lista ordenada."""
    if not config.PIPELINES_DIR.exists():
        return []

    pipelines: list[dict[str, Any]] = []
    for folder in sorted(config.PIPELINES_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir():
            continue
        config_file = folder / "config.yaml"
        script_file = folder / "pipeline.py"
        if not (config_file.is_file() and script_file.is_file()):
            continue

        with config_file.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh) or {}
        if not isinstance(raw, dict):
            raw = {}

        pipelines.append(_merge_config(raw, folder.name, folder))

    return pipelines


def get_pipeline(name: str) -> dict[str, Any] | None:
    """Retorna a configuração de um pipeline específico pelo nome da pasta."""
    folder = config.PIPELINES_DIR / name
    config_file = folder / "config.yaml"
    script_file = folder / "pipeline.py"
    if not (folder.is_dir() and config_file.is_file() and script_file.is_file()):
        return None

    with config_file.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    if not isinstance(raw, dict):
        raw = {}

    return _merge_config(raw, folder.name, folder)
