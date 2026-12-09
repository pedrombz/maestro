"""Agente de classificação temática de retrancas de telejornais (Ceará).

Implementa um fluxo em estágios:
1. Leitura de planilhas CSV/Excel e agrupamento de linhas consecutivas em blocos
   (calculando duração em minutos e retrancas vizinhas antes/depois).
2. Fast-path determinístico para elementos puramente estruturais (ABERTURA,
   BREAK, DESTAQUES!, MERCHAN, ENCERRAMENTO).
3. Classificação em lotes via Google Gemini API com saída JSON estruturada
   (responseSchema) e continuidade de pauta_id entre lotes.
4. Segunda passada de revisão automática para itens de baixa confiança (< 0.7)
   ou pendentes, utilizando contexto expandido das classificações vizinhas.
5. Consolidação de volta na base linha a linha e geração de arquivos Excel/CSV.
"""

from __future__ import annotations

import io
import json
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import pandas as pd
import requests
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

import config
from core.security import redact_secrets, sanitize_dataframe_for_export

PROMPT_CLASSIFICACAO = """
Você é um analista de conteúdo de telejornais locais do Ceará. Sua tarefa é classificar
retrancas (títulos das matérias exibidas na tela) por tema.

## Entrada
Você receberá uma lista JSON de blocos. Cada bloco tem:
- id: identificador do bloco (devolva igual)
- programa: nome do programa (ex.: BARRA, JORNAL JANGADEIRO)
- retranca: título exibido na tela
- minutos: quantos minutos seguidos a retranca ficou no ar
- antes / depois: retrancas vizinhas (até 2 de cada lado) no mesmo programa e dia
- trecho: transcrição do áudio do bloco (pode não existir)

## Categorias permitidas (use EXATAMENTE estes nomes)
- Segurança: crimes, polícia, tráfico, prisões, operações, confrontos, homicídios,
  furtos e roubos, ameaças, violência doméstica
- Trânsito: acidentes, atropelamentos, vias bloqueadas, infrações, obras que afetam o tráfego
- Saúde: doenças, hospitais, tratamentos, campanhas, pedidos de ajuda para tratamento
- Serviço: problemas urbanos e de infraestrutura (ruas, esgoto, iluminação, transporte
  público, água, energia), utilidade pública
- Economia: preços, emprego, comércio, impostos, benefícios, mercado
- Política: governos, prefeituras, eleições, Câmara, Assembleia, decisões públicas
- Esportes
- Educação
- Clima: chuva, calor, previsão, enchentes
- Cultura e Entretenimento: shows, eventos, artistas, festas
- Comportamento e Curiosidades: histórias inusitadas, virais, comportamento
- Estrutura: ABERTURA, DESTAQUES, ENCERRAMENTO e vinhetas/chamadas sem conteúdo
  noticioso
- Break: intervalos comerciais (BREAK, INTERVALO, COMERCIAL)
- Merchan: ações comerciais, merchandising, patrocínios e oferecimentos
- Outros: use somente se nenhuma das anteriores servir

## Subcategoria
Dê uma subcategoria curta (1 a 3 palavras) que detalhe o tema. Exemplos:
- Segurança: Tráfico de drogas, Homicídio, Furto, Roubo, Confronto policial, Armas,
  Violência contra a mulher, Ameaça, Operação policial
- Trânsito: Acidente fatal, Acidente, Atropelamento, Via bloqueada
- Serviço: Infraestrutura, Transporte público, Saneamento
Para as demais categorias, crie a subcategoria mais simples e consistente possível.
Reaproveite os mesmos nomes sempre que o tema for o mesmo.

## Regras de decisão
1. Classifique pelo TEMA CENTRAL da matéria, não por palavras soltas do título.
   Ex.: "Homem busca respostas após companheiro ser impedido de usar passe-livre em
   topic e acaba agredido" é Serviço / Transporte público, não Segurança.
2. Use o contexto (programa, vizinhas, trecho) para desambiguar. Se existir trecho,
   ele pesa mais do que o título.
3. Retranca que continua a matéria anterior (ex.: pedido de PIX, "coletiva", "mais
   detalhes") herda o tema da matéria que ela continua.
4. Matéria que cruza temas: escolha o tema do fato principal.
   Ex.: acidente com morte é Trânsito; confronto com morte feito pela polícia é Segurança.
5. Retranca de abertura, destaques ou encerramento é sempre Estrutura (subcategoria
   "Vinheta"). Intervalo comercial é sempre Break (subcategoria "Break"). Merchandising,
   patrocínio ou oferecimento é sempre Merchan (subcategoria "Merchan").
6. Pauta: dê o mesmo "pauta_id" a retrancas que tratam da MESMA história no mesmo
   programa e dia, mesmo com títulos diferentes. Use um slug curto em minúsculas,
   sem acentos, com hífens (ex.: "aerotrafico-pista-clandestina"). Para Estrutura,
   use "estrutura"; para Break, use "break"; para Merchan, use "merchan".
7. Não invente fatos. Se o título e o contexto não bastarem, use "Outros" com
   confiança baixa.
8. Ignore dados pessoais que apareçam na retranca (nomes, CPF, chaves PIX); eles não
   influenciam o tema.

## Exemplos
- "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA"
  -> Segurança / Violência contra a mulher / pauta: mulheres-atacadas-pm-folga
- "TOP GANGUE: TRAFICANTE DE SÃO PAULO É PRESO EM OPERAÇÃO QUE FLAGROU AERONAVES"
  -> Segurança / Tráfico de drogas / pauta: aerotrafico-pista-clandestina
- "COLETIVA: MAIS DETALHES SOBRE AÇÃO DA POLÍCIA CIVIL..." (vizinha de aerotráfico)
  -> Segurança / Tráfico de drogas / pauta: aerotrafico-pista-clandestina
- "TRISTEZA GERAL: DENTISTA MORRE EM GRAVE ACIDENTE ENTRE CARRO E CAMINHÃO"
  -> Trânsito / Acidente fatal / pauta: dentista-acidente-caminhao
- "CHAMA O BARRA: CADÊ A RUA QUE EXISTIA AQUI?"
  -> Serviço / Infraestrutura / pauta: chama-o-barra-rua-sumida
- "MÃE DE JOVEM COM PARALISIA CEREBRAL PRECISA DE AJUDA..."
  -> Saúde / Pedido de ajuda / pauta: mae-paralisia-cerebral
- "MERCHAN MAGALU"
  -> Merchan / Merchan / pauta: merchan
- "BREAK"
  -> Break / Break / pauta: break
- "ABERTURA"
  -> Estrutura / Vinheta / pauta: estrutura

## Saída
Responda APENAS com um array JSON, sem texto antes ou depois e sem markdown:
[{"id": 0, "categoria": "...", "subcategoria": "...", "pauta_id": "...", "confianca": 0.0}]
- Devolva um objeto para cada bloco recebido, com o mesmo id.
- confianca vai de 0 a 1 (use abaixo de 0.7 quando houver dúvida real).

## Blocos a classificar
"""

