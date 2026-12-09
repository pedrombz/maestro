"""Testes unitários do agente de classificação de retrancas e do pipeline Maestro."""

from __future__ import annotations

import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from core.context import Context
from core.retranca_agent import (
    RetrancaAgent,
    apply_block_edits_to_rows,
    build_blocks,
    classify_structural_fast_path,
    detect_retranca_column,
    export_to_csv_bytes,
    export_to_excel_bytes,
    load_classification_from_excel,
    normalize_categoria,
    parse_llm_json_array,
    read_table,
    slugify_pauta,
)
from pipelines.classificador_retrancas import pipeline as classificador_pipeline
from tests.helpers import IsolatedWorkspaceTestCase


class _FakeLLMClient:
    """Cliente LLM determinístico em memória para testar lotes e 2ª passada."""

    def __init__(self) -> None:
        self.prompts: list[str] = []

    def classify_prompt(self, prompt_text: str) -> list[dict[str, object]]:
        self.prompts.append(prompt_text)
        is_review = "2ª passada do agente" in prompt_text

        # Extrai o último array JSON enviado no prompt
        start = prompt_text.rfind("\n[")
        blocks = json.loads(prompt_text[start:].strip())

        output: list[dict[str, object]] = []
        for blk in blocks:
            blk_id = int(blk["id"])
            text = str(blk["retranca"]).upper()
            if "MULHERES ATACADAS" in text:
                output.append(
                    {
                        "id": blk_id,
                        "categoria": "Seguranca",  # sem acento proposital para testar normalização
                        "subcategoria": "Violência contra a mulher",
                        "pauta_id": "Mulheres Atacadas PM Folga!",
                        "confianca": 0.95,
                    }
                )
            elif "COLETIVA" in text:
                if is_review:
                    output.append(
                        {
                            "id": blk_id,
                            "categoria": "Segurança",
                            "subcategoria": "Violência contra a mulher",
                            "pauta_id": "mulheres-atacadas-pm-folga",
                            "confianca": 0.88,
                        }
                    )
                else:
                    output.append(
                        {
                            "id": blk_id,
                            "categoria": "Outros",
                            "subcategoria": "Coletiva",
                            "pauta_id": "coletiva-geral",
                            "confianca": 0.52,
                        }
                    )
            elif "RUA QUE EXISTIA" in text:
                output.append(
                    {
                        "id": blk_id,
                        "categoria": "Serviço",
                        "subcategoria": "Infraestrutura",
                        "pauta_id": "chama-o-barra-rua-sumida",
                        "confianca": 0.92,
                    }
                )
            else:
                output.append(
                    {
                        "id": blk_id,
                        "categoria": "Categoria Inventada",
                        "subcategoria": "Geral",
                        "pauta_id": "caso-incerto",
                        "confianca": 0.9,
                    }
                )
        return output


