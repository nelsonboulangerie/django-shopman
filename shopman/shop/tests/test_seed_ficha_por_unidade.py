"""A ficha de produto do seed fala por unidade, e isso não moveu um grama.

Lê o `seed.py` como dado, sem rodá-lo (mesmo gesto do
`test_seed_catalog_coerente`): rodar o seed custa minutos e monta 700 dias de
histórico, e o que está em jogo aqui é aritmética de tabela.

O que estes testes protegem é a promessa do WP-FICHA-DE-PRODUTO-E-PROMESSA §A:
a ficha da baguete passou a dizer "0,280 kg de Massa Tradição rendem 1 un" no
lugar de "7 kg rendem 25 un". É **reexpressão** — a razão não muda, então o
consumo por fornada tem de ser idêntico ao centésimo de grama. A tabela
`LOTE_ANTIGO` é o registro histórico de como cada ficha estava escrita antes;
sem ela a comparação seria circular (dividir o número novo pelo número novo).

⚠️ `LOTE_ANTIGO` e `FORMULA_EM_KG` são REGISTRO, não regra. Quando o dono mudar
uma receita de verdade — a baguete passar a levar 300 g de massa —, o teste vai
acusar, e o certo é **atualizar a linha daquela ficha** dizendo no commit que a
receita mudou. O que ele existe para pegar é o contrário: a receita mudando sem
ninguém ter decidido, por causa de uma conta.
"""

from __future__ import annotations

import ast
import pathlib
from decimal import Decimal

import pytest

SEED = pathlib.Path(__file__).resolve().parents[3] / "config/management/commands/seed.py"

#: O seed grava em GRAMA desde 24/09/2026 (a unidade-base da casa, ADR-024 emendada).
#: As tabelas abaixo são registro histórico e ficam em kg: a leitura converte.
GRAMAS_POR_QUILO = Decimal("1000")
PREP_PREFIXES = ("massa-", "recheio-", "creme-", "molho-", "salada-", "vinagrete-", "manteiga-")