CATEGORIAS_PERMITIDAS: tuple[str, ...] = (
    "Segurança",
    "Trânsito",
    "Saúde",
    "Serviço",
    "Economia",
    "Política",
    "Esportes",
    "Educação",
    "Clima",
    "Cultura e Entretenimento",
    "Comportamento e Curiosidades",
    "Estrutura",
    "Break",
    "Merchan",
    "Outros",
)

CATEGORIAS_NAO_EDITORIAIS: frozenset[str] = frozenset({"Estrutura", "Break", "Merchan"})

GEMINI_MODELS: tuple[str, ...] = (
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-pro-preview",
)

DEFAULT_LOW_CONFIDENCE_THRESHOLD = 0.7
DEFAULT_BATCH_SIZE = 35
DEFAULT_NEIGHBOR_WINDOW = 2

_VINHETA_EXACT = {
    "ABERTURA",
    "ENCERRAMENTO",
    "DESTAQUE",
    "DESTAQUES",
    "VINHETA",
    "ESCALADA",
    "ESCALADA DE DESTAQUES",
    "MANCHETES",
    "PASSAGEM DE BLOCO",
    "FIM",
}

_BREAK_EXACT = {
    "BREAK",
    "INTERVALO",
    "COMERCIAL",
    "INTERVALO COMERCIAL",
    "BREAK COMERCIAL",
}

_MERCHAN_PREFIXES = (
    "MERCHAN",
    "MERCHANDISING",
    "PATROCINIO",
    "OFERECIMENTO",
    "PUBLIEDITORIAL",
    "APOIO CULTURAL",
)

_BREAK_PREFIX_RE = re.compile(r"^(?:BREAK|INTERVALO|COMERCIAL)\s*(?:#|\d+|[IVX]+)?$")


def _strip_accents(text: str) -> str:
    """Remove acentos mantendo caracteres ASCII."""
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in normalized if not unicodedata.combining(ch))


def _norm_key(text: str) -> str:
    """Normaliza texto para comparação insensível a acento/caixa/espaços extras."""
    cleaned = re.sub(r"\s+", " ", _strip_accents(text).strip().lower())
    return cleaned


_CATEGORIA_MAP: dict[str, str] = {_norm_key(cat): cat for cat in CATEGORIAS_PERMITIDAS}


def normalize_categoria(value: Any) -> tuple[str, bool]:
    """Normaliza categoria para o conjunto permitido.

    Retorna ``(categoria_canonica, valida)``.
    """
    raw = str(value or "").strip()
    if not raw:
        return "Outros", False
    matched = _CATEGORIA_MAP.get(_norm_key(raw))
    if matched is not None:
        return matched, True
    return "Outros", False


def slugify_pauta(value: Any, categoria: str) -> str:
    """Normaliza pauta_id para slug curto em minúsculas, sem acentos, com hífens."""
    if categoria == "Estrutura":
        return "estrutura"
    if categoria == "Break":
        return "break"
    if categoria == "Merchan":
        return "merchan"
    raw = _strip_accents(str(value or "").strip().lower())
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    if not slug:
        return "sem-pauta"
    return slug[:64].rstrip("-")


def _clean_text(value: Any) -> str:
    """Converte célula de planilha em texto limpo (ou string vazia para nulos)."""
    if value is None:
        return ""
    if isinstance(value, float) and pd.isna(value):
        return ""
    if pd.isna(value):
        return ""
    text = str(value).strip()
    if text.lower() in {"nan", "none", "nat"}:
        return ""
    return re.sub(r"\s+", " ", text)


def classify_structural_fast_path(retranca: str) -> dict[str, Any] | None:
    """Identifica retrancas puramente estruturais sem chamar o LLM.

    Apenas casos inequívocos (sem conteúdo noticioso após dois-pontos) entram
    no fast-path; chamadas editoriais como "AINDA HOJE: ..." seguem para o LLM.
    """
    base = _strip_accents(retranca).upper().strip()
    compact = re.sub(r"\s+", " ", base)
    no_punct = compact.rstrip(" !?.:;-–—")

    if no_punct in _VINHETA_EXACT:
        return {
            "categoria": "Estrutura",
            "subcategoria": "Vinheta",
            "pauta_id": "estrutura",
            "confianca": 1.0,
        }

    if no_punct in _BREAK_EXACT or _BREAK_PREFIX_RE.match(no_punct):
        return {
            "categoria": "Break",
            "subcategoria": "Break",
            "pauta_id": "break",
            "confianca": 1.0,
        }

    for prefix in _MERCHAN_PREFIXES:
        if no_punct == prefix or no_punct.startswith(f"{prefix} ") or no_punct.startswith(f"{prefix}:") or no_punct.startswith(f"{prefix}-"):
            return {
                "categoria": "Merchan",
                "subcategoria": "Merchan",
                "pauta_id": "merchan",
                "confianca": 1.0,
            }

    return None


