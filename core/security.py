"""Utilitários de segurança do Maestro: validação de caminhos, segredos e planilhas."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pandas as pd

_PIPELINE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_SQL_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
_UNSAFE_FILENAME_CHARS_RE = re.compile(r"[^A-Za-z0-9._ -]+")

# Padrões de credenciais/tokens para mascaramento automático em logs e alertas
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Chaves Google AI Studio / Vertex Express (AIza..., AQ....)
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z\-_.]{20,}\b"), "[REDACTED_API_KEY]"),
    # Chaves OpenAI / genéricas sk-...
    (re.compile(r"\bsk-[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    # Tokens Bearer (antes do cabeçalho Authorization para não deixar o token exposto)
    (
        re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
        r"\1[REDACTED]",
    ),
    # Cabeçalhos / parâmetros de autenticação em URLs ou mensagens
    (
        re.compile(r"(?i)(x-goog-api-key|authorization)\s*[:=]\s*(?:Bearer\s+)?([^\s,'\";}]+)"),
        r"\1=[REDACTED]",
    ),
    (
        re.compile(r"(?i)([?&](?:key|api_key|token|password|secret)=)([^&\s'\"]+)"),
        r"\1[REDACTED]",
    ),
    # Credenciais em URLs de banco (scheme://user:password@host)
    (
        re.compile(r"([a-zA-Z][a-zA-Z0-9+.\-]*://[^:@/\s]+:)([^@/\s]+)(@)"),
        r"\1[REDACTED]\3",
    ),
)

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def validate_pipeline_name(name: str) -> str:
    """Valida nome de pasta de pipeline impedindo path traversal."""
    cleaned = str(name or "").strip()
    if not _PIPELINE_NAME_RE.match(cleaned):
        raise ValueError(
            f"Nome de pipeline inválido: '{name}'. Use apenas letras, números, '_' e '-'."
        )
    return cleaned


def validate_sql_identifier(name: str) -> str:
    """Valida identificador de tabela SQL para evitar nomes malformados ou injeção."""
    cleaned = str(name or "").strip()
    if not _SQL_IDENT_RE.match(cleaned):
        raise ValueError(
            f"Nome de tabela SQL inválido: '{name}'. Use apenas letras, números e '_'."
        )
    return cleaned


def safe_resolve_under(base_dir: Path, target: Path) -> Path:
    """Garante que `target` permaneça estritamente dentro de `base_dir`."""
    resolved_base = base_dir.resolve()
    resolved_target = target.resolve()
    try:
        resolved_target.relative_to(resolved_base)
    except ValueError as exc:
        raise ValueError(
            f"Caminho fora do diretório permitido: '{target}'."
        ) from exc
    return resolved_target


def sanitize_filename(filename: str, *, fallback: str = "arquivo") -> str:
    """Remove diretórios, caracteres perigosos e pontos iniciais de nomes de arquivo."""
    raw = str(filename or "").replace("\\", "/").split("/")[-1]
    cleaned = _UNSAFE_FILENAME_CHARS_RE.sub("_", raw).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:180]


def validate_upload_size(size_bytes: int, max_mb: int) -> None:
    """Valida o tamanho máximo permitido para uploads de arquivo."""
    limit_bytes = max(1, int(max_mb)) * 1024 * 1024
    if size_bytes > limit_bytes:
        size_mb = size_bytes / (1024 * 1024)
        raise ValueError(
            f"Arquivo excede o limite de {max_mb} MB (tamanho enviado: {size_mb:.1f} MB)."
        )


def redact_secrets(text: str | None) -> str:
    """Mascara chaves de API, tokens Bearer e senhas em strings de log/erro/alerta."""
    if not text:
        return ""
    result = str(text)
    for pattern, replacement in _SECRET_PATTERNS:
        result = pattern.sub(replacement, result)
    return result


def sanitize_spreadsheet_cell(value: Any) -> Any:
    """Neutraliza possível formula injection em células de texto para Excel/CSV."""
    if not isinstance(value, str) or not value:
        return value
    if value[0] in _FORMULA_PREFIXES:
        return f"'{value}"
    return value


def sanitize_dataframe_for_export(df: pd.DataFrame) -> pd.DataFrame:
    """Retorna cópia do DataFrame com strings protegidas contra formula injection."""
    out = df.copy()
    for col in out.columns:
        if out[col].dtype == object or pd.api.types.is_string_dtype(out[col]):
            out[col] = out[col].map(sanitize_spreadsheet_cell)
    return out
