"""Aceite do reparo das duas lacunas da auditoria #4462 na ficha fechada DEV-2026-264.

A auditoria do PR #4446 mediu duas lacunas na ficha que descreveu a conferência dos parâmetros
legais:

1. o `## Pronto é` não cobria as correções centrais (norma, fonte, URN, 17 alimentos/grupos e o
   PENDENTE), então uma execução que só movesse `conferido_em`, `conferido_por` e `nota` passaria;
2. o fato que conservou a rotulagem em 10/09/2026 (o DOU caiu com `socket hang up` e a nova
   tentativa também falhou) não aparecia em nenhuma afirmação de prova, e a prova 15 só relia uma
   frase criada pelo próprio diff.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo e a trava no aceite
não existem) e passa neste PR. A ficha fechada não é reescrita só para registrar decisão (#4991).
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1089.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-264.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1089.json"
ACEITE_DA_264 = RAIZ / "shopman/shop/tests/test_legal_parameters.py"


def _cabecalho(caminho: Path) -> dict:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    linhas = caminho.read_text(encoding="utf-8").splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    assert FICHA.is_file(), f"falta {FICHA.relative_to(RAIZ)}"
    texto = FICHA.read_text(encoding="utf-8")
    inicio = texto.find("## Lacunas da auditoria #4462")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4462"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def test_lacuna_1_o_aceite_da_264_trava_as_correcoes_centrais():
    from shopman.shop.legal_parameters import PARAMETROS

    por_chave = {p.chave: p for p in PARAMETROS}
    lactose = por_chave["limiar_sem_lactose"]
    alergenos = por_chave["alergenos_declaracao_obrigatoria"]
    pendente = por_chave["pode_conter_contaminacao_cruzada"]
    assert lactose.norma.startswith("RDC 715/2022"), lactose.norma
    assert "numeroAto=00000715" in lactose.fonte
    assert lactose.urn.endswith(";715")
    assert "17 alimentos/grupos" in alergenos.valor
    assert "18 itens" in alergenos.valor
    assert "PENDENTE" in pendente.nota

    aceite = ACEITE_DA_264.read_text(encoding="utf-8")
    assert "test_as_correcoes_centrais_da_conferencia_ficam_travadas" in aceite, (
        "o aceite da DEV-2026-264 não ganhou a trava das correções centrais"
    )
    for exigido in (
        "RDC 715/2022",
        "numeroAto=00000715",
        ";715",
        "17 alimentos/grupos",
        "18 itens",
        "PENDENTE",
    ):
        assert exigido in aceite, f"o aceite da DEV-2026-264 não trava {exigido!r}"

    decisao = _decisao(1)
    assert "teste-trava" in decisao
    assert "17 alimentos" in decisao
    assert "RDC 135/2017" in decisao
    assert "fonte" in decisao
    assert "urn" in decisao


def test_lacuna_2_a_queda_do_dou_fica_registrada_sem_prova_impossivel():
    decisao = _decisao(2)
    assert "socket hang up" in decisao
    assert "não vira prova executável" in decisao
    assert "não é comportamento reproduzível" in decisao
    assert "#4991" in decisao

    # A ficha auditada continua fechada e sem reescrita: a prova 15 segue sendo
    # a leitura que o próprio diff criou, não uma prova da indisponibilidade.
    auditada = _cabecalho(FICHA_AUDITADA)
    assert auditada["estado"] == "FECHADA"
    assert any("NÃO se leu na fonte oficial" in p["comando"] for p in auditada["provas"])


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(FICHA)
    assert ficha["id"] == "DEV-2026-1089"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == ["docs/tests/test_lacunas_4462.py"]
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert "docs/tests/test_lacunas_4462.py" in tarefa["pode_tocar"]
    assert "shopman/shop/tests/test_legal_parameters.py" in tarefa["pode_tocar"]

    assert LEDGER.is_file(), f"falta {LEDGER.relative_to(RAIZ)}"
    ledger = json.loads(LEDGER.read_text(encoding="utf-8"))
    assert ledger["id"] == "DEV-2026-1089"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_trava_do_aceite_vale_para_o_dado_do_main():
    import shopman.shop.tests.test_legal_parameters as aceite

    assert hasattr(aceite, "test_as_correcoes_centrais_da_conferencia_ficam_travadas"), (
        "a trava das correções centrais não existe no aceite"
    )
    aceite.test_as_correcoes_centrais_da_conferencia_ficam_travadas()


def test_a_ficha_do_reparo_prova_sem_rede():
    provas = _cabecalho(FICHA)["provas"]
    assert len(provas) >= 3
    assert all("gh pr view" not in p["comando"] for p in provas)
    assert all(p["saida"] == 0 for p in provas)