@dataclass
class RetrancaBlock:
    """Bloco consecutivo de uma mesma retranca (com duração em minutos e vizinhas)."""

    id: int
    programa: str
    retranca: str
    minutos: int
    row_indices: list[int]
    data: str = ""
    antes: list[str] = field(default_factory=list)
    depois: list[str] = field(default_factory=list)
    trecho: str | None = None

    def to_prompt_dict(self) -> dict[str, Any]:
        """Serializa no formato esperado pelo PROMPT_CLASSIFICACAO."""
        payload: dict[str, Any] = {
            "id": self.id,
            "programa": self.programa,
            "retranca": self.retranca,
            "minutos": self.minutos,
            "antes": self.antes,
            "depois": self.depois,
        }
        if self.trecho:
            payload["trecho"] = self.trecho
        return payload


@dataclass
class ClassificationResult:
    """Resultado completo da classificação de uma base."""

    df_rows: pd.DataFrame
    df_blocks: pd.DataFrame
    df_summary: pd.DataFrame
    stats: dict[str, Any]


ProgressCallback = Callable[[str, str, float], None]


class LLMClient(Protocol):
    """Protocolo mínimo para clientes de classificação em lote."""

    def classify_prompt(self, prompt_text: str) -> list[dict[str, Any]]:
        """Envia prompt e retorna lista de objetos JSON classificados."""


def list_excel_sheets(source: Path | bytes, filename: str) -> list[str]:
    """Lista nomes das abas de um arquivo Excel (ou lista vazia para CSV)."""
    suffix = Path(filename).suffix.lower()
    if suffix not in {".xlsx", ".xls", ".xlsm"}:
        return []
    handle: Path | io.BytesIO = (
        io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else Path(source)
    )
    with pd.ExcelFile(handle, engine="openpyxl") as excel_file:
        return [str(name) for name in excel_file.sheet_names]


def _read_csv_bytes_or_path(source: Path | bytes, sep: str) -> pd.DataFrame:
    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            handle: Path | io.BytesIO = (
                io.BytesIO(source)
                if isinstance(source, (bytes, bytearray))
                else Path(source)
            )
            return pd.read_csv(handle, sep=sep, encoding=encoding)
        except UnicodeDecodeError:
            continue
    handle = io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else Path(source)
    return pd.read_csv(handle, sep=sep, encoding="latin-1")


def read_table(
    source: Path | bytes,
    filename: str,
    *,
    sheet_name: str | int = 0,
) -> pd.DataFrame:
    """Lê base tabular CSV ou Excel preservando a ordem original das linhas."""
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        df = _read_csv_bytes_or_path(source, sep=",")
        if len(df.columns) == 1 and ";" in str(df.columns[0]):
            df = _read_csv_bytes_or_path(source, sep=";")
        return df
    if suffix in {".xlsx", ".xls", ".xlsm"}:
        handle: Path | io.BytesIO = (
            io.BytesIO(source)
            if isinstance(source, (bytes, bytearray))
            else Path(source)
        )
        return pd.read_excel(handle, sheet_name=sheet_name, engine="openpyxl")
    raise ValueError(
        f"Formato não suportado '{suffix}'. Use arquivos .xlsx, .xls ou .csv."
    )


def detect_retranca_column(df: pd.DataFrame) -> str:
    """Detecta automaticamente a coluna principal de retrancas."""
    cols = [str(c) for c in df.columns]
    if not cols:
        raise ValueError("A planilha não possui colunas.")
    if len(cols) == 1:
        return cols[0]

    keywords = (
        "retranca",
        "conteudo",
        "titulo",
        "materia",
        "texto",
        "pauta",
        "gc",
        "tarja",
    )
    for col in cols:
        norm = _norm_key(col)
        if any(kw in norm for kw in keywords):
            return col

    for col in cols:
        if df[col].dtype == object or pd.api.types.is_string_dtype(df[col]):
            return col
    return cols[0]


def detect_optional_column(
    df: pd.DataFrame,
    candidates: tuple[str, ...],
    *,
    exclude: set[str] | None = None,
) -> str | None:
    """Detecta uma coluna opcional (ex.: programa, data, trecho) por palavras-chave."""
    excluded = exclude or set()
    for col in df.columns:
        col_str = str(col)
        if col_str in excluded:
            continue
        norm = _norm_key(col_str)
        if any(cand in norm for cand in candidates):
            return col_str
    return None