#: As 42 fichas que rendem UNIDADE, como estavam escritas por lote antes do
#: WP-FICHA-DE-PRODUTO-E-PROMESSA: (rendimento, {insumo: quantidade}).
#:
#: ⚠️ Seis linhas trocaram de MASSA em 22/09/2026, e não por conta: o dono leu a
#: lista e corrigiu o que um agente tinha inferido. Bichinhos (coelhinho,
#: ursinho, porquinho) são de BUTTER, não brioche; o pain aux raisins é de
#: BRIOCHE ("folhado foi confusão de agente de IA"); as duas baguetes pequenas
#: saem da massa da CIABATTA, de casca mais fina. Só o nome da massa mudou — a
#: quantidade por fornada é a mesma ao miligrama, que é o que este teste mede.
LOTE_ANTIGO: dict[str, tuple[str, dict[str, str]]] = {
    "baguete": ("25", {"MASSA-TRADICAO": "7.000"}),
    "campagne": ("10", {"MASSA-CAMPAGNE": "3.400"}),
    "ciabatta": ("20", {"MASSA-CIABATTA": "4.100"}),
    # ⚠️ As seis focaccias mudaram de MASSA em 24/09/2026, por decisão do dono:
    # 400 g crus em toda grande e 110 g em toda pequena; a CBT ganhou a
    # proporção dele (queijo e sal na montagem). Linha atualizada no mesmo lote de
    # antes (é ele que dá a régua da capacidade), não conta.
    "focaccia-dia": ("8", {"MASSA-CIABATTA": "3.200", "AZEITE-EXTRAVIRGEM": "0.096", "SAL-GROSSO": "0.032", "ALECRIM-FRESCO": "0.0008"}),
    "shokupan": ("12", {"MASSA-FORMA": "4.800"}),
    "kuro-pan": ("8", {"MASSA-KUROPAN": "2.240"}),
    "croissant": ("48", {"MASSA-CROISSANT": "3.840"}),
    "pain-chocolat": ("36", {"MASSA-CROISSANT": "2.880", "CHOCOLATE-BATON-MEIOAMARGO": "0.720"}),
    "coelhinho": ("16", {"MASSA-BUTTER": "0.960", "CREME-CHOCOLATE": "0.640"}),
    "folhado-dia": ("12", {"MASSA-FOLHADO": "0.744", "RECHEIO-MACA": "0.240"}),
    "bichon": ("12", {"MASSA-FOLHADO": "0.960", "CREME-LIMAO": "0.240"}),
    "madeleine": ("24", {"MASSA-MADELEINE": "0.672"}),
    # ⚠️ Mudou de receita em 21/11/2026, por decisão do dono: a Baguete Lanche
    # toma o lugar da Mini Baguete com 170 g de massa ciabatta (eram 260 g).
    # Linha atualizada no mesmo lote de antes, que dá a régua da capacidade.
    "baguete-lanche": ("12", {"MASSA-CIABATTA": "2.040"}),
    "batard": ("10", {"MASSA-TRADICAO": "3.200"}),
    "baguete-gergelim-pequena": ("12", {"MASSA-CIABATTA": "1.980", "GERGELIM": "0.060"}),
    "italiano-rustico": ("8", {"MASSA-TRADICAO": "3.840"}),
    "baguette-campagne": ("12", {"MASSA-CAMPAGNE": "3.600"}),
    "campagne-redondo": ("10", {"MASSA-CAMPAGNE": "3.400"}),
    "pita": ("24", {"MASSA-PITA": "0.720"}),
    "focaccia-cebola-bacon-tomilho": ("6", {"MASSA-CIABATTA": "2.400", "RECHEIO-CEBOLA-BACON-TOMILHO": "1.632", "QUEIJO-COLONIAL": "0.240", "AZEITE-EXTRAVIRGEM": "0.072", "SAL-GROSSO": "0.024"}),
    "focaccia-cebola-roxa": ("6", {"MASSA-CIABATTA": "2.400", "RECHEIO-CEBOLA-AZAPAS": "0.270"}),
    "mini-focaccia-alecrim": ("12", {"MASSA-CIABATTA": "1.320", "AZEITE-EXTRAVIRGEM": "0.096", "SAL-GROSSO": "0.012", "ALECRIM-FRESCO": "0.0006"}),
    "mini-focaccia-cebola-bacon-tomilho": ("12", {"MASSA-CIABATTA": "1.320", "RECHEIO-CEBOLA-BACON-TOMILHO": "0.816", "QUEIJO-COLONIAL": "0.192", "AZEITE-EXTRAVIRGEM": "0.096", "SAL-GROSSO": "0.012"}),
    "mini-focaccia-cebola-roxa": ("12", {"MASSA-CIABATTA": "1.320", "RECHEIO-CEBOLA-AZAPAS": "0.168"}),
    "croissant-mini": ("24", {"MASSA-CROISSANT": "0.864"}),
    "pain-aux-raisins": ("12", {"MASSA-BRIOCHE": "0.480", "CREME-BAUNILHA": "0.216", "PASSAS": "0.120"}),
    "maca": ("12", {"MASSA-FOLHADO": "0.960", "RECHEIO-MACA": "0.360"}),
    "croissant-presunto-queijo": ("12", {"MASSA-CROISSANT": "0.720", "PRESUNTO-DEFUMADO": "0.180", "QUEIJO-MINAS-PADRAO": "0.180"}),
    "folhado-frango": ("12", {"MASSA-FOLHADO": "1.140", "RECHEIO-FRANGO": "0.420"}),
    "mini-folhado-frango": ("12", {"MASSA-FOLHADO": "0.696", "RECHEIO-FRANGO": "0.264"}),
    # Butter como os outros pães-bicho (ele, 23/09). A ficha dizia FORMA.
    "caranguejo": ("16", {"MASSA-BUTTER": "0.608", "GERGELIM": "0.032"}),
    "kuro-pan-burger": ("12", {"MASSA-KUROPAN": "1.080"}),
    "brioche-nanterre": ("8", {"MASSA-BRIOCHE": "1.920"}),
    "brioche-chocolat": ("24", {"MASSA-BRIOCHE": "0.816", "CHOCOLATE-GOTAS-AOLEITE": "0.192"}),
    "mini-brioche-bun-gergelim": ("24", {"MASSA-BRIOCHE": "0.720", "GERGELIM": "0.048"}),
    "ursinho": ("12", {"MASSA-BUTTER": "0.960", "CREME-BAUNILHA": "0.360"}),
    "porquinho": ("12", {"MASSA-BUTTER": "0.960", "CREME-BAUNILHA": "0.360"}),
    "challah": ("8", {"MASSA-BUTTER": "2.400"}),
    "hot-dog-vienna": ("12", {"MASSA-BUTTER": "0.720", "SALSICHA-VIENNA": "0.600"}),
    "mini-hot-dog-vienna": ("12", {"MASSA-BUTTER": "0.480", "SALSICHA-VIENNA": "0.300"}),
    "deli-milho-bacon": ("12", {"MASSA-BUTTER": "0.840", "MILHO-VERDE-CONSERVA": "0.240", "BACON": "0.120", "SALSINHA-DESIDRATADA": "0.012"}),
    "cornet-chocolate": ("12", {"MASSA-BUTTER": "0.576", "CREME-CHOCOLATE": "0.144"}),
}

