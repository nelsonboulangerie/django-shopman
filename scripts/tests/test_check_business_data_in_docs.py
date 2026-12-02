from __future__ import annotations

import pytest

from scripts import check_business_data_in_docs as guard


@pytest.mark.parametrize(
    "line",
    [
        "Salgados faturaram R$ 136 mil em 2025.",
        "A queda foi de R$ 1,2 milhão.",
        "Receita do balcão: R$ 86k no ano.",
        "O faturamento de 2026 ficou em 86 mil.",
        "Faturamento de R$ 25.000 no mês.",
        "Lucro de R$ 3.200 em novembro.",
        "Dívida total até R$ 40 mil.",
        "Empréstimo de R$ 40.000 para o forno.",
        "Serviço da dívida abaixo de 30% do caixa.",
        "50% da venda vira comissão para quem faz a rota.",
        "A comissão é metade do que vender.",
    ],
)
def test_reprova_dado_de_negocio(line):
    assert guard.line_problems(line)


@pytest.mark.parametrize(
    "line",
    [
        "Croissant a R$ 12,90 no balcão.",
        "Dívida só para ativo que se paga com folga.",
        "A comissão não é campo da diretriz: mora no contrato.",
        "Limiares de dívida: medido, no B.I. do dono.",
        "Faturamento: medido, no B.I. do dono.",
        "10 mil pedidos por mês no teste de carga.",
        "Desconto de 20% no Ontem.",
        "Comissão do iFood de 12%. <!-- dado-publico: tabela publicada do iFood -->",
        "Fatura de novembro: 725 mil min Linux grátis.",
        "Resolvem ~80% da dívida de qualidade.",
        "Adesão de R$ 683 + anuidade por faixa de faturamento.",
        "O usuário `diofer` do seed opera a Cozinha.",
        "Diofer usou a estação de Separação.",
        "Histórico inventa dívida: R$ 30,00 de R$ 40,00 estornado.",
        "O 13K liga o fechamento e impede nova dívida.",
    ],
)
def test_aprova_o_que_nao_e_dado_de_negocio(line):
    assert guard.line_problems(line) == []


def test_nome_de_parceiro_pelo_hash_sem_acento_nem_caixa():
    assert guard.line_problems("A rota do DIÓFER sai às 18h.") == ["nome de parceiro"]
    assert guard.line_problems("Parceria com o Diofer no Tesouro.") == ["nome de parceiro"]
    assert guard.name_hash("Diófer") in guard.PARTNER_NAME_HASHES


def test_olha_so_linha_acrescentada_em_markdown_e_docs():
    diff = "\n".join(
        [
            "diff --git a/docs/plans/X.md b/docs/plans/X.md",
            "--- a/docs/plans/X.md",
            "+++ b/docs/plans/X.md",
            "@@ -10,1 +10,2 @@",
            "-Faturamento de R$ 136 mil.",
            "+Faturamento: medido, no B.I. do dono.",
            "+Comissão de 50% para a rota.",
            "diff --git a/config/seed.py b/config/seed.py",
            "--- a/config/seed.py",
            "+++ b/config/seed.py",
            "@@ -1,0 +1,1 @@",
            '+PRICE = "R$ 136 mil"',
            "diff --git a/README.md b/README.md",
            "--- /dev/null",
            "+++ b/README.md",
            "@@ -0,0 +1,1 @@",
            "+Receita de R$ 50 mil.",
        ]
    )
    assert guard.findings(diff) == [
        "docs/plans/X.md:11: comissão",
        "README.md:1: faturamento",
    ]