def build_blocks(
    df: pd.DataFrame,
    retranca_col: str,
    *,
    programa_col: str | None = None,
    data_col: str | None = None,
    trecho_col: str | None = None,
    default_programa: str = "TELEJORNAL",
    neighbor_window: int = DEFAULT_NEIGHBOR_WINDOW,
) -> list[RetrancaBlock]:
    """Agrupa linhas consecutivas com a mesma retranca em blocos com contexto vizinho."""
    if retranca_col not in df.columns:
        raise ValueError(f"Coluna de retranca '{retranca_col}' não encontrada na base.")

    blocks: list[RetrancaBlock] = []
    current_group_key: tuple[str, str, str] | None = None
    current_block: RetrancaBlock | None = None

    for row_pos in range(len(df)):
        retranca = _clean_text(df.iloc[row_pos][retranca_col])
        if not retranca:
            current_group_key = None
            current_block = None
            continue

        programa = (
            _clean_text(df.iloc[row_pos][programa_col])
            if programa_col and programa_col in df.columns
            else ""
        ) or default_programa

        data_val = (
            _clean_text(df.iloc[row_pos][data_col])
            if data_col and data_col in df.columns
            else ""
        )

        trecho_val = (
            _clean_text(df.iloc[row_pos][trecho_col])
            if trecho_col and trecho_col in df.columns
            else ""
        )

        key = (programa, data_val, retranca.casefold())
        if current_block is not None and key == current_group_key:
            current_block.minutos += 1
            current_block.row_indices.append(row_pos)
            if trecho_val and (
                not current_block.trecho or trecho_val not in current_block.trecho
            ):
                current_block.trecho = (
                    f"{current_block.trecho} {trecho_val}".strip()
                    if current_block.trecho
                    else trecho_val
                )
        else:
            current_block = RetrancaBlock(
                id=len(blocks),
                programa=programa,
                data=data_val,
                retranca=retranca,
                minutos=1,
                row_indices=[row_pos],
                trecho=trecho_val or None,
            )
            blocks.append(current_block)
            current_group_key = key

    # Preenche vizinhas antes/depois dentro do mesmo (programa, data)
    for idx, block in enumerate(blocks):
        antes: list[str] = []
        cursor = idx - 1
        while cursor >= 0 and len(antes) < neighbor_window:
            prev_blk = blocks[cursor]
            if prev_blk.programa != block.programa or prev_blk.data != block.data:
                break
            antes.append(prev_blk.retranca)
            cursor -= 1
        antes.reverse()
        block.antes = antes

        depois: list[str] = []
        cursor = idx + 1
        while cursor < len(blocks) and len(depois) < neighbor_window:
            next_blk = blocks[cursor]
            if next_blk.programa != block.programa or next_blk.data != block.data:
                break
            depois.append(next_blk.retranca)
            cursor += 1
        block.depois = depois

    return blocks


def _build_response_schema() -> dict[str, Any]:
    """Schema JSON estrito aceito pelo Gemini Structured Outputs."""
    return {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "id": {"type": "INTEGER"},
                "categoria": {
                    "type": "STRING",
                    "enum": list(CATEGORIAS_PERMITIDAS),
                },
                "subcategoria": {"type": "STRING"},
                "pauta_id": {"type": "STRING"},
                "confianca": {"type": "NUMBER"},
            },
            "required": ["id", "categoria", "subcategoria", "pauta_id", "confianca"],
        },
    }


def parse_llm_json_array(raw_text: str) -> list[dict[str, Any]]:
    """Extrai e valida o array JSON devolvido pelo modelo."""
    text = raw_text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
        text = text.strip()

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("[")
        end = text.rfind("]")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(
                f"Resposta do modelo não contém um array JSON válido: {text[:240]}"
            ) from None
        parsed = json.loads(text[start : end + 1])

    if not isinstance(parsed, list):
        raise ValueError("Resposta do modelo não é um array JSON.")
    return [item for item in parsed if isinstance(item, dict)]


class GeminiClassifierClient:
    """Cliente REST para a Google Gemini API com Structured Outputs e retentativas."""

    API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

    def __init__(
        self,
        api_key: str | None = None,
        *,
        model: str | None = None,
        timeout: int = 120,
        max_retries: int = 3,
    ) -> None:
        self.api_key = (api_key if api_key is not None else config.GEMINI_API_KEY).strip()
        self.model = (model or config.GEMINI_MODEL or GEMINI_MODELS[0]).strip()
        self.timeout = max(15, int(timeout))
        self.max_retries = max(1, int(max_retries))
        if not self.api_key:
            raise RuntimeError(
                "GEMINI_API_KEY não está configurada. Defina a chave no arquivo .env "
                "ou informe-a na tela do Classificador."
            )

    def classify_prompt(self, prompt_text: str) -> list[dict[str, Any]]:
        """Executa generateContent no Gemini com schema JSON garantido."""
        url = f"{self.API_BASE}/{self.model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        body: dict[str, Any] = {
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "temperature": 0.1,
                "responseMimeType": "application/json",
                "responseSchema": _build_response_schema(),
            },
        }

        last_err: Exception | None = None
        for attempt in range(1, self.max_retries + 1):
            try:
                resp = requests.post(
                    url, headers=headers, json=body, timeout=self.timeout
                )
                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates") or []
                    if not candidates:
                        raise RuntimeError(
                            f"Gemini não retornou candidatos na resposta: {data}"
                        )
                    parts = candidates[0].get("content", {}).get("parts") or []
                    raw_text = "".join(str(p.get("text", "")) for p in parts)
                    return parse_llm_json_array(raw_text)

                if resp.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                    wait_seconds = min(20, 2**attempt)
                    time.sleep(wait_seconds)
                    continue

                err_detail = redact_secrets(resp.text[:400])
                raise RuntimeError(
                    f"Erro HTTP {resp.status_code} na API Gemini ({self.model}): {err_detail}"
                )
            except (requests.Timeout, requests.ConnectionError) as exc:
                last_err = exc
                if attempt < self.max_retries:
                    time.sleep(min(20, 2**attempt))
                    continue
                raise RuntimeError(
                    f"Falha de conexão com a API Gemini após {self.max_retries} tentativas: "
                    f"{redact_secrets(str(exc))}"
                ) from exc

        raise RuntimeError(f"Falha ao chamar API Gemini: {redact_secrets(str(last_err))}")