#: As 25 fórmulas (saída em kg) que este WP NÃO toca: (rendimento, soma dos
#: insumos, número de linhas). Uma fórmula por unidade não quer dizer nada — 1 kg
#: de Massa Tradição não é "uma" de nada.
FORMULA_EM_KG: dict[str, tuple[str, str, int]] = {
    # As quatro da aba Fx (dono, 02/10/2026): cópia da versão publicada no alpha.
    "creme-levain": ("3", "3.000", 4),
    "massa-pasta-autolizada": ("8.4", "8.500", 2),
    "massa-yudane": ("1.9", "2.000", 2),
    "massa-tradicao": ("1.84", "1.840", 4),
    "massa-campagne": ("1.8", "1.800", 6),
    "massa-ciabatta": ("2.02", "2.020", 5),
    "massa-forma": ("8.2", "8.554", 7),
    "massa-croissant": ("9", "9.456", 7),
    "massa-brioche": ("8", "8.040", 6),
    "massa-kuropan": ("8.2", "8.704", 8),
    "massa-folhado": ("9.5", "9.890", 4),
    "massa-madeleine": ("4.9", "5.000", 5),
    "recheio-maca": ("5", "5.080", 4),
    "creme-baunilha": ("5", "5.202", 5),
    "creme-limao": ("3", "3.405", 8),
    "massa-butter": ("8.5", "8.898", 7),
    "massa-pita": ("8.2", "8.387", 6),
    "recheio-frango": ("2.94", "4.10034", 10),
    "recheio-cebola-bacon-tomilho": ("2.717", "2.717", 6),
    "recheio-cebola-azapas": ("2.8", "3.037", 3),
    "molho-bechamel": ("2.835", "4.077", 10),
    "creme-chocolate": ("2.925", "2.925", 3),
    "creme-leite-ovos": ("1.9", "1.900313", 5),
    # Pré-preparos que nasceram com as fichas da casa (24/09/2026).
    "molho-caramelo": ("2.1", "2.532", 4),
    "manteiga-wasabi": ("1.035", "1.035", 2),
    "recheio-cebolas-assadas": ("1.47", "3.657", 6),
    "salada-da-casa": ("1.6", "1.600", 5),
    "vinagrete-frances": ("0.825", "0.825", 7),
    # A cobertura do melonpan (dono, 21/11/2026, #2925): básica, a conferir.
    "massa-cobertura-melonpan": ("0.78", "0.780", 4),
}

#: ⚠️ Sete fórmulas acima mudaram de receita DE VERDADE em 24/09/2026 — não por
#: conta: o dono decidiu que as fichas da casa são as da planilha «Ficha Técnica
#: - Maysa» (F2 do WP-FICHAS-REAIS-DA-CASA), e as linhas foram atualizadas como o
#: docstring manda. O rendimento de ANTES fica aqui, porque é a régua da
#: capacidade provisória (que continua a mesma em valor absoluto).
RENDIMENTO_ANTES_DA_FICHA_DA_CASA: dict[str, str] = {
    "creme-limao": "3",
    "recheio-frango": "3.2",
    "recheio-cebola-bacon-tomilho": "2.7",
    "molho-bechamel": "2.9",
    "creme-chocolate": "2.9",
    "salada-da-casa": "1.8",
    "vinagrete-frances": "0.9",
    "creme-leite-ovos": "2",
    # Mudaram de receita em 02/10/2026, pela aba Fx da planilha de custos
    # (versão publicada no alpha, `<ref>@2`; «Seed: sim» do dono). A régua da
    # capacidade continua o rendimento de antes.
    "creme-levain": "5",
    "massa-tradicao": "10",
    "massa-campagne": "10",
    "massa-ciabatta": "10",
}

