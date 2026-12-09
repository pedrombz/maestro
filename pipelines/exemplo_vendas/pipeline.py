"""Pipeline de exemplo: tratamento de arquivos de vendas (CSV/XLSX)."""

from __future__ import annotations

import pandas as pd

from core.context import Context
from core.security import safe_resolve_under, sanitize_filename, validate_sql_identifier

REQUIRED_COLUMNS = {"id", "data", "valor"}


def _read_csv_with_fallback(path, sep: str) -> pd.DataFrame:
    """Lê CSV tentando UTF-8 (com BOM) e fazendo fallback para cp1252."""
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return pd.read_csv(path, sep=sep, encoding=encoding)
        except UnicodeDecodeError:
            continue
    return pd.read_csv(path, sep=sep, encoding="latin-1")


def _read_input(path) -> pd.DataFrame:
    """Lê arquivo CSV ou Excel preservando strings vazias como nulos."""
    suffix = path.suffix.lower()
    if suffix == ".csv":
        # Tenta vírgula e, se resultar em coluna única, tenta ponto e vírgula
        df = _read_csv_with_fallback(path, sep=",")
        if len(df.columns) == 1 and ";" in str(df.columns[0]):
            df = _read_csv_with_fallback(path, sep=";")
        return df
    if suffix in {".xlsx", ".xls"}:
        return pd.read_excel(path, engine="openpyxl")
    raise ValueError(
        f"Formato não suportado '{suffix}'. Envie um arquivo .csv ou .xlsx."
    )


def run(ctx: Context) -> None:
    if ctx.input_file is None:
        raise ValueError(
            "Nenhum arquivo de entrada informado. Envie um arquivo pela pasta inbox ou painel."
        )

    ctx.log(f"Lendo arquivo: {ctx.input_file}")
    df = _read_input(ctx.input_file)
    df.columns = [str(col).strip().lower() for col in df.columns]

    missing = sorted(REQUIRED_COLUMNS - set(df.columns))
    if missing:
        raise ValueError(
            f"Colunas obrigatórias ausentes no arquivo: {', '.join(missing)}"
        )

    initial_rows = len(df)
    df = df.dropna(subset=["id", "data", "valor"]).copy()
    after_nulls = len(df)
    ctx.log(f"Linhas lidas: {initial_rows} | Após remoção de nulos: {after_nulls}")

    if df.empty:
        raise ValueError("Nenhum registro válido restou após remoção de valores nulos.")

    # Converte e valida tipos
    parsed_id = pd.to_numeric(df["id"], errors="coerce")
    if parsed_id.isna().any() or (parsed_id % 1 != 0).any():
        raise ValueError("Valores inválidos encontrados na coluna 'id'.")
    df["id"] = parsed_id.astype(int)

    parsed_date = pd.to_datetime(df["data"], errors="coerce")
    if parsed_date.isna().any():
        raise ValueError("Valores inválidos encontrados na coluna 'data'.")
    df["data"] = parsed_date.dt.strftime("%Y-%m-%d")

    raw_valor = df["valor"]
    if not pd.api.types.is_numeric_dtype(raw_valor):
        raw_valor = raw_valor.astype(str).str.replace(",", ".", regex=False)
    parsed_valor = pd.to_numeric(raw_valor, errors="coerce")
    if parsed_valor.isna().any() or (parsed_valor < 0).any():
        raise ValueError("Valores inválidos ou negativos encontrados na coluna 'valor'.")
    df["valor"] = parsed_valor.astype(float)

    before_dedup = len(df)
    df = df.drop_duplicates(subset=["id"], keep="first").copy()
    ctx.log(
        f"Duplicados removidos por id: {before_dedup - len(df)} | "
        f"Total final: {len(df)} registros"
    )

    safe_stem = sanitize_filename(ctx.input_file.stem, fallback="vendas")
    out_path = safe_resolve_under(ctx.output_dir, ctx.output_dir / f"{safe_stem}_tratado.csv")
    df.to_csv(out_path, index=False, encoding="utf-8")
    ctx.log(f"Arquivo tratado salvo em: {out_path}")

    tabela = validate_sql_identifier(str(ctx.params.get("tabela_destino") or "vendas"))
    if ctx.has_db:
        ctx.log(f"Gravando {len(df)} registros na tabela '{tabela}'...")
        with ctx.engine.begin() as conn:
            df.to_sql(tabela, conn, if_exists="append", index=False)
        ctx.log("Gravação no banco concluída com sucesso.")
    else:
        ctx.log("TARGET_DB_URL não configurada; etapa de gravação no banco pulada.")