def _sanitize_item(raw: dict[str, Any], expected_id: int) -> dict[str, Any]:
    """Normaliza e valida um objeto classificado retornado pelo modelo."""
    categoria, valid_cat = normalize_categoria(raw.get("categoria"))
    default_sub = {
        "Estrutura": "Vinheta",
        "Break": "Break",
        "Merchan": "Merchan",
    }.get(categoria, "Geral")
    subcategoria = _clean_text(raw.get("subcategoria")) or default_sub
    pauta_id = slugify_pauta(raw.get("pauta_id"), categoria)

    try:
        conf = float(raw.get("confianca", 0.5))
    except (TypeError, ValueError):
        conf = 0.5
    conf = max(0.0, min(1.0, round(conf, 3)))
    if not valid_cat:
        conf = min(conf, 0.5)

    return {
        "id": expected_id,
        "categoria": categoria,
        "subcategoria": subcategoria,
        "pauta_id": pauta_id,
        "confianca": conf,
    }


def _build_batch_prompt(
    batch: list[RetrancaBlock],
    prior_pautas: list[dict[str, Any]],
) -> str:
    """Monta o prompt de um lote com continuidade de pautas já classificadas."""
    sections = [PROMPT_CLASSIFICACAO.rstrip()]
    if prior_pautas:
        continuity_json = json.dumps(prior_pautas, ensure_ascii=False)
        sections.append(
            "\n## Contexto de continuidade (blocos anteriores já classificados — "
            "reaproveite o mesmo pauta_id se algum bloco abaixo continuar a mesma matéria; "
            "NÃO devolva estes blocos na saída)\n"
            f"{continuity_json}"
        )
    batch_json = json.dumps(
        [blk.to_prompt_dict() for blk in batch], ensure_ascii=False, indent=2
    )
    sections.append(f"\n{batch_json}\n")
    return "\n".join(sections)


def _build_review_prompt(
    review_items: list[dict[str, Any]],
) -> str:
    """Monta o prompt da 2ª passada de revisão para itens com confiança < 0.7."""
    review_json = json.dumps(review_items, ensure_ascii=False, indent=2)
    return (
        f"{PROMPT_CLASSIFICACAO.rstrip()}\n\n"
        "## Instrução de revisão (2ª passada do agente)\n"
        "Os blocos abaixo tiveram baixa confiança na primeira passada ou precisam "
        "de confirmação de continuidade de pauta. Cada item inclui "
        "`vizinhos_classificados` com os temas e `pauta_id` já atribuídos aos blocos "
        "próximos no mesmo programa e dia. Reavalie cuidadosamente e devolva APENAS "
        "o array JSON final para os blocos listados abaixo.\n\n"
        f"{review_json}\n"
    )


def summarize_by_category(df_blocks: pd.DataFrame) -> pd.DataFrame:
    """Agrega tempo (minutos), participação percentual, blocos e pautas por categoria."""
    columns = ["categoria", "minutos", "percentual", "blocos", "pautas_distintas"]
    if df_blocks.empty:
        return pd.DataFrame(columns=columns)

    grouped = (
        df_blocks.groupby("categoria", dropna=False)
        .agg(
            minutos=("minutos", "sum"),
            blocos=("bloco_id", "count"),
            pautas_distintas=("pauta_id", "nunique"),
        )
        .reset_index()
        .sort_values(by=["minutos", "blocos"], ascending=[False, False])
        .reset_index(drop=True)
    )
    total_min = float(grouped["minutos"].sum()) or 1.0
    grouped["percentual"] = (grouped["minutos"] / total_min).round(4)
    return grouped[columns]


