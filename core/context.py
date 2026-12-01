"""Contexto de execução fornecido a cada pipeline."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine

import config


class Context:
    """Objeto passado para `run(ctx)` com caminhos, parâmetros, log e banco.

    Importante: para garantir rollback automático em caso de erro ao gravar no
    banco de destino, utilize sempre um bloco transacional:

        with ctx.engine.begin() as conn:
            df.to_sql("tabela", conn, if_exists="append", index=False)
    """

    def __init__(
        self,
        pipeline: str,
        run_id: int,
        input_file: str | Path | None = None,
        params: dict[str, Any] | None = None,
    ) -> None:
        self.pipeline = pipeline
        self.run_id = run_id
        self.input_file: Path | None = Path(input_file) if input_file else None
        self.output_dir: Path = config.OUTPUT_DIR / pipeline
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.params: dict[str, Any] = dict(params or {})
        self._engine: Engine | None = None

    def log(self, msg: Any) -> None:
        """Imprime mensagem com carimbo de hora e flush imediato para o log."""
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        print(f"[{ts}] {msg}", flush=True)

    @property
    def has_db(self) -> bool:
        """Indica se TARGET_DB_URL está configurada no ambiente."""
        return bool(config.TARGET_DB_URL)

    @property
    def engine(self) -> Engine:
        """Retorna Engine SQLAlchemy lazy para TARGET_DB_URL.

        Use `with ctx.engine.begin() as conn:` para garantir commit/rollback
        automático nas operações de escrita.
        """
        if not config.TARGET_DB_URL:
            raise RuntimeError(
                "TARGET_DB_URL não está configurada. Defina a variável no arquivo .env."
            )
        if self._engine is None:
            self._engine = create_engine(config.TARGET_DB_URL, pool_pre_ping=True)
        return self._engine