#: Fichas que NASCERAM com a ficha da casa: não há rendimento de antes, e a
#: capacidade é a declarada na tabela — um lote por dia, dito como tal.
NASCIDAS_DA_FICHA_DA_CASA = frozenset({
    "molho-caramelo", "manteiga-wasabi", "recheio-cebolas-assadas",
    # Nasceu da palavra do dono em 21/11/2026 (#2925), sem rendimento de antes.
    "massa-cobertura-melonpan",
})

#: Montagem e bebida: ficha inativa (não é fornada), que já nascia por unidade.
MONTAGEM_E_BEBIDA = frozenset({
    "queijo-quente", "croque-monsieur", "croque-madame", "croque-complet", "jambon-beurre",
    "pain-perdu", "espresso", "espresso-macchiato", "cappuccino",
    "mochaccino", "mocha", "caffe-latte", "chocolate-quente", "cha-camille", "cha-rouge",
    "cha-sophie", "cha-bleu", "cha-hibisco", "soft-chai-citrico", "vienna-gelado",
    "cha-tonica-frutas-vermelhas",
    # Melonpan com sorvete, montado na hora (dono, 21/11/2026, #2925).
    "melon-iced-sando",
})

#: Montado com antecedência, em lote e com validade, que a ficha "Na hora" gasta
#: (dono, 17/12/2026: o Croque Monsieur). Nasceu por unidade, e a capacidade é a
#: provisória que a ficha do item vendido já tinha. {ref: ficha que o gasta}.
MONTADO_ANTES = {"montado-croque-monsieur": "croque-monsieur"}

#: Peças que NASCERAM por unidade em 21/11/2026 (#2925): as três de tradição
#: com o peso da aba TRAD da RECEITAS 2.4, e as outras pela palavra do dono no
#: mesmo dia. Sem lote antigo, a ficha É o registro. {ref: {insumo: quilos por
#: peça}}. A capacidade é a provisória das peças restauradas, declarada na tabela.
PECAS_DA_RECEITAS_24: dict[str, dict[str, str]] = {
    "fendu": {"MASSA-TRADICAO": "0.130"},
    "tabatiere": {"MASSA-TRADICAO": "0.130"},
    "pao-hamburguer": {"MASSA-TRADICAO": "0.130"},
    "baguete-gergelim": {"MASSA-CIABATTA": "0.280", "GERGELIM": "0.020"},
    "campagne-passas-castanhas": {
        "MASSA-CAMPAGNE": "0.450", "PASSAS": "0.050", "CASTANHA-CAJU": "0.050", "CASTANHA-DO-PARA": "0.050",
    },
    "brioche-burger-bun": {"MASSA-BRIOCHE": "0.060"},
    "pao-hot-dog": {"MASSA-BUTTER": "0.060"},
    # O creme de chocolate é o ALTERNATIVO ao de baunilha (`is_optional`).
    "cornet": {"MASSA-BUTTER": "0.030", "CREME-BAUNILHA": "0.040", "CREME-CHOCOLATE": "0.040"},
    "melonpan": {"MASSA-BUTTER": "0.030", "MASSA-COBERTURA-MELONPAN": "0.022"},
}

#: Uma quantidade planejada qualquer, para comparar o consumo por fornada. Não é
#: redonda de propósito: fornada de 37 peças pega erro de arredondamento que
#: fornada de 100 esconderia.
FORNADA = Decimal("37")

#: Resolução em que duas quantidades em quilo são a mesma quantidade.
MILIGRAMA = Decimal("0.000001")


@pytest.fixture(scope="module")
def arvore():
    return ast.parse(SEED.read_text())


def _no_da_atribuicao(arvore, nome):
    for node in ast.walk(arvore):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == nome:
            return node.value
    raise AssertionError(f"`{nome}` não encontrado no seed")