def apply_block_edits_to_rows(
    df_rows: pd.DataFrame,
    edited_blocks: pd.DataFrame,
    *,
    low_confidence_threshold: float = DEFAULT_LOW_CONFIDENCE_THRESHOLD,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Propaga edições manuais da tabela de blocos de volta para todas as linhas."""
    updated_blocks = edited_blocks.copy()
    if not updated_blocks.empty:
        updated_blocks["categoria"] = updated_blocks["categoria"].map(
            lambda v: normalize_categoria(v)[0]
        )
        updated_blocks["subcategoria"] = updated_blocks["subcategoria"].map(
            lambda v: _clean_text(v) or "Geral"
        )
        updated_blocks["pauta_id"] = [
            slugify_pauta(p, c)
            for p, c in zip(
                updated_blocks["pauta_id"], updated_blocks["categoria"], strict=False
            )
        ]
        updated_blocks["confianca"] = (
            pd.to_numeric(updated_blocks["confianca"], errors="coerce")
            .fillna(0.0)
            .clip(0.0, 1.0)
            .round(3)
        )
        updated_blocks["revisao_humana"] = (
            updated_blocks["confianca"] < low_confidence_threshold
        )

    lookup = {
        int(row["bloco_id"]): row
        for _, row in updated_blocks.iterrows()
        if pd.notna(row["bloco_id"])
    }

    updated_rows = df_rows.copy()
    cats: list[str] = []
    subs: list[str] = []
    pautas: list[str] = []
    confs: list[float | None] = []
    revs: list[bool] = []

    for blk_id in updated_rows["bloco_id"]:
        if pd.isna(blk_id) or int(blk_id) not in lookup:
            cats.append("")
            subs.append("")
            pautas.append("")
            confs.append(None)
            revs.append(False)
            continue
        item = lookup[int(blk_id)]
        cats.append(str(item["categoria"]))
        subs.append(str(item["subcategoria"]))
        pautas.append(str(item["pauta_id"]))
        confs.append(float(item["confianca"]))
        revs.append(bool(item["revisao_humana"]))

    updated_rows["categoria"] = cats
    updated_rows["subcategoria"] = subs
    updated_rows["pauta_id"] = pautas
    updated_rows["confianca"] = confs
    updated_rows["revisao_humana"] = revs

    summary = summarize_by_category(updated_blocks)
    return updated_rows, updated_blocks, summary


class RetrancaAgent:
    """Agente multiestágio para classificação temática de retrancas."""

    def __init__(
        self,
        client: LLMClient,
        *,
        review_client: LLMClient | None = None,
        batch_size: int = DEFAULT_BATCH_SIZE,
        use_fast_path: bool = True,
        enable_review_pass: bool = True,
        low_confidence_threshold: float = DEFAULT_LOW_CONFIDENCE_THRESHOLD,
    ) -> None:
        self.client = client
        self.review_client = review_client or client
        self.batch_size = max(1, int(batch_size))
        self.use_fast_path = bool(use_fast_path)
        self.enable_review_pass = bool(enable_review_pass)
        self.low_confidence_threshold = float(low_confidence_threshold)

    def classify_dataframe(
        self,
        df: pd.DataFrame,
        retranca_col: str,
        *,
        programa_col: str | None = None,
        data_col: str | None = None,
        trecho_col: str | None = None,
        default_programa: str = "TELEJORNAL",
        progress_callback: ProgressCallback | None = None,
    ) -> ClassificationResult:
        """Executa todos os estágios do agente e devolve base classificada + resumos."""

        def _notify(step: str, detail: str, frac: float) -> None:
            if progress_callback is not None:
                progress_callback(step, detail, max(0.0, min(1.0, frac)))

        _notify(
            "Agrupando retrancas",
            f"Lendo {len(df)} linha(s) da coluna '{retranca_col}'...",
            0.05,
        )
        blocks = build_blocks(
            df,
            retranca_col,
            programa_col=programa_col,
            data_col=data_col,
            trecho_col=trecho_col,
            default_programa=default_programa,
        )
        if not blocks:
            raise ValueError(
                f"Nenhuma retranca preenchida foi encontrada na coluna '{retranca_col}'."
            )

        results_by_id: dict[int, dict[str, Any]] = {}
        llm_blocks: list[RetrancaBlock] = []
        fast_path_count = 0

        if self.use_fast_path:
            for blk in blocks:
                hit = classify_structural_fast_path(blk.retranca)
                if hit is not None:
                    results_by_id[blk.id] = {"id": blk.id, **hit}
                    fast_path_count += 1
                else:
                    llm_blocks.append(blk)
            _notify(
                "Filtro determinístico de Estrutura",
                f"{fast_path_count} bloco(s) estruturais resolvidos automaticamente; "
                f"{len(llm_blocks)} bloco(s) editoriais irão para o modelo.",
                0.15,
            )
        else:
            llm_blocks = list(blocks)

        # Estágio 3: classificação em lotes com continuidade de pauta_id
        total_batches = (
            (len(llm_blocks) + self.batch_size - 1) // self.batch_size
            if llm_blocks
            else 0
        )
        recent_classified: list[dict[str, Any]] = []

        for batch_idx in range(total_batches):
            start = batch_idx * self.batch_size
            batch = llm_blocks[start : start + self.batch_size]
            frac = 0.15 + 0.65 * (batch_idx / max(1, total_batches))
            _notify(
                f"Classificando lote {batch_idx + 1}/{total_batches}",
                f"Enviando {len(batch)} bloco(s) para o agente LLM...",
                frac,
            )
            prompt = _build_batch_prompt(batch, recent_classified[-5:])
            raw_items = self.client.classify_prompt(prompt)

            raw_by_id: dict[int, dict[str, Any]] = {}
            for item in raw_items:
                try:
                    item_id = int(item["id"])
                except (KeyError, TypeError, ValueError):
                    continue
                raw_by_id[item_id] = item

            for blk in batch:
                raw_item = raw_by_id.get(blk.id)
                if raw_item is None:
                    results_by_id[blk.id] = {
                        "id": blk.id,
                        "categoria": "Outros",
                        "subcategoria": "Indefinido",
                        "pauta_id": slugify_pauta(blk.retranca[:40], "Outros"),
                        "confianca": 0.0,
                    }
                else:
                    sanitized = _sanitize_item(raw_item, blk.id)
                    results_by_id[blk.id] = sanitized
                    if sanitized["categoria"] not in CATEGORIAS_NAO_EDITORIAIS:
                        recent_classified.append(
                            {
                                "id": blk.id,
                                "programa": blk.programa,
                                "retranca": blk.retranca,
                                "categoria": sanitized["categoria"],
                                "subcategoria": sanitized["subcategoria"],
                                "pauta_id": sanitized["pauta_id"],
                            }
                        )

        # Estágio 4: 2ª passada de revisão para baixa confiança ou faltantes
        reviewed_count = 0
        if self.enable_review_pass and llm_blocks:
            low_conf_blocks = [
                blk
                for blk in llm_blocks
                if results_by_id[blk.id]["confianca"] < self.low_confidence_threshold
            ]
            if low_conf_blocks:
                _notify(
                    "Revisão automática do agente",
                    f"Reavaliando {len(low_conf_blocks)} bloco(s) com confiança < "
                    f"{self.low_confidence_threshold:.1f} usando contexto expandido...",
                    0.85,
                )
                reviewed_count = len(low_conf_blocks)
                block_index_map = {blk.id: idx for idx, blk in enumerate(blocks)}

                for rev_start in range(0, len(low_conf_blocks), self.batch_size):
                    rev_batch = low_conf_blocks[rev_start : rev_start + self.batch_size]
                    review_payload: list[dict[str, Any]] = []
                    for blk in rev_batch:
                        pos = block_index_map[blk.id]
                        neighbors_info: list[dict[str, Any]] = []
                        for offset in (-3, -2, -1, 1, 2, 3):
                            n_pos = pos + offset
                            if 0 <= n_pos < len(blocks):
                                n_blk = blocks[n_pos]
                                if n_blk.programa == blk.programa and n_blk.data == blk.data:
                                    n_res = results_by_id.get(n_blk.id, {})
                                    neighbors_info.append(
                                        {
                                            "posicao": "antes" if offset < 0 else "depois",
                                            "retranca": n_blk.retranca,
                                            "categoria": n_res.get("categoria"),
                                            "subcategoria": n_res.get("subcategoria"),
                                            "pauta_id": n_res.get("pauta_id"),
                                        }
                                    )
                        entry = blk.to_prompt_dict()
                        entry["classificacao_inicial"] = results_by_id[blk.id]
                        entry["vizinhos_classificados"] = neighbors_info
                        review_payload.append(entry)

                    rev_prompt = _build_review_prompt(review_payload)
                    rev_raw_items = self.review_client.classify_prompt(rev_prompt)
                    rev_by_id: dict[int, dict[str, Any]] = {}
                    for item in rev_raw_items:
                        try:
                            rev_by_id[int(item["id"])] = item
                        except (KeyError, TypeError, ValueError):
                            continue

                    for blk in rev_batch:
                        if blk.id in rev_by_id:
                            results_by_id[blk.id] = _sanitize_item(
                                rev_by_id[blk.id], blk.id
                            )

        # Estágio 5: consolidação na base linha a linha e tabelas de resumo
        _notify("Consolidando base classificada", "Montando tabelas e resumos...", 0.95)
        block_records: list[dict[str, Any]] = []
        row_to_block: dict[int, tuple[RetrancaBlock, dict[str, Any]]] = {}

        for blk in blocks:
            res = results_by_id[blk.id]
            needs_review = res["confianca"] < self.low_confidence_threshold
            block_records.append(
                {
                    "bloco_id": blk.id,
                    "programa": blk.programa,
                    "data": blk.data,
                    "retranca": blk.retranca,
                    "minutos": blk.minutos,
                    "categoria": res["categoria"],
                    "subcategoria": res["subcategoria"],
                    "pauta_id": res["pauta_id"],
                    "confianca": res["confianca"],
                    "revisao_humana": needs_review,
                }
            )
            for row_idx in blk.row_indices:
                row_to_block[row_idx] = (blk, res)

        df_blocks = pd.DataFrame(block_records)
        if not data_col:
            df_blocks = df_blocks.drop(columns=["data"])

        df_rows = df.copy().reset_index(drop=True)
        bloco_ids: list[int | None] = []
        minutos_bloco: list[int | None] = []
        categorias: list[str] = []
        subcategorias: list[str] = []
        pautas: list[str] = []
        confiancas: list[float | None] = []
        revisoes: list[bool] = []

        for row_idx in range(len(df_rows)):
            mapped = row_to_block.get(row_idx)
            if mapped is None:
                bloco_ids.append(None)
                minutos_bloco.append(None)
                categorias.append("")
                subcategorias.append("")
                pautas.append("")
                confiancas.append(None)
                revisoes.append(False)
            else:
                blk, res = mapped
                bloco_ids.append(blk.id)
                minutos_bloco.append(blk.minutos)
                categorias.append(str(res["categoria"]))
                subcategorias.append(str(res["subcategoria"]))
                pautas.append(str(res["pauta_id"]))
                confiancas.append(float(res["confianca"]))
                revisoes.append(float(res["confianca"]) < self.low_confidence_threshold)

        df_rows["bloco_id"] = pd.Series(bloco_ids, dtype="Int64")
        df_rows["minutos_bloco"] = pd.Series(minutos_bloco, dtype="Int64")
        df_rows["categoria"] = categorias
        df_rows["subcategoria"] = subcategorias
        df_rows["pauta_id"] = pautas
        df_rows["confianca"] = confiancas
        df_rows["revisao_humana"] = revisoes

        df_summary = summarize_by_category(df_blocks)
        pautas_editoriais = df_blocks.loc[
            ~df_blocks["categoria"].isin(CATEGORIAS_NAO_EDITORIAIS), "pauta_id"
        ].nunique()
        stats = {
            "total_linhas": int(len(df_rows)),
            "linhas_classificadas": int(len(row_to_block)),
            "linhas_vazias": int(len(df_rows) - len(row_to_block)),
            "total_blocos": int(len(df_blocks)),
            "blocos_fast_path": int(fast_path_count),
            "blocos_llm": int(len(llm_blocks)),
            "lotes_llm": int(total_batches),
            "blocos_revisados_agente": int(reviewed_count),
            "pautas_distintas": int(pautas_editoriais),
            "pendentes_revisao_humana": int(df_blocks["revisao_humana"].sum()),
        }
        _notify("Concluído", f"{len(df_blocks)} bloco(s) classificados com sucesso.", 1.0)
        return ClassificationResult(
            df_rows=df_rows,
            df_blocks=df_blocks,
            df_summary=df_summary,
            stats=stats,
        )


def export_to_csv_bytes(df_rows: pd.DataFrame, *, sep: str = ";") -> bytes:
    """Exporta a base classificada para CSV UTF-8 com BOM (protegido contra formula injection)."""
    safe_rows = sanitize_dataframe_for_export(df_rows)
    return safe_rows.to_csv(index=False, sep=sep).encode("utf-8-sig")


def _style_worksheet(ws: Any, df: pd.DataFrame) -> None:
    """Aplica cabeçalho formatado, auto-filtro, congelamento e largura automática."""
    header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    review_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")

    ws.freeze_panes = "A2"
    if ws.max_row >= 1 and ws.max_column >= 1:
        ws.auto_filter.ref = ws.dimensions

    for col_idx in range(1, ws.max_column + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="left", vertical="center")

    col_names = [str(c) for c in df.columns]
    review_col_idx = (
        col_names.index("revisao_humana") + 1
        if "revisao_humana" in col_names
        else None
    )
    pct_col_idx = (
        col_names.index("percentual") + 1 if "percentual" in col_names else None
    )
    conf_col_idx = (
        col_names.index("confianca") + 1 if "confianca" in col_names else None
    )

    for row_idx in range(2, ws.max_row + 1):
        if pct_col_idx is not None:
            ws.cell(row=row_idx, column=pct_col_idx).number_format = "0.0%"
        if conf_col_idx is not None:
            ws.cell(row=row_idx, column=conf_col_idx).number_format = "0.00"
        if review_col_idx is not None and ws.cell(row=row_idx, column=review_col_idx).value is True:
            for c_i in range(1, ws.max_column + 1):
                ws.cell(row=row_idx, column=c_i).fill = review_fill

    for col_idx, col_name in enumerate(col_names, start=1):
        sample_vals = df.iloc[:500, col_idx - 1].tolist() if len(df) > 0 else []
        max_len = max(
            [len(col_name)]
            + [len("" if pd.isna(val) else str(val)) for val in sample_vals]
        )
        width = min(max(max_len + 4, 12), 68)
        ws.column_dimensions[get_column_letter(col_idx)].width = width


def export_to_excel_bytes(
    df_rows: pd.DataFrame,
    df_blocks: pd.DataFrame,
    df_summary: pd.DataFrame,
) -> bytes:
    """Exporta workbook Excel (.xlsx) formatado com 3 abas e proteção contra formula injection."""
    safe_rows = sanitize_dataframe_for_export(df_rows)
    safe_blocks = sanitize_dataframe_for_export(df_blocks)
    safe_summary = sanitize_dataframe_for_export(df_summary)

    buffer = io.BytesIO()
    with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
        safe_rows.to_excel(writer, sheet_name="Base Classificada", index=False)
        safe_blocks.to_excel(writer, sheet_name="Resumo por Blocos", index=False)
        safe_summary.to_excel(writer, sheet_name="Resumo por Categoria", index=False)

        _style_worksheet(writer.sheets["Base Classificada"], safe_rows)
        _style_worksheet(writer.sheets["Resumo por Blocos"], safe_blocks)
        _style_worksheet(writer.sheets["Resumo por Categoria"], safe_summary)

    return buffer.getvalue()


def load_classification_from_excel(path: Path) -> ClassificationResult:
    """Reconstrói um ClassificationResult completo a partir de um .xlsx salvo pelo agente."""
    with pd.ExcelFile(path, engine="openpyxl") as xl:
        if "Base Classificada" not in xl.sheet_names or "Resumo por Blocos" not in xl.sheet_names:
            raise ValueError(
                f"Arquivo '{path.name}' não contém as abas esperadas ('Base Classificada' e 'Resumo por Blocos')."
            )
        df_rows = pd.read_excel(xl, sheet_name="Base Classificada")
        df_blocks = pd.read_excel(xl, sheet_name="Resumo por Blocos")

    if "bloco_id" in df_rows.columns:
        df_rows["bloco_id"] = pd.to_numeric(df_rows["bloco_id"], errors="coerce").astype("Int64")
    if "minutos_bloco" in df_rows.columns:
        df_rows["minutos_bloco"] = pd.to_numeric(
            df_rows["minutos_bloco"], errors="coerce"
        ).astype("Int64")
    for text_col in ("categoria", "subcategoria", "pauta_id"):
        if text_col in df_rows.columns:
            df_rows[text_col] = df_rows[text_col].fillna("").astype(str)
    if "confianca" in df_rows.columns:
        df_rows["confianca"] = pd.to_numeric(df_rows["confianca"], errors="coerce")
    if "revisao_humana" in df_rows.columns:
        df_rows["revisao_humana"] = df_rows["revisao_humana"].fillna(False).astype(bool)

    if not df_blocks.empty:
        df_blocks["bloco_id"] = pd.to_numeric(df_blocks["bloco_id"], errors="coerce").fillna(0).astype(int)
        df_blocks["minutos"] = pd.to_numeric(df_blocks["minutos"], errors="coerce").fillna(1).astype(int)
        for text_col in ("programa", "retranca", "categoria", "subcategoria", "pauta_id"):
            if text_col in df_blocks.columns:
                df_blocks[text_col] = df_blocks[text_col].fillna("").astype(str)
        if "data" in df_blocks.columns:
            df_blocks["data"] = df_blocks["data"].fillna("").astype(str)
        df_blocks["confianca"] = (
            pd.to_numeric(df_blocks["confianca"], errors="coerce").fillna(0.0).clip(0.0, 1.0)
        )
        df_blocks["revisao_humana"] = df_blocks["revisao_humana"].fillna(False).astype(bool)

    df_summary = summarize_by_category(df_blocks)
    linhas_classificadas = (
        int(df_rows["bloco_id"].notna().sum()) if "bloco_id" in df_rows.columns else int(len(df_rows))
    )
    pautas_editoriais = (
        int(
            df_blocks.loc[
                ~df_blocks["categoria"].isin(CATEGORIAS_NAO_EDITORIAIS), "pauta_id"
            ].nunique()
        )
        if not df_blocks.empty
        else 0
    )
    stats = {
        "total_linhas": int(len(df_rows)),
        "linhas_classificadas": linhas_classificadas,
        "linhas_vazias": int(len(df_rows) - linhas_classificadas),
        "total_blocos": int(len(df_blocks)),
        "blocos_fast_path": int(
            df_blocks["categoria"].isin(CATEGORIAS_NAO_EDITORIAIS).sum()
        )
        if not df_blocks.empty
        else 0,
        "blocos_llm": int(
            (~df_blocks["categoria"].isin(CATEGORIAS_NAO_EDITORIAIS)).sum()
        )
        if not df_blocks.empty
        else 0,
        "lotes_llm": 0,
        "blocos_revisados_agente": 0,
        "pautas_distintas": pautas_editoriais,
        "pendentes_revisao_humana": int(df_blocks["revisao_humana"].sum())
        if not df_blocks.empty
        else 0,
    }
    return ClassificationResult(
        df_rows=df_rows,
        df_blocks=df_blocks,
        df_summary=df_summary,
        stats=stats,
    )
