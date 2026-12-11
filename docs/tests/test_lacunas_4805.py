"""Aceite do reparo das oito lacunas da auditoria #4805 na ficha DEV-2026-304.

A auditoria do PR #4788 publicou três lacunas no corpo da #4805 e mais cinco em dois comentários
da mesma issue. Todas moram no contrato da ficha que o executor lê para decidir: o `recovery` da
recusa, a precedência do código do domínio, a invariante interna, a prova real do 500 com alerta,
o código desconhecido do `CatalogError` e os testes que provam o contrato.

O reparo não muda comportamento: o `main` já atende as oito decisões. Ele retira a ambiguidade da
ficha, lista no `aceite` os quatro testes que provam o contrato e trava as duas coisas com este
aceite. No `main` de antes este arquivo falha por `AssertionError` porque a seção de decisões e os
quatro testes no `aceite` ainda não existem; no PR, passa.

Não toca Django, banco nem rede: lê as fichas e os testes citados, como os outros testes de `docs/`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-304.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1054.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1054.json"
ACEITE = "docs/tests/test_lacunas_4805.py"
ISSUE = "#4805"
TESTES_DO_ACEITE = (
    "shopman/backstage/tests/test_o1_recusa_honesta.py",
    "shopman/backstage/tests/test_o1_recusa_extra.py",
    "shopman/shop/tests/test_pos_padroes_no_cadastro_novo.py",
    "shopman/shop/tests/test_unhandled_exception_alert.py",
)
# (número, origem na issue, fragmentos que a decisão precisa ter)
LACUNAS = (
    (1, "corpo, linha 103", ("named_error_payload", "error.recovery", "exemplo de número inteiro")),
    (2, "corpo, linha 122", ("closing_refused", "nunca `operator_refusal`")),
    (3, "corpo, linha 142", ("requisição real", "test_unhandled_exception_alert.py", "JSON fixo")),
    (4, "comentário 1, linha 113", ("continua `ValueError` e vira 500", "nunca `OperatorRefusal`")),
    (5, "comentário 1, linha 166", ("quatro caminhos da tabela", "CODIGO_NOVO")),
    (6, "comentário 1, linha 166", ("não por chamada direta ao `server_error`", "enviado à mão")),
    (7, "comentário 2, linha 85", ("shopman/shop/tests/test_unhandled_exception_alert.py",)),
    (8, "comentário 2, linha 79", ("test_pos_padroes_no_cadastro_novo.py", "error.recovery", "field")),
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(texto: str, numero: int) -> str:
    """O trecho da decisão da lacuna ``numero``, até a próxima lacuna."""
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


@pytest.mark.parametrize(("numero", "origem", "fragmentos"), LACUNAS)
def test_lacuna_decidida_na_ficha(numero, origem, fragmentos):
    texto = _texto(FICHA)
    assert "## Decisões da auditoria #4805" in texto, "a ficha não registra a decisão da auditoria"
    trecho = _decisao(texto, numero)
    assert f"Lacuna {numero} ({origem})" in trecho, f"a ficha não separa a lacuna {numero}"
    for fragmento in fragmentos:
        assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"


def test_o_aceite_da_ficha_lista_os_quatro_testes_do_contrato():
    cabecalho = _cabecalho(_texto(FICHA))
    for caminho in TESTES_DO_ACEITE:
        assert caminho in cabecalho["aceite"], f"o aceite da ficha não lista {caminho}"


def test_os_quatro_testes_do_aceite_cobrem_o_contrato():
    o1 = _texto(RAIZ / "shopman/backstage/tests/test_o1_recusa_honesta.py")
    assert '{"detail": api_errors.UNAVAILABLE_DETAIL}' in o1, "o aceite O1 não confere o JSON fixo do 500"

    extra = _texto(RAIZ / "shopman/backstage/tests/test_o1_recusa_extra.py")
    assert "CODIGO_NOVO" in extra, "a cobertura extra não prova o código desconhecido do CatalogError"

    alerta = _texto(RAIZ / "shopman/shop/tests/test_unhandled_exception_alert.py")
    assert "Client(raise_request_exception=False)" in alerta, "o alerta não é provado numa requisição real"
    assert 'OperatorAlert.objects.filter(type="unhandled_exception").exists()' in alerta, (
        "o alerta não é conferido na requisição real"
    )

    padroes = _texto(RAIZ / "shopman/shop/tests/test_pos_padroes_no_cadastro_novo.py")
    assert '"fiscal_prefs_invalid"' in padroes, "o JSON da recusa de fiscal_prefs não tem o código"
    assert '"recovery": "Confira CPF na nota e envio por e-mail."' in padroes, (
        "o JSON da recusa de fiscal_prefs não tem a saída"
    )


def test_a_ficha_do_reparo_entra_no_trilho_rapido_fechada():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["id"] == "DEV-2026-1054"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "docs/frentes/DEV-2026-304.md" in tarefa["pode_tocar"]


def test_o_compromisso_esta_feito_com_a_prova():
    dado = json.loads(_texto(COMPROMISSO))
    assert dado["estado"] == "FEITO"
    assert ISSUE in dado["prova"]
    assert ACEITE in dado["prova"]