@pytest.fixture(scope="module")
def fichas(arvore):
    """As fichas do seed: {ref: (rendimento, {insumo: quantidade})}.

    `literal_eval` recusa `Decimal("...")`, então o valor é lido do argumento
    da chamada, que é sempre literal.
    """
    saida: dict[str, tuple[Decimal, dict[str, Decimal]]] = {}
    for elemento in _no_da_atribuicao(arvore, "recipes_data").elts:
        campos = {
            chave.value: valor
            for chave, valor in zip(elemento.keys, elemento.values, strict=True)
            if isinstance(chave, ast.Constant)
        }
        itens = {}
        for tupla in campos["items"].elts:
            itens[tupla.elts[0].value] = _decimal_literal(tupla.elts[1]) / GRAMAS_POR_QUILO
        ref = campos["ref"].value
        rendimento = _decimal_literal(campos["batch_size"])
        if ref.startswith(PREP_PREFIXES):
            rendimento /= GRAMAS_POR_QUILO
        saida[ref] = (rendimento, itens)
    return saida


@pytest.fixture(scope="module")
def capacidade(arvore):
    return ast.literal_eval(_no_da_atribuicao(arvore, "PROVISIONAL_CAPACITY_PER_DAY"))


def _decimal_literal(node) -> Decimal:
    assert isinstance(node, ast.Call) and node.func.id == "Decimal", (
        f"quantidade que não é `Decimal(\"...\")` na linha {node.lineno}"
    )
    return Decimal(node.args[0].value)


class TestFichaPorUnidade:
    def test_toda_ficha_de_peca_rende_uma_unidade(self, fichas):
        for ref in LOTE_ANTIGO:
            rendimento, _itens = fichas[ref]
            assert rendimento == Decimal("1"), f"{ref} ainda rende lote"

    def test_o_consumo_por_fornada_e_identico_ao_de_antes(self, fichas):
        """A prova do WP: reexpressar não move insumo.

        Antes: `fornada ÷ rendimento_antigo × quantidade_antiga`.
        Depois: `fornada ÷ 1 × quantidade_nova`.
        Para toda ficha, toda linha, os dois números têm de ser o MESMO.

        A igualdade das razões é conferida por multiplicação cruzada, que é
        exata; a conta da fornada aparece do lado para a mensagem de falha dizer
        quantos quilos estariam em jogo. A divisão de `Decimal` deixa cauda em
        rendimento não exato (37 ÷ 36), então ela é comparada no miligrama, que
        é fino demais para a bancada e grosso demais para a cauda.
        """
        for ref, (rendimento_antigo, itens_antigos) in LOTE_ANTIGO.items():
            rendimento_novo, itens_novos = fichas[ref]
            assert set(itens_novos) == set(itens_antigos), f"{ref} ganhou ou perdeu insumo"
            for sku, quantidade_antiga in itens_antigos.items():
                antes = FORNADA / Decimal(rendimento_antigo) * Decimal(quantidade_antiga)
                depois = FORNADA / rendimento_novo * itens_novos[sku]
                assert Decimal(quantidade_antiga) * rendimento_novo == itens_novos[sku] * Decimal(rendimento_antigo), (
                    f"{ref}/{sku}: a razão mudou — fornada de {FORNADA} consumia {antes} "
                    f"e passou a consumir {depois}"
                )
                assert antes.quantize(MILIGRAMA) == depois.quantize(MILIGRAMA), (
                    f"{ref}/{sku}: fornada de {FORNADA} consumia {antes} e passou a consumir {depois}"
                )

    def test_a_peca_por_unidade_sai_em_miligrama_redondo(self, fichas):
        """Nada de 0,2799 g: a reexpressão dividiu exato, sem resto escondido.

        Era grama redondo até 24/09/2026; o alecrim de 0,1 g da focaccia (dono)
        é o motivo de a base ter virado o grama, e a régua desceu com ela.
        """
        for ref in LOTE_ANTIGO:
            _rendimento, itens = fichas[ref]
            for sku, quantidade in itens.items():
                miligramas = quantidade * 1_000_000
                assert miligramas == miligramas.to_integral_value(), f"{ref}/{sku} não fecha em miligrama"
                assert miligramas > 0, f"{ref}/{sku} zerou"

    def test_as_formulas_em_kg_nao_mudaram(self, fichas):
        for ref, (rendimento, soma, linhas) in FORMULA_EM_KG.items():
            rendimento_atual, itens = fichas[ref]
            assert rendimento_atual == Decimal(rendimento), f"{ref} mudou de rendimento"
            assert len(itens) == linhas, f"{ref} mudou de número de insumos"
            assert sum(itens.values(), Decimal("0")) == Decimal(soma), f"{ref} mudou de soma"

    def test_a_ficha_de_montagem_e_bebida_ja_era_por_unidade(self, fichas):
        for ref in MONTAGEM_E_BEBIDA:
            rendimento, _itens = fichas[ref]
            assert rendimento == Decimal("1")

    def test_a_peca_da_receitas_24_e_a_massa_da_aba_por_unidade(self, fichas):
        for ref, itens_esperados in PECAS_DA_RECEITAS_24.items():
            rendimento, itens = fichas[ref]
            assert rendimento == Decimal("1"), f"{ref} rende lote"
            assert itens == {sku: Decimal(qtd) for sku, qtd in itens_esperados.items()}, f"{ref} mudou"

    def test_o_montado_antes_rende_uma_peca_que_a_ficha_na_hora_gasta(self, fichas):
        for ref, quem_gasta in MONTADO_ANTES.items():
            rendimento, _itens = fichas[ref]
            assert rendimento == Decimal("1"), f"{ref} rende lote"
            assert quem_gasta in MONTAGEM_E_BEBIDA

    def test_as_tres_familias_cobrem_o_seed_inteiro(self, fichas):
        conhecidas = (
            set(LOTE_ANTIGO) | set(FORMULA_EM_KG) | set(MONTAGEM_E_BEBIDA) | set(PECAS_DA_RECEITAS_24)
            | set(MONTADO_ANTES)
        )
        assert set(fichas) == conhecidas, (
            "ficha nova ou removida no seed sem passar por este teste: "
            f"{sorted(set(fichas) ^ conhecidas)}"
        )


