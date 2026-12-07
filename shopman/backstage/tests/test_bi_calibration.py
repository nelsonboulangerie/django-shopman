"""Os dois comandos que preparam a curadoria e a calibração (F2 + F3).

O que estes testes guardam:

- a proposta **nunca se passa por curadoria** (`reviewed=False`), porque o nome
  do produto engana e número sobre palpite não pode parecer conferido;
- o que o mapa não alcança sai **listado**, nunca chutado;
- as variantes do `bi_calibrate` **remapeiam a leitura**, sem regra alternativa —
  duas regras seriam duas verdades a manter.
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.backstage.models import (
    ConsumptionRole,
    HistoricalSale,
    HistoricalSaleItem,
    ProductConsumptionTag,
    Reading,
)
from shopman.backstage.tests.support import historical_batch


@pytest.fixture
def roles(db):
    return {
        reading: ConsumptionRole.objects.create(ref=ref, label=label, reading=reading)
        for ref, label, reading in [
            ("consome-aqui", "Consome aqui", Reading.ANCHOR),
            ("leva", "Leva", Reading.TAKEAWAY),
            ("hibrido", "Híbrido", Reading.HYBRID),
        ]
    }


@pytest.fixture
def catalog(db):
    """Um cardápio mínimo com as coleções que o proponente conhece."""
    from shopman.offerman.models import Collection, CollectionItem, Product

    made = {}
    for ref, name in [("bebidas-quentes", "Bebidas quentes"), ("rusticos", "Rústicos"),
                      ("macios", "Macios"), ("balcao", "Balcão")]:
        made[ref] = Collection.objects.create(ref=ref, name=name)
    for sku, name, collections in [
        ("CAFE", "Café", ["bebidas-quentes"]),
        ("PAO", "Pão francês", ["rusticos"]),
        ("CROISSANT", "Croissant", ["macios"]),
        ("MISTERIO", "Produto do balcão", ["balcao"]),
        ("DOIS-MUNDOS", "Ambíguo", ["bebidas-quentes", "rusticos"]),
    ]:
        product = Product.objects.create(sku=sku, name=name)
        for collection_ref in collections:
            CollectionItem.objects.create(collection=made[collection_ref], product=product)
    return made


def _run(command, *args):
    out = StringIO()
    call_command(command, *args, stdout=out, stderr=out)
    return out.getvalue()


# ── O proponente ─────────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_proposal_never_passes_as_curation(roles, catalog):
    _run("propose_consumption_tags")
    for tag in ProductConsumptionTag.objects.all():
        assert tag.reviewed is False
        assert "revisar" in tag.note


@pytest.mark.django_db
def test_collections_map_to_readings(roles, catalog):
    _run("propose_consumption_tags")
    tags = {t.sku: t.role.reading for t in ProductConsumptionTag.objects.select_related("role")}
    assert tags["CAFE"] == Reading.ANCHOR
    assert tags["PAO"] == Reading.TAKEAWAY
    assert tags["CROISSANT"] == Reading.HYBRID


@pytest.mark.django_db
def test_what_the_map_cannot_reach_is_listed_not_guessed(roles, catalog):
    output = _run("propose_consumption_tags")
    # "Balcão" agrupa por ONDE vende, não pelo que é — propor dali seria chutar.
    assert not ProductConsumptionTag.objects.filter(sku="MISTERIO").exists()
    assert "MISTERIO" in output
    # Produto em duas coleções que discordam também é decisão de gente.
    assert not ProductConsumptionTag.objects.filter(sku="DOIS-MUNDOS").exists()
    assert "DOIS-MUNDOS" in output


@pytest.mark.django_db
def test_curated_tag_is_never_overwritten_by_a_proposal(roles, catalog):
    ProductConsumptionTag.objects.create(
        sku="CAFE", role=roles[Reading.TAKEAWAY], note="decisão do dono", reviewed=True
    )
    _run("propose_consumption_tags")
    tag = ProductConsumptionTag.objects.select_related("role").get(sku="CAFE")
    assert tag.role.reading == Reading.TAKEAWAY
    assert tag.reviewed is True
    assert tag.note == "decisão do dono"


@pytest.mark.django_db
def test_dry_run_writes_nothing(roles, catalog):
    output = _run("propose_consumption_tags", "--dry-run")
    assert ProductConsumptionTag.objects.count() == 0
    assert "nada gravado" in output


@pytest.mark.django_db
def test_missing_vocabulary_stops_instead_of_half_tagging(db, catalog):
    output = _run("propose_consumption_tags")
    assert "Faltam papéis" in output
    assert ProductConsumptionTag.objects.count() == 0


# ── A calibração ─────────────────────────────────────────────────────────────


@pytest.fixture
def history(roles):
    """Duas vendas: café sozinho, e café com croissant (a cesta em disputa)."""
    now = timezone.now() - timedelta(days=1)
    for external_id, items in [
        (1, [("CAFE", 1)]),
        (2, [("CAFE", 1), ("CROISSANT", 1)]),
    ]:
        sale = HistoricalSale.objects.create(
            batch=historical_batch("yooga"), source="yooga", external_id=external_id, occurred_at=now,
            total_q=1000, payment="Dinheiro",
        )
        for seq, (sku, qty) in enumerate(items):
            HistoricalSaleItem.objects.create(
                sale=sale, seq=seq, product_name=sku, sku=sku,
                qty=Decimal(qty), unit_price_q=500, line_total_q=500,
            )
    ProductConsumptionTag.objects.create(sku="CAFE", role=roles[Reading.ANCHOR], reviewed=True)
    ProductConsumptionTag.objects.create(sku="CROISSANT", role=roles[Reading.HYBRID], reviewed=True)


@pytest.mark.django_db
def test_payment_report_counts_the_raw_forms(history):
    output = _run("bi_calibrate")
    assert "Formas de pagamento" in output
    assert "Dinheiro" in output


@pytest.mark.django_db
def test_unrecognised_payment_form_is_flagged_with_its_own_words(roles):
    HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=9, occurred_at=timezone.now() - timedelta(days=1),
        total_q=500, payment="Fiado do seu Zé",
    )
    output = _run("bi_calibrate")
    assert "NÃO reconhece" in output
    assert "Fiado do seu Zé" in output


@pytest.mark.django_db
def test_the_two_variants_disagree_exactly_where_the_owner_said(history):
    """Café + croissant é a cesta em disputa — e o teste cobra os NÚMEROS.

    base: as duas vendas são consumo local (o croissant acompanha o café).
    ambíguo-leva: a segunda vira "consumiu e levou" — que é exatamente o
    deslocamento que a contraproposta do booleano provoca.
    """
    output = _run("bi_calibrate")

    def counts(mode_label: str) -> list[int]:
        line = next(ln for ln in output.splitlines() if ln.strip().startswith(mode_label))
        return [int(n) for n in re.findall(r"(\d+)\s+\d+[.,]\d%", line)]

    assert counts("Consumiu aqui") == [2, 1]
    assert counts("Consumiu e levou") == [0, 1]
    assert counts("Levou") == [0, 0]


@pytest.mark.django_db
def test_calibration_without_tags_says_what_to_do_instead_of_showing_zeros(db):
    HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=timezone.now() - timedelta(days=1),
        total_q=500, payment="PIX",
    )
    output = _run("bi_calibrate")
    assert "Nenhum SKU etiquetado" in output
    assert "propose_consumption_tags" in output


@pytest.mark.django_db
def test_role_override_adds_a_third_variant_without_a_second_rule(history):
    output = _run("bi_calibrate", "--role", "hibrido=takeaway")
    assert "hibrido=takeaway" in output


# ── O seed não inventa histórico onde já há histórico ────────────────────────


@pytest.mark.django_db
def test_seed_does_not_invent_history_where_real_history_exists():
    """Somar dois anos sintéticos a dois anos reais faria toda leitura ser
    metade ficção — o `source` rotula a série, mas os totais são a soma.
    """
    from config.management.commands.seed import Command

    HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=timezone.now() - timedelta(days=1),
        total_q=1000, payment="PIX",
    )
    created = Command()._seed_long_sales_history({}, days=30)
    assert created == 0
    assert HistoricalSale.objects.count() == 1
    assert HistoricalSale.objects.filter(source="seed").count() == 0


@pytest.mark.django_db
def test_a_previously_seeded_environment_cleans_itself_when_real_data_arrives():
    """Ambiente semeado no passado se limpa ao rodar de novo com dado real."""
    from config.management.commands.seed import Command

    HistoricalSale.objects.create(
        batch=historical_batch("seed"), source="seed", external_id=9, occurred_at=timezone.now() - timedelta(days=2),
        total_q=500, payment="Dinheiro",
    )
    HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=timezone.now() - timedelta(days=1),
        total_q=1000, payment="PIX",
    )
    Command()._seed_long_sales_history({}, days=30)
    assert list(HistoricalSale.objects.values_list("source", flat=True)) == ["yooga"]


# ── O comando cirúrgico: referência sim, operação não ────────────────────────


@pytest.mark.django_db
def test_bi_reference_installs_the_three_tables_and_nothing_else():
    """A guarda que justifica o comando existir.

    Rodar o `seed` completo num ambiente com operação de verdade injetaria venda
    de demonstração junto — e a leitura do B.I. passaria a somar operação real
    com inventada. Este comando instala CADASTRO e não encosta em movimento.
    """
    from shopman.orderman.models import Order, Session
    from shopman.stockman.models import Move

    from shopman.backstage.models import (
        ConsumptionRole,
        DayClosing,
        ProductConsumptionTag,
        SeatingSpot,
    )

    Order.objects.create(ref="REAL-1", channel_ref="pdv",
                         status=Order.Status.COMPLETED, total_q=1000)
    operational_before = (
        Order.objects.count(), Session.objects.count(),
        Move.objects.count(), DayClosing.objects.count(),
    )

    _run("setup_bi_reference")

    # Cinco papéis, três leituras: bebida preparada e bebida pronta leem
    # "consome aqui" e existem porque bebida é fato que o B.I. conta à parte.
    assert ConsumptionRole.objects.count() == 5
    assert set(ConsumptionRole.objects.values_list("reading", flat=True)) == {
        "anchor", "takeaway", "hybrid"
    }
    # O peso de partida é a vocação em graus: ancora ~1, leva ~0, híbrido no meio.
    assert dict(ConsumptionRole.objects.values_list("ref", "eat_in_weight")) == {
        "bebida-preparada": 95, "bebida-pronta": 95, "consome-aqui": 95,
        "leva": 5, "hibrido": 50,
    }
    # 59 SKUs do cardápio 2027 + 61 SKUs do Yooga ("Pães Finos", 18/08) + 4
    # combos pelo NOME + 70 SKUs do Yooga da segunda rodada (cafés, pratos,
    # pães rústicos, 19/08) — tudo curadoria do dono, nada nasce como proposta.
    # ⚠️ Os pacotes PHO4/BBB2 entram etiquetados junto da unidade: venda de
    # bundle grava o SKU do bundle, e sem etiqueta a linha ficaria invisível
    # para a regra de modo de consumo.
    # ⚠️ A soma não é 59+61+4+70. Duas coisas a encolhem, e as duas são certas:
    # os quatro produtos "do dia" deixaram de existir (viraram coleção rotativa
    # sobre os reais), e 27 SKUs passaram a ser etiquetados uma vez só — com o
    # catálogo e o histórico se encontrando no mesmo produto: a linha do Yooga
    # chega à etiqueta pelo de-para, então uma etiqueta cobre os dois (o 27º
    # chegou em 26/08, quando SK morreu fundido na Forma Artesanal, que sempre
    # foi um produto só). Desde 22/09 o catálogo usa os códigos curados, e é o
    # `ProductAlias` que traduz o código do Yooga para eles. Que as duas
    # curadorias CONCORDEM onde se encontram é o que test_seed_catalog_coerente
    # fixa, lendo o seed como dado.
    # ⚠️ Eram 163 até 23/09/2026. Saíram 8 etiquetas porque saíram 8 produtos:
    # o dono marcou `excluir` na planilha de curadoria o Café Coado, o Coffee
    # Float, o Purin, o Tea Jelly, o Pain Grillé, a Tábua, o Combo Petit
    # Déjeuner e a geleia mini ("era ideia, não virou produto"). Etiqueta de
    # SKU que não existe não conta nada — é linha morta, não curadoria perdida.
    # ⚠️ E 155 → 148 em 24/09/2026: saíram os sete placeholders da despensa
    # (MT, QP, CX, BK, GR, LN, THL), todos etiquetados `leva`.
    # ⚠️ E 148 → 147 no mesmo dia: saiu a Cream Soda do dia (CV), etiquetada
    # `bebida-preparada` ("era só uma ideia").
    assert ProductConsumptionTag.objects.count() == 147  # ver a conta acima
    assert ProductConsumptionTag.objects.filter(reviewed=False).count() == 0
    assert ProductConsumptionTag.objects.filter(
        sku__startswith="nome:", role__ref="consome-aqui"
    ).count() == 4
    # A regra da revisão: pão de abastecimento é "leva"; salgado montado e
    # viennoiserie ficam híbridos — a bebida no pedido é que define.
    by_sku = dict(ProductConsumptionTag.objects.values_list("sku", "role__ref"))
    assert by_sku["FORMA"] == by_sku["BRBB"] == by_sku["HOL"] == "leva"
    assert by_sku["HOD"] == by_sku["CRPQ"] == by_sku["CRO"] == by_sku["PCHOC"] == "hibrido"
    # Segunda rodada: café do Yooga é bebida preparada por curadoria; croque é
    # mesa; pão rústico é leva; ciabatta/tabatière/fendu ficam híbridos como os
    # gêmeos do cardápio 2027 (histórico e cardápio não discordam).
    assert by_sku["CAP"] == by_sku["SP"] == "bebida-preparada"
    assert by_sku["CQMO"] == by_sku["PERDU"] == "consome-aqui"
    assert by_sku["ITA"] == by_sku["BGL"] == by_sku["TRABB"] == "leva"
    # `CIABATTA` saiu do encadeamento: com o catálogo usando os códigos reais,
    # ele É o `CI`, e uma etiqueta só cobre os dois.
    assert by_sku["CI"] == by_sku["TABAT"] == by_sku["FENDU"] == "hibrido"
    # 4 mesas internas + 4 externas + 6 lugares de balcão contam no teto; o
    # bistrô (2) e o bancão externo ficam fora, e é justamente por ficarem fora
    # que "bateu no teto" continua sendo um sinal.
    assert SeatingSpot.objects.count() == 17
    assert SeatingSpot.objects.filter(counts_in_capacity=True).count() == 14

    operational_after = (
        Order.objects.count(), Session.objects.count(),
        Move.objects.count(), DayClosing.objects.count(),
    )
    assert operational_after == operational_before, "o comando criou operação"


@pytest.mark.django_db
def test_bi_reference_is_idempotent():
    from shopman.backstage.models import ProductConsumptionTag, SeatingSpot

    _run("setup_bi_reference")
    _run("setup_bi_reference")
    assert ProductConsumptionTag.objects.count() == 147
    assert SeatingSpot.objects.count() == 17


@pytest.mark.django_db
def test_bi_reference_dry_run_writes_nothing():
    from shopman.backstage.models import ProductConsumptionTag

    output = _run("setup_bi_reference", "--dry-run")
    assert ProductConsumptionTag.objects.count() == 0
    assert "nada gravado" in output


@pytest.mark.django_db
def test_the_seed_is_the_source_and_wins_over_an_admin_edit():
    """Reinstalar desfaz edição feita no Admin — e isso é decisão, não surpresa.

    A curadoria canônica mora no seed. Quem editar no Admin e quiser preservar
    precisa levar a mudança para lá; do contrário a próxima instalação a desfaz.
    """
    from shopman.backstage.models import ConsumptionRole, ProductConsumptionTag, Reading

    _run("setup_bi_reference")
    leva = ConsumptionRole.objects.get(reading=Reading.TAKEAWAY)
    ProductConsumptionTag.objects.filter(sku="SP").update(role=leva, note="mexi no Admin")

    _run("setup_bi_reference")
    tag = ProductConsumptionTag.objects.select_related("role").get(sku="SP")
    assert tag.role.reading == Reading.ANCHOR


# ── As categorias reais do Yooga (medidas em 18/08, no staging) ──────────────


@pytest.mark.parametrize(
    "category,expected,linhas",
    [
        ("Pães Finos", "hybrid", 227167),
        ("Pães Rústicos", "takeaway", 89328),
        ("Cafés", "anchor", 30973),
        ("Sanduíches & Tartines", "anchor", 4216),
        ("Sobremesas", "anchor", 633),
        ("Mercearia", "takeaway", 71),
        ("Festival Chai", "anchor", 290),
        ("Bebidas", "anchor", 11728),
    ],
)
@pytest.mark.django_db
def test_every_real_yooga_category_reads_as_the_owner_decided(category, expected, linhas):
    """As sete categorias que existem de verdade nos dois anos de histórico.

    ⚠️ "Pães Finos" é o caso que motivou o teste: a palavra genérica "pão" casa
    com ela e a mandaria para "leva", quando a viennoiserie é híbrida. São 38.369
    linhas — errar aqui inclinaria o retrato inteiro dos dois anos.

    O vocabulário é dado (``CategoryAlias``), instalado pelo seed: o teste
    instala a mesma lista e lê pelo mesmo caminho que a projection.
    """
    from shopman.backstage.services.consumption import category_readings
    from shopman.backstage.tests.support import install_bi_vocabularies

    install_bi_vocabularies()
    lowered = category.lower()
    for needle, reading in category_readings():
        if needle in lowered:
            assert reading == expected, (
                f"{category} ({linhas} linhas) casou '{needle}' → {reading}, "
                f"mas o dono decidiu {expected}"
            )
            return
    raise AssertionError(f"{category} ({linhas} linhas) não casa com nenhuma palavra")


@pytest.mark.django_db
def test_the_specific_keyword_beats_the_generic_one():
    """A guarda é a ORDEM: genérico antes de específico apagaria a decisão."""
    from shopman.backstage.services.consumption import category_readings
    from shopman.backstage.tests.support import install_bi_vocabularies

    install_bi_vocabularies()
    order = [needle for needle, _ in category_readings()]
    for specific, generic in (("pães finos", "pão"), ("pães rústicos", "pão"),
                              ("sanduíche", "pão"), ("mercearia", "pão")):
        assert order.index(specific) < order.index(generic), (
            f"'{specific}' precisa vir antes de '{generic}' — a primeira que casa vence"
        )


@pytest.mark.django_db
def test_historical_scan_deduplicates_by_sku(roles):
    """O `Meta.ordering` do model quebrava o `.distinct()`.

    O Django acrescenta as colunas do ORDER BY ao SELECT, então
    `values_list("sku","category").distinct()` virava distinct sobre
    (sku, categoria, venda, linha) — nada deduplicado. O comando varria 380 mil
    linhas para achar ~150 pares, e a lista de não-cobertos repetia o mesmo SKU
    centenas de vezes na tela.
    """
    from shopman.backstage.management.commands.propose_consumption_tags import Command

    sale = HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=timezone.now() - timedelta(days=1),
        total_q=1000, payment="PIX",
    )
    for seq in range(5):
        HistoricalSaleItem.objects.create(
            sale=sale, seq=seq, product_name="Desconhecido", sku="XPTO",
            category="Categoria Que Ninguém Mapeou", qty=Decimal("1"),
            unit_price_q=200, line_total_q=200,
        )

    _proposals, uncovered = Command()._historical(set(), set(), [])
    assert uncovered == ["XPTO"], f"SKU repetido na lista: {uncovered}"


def _last_match(category, table):
    """A regra trocada de propósito: a última que casa vence, não a primeira."""
    hits = [value for needle, value in table if needle in (category or "").lower()]
    return hits[-1] if hits else None


@pytest.mark.parametrize("rule", [None, _last_match], ids=["regra-vigente", "regra-trocada"])
@pytest.mark.django_db
def test_historical_proposal_reads_the_category_like_the_bi(rule, monkeypatch):
    """O comando propõe pela leitura de categoria que o B.I. usa (C5, #4158).

    ``baskets_for`` lê a categoria crua por ``consumption._category_match``. Com a
    regra vigente, comando e B.I. dizem o mesmo; com a regra trocada, também, porque
    os dois decidem por ela. A ordem decide a leitura de "Mercearia Chai" ("mercearia"
    e "chai") e a bebida de "Cafés e Bebidas" ("café" e "bebida").
    """
    from shopman.backstage.bi.canonical import read_sales
    from shopman.backstage.management.commands.propose_consumption_tags import Command
    from shopman.backstage.services import consumption
    from shopman.backstage.tests.support import install_bi_vocabularies

    install_bi_vocabularies()
    if rule:
        monkeypatch.setattr(consumption, "_category_match", rule)
    sale = HistoricalSale.objects.create(
        batch=historical_batch("yooga"), source="yooga", external_id=1, occurred_at=timezone.now(),
        total_q=1000, payment="PIX",
    )
    for seq, category in enumerate((
        "Pães Finos", "Pães Rústicos", "Cafés", "Sanduíches & Tartines", "Sobremesas", "Mercearia",
        "Festival Chai", "Bebidas", "Mercearia Chai", "Cafés e Bebidas", "Categoria Que Ninguém Mapeou",
    )):
        HistoricalSaleItem.objects.create(
            sale=sale, seq=seq, product_name=category, sku=f"H{seq}", category=category,
            qty=Decimal("1"), unit_price_q=100, line_total_q=100,
        )

    proposals, uncovered = Command()._historical(set(), set(), [])
    day = timezone.localtime(sale.occurred_at).date()
    (basket,) = consumption.baskets_for(read_sales(day, day))
    bi = {line.sku: (line.reading, line.beverage) for line in basket.lines}
    assert {sku: (reading, beverage) for sku, reading, _source, beverage in proposals} == {
        sku: facts for sku, facts in bi.items() if facts[0] is not None
    }
    assert uncovered == sorted(sku for sku, (reading, _beverage) in bi.items() if reading is None)


class TestTaxaDeEntregaMarcaEntrega:
    """A linha de taxa é sinal de canal — o cabeçalho da venda não sabia disso.

    Medido no histórico real (18/08): 201 vendas tinham taxa de entrega e
    NENHUMA estava marcada como entrega. Todas caíam na inferência pela cesta e
    viravam "consumiu aqui" ou "levou".
    """

    @pytest.mark.django_db
    def test_venda_com_taxa_vira_entrega(self):
        from shopman.backstage.bi.ingest.yooga import marcar_entrega_por_taxa
        from shopman.backstage.models import HistoricalSale, HistoricalSaleItem
        from shopman.backstage.tests.support import historical_batch

        def venda(external_id, skus):
            v = HistoricalSale.objects.create(
                batch=historical_batch("yooga"),
                source="yooga", external_id=external_id, occurred_at=timezone.now(),
                total_q=1000, is_delivery=False,
            )
            for seq, sku in enumerate(skus, start=1):
                HistoricalSaleItem.objects.create(
                    sale=v, seq=seq, product_name=sku, sku=sku,
                    qty=1, unit_price_q=500, line_total_q=500,
                )
            return v

        com_taxa = venda(1, ["CT", "TX"])
        sem_taxa = venda(2, ["CT"])

        marcadas = marcar_entrega_por_taxa()

        assert marcadas == 1
        com_taxa.refresh_from_db()
        sem_taxa.refresh_from_db()
        assert com_taxa.is_delivery is True
        assert sem_taxa.is_delivery is False

    @pytest.mark.django_db
    def test_rodar_de_novo_nao_conta_de_novo(self):
        # O ingest é completável: roda a cada export novo, sobre o mesmo banco.
        from shopman.backstage.bi.ingest.yooga import marcar_entrega_por_taxa
        from shopman.backstage.models import HistoricalSale, HistoricalSaleItem
        from shopman.backstage.tests.support import historical_batch

        v = HistoricalSale.objects.create(
            batch=historical_batch("yooga"),
            source="yooga", external_id=3, occurred_at=timezone.now(),
            total_q=1000, is_delivery=False,
        )
        HistoricalSaleItem.objects.create(
            sale=v, seq=1, product_name="taxa", sku="TX",
            qty=1, unit_price_q=500, line_total_q=500,
        )
        assert marcar_entrega_por_taxa() == 1
        assert marcar_entrega_por_taxa() == 0

    @pytest.mark.django_db
    def test_remarca_sem_precisar_do_arquivo(self):
        """O conserto tem de alcançar histórico JÁ carregado.

        O ingest exige `--file`, e quem carregou o Yooga meses atrás não tem
        mais o xlsx no servidor. Sem esta saída, a correção nasceria sem
        alcançar os 201 registros que a motivaram.
        """
        from shopman.backstage.models import HistoricalSale, HistoricalSaleItem
        from shopman.backstage.tests.support import historical_batch

        venda = HistoricalSale.objects.create(
            batch=historical_batch("yooga"),
            source="yooga", external_id=4, occurred_at=timezone.now(),
            total_q=1000, is_delivery=False,
        )
        HistoricalSaleItem.objects.create(
            sale=venda, seq=1, product_name="Taxa de Entrega", sku="TX",
            qty=1, unit_price_q=500, line_total_q=500,
        )

        saida = StringIO()
        call_command("ingest_yooga", "--delivery-flags-only", stdout=saida)

        venda.refresh_from_db()
        assert venda.is_delivery is True
        assert "1 vendas remarcadas" in saida.getvalue()