class TestRetrancaAgent(unittest.TestCase):
    """Testes de lógica pura do agente classificador."""

    def test_fast_path_structural_only_matches_unambiguous_labels(self) -> None:
        abertura = classify_structural_fast_path("ABERTURA")
        destaques = classify_structural_fast_path("DESTAQUES!")
        encerramento = classify_structural_fast_path("ENCERRAMENTO")
        brk = classify_structural_fast_path("BREAK")
        brk2 = classify_structural_fast_path("BREAK 2")
        merchan = classify_structural_fast_path("MERCHAN MAGALU")

        self.assertEqual(abertura["categoria"], "Estrutura")  # type: ignore[index]
        self.assertEqual(abertura["subcategoria"], "Vinheta")  # type: ignore[index]
        self.assertEqual(destaques["categoria"], "Estrutura")  # type: ignore[index]
        self.assertEqual(encerramento["categoria"], "Estrutura")  # type: ignore[index]

        self.assertEqual(brk["categoria"], "Break")  # type: ignore[index]
        self.assertEqual(brk["pauta_id"], "break")  # type: ignore[index]
        self.assertEqual(brk2["categoria"], "Break")  # type: ignore[index]

        self.assertEqual(merchan["categoria"], "Merchan")  # type: ignore[index]
        self.assertEqual(merchan["pauta_id"], "merchan")  # type: ignore[index]

        # Chamadas com conteúdo editorial NÃO devem cair no fast-path
        self.assertIsNone(
            classify_structural_fast_path(
                "AINDA HOJE: POLÍCIA IDENTIFICA HOMEM QUE ATACOU MULHER NO MEIO DA RUA"
            )
        )
        self.assertIsNone(
            classify_structural_fast_path("DESTAQUES: OPERAÇÃO PRENDE TRAFICANTES NO CEARÁ")
        )

    def test_normalization_and_slugs(self) -> None:
        self.assertEqual(normalize_categoria("seguranca"), ("Segurança", True))
        self.assertEqual(normalize_categoria("TRANSITO"), ("Trânsito", True))
        self.assertEqual(normalize_categoria("break"), ("Break", True))
        self.assertEqual(normalize_categoria("merchan"), ("Merchan", True))
        self.assertEqual(normalize_categoria("Inexistente"), ("Outros", False))

        self.assertEqual(slugify_pauta("Ação da Polícia!", "Segurança"), "acao-da-policia")
        self.assertEqual(slugify_pauta("qualquer-coisa", "Estrutura"), "estrutura")
        self.assertEqual(slugify_pauta("qualquer-coisa", "Break"), "break")
        self.assertEqual(slugify_pauta("qualquer-coisa", "Merchan"), "merchan")

    def test_parse_llm_json_array_handles_markdown_fences(self) -> None:
        fenced = '```json\n[{"id": 0, "categoria": "Segurança"}]\n```'
        parsed = parse_llm_json_array(fenced)
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0]["id"], 0)

    def test_build_blocks_groups_consecutive_minutes_and_neighbors(self) -> None:
        df = pd.DataFrame(
            {
                "CONTEÚDO DO SBT": [
                    "ABERTURA",
                    "DESTAQUES!",
                    "DESTAQUES!",
                    "BREAK",
                    "BREAK",
                    "BREAK",
                    None,
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                ]
            }
        )
        self.assertEqual(detect_retranca_column(df), "CONTEÚDO DO SBT")
        blocks = build_blocks(df, "CONTEÚDO DO SBT", default_programa="SBT")
        self.assertEqual(len(blocks), 4)
        self.assertEqual([b.minutos for b in blocks], [1, 2, 3, 2])
        self.assertEqual(blocks[0].antes, [])
        self.assertEqual(blocks[0].depois, ["DESTAQUES!", "BREAK"])
        self.assertEqual(blocks[3].antes, ["DESTAQUES!", "BREAK"])
        self.assertEqual(blocks[3].row_indices, [7, 8])

    def test_agent_full_flow_review_pass_edits_and_exports(self) -> None:
        df = pd.DataFrame(
            {
                "CONTEÚDO DO SBT": [
                    "ABERTURA",
                    "BREAK",
                    "BREAK",
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                    "COLETIVA: MAIS DETALHES",
                    "CHAMA O BARRA: CADÊ A RUA QUE EXISTIA AQUI?",
                    "",
                    "ENCERRAMENTO",
                ]
            }
        )
        fake_client = _FakeLLMClient()
        agent = RetrancaAgent(
            fake_client,
            batch_size=2,
            use_fast_path=True,
            enable_review_pass=True,
        )
        res = agent.classify_dataframe(df, "CONTEÚDO DO SBT", default_programa="BARRA")

        # 6 blocos: ABERTURA, BREAK, MULHERES, COLETIVA, RUA, ENCERRAMENTO
        self.assertEqual(res.stats["total_linhas"], 9)
        self.assertEqual(res.stats["linhas_classificadas"], 8)
        self.assertEqual(res.stats["linhas_vazias"], 1)
        self.assertEqual(res.stats["total_blocos"], 6)
        self.assertEqual(res.stats["blocos_fast_path"], 3)
        self.assertEqual(res.stats["blocos_llm"], 3)
        self.assertEqual(res.stats["blocos_revisados_agente"], 1)

        # 2ª passada resolveu COLETIVA herdando a pauta de MULHERES
        coletiva_row = res.df_blocks.loc[
            res.df_blocks["retranca"] == "COLETIVA: MAIS DETALHES"
        ].iloc[0]
        self.assertEqual(coletiva_row["categoria"], "Segurança")
        self.assertEqual(coletiva_row["pauta_id"], "mulheres-atacadas-pm-folga")
        self.assertFalse(bool(coletiva_row["revisao_humana"]))

        # Linha vazia permanece preservada na mesma posição
        self.assertEqual(res.df_rows.iloc[7]["categoria"], "")

        # Edição manual de bloco propaga para todas as linhas correspondentes
        edited_blocks = res.df_blocks.copy()
        edited_blocks.loc[
            edited_blocks["retranca"].str.contains("RUA QUE EXISTIA"), "categoria"
        ] = "Política"
        rows_after, blocks_after, summary_after = apply_block_edits_to_rows(
            res.df_rows, edited_blocks
        )
        self.assertEqual(rows_after.iloc[6]["categoria"], "Política")
        self.assertIn("Política", set(summary_after["categoria"]))

        # Exportação Excel (3 abas) e CSV (UTF-8 BOM)
        xlsx_bytes = export_to_excel_bytes(rows_after, blocks_after, summary_after)
        with pd.ExcelFile(io.BytesIO(xlsx_bytes), engine="openpyxl") as xl:
            self.assertEqual(
                xl.sheet_names,
                ["Base Classificada", "Resumo por Blocos", "Resumo por Categoria"],
            )
            df_xl = pd.read_excel(xl, sheet_name="Base Classificada")
            self.assertEqual(len(df_xl), 9)
            self.assertIn("categoria", df_xl.columns)

        csv_bytes = export_to_csv_bytes(rows_after, sep=";")
        df_csv = read_table(csv_bytes, "saida.csv")
        self.assertEqual(len(df_csv), 9)
        self.assertEqual(df_csv.iloc[0]["categoria"], "Estrutura")