class TestCapacidadeProvisoria:
    """A capacidade parou de ser `3 × rendimento`, mas o NÚMERO não mudou."""

    def test_cada_ficha_tem_capacidade_declarada(self, fichas, capacidade):
        assert set(capacidade) == set(fichas), (
            "a tabela de capacidade e as fichas divergiram: "
            f"{sorted(set(capacidade) ^ set(fichas))}"
        )

    def test_a_capacidade_da_peca_e_a_mesma_de_antes(self, capacidade):
        for ref, (rendimento_antigo, _itens) in LOTE_ANTIGO.items():
            assert capacidade[ref] == int(Decimal(rendimento_antigo) * 3), (
                f"{ref}: a capacidade absoluta mudou, e a decisão dela é do dono"
            )

    def test_a_capacidade_da_formula_e_da_montagem_e_a_mesma_de_antes(self, fichas, capacidade):
        """A régua é o rendimento de antes; onde a receita mudou, o registrado."""
        for ref in (set(FORMULA_EM_KG) | MONTAGEM_E_BEBIDA) - NASCIDAS_DA_FICHA_DA_CASA:
            rendimento, _itens = fichas[ref]
            if ref in RENDIMENTO_ANTES_DA_FICHA_DA_CASA:
                rendimento = Decimal(RENDIMENTO_ANTES_DA_FICHA_DA_CASA[ref])
            # Fórmula conta capacidade em gramas/dia desde 24/09; a régua é em kg.
            atual = Decimal(capacidade[ref]) / GRAMAS_POR_QUILO if ref in FORMULA_EM_KG else capacidade[ref]
            assert atual == int(rendimento * 3), f"{ref}: a capacidade absoluta mudou"

    def test_a_capacidade_do_montado_e_a_que_o_item_vendido_tinha(self, capacidade):
        for ref, quem_gasta in MONTADO_ANTES.items():
            assert capacidade[ref] == capacidade[quem_gasta], f"{ref}: a capacidade nasceu de outro número"

    def test_a_capacidade_nao_e_mais_derivada_do_rendimento(self, arvore):
        """Baguete a 75/dia com rendimento 1: a conta velha daria 3."""
        fonte = SEED.read_text()
        assert 'int(rd["batch_size"] * Decimal("3"))' not in fonte
        assert 'PROVISIONAL_CAPACITY_PER_DAY[rd["ref"]]' in fonte
