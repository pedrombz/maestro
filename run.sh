#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

if [ ! -d ".venv" ]; then
    echo "Criando ambiente virtual .venv..."
    python3 -m venv .venv
fi

echo "Instalando/verificando dependencias..."
.venv/bin/python -m pip install --upgrade pip >/dev/null
.venv/bin/python -m pip install -r requirements.txt

echo "Iniciando engine..."
.venv/bin/python engine.py &
ENGINE_PID=$!

cleanup() {
    echo "Encerrando engine (PID $ENGINE_PID)..."
    kill "$ENGINE_PID" 2>/dev/null || true
    wait "$ENGINE_PID" 2>/dev/null || true
}
trap cleanup EXIT INT TERM

echo "Iniciando painel Streamlit..."
.venv/bin/python -m streamlit run app.py "$@"
