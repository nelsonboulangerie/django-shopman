"""Aceite do reparo das lacunas da auditoria #4795 e #4807 na ficha DEV-2026-302.

A auditoria do PR #4786 mediu duas lacunas na ficha que documenta a deduplicação da FAQ pública
por assunto; a auditoria do PR #4802 mediu de novo a primeira, na #4807:

1. "Posso encomendar para outro dia? Preciso pagar antes?" é classificada como ``preorder`` e
   escondida. A resposta operacional só diz a janela de data, e o fato de a encomenda ser paga
   antecipadamente desaparece.
2. "Tem opção sem lactose?" é classificada como ``allergens`` pelo padrão ``lactose`` e escondida.
   O aviso genérico de alérgenos não responde se existe a opção sem lactose.

As duas lacunas pedem decisão de produto e copy do dono. O reparo registra a decisão pendente na
issue #4958 e mantém o comportamento do main; nenhum texto de cliente muda.

No main de antes este aceite falha por ``AssertionError``: a ficha desta frente não existe. No PR,
ele lê a ficha nova e o código do comportamento medido; não toca banco, rede nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
NOVA = RAIZ / "docs/frentes/DEV-2026-1050.md"
FAQ = RAIZ / "shopman/shop/models/faq.py"
PUBLICA = RAIZ / "shopman/storefront/presentation/public_information.py"
ACEITE = "docs/tests/test_lacunas_4795.py"
ISSUE = "#4958"
CASO_PAGAMENTO = "Posso encomendar para outro dia? Preciso pagar antes?"
CASO_LACTOSE = "Tem opção sem lactose?"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_lacuna_1_o_pagamento_antecipado_fica_registrado_com_a_issue():
    texto = _texto(NOVA)
    assert CASO_PAGAMENTO in texto, "a ficha não nomeia a curada do pagamento antecipado"
    assert "paga antecipadamente" in texto, "a ficha não registra o fato que a curada trazia"
    assert ISSUE in texto, "a ficha não aponta para a issue da decisão"
    assert "Lacuna 1:" in texto, "a ficha não separa a lacuna 1"


def test_lacuna_2_a_opcao_sem_lactose_fica_registrada_com_a_issue():
    texto = _texto(NOVA)
    assert CASO_LACTOSE in texto, "a ficha não nomeia a curada da opção sem lactose"
    assert "Produzimos com trigo, leite e ovos." in texto, (
        "a ficha não registra o aviso genérico que esconde a curada"
    )
    assert ISSUE in texto, "a ficha não aponta para a issue da decisão"
    assert "Lacuna 2:" in texto, "a ficha não separa a lacuna 2"


def test_a_ficha_registra_as_tres_saidas_e_o_comportamento_que_ficou():
    texto = _texto(NOVA)
    for saida in (
        "enriquecer a resposta operacional",
        "manter a curada visível",
        "reescrever a curada",
    ):
        assert saida in texto, f"a ficha não registra a saída {saida!r}"
    prosa = " ".join(texto.split())
    assert "comportamento do main continua igual" in prosa, (
        "a ficha não diz que o comportamento do main fica como está"
    )
    assert "nenhum texto de cliente muda" in prosa, "a ficha promete mudar texto de cliente"
    assert "decisão de produto e de copy do dono" in texto, "a ficha não atribui a decisão ao dono"


def test_o_codigo_do_main_ainda_tem_o_comportamento_medido():
    faq = _texto(FAQ)
    assert "lactose" in faq, "o padrão de allergens não tem mais lactose; a ficha precisa ser revista"
    publica = _texto(PUBLICA)
    assert "& operational_refs" in publica, (
        "a interseção por assunto não existe mais; a ficha precisa ser revista"
    )


def test_a_frente_o_trilho_e_o_aceite_estao_registrados():
    cabecalho = _cabecalho(_texto(NOVA))
    assert cabecalho["id"] == "DEV-2026-1050"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "docs/frentes/DEV-2026-1050.md" in tarefa["pode_tocar"]
    assert "docs/coordination/commitments/DEV-2026-1050.json" in tarefa["pode_tocar"]
