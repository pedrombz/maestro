"""Descoberta, carregamento e validação de configurações dos pipelines."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

import config
from core.security import safe_resolve_under, validate_pipeline_name

VALID_TRIGGER_TYPES = frozenset(
    {"manual", "interval", "cron", "fixed", "file", "after"}
)

DEFAULTS: dict[str, Any] = {
    "description": "",
    "enabled": True,
    "timeout": 600,
    "retries": 0,
    "retry_delay": 30,
    "trigger": {"type": "manual"},
    "params": {},
}


def _to_int(value: Any, default: int, *, minimum: int = 0) -> int:
    """Converte valor numérico para inteiro respeitando limite mínimo."""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, parsed)


def validate_config(cfg: dict[str, Any]) -> list[str]:
    """Valida campos operacionais e gatilho de um pipeline, retornando avisos."""
    warnings: list[str] = []
    trig = cfg.get("trigger", {})
    ttype = str(trig.get("type", "manual")).lower()

    if ttype not in VALID_TRIGGER_TYPES:
        warnings.append(
            f"Tipo de gatilho desconhecido: '{ttype}'. "
            f"Esperado: {', '.join(sorted(VALID_TRIGGER_TYPES))}."
        )
    elif ttype == "cron":
        expr = str(trig.get("expression", "")).strip()
        if not expr:
            warnings.append("Gatilho 'cron' exige o campo 'expression'.")
        elif len(expr.split()) != 5:
            warnings.append(
                f"Expressão cron '{expr}' deve conter 5 campos (ex: '0 7 * * 1-5')."
            )
    elif ttype == "fixed":
        times = trig.get("times")
        if not isinstance(times, list) or not times:
            warnings.append("Gatilho 'fixed' exige uma lista não vazia em 'times'.")
        else:
            for item in times:
                parts = str(item).strip().split(":", 1)
                if len(parts) != 2:
                    warnings.append(f"Horário inválido em 'fixed': '{item}'.")
                    continue
                try:
                    h, m = int(parts[0]), int(parts[1])
                    if not (0 <= h <= 23 and 0 <= m <= 59):
                        warnings.append(f"Horário fora da faixa em 'fixed': '{item}'.")
                except ValueError:
                    warnings.append(f"Horário inválido em 'fixed': '{item}'.")
    elif ttype == "after" and not str(trig.get("pipeline", "")).strip():
        warnings.append("Gatilho 'after' exige o campo 'pipeline'.")

    return warnings


def _merge_config(
    raw: dict[str, Any], name: str, folder: Path, config_file: Path
) -> dict[str, Any]:
    """Mescla o config.yaml do pipeline com os valores padrão."""
    cfg = deepcopy(DEFAULTS)
    if "description" in raw and raw["description"] is not None:
        cfg["description"] = str(raw["description"])
    if "enabled" in raw and raw["enabled"] is not None:
        cfg["enabled"] = bool(raw["enabled"])
    cfg["timeout"] = _to_int(raw.get("timeout"), DEFAULTS["timeout"], minimum=1)
    cfg["retries"] = _to_int(raw.get("retries"), DEFAULTS["retries"], minimum=0)
    cfg["retry_delay"] = _to_int(
        raw.get("retry_delay"), DEFAULTS["retry_delay"], minimum=0
    )

    if isinstance(raw.get("trigger"), dict):
        cfg["trigger"] = deepcopy(raw["trigger"])
        cfg["trigger"].setdefault("type", "manual")

    if isinstance(raw.get("params"), dict):
        cfg["params"] = deepcopy(raw["params"])

    cfg["name"] = name
    cfg["path"] = folder
    try:
        cfg["config_mtime"] = config_file.stat().st_mtime
    except OSError:
        cfg["config_mtime"] = 0.0
    cfg["warnings"] = validate_config(cfg)
    return cfg


def _read_pipeline_folder(folder: Path) -> tuple[dict[str, Any] | None, str | None]:
    """Carrega uma pasta de pipeline com segurança, retornando (cfg, erro)."""
    config_file = folder / "config.yaml"
    script_file = folder / "pipeline.py"
    if not (folder.is_dir() and config_file.is_file() and script_file.is_file()):
        return None, None

    try:
        with config_file.open("r", encoding="utf-8") as fh:
            raw = yaml.safe_load(fh)
    except (yaml.YAMLError, OSError) as exc:
        return None, f"Erro ao ler `{config_file.name}`: {exc}"

    if raw is None:
        raw = {}
    elif not isinstance(raw, dict):
        return None, f"`{config_file.name}` precisa conter um mapeamento YAML (chave: valor)."

    return _merge_config(raw, folder.name, folder, config_file), None


def load_pipelines_with_errors() -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Varre pipelines/*/ retornando (pipelines_validos, erros_de_config)."""
    if not config.PIPELINES_DIR.exists():
        return [], []

    pipelines: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []

    for folder in sorted(config.PIPELINES_DIR.iterdir(), key=lambda p: p.name.lower()):
        if not folder.is_dir():
            continue
        cfg, err = _read_pipeline_folder(folder)
        if err:
            errors.append({"pipeline": folder.name, "error": err})
        elif cfg is not None:
            pipelines.append(cfg)

    return pipelines, errors


def load_pipelines() -> list[dict[str, Any]]:
    """Varre pipelines/*/ com config.yaml e pipeline.py e retorna lista ordenada."""
    pipelines, _ = load_pipelines_with_errors()
    return pipelines


def get_pipeline(name: str) -> dict[str, Any] | None:
    """Retorna a configuração de um pipeline específico pelo nome da pasta."""
    try:
        safe_name = validate_pipeline_name(name)
        folder = safe_resolve_under(config.PIPELINES_DIR, config.PIPELINES_DIR / safe_name)
    except ValueError:
        return None
    cfg, _ = _read_pipeline_folder(folder)
    return cfg
