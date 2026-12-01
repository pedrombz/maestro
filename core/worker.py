"""Worker isolado executado em subprocesso: python -m core.worker <pipeline> <run_id> <arquivo|''>."""

from __future__ import annotations

import importlib.util
import sys
import traceback
from pathlib import Path

import config
from core import registry
from core.context import Context


def _configure_stdio() -> None:
    """Garante saída UTF-8 no stdout e stderr mesmo no Windows."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def _load_pipeline_module(script_path: Path, pipeline_name: str):
    """Importa dinamicamente o arquivo pipeline.py do pipeline informado."""
    module_name = f"pipeline_{pipeline_name}"
    spec = importlib.util.spec_from_file_location(module_name, script_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"Não foi possível carregar o módulo: {script_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    _configure_stdio()

    if len(sys.argv) < 4:
        print(
            "Uso: python -m core.worker <pipeline> <run_id> <arquivo|''>",
            file=sys.stderr,
        )
        return 2

    pipeline_name = sys.argv[1]
    run_id = int(sys.argv[2])
    raw_file = sys.argv[3].strip()
    input_file = raw_file if raw_file else None

    try:
        cfg = registry.get_pipeline(pipeline_name)
        if cfg is None:
            raise FileNotFoundError(
                f"Pipeline '{pipeline_name}' não encontrado em {config.PIPELINES_DIR}"
            )

        script_path = Path(cfg["path"]) / "pipeline.py"
        module = _load_pipeline_module(script_path, pipeline_name)
        run_fn = getattr(module, "run", None)
        if not callable(run_fn):
            raise AttributeError(
                f"O arquivo {script_path} precisa definir uma função 'run(ctx)'."
            )

        ctx = Context(
            pipeline=pipeline_name,
            run_id=run_id,
            input_file=input_file,
            params=cfg.get("params"),
        )
        run_fn(ctx)
        return 0
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