class TestClassificadorPipeline(IsolatedWorkspaceTestCase):
    """Testa a execução do pipeline pipelines/classificador_retrancas com mock da API."""

    def test_pipeline_generates_excel_and_csv_outputs(self) -> None:
        sample_in = Path(self._tmpdir.name) / "grade_sbt.xlsx"
        pd.DataFrame(
            {
                "CONTEÚDO DO SBT": [
                    "ABERTURA",
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                    "MULHERES ATACADAS POR ASSALTANTE SÃO SALVAS POR POLICIAL MILITAR DE FOLGA",
                    "MERCHAN MAGALU",
                ]
            }
        ).to_excel(sample_in, index=False, engine="openpyxl")

        ctx = Context(
            pipeline="classificador_retrancas",
            run_id=99,
            input_file=sample_in,
            params={"modelo": "gemini-2.5-flash", "tamanho_lote": 20},
        )

        fake = _FakeLLMClient()
        with patch.object(
            classificador_pipeline,
            "GeminiClassifierClient",
            return_value=fake,
        ):
            classificador_pipeline.run(ctx)

        out_xlsx = ctx.output_dir / "grade_sbt_classificado.xlsx"
        out_csv = ctx.output_dir / "grade_sbt_classificado.csv"
        self.assertTrue(out_xlsx.is_file())
        self.assertTrue(out_csv.is_file())
        df_out = pd.read_excel(out_xlsx, sheet_name="Base Classificada", engine="openpyxl")
        self.assertEqual(len(df_out), 4)
        self.assertEqual(df_out.iloc[0]["categoria"], "Estrutura")
        self.assertEqual(df_out.iloc[1]["categoria"], "Segurança")
        self.assertEqual(df_out.iloc[3]["categoria"], "Merchan")

        # Verifica reconstrução do histórico a partir do Excel salvo
        reloaded = load_classification_from_excel(out_xlsx)
        self.assertEqual(reloaded.stats["total_linhas"], 4)
        self.assertEqual(reloaded.stats["total_blocos"], 3)
        self.assertEqual(reloaded.stats["pautas_distintas"], 1)
