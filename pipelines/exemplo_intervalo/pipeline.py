"""Pipeline de demonstração executado por intervalo a cada 1 minuto."""

from __future__ import annotations

import random
import time

from core.context import Context


def run(ctx: Context) -> None:
    espera = round(random.uniform(1.0, 3.0), 2)
    ctx.log(f"Iniciando execução de exemplo_intervalo (simulação de {espera}s)...")
    time.sleep(espera)
    ctx.log("Execução de exemplo_intervalo concluída.")
