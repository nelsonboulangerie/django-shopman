"""
Seed de produção — Nelson Boulangerie.

Popula loja (shop), catálogo (offerman), estoque (stockman), receitas (craftsman),
clientes (customers), canais (orderman) e pedidos com dados da Nelson.

Uso:
    python manage.py seed          # seed normal
    python manage.py seed --flush  # apaga tudo e recria

IMPORTANTE — Não-determinismo deliberado:
    Este seed usa random.choice, uuid4 e now() intencionalmente para gerar dados
    realistas a cada execução. Não é adequado como fixture de testes. Para testes
    determinísticos use TestCase com fixtures ou factories dedicadas.
"""
from __future__ import annotations

import hashlib
import os
import random
import uuid
from datetime import date, datetime, time, timedelta
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from django.conf import settings

from config.brand_palette_nelson import NELSON_BRAND_PALETTE

# Ref do canal da loja online — espelha a env do deploy (ver config/settings.py).
STOREFRONT_REF = settings.SHOPMAN_STOREFRONT_CHANNEL_REF
NELSON_INSTANCE_DESCRIPTOR = Path(__file__).resolve().parents[2] / "instances/nelson.json"

# Unidades que os canais remotos (loja online, WhatsApp, iFood) deixam de fora
# da vitrine e da reserva, por SKU. Espelhada em ``shop.0064``.
REMOTE_SAFETY_MARGIN = 2
from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.base import DeserializedObject
from django.db import transaction
from django.db.models import F, Q
from django.utils import timezone
from shopman.craftsman import STOCK_CONSUMED_KEY, STOCK_REALIZED_KEY
from shopman.craftsman.models import ProductionMode, Recipe, RecipeItem, WorkOrder, WorkOrderItem
from shopman.craftsman.models.recipe import normalize_recipe_item_unit
from shopman.guestman.models import (
    ContactPoint,
    Customer,
    CustomerAddress,
    CustomerTag,
    PriceTier,
)
from shopman.offerman.models import (
    AvailabilityPolicy,
    Collection,
    CollectionItem,
    Listing,
    ListingItem,
    Product,
    ProductComponent,
)
from shopman.orderman.ids import generate_order_ref, generate_session_key
from shopman.orderman.models import (
    Directive,
    Fulfillment,
    FulfillmentItem,
    IdempotencyKey,
    Order,
    OrderEvent,
    OrderItem,
    Session,
    SessionItem,
)
from shopman.payman.models import PaymentIntent, PaymentTransaction
from shopman.stockman import stock
from shopman.stockman.models import Position, PositionKind, StockAlert

from config.instance_descriptors import (
    InstanceDriftConflict,
    ShopSingletonViolation,
    apply_to_database,
    load_descriptor,
    the_shop,
)
from config.management.commands.apply_catalog_decisions import apply_shelf
from config.management.commands.apply_fiscal_ncm import CROQUE_FISCAL_NOTE, house_cest_for
from config.management.commands.apply_grocery_catalog import apply_grocery
from config.management.commands.apply_product_brands import apply_brands
from config.management.commands.apply_search_presence import (
    BRAND_PROFILES,
    SEARCH_FIELDS,
    apply_search_presence,
)
from shopman.backstage.models import (
    DayClosing,
    DayContext,
    KDSInstance,
    OperationChecklistRun,
    OperationChecklistTemplate,
    OperationChecklistTemplateTask,
    OperationEvidence,
    OperationTaskRun,
    OperationTaskTemplate,
    OperatorAlert,
    POSTab,
)
from shopman.backstage.services.operations import (
    complete_checklist_run,
    complete_task_run,
    start_checklist_run,
    supervise_task_run,
)
from shopman.shop.attribute_defaults import ensure_definitions
from shopman.shop.management.commands import setup_operators
from shopman.shop.models import (
    Announcement,
    AnnouncementTemplate,
    Campaign,
    Channel,
    Coupon,
    OmotenashiCopy,
    Promotion,
    QualityDefect,
    QualityGrade,
    RuleConfig,
    Shop,
)
from shopman.shop.notification_copy import CUSTOMER_COPY
from shopman.shop.services import attributes
from shopman.shop.services.derived_provenance import record_manual_audit
from shopman.shop.services.dietary_from_recipe import aggregate_dietary_from_recipe
from shopman.shop.services.nutrition_from_recipe import fill_nutrition_from_recipe
from shopman.shop.services.unit_weight_from_recipe import fill_unit_weight_from_recipe

# Prefixos que marcam pré-preparo (saída em kg): fonte única — _is_preparation
# do seed e as funções de alvo abaixo leem daqui.
PREP_PREFIXES = ("massa-", "recheio-", "creme-", "molho-", "salada-", "vinagrete-", "manteiga-")

# Validades OPERACIONAIS provisórias para o cenário pré-go-live, decididas pelo
# dono em 10/09/2026. Elas tornam as etiquetas testáveis sem fingir validação
# sanitária: a readiness de produção só libera quando cada valor tiver sido
# confirmado no Admin por responsável identificado.
PRE_GO_LIVE_PREPARATION_SHELF_LIFE_DAYS = {
    "mass": 1,
    "cream": 2,
    "other_filling": 3,
}


# Validades que a FICHA TÉCNICA DA CASA declara (planilha «Ficha Técnica -
# Maysa», dele; em dias RESFRIADO, dia 1 = o dia em que se faz). Valem mais que
# o exemplo genérico acima porque são da casa — mas continuam pedindo a revisão
# assinada no Admin: a ficha é de 2017-2023 e ninguém a reconfirmou para o
# go-live. Ver docs/plans/WP-FICHAS-REAIS-DA-CASA.md.
HOUSE_SHEET_SHELF_LIFE_DAYS = {
    "recheio-cebola-bacon-tomilho": 5,
    "creme-limao": 3,
    "molho-bechamel": 7,
    "vinagrete-frances": 15,
    # 30 dias congelado; o que conta aqui é o resfriado, depois de descongelar.
    "recheio-frango": 2,
    "creme-chocolate": 5,
    # 30 dias congelado; 15 resfriado, depois de descongelar.
    "manteiga-wasabi": 15,
    "recheio-cebolas-assadas": 15,
    # 30 dias na ficha; 20 é a «validade loja» que ela mesma escreve ao lado.
    "molho-caramelo": 20,
    # «Validade refrigerado: 1 dia — o ideal é fazer e já usar!»
    "creme-leite-ovos": 1,
}


def _pre_go_live_preparation_shelf_life(recipe_ref: str) -> tuple[str, int] | None:
    if recipe_ref == "creme-levain" or recipe_ref.startswith("massa-"):
        kind = "mass"
    elif recipe_ref.startswith("creme-"):
        kind = "cream"
    elif recipe_ref.startswith(("recheio-", "molho-", "salada-", "vinagrete-", "manteiga-")):
        kind = "other_filling"
    else:
        return None
    if recipe_ref in HOUSE_SHEET_SHELF_LIFE_DAYS:
        return kind, HOUSE_SHEET_SHELF_LIFE_DAYS[recipe_ref]
    return kind, PRE_GO_LIVE_PREPARATION_SHELF_LIFE_DAYS[kind]


def _insert_dated(obj, at):
    """Insere com a data exata, sem o ``auto_now_add`` reescrevê-la.

    Gravação crua do Django: exceção declarada na guarda do ledger (C11).
    """
    obj.created_at = at
    DeserializedObject(obj).save()
    return obj


# O catálogo nasce por data migration em qualquer deployment, mas ``seed
# --flush`` também precisa reconstruí-lo: testes transacionais e bancos já
# truncados não reaplicam RunPython. Estes são os quatro botões e os sete
# motivos do QC aprovados; grau governa markdown, motivo permanece ortogonal.
QUALITY_GRADES = (
    ("excellent", "Ótimo", 40, 0, False),
    ("standard", "Normal", 30, 0, True),
    ("fair", "Razoável", 20, 20, False),
    ("minimal", "Mínimo", 10, 50, False),
)

QUALITY_DEFECTS = (
    ("underproofed", "Fermentou pouco", "Pequeno, denso, rasgou", False, 10),
    ("overproofed", "Fermentou demais", "Esparramado, ácido, colapsou", False, 20),
    ("underbaked", "Assou pouco", "Pálido, mas próprio para consumo", False, 30),
    ("overbaked", "Assou demais", "Escuro, casca amarga", False, 40),
    ("misshapen", "Deformado", "Torto, colado, fora do padrão", False, 50),
    ("scorch_marks", "Marcas de forno", "Fuligem, sujeira de lastro", False, 60),
    ("contaminated", "Contaminado", "Matéria estranha: não vende", True, 70),
)

# Motivos de rendimento da Finalização (#3395), as mesmas linhas da migração 0148.
QUALITY_YIELD_REASONS = (
    ("yield_short_bigger_pieces", "Peças maiores que o padrão", "yield_shortfall", "count", 110),
    ("yield_short_dough_lost", "Massa perdida antes do forno", "yield_shortfall", "count", 120),
    ("yield_short_less_dough", "Receita feita com menos massa", "yield_shortfall", "count", 130),
    ("yield_short_left_in_bowl", "Ficou na bacia e no batedor", "yield_shortfall", "measured", 110),
    ("yield_short_evaporated_more", "Evaporou mais no cozimento", "yield_shortfall", "measured", 120),
    ("yield_short_less_input", "Receita feita com menos insumo", "yield_shortfall", "measured", 130),
    ("yield_over_smaller_pieces", "Peças menores que o padrão", "yield_overshoot", "count", 110),
    ("yield_over_leftover_dough", "Sobra de massa aproveitada", "yield_overshoot", "count", 120),
    ("yield_over_more_dough", "Receita feita com mais massa", "yield_overshoot", "count", 130),
    ("yield_over_evaporated_less", "Evaporou menos no cozimento", "yield_overshoot", "measured", 110),
    ("yield_over_leftover_used", "Sobra aproveitada no preparo", "yield_overshoot", "measured", 120),
    ("yield_over_more_input", "Receita feita com mais insumo", "yield_overshoot", "measured", 130),
)

# O plano de produção do dia — calibrado com as médias diárias REAIS dos XMLs
# de NFC-e (jun/2019 + jun/2021; sex/sáb ×1,25 aplicado na criação das WOs).
# Ver docs/reports/seed_calibration_2026-07-24.md. Módulo, e não local, porque
# o `refresh_seed_dates` re-ancora o dia a partir do MESMO plano.
PRODUCTION_PLAN = [
    # recipe_ref, base_qty, start, finish
    ("baguete", Decimal("22"), (4, 0), (6, 0)),
    ("campagne", Decimal("16"), (3, 40), (8, 0)),
    ("ciabatta", Decimal("24"), (5, 0), (7, 0)),
    ("shokupan", Decimal("18"), (5, 10), (7, 30)),
    ("kuro-pan", Decimal("8"), (5, 20), (8, 0)),
    ("croissant", Decimal("42"), (5, 0), (7, 30)),
    ("pain-chocolat", Decimal("36"), (5, 30), (8, 0)),
    ("coelhinho", Decimal("16"), (5, 30), (8, 30)),
    ("focaccia-dia", Decimal("10"), (7, 0), (10, 0)),
    ("folhado-dia", Decimal("30"), (8, 0), (11, 0)),
    # O bichon sai junto do chausson, um pouco abaixo em quantidade
    # (dono: 10 a 20% menos). É o único do plano cuja quantidade não vem
    # da média dos XMLs — vem do irmão dele.
    ("bichon", Decimal("25"), (8, 0), (11, 0)),
    ("madeleine", Decimal("68"), (9, 0), (13, 0))
]


# Quem abre e fecha o lote na bancada é gente da Produção, no formato que a tela
# grava (``production:<username>``). Com ``"seed"`` a Qualidade escrevia "fechado
# por seed" ao operador (beta 05/11, PROD-20).
SEED_BENCH_ACTOR = "production:" + next(
    username for username, _first, _last, groups, *_ in setup_operators.CAST if "Produção" in groups
)


def _not_after_now(start_at, finish_at, *, ceiling):
    """O par (início, fim) de um lote de hoje, sem nenhum dos dois depois de ``ceiling``.

    Lote fechado cujo fim cai no futuro recua INTEIRO, mantendo a duração: o
    folhado das 8h às 11h, com o seed rodando às 5h50, vira 2h48 às 5h48, e não
    um lote de zero minutos. Lote só aberto (sem fim) abre no máximo em
    ``ceiling``. Antes do teto, nada muda.
    """
    if finish_at is not None and finish_at > ceiling:
        shift = finish_at - ceiling
        finish_at = ceiling
        start_at = start_at - shift if start_at is not None else None
    if start_at is not None and start_at > ceiling:
        start_at = ceiling
    return start_at, finish_at

# A proveniência das quatro fichas que vieram da aba Fx da planilha de custos
# (dono, 02/10/2026), copiada da versão publicada no alpha (`<ref>@2`): rótulo,
# fonte, as linhas da planilha como estavam e as notas das decisões do dono.
# A fórmula e a ficha de execução saem de `_seed_recipes`; isto é só o histórico
# que diz de onde elas vieram, gravado na versão do inventário depois do
# bootstrap.
FX_RECIPE_PROVENANCE = {
    "creme-levain": {
        "label": "Fórmula da Fx",
        "source": {
            "kind": "import",
            "text": "ANÁLISE_CUSTOS_CVL_2021, aba Fx"
        },
        "origin": {
            "lines": [
                {
                    "name": "Farinha de Trigo Especial Biorgânica",
                    "unit": "kg",
                    "quantity": "0.5"
                },
                {
                    "name": "Farinha de Trigo Integral Biorgânica",
                    "unit": "kg",
                    "quantity": "0.5"
                },
                {
                    "name": "Água",
                    "unit": "kg",
                    "quantity": "1.0"
                },
                {
                    "name": "Levain",
                    "unit": "kg",
                    "quantity": "1.0"
                }
            ],
            "title": "LEVAIN",
            "total": {
                "unit": "kg",
                "quantity": "3"
            }
        },
        "notes": "Farinha de Trigo Especial Biorgânica entra como FARINHA-NOVARA-T55 (decisão do dono, 02/10/2026). Farinha de Trigo Integral Biorgânica entra como FARINHA-INTEGRAL-ORGANICA, o único integral do sistema."
    },
    "massa-campagne": {
        "label": "Fórmula da Fx",
        "source": {
            "kind": "import",
            "text": "ANÁLISE_CUSTOS_CVL_2021, aba Fx"
        },
        "origin": {
            "lines": [
                {
                    "name": "Farinha de Trigo Especial Biorgânica",
                    "unit": "kg",
                    "quantity": "0.7"
                },
                {
                    "name": "Farinha de Trigo Integral Orgânico Paullinia",
                    "unit": "kg",
                    "quantity": "0.2"
                },
                {
                    "name": "Farinha de Centeio Integral Paullinia",
                    "unit": "kg",
                    "quantity": "0.1"
                },
                {
                    "name": "Sal Refinado",
                    "unit": "kg",
                    "quantity": "0.02"
                },
                {
                    "name": "Água",
                    "unit": "kg",
                    "quantity": "0.68"
                },
                {
                    "name": "LEVAIN",
                    "unit": "kg",
                    "quantity": "0.1"
                }
            ],
            "title": "MASSA CAMPAGNE",
            "total": {
                "unit": "kg",
                "quantity": "1.8"
            }
        },
        "notes": "Farinha de Trigo Especial Biorgânica entra como FARINHA-NOVARA-T55 (decisão do dono, 02/10/2026)."
    },
    "massa-ciabatta": {
        "label": "Fórmula da Fx",
        "source": {
            "kind": "import",
            "text": "ANÁLISE_CUSTOS_CVL_2021, aba Fx"
        },
        "origin": {
            "lines": [
                {
                    "name": "Farinha de Trigo Especial Biorgânica",
                    "unit": "kg",
                    "quantity": "1.0"
                },
                {
                    "name": "Água",
                    "unit": "kg",
                    "quantity": "0.8"
                },
                {
                    "name": "Sal Refinado",
                    "unit": "kg",
                    "quantity": "0.02"
                },
                {
                    "name": "Azeito de Oliva EA",
                    "unit": "kg",
                    "quantity": "0.05"
                },
                {
                    "name": "LEVAIN",
                    "unit": "kg",
                    "quantity": "0.15"
                }
            ],
            "title": "MASSA CIABATTA",
            "total": {
                "unit": "kg",
                "quantity": "2.02"
            }
        },
        "notes": "Farinha de Trigo Especial Biorgânica entra como FARINHA-NOVARA-T55 (decisão do dono, 02/10/2026)."
    },
    "massa-tradicao": {
        "label": "Fórmula da Fx",
        "source": {
            "kind": "import",
            "text": "ANÁLISE_CUSTOS_CVL_2021, aba Fx"
        },
        "origin": {
            "lines": [
                {
                    "name": "Farinha de Trigo Especial Biorgânica",
                    "unit": "kg",
                    "quantity": "1.0"
                },
                {
                    "name": "Água",
                    "unit": "kg",
                    "quantity": "0.72"
                },
                {
                    "name": "Sal Refinado",
                    "unit": "kg",
                    "quantity": "0.02"
                },
                {
                    "name": "LEVAIN",
                    "unit": "kg",
                    "quantity": "0.1"
                }
            ],
            "title": "MASSA TRADIÇÃO",
            "total": {
                "unit": "kg",
                "quantity": "1.84"
            }
        },
        "notes": "A Fx tem uma linha só de custo, sem ingrediente e sem quantidade; ela não virou insumo. Farinha de Trigo Especial Biorgânica entra como FARINHA-NOVARA-T55 (decisão do dono, 02/10/2026). Toda a farinha da mistura final passa pela Pasta Autolizada; sem malte (dono, 02/10/2026)."
    }
}

PREP_DAYS_OF_COVER = Decimal("3")

# Capacidade diária de cada ficha — PROVISÓRIA, preservada em valor ABSOLUTO.
#
# Até aqui o número nascia de `int(batch_size × 3)`, que nunca foi política: era
# uma multiplicação com cara de política. Com a ficha de produto passando a
# falar por unidade (`batch_size = 1`), a mesma conta daria 3 — e o painel de
# produção passaria a achar que a casa faz três baguetes por dia. Os números
# abaixo são EXATAMENTE os que o seed já gravava, escritos um a um: o que mudou
# é eles deixarem de ser derivados de um rendimento que não os explica.
#
# ⚠️ A política que falta são dois números hoje conflados, e a decisão é do dono
# (WP-FICHA-DE-PRODUTO-E-PROMESSA §B):
#   • teto físico — o que o forno permite. Fato de equipamento (a casa tem UM
#     forno), e não existe cadastro disso hoje;
#   • capacidade praticada — o que a casa entrega. O B.I. mede, mas só enxerga o
#     que foi TENTADO: se nunca se fez 200 baguetes, ele não sabe se cabem.
# Enquanto os dois não existirem, nenhum destes números é limite real da casa.
#
# Ficha nova sem linha aqui quebra o seed de propósito: capacidade sem autor é
# exatamente o que esta tabela veio desfazer.
PROVISIONAL_CAPACITY_PER_DAY = {
    # Fórmulas (saída em g): a capacidade fala em gramas de massa por dia.
    "creme-levain":                       15000,
    "massa-pasta-autolizada":             25000,
    "massa-yudane":                       5000,
    "massa-tradicao":                     30000,
    "massa-campagne":                     30000,
    "massa-ciabatta":                     30000,
    "massa-forma":                        24000,
    "massa-croissant":                    27000,
    "massa-brioche":                      24000,
    "massa-kuropan":                      24000,
    "massa-folhado":                      28000,
    "massa-madeleine":                    14000,
    "recheio-maca":                       15000,
    "creme-baunilha":                     15000,
    "creme-limao":                        9000,
    "massa-butter":                       25000,
    "massa-pita":                         24000,
    "recheio-frango":                     9000,
    "recheio-cebola-bacon-tomilho":       8000,
    "recheio-cebola-azapas":              8000,
    "molho-bechamel":                     8000,
    "creme-chocolate":                    8000,
    "creme-leite-ovos":                   6000,
    "salada-da-casa":                     5000,
    "vinagrete-frances":                  2000,
    # Pré-preparos que chegaram com as fichas reais da casa (24/09/2026). Sem
    # número do dono: fica UM lote da ficha por dia, e se diz que é isso.
    "manteiga-wasabi":                    1000,
    "recheio-cebolas-assadas":            1000,
    "molho-caramelo":                     2000,
    # A cobertura do melonpan (21/11/2026, #2925): um lote da ficha por dia,
    # como os outros pré-preparos sem número do dono.
    "massa-cobertura-melonpan":           780,

    # Peças (saída em unidade): a capacidade fala em peças por dia.
    "baguete":                            75,
    "campagne":                           30,
    "ciabatta":                           60,
    "focaccia-dia":                       24,
    "shokupan":                           36,
    "kuro-pan":                           24,
    "croissant":                          144,
    "pain-chocolat":                      108,
    "coelhinho":                          48,
    "folhado-dia":                        36,
    "bichon":                             36,
    "madeleine":                          72,
    "baguete-lanche":                     36,
    "batard":                             30,
    # Nascidas em 21/11/2026 da aba TRAD (#2925), sem lote antigo nem número do
    # dono: a mesma capacidade provisória das peças restauradas, dita como tal.
    "fendu":                              36,
    "tabatiere":                          36,
    "pao-hamburguer":                     36,
    # As outras que nasceram da palavra do dono em 21/11/2026 (#2925), com a
    # mesma capacidade provisória das peças restauradas.
    "baguete-gergelim":                   36,
    "campagne-passas-castanhas":          36,
    "brioche-burger-bun":                 36,
    "pao-hot-dog":                        36,
    "cornet":                             36,
    "melonpan":                           36,
    "baguete-gergelim-pequena":           36,
    "italiano-rustico":                   24,
    "baguette-campagne":                  36,
    "campagne-redondo":                   30,
    "pita":                               72,
    "focaccia-cebola-bacon-tomilho":      18,
    "focaccia-cebola-roxa":               18,
    "mini-focaccia-alecrim":              36,
    "mini-focaccia-cebola-bacon-tomilho": 36,
    "mini-focaccia-cebola-roxa":          36,
    "croissant-mini":                     72,
    "pain-aux-raisins":                   36,
    "croissant-presunto-queijo":          36,
    "folhado-frango":                     36,
    "mini-folhado-frango":                36,
    "caranguejo":                         48,
    "kuro-pan-burger":                    36,
    "brioche-nanterre":                   24,
    "brioche-chocolat":                   72,
    "mini-brioche-bun-gergelim":          72,
    "ursinho":                            36,
    "porquinho":                          36,
    "challah":                            24,
    "hot-dog-vienna":                     36,
    "mini-hot-dog-vienna":                36,
    "deli-milho-bacon":                   36,
    "cornet-chocolate":                   36,

    # Montagem e bebida: ficha inativa (não é fornada), mas o número existia.
    "queijo-quente":                      3,
    "croque-monsieur":                    3,
    "croque-madame":                      3,
    "croque-complet":                     3,
    "jambon-beurre":                      3,
    "melon-iced-sando":                   3,
    "pain-perdu":                         3,
    "espresso":                           3,
    "espresso-macchiato":                 3,
    "cappuccino":                         3,
    "mochaccino":                         3,
    "mocha":                              3,
    "caffe-latte":                        3,
    "chocolate-quente":                   3,
    "cha-camille":                        3,
    "cha-rouge":                          3,
    "cha-sophie":                         3,
    "cha-bleu":                           3,
    "cha-hibisco":                        3,
    "soft-chai-citrico":                  3,
    "vienna-gelado":                      3,
    "cha-tonica-frutas-vermelhas":        3,
}

# Cobertura de compra da casa (dono, 26/08): embalagem que entra pela porta e
# teto de um pedido de farinha; fresco é ritmo de compra, não só validade.
# Em GRAMAS, a unidade-base (24/09/2026): a saca de 25 kg é 25000.
PACOTE_G = {
    "FARINHA-NOVARA-T55": 25000, "FARINHA-ANACONDA-PREMIUM": 25000, "FARINHA-BAGATELLE-T45": 25000,
    "FARINHA-INTEGRAL-ORGANICA": 25000, "FARINHA-CENTEIO-INTEGRAL-ORGANICA": 25000,
    "ACUCAR-CRISTAL": 5000, "SAL-REFINADO": 1000,
}
SACA_G = 25000
TETO_SACAS_POR_PEDIDO = 25  # dono, 26/08: pedidos de 15 a 25 sacas
FRESCOS_SEMANAIS = {"MANTEIGA-PRESIDENT-SEM-SAL"}
PISO_ESPECIARIA_G = {"CANELA-PO": Decimal("500"), "ALECRIM-FRESCO": Decimal("500")}


def _recipe_maps():
    """Mapas de ficha lidos do BANCO — servem seed (pós-criação) e refresh."""
    from shopman.craftsman.models import Recipe

    recipes = {r.ref: r for r in Recipe.objects.all()}
    by_output = {r.output_sku: r for r in recipes.values()}
    prep_outputs = {
        r.output_sku for r in recipes.values() if r.ref.startswith(PREP_PREFIXES)
    }
    return recipes, by_output, prep_outputs


def prep_daily_needs() -> dict[str, Decimal]:
    """Gramas/dia de CADA pré-preparo que o plano consome — a árvore inteira:
    a massa que o plano consome consome levain/yudane/autolizada por baixo."""
    recipes, by_output, prep_outputs = _recipe_maps()
    needs: dict[str, Decimal] = {}

    def walk(recipe, out_qty: Decimal) -> None:
        coefficient = out_qty / recipe.batch_size
        for item in recipe.items.filter(is_optional=False):
            if item.input_sku not in prep_outputs:
                continue
            needs[item.input_sku] = needs.get(item.input_sku, Decimal("0")) + item.quantity * coefficient
            walk(by_output[item.input_sku], item.quantity * coefficient)

    for plan_ref, plan_qty, _start, _finish in PRODUCTION_PLAN:
        if plan_ref in recipes:
            walk(recipes[plan_ref], plan_qty)
    return needs


def material_opening_targets() -> dict[str, Decimal]:
    """Alvo de despensa por insumo: demanda diária das fichas × cobertura de
    compra da casa, arredondado à embalagem real. É o número que o seed grava
    na abertura e que o `refresh_seed_dates` repõe num banco envelhecido."""
    from shopman.buyman.models import Material

    recipes, by_output, prep_outputs = _recipe_maps()
    materials = {m.sku: m for m in Material.objects.all()}
    daily: dict[str, Decimal] = {}

    def walk(recipe, out_qty: Decimal) -> None:
        coefficient = out_qty / recipe.batch_size
        for item in recipe.items.filter(is_optional=False):
            if item.input_sku in prep_outputs:
                walk(by_output[item.input_sku], item.quantity * coefficient)
            elif item.input_sku in materials:
                daily[item.input_sku] = daily.get(item.input_sku, Decimal("0")) + item.quantity * coefficient

    for plan_ref, plan_qty, _start, _finish in PRODUCTION_PLAN:
        if plan_ref in recipes:
            walk(recipes[plan_ref], plan_qty)

    targets: dict[str, Decimal] = {}
    for sku, material in materials.items():
        shelf = material.shelf_life_days
        fresco = sku in FRESCOS_SEMANAIS or (shelf is not None and shelf <= 30)
        if sku in FRESCOS_SEMANAIS:
            dias = Decimal("7")
        elif shelf is not None and shelf <= 30:
            dias = Decimal(min(7, shelf))
        else:
            dias = Decimal("21")
        demanda = daily.get(sku, Decimal("0")) * dias
        if material.unit != "g":
            # Insumo que não se pesa na base da casa — a revenda contada em
            # unidade (o pote de geleia), o que a casa vende a quilo, um órfão em
            # litro. O piso é na unidade DELE: 5 potes, nunca 5000. Medido em
            # 24/09/2026 num ensaio contra a cópia do alpha, onde o piso em grama
            # plantou 5000 unidades de cada item da Mercearia.
            piso = Decimal("2") if fresco else Decimal("5")
            targets[sku] = max(demanda, piso).quantize(Decimal("0.1"), rounding=ROUND_CEILING)
            continue
        piso = PISO_ESPECIARIA_G.get(sku) or (Decimal("2000") if fresco else Decimal("5000"))
        quantidade = max(demanda, piso)
        pacote = PACOTE_G.get(sku)
        if pacote:
            volumes = (quantidade / pacote).to_integral_value(rounding=ROUND_CEILING)
            if pacote == SACA_G:
                volumes = min(volumes, TETO_SACAS_POR_PEDIDO)
            quantidade = volumes * pacote
        else:
            # De 100 em 100 g, como a despensa se conta.
            quantidade = (quantidade / 100).to_integral_value(rounding=ROUND_CEILING) * 100
        targets[sku] = quantidade
    return targets


# O óleo de soja unta formas, placas e caixas de massa: todo assado da casa, o montado com
# pão da casa e o pacote PODEM conter soja, mesmo sem ela na ficha (dono, 24/12/2026).
BAKED_IN_GREASED_TINS = """
    BAT BGG BGGP BGL BICH BRBB BRBB2 BRBBP BRCH BRNT BRRSN CHLH CI CN CO COC COE CPBG CPG CPR CPX CQCOM CQMA
    CQMO CRO CRP CRPQ DELI FENDU FFGO FFGOP FOA FOAP FOB FOBP FOC FOCP FORMA HOD HODP HOL HOL4 ITA JB JO KUBB
    KUP MA MDLN MELON MELSA MIB PCHOC PERDU PIT PIT4 PORQ QJQT TABAT TRABB TRADI URS
""".split()

# Peso CRU por unidade, em gramas, pesado pelo dono (26/08/2026). É o dado das
# FICHAS: a receita fala em massa crua; o catálogo mostra a peça assada (~12%
# de perda, convenção da reconciliação de 21/08 — os pesos do products_data
# são estimativas derivadas daqui, "a conferir no mundo real"). As fichas das
# restaurações (Seção 2 do plano de qualidade do seed) nascem destes números;
# as quatro que já existiam (shokupan, focaccia-dia, folhado-dia, bichon)
# foram recalibradas com eles.
#   HO/MIHO: só a massa — a salsicha entra como insumo próprio na ficha.
#   KBB: o dono ainda não pesou; estimado pela família do BBB.
PESO_MASSA_CRUA_G = {
    "FORMA": 400, "BGL": 170, "ITA": 480, "CPBG": 300, "BAT": 320, "CPR": 340,
    "PIT": 30, "BGGP": 170,
    # Focaccia: 400 g de massa crua na grande e 110 g na pequena, TODAS (dono,
    # 24/09/2026); a cobertura e a finalização somam por cima. A de cebola roxa
    # só trocou a massa — a cobertura dela ele pesa na próxima montagem.
    "FOA": 416, "FOB": 728, "FOC": 445, "FOAP": 119, "FOBP": 203, "FOCP": 124,
    "CRP": 36, "CN": 82, "BRRSN": 68, "BRCH": 42, "COC": 60,
    "CHLH": 300, "BRNT": 240, "URS": 110, "PORQ": 110, "BRBBP": 32,
    "BICH": 100, "MA": 110, "CRPQ": 90, "FFGO": 130, "FFGOP": 80,
    "HOD": 60, "HODP": 40, "DELI": 100, "JO": 40,
}


# Estoque de abertura da VITRINE, por SKU. Calibrado com as médias diárias REAIS
# auferidas dos XMLs de NFC-e (acervo _MASTER: jun/2019 pré-pandemia ~816 un/dia;
# jun/2021 ~601 un/dia; sábado +24% — coberto pelo multiplicador 1.25 de sex/sáb).
# Madeleine é ~11% do volume da casa; viennoiserie doce ~25%.
# Ver docs/reports/seed_calibration_2026-07-24.md.
#
# Módulo, e não local do `_seed_stock`, porque TRÊS leitores precisam do mesmo
# alvo: o seed que abre o dia, o `refresh_seed_dates` que repõe um banco
# envelhecido e o `qa_scenarios` que devolve um SKU ao normal depois de armar um
# cenário. O `refresh_seed_dates` já carregava uma cópia à mão desta tabela —
# duas fontes para o mesmo número é drift à espera de acontecer.
STOCK_VITRINE = {
    # Rústicos — volumes herdam a calibração dos antecessores
    "TRADI": 22,
    "BGG": 12,
    "CPG": 16,
    "CPX": 8,
    "CI": 24,
    "FENDU": 20,
    "TABAT": 24,
    # A Baguete Lanche toma o lugar da Mini Baguete (dono, 21/11/2026) e herda
    # a calibração dela, como os outros herdaram a dos antecessores.
    "BGL": 18,
    "TRABB": 20,
    # Finos
    # O Croissant é fornada FECHADA de hoje (PRODUCTION_PLAN, índice 5): a vitrine
    # tem o que o lote já rendeu. O Pain au Chocolat de hoje é lote PLANEJADO
    # (índice 6), e o pão de um lote que não abriu não está na vitrine (#3404).
    "CRO": 42,
    "FORMA": 18,
    "KUP": 8,
    "MELON": 11,
    "COE": 16,
    "CO": 20,
    "BRBB": 24,
    "HOL": 48,
    # Salgados de vitrine. Sem o CQMO: é preparado na hora (ficha "Na hora",
    # dono 17/12/2026), e o que se prepara na hora não tem estoque de pronto.
    "CQMA": 8,
    "CQCOM": 6,
    "QJQT": 10,
    "JB": 10,
    # Doces
    "MDLN": 68,
    "PERDU": 8,
    "MELSA": 8,
    # Bebidas com estoque físico (água engarrafada)
    "AGUA-MINERAL-PRATA-310": 48,
    # Mercearia
    "TPND": 8,
    "RTAT": 8,
    "QUEIJO-CAMEMBERT-ILEDEFRANCE-125": 6,
}

# Sobras de ontem no cenário novo: LOTES datados de ontem, na própria vitrine
# (~5-8% da produção do dia). Quem decide o destino é a validade: shelf_life 1
# vence HOJE (o fechamento baixa como perda_vencido), e o canal remoto respeita
# os gates de lote (C2).
LEFTOVER_ITEMS = [
    ("TRADI", 2),
    ("FENDU", 2),
    ("TABAT", 3),
    ("CI", 2),
    ("TRABB", 3),
    ("MDLN", 5),
    ("CRO", 3),
    # Sem sobra de Pain au Chocolat: o lote de hoje é planejado, e a loja só o
    # tem na vitrine depois que a Produção o finaliza (#3404).
]


# ── Cenários de disponibilidade da VITRINE (a loja como o cliente vê) ─────────
# Um estado da vitrine não se descreve, se ARMA: é estoque pronto, estoque
# planejado e estado comercial em combinação. As funções abaixo são a fonte
# única desse gesto — o perfil `qa` do seed as usa para nascer com os cenários
# prontos, e o comando `qa_scenarios` as usa para armar o mesmo cenário num
# banco JÁ semeado, sem reseed. Duas implementações divergiriam no dia em que
# um estado ganhasse uma condição a mais.

#: SKU canônico de cada estado no perfil `qa` do seed.
#: Contrato de docs/reference/qa-seed-scenarios.md.
STOREFRONT_STATES = {
    # Fendu não tem uma WorkOrder ativa hoje. Kuro Pan era usado aqui, mas ao
    # mesmo tempo nascia STARTED no quadro: fazer o estoque dessa fornada sumir
    # para simular "esgotado" tornava a própria confirmação inexequível.
    "sold_out": "FENDU",      # esgotado + "me avise" (vendável, sem plano hoje)
    "low_stock": "MELON",     # últimas unidades (≤ limiar)
    # O Purin e o Tea Jelly ancoravam estes dois até 23/09/2026, quando saíram
    # do catálogo. A Tabatière entra no `planned` porque é uma das que o seed
    # planeja para amanhã. O `paused` precisa estar no catálogo do canal `web`
    # (o teste lê a vitrine, não a tabela) e NÃO pode ser o Cornet, que já
    # ancora o `paused_channel` no `qa_scenarios`.
    "planned": "TABAT",       # lista de espera / previsto (sem pronto, com plano)
    "paused": "MDLN",         # pausado pelo operador (is_sellable=False)
}

#: Pronto que caracteriza "últimas unidades". A loja online enxerga a prateleira
#: MENOS a margem remota: com 2 físicas ela mostraria esgotado. Sobram 2 visíveis
#: ao cliente remoto; o PDV vê todas.
STOREFRONT_LOW_STOCK_QTY = 2 + REMOTE_SAFETY_MARGIN
#: A % de "acabando" do SKU do cenário (#3376): a régua é do SKU, e 100% faz o
#: que resta no dia ser sempre "Últimas", na loja e no balcão.
STOREFRONT_LOW_STOCK_PERCENT = 100
#: Planejado de amanhã que caracteriza "lista de espera / previsto".
STOREFRONT_PLANNED_QTY = 10


def clear_vitrine_stock(sku: str, vitrine, *, reason: str) -> None:
    """Zera toda oferta do SKU que contaminaria o cenário da vitrine.

    Com a fermata ligada, produção iniciada e fornada futura em qualquer posição
    também são promessa do canal. Limpar só a posição ``vitrine`` deixava os
    cenários ``sold_out``/``low_stock`` disponíveis pela produção e somava o
    plano geral ao cenário ``planned``. Este helper é exclusivo de QA/seed e
    dirige deliberadamente a oferta inteira dos SKUs escolhidos.
    """
    from shopman.stockman.models import Quant

    for q in Quant.objects.filter(sku=sku):
        if (q._quantity or 0) > 0:
            stock.adjust(q, Decimal("0"), reason=reason)


@transaction.atomic
def apply_storefront_state(
    state: str,
    sku: str,
    *,
    vitrine,
    listing_ref: str = STOREFRONT_REF,
    reason_prefix: str = "QA vitrine",
) -> None:
    """Deixa ``sku`` no estado de vitrine ``state``. Idempotente.

    Estados: ``sold_out`` (esgotado honesto → oferece "me avise"), ``low_stock``
    (últimas unidades), ``planned`` (sem pronto hoje, fornada amanhã → lista de
    espera/encomenda), ``paused`` (o operador pausou o produto em TODO canal) e
    ``paused_channel`` (o operador pausou só esta vitrine; o card continua
    visível no PDV).
    """
    from shopman.offerman.models import ListingItem, Product

    if state not in {"sold_out", "low_stock", "planned", "paused", "paused_channel"}:
        raise ValueError(f"Estado de vitrine desconhecido: {state}")

    # Todo preflight que pode recusar o cenário acontece antes do primeiro
    # ajuste de estoque. O bloco atômico também impede estado parcial se um
    # writer falhar depois da validação.
    batch_ref = ""
    if state == "low_stock":
        from shopman.stockman.shelflife import shelf_life_days_for

        shelf_life_days = shelf_life_days_for(sku)
        if shelf_life_days is not None:
            received_on = timezone.localdate()
            batch_ref = _ensure_seed_standard_batch(
                ref=f"{sku}-{received_on:%Y%m%d}-SEED",
                sku=sku,
                production_date=received_on,
                expiry_date=received_on + timedelta(days=shelf_life_days),
            )

    if state == "paused":
        # Publicado (aparece no cardápio) mas não vendável. É decisão do
        # operador e se distingue do esgotado honesto: não oferece "me avise".
        Product.objects.filter(sku=sku).update(is_sellable=False)
        return
    if state == "paused_channel":
        # Pausa de SUPERFÍCIE: o produto segue vendável no balcão e some do
        # "pode pedir" só na vitrine deste canal.
        ListingItem.objects.filter(
            listing__ref=listing_ref, product__sku=sku
        ).update(is_sellable=False)
        return

    clear_vitrine_stock(sku, vitrine, reason=f"{reason_prefix} {sku}")
    if state == "sold_out":
        return  # sem pronto e sem plano: é o esgotado que habilita "me avise"
    if state == "low_stock":
        product = Product.objects.get(sku=sku)
        product.metadata = {**(product.metadata or {}), "running_low_percent": STOREFRONT_LOW_STOCK_PERCENT}
        product.save(update_fields=["metadata"])
        stock.receive(
            Decimal(STOREFRONT_LOW_STOCK_QTY), sku=sku, position=vitrine,
            batch=batch_ref,
            reason=f"{reason_prefix} {sku}: últimas unidades",
        )
        return
    if state == "planned":
        stock.receive(
            Decimal(STOREFRONT_PLANNED_QTY), sku=sku, position=vitrine,
            target_date=timezone.localdate() + timedelta(days=1),
            reason=f"{reason_prefix} {sku}: planejado",
        )
        return
    raise AssertionError("estado validado sem implementação")


def _ensure_seed_standard_batch(*, ref: str, sku: str, production_date, expiry_date) -> str:
    """Cria lote Normal do cenário sem reescrever um fato de QC já existente.

    O ``ref`` determinístico identifica lote que pertence ao seed. Campo vazio é
    legado ainda não classificado e pode ser completado; qualquer outro grau é
    uma divergência histórica e faz o seed falhar de modo explícito.
    """
    from shopman.stockman.models import Batch

    batch, _ = Batch.objects.get_or_create(
        ref=ref,
        defaults={
            "sku": sku,
            "production_date": production_date,
            "expiry_date": expiry_date,
            "quality_grade_ref": "standard",
        },
    )
    _validate_seed_standard_batch(batch=batch, ref=ref, sku=sku)
    if not batch.quality_grade_ref:
        Batch.objects.filter(pk=batch.pk, quality_grade_ref="").update(
            quality_grade_ref="standard"
        )
    return batch.ref


def _validate_seed_standard_batch(*, batch, ref: str, sku: str) -> None:
    """Recusa colisão de lote antes de qualquer mutação do cenário."""
    if batch.sku != sku:
        raise CommandError(
            f"Lote de seed {ref} pertence a {batch.sku}, não a {sku}; fato preservado."
        )
    if batch.quality_grade_ref not in ("", "standard"):
        raise CommandError(
            f"Lote de seed {ref} já foi classificado como {batch.quality_grade_ref}; "
            "o seed não reescreve QC congelado."
        )


def _discard_owned_seed_output_batch(*, ref: str, sku: str, work_order_ref: str) -> None:
    """Remove versão anterior de um lote de OUTPUT somente quando a origem é o seed.

    O seed histórico já usou duas assinaturas de ``notes``. Ambas carregam a
    WorkOrder de cenário; qualquer outra origem é tratada como fato real e não
    pode ser reclassificada por uma carga demonstrativa.
    """
    from shopman.stockman.models import Batch

    batch = Batch.objects.filter(ref=ref).first()
    if batch is None:
        return
    seed_signatures = {
        f"Seed Nelson producao {work_order_ref}",
        f"Produção {work_order_ref}",
    }
    if batch.sku != sku or batch.notes not in seed_signatures:
        raise CommandError(
            f"Lote {ref} já existe fora do domínio do seed; fato de QC preservado."
        )
    batch.delete()


def _ensure_seed_active_production_supply() -> int:
    """Make every active seed WorkOrder executable against the stock ledger.

    The production board is not a mock: a seeded ``planned``/``started`` row
    must be able to cross the same Stockman gates as an operator-created row.
    Seed WorkOrders are written directly (to preserve their deterministic
    narrative and timestamps), so their normal lifecycle signals do not run.

    Reconcile the aggregate of every active WorkOrder at each seed-owned
    coordinate instead of replaying the signals on every seed run. That makes
    the operation idempotent, removes stale seed supply after status/quantity
    changes, and preserves real WorkOrders sharing the same coordinate.
    """
    from collections import defaultdict

    from shopman.stockman.models import Quant

    active_statuses = (WorkOrder.Status.PLANNED, WorkOrder.Status.STARTED)
    seed_orders = list(
        WorkOrder.objects.filter(
            source_ref__startswith="seed:production:",
            status__in=active_statuses,
            target_date__isnull=False,
        ).prefetch_related("events")
    )
    positions = {position.ref: position for position in Position.objects.all()}

    def base_coordinate(work_order):
        position = positions.get(work_order.position_ref) if work_order.position_ref else None
        return work_order.output_sku, work_order.target_date, position

    contract = "active_work_order_supply_v1"
    tagged_quants = list(
        Quant.objects.filter(
            metadata__seed_contract=contract,
            target_date__isnull=False,
            batch__in=("", "started"),
        ).select_related("position")
    )
    if not seed_orders and not tagged_quants:
        return 0
    managed_coordinates = {base_coordinate(work_order) for work_order in seed_orders}
    managed_coordinates.update(
        (quant.sku, quant.target_date, quant.position) for quant in tagged_quants
    )
    target_dates = {coordinate[1] for coordinate in managed_coordinates}
    output_skus = {coordinate[0] for coordinate in managed_coordinates}
    required = defaultdict(lambda: Decimal("0"))

    # Include every active WorkOrder at a managed coordinate. The exact target
    # therefore retains the contribution of operator-created WOs while stale
    # synthetic supply can be removed safely.
    active_orders = (
        WorkOrder.objects.filter(
            status__in=active_statuses,
            target_date__in=target_dates,
            output_sku__in=output_skus,
        )
        .prefetch_related("events")
        .order_by("pk")
    )
    for work_order in active_orders:
        sku, target_date, position = base_coordinate(work_order)
        if (sku, target_date, position) not in managed_coordinates:
            continue
        if work_order.status == WorkOrder.Status.PLANNED:
            required[(sku, target_date, position, "")] += work_order.quantity
            continue

        started_qty = work_order.started_qty or work_order.quantity
        required[(sku, target_date, position, "started")] += started_qty
        unstarted_qty = max(work_order.quantity - started_qty, Decimal("0"))
        if unstarted_qty:
            required[(sku, target_date, position, "")] += unstarted_qty

    repaired = 0
    supply_coordinates = {
        (sku, target_date, position, batch)
        for sku, target_date, position in managed_coordinates
        for batch in ("", "started")
    }
    for sku, target_date, position, batch in supply_coordinates:
        expected = required[(sku, target_date, position, batch)]
        quant = Quant.objects.filter(
            sku=sku,
            target_date=target_date,
            position=position,
            batch=batch,
        ).first()
        current = quant.quantity if quant is not None else Decimal("0")
        # Never make a valid reservation impossible merely because a seed
        # contract was reduced. The surplus remains visible until the hold is
        # resolved; a later seed pass then closes the coordinate to the WO sum.
        target = max(expected, quant.held if quant is not None else Decimal("0"))
        if quant is None and target <= 0:
            continue
        reason = (
            "Reconciliação do seed: produção iniciada"
            if batch == "started"
            else "Reconciliação do seed: produção planejada"
        )
        if quant is None:
            quant = stock.receive(
                quantity=target,
                sku=sku,
                position=position,
                target_date=target_date,
                batch=batch,
                reason=reason,
                kind="make",
                seed="nelson",
                seed_contract=contract,
            )
            repaired += 1
        elif current != target:
            stock.adjust(quant, target, reason=reason)
            repaired += 1

        metadata = dict(quant.metadata or {})
        if metadata.get("seed_contract") != contract or metadata.get("seed") != "nelson":
            metadata.update({"seed": "nelson", "seed_contract": contract})
            Quant.objects.filter(pk=quant.pk).update(metadata=metadata)
    return repaired


NOTIFICATION_TEMPLATES = {
    # Avisos ao cliente: fonte única em `shopman/shop/notification_copy.py`
    # (revisão do dono, 25/09/2026). Aqui ficam campanha, fornecedor e operador.
    **CUSTOMER_COPY,
    # Campanha de marketing. A linha existe no seed porque é AQUI que o
    # operador cola o `ns` do flow aprovado — o check W010 manda configurar, e
    # mandar configurar numa linha que não existe é mandar para o vazio.
    "announcement_published": {"subject": "Novidade na padaria", "body": "{body}\n\n{cta} {action_url}"},
    # Pedido de compra ao fornecedor (WhatsApp/SMS/e-mail via
    # `purchase._supplier_dispatch_route`). Único evento de audiência
    # FORNECEDOR, e o único do mapa de templates da Meta que não tinha
    # linha aqui: `event` é readonly no Admin, então sem esta linha o
    # template aprovado não teria onde gravar o `whatsapp_flow_ns` —
    # sobrava o `MANYCHAT_FLOW_MAP` do settings, que custa deploy.
    "purchase_request": {"subject": "Pedido de compra {purchase_ref}", "body": "Olá, {supplier_greeting}! Aqui é da {shop_name}. Precisamos repor {material_name}: {purchase_qty_display}. Pode confirmar disponibilidade, prazo e valor final? (pedido {purchase_ref})"},
    # Produção → operador (notification.send de sistema, WP-PE2).
    # Opt-in via Shop.defaults["production"]["notifications"].
    "production_late": {"subject": "Produção {work_order_ref} atrasada", "body": "A produção *{work_order_ref}* ({output_sku}) está há {elapsed_minutes} min em andamento (janela: {target_minutes} min).\n\nConfira o chão de produção."},
    "production_low_yield": {"subject": "Aproveitamento baixo no lote {work_order_ref}", "body": "O lote *{work_order_ref}* ({output_sku}) fechou com aproveitamento de {yield_percent}%.\n\nVale conferir a perda no relatório de produção."},
    "production_forgotten": {"subject": "Lote {work_order_ref} não foi aberto", "body": "O lote *{work_order_ref}* ({output_sku}) planejado para {target_date} nunca foi aberto.\n\nAbra, reagende ou cancele no planejamento."},
    "production_stock_short": {"subject": "Produção {work_order_ref} sem insumos", "body": "A produção *{work_order_ref}* ({output_sku}) falhou por estoque insuficiente.\n\nDetalhe: {error}"},
}


#: Voltaram do Yooga com código e preço reais, mas SEM ficha: alergênicos,
#: informação nutricional, dieta, porção e ingredientes são dado da casa, e do
#: tipo que ninguém inventa. É o portão da LOJA, não do balcão: nascem ocultos e
#: o `apply_shelf` os deixa só no balcão (publicados, PDV vendendo, remotos
#: pausados); ligar a loja é passo do gestor, depois de preencher a ficha. O que
#: o dono decidiu ocultar (`UNPUBLISH`) ou ainda vai decidir (`AWAITING_OWNER`)
#: fica oculto: o oculto vence.
SEM_FICHA = frozenset({
    # Seguem todos aqui, mesmo os que herdaram ficha dos "do dia". O Chá
    # Hibisco e o Chá Tônica saíram em 24/09: têm ingredientes, tabela
    # nutricional e alergênicos declarados (nenhum) no próprio seed, e o
    # dono pediu "bebidas no catálogo".
    # Dois portões cobram, e os dois têm razão: o de completude quer
    # alergênicos e tabela nutricional (as fichas de "Folhado do dia" e
    # "Focaccia do dia" nunca tiveram as duas últimas — o que existia foi
    # herdado, o que não existia não se inventa), e o do storefront quer
    # compra web para todo produto publicado. Fabricar compra só para
    # passar no portão seria enganá-lo.
    "SFTCH", "CHA-ACONCHEGO-KANFA-L50", "CHA-ACONCHEGO-KANFA-P50", "CHA-INTIMIDADE-KANFA-L50", "CHA-INTIMIDADE-KANFA-P50",
    "CHA-INTUICAO-KANFA-L70", "CHA-INTUICAO-KANFA-P50", "CHA-MAMA-KANFA-L70", "CHA-MAMA-KANFA-P50", "CHA-NAMASTE-KANFA-L70",
    "CHA-NAMASTE-KANFA-P50", "CHA-CHALOSOFIA-KANFA-P50", "CHA-VITAL-KANFA-P50",
    "SPMC", "CAFL", "CHOQ", "MOCHA", "MA", "CRP", "BRCH", "CN", "BICH", "BRRSN", "FOA",
    "DELI", "HOD",
    "COC", "CHLH", "BRNT", "URS", "PORQ", "KUBB", "BRBBP",
    "ITA", "CPBG", "BAT", "CPR", "VIEN", "PIT", "PIT4", "BGGP", "FOB", "FOC",
    "FOAP", "FOBP", "FOCP", "CRPQ", "FFGO", "FFGOP", "HODP", "JO",
})


class Command(BaseCommand):
    help = "Popula o banco com dados de produção da Nelson Boulangerie"

    def add_arguments(self, parser):
        parser.add_argument(
            "--flush",
            action="store_true",
            help="Apaga todos os dados antes de popular",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Permite --flush mesmo em produção (SHOPMAN_ENVIRONMENT=production).",
        )
        parser.add_argument(
            "--profile",
            choices=["demo", "qa"],
            default="demo",
            help=(
                "Perfil de dados dinâmicos. 'demo' (padrão) = histórico realista/aleatório "
                "de 35 dias, bom para telas vivas. 'qa' = conjunto determinístico com "
                "cenários nomeados garantidos (refs previsíveis QA-*), datas relativas a "
                "localdate(). A base estática (catálogo, canais, receitas, operadores) é "
                "idêntica nos dois. Ver docs/reference/qa-seed-scenarios.md."
            ),
        )
        parser.add_argument(
            "--closing-in-minutes",
            type=int,
            default=None,
            metavar="N",
            help=(
                "Só pilha de teste (jornada J5, #2686): hoje a loja abre à 0h e fecha "
                "daqui a N minutos; o resto da semana segue o horário normal, então a "
                "próxima abertura é a de amanhã. Recusado em produção."
            ),
        )
        parser.add_argument(
            "--descriptor",
            type=Path,
            default=NELSON_INSTANCE_DESCRIPTOR,
            help="Descritor versionado da Instância Nelson a materializar.",
        )

    def handle(self, *args, **options):
        from django.core.management.base import CommandError

        from shopman.shop.environment import environment_name, is_production

        # Guard destrutivo: --flush apaga TUDO. Em produção, exige --force explícito
        # para não zerar a loja num comando distraído. Staging/dev seguem livres.
        #
        # `is_production()` e não `== "production"`: só os quatro nomes conhecidos
        # de ambiente não-produtivo abrem esta porta. Antes, `prod` ou um valor
        # digitado errado passava reto e o flush corria sem pedir --force.
        if options["flush"] and not options["force"]:
            if is_production():
                raise CommandError(
                    f"Recusando `seed --flush` em produção "
                    f"(SHOPMAN_ENVIRONMENT={environment_name()!r}): "
                    "isto apagaria TODOS os dados da loja. Se é mesmo o que você quer, "
                    "repita com --force."
                )

        # Dado sintético nunca notifica gente de verdade — em NENHUM ambiente.
        # (O staging roda DEBUG=False com credenciais reais; sem isto, as
        # directives de notificação dos pedidos seedados disparariam SMS.)
        from shopman.shop.adapters._external import suppress

        suppress("seed")

        # Perfil de dados dinâmicos. A base estática é idêntica; só os seeders
        # dinâmicos (pedidos, produção, comandas, caixa) divergem no branch abaixo.
        self.profile = options["profile"]

        # A casa que fecha daqui a pouco (jornada J5): opção de linha de comando da
        # pilha de teste, nunca variável de ambiente (ADR-042) nem caminho de produção.
        self.closing_in_minutes = options.get("closing_in_minutes")
        if self.closing_in_minutes is not None:
            if is_production():
                raise CommandError("--closing-in-minutes é só de pilha de teste, nunca de produção.")
            if self.closing_in_minutes < 1:
                raise CommandError("--closing-in-minutes precisa ser 1 ou mais.")

        # Determinismo do perfil qa: semente fixa do RNG ANTES de qualquer seeder,
        # para que a matriz de produção (jitter em _seed_recipes) e qualquer sorteio
        # da base saiam idênticos a cada `seed --flush --profile qa`. Os cenários
        # nomeados (QA-*) já têm refs literais, então não dependem disto — mas o RNG
        # semeado garante idempotência ampla. (secrets.* — refs de Order/Session —
        # não é semeável; por isso os cenários qa usam refs explícitos.)
        if self.profile == "qa":
            random.seed(20260713)

        admin_password = self._resolve_admin_password()

        if options["flush"]:
            self._flush()

        self._materialize_instance(options["descriptor"])
        self.stdout.write(self.style.MIGRATE_HEADING("\n🥐 Populando Nelson Boulangerie...\n"))

        # PRIMEIRO de tudo: o registro de atributos precisa existir antes do
        # catálogo, porque `_seed_catalog` já grava rotulagem por ele. A
        # migração o cria em deployment; aqui é para o banco que foi truncado
        # (teste com `transaction=True`, que NÃO repõe dado de migração) ou
        # flushado.
        ensure_definitions()
        self._seed_quality_catalog()

        self._create_superuser(admin_password)
        self._seed_operators()
        self._seed_shop()
        self._seed_delivery_distance_bands()
        self._seed_delivery_zones()
        products = self._seed_catalog()
        # A revenda real da Mercearia e as caixas presente (planilha consolidada):
        # a mesma tabela que o `apply_grocery_catalog` aplica num banco que já
        # roda. Nasce só no PDV — canal remoto pede foto. Vem ANTES das marcas:
        # a das caixas presente é a da casa, e quem a grava é o `apply_brands`.
        apply_grocery(apply=True)
        # Onde cada item decidido vende (oculto ou só no balcão): a mesma tabela
        # que o `apply_catalog_decisions` aplica num banco que já roda, mais os
        # sem ficha, só no balcão. Vem depois da Mercearia, que cria o Mini Brie.
        apply_shelf(actor="seed", counter_only=SEM_FICHA)
        # Marca da casa nos feitos aqui, do fabricante na revenda: a mesma
        # tabela que o `apply_product_brands` aplica num banco que já roda.
        apply_brands(apply=True)
        # As palavras-chave aprovadas pelo dono para a Concierge (24/11/2026), as mesmas
        # que o `concierge_keywords --write` gravou no ar: "madalena" acha a Madeleine.
        # Só nos publicados, como no ar; depois da Mercearia, porque a proposta também fala
        # da água e do camembert.
        from io import StringIO

        call_command("concierge_keywords", "--write", stdout=StringIO())
        self._relink_bi_aliases()
        positions = self._seed_positions()
        self._seed_stock(products, positions)
        self._seed_gift_box_packaging_stock()
        self._seed_recipes()
        self._assert_catalog_remote_purchase_data()
        customers = self._seed_customers()
        self._seed_addresses(customers)
        channels = self._instance_channels()
        self._assert_storefront_products_orderable()
        self._seed_kds()
        self._seed_kitchen_note_tags()
        self._seed_timer_tags()

        # ── Fase dinâmica: diverge por perfil ──────────────────────────────
        # Base estática acima é idêntica nos dois perfis. Só pedidos, produção
        # operacional, comandas, caixa e alertas divergem.
        if self.profile == "qa":
            self._seed_qa_dynamic(products, customers, channels, positions)
        else:
            self._seed_demo_dynamic(products, customers, channels, positions)

        # Pedido que nasce fechado leva o carimbo do fechamento. Sem ele o Histórico
        # do Gestor (que conta pelo fechamento) cai no `updated_at` e joga a venda
        # de ontem para hoje (beta 05/11, ge:BI-03).
        self._stamp_closed_orders()

        # Pedido sem forma de pagamento não existe (decisão do dono, 06/11/2026,
        # GES-03): o seed é a única porta que cria pedido sem passar pelo commit,
        # então ele se confere antes de dizer "completo".
        self._assert_every_order_has_payment()

        # DEPOIS da fase dinâmica, de propósito: é `_seed_cash_register` quem recria o
        # `pdv-main` (via `Terminal.default()`) e declara o hardware da casa. A loja
        # tem a última palavra sobre a própria config — o seed só preenche lacuna.
        self._restore_terminal_config()

        # DEPOIS do catálogo e das coleções, que é de onde a proposta sai. Sem
        # isto o registro de atributos nasce vazio num banco seedado, e o motor
        # de sugestão fica só com a co-ocorrência — que numa base sem histórico
        # de cestas é nada. Tudo entra como PROPOSTA (source=derived,
        # reviewed=False): o gestor revisa no Admin, e o que ele escreveu à mão
        # nunca é sobrescrito.
        call_command("propose_product_attributes", verbosity=0)

        self.stdout.write(self.style.SUCCESS("\n✅ Seed Nelson completo!\n"))

    @staticmethod
    def _live_order_payment(channel_ref: str, total_q: int) -> dict:
        """A forma de pagamento de um pedido do seed que ainda está em andamento.

        Ninguém pagou ainda, e nada é cobrança digital pendente (que travaria o
        avanço do board esperando um Pix que nunca cai): é dinheiro na retirada.
        No PDV é a marca de "receber na retirada" (``collection: on_delivery``);
        na loja e no WhatsApp, o dinheiro de retirada que o checkout grava.
        """
        if channel_ref == "pdv":
            return {"method": "cash", "collection": "on_delivery", "amount_q": total_q}
        return {"method": "cash"}

    def _assert_every_order_has_payment(self) -> None:
        """Falha o seed se algum pedido nasceu sem forma de pagamento.

        A régua é a mesma do commit (``policies.order_payment``): forma
        conhecida, ``mixed`` só com linhas, e "em conta" só para cliente com a
        conta na casa. O iFood entra pela régua dele (``external``).
        """
        from django.core.management.base import CommandError

        from shopman.shop.policies.order_payment import payment_refusal

        reasons = {
            "payment_method_missing": "sem forma de pagamento",
            "house_account_not_allowed": "em conta para cliente sem conta na casa",
        }
        offenders = []
        for ref, data in Order.objects.values_list("ref", "data").iterator():
            refused = payment_refusal(data)
            if refused is not None:
                offenders.append(f"{ref} ({reasons[refused[0]]})")
        if offenders:
            raise CommandError(
                "O seed criou pedido sem forma de pagamento válida: " + ", ".join(offenders[:20])
                + (f" e mais {len(offenders) - 20}" if len(offenders) > 20 else "")
            )

    def _materialize_instance(self, path: Path) -> None:
        try:
            descriptor = load_descriptor(path)
            instance_ref = descriptor["instance"]["ref"]
            if instance_ref != "nelson":
                raise ValueError(
                    "o seed de demonstração Nelson exige instance.ref='nelson'; "
                    "use `instance_descriptor apply` para outra Instância"
                )
            # O seed preserva o que o banco tem diferente da última versão
            # aplicada (``keep``): num banco recém-limpo não há divergência, e num
            # banco em uso quem decide sobrescrever é `instance_descriptor apply`.
            result = apply_to_database(descriptor, actor="seed", on_drift="keep")
        except (ShopSingletonViolation, InstanceDriftConflict) as exc:
            raise CommandError(str(exc)) from exc
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f"descritor de Instância inválido: {exc}") from exc
        self.instance_descriptor = descriptor
        summary = ", ".join(f"{key} {value}" for key, value in result["summary"].items())
        self.stdout.write(
            "  ✅ Instância materializada pelo descritor "
            f"{path} ({summary or 'sem mudanças'})"
        )
        kept = [change["path"] for change in result["changes"] if change["action"] == "kept"]
        if kept:
            self.stdout.write(self.style.WARNING(
                f"  ⚠️ {len(kept)} valor(es) mudados no banco foram preservados: {', '.join(kept[:10])}"
            ))

    def _the_shop(self) -> Shop:
        try:
            return the_shop()
        except ShopSingletonViolation as exc:
            raise CommandError(str(exc)) from exc

    def _instance_channels(self) -> dict[str, Channel]:
        expected = {"pdv", STOREFRONT_REF, "ifood", "whatsapp"}
        channels = {
            channel.ref: channel
            for channel in Channel.objects.filter(ref__in=expected)
        }
        missing = sorted(expected - channels.keys())
        if missing:
            raise CommandError(
                "descritor Nelson não materializou os canais transacionais: "
                f"{', '.join(missing)}"
            )
        return channels

    def _seed_demo_dynamic(self, products, customers, channels, positions):
        """Perfil demo: histórico realista/aleatório de 35 dias + board vivo.

        Comportamento histórico do seed — bom para telas "vivas" e apresentação.
        Ordem e chamadas preservadas byte-a-byte (sem regressão de demo).
        """
        self._seed_pos_tabs()
        self._seed_orders(products, customers, channels)
        self._seed_security_reliability_edges(products, customers, channels)
        self._seed_fiscal_example()
        self._seed_sessions(channels)
        self._seed_stock_alerts(products, positions)
        self._seed_operator_alerts()
        self._seed_promotions()
        self._seed_payments()
        self._seed_fulfillments()
        self._seed_directives()
        self._seed_loyalty(customers)
        # ⚠️ DEPOIS dos pedidos, de propósito: o insight é DERIVADO do histórico. Sem esta
        # chamada, o seed criava 1.169 pedidos e nenhum `CustomerInsight` — RFM dizia "lost"
        # para todo mundo, churn ficava no default e TODO público comportamental do Marketing
        # (campeões, em risco, recompra, favoritos) resolvia zero. A campanha alcançaria
        # ninguém e ninguém saberia por quê.
        self._seed_customer_insights()
        self._seed_campaigns()
        self._seed_notification_templates()
        self._seed_omotenashi_copy()
        self._seed_day_closing()
        self._seed_cash_register()
        self._seed_operation_checklist_runs()

        # B.I.: sem movimento de prateleira o painel de abastecimento nasce vazio.
        self._seed_bi_history(products, positions)

    def _seed_qa_dynamic(self, products, customers, channels, positions):
        """Perfil qa: conjunto determinístico com cenários nomeados garantidos.

        Cada cenário nasce com ref previsível (QA-*) e datas relativas a
        localdate(), para que testes/QA ancorem sem criar dado à mão. Idempotente:
        ``seed --flush --profile qa`` duas vezes produz o mesmo conjunto de refs.
        Ver docs/reference/qa-seed-scenarios.md.
        """
        # Config estática compartilhada com o demo (independente de pedidos): mesma
        # chamada, mesmo resultado — só não é "dinâmica" no sentido de aleatória.
        self._seed_stock_alerts(products, positions)
        self._seed_promotions()
        self._seed_campaigns()
        self._seed_notification_templates()
        self._seed_omotenashi_copy()
        self._seed_qa_marketing_audience(customers)
        self._seed_loyalty(customers)
        self._seed_operation_checklist_runs()

        # Cenários nomeados determinísticos (Fase 2 do SEED-DATA-QUALITY-PLAN).
        self._seed_qa_orders(products, customers, channels)
        self._seed_production_demand_history(products, channels, timezone.now())
        self._seed_qa_production_stuck_batch()
        # A fornada presa nasce depois de ``_seed_recipes``; reconcilie-a antes
        # de a matriz QA deliberadamente dirigir SKUs a estados de vitrine.
        # Rodar isto depois de ``_seed_qa_storefront_availability`` reabriria o
        # SKU que o cenário acabou de marcar como indisponível.
        _ensure_seed_active_production_supply()
        self._seed_qa_pos_tabs()

        # Caixa/fechamento já são determinísticos e datados por localdate() — reuso.
        self._seed_cash_register()   # 1 turno aberto (hoje) + 1 fechado c/ divergência (ontem)
        self._seed_day_closing()

        # Comandas abertas (uma delas na tab 00001007 = comanda POS aberta com itens).
        self._seed_sessions(channels)

        # Attachers genéricos que operam sobre os pedidos já criados. Cada um filtra
        # por status e pula pedidos que já têm o artefato — então respeitam os estados
        # específicos dos cenários qa (pending fica pending, refunded fica refunded).
        self._seed_operator_alerts()
        self._seed_payments()
        self._seed_fulfillments()
        self._seed_directives()
        self._seed_fiscal_example()

        # Cenários de DISPONIBILIDADE da vitrine (cliente): roda por último, depois
        # de todo estoque/produção, para dirigir SKUs reais a cada estado da loja.
        self._seed_qa_storefront_availability(positions)

        # B.I.: sem movimento de prateleira o painel de abastecimento nasce
        # vazio. Vai depois da vitrine para não disputar os quants dela.
        self._seed_bi_history(products, positions)

    def _seed_qa_marketing_audience(self, customers: dict) -> None:
        """Named consented cohort large enough to cross the real send guardrail.

        The generic seed intentionally has only five marketing consents, while a
        normal WhatsApp campaign requires ten eligible people.  That makes the
        guardrail impossible to exercise.  QA gets twelve obviously synthetic,
        tagged customers; demo/production-shaped data stays untouched.
        """

        from shopman.guestman import ConsentService

        tier = PriceTier.objects.get(ref="varejo")
        tag = CustomerTag.resolve(["QA Marketing E2E"])[0]
        for index in range(1, 13):
            ref = f"QA-MKT-{index:03d}"
            phone = f"+554390000{index:04d}"
            customer, _created = Customer.objects.update_or_create(
                ref=ref,
                defaults={
                    "first_name": "Teste",
                    "last_name": f"Marketing {index:02d}",
                    "customer_type": "individual",
                    "phone": phone,
                    # Cohort sintética explicitamente adulta: a resolução real
                    # de Marketing exige DOB canônico >= 18 anos e deve poder
                    # exercitar o caminho feliz sem enfraquecer essa guarda.
                    "birthday": date(1990, 1, 1),
                    "is_active": True,
                },
            )
            if tier is not None:
                customer.price_tiers.set([tier])
            ContactPoint.objects.update_or_create(
                customer=customer,
                type="whatsapp",
                value_normalized=phone,
                defaults={"is_primary": True, "value_display": phone},
            )
            customer.tags.add(tag)
            ConsentService.grant_consent(
                customer.ref,
                "whatsapp",
                source="seed:qa:marketing-e2e",
            )
            customers[ref] = customer
        self.stdout.write(
            "  ✅ 12 clientes sintéticos QA-MKT-* com consentimento e tag "
            "'QA Marketing E2E'"
        )

    #: SKU canônico de cada estado de vitrine no perfil qa (datas relativas).
    #: Fonte única no módulo — o `qa_scenarios` arma os mesmos estados sem reseed.
    QA_STOREFRONT_STATES = STOREFRONT_STATES

    def _seed_qa_storefront_availability(self, positions):
        """Deixa 4 SKUs reais em cada estado de disponibilidade da LOJA, para QA/
        testes da vitrine do cliente (o resto continua ``available``). Determinístico.
        """
        vitrine = positions["vitrine"]
        for state, sku in self.QA_STOREFRONT_STATES.items():
            apply_storefront_state(state, sku, vitrine=vitrine)

        self.stdout.write("  ✅ Vitrine QA: esgotado/últimas/lista-de-espera/pausado")

    def _shop_operates_on(self, day: date) -> bool:
        """A loja abre neste dia? Pergunta ao calendário, nunca a um literal.

        O seed datava produção, encomenda e histórico com ``weekday() == 6``
        (domingo) copiado à mão do horário da Nelson. Copiar a resposta faz as
        duas fontes divergirem no instante em que o horário muda — no staging
        24/7 a loja abre domingo, e os literais deixariam o dia sem fornada
        planejada e sem histórico. ``Shop.opening_hours`` (+ feriados) é o dono
        único da pergunta.
        """
        from shopman.shop.services.business_calendar import is_open_on

        # Shop carregado uma vez: o histórico pergunta por 35 dias e a encomenda
        # por produto × 7 dias — sem cache seria uma query por pergunta.
        shop = getattr(self, "_calendar_shop", None)
        if shop is None:
            from shopman.shop.models import Shop

            shop = self._calendar_shop = Shop.load()
        return is_open_on(day, shop=shop)

    def _staging_autopilot_enabled(self) -> bool:
        """True quando este deployment roda o piloto automático de staging.

        Uma chave só para "staging se opera sozinho": o mesmo interruptor que
        liga o operador de mentira também abre a loja 24/7. Duas perguntas
        separadas divergiriam — loja fechada com piloto ligado é pedido que
        nunca sai do lugar.
        """
        from shopman.shop.services import staging_autopilot

        return staging_autopilot.is_enabled()

    # ────────────────────────────────────────────────────────────────
    # Shop
    # ────────────────────────────────────────────────────────────────

    @transaction.atomic
    def _seed_quality_catalog(self):
        """Reinstala o contrato canônico do QC em dados demonstrativos.

        O seed é dono destes refs fixos e pode atualizá-los; lotes históricos
        continuam imutáveis porque já congelaram grau e percentual próprios.
        O preflight recusa uma política alheia que ocupe o default ou um rank
        canônico. A transação garante que o seed nunca deixe meia escala nova
        misturada com meia escala antiga se encontrar esse conflito.
        """
        canonical_refs = [ref for ref, *_ in QUALITY_GRADES]
        canonical_ranks = [rank for _ref, _label, rank, _markdown, _default in QUALITY_GRADES]
        conflicts = list(
            QualityGrade.objects.exclude(ref__in=canonical_refs)
            .filter(Q(is_default=True) | Q(rank__in=canonical_ranks))
            .order_by("ref")
            .values_list("ref", flat=True)
        )
        if conflicts:
            joined = ", ".join(conflicts)
            raise CommandError(
                "Catálogo de QC não canônico conflita com default/ranks reservados: "
                f"{joined}. Use `seed --flush` para reconstruir o catálogo canônico."
            )

        # Recriar o bloco inteiro, dentro do savepoint, evita a janela em que
        # ranks trocados entre dois refs canônicos violariam ``rank UNIQUE``.
        # Não há FK para estes models: os fatos históricos guardam refs opacas.
        QualityDefect.objects.filter(
            ref__in=[ref for ref, *_ in QUALITY_DEFECTS] + [ref for ref, *_ in QUALITY_YIELD_REASONS]
        ).delete()
        QualityGrade.objects.filter(ref__in=canonical_refs).delete()
        for ref, label, rank, markdown, is_default in QUALITY_GRADES:
            QualityGrade.objects.create(
                ref=ref,
                label=label,
                rank=rank,
                markdown_percent=markdown,
                is_default=is_default,
                is_active=True,
            )
        for ref, label, hint, forces_discard, position in QUALITY_DEFECTS:
            QualityDefect.objects.create(
                ref=ref,
                label=label,
                hint=hint,
                forces_discard=forces_discard,
                position=position,
                is_active=True,
            )
        for ref, label, kind, measure, position in QUALITY_YIELD_REASONS:
            QualityDefect.objects.create(ref=ref, label=label, kind=kind, measure=measure, position=position)
        self.stdout.write("  ✓ Catálogo de QC: 4 graus, 7 motivos de perda e 12 de rendimento")

    def _seed_shop(self):
        # Feriados de fechamento SEMPRE à frente da data de hoje (próxima ocorrência do
        # dia fixo). Assim o seed nunca nasce com data passada — relativo a "hoje".
        today = timezone.localdate()

        def _next_occurrence(month: int, day: int) -> str:
            candidate = date(today.year, month, day)
            if candidate < today:
                candidate = date(today.year + 1, month, day)
            return candidate.isoformat()

        closed_dates = [
            {"date": _next_occurrence(12, 25), "label": "Natal"},
            {"date": _next_occurrence(12, 31), "label": "Réveillon"},
            {"date": _next_occurrence(1, 1), "label": "Confraternização Universal"}
        ]

        opening_hours = {
            "monday":    {"open": "09:00", "close": "18:00"},
            "tuesday":   {"open": "09:00", "close": "18:00"},
            "wednesday": {"open": "09:00", "close": "18:00"},
            "thursday":  {"open": "09:00", "close": "18:00"},
            "friday":    {"open": "09:00", "close": "18:00"},
            "saturday":  {"open": "09:00", "close": "18:00"},
            # sunday: fechado
        }

        # Staging com piloto automático: a loja abre a semana inteira, o dia
        # inteiro. Um testador que só tem a noite livre (ou o domingo) precisa
        # conseguir pedir — com o horário real da Nelson ele bate em "fechado"
        # e o aceite do pedido é adiado para a próxima abertura, que pode ser
        # no dia seguinte. Mesmo motivo para zerar os feriados.
        if self._staging_autopilot_enabled():
            opening_hours = {
                day: {"open": "00:00", "close": "23:59"}
                for day in (
                    "monday", "tuesday", "wednesday", "thursday",
                    "friday", "saturday", "sunday",
                )
            }
            closed_dates = []
            self.stdout.write(
                "  🤖 Piloto automático de staging: loja aberta 24/7, sem feriados."
            )

        # Jornada J5 (#2686): a casa abriu à 0h e fecha daqui a N minutos; amanhã
        # segue o horário de sempre. A pilha de teste passa a opção; nada lê isto ao ar.
        if getattr(self, "closing_in_minutes", None) is not None:
            from datetime import timedelta as _td

            from django.utils import timezone as _tz

            now = _tz.localtime()
            closes = (now + _td(minutes=self.closing_in_minutes)).replace(second=0, microsecond=0)
            if closes <= now:
                closes += _td(minutes=1)
            if closes.date() != now.date():
                raise CommandError(
                    "--closing-in-minutes cairia depois da meia-noite: rode mais cedo ou com N menor."
                )
            today = now.strftime("%A").lower()
            close_hhmm = closes.strftime("%H:%M")  # hora-ok: contrato "HH:MM" do opening_hours, não tela
            opening_hours = {**opening_hours, today: {"open": "00:00", "close": close_hhmm}}
            closed_dates = [d for d in closed_dates if d["date"] != now.date().isoformat()]
            from shopman.utils.formatting import format_clock

            self.stdout.write(f"  🕘 Pilha de teste: a loja fecha hoje às {format_clock(closes)} (--closing-in-minutes).")

        # A loja é a que o descritor materializou (``_materialize_instance``),
        # nunca uma pk fixa: depois de um ``--flush`` a sequência não volta a 1, e
        # um ``update_or_create(pk=1)`` criava uma segunda loja (laudo A6-1).
        shop = self._the_shop()
        shop_fields = {
            "legal_name": "N.H.K. Panificadora Ltda.",
            # CNPJ emitente da NFC-e: o adapter fiscal (Focus NFe) lê de Shop.document
            # como default (sem precisar de FOCUS_NFE_CNPJ_EMITENTE no ambiente).
            "document": "02119381000158",
            "brand_name": "Nelson Boulangerie",
            "short_name": "Nelson",
            # O host da loja: vai no fim do SMS de código (``@host #código``, WebOTP),
            # e o celular só preenche sozinho se for o host da página aberta.
            "storefront_host": "www.nelsonboulangerie.com.br",
            "tagline": "Padaria Artesanal",
            "description": "Segue rigorosamente as normas da panificação artesanal francesa.",
            # A voz que a IA usa ao escrever para a Nelson — catálogo E anúncio, uma
            # fonte só. Antes vivia como literal no código do backstage, invisível
            # para quem opera, e a campanha não tinha voz nenhuma.
            "brand_voice": (
                "Você escreve para a Nelson Boulangerie, uma padaria artesanal "
                "brasileira que segue as normas da panificação francesa. Escreva em "
                "português do Brasil, na primeira pessoa do plural (\"nós\", "
                "\"conosco\"), nunca \"a gente\". Tom acolhedor e concreto, sem "
                "superlativo vazio, sem emoji e sem travessão (—). Responda APENAS "
                "com o texto pedido, sem aspas, sem rótulo e sem comentário."
            ),
            # ⚠️ O GLÚTEN vem primeiro e é dito no POSITIVO, não como
            # ressalva. A casa é uma padaria: trabalha com farinha de trigo
            # todos os dias, não tem linha segregada e não pretende ter
            # (decisão do dono, 08/09/2026). Por isso nenhum produto afirma
            # "sem glúten" — e o cliente celíaco precisa ler isso na primeira
            # linha, não deduzir do silêncio.
            #
            # O resto é contaminação cruzada de cozinha compartilhada, no
            # formato que a RDC 727/2022 pede ("pode conter"). Ver
            # `shop/legal_parameters.py`.
            "food_safety_notice": (
                "Somos uma padaria: trabalhamos com farinha de trigo todos os dias. "
                "Todos os nossos produtos contêm ou podem conter glúten, e não temos "
                "como assegurar a ausência dele em nenhum item. "
                "Untamos formas, placas e caixas de massa com óleo de soja, então nossas "
                "massas podem conter soja. "
                "Produzido em cozinha compartilhada, pode conter ainda traços de leite, "
                "ovos, castanha-do-brasil, castanha de caju, gergelim, mostarda, sulfitos e "
                "pimenta-do-reino."
            ),
            "heading_font": "Instrument Sans",
            "body_font": "Instrument Sans",
            "border_radius": "soft",
            # A paleta da marca é dado da loja (``Shop.brand_palette``).
            "brand_palette": NELSON_BRAND_PALETTE,
            "primary_color": "#7C3A40",
            "secondary_color": "#2C1810",
            "accent_color": "#8B4513",
            "neutral_color": "#FCF7EE",
            "neutral_dark_color": "#1A0F0A",
            "formatted_address": "Av. Madre Leônia Milito, 446 - Bela Suíça, Londrina - PR, 86050-270",
            "route": "Av. Madre Leônia Milito",
            "street_number": "446",
            "neighborhood": "Bela Suíça",
            "city": "Londrina",
            "state_code": "PR",
            "postal_code": "86050-270",
            "country": "Brasil",
            "country_code": "BR",
            # As coordenadas da ficha no Google Maps (o link "como chegar" da
            # landing antiga). As de antes caíam 3,4 km ao norte, numa distribuidora
            # do Centro: mapa, coleta do motoboy e frete por distância partiam de lá.
            "latitude": -23.3348384,
            "longitude": -51.1673157,
            "phone": "554333231997",
            "email": "nelson@boulangerie.com.br",
            "default_ddd": "43",
            # Só o que é VERDADE. As três linhas de `example` que moravam
            # aqui não eram inertes: `build_shop_projection` as entrega ao
            # `ShopHeader.vue`, que as renderiza como ícones clicáveis no
            # rodapé, e `presentation/seo.ts` as declara em `sameAs` do
            # JSON-LD — ou seja, a loja dizia ao Google que `example.com` é
            # o perfil oficial da Nelson. Link errado é pior que link
            # nenhum: com a lista vazia o rodapé não desenha a seção
            # (`v-if="socialLinks.length"`) e o `sameAs` some.
            # Os perfis reais (os que a landing antiga declarava) e os textos
            # de busca vêm da MESMA fonte que leva a presença de busca a um
            # banco já semeado, sem reseed: `apply_search_presence`.
            "social_links": [
                "https://wa.me/554333231997",
                *BRAND_PROFILES
            ],
            **SEARCH_FIELDS,
            "opening_hours": opening_hours,
            # Venda sem conexão desligada (dono, 03/11/2026): ligar depende da
            # NFC-e em contingência (tpEmis 9), que ainda não existe.
            "pos_offline_sale_enabled": False,
            "defaults": {
                "menu": {
                    "dynamic_collections": ["featured", "fresh_from_oven", "new_arrivals"],
                },
                # Não retirado (DEV-2026-089, dono, 24/11/2026): a loja retém 40% do valor
                # dos itens feitos para a encomenda; provisório até medir o custo real.
                "no_show": {"retention": {"percent": 40, "decided_at": "2026-11-24", "provisional": True}},
                "notifications": {"backend": "console"},
                "rules": {
                    # Políticas de pedido/entrega em centavos. 0 = desligada.
                    "minimum_order_q": 0,        # sem mínimo geral (ticket baixo)
                    "delivery_minimum_q": 2500,  # R$ 25,00 mínimo só p/ entrega
                    "free_delivery_above_q": 0,  # frete grátis desligado
                    # Taxa de entrega quando a distância não pôde ser calculada (endereço
                    # sem geocode / loja sem coordenada): fallback em vez de bloquear.
                    "default_delivery_fee_q": 800,  # R$ 8,00 (faixa do meio)
                },
                "pos": {
                    # Nelson oferece NFC-e no balcão. O toggle 'Nota fiscal' aparece no
                    # PDV quando isto está on E o adapter fiscal está configurado.
                    "fiscal_toggle": True,
                },
                "pickup_slots": [
                    {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                    {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                    {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"}
                ],
                "pickup_slot_config": {
                    "rounding_minutes": 30,
                    "history_days": 30,
                },
                "max_preorder_days": 30,
                "closed_dates": closed_dates,
                "production": {
                    "suggestion": {
                        "seasons": {
                            "hot":  [10, 11, 12, 1, 2, 3],
                            "mild": [4, 5, 9],
                            "cold": [6, 7, 8],
                        },
                        "high_demand_multiplier": "1.2",
                        "safety_stock_percent": "0.20",
                    },
                },
                "stock_alerts": {
                    "cooldown_minutes": 60,  # mín. entre re-avisos do mesmo alerta
                },
                "loyalty": {
                    "points_per_real": 1,    # 1 ponto por R$ 1,00
                    "stamps_target": 10,     # cartela de 10 carimbos
                    "tiers": [
                        {"name": "bronze", "threshold": 0},
                        {"name": "silver", "threshold": 500},
                        {"name": "gold", "threshold": 2000},
                        {"name": "platinum", "threshold": 5000}
                    ],
                },
            },
        }
        for field_name, value in shop_fields.items():
            setattr(shop, field_name, value)
        shop.save()
        self.stdout.write("  ✅ Shop atualizado")
        apply_search_presence(shop, overwrite=True)
        self.stdout.write("  ✅ Perguntas frequentes iniciais")

    # ────────────────────────────────────────────────────────────────
    # Delivery Zones
    # ────────────────────────────────────────────────────────────────

    def _seed_delivery_distance_bands(self):
        """Motor de precificação: taxa por faixa de distância (loja→endereço)."""
        from shopman.shop.models import DeliveryDistanceBand

        shop = self._the_shop()
        bands = [
            {"max_distance_km": "3.00", "fee_q": 500, "sort_order": 10},    # até 3 km → R$ 5,00
            {"max_distance_km": "6.00", "fee_q": 800, "sort_order": 20},    # até 6 km → R$ 8,00
            {"max_distance_km": "10.00", "fee_q": 1200, "sort_order": 30},  # até 10 km → R$ 12,00
        ]
        created_count = 0
        for data in bands:
            _, created = DeliveryDistanceBand.objects.update_or_create(
                shop=shop,
                max_distance_km=data["max_distance_km"],
                defaults={k: v for k, v in data.items() if k != "max_distance_km"},
            )
            if created:
                created_count += 1
        self.stdout.write(
            f"  ✅ Faixas de distância: {len(bands)} configuradas ({created_count} novas). "
            "Acima de 10 km → fora da área."
        )

    def _seed_delivery_zones(self):
        """Exceções à distância: override (taxa fixa) e exclude (não entregar)."""
        from shopman.shop.models import DeliveryZone

        shop = self._the_shop()
        # A taxa primária vem das faixas de distância; estas zonas são exceções.
        zones = [
            {
                "name": "Bairro Bela Suíça (cortesia)",
                "mode": DeliveryZone.MODE_OVERRIDE,
                "zone_type": DeliveryZone.ZONE_TYPE_NEIGHBORHOOD,
                "match_value": "Bela Suíça",
                "fee_q": 0,     # entrega grátis (sobrepõe a distância)
                "sort_order": 5,
            },
            {
                "name": "Fora de Londrina (Cambé/Ibiporã)",
                "mode": DeliveryZone.MODE_EXCLUDE,
                "zone_type": DeliveryZone.ZONE_TYPE_CEP_PREFIX,
                "match_value": "862",  # não entregamos nestes CEPs
                "fee_q": 0,
                "sort_order": 30,
            }
        ]
        created_count = 0
        for data in zones:
            _, created = DeliveryZone.objects.update_or_create(
                shop=shop,
                name=data["name"],
                defaults={k: v for k, v in data.items() if k != "name"},
            )
            if created:
                created_count += 1
        self.stdout.write(
            f"  ✅ Zonas de entrega (exceções): {len(zones)} configuradas ({created_count} novas)"
        )

    # ────────────────────────────────────────────────────────────────
    # Superuser
    # ────────────────────────────────────────────────────────────────

    def _resolve_admin_password(self) -> str:
        password = os.environ.get("ADMIN_PASSWORD")
        if password:
            normalized = password.strip().lower()
            if not settings.DEBUG and (len(password) < 12 or normalized in {"admin", "password", "shopman", "changeme"}):
                raise CommandError(
                    "ADMIN_PASSWORD inseguro para seed fora de DEBUG; "
                    "use uma senha forte e temporaria."
                )
            return password

        if settings.DEBUG:
            return "admin"

        raise CommandError(
            "ADMIN_PASSWORD precisa estar definido antes de rodar o seed fora de DEBUG."
        )

    def _create_superuser(self, password: str):
        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser(
                username="admin",
                # O e-mail da casa, não `example.com`: é o endereço que um fluxo
                # de recuperação de senha do Admin usaria.
                email="nelson@boulangerie.com.br",
                password=password,
            )
            self.stdout.write("  ✅ Superuser 'admin' criado")
        else:
            self.stdout.write("  ⏭️  Superuser 'admin' ja existe")

    def _seed_operators(self):
        """Delega ao `setup_operators`: o elenco tem UM dono.

        Aqui viviam quatro pessoas com ``user_permissions`` copiadas à mão —
        ``marina`` tinha sete permissões que imitavam o grupo "Gerente" sem serem
        ele. Duas listas para a mesma pergunta ("quem pode o quê?") saem de
        sincronia no primeiro dia em que alguém mexe só numa: mudar o grupo
        "Gerente" não alcançava ninguém, e a tela de Grupos do Admin mostrava
        gente sem grupo nenhum operando o sistema inteiro.

        O comando irmão é idempotente e não toca em dado de negócio, então
        também serve para consertar acesso no staging **sem** rodar este seed —
        que recriaria o catálogo e milhares de pedidos falsos.
        """
        call_command("setup_operators", "--yes", "--groups-ready", verbosity=0)
        nomes = ", ".join(u for u, *_ in setup_operators.CAST)
        self.stdout.write(f"  ✅ Operadores em grupos, PIN {setup_operators.DEV_PIN}: {nomes}")

    # ────────────────────────────────────────────────────────────────
    # Flush
    # ────────────────────────────────────────────────────────────────

    def _flush(self):
        self.stdout.write("  Limpando dados anteriores...")

        def hard_delete(model):
            return model._base_manager.all()._raw_delete(model._base_manager.db)

        # Sequências de refs (ORDER_REF etc.): zerar para os pedidos recomeçarem do A00
        # a cada seed em vez de continuar de onde pararam num re-seed no mesmo dia.
        from shopman.refs.models import RefSequence

        RefSequence.objects.all().delete()

        # Contador sequencial de código de WorkOrder (WO-YYYY-NNNNN) vive numa tabela
        # PRÓPRIA do craftsman — diferente da RefSequence do shopman.refs acima. Sem
        # zerá-la, os códigos de produção continuam de onde pararam a cada re-seed
        # (WO-2026-00042 → 00043 …), quebrando a idempotência do perfil qa. Zerar aqui
        # faz o `--flush` recomeçar do WO-2026-00001 — estado limpo canônico.
        from shopman.craftsman.models.sequence import RefSequence as CraftRefSequence

        CraftRefSequence.objects.all().delete()

        # OvenRun guarda apenas a ref textual da WorkOrder. ``--flush`` apaga
        # TODAS as WOs logo abaixo; deixar uma medição sobreviver criaria fato
        # órfão e colisão quando a sequência recomeçasse. No seed SEM flush, em
        # contraste, apenas medições marcadas como sintéticas são renovadas.
        from shopman.backstage.models import OvenRun

        OvenRun.objects.all().delete()

        # The environment-guarded --flush removes all demo orders. Keep the
        # physical reader configuration, but do not leave a FK to erased orders.
        # This is only the existing destructive seed boundary, never a return API.
        from shopman.backstage.models import DeliveryDevice

        DeliveryDevice.objects.update(current_order=None)

        # Payments (o carimbo de cada transação aponta para ela e sai antes)
        from shopman.shop.models import PaymentTransactionContext

        hard_delete(PaymentTransactionContext)
        hard_delete(PaymentTransaction)
        PaymentIntent.objects.all().delete()

        # A nota fiscal dos pedidos de exemplo (D-037, #3428) vai junto com eles.
        # O FiscalDocument não tem FK para o pedido (um Core não importa outro),
        # então apagar os pedidos não a leva: sem esta linha, a segunda passada
        # achava a nota órfã do pedido apagado.
        from shopman.fiscalman.models import FiscalDocument

        FiscalDocument.objects.all().delete()

        # Marketing é um ledger protegido e precisa sair antes de cliente, catálogo e
        # usuário. Não basta apagar ``Announcement`` no fim: snapshots ainda ligados a
        # clientes usam SET_NULL, mas a própria constraint exige customer OU
        # subscription_ref. O SET_NULL intermediário portanto falha antes de o anúncio
        # ser alcançado. A ordem abaixo percorre o grafo do filho para a raiz; raw delete
        # é deliberado porque os eventos/artefatos são imutáveis durante a operação do
        # app, mas ``seed --flush`` é justamente o boundary destrutivo já protegido pelo
        # guard de ambiente acima.
        from shopman.shop.models import (
            AudienceSnapshot,
            AudienceSnapshotMember,
            DeliveryAttempt,
            DeliveryReconciliation,
            DeliveryTarget,
            MarketingAISuggestion,
            MarketingAISuggestionEvent,
            MarketingAuditEvent,
            MarketingCommandReceipt,
            MarketingConfirmation,
            MarketingContentArtifact,
            MarketingOutbox,
            MarketingPlatformAuditEvent,
            MarketingQuotaUsage,
            MarketingSafetyState,
            MarketingSecurityEvent,
            MarketingTestReceipt,
            UserNotification,
            UserNotificationEvent,
        )

        for model in [
            DeliveryReconciliation,
            DeliveryAttempt,
            DeliveryTarget,
            MarketingOutbox,
            MarketingAISuggestionEvent,
            MarketingSecurityEvent,
            MarketingPlatformAuditEvent,
            MarketingAuditEvent,
            UserNotificationEvent,
            MarketingConfirmation,
            MarketingAISuggestion,
            MarketingContentArtifact,
            AudienceSnapshotMember,
            AudienceSnapshot,
            MarketingCommandReceipt,
            MarketingTestReceipt,
            MarketingQuotaUsage,
            MarketingSafetyState,
            UserNotification,
            Announcement,
            Campaign,
            AnnouncementTemplate
        ]:
            hard_delete(model)

        # Orderman. Os recibos de ``IdempotencyKey`` saem junto com os pedidos (#5500):
        # o ref do pedido é sorteado no dia e só é único contra ``Order``, então o
        # pedido novo de um re-seed no mesmo dia pode nascer com o ref de um apagado e
        # herdar o recibo dele (o contexto da venda do PDV apontando um turno que não
        # existe mais, a fase do lifecycle dada como feita). É a regra da purga do
        # go-live (``config/synthetic_purge.py``), que já apaga os recibos.
        for model in [
            IdempotencyKey,
            FulfillmentItem,
            Fulfillment,
            Directive,
            OrderEvent,
            OrderItem,
            Order,
            SessionItem,
            Session,
            Channel
        ]:
            model.objects.all().delete()

        # B.I.: a curadoria de de-paras é assinada por gente e NÃO é dado de seed —
        # sobrevive ao flush. Mas a FK para o produto é PROTECT (apagar catálogo não
        # pode apagar tradução em silêncio), então apagar Product abaixo estouraria
        # ProtectedError com qualquer alias confirmado — e o flush não é transacional:
        # pararia aqui com metade do banco já apagada. O flush solta a FK guardando o
        # SKU; `_relink_bi_aliases` religa por SKU quando o catálogo renasce. Produto
        # que não voltar fica com FK vazia — a semântica existente de produto extinto.
        from shopman.backstage.models import ProductAlias

        self._alias_product_keys = {
            pk: (sku, name)
            for pk, sku, name in ProductAlias.objects.filter(product__isnull=False)
            .values_list("pk", "product__sku", "product__name")
        }
        ProductAlias.objects.filter(product__isnull=False).update(product=None)

        # Offerman
        for model in [ListingItem, Listing, CollectionItem, Collection, ProductComponent, Product]:
            model.objects.all().delete()

        # Stockman
        from shopman.stockman.models import Hold, Move, Quant

        hard_delete(Move)
        for model in [StockAlert, Hold, Quant, Position]:
            model.objects.all().delete()

        # Craftsman
        from shopman.craftsman.models import WorkOrderEvent

        # Validade confirmada por uma pessoa é curadoria, não fixture. O seed
        # pode atualizar o exemplo ainda pendente, mas nem ``--flush`` pode
        # trocar silenciosamente um prazo assinado por gestor/RT.
        self._recipe_shelf_life_reviews = {}
        for recipe in Recipe.objects.only("ref", "meta"):
            meta = dict(recipe.meta or {})
            days = meta.get("shelf_life_days")
            if not (
                days not in (None, "")
                and str(meta.get("shelf_life_reviewed_days")) == str(days)
                and meta.get("shelf_life_reviewed_by")
                and meta.get("shelf_life_reviewed_at")
            ):
                continue
            self._recipe_shelf_life_reviews[recipe.ref] = {
                key: meta[key]
                for key in (
                    "shelf_life_days",
                    "shelf_life_reviewed_days",
                    "shelf_life_reviewed_by",
                    "shelf_life_reviewed_at",
                    "shelf_life_source",
                )
                if key in meta
            }

        for model in [WorkOrderEvent, WorkOrder, RecipeItem, Recipe]:
            model.objects.all().delete()

        # Customers
        for model in [CustomerAddress, ContactPoint, Customer, PriceTier]:
            model.objects.all().delete()

        # KDS
        from shopman.backstage.models import KDSTicket

        OperationTaskRun.objects.all().delete()
        OperationChecklistRun.objects.all().delete()
        OperationChecklistTemplateTask.objects.all().delete()
        OperationChecklistTemplate.objects.all().delete()
        OperationTaskTemplate.objects.all().delete()
        OperatorAlert.objects.all().delete()
        KDSTicket.objects.all().delete()
        KDSInstance.objects.all().delete()
        POSTab.objects.all().delete()

        # Caixa (cashman): o livro é imutável pelo app (delete levanta), então o
        # flush apaga cru — antes do turno e do terminal, que o protegem por FK.
        from shopman.cashman.models import Entry as CashEntry
        from shopman.cashman.models import Shift as CashmanShift
        from shopman.cashman.models import Terminal as CashTerminal

        hard_delete(CashEntry)
        CashmanShift.objects.all().delete()

        # Terminal é config assinada por gente, como a curadoria de de-paras acima:
        # que ESPÉCIE de estação é o dispositivo (`station`), o que o PDV mostra
        # (`default_fulfillment_type`, `favorite_collection_refs`, `auto_lock_seconds`)
        # e o hardware do balcão. Nada disso é dado de seed — e por isso o flush
        # NÃO apaga o terminal. O turno, que pendurava nele por FK, já saiu acima.
        #
        # ⚠️ Apagar também não é possível num banco que já roda: a credencial do
        # agente de impressão (`PrintAgentCredential`) e o trabalho de impressão
        # (`PrintJob`) apontam para o terminal com PROTECT. Medido em 24/09/2026 num
        # ensaio contra a cópia do alpha: o `delete()` estourava `ProtectedError` com
        # metade do banco já apagada — o flush não é transacional. E a credencial é de
        # um dispositivo de verdade: apagá-la desligaria a impressora do balcão.
        #
        # A fotografia continua: `_restore_terminal_config` devolve a config da loja
        # por cima do que a fase dinâmica do seed replanta no `pdv-main`.
        self._terminal_config = {
            t.ref: {
                "label": t.label,
                "channel_ref": t.channel_ref,
                "location_ref": t.location_ref,
                "is_active": t.is_active,
                "metadata": t.metadata or {},
            }
            for t in CashTerminal.objects.all()
        }

        # Day closing
        DayClosing.objects.all().delete()

        # Shop
        Coupon.objects.all().delete()
        Promotion.objects.all().delete()
        # O catálogo de QC é parte do cenário canônico, não configuração que o
        # ``--flush`` preserva. Os fatos históricos usam refs textuais e as WOs
        # já foram removidas acima; o seed o recria inteiro logo no início.
        QualityDefect.objects.all().delete()
        QualityGrade.objects.all().delete()
        # Regras são configuração de Instância: o ``--flush`` apaga e o descritor
        # versionado materializa novamente o conjunto exato. A M2M ``channels`` já
        # foi removida junto com os canais acima.
        RuleConfig.objects.all().delete()
        Shop.objects.all().delete()

        # Tabelas de auditoria são dado também num seed local; `--flush` deixa limpo
        # de verdade. POR ÚLTIMO, de propósito: o simple_history grava uma linha de
        # tombstone a cada delete, então limpar antes das deleções acima deixaria a
        # history repovoada justamente pelo flush.
        for model in [
            Product.history.model,
            ListingItem.history.model,
            RuleConfig.history.model,
            OmotenashiCopy.history.model
        ]:
            model.objects.all().delete()

        self.stdout.write("  ✅ Dados limpos")

    # ────────────────────────────────────────────────────────────────
    # Catálogo (Offerman)
    # ────────────────────────────────────────────────────────────────

    #: Os atalhos da nota da cozinha e as categorias a que cada um se aplica (sem
    #: categoria, vale para todo pedido). Sugestão do seed: a loja ajusta no Admin.
    KITCHEN_NOTE_TAGS = (
        ("Bem assado", ("rusticos", "macios", "folhados")),
        ("Pouco assado", ("rusticos", "macios", "folhados")),
        ("Sem cebola", ("salgados",)),
        ("Embalar para presente", ()),
        ("Cortar ao meio", ("rusticos", "macios", "salgados")),
    )

    def _seed_kitchen_note_tags(self):
        from shopman.offerman.models import Collection

        from shopman.shop.models import KitchenNoteTag

        for position, (label, collection_refs) in enumerate(self.KITCHEN_NOTE_TAGS):
            tag, _ = KitchenNoteTag.objects.update_or_create(label=label, defaults={"position": position})
            tag.collections.set(Collection.objects.filter(ref__in=collection_refs))
            tag.products.clear()
        self.stdout.write(f"  ✅ {len(self.KITCHEN_NOTE_TAGS)} atalhos da nota da cozinha, com o \"vale para\"")

    def _seed_catalog(self):
        self.stdout.write("  📦 Catálogo...")

        # Catálogo real Nelson Boulangerie
        # As fotos moram no próprio storefront (surfaces/storefront-nuxt/public/
        # img/products/): 41 webp otimizados (1200px quadrado, q80, sem EXIF),
        # servidos pela própria loja — deploy atômico com o app, nenhum serviço
        # externo no caminho da foto. Ver docs/plans/completed/CATALOG-IMAGES-OFF-GITHUB-PLAN.md.
        #
        # Ponteiro de domínio NÃO mora no código, e a foto não mora no host de um
        # site: quebrou em 01/09 (menu.* virou a loja) e em 17/09 (a loja virou
        # www. e menu.* voltou ao cardápio antigo). O host `img.` só serve foto e
        # não muda de papel; o ingress o reescreve para `/img/` do storefront.
        image_base = os.environ.get(
            "SHOPMAN_PRODUCT_IMAGE_BASE",
            "https://img.nelsonboulangerie.com.br/products",
        ).rstrip("/")
        IMG = image_base
        from config.product_photos import hosted_photo_url

        UNSPLASH = "https://images.unsplash.com"

        def unsplash(photo_id: str) -> str:
            return f"{UNSPLASH}/{photo_id}?auto=format&fit=crop&w=900&q=80"

        # (sku, name, desc, price_q, unit, shelf_life, available, image, weight_g, storage_tip)
        # Cardápio 2027 v2.0 (Notion, 25/07/2026) — o copo lidera; variedade nas
        # vagas "do dia"; mercearia com preço provisório.
        products_data = [
            # ── Bebidas · Quentes ──
            ("SP", "Espresso", "Café espresso puro, grão especial torrado artesanal", 800, "un", None, True,
             unsplash("photo-1508088405209-fbd63b6a4f50"), 40, ""),
            ("CAP", "Cappuccino", "Espresso com leite vaporizado e espuma cremosa", 1200, "un", None, True,
             unsplash("photo-1506372023823-741c83b836fe"), 180, ""),
            ("CAPMO", "Mochaccino", "Espresso com chocolate da casa e leite vaporizado", 1200, "un", None, True,
             unsplash("photo-1596078841242-12f73dc697c6"), 200, ""),
            ("CHCAM", "Chá Camille", "Blend da casa, servido em bule", 1400, "un", None, True,
             unsplash("photo-1602603412313-ab713536e288"), 400, ""),
            ("CHROU", "Chá Rouge", "Blend da casa, servido em bule", 1400, "un", None, True,
             unsplash("photo-1563636680-28d36aeb83a4"), 400, ""),
            ("CHSOP", "Chá Sophie", "Blend da casa, servido em bule", 1400, "un", None, True,
             unsplash("photo-1654713803623-3d2b9d39f6b3"), 400, ""),
            ("CHBLU", "Chá Bleu", "Blend da casa, servido em bule", 1400, "un", None, True,
             unsplash("photo-1582786256312-079c49fb6980"), 400, ""),
            # ── Bebidas · Geladas ──
            ("FRAP", "Frappé", "Batido gelado: café, chocolate ou frutas vermelhas", 1800, "un", None, True,
             unsplash("photo-1719953107038-da34352e407e"), 400, ""),
            # Sem gás; a com gás é outro SKU (outro GTIN), criado pelo
            # `apply_grocery_catalog` (AGUA-GAS-PRATA-310).
            ("AGUA-MINERAL-PRATA-310", "Água Mineral Prata 310ml", "Água mineral sem gás", 600, "un", None, True,
             unsplash("photo-1553564552-02656d6a2390"), 310, ""),
            # ── Bebidas · Especialidades na torneira ──
            ("SDLA", "Soda de Laranja", "Soda artesanal de laranja, feita na casa", 1400, "un", None, True,
             unsplash("photo-1598830853058-3474f6a66003"), 300, ""),
            # ── Padaria · Rústicos ──
            ("TRADI", "Baguette de Tradition", "Pão de tradição francesa e fermentação 100% natural (levain)", 1600, "un", 0, True,
             f"{IMG}/bf.webp", 250, "Congele inteira ou em pedaços. Reaqueça direto do freezer a 200°C por 8min"),
            ("CPG", "Pain de Campagne", "Fermentação natural (levain), trigo 50% integral e centeio orgânico. Fatiado na hora", 2200, "un", 0, True,
             f"{IMG}/cgo.webp", 300, "Guarde em saco de pano. Dura até 4 dias em temperatura ambiente"),
            ("CPX", "Campagne Passas & Castanhas", "Levain, trigo 50% integral e centeio orgânico, passas, castanhas de caju e do Pará", 3300, "un", 0, True,
             f"{IMG}/cpx.webp", 500, "Guarde em saco de pano. Dura até 5 dias em temperatura ambiente"),
            ("CI", "Ciabatta", "Pão aerado, clássico italiano com azeite extra virgem e fermentação 100% natural (levain)", 1800, "un", 0, True,
             f"{IMG}/ci.webp", 180, "Congele no mesmo dia. Reaqueça a 200°C por 8min"),
            ("BGG", "Baguete Gergelim", "Baguete com fermentação 100% natural (levain), toque de azeite e gergelim", 1800, "un", 0, True,
             f"{IMG}/be.webp", 260, "Congele no mesmo dia. Reaqueça a 200°C por 8min"),
            # Fora do menu impresso, à venda na vitrine (coleção Rústicos, dono 17/08).
            ("FENDU", "Fendu", "Pãozinho de tradição francesa e fermentação 100% natural (levain)", 600, "un", 0, True,
             f"{IMG}/fe.webp", 100, "Melhor consumido no dia. Congele por até 30 dias"),
            ("TABAT", "Tabatière", "Pãozinho de tradição francesa e fermentação 100% natural (levain)", 600, "un", 0, True,
             f"{IMG}/tb.webp", 100, "Melhor consumido no dia. Congele por até 30 dias"),
            # Saiu de venda (dono, 21/11/2026: "Mini baguette não vai ter... vai ser
            # a baguete lanche no lugar"). O produto fica, guarda a história.
            ("MIB", "Mini Baguete", "Mini baguete com fermentação 100% natural (levain) e toque de azeite", 900, "un", 0, False,
             f"{IMG}/bap.webp", 120, "Congele no mesmo dia. Reaqueça a 200°C por 5min"),
            ("TRABB", "Pão de Hambúrguer", "Pão de tradição francesa e fermentação 100% natural (levain)", 600, "un", 0, True,
             f"{IMG}/ph.webp", 100, "Melhor consumido no dia. Congele por até 30 dias"),
            # ── Padaria · Finos ──
            ("CRO", "Croissant", "Clássico em pura manteiga. Simples e delicioso. Ótimo com geleias!", 1300, "un", 0, True,
             f"{IMG}/ct.webp", 70, "Reaqueça no forno a 180°C por 5min para recuperar a crocância"),
            ("PCHOC", "Pain au Chocolat", "Croissant recheado com chocolate!", 1500, "un", 0, True,
             f"{IMG}/pc.webp", 90, "Reaqueça no forno a 180°C por 5min. Evite micro-ondas"),
            ("FORMA", "Shokupan", "Pão de forma japonês super macio, fatias grossas interfolhadas", 2800, "un", 1, True,
             f"{IMG}/fa.webp", 350, "Mantenha em saco plástico fechado. Congela bem por até 30 dias"),
            ("KUP", "Kuro Pan", "Pão japonês escuro, macio e levemente adocicado", 2200, "un", 1, True,
             unsplash("photo-1778472438579-91875c22ae79"), 250, "Mantenha em saco plástico fechado. Congela bem por até 30 dias"),
            # O peso fica vazio: os 100 g de antes não batiam com a ficha do dono
            # (21/11/2026: 30 g de massa butter + 22 g de cobertura = 52 g crus).
            # O anunciado (assado) sai da ficha pela perda de forno padrão da casa,
            # que é estimativa e a tela diz que é. Peso assado a conferir (#2998).
            ("MELON", "Melonpan", "Clássico japonês de massa amanteigada, com cobertura crocante e levemente doce", 1200, "un", 0, True,
             f"{IMG}/me.webp", None, "Melhor consumido no dia"),
            ("COE", "Coelhinho de Chocolate", "Pão doce de massa amanteigada, em formato de coelhinho", 1000, "un", 0, True,
             f"{IMG}/anc.webp", 90, "Melhor consumido no dia"),
            ("CO", "Cornet", "Pão amanteigado em formato de cone, recheio do dia", 1200, "un", 0, True,
             f"{IMG}/co.webp", 120, "Melhor consumido no dia. Reaqueça a 180°C por 5min"),
            # ⚠️ O que a fornada produz é a UNIDADE. O pacote é apresentação de
            # venda, e por isso é bundle (abaixo), não produto próprio: assim a
            # receita produz unidade, o estoque conta unidade, e os dois anos de
            # histórico do Yooga — que eram unidade, a R$ 7 e R$ 8 — comparam
            # com o presente sem fator de conversão. Fora do menu impresso.
            # Peso vazio nos dois (24/12/2026): o digitado passava dos 60 g de massa da
            # ficha do dono. O anunciado sai dela, e o do pacote, da soma das peças.
            ("BRBB", "Brioche Burger Bun", "Super leve, riquíssimo em ovos e manteiga", 800, "un", 1, True,
             f"{IMG}/bbb.webp", None, "Congele no mesmo dia. Reaqueça a 180°C por 5min"),
            ("HOL", "Pão para Hot Dog", "Pão amanteigado, bom para cachorro quente", 700, "un", 1, True,
             f"{IMG}/pho.webp", None, "Congele no mesmo dia por até 30 dias"),
            # ── Padaria · Salgados ──
            ("CQMO", "Croque Monsieur", "Clássico sanduíche francês gratinado com presunto e queijo gruyere", 2400, "un", 0, True,
             unsplash("photo-1621188988504-f2a8ff685801"), 250, "Servir quente, imediatamente"),
            ("CQMA", "Croque Madame", "Croque monsieur com ovo pochado por cima", 2800, "un", 0, True,
             unsplash("photo-1621188988280-67c8d6e130a6"), 290, "Servir quente, imediatamente"),
            ("CQCOM", "Croque Complet", "Croque com presunto, queijo, ovo e acompanhamento da casa", 3000, "un", 0, True,
             unsplash("photo-1531664412848-9610afed156c"), 320, "Servir quente, imediatamente"),
            ("QJQT", "Queijo-Quente", "Queijo quente da casa, no shokupan", 2600, "un", 0, True,
             unsplash("photo-1528736235302-52922df5c122"), 250, "Servir quente, imediatamente"),
            ("JB", "Jambon-Beurre", "Baguette, manteiga e presunto: o clássico parisiense", 1800, "un", 0, True,
             unsplash("photo-1753798130695-3c060be80e83"), 250, "Melhor consumido na hora"),
            # ── Padaria · Doces ──
            ("PERDU", "Pain Perdu", "Fatia de brioche banhada no creme e dourada, com caramelo salgado, chantilly e flor de sal", 1800, "un", 0, True,
             unsplash("photo-1484723091739-30a097e8f929"), 180, "Servir quente, imediatamente"),
            ("MELSA", "Melon Iced Sando", "Melonpan de massa amanteigada com uma bola de sorvete de creme", 2200, "un", 0, True,
             unsplash("photo-1746632732485-4cb341e4a4aa"), None, "Conservar refrigerado. Consumir no dia"),
            ("MDLN", "Madeleine", "Bolinho clássico francês, simples e delicioso", 600, "un", 1, True,
             f"{IMG}/md.webp", 25, "Conserve em recipiente fechado por até 3 dias"),
            # Purin e Tea Jelly são produtos novos em desenvolvimento; validade
            # 3 dias é a estimativa segura do dono (26/08). Não são pão: não
            # perdem frescor nem preço com o dia — o lote vive os 3 dias a
            # preço cheio e só sai como perda_vencido no fechamento, como
            # qualquer produto normal. (O mecanismo já é este: o destino do
            # lote é decidido pela validade; desconto de véspera é marcação
            # explícita, nunca automática.)
            # ── Mercearia ──
            # Os placeholders do Cardápio 2027 (MT, BK, CX, QP, GR, THL, LN)
            # saíram por decisão do dono em 24/09: no lugar deles entram a
            # revenda real e as caixas presente, pelo `apply_grocery_catalog`.
            # RTAT, TPND e o Camembert já são o produto real do Yooga (nome e
            # preço); o `apply_grocery_catalog` faz a mesma troca num banco vivo.
            ("TPND", "Tapenade Azeitonas Pretas 100g", "Pasta provençal de azeitonas da casa", 2900, "un", 15, True,
             unsplash("photo-1750874695064-f851719d1858"), 100, "Conservar refrigerado após aberto"),
            ("RTAT", "Ratatouille 90g", "Patê de ratatouille da casa", 1800, "un", 15, True,
             unsplash("photo-1777891257519-84d59a502ca1"), 90, "Conservar refrigerado após aberto"),
            ("QUEIJO-CAMEMBERT-ILEDEFRANCE-125", "Queijo Camembert Ile de France 125g", "Queijo camembert de leite de vaca", 4000, "un", 20, True,
             unsplash("photo-1624806992066-5ffcf7ca186b"), 125, "Conservar refrigerado"),
            # ── Linha Chai Kãnfa (19/08) ──
            # Marca de terceiro que a casa revendia. Entra pela mesma regra das
            # outras restaurações — o que a casa vendia, existe. Volume baixo
            # (2 a 40 vendas cada) não desqualifica: foi a lição da mini baguete
            # de gergelim, que vende pouco no balcão por ser de caixa presente.
            ("SFTCH", "Soft Chai Cítrico", "Chai da casa com cítricos, servido gelado", 2100, "un", None, True,
             unsplash("photo-1517701550927-30cf4ba1dba5"), 300, ""),
            ("CHA-ACONCHEGO-KANFA-L50", "Aconchego Chai Kãnfa · Lata 50g", "Blend Kãnfa em folhas, para levar", 7300, "un", 365, True,
             unsplash("photo-1608214355036-3509d671c880"), 50, "Conservar em local seco e fechado"),
            ("CHA-ACONCHEGO-KANFA-P50", "Aconchego Chai Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 6000, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-INTIMIDADE-KANFA-L50", "Intimidade Kãnfa · Lata 50g", "Blend Kãnfa em folhas, para levar", 8800, "un", 365, True,
             unsplash("photo-1608214355036-3509d671c880"), 50, "Conservar em local seco e fechado"),
            ("CHA-INTIMIDADE-KANFA-P50", "Intimidade Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 7300, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-INTUICAO-KANFA-L70", "Intuição Chai Kãnfa · Lata 70g", "Blend Kãnfa em folhas, para levar", 8800, "un", 365, True,
             unsplash("photo-1608214355036-3509d671c880"), 70, "Conservar em local seco e fechado"),
            ("CHA-INTUICAO-KANFA-P50", "Intuição Chai Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 7300, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-MAMA-KANFA-L70", "Mama Chai Kãnfa · Lata 70g", "Blend Kãnfa em folhas, para levar", 7300, "un", 365, True,
             unsplash("photo-1608214355036-3509d671c880"), 70, "Conservar em local seco e fechado"),
            ("CHA-MAMA-KANFA-P50", "Mama Chai Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 6000, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-NAMASTE-KANFA-L70", "Namastê Chai Kãnfa · Lata 70g", "Blend Kãnfa em folhas, para levar", 7300, "un", 365, True,
             unsplash("photo-1608214355036-3509d671c880"), 70, "Conservar em local seco e fechado"),
            ("CHA-NAMASTE-KANFA-P50", "Namastê Chai Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 6000, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-CHALOSOFIA-KANFA-P50", "Chalosofia Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 6000, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            ("CHA-VITAL-KANFA-P50", "Vital Chai Kãnfa · Pouch 50g", "Blend Kãnfa em folhas, para levar", 6000, "un", 365, True,
             unsplash("photo-1580606768809-ae4c046eb7e9"), 60, "Conservar em local seco e fechado"),
            # ── Voltaram do Yooga (18/08) ──
            # O cardápio 2027 tinha colapsado famílias inteiras em produtos
            # rotativos ("Folhado do dia") e enxugado outras. O dono decidiu que
            # o que a casa fazia existe: variante com recheio ou preparo próprio
            # é produto, e volume baixo não desqualifica — a mini baguete de
            # gergelim vende pouco no balcão porque é de caixa presente.
            #
            # Nome e preço são dado real do Yooga (preço mais praticado nos 12
            # meses até 20/07/2026). Coleção, descrição, validade, peso e
            # conservação são proposta — o padrão da coleção, para revisão.
            # Foto (26/08): primeiro a foto da casa — o conjunto único e
            # otimizado em img/products/, que cobre quase todas as
            # restaurações; irmão direto reaproveita a foto da família
            # (mini folhado → ff.webp, mini hot dog → ho.webp). Onde a casa não
            # tem foto (bebidas, Kãnfa, alguns pães), Unsplash conferido a olho
            # como placeholder. Só o Porquinho fica sem foto — não há registro
            # dele no acervo e foto errada é pior que sem foto — e cai no card
            # de categoria (ícone + SKU) da superfície.
            ("SPMC", "Espresso Macchiato", "Espresso marcado com espuma de leite", 1000, "un", None, True,
             unsplash("photo-1485808191679-5f86510681a2"), 60, ""),
            ("CAFL", "Caffè Latte", "Espresso com leite vaporizado", 1400, "un", None, True,
             unsplash("photo-1473027292808-697370c59ec5"), 250, ""),
            ("CHOQ", "Chocolate Quente", "Chocolate quente cremoso da casa", 1800, "un", None, True,
             unsplash("photo-1497048297103-b34f2fc1df34"), 250, ""),
            ("MOCHA", "Mocha", "Espresso com chocolate e leite vaporizado", 2200, "un", None, True,
             unsplash("photo-1517578239113-b03992dcdd25"), 250, ""),
            ("CHHIB", "Chá Hibisco", "Chá gelado de hibisco", 1800, "un", None, True,
             unsplash("photo-1499638673689-79a0b5115d87"), 300, ""),
            ("CTFV", "Chá Tônica Frutas Vermelhas", "Chá gelado de frutas vermelhas com tônica", 2900, "un", None, True,
             unsplash("photo-1594579629306-07af17998d4a"), 300, ""),
            ("BICH", "Bichon au Citron", "Folhado com creme de limão", 1800, "un", 0, True,
             f"{IMG}/bh.webp", 90, "Conservar refrigerado. Consumir no dia"),
            ("MA", "Maçã", "Massa amanteigada no formato de maçã, com recheio de creme", 1300, "un", 0, True,
             f"{IMG}/ma.webp", 95, "Conservar refrigerado. Consumir no dia"),
            ("CRP", "Croissant Mini", "Croissant menor, a mesma massa folhada", 800, "un", 0, True,
             f"{IMG}/cm.webp", 32, "Reaqueça no forno a 180°C por 5min para recuperar a crocância"),
            ("BRCH", "Brioche Chocolat", "Brioche recheado com chocolate", 1000, "un", 0, True,
             f"{IMG}/bch.webp", 37, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("CN", "Chausson", "Folhado recheado, dobrado em meia-lua", 1800, "un", 0, True,
             f"{IMG}/cn.webp", 72, "Reaqueça no forno a 180°C por 5min para recuperar a crocância"),
            ("BRRSN", "Pain aux Raisins", "Brioche em espiral com creme e passas", 1100, "un", 0, True,
             f"{IMG}/pr.webp", 60, "Reaqueça no forno a 180°C por 5min para recuperar a crocância"),
            ("COC", "Cornet de Chocolate", "Cornet recheado com chocolate", 1100, "un", 0, True,
             f"{IMG}/co.webp", 53, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("CHLH", "Challah", "Pão trançado de massa enriquecida", 1800, "un", 1, True,
             f"{IMG}/ch.webp", 265, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("BRNT", "Brioche Nanterre", "Brioche em forma, massa amanteigada", 2200, "un", 1, True,
             f"{IMG}/bn.webp", 210, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("URS", "Ursinho", "Doce moldado em ursinho, recheio de creme", 1400, "un", 0, True,
             f"{IMG}/an.webp", 95, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            # Não está sendo feito no momento (dono, 18/08). Nasce fora de venda:
            # o produto existe, guarda a história, e volta com uma flag.
            ("PORQ", "Porquinho", "Doce moldado em porquinho, recheio de creme", 1400, "un", 0, False,
             "", 95, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("KUBB", "Kuro Pan Burger", "Kuro Pan em formato de bun para hambúrguer", 800, "un", 1, True,
             unsplash("photo-1587606381527-172f6d902ada"), None, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            ("BRBBP", "Mini Brioche Burger Bun com gergelim", "Bun de brioche menor, com gergelim", 500, "un", 1, True,
             f"{IMG}/bbb.webp", 28, "Mantenha em saco plástico fechado. Congele por até 30 dias"),
            # Vendida no lugar da Mini Baguete (dono, 21/11/2026: "Sim, passa"),
            # ao mesmo preço. O peso fica vazio: o anunciado (assado) sai da ficha
            # de 170 g crus pela perda de forno padrão da casa, que é estimativa e
            # a tela diz que é (`unit_weight_from_recipe`). Peso assado a conferir.
            ("BGL", "Baguete Lanche", "Baguete no tamanho de lanche, com fermentação 100% natural (levain) e toque de azeite", 900, "un", 0, True,
             f"{IMG}/bap.webp", None, "Melhor consumido no dia. Congele por até 30 dias"),
            ("ITA", "Italiano Rústico", "Pão italiano de casca grossa", 2200, "un", 0, True,
             f"{IMG}/bax.webp", 420, "Melhor consumido no dia. Congele por até 30 dias"),
            ("CPBG", "Baguette Campagne", "Baguete de massa campagne", 1700, "un", 0, True,
             f"{IMG}/cf.webp", 265, "Melhor consumido no dia. Congele por até 30 dias"),
            ("BAT", "Bâtard", "Pão rústico curto, casca crocante", 1300, "un", 0, True,
             f"{IMG}/ba.webp", 280, "Melhor consumido no dia. Congele por até 30 dias"),
            ("CPR", "Pain de Campagne Redondo", "Campagne em formato redondo", 1800, "un", 0, True,
             f"{IMG}/cgr.webp", 300, "Melhor consumido no dia. Congele por até 30 dias"),
            # Vienna é CAFÉ GELADO (dono, 26/08) — a curadoria histórica já o
            # marcava "bebida-preparada" (categoria "Cafés" no Yooga); a
            # restauração é que o tinha lido como pão.
            ("VIEN", "Vienna", "Café gelado da casa", 1700, "un", None, True,
             unsplash("photo-1517701604599-bb29b565090c"), 300, ""),
            ("PIT", "Pita", "Pão pita, unidade", 400, "un", 1, True,
             unsplash("photo-1521791697570-e1f13d0b81d0"), 25, "Melhor consumido no dia. Congele por até 30 dias"),
            ("BGGP", "Baguete Gergelim Pequena", "Baguete de gergelim menor, das caixas presente", 900, "un", 0, True,
             f"{IMG}/be.webp", 150, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOA", "Focaccia Alecrim", "Focaccia com alecrim e azeite", 3100, "un", 0, True,
             f"{IMG}/foa.webp", 365, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOB", "Focaccia Cebola, Bacon e Tomilho", "Focaccia com cebola, bacon e tomilho", 4000, "un", 0, True,
             f"{IMG}/cbt.webp", 640, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOC", "Focaccia Cebola Roxa", "Focaccia com cebola roxa", 4000, "un", 0, True,
             f"{IMG}/foc.webp", 390, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOAP", "Mini Focaccia Alecrim", "Focaccia menor, com alecrim", 1300, "un", 0, True,
             f"{IMG}/mif.webp", 105, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOBP", "Mini Focaccia Cebola, Bacon e Tomilho", "Focaccia menor, com cebola, bacon e tomilho", 1800, "un", 0, True,
             f"{IMG}/micbt.webp", 180, "Melhor consumido no dia. Congele por até 30 dias"),
            ("FOCP", "Mini Focaccia Cebola Roxa", "Focaccia menor, com cebola roxa", 1800, "un", 0, True,
             f"{IMG}/mifoc.webp", 110, "Melhor consumido no dia. Congele por até 30 dias"),
            ("CRPQ", "Croissant Presunto e Queijo", "Croissant recheado com presunto e queijo", 1500, "un", 0, True,
             f"{IMG}/cpq.webp", 80, "Servir quente, imediatamente"),
            ("FFGO", "Folhado de Frango", "Folhado recheado com frango", 2000, "un", 0, True,
             f"{IMG}/ff.webp", 115, "Servir quente, imediatamente"),
            ("FFGOP", "Mini Folhado de Frango", "Folhado de frango menor", 900, "un", 0, True,
             f"{IMG}/ff.webp", 70, "Servir quente, imediatamente"),
            ("HOD", "Hot Dog Vienna", "Cachorro-quente no pão vienense", 1500, "un", 0, True,
             f"{IMG}/ho.webp", 100, "Servir quente, imediatamente"),
            ("HODP", "Mini Hot Dog Vienna", "Cachorro-quente menor", 700, "un", 0, True,
             f"{IMG}/ho.webp", 55, "Servir quente, imediatamente"),
            ("DELI", "Deli Milho & Bacon", "Pão recheado com milho e bacon", 1900, "un", 0, True,
             f"{IMG}/dl.webp", 90, "Servir quente, imediatamente"),
            ("JO", "Caranguejo", "Salgado moldado em caranguejo", 1800, "un", 0, True,
             f"{IMG}/jo.webp", 35, "Servir quente, imediatamente")
        ]

        # Keywords by product (for find_alternatives and search)
        keywords_map = {
            "TRADI": ["pao", "frances", "levain", "artesanal", "crocante"],
            "BGG": ["pao", "frances", "levain", "gergelim", "azeite"],
            "CPG": ["pao", "campagne", "levain", "integral", "centeio"],
            "CPX": ["pao", "campagne", "levain", "passas", "castanhas", "especial"],
            "CI": ["pao", "italiano", "levain", "azeite", "aerado"],
            "CRO": ["croissant", "folhado", "manteiga", "frances"],
            "CN": ["chausson", "folhado", "maca", "frances"],
            "BICH": ["bichon", "limao", "folhado", "doce"],
            "BRRSN": ["pain", "raisins", "passas", "brioche"],
            "DELI": ["deli", "milho", "bacon", "salgado"],
            "HOD": ["hotdog", "cachorro-quente", "vienna", "salgado"],
            "FOA": ["focaccia", "alecrim", "italiano", "azeite"],
            "CHHIB": ["cha", "hibisco", "gelado", "bebida"],
            "CTFV": ["cha", "tonica", "frutas-vermelhas", "gelado"],
            "PCHOC": ["croissant", "folhado", "chocolate", "frances"],
            "MELON": ["pao-doce", "japones", "crocante", "amanteigado"],
            "CO": ["pao-doce", "creme", "recheado", "amanteigado"],
            "MDLN": ["bolinho", "frances", "classico", "doce"],
            "CQMO": ["lanche", "sanduiche", "frances", "presunto", "queijo", "gratinado"],
            "CQMA": ["lanche", "sanduiche", "frances", "ovo", "queijo", "gratinado"],
            "SP": ["cafe", "espresso", "bebida", "quente"],
            "CAP": ["cafe", "cappuccino", "leite", "bebida", "quente"],
            "FENDU": ["pao", "frances", "levain", "individual", "artesanal"],
            "TABAT": ["pao", "frances", "levain", "individual", "artesanal"],
            "MIB": ["pao", "frances", "levain", "mini", "individual"],
            "BGL": ["pao", "baguete", "levain", "lanche", "individual"],
            "TRABB": ["pao", "hamburger", "levain", "individual"],
            "BRBB": ["brioche", "hamburger", "manteiga", "ovos"],
            "HOL": ["pao", "hotdog", "manteiga", "salgado"],
            "CAPMO": ["cafe", "mocha", "chocolate", "leite", "bebida", "quente"],
            "CHCAM": ["cha", "blend", "bule", "bebida", "quente"],
            "CHROU": ["cha", "blend", "bule", "bebida", "quente"],
            "CHSOP": ["cha", "blend", "bule", "bebida", "quente"],
            "CHBLU": ["cha", "blend", "bule", "bebida", "quente"],
            "FRAP": ["cafe", "frappe", "gelado", "batido", "bebida", "frio"],
            "VIEN": ["cafe", "vienna", "gelado", "bebida", "frio"],
            "AGUA-MINERAL-PRATA-310": ["agua", "mineral", "bebida", "frio"],
            "SDLA": ["soda", "laranja", "torneira", "artesanal", "bebida", "frio"],
            "FORMA": ["pao", "forma", "japones", "macio", "fatiado", "shokupan", "artesanal"],
            "KUP": ["pao", "japones", "escuro", "macio", "kuropan"],
            "COE": ["pao-doce", "bichinho", "criancas", "do-dia"],
            "CQCOM": ["lanche", "sanduiche", "frances", "ovo", "queijo", "gratinado"],
            "QJQT": ["lanche", "sanduiche", "queijo", "shokupan", "quente"],
            "JB": ["lanche", "sanduiche", "frances", "presunto", "manteiga"],
            "PERDU": ["doce", "rabanada", "chapa", "frances"],
            "MELSA": ["doce", "frutas", "chantilly", "japones", "gelado"],
            "TPND": ["mercearia", "despensa", "tapenade", "azeitona", "pote"],
            "RTAT": ["mercearia", "despensa", "pate", "ratatouille", "pote"],
            "QUEIJO-CAMEMBERT-ILEDEFRANCE-125": ["mercearia", "despensa", "queijo", "camembert", "frances"],
        }


        # PDP metadata for remote purchase confidence. These are display-ready,
        # approximate values; ingredients/nutrition are materialized separately.
        PDP_METADATA = {
            "TRADI": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "2 pessoas",
                "approx_dimensions": "aprox. 55 x 6 x 5 cm",
            },
            "BGG": {
                "allergens": ["glúten", "gergelim"],
                "dietary_info": ["100% vegetal"],
                "serves": "2 pessoas",
                "approx_dimensions": "aprox. 55 x 6 x 5 cm",
            },
            "MIB": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 26 x 5 x 4 cm",
            },
            # A peça da foto que a MIB mostrava é esta (bap.webp, massa ciabatta):
            # herda a porção e a medida dela.
            "BGL": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 26 x 5 x 4 cm",
            },
            "FENDU": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 8 x 5 cm",
            },
            "TABAT": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 8 x 5 cm",
            },
            "CPG": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "2 a 3 pessoas",
                "approx_dimensions": "aprox. 15 cm de diâmetro x 10 cm de altura",
            },
            "CPX": {
                "allergens": ["glúten", "castanha-de-caju", "castanha-do-brasil"],
                "dietary_info": ["100% vegetal"],
                "serves": "4 a 6 pessoas",
                "approx_dimensions": "aprox. 15 x 15 x 10 cm",
            },
            "CI": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 a 2 pessoas",
                "approx_dimensions": "aprox. 20 x 10 x 4 cm",
            },
            "TRABB": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 10 cm de diâmetro",
            },
            "BRBB": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 unidade",
                "approx_dimensions": "aprox. 10 cm de diâmetro",
            },
            "HOL": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 unidade",
                "approx_dimensions": "aprox. 16 x 5 x 4 cm",
            },
            "CRO": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 8 x 5 cm",
            },
            "PCHOC": {
                "allergens": ["glúten", "leite", "ovos", "soja"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 11 x 7 x 4 cm",
            },
            "CO": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 13 x 6 x 6 cm",
            },
            "MELON": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 10 cm de diâmetro",
            },
            "MDLN": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 unidade",
                "approx_dimensions": "aprox. 8 x 5 x 3 cm",
            },
            "CQMO": {
                "allergens": ["glúten", "leite", "mostarda", "pimenta-do-reino", "sulfitos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 16 x 12 x 5 cm",
            },
            "CQMA": {
                "allergens": ["glúten", "leite", "ovos", "sulfitos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 16 x 12 x 7 cm",
            },
            "SP": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 xícara de 40 ml",
                "approx_dimensions": "xícara 40 ml",
            },
            "CAP": {
                "allergens": ["leite"],
                "dietary_info": [],
                "serves": "1 xícara de 180 ml",
                "approx_dimensions": "xícara 180 ml",
            },
            "CAPMO": {
                "allergens": ["leite", "soja"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "xícara 180 ml",
            },
            "CHCAM": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 bule (2 xícaras)",
                "approx_dimensions": "bule 400 ml",
            },
            "CHROU": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 bule (2 xícaras)",
                "approx_dimensions": "bule 400 ml",
            },
            "CHSOP": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 bule (2 xícaras)",
                "approx_dimensions": "bule 400 ml",
            },
            "CHBLU": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 bule (2 xícaras)",
                "approx_dimensions": "bule 400 ml",
            },
            "CHHIB": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "copo 300 ml",
            },
            "CTFV": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "copo 300 ml",
            },
            "FRAP": {
                "allergens": ["leite", "soja"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "copo 300 ml",
            },
            "AGUA-MINERAL-PRATA-310": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "garrafa 310 ml",
            },
            "SDLA": {
                "allergens": [],
                "dietary_info": ["100% vegetal"],
                "serves": "1 pessoa",
                "approx_dimensions": "copo 300 ml",
            },
            "FOA": {
                "allergens": ["glúten"],
                "dietary_info": ["100% vegetal"],
                "serves": "4 a 6 pessoas",
                "approx_dimensions": "aprox. 24 x 18 x 4 cm",
            },
            "FORMA": {
                "allergens": ["glúten", "leite"],
                "dietary_info": [],
                "serves": "6 fatias grossas",
                "approx_dimensions": "aprox. 18 x 10 x 10 cm",
            },
            "KUP": {
                "allergens": ["glúten", "leite", "soja"],
                "dietary_info": [],
                "serves": "2 a 3 pessoas",
                "approx_dimensions": "aprox. 18 x 10 x 8 cm",
            },
            "CN": {
                "allergens": ["glúten", "leite"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 10 cm",
            },
            "MA": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": ["vegetariano"],
            },
            "BICH": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 10 cm",
            },
            "BRRSN": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 10 cm",
            },
            "COE": {
                "allergens": ["glúten", "leite", "ovos", "soja"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 10 x 8 cm",
            },
            "CQCOM": {
                "allergens": ["glúten", "leite", "mostarda", "ovos", "pimenta-do-reino", "sulfitos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 14 x 12 cm",
            },
            "QJQT": {
                "allergens": ["glúten", "leite", "sulfitos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 14 x 12 cm",
            },
            "JB": {
                "allergens": ["glúten", "leite"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 26 x 6 cm",
            },
            "DELI": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 16 x 6 cm",
            },
            "HOD": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 16 x 6 cm",
            },
            "PERDU": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "2 fatias",
            },
            "MELSA": {
                "allergens": ["glúten", "leite", "ovos"],
                "dietary_info": [],
                "serves": "1 pessoa",
                "approx_dimensions": "aprox. 12 x 10 cm",
            },
            # O alérgeno vem do `apply_grocery`, como não revisado: o rótulo não foi lido.
            "TPND": {
                "dietary_info": ["100% vegetal"],
                "serves": "pote 100 g",
                "approx_dimensions": "pote de vidro",
            },
            # Leva nata (dono, 24/09/2026: docs/plans/WP-FICHAS-REAIS-DA-CASA.md).
            "RTAT": {
                "allergens": ["leite"],
                "dietary_info": [],
                "serves": "pote 90 g",
                "approx_dimensions": "pote de vidro",
            },
            "QUEIJO-CAMEMBERT-ILEDEFRANCE-125": {
                "allergens": ["leite"],
                "dietary_info": [],
                "serves": "peça de 125 g",
                "approx_dimensions": "caixa redonda",
            },
        }


        # NCM por produto (validar com o contador — ver docs/plans/FISCALMAN-PLAN.md).
        # CFOP/CSOSN/origem/PIS/COFINS NÃO vivem aqui: são resolvidos na emissão
        # pelo perfil fiscal (Fiscalman), a partir de `profile`. Todo o catálogo
        # atual é não-ST (perfil standard → CFOP 5102/CSOSN 102; o CEST é do produto).
        fiscal_ncm_by_sku = {
            # Pães, folhados, doces e salgados de panificação (default): 1905.90.90,
            # "outros pães" — baguete, ciabatta, campagne e focaccia inclusive,
            # como a casa sempre faturou (ver `apply_fiscal_ncm.BREAD_NCM`).
            "default": "19059090",
            # Só o pão de forma de verdade fica em 1905.90.10.
            "FORMA": "19059010",
            # Sanduíche com embutido predominante é Cap. 16 (ver
            # `apply_fiscal_ncm.NCM_CORRECTIONS`); croques, queijo-quente e
            # pain perdu seguem 1905.90.90.
            "HOD": "16010000",
            "HODP": "16010000",
            "JB": "16024100",
            # ── Bebidas PREPARADAS na loja (revisão de 23/09/2026) ───────────
            # O capítulo 22 é o das bebidas PRONTAS; o 21.01 e o 21.06 são das
            # preparações que servem para FAZER bebida (pó solúvel, extrato,
            # concentrado). O que a casa entrega no balcão é a bebida pronta.
            #
            # O que estava aqui descrevia outra coisa: `21011110` é café
            # SOLÚVEL, `21011200` é preparação à base de extrato de café,
            # `09024000` é folha de chá a granel acima de 3 kg — e cinco delas
            # nem estavam na lista, caindo no default `19059090`, que é PRODUTO
            # DE PADARIA. Ver docs/reference/ncm-bebidas-preparadas.md.
            #
            # ⚠️ CEST fica vazio de propósito: os do 2202.99.00 descrevem o
            # industrializado pronto para beber, que circula com ST. O que a
            # casa prepara não é esse produto.
            **dict.fromkeys(
                ("SP", "CAP", "CAPMO", "FRAP", "VIEN", "SPMC", "CAFL", "MOCHA",
                 # O `CE` sai do catálogo por decisão dele, mas enquanto existe
                 # é bebida preparada como as outras.
                 "CHOQ", "CHBLU", "CHCAM", "CHROU", "CHSOP", "SFTCH", "CHHIB", "CTFV"),
                "22029900",
            ),
            # A soda da casa: água com gás e xarope (ver `apply_fiscal_ncm.NCM_REVISADO`).
            "SDLA": "22021000",
            "AGUA-MINERAL-PRATA-310": "22011000",
            # Mercearia (revenda/produção própria — validar com o contador).
            "TPND": "20057000",
            "RTAT": "20059900",
            "QUEIJO-CAMEMBERT-ILEDEFRANCE-125": "04069030",
            # ── Linha Chai Kãnfa (19/08) ──
            # ⚠️ Sem isto os 12 cairiam no default de PANIFICAÇÃO (1905.90.90),
            # que é o NCM errado para chá.
            #
            # O chá da Kãnfa é DUAS coisas, e o cadastro já as separa:
            #
            # 1. **A folha seca, que se revende** — estes 12, lata e pouch, com
            #    cadastro de compra do mesmo SKU (o Compras recebe a nota por
            #    ele — ver `apply_product_brands`). NCM 0902.10.00, o da NF-e
            #    da Kãnfa.
            # 2. **A bebida preparada na hora**, que usa o blend como INSUMO:
            #    `CHBLU`, `CHCAM`, `CHROU`, `CHSOP`, `SFTCH`, `CHHIB`, `CTFV`,
            #    cada um com ficha apontando para `CHA-BLEU`, `CHA-CHAI`… NCM
            #    2202.99.00, que é bebida pronta.
            #
            # O perfil deles é `standard` (sem ST, 102/5102) com o CEST
            # 17.097.00: quem o grava é o `apply_grocery_catalog`, que o
            # seed chama logo depois do catálogo — a mesma tabela do banco
            # vivo. Chá em folhas está fora da ST do PR; o CEST vai no
            # documento pelo Conv. ICMS 142/2018. Ser comprado pronto é outro
            # eixo: é o cadastro de compra (`buyman.Material`) do mesmo SKU.
            **dict.fromkeys(
                ("CHA-INTUICAO-KANFA-P50", "CHA-INTUICAO-KANFA-L70", "CHA-ACONCHEGO-KANFA-P50", "CHA-ACONCHEGO-KANFA-L50",
                 "CHA-NAMASTE-KANFA-P50", "CHA-NAMASTE-KANFA-L70", "CHA-INTIMIDADE-KANFA-P50", "CHA-INTIMIDADE-KANFA-L50",
                 "CHA-VITAL-KANFA-P50", "CHA-CHALOSOFIA-KANFA-P50", "CHA-MAMA-KANFA-P50", "CHA-MAMA-KANFA-L70"),
                "09021000",
            ),
        }

        def fiscal_metadata_for_sku(sku: str) -> dict:
            ncm = fiscal_ncm_by_sku.get(sku, fiscal_ncm_by_sku["default"])
            # O CEST da casa sai do NCM (a mesma tabela do `apply_fiscal_ncm`);
            # a revenda ganha o dela no `apply_grocery_catalog`.
            cest = house_cest_for(ncm, sku)
            return {"profile": "standard", "ncm": ncm, "unit": "UN", **({"cest": cest} if cest else {})}

        # Galeria da PDP: fotos adicionais da casa em metadata["gallery"] (lidas
        # por storefront/presentation/product_detail._gallery). A foto principal
        # continua sendo image_url — promover uma foto = copiar a URL para lá.
        # São os retratos alternativos do acervo (sufixo 2), na mesma receita webp.
        gallery_by_sku = {
            "FOB": [f"{IMG}/cbt2.webp"],
            "CPBG": [f"{IMG}/cf2.webp"],
            "CPG": [f"{IMG}/cgo2.webp"],
            "CPR": [f"{IMG}/cgr2.webp"],
            "CN": [f"{IMG}/cn2.webp"],
            "CRO": [f"{IMG}/ct2.webp"],
            "FORMA": [f"{IMG}/fa2.webp"],
            "MA": [f"{IMG}/ma2.webp"],
            "TRABB": [f"{IMG}/ph2.webp"],
            "HOL": [f"{IMG}/pho2.webp"],
        }

        products = {}
        for sku, name, desc, price_q, unit, shelf_life, sellable, image, weight_g, storage in products_data:
            p, _ = Product.objects.update_or_create(
                sku=sku,
                defaults={
                    "name": name,
                    "short_description": desc,
                    "base_price_q": price_q,
                    "unit": unit,
                    "shelf_life_days": shelf_life,
                    "is_published": sku not in SEM_FICHA,
                    "is_sellable": sellable,
                    "availability_policy": AvailabilityPolicy.PLANNED_OK,
                    # A tabela de fotos no host dedicado vence o placeholder de fora
                    # (config/product_photos.py; o banco vivo vai pelo
                    # `relocate_product_images`).
                    "image_url": hosted_photo_url(sku, IMG) or image,
                    "unit_weight_g": weight_g,
                    "storage_tip": storage,
                },
            )
            if sku in keywords_map:
                p.keywords.add(*keywords_map[sku])
            metadata = p.metadata if isinstance(p.metadata, dict) else {}
            existing_fiscal = metadata.get("fiscal") if isinstance(metadata.get("fiscal"), dict) else {}
            rotulo = dict(PDP_METADATA.get(sku, {}))
            # `approx_dimensions` segue chave solta do metadata; alérgenos, dieta
            # e porções são ATRIBUTOS do registro e entram pelo service, que
            # valida contra as opções cadastradas.
            atributos = {
                ref: rotulo.pop(legacy, None)
                for ref, legacy in (
                    ("alergenos", "allergens"), ("dieta", "dietary_info"), ("porcoes", "serves")
                )
            }
            p.metadata = {
                **metadata,
                **rotulo,
                **({"gallery": gallery_by_sku[sku]} if sku in gallery_by_sku else {}),
                "fiscal": {
                    **fiscal_metadata_for_sku(sku),
                    **existing_fiscal,
                },
            }
            for ref, valor in atributos.items():
                # `is not None` e não `if valor`: lista VAZIA é declaração —
                # "conferi e não tem alérgeno" — e é diferente de não declarar.
                # O guarda de rotulagem abaixo distingue as duas.
                if valor is not None:
                    attributes.set(p, ref, valor, source="manual", save=False)
            p.save(update_fields=["metadata"])
            products[sku] = p

        # O Combo Petit Déjeuner saiu do catálogo em 22/09/2026, por decisão
        # do dono ("era ideia, não virou produto"), junto com o Café Coado, o
        # Coffee Float, o Purin, o Tea Jelly, o Pain Grillé, a Tábua e a geleia
        # mini. Apagados do alpha em 23/09 pelo `apply_catalog_decisions`.

        # ── DUAS listas, porque são DUAS perguntas ──────────────────────────
        #
        # Elas quase coincidem, e a quase-coincidência é a armadilha: enquanto
        # havia uma lista só, quem lesse o código concluiria que política de
        # estoque e promessa ao cliente são a mesma coisa. Não são, e o item que
        # prova isso está logo abaixo.

        # 1) Conferência de ESTOQUE: a venda não é recusada por saldo. Se a
        #    vitrine acabar, a casa resolve (monta na hora, ou pega outra
        #    garrafa na geladeira).
        sells_without_stock_skus = [
            "SP", "CAP", "CAPMO",
            "CHCAM", "CHROU", "CHSOP", "CHBLU",
            "FRAP", "VIEN", "CHHIB", "CTFV",
            "SDLA", "AGUA-MINERAL-PRATA-310",
            "CQMO", "CQMA", "CQCOM",
            "QJQT", "JB",             "PERDU",
            # Montado na hora como o Jambon-Beurre (dono, 21/11/2026, #2925).
            "MELSA"]

        # 2) PROMESSA da casa ao cliente: finalizado no momento de servir
        #    (extraído, montado, gratinado). É sobre o ACABAMENTO, então vale
        #    mesmo quando o item sai da vitrine — e é este campo, e só ele, que
        #    acende o selo "Preparado na hora" na sacola.
        #
        #    ⚠️ ``AG`` (Água) está na lista de cima e NÃO está nesta. Água
        #    mineral tem estoque físico (48 un. no mapa de vitrine) e é
        #    ``demand_ok`` só porque sempre há outra garrafa na geladeira —
        #    ninguém prepara uma água na hora. Enquanto a lista era uma só, ela
        #    saía da sacola anunciada como preparada na hora: a mesma confusão
        #    entre política e promessa, agora na camada do dado.
        made_to_order_skus = [
            "SP", "CAP", "CAPMO",
            "CHCAM", "CHROU", "CHSOP", "CHBLU",
            "FRAP", "VIEN", "CHHIB", "CTFV",
            "SDLA",
            "CQMO", "CQMA", "CQCOM",
            "QJQT", "JB",             "PERDU",
            "MELSA"]

        for sku in sells_without_stock_skus:
            product = products.get(sku)
            if product:
                product.availability_policy = AvailabilityPolicy.DEMAND_OK
                product.save(update_fields=["availability_policy"])

        for sku in made_to_order_skus:
            product = products.get(sku)
            if product:
                product.metadata = {
                    **(product.metadata if isinstance(product.metadata, dict) else {}),
                    "made_to_order": True,
                }
                product.save(update_fields=["metadata"])

        # Cartão de escolha (D34 opção 1, dono 02/10/2026): os chás da casa viram
        # UM cartão na loja e no PDV, que abre a escolha entre os cinco. Cada
        # escolha continua sendo o SKU de sempre (preço, estoque, ficha, nota).
        # O grupo é dado (``metadata["choice_group"]``, campo "Cartão de escolha"
        # no Admin), não código: este é só o valor da casa.
        choice_groups = {
            "Chás da casa": ["CHCAM", "CHROU", "CHSOP", "CHBLU", "CHHIB"],
        }
        for group_name, group_skus in choice_groups.items():
            for sku in group_skus:
                product = products.get(sku)
                if product:
                    product.metadata = {
                        **(product.metadata if isinstance(product.metadata, dict) else {}),
                        "choice_group": group_name,
                        # O que se escolhe no cartão (aba Escolhas do Admin).
                        "choice_group_label": "Sabor",
                    }
                    product.save(update_fields=["metadata"])

        # Escolhas no produto (Fase 1, dono 02/10/2026): sabor obrigatório no
        # Frappé e adicionais com preço no Croque Monsieur. Dado, não código
        # (``metadata["option_groups"]``, aba Escolhas do Admin; formato em
        # ``shopman/shop/product_options.py``). Cada opção declara o insumo que
        # gasta (``consumes``, na unidade-base do insumo), congelado na linha;
        # a venda baixa esse insumo (ADR-040). Frutas vermelhas fica sem
        # insumo declarado: o cadastro de compra não tem polpa/fruta hoje.
        option_groups = {
            "FRAP": [
                {
                    "ref": "sabor", "label": "Sabor", "min": 1, "max": 1,
                    "options": [
                        {"ref": "cafe", "label": "Café", "price_q": 0, "available": True,
                         "consumes": [{"sku": "CAFE-TAMURA-CHOCOMELO", "qty": "18", "unit": "g"}]},
                        {"ref": "chocolate", "label": "Chocolate", "price_q": 0, "available": True,
                         "consumes": [{"sku": "CHOCOLATE-GOTAS-MEIOAMARGO", "qty": "20", "unit": "g"}]},
                        {"ref": "frutas-vermelhas", "label": "Frutas vermelhas", "price_q": 0,
                         "available": True, "consumes": []},
                    ],
                },
            ],
            "CQMO": [
                {
                    "ref": "adicionais", "label": "Adicionais", "min": 0, "max": 2,
                    "options": [
                        # Um ovo frito: 50 g do ovo caipira, como na ficha do Croque Madame.
                        {"ref": "ovo-frito", "label": "Ovo frito", "price_q": 400, "available": True,
                         "consumes": [{"sku": "OVO-CAIPIRA", "qty": "50", "unit": "g"}]},
                        # 50 g de salada na proporção da Salada da casa (2:2:1).
                        {"ref": "salada", "label": "Salada", "price_q": 300, "available": True,
                         "consumes": [
                             {"sku": "ALFACE-AMERICANA", "qty": "20", "unit": "g"},
                             {"sku": "ALFACE-ROXA", "qty": "20", "unit": "g"},
                             {"sku": "RUCULA", "qty": "10", "unit": "g"},
                         ]},
                    ],
                },
            ],
        }
        for sku, groups in option_groups.items():
            product = products.get(sku)
            if product:
                product.metadata = {
                    **(product.metadata if isinstance(product.metadata, dict) else {}),
                    "option_groups": groups,
                }
                product.save(update_fields=["metadata"])

        # Direct-override ingredients + nutrition (products without Recipe).
        # Exercises the "manual override" path of the PDP data schema:
        # ``auto_filled=False`` in nutrition_facts blocks any later derivation.
        def nutrition(
            serving_size_g,
            servings_per_container,
            energy_kcal,
            carbohydrates_g,
            sugars_g,
            proteins_g,
            total_fat_g,
            saturated_fat_g,
            fiber_g,
            sodium_mg,
        ):
            return {
                "serving_size_g": serving_size_g,
                "servings_per_container": servings_per_container,
                "energy_kcal": energy_kcal,
                "carbohydrates_g": carbohydrates_g,
                "sugars_g": sugars_g,
                "proteins_g": proteins_g,
                "total_fat_g": total_fat_g,
                "saturated_fat_g": saturated_fat_g,
                "trans_fat_g": 0.0,
                "fiber_g": fiber_g,
                "sodium_mg": sodium_mg,
                "auto_filled": False,
            }

        DIRECT_OVERRIDES = {
            "BGG": {
                "ingredients_text": (
                    "Farinha de trigo, água, fermento natural, gergelim, azeite extra virgem, sal. "
                    "CONTÉM: glúten e gergelim."
                ),
                "nutrition_facts": nutrition(100, 3, 265.0, 49.0, 1.5, 8.5, 3.8, 0.5, 3.1, 430.0),
            },
            "MIB": {
                "ingredients_text": (
                    "Farinha de trigo, água, fermento natural, azeite extra virgem, sal. "
                    "CONTÉM: glúten."
                ),
                "nutrition_facts": nutrition(100, 1, 245.0, 50.0, 1.4, 8.0, 1.4, 0.2, 2.5, 420.0),
            },
            "FENDU": {
                "ingredients_text": (
                    "Farinha de trigo, água, fermento natural, sal. "
                    "CONTÉM: glúten."
                ),
                "nutrition_facts": nutrition(100, 1, 240.0, 50.0, 1.2, 8.0, 1.0, 0.2, 2.4, 430.0),
            },
            "TABAT": {
                "ingredients_text": (
                    "Farinha de trigo, água, fermento natural, sal. "
                    "CONTÉM: glúten."
                ),
                "nutrition_facts": nutrition(100, 1, 240.0, 50.0, 1.2, 8.0, 1.0, 0.2, 2.4, 430.0),
            },
            "CPG": {
                "ingredients_text": (
                    "Farinha de trigo, farinha de trigo integral, água, fermento natural, farinha de centeio, sal. "
                    "CONTÉM: glúten."
                ),
                # 3 porções de 100 g, não 5: a peça tem 300 g desde o PR #280.
                "nutrition_facts": nutrition(100, 3, 235.0, 46.0, 1.5, 8.3, 1.3, 0.2, 4.0, 390.0),
            },
            "CPX": {
                "ingredients_text": (
                    "Farinha de trigo, farinha de trigo integral, água, fermento natural, uvas-passas, "
                    "castanha de caju, castanha-do-pará, farinha de centeio, sal. "
                    "CONTÉM: glúten, castanha-de-caju e castanha-do-brasil."
                ),
                # 5 porções de 100 g para os 500 g medidos pelo dono.
                "nutrition_facts": nutrition(100, 5, 275.0, 48.0, 10.0, 8.0, 5.5, 0.8, 4.2, 340.0),
            },
            "TRABB": {
                "ingredients_text": (
                    "Farinha de trigo, água, fermento natural, azeite extra virgem, sal. "
                    "CONTÉM: glúten."
                ),
                "nutrition_facts": nutrition(100, 1, 245.0, 50.0, 1.4, 8.0, 1.4, 0.2, 2.5, 420.0),
            },
            "BRBB": {
                "ingredients_text": (
                    "Farinha de trigo, ovos, manteiga, leite, açúcar, fermento biológico, sal. "
                    "CONTÉM: glúten, leite e ovos."
                ),
                # Os valores já eram POR PORÇÃO; só o número de porções muda.
                "nutrition_facts": nutrition(50, 1, 165.0, 23.0, 4.0, 4.5, 6.0, 3.5, 0.8, 180.0),
            },
            "HOL": {
                "ingredients_text": (
                    "Farinha de trigo, ovos, manteiga, leite, açúcar, fermento biológico, sal. "
                    "CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(52, 1, 172.0, 24.1, 3.9, 4.6, 6.2, 3.6, 0.8, 189.0),
            },
            "CO": {
                "ingredients_text": (
                    "Farinha de trigo, leite, ovos, manteiga, açúcar, creme de confeiteiro, fermento biológico, sal. "
                    "CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(100, 1, 315.0, 43.0, 14.0, 7.0, 12.0, 7.0, 1.4, 250.0),
            },
            "MA": {
                "ingredients_text": (
                    "Massa amanteigada no formato de maçã, com recheio de creme. "
                    "CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": {},
            },
            "MELON": {
                "ingredients_text": (
                    "Farinha de trigo, leite, ovos, manteiga, açúcar, fermento biológico, sal. "
                    "CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(100, 1, 335.0, 52.0, 15.0, 8.0, 10.0, 6.0, 1.5, 250.0),
            },
            "CQMO": {
                "ingredients_text": (
                    "Pão de forma artesanal, molho bechamel, presunto, queijo gruyere, manteiga. "
                    "CONTÉM: glúten, leite, mostarda, pimenta-do-reino e sulfitos."
                ),
                "nutrition_facts": nutrition(250, 1, 620.0, 42.0, 8.0, 28.0, 38.0, 22.0, 2.5, 1180.0),
            },
            "CQMA": {
                "ingredients_text": (
                    "Pão de forma artesanal, molho bechamel, presunto, queijo gruyere, manteiga, ovo. "
                    "CONTÉM: glúten, leite, ovos e sulfitos."
                ),
                "nutrition_facts": nutrition(290, 1, 700.0, 43.0, 8.0, 34.0, 45.0, 24.0, 2.5, 1260.0),
            },
            "SP": {
                "ingredients_text": "Café espresso. PODE CONTER GLÚTEN.",
                "nutrition_facts": nutrition(40, 1, 2.0, 0.0, 0.0, 0.1, 0.0, 0.0, 0.0, 0.0),
            },
            "CAP": {
                "ingredients_text": (
                    "Café espresso e leite integral vaporizado. "
                    "CONTÉM: leite. PODE CONTER GLÚTEN."
                ),
                "nutrition_facts": nutrition(180, 1, 105.0, 9.0, 9.0, 6.0, 5.5, 3.4, 0.0, 85.0),
            },
            "CAPMO": {
                "ingredients_text": (
                    "Espresso, leite integral vaporizado e chocolate da casa. CONTÉM: leite e soja."
                ),
                "nutrition_facts": nutrition(200, 1, 180.0, 22.0, 18.0, 7.0, 7.0, 4.5, 0.5, 80.0),
            },
            "CHCAM": {
                "ingredients_text": (
                    "Infusão do blend Camille da casa."
                ),
                "nutrition_facts": nutrition(200, 2, 2.0, 0.4, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0),
            },
            "CHROU": {
                "ingredients_text": (
                    "Infusão do blend Rouge da casa."
                ),
                "nutrition_facts": nutrition(200, 2, 2.0, 0.4, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0),
            },
            "CHSOP": {
                "ingredients_text": (
                    "Infusão do blend Sophie da casa."
                ),
                "nutrition_facts": nutrition(200, 2, 2.0, 0.4, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0),
            },
            "CHBLU": {
                "ingredients_text": (
                    "Infusão do blend Bleu da casa."
                ),
                "nutrition_facts": nutrition(200, 2, 2.0, 0.4, 0.0, 0.0, 0.0, 0.0, 0.0, 2.0),
            },
            "CHHIB": {
                "ingredients_text": (
                    "Infusão gelada do blend do dia, levemente adoçada."
                ),
                "nutrition_facts": nutrition(300, 1, 40.0, 10.0, 9.0, 0.0, 0.0, 0.0, 0.0, 5.0),
            },
            "CTFV": {
                "ingredients_text": (
                    "Infusão gelada do blend do dia, levemente adoçada."
                ),
                "nutrition_facts": nutrition(300, 1, 40.0, 10.0, 9.0, 0.0, 0.0, 0.0, 0.0, 5.0),
            },
            "FRAP": {
                "ingredients_text": (
                    "Café ou chocolate ou frutas vermelhas, leite e gelo batidos. CONTÉM: leite e soja."
                ),
                "nutrition_facts": nutrition(300, 1, 230.0, 30.0, 26.0, 5.0, 10.0, 6.5, 0.3, 70.0),
            },
            "SDLA": {
                "ingredients_text": (
                    "Água gaseificada e xarope artesanal de laranja da casa."
                ),
                "nutrition_facts": nutrition(300, 1, 90.0, 22.0, 20.0, 0.3, 0.0, 0.0, 0.2, 10.0),
            },
            "AGUA-MINERAL-PRATA-310": {
                "ingredients_text": (
                    "Água mineral natural sem gás."
                ),
                "nutrition_facts": nutrition(310, 1, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 6.2),
            },
            "CQCOM": {
                "ingredients_text": (
                    "Pão de fermentação natural, presunto, queijo gruyere, molho bechamel, ovo e acompanhamento. CONTÉM: glúten, leite, ovos, mostarda, pimenta-do-reino e sulfitos."
                ),
                "nutrition_facts": nutrition(320, 1, 620.0, 42.0, 6.0, 32.0, 36.0, 18.0, 2.5, 1250.0),
            },
            "QJQT": {
                "ingredients_text": (
                    "Shokupan da casa, queijos selecionados e manteiga. CONTÉM: glúten, leite e sulfitos."
                ),
                "nutrition_facts": nutrition(250, 1, 520.0, 44.0, 6.0, 22.0, 28.0, 16.0, 2.0, 980.0),
            },
            "JB": {
                "ingredients_text": (
                    "Baguette de tradição, manteiga francesa e presunto. CONTÉM: glúten e leite."
                ),
                "nutrition_facts": nutrition(250, 1, 480.0, 52.0, 3.0, 22.0, 20.0, 11.0, 2.5, 1100.0),
            },
            "DELI": {
                "ingredients_text": (
                    "Pão amanteigado da casa com o recheio do dia (deli de milho e bacon ou salsicha artesanal). CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(180, 1, 380.0, 40.0, 5.0, 14.0, 18.0, 7.0, 1.8, 850.0),
            },
            "HOD": {
                "ingredients_text": (
                    "Pão amanteigado da casa com o recheio do dia (deli de milho e bacon ou salsicha artesanal). CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(180, 1, 380.0, 40.0, 5.0, 14.0, 18.0, 7.0, 1.8, 850.0),
            },
            "PERDU": {
                "ingredients_text": (
                    "Brioche da casa banhado em creme (leite, nata, ovos, açúcar e baunilha), dourado na manteiga, com caramelo salgado, chantilly e flor de sal. CONTÉM: glúten, leite e ovos."
                ),
                "nutrition_facts": nutrition(180, 1, 420.0, 48.0, 22.0, 11.0, 20.0, 11.0, 1.5, 320.0),
            },
            # MELSA saiu daqui em 21/11/2026 (dono: "corrija já"): a tabela manual
            # era a do sanduíche antigo de shokupan. Agora sai da ficha (1 melonpan
            # e 60 g de sorvete de creme), pela derivação.
            "TPND": {
                "ingredients_text": (
                    "Azeitonas pretas, alcaparras, azeite extra virgem e ervas."
                ),
                "nutrition_facts": nutrition(20, 5, 45.0, 1.0, 0.2, 0.4, 4.5, 0.7, 0.6, 180.0),
            },
            "RTAT": {
                "ingredients_text": (
                    "Berinjela, abobrinha, tomate, pimentão, cebola, nata, azeite e ervas. CONTÉM: leite."
                ),
                "nutrition_facts": nutrition(20, 4, 25.0, 2.5, 1.2, 0.5, 1.5, 0.2, 0.8, 95.0),
            },
            "QUEIJO-CAMEMBERT-ILEDEFRANCE-125": {
                "ingredients_text": (
                    "Leite de vaca pasteurizado, fermento lático, coalho e sal. CONTÉM: leite."
                ),
                "nutrition_facts": nutrition(30, 4, 90.0, 0.2, 0.2, 6.0, 7.0, 4.5, 0.0, 240.0),
            },
        }

        for sku, payload in DIRECT_OVERRIDES.items():
            if sku in products:
                p = products[sku]
                p.ingredients_text = payload["ingredients_text"]
                p.nutrition_facts = payload["nutrition_facts"]
                p.save(update_fields=["ingredients_text", "nutrition_facts"])

        # ── Os pacotes de pão, como bundle sobre a unidade ──
        # O cardápio vende pacote; a fornada produz unidade. Bundle é
        # exatamente essa distinção: vender um PHO4 baixa 4 PHO do estoque
        # (`_expand_if_bundle`), a receita continua produzindo PHO, e o
        # histórico do Yooga — dois anos de venda avulsa — segue comparável.
        #
        # O preço confirma que sempre foi assim: PHO valia R$ 7,00 no último
        # trimestre e o pacote de 4 sai a R$ 28,00; BBB valia R$ 8,00 e o de 2
        # sai a R$ 16,00. Empacotaram pelo unitário vezes a contagem.
        for pack_sku, nome, componente, quantidade, preco, ficha in (
            ("HOL4", "Pão para Hot Dog (pc. 4un.)", "HOL", 4, 2800,
             ("4 unidades", "aprox. 16 x 5 x 4 cm cada")),
            ("BRBB2", "Brioche Burger Bun (pc. 2un.)", "BRBB", 2, 1600,
             ("2 unidades", "aprox. 10 cm de diâmetro cada")),
            ("PIT4", "Pita (pc. 4un.)", "PIT", 4, 1600,
             ("4 unidades", "aprox. 12 cm de diâmetro cada")),
        ):
            base = products[componente]
            pack, _ = Product.objects.update_or_create(
                sku=pack_sku,
                defaults={
                    "name": nome,
                    "short_description": base.short_description,
                    "base_price_q": preco,
                    "unit": "un",
                    "shelf_life_days": base.shelf_life_days,
                    # O pacote segue a unidade: PI ainda não tem ficha, então
                    # PI4 nasce despublicado junto (portão de completude).
                    "is_published": base.is_published,
                    "is_sellable": True,
                    # A do pão, não a do combo: pacote não pode estar mais
                    # disponível que a unidade que o compõe.
                    "availability_policy": base.availability_policy,
                    "image_url": base.image_url,
                    "unit_weight_g": (base.unit_weight_g or 0) * quantidade,
                    "storage_tip": base.storage_tip,
                },
            )
            pack.keywords.add(*base.keywords.values_list("name", flat=True))
            serve, dimensoes = ficha
            base_meta = base.metadata if isinstance(base.metadata, dict) else {}
            pack.metadata = {
                **(pack.metadata if isinstance(pack.metadata, dict) else {}),
                **base_meta,
                "serves": serve,
                "approx_dimensions": dimensoes,
            }
            pack.ingredients_text = base.ingredients_text
            # A tabela é por porção; o pacote só muda quantas porções traz.
            # ⚠️ A chave é `servings_per_container` — é ela que o PDP lê e mostra
            # como "Porções por embalagem". Escrever `servings` não dava erro:
            # gravava uma chave que ninguém lê, o pacote ficava com as porções da
            # unidade, e o pacote de 4 pães declarava conter um pão.
            pack.nutrition_facts = {
                **(base.nutrition_facts or {}),
                "servings_per_container": quantidade,
            }
            pack.save(update_fields=["metadata", "ingredients_text", "nutrition_facts"])
            ProductComponent.objects.update_or_create(
                parent=pack, component=base, defaults={"qty": Decimal(quantidade)}
            )
            products[pack_sku] = pack

        # Pães que aguentam o dia seguinte: a VALIDADE diz isso agora
        # (shelf_life_days=1 → o lote vence amanhã e sobrevive ao fechamento
        # de hoje). O antigo flag allows_next_day_sale morreu com o D-1 (C4).
        next_day_skus = ["TRADI", "CI", "FENDU", "TABAT", "TRABB"]
        for sku in next_day_skus:
            p = products[sku]
            p.shelf_life_days = 1
            p.save(update_fields=["shelf_life_days"])

        # Lead time de encomenda (Pablo, 2026-07-24): fermentação natural longa —
        # registrar DEMANDA (encomenda sem fornada planejada) exige antecedência.
        # Ver Product.metadata.lead_time_hours em docs/reference/data-schemas.md.
        lead_time_hours_by_sku = {
            "CPG": 24,
            "CPX": 24,
        }
        for sku, hours in lead_time_hours_by_sku.items():
            p = products[sku]
            p.metadata["lead_time_hours"] = hours
            p.save(update_fields=["metadata"])

        # O Combo Petit Déjeuner saiu em 22/09/2026 e levou junto os componentes
        # dele. Os OUTROS bundles seguem vivos, montados logo acima: `BRBB2`,
        # `HOL4` e `PIT4`. A diferença entre eles e o combo não é de mecanismo —
        # os quatro eram `ProductComponent` —, é de conteúdo: o pacote traz N
        # unidades do MESMO produto, e o combo trazia peças diferentes.

        # Collections — a taxonomia do Cardápio 2027: o copo lidera; `mercearia`
        # e `combos` existem mas ficam fora dos feeds (menu impresso/TVs).
        # `balcao` foi extinta (decisão do dono, 17/08): agrupava por ONDE o
        # produto era vendido, não pelo que ele é, e por isso nunca classificou
        # nada. Os 7 produtos dela foram redistribuídos.
        collection_refs = [
            "bebidas-quentes",
            "bebidas-geladas",
            "rusticos",
            "macios",
            "folhados",
            "salgados",
            "doces",
            "combos",
            "mercearia"
        ]
        # Limpa também as coleções da taxonomia anterior (refs que saíram).
        CollectionItem.objects.filter(
            collection__ref__in=collection_refs + ["finos", "torneira", "folhado-do-dia", "focaccia-do-dia", "salgado-do-dia", "cha-gelado-do-dia", "balcao", "despensa"]
        ).delete()
        Collection.objects.filter(ref__in=["finos", "torneira", "folhado-do-dia", "focaccia-do-dia", "salgado-do-dia", "cha-gelado-do-dia", "balcao", "despensa"]).delete()

        # Cor e ícone padrão da categoria (metadata): a cor vem da paleta NB do
        # brand sheet (hex = leitura do swatch, afinável com o guia oficial); o
        # ícone é nome Lucide, que é o set que as superfícies já carregam via
        # @nuxt/icon. É o que veste o card de produto sem foto (fundo da
        # categoria + ícone genérico + SKU) e qualquer chip de categoria.
        collections_by_ref = {}
        for order, (ref, name, color, icon) in enumerate(
            [
                ("rusticos", "Rústicos", "#B49B7F", "wheat"),                      # NB KRAFT
                ("macios", "Macios", "#C49A3C", "donut"),                          # NB MUSTARD
                ("folhados", "Folhados", "#8B6B2E", "croissant"),                  # NB BRASS
                ("salgados", "Salgados", "#42522A", "sandwich"),                   # NB MOSS
                ("doces", "Doces", "#C48A90", "cake-slice"),                       # NB BOUGAINVILLEA
                ("bebidas-quentes", "Bebidas quentes", "#6B4A2E", "coffee"),       # NB WOOD
                ("bebidas-geladas", "Bebidas geladas", "#93A98D", "cup-soda"),     # NB CELADON
                ("mercearia", "Mercearia", "#7C3A40", "shopping-basket"),          # NB BURGUNDY
                ("combos", "Combos", "#A9743F", "gift"),                           # NB LEATHER
            ],
            start=1,
        ):
            collections_by_ref[ref], _ = Collection.objects.update_or_create(
                ref=ref,
                defaults={
                    "name": name,
                    "is_active": True,
                    "sort_order": order,
                    "metadata": {"color": color, "icon": icon},
                },
            )

        collection_skus = {
            "bebidas-quentes": [
                "SP", "CAP", "CAPMO",
                "CHCAM", "CHROU", "CHSOP", "CHBLU",
                # voltaram do Yooga (18/08)
                "SPMC", "CAFL", "CHOQ", "MOCHA"],
            "bebidas-geladas": ["FRAP", "AGUA-MINERAL-PRATA-310",
                # voltaram do Yooga (18/08)
                "CHHIB", "CTFV", "VIEN", "SDLA",
                # ⚠️ Chai tem duas naturezas, e o mapa as confundia: a BEBIDA é
                # preparo nosso e mora aqui; a FOLHA embalada é revenda e mora
                # na mercearia. "Vendemos os pouches e latinhas com o chá seco
                # para preparar em casa" — dono, 19/08.
                "SFTCH"],
            "rusticos": [
                # Vindos da extinta "balcao" (17/08): três pães de casca e o pão
                # de hambúrguer, que o dono classificou aqui apesar da massa macia.
                "FENDU", "TABAT", "MIB", "TRABB",
                "TRADI", "CPG", "CPX", "CI",
                "BGG",
                # voltaram do Yooga (18/08)
                "BGL", "ITA", "CPBG", "BAT", "CPR", "PIT", "PIT4", "BGGP", "FOA", "FOB", "FOC", "FOAP", "FOBP", "FOCP"],
            "macios": [
                # Vindos da extinta "balcao" (17/08): buns em pacote, massa
                # enriquecida, na mesma família dos pães japoneses daqui.
                "BRBB", "HOL", "HOL4", "BRBB2",
                "FORMA",
                "KUP", "MELON", "COE", "CO",
                # voltaram do Yooga (18/08)
                "BRCH", "COC", "CHLH", "BRNT", "URS", "PORQ", "KUBB", "BRBBP",
                # PR é BRIOCHE nesta casa, não massa folhada — o nome francês engana
                # (decisão do dono, 02/09). Por isso mora aqui e não em Folhados.
                "BRRSN"],
            # FOLHADOS é a família da massa laminada, e a massa manda — não o
            # recheo nem o sabor (dono, 02/09). Por isso o Folhado de Frango sai
            # de Salgados e o Bichon au Citron sai de Doces: os dois são folhado
            # antes de serem salgado ou doce. E o Pain aux Raisins faz o caminho
            # inverso, para Macios: o nome é francês, mas o nosso é de brioche.
            "folhados": ["CRO", "PCHOC", "CRP", "CN", "FFGO", "BICH", "CRPQ"],
            "salgados": [
                "CQMO", "CQMA", "CQCOM",
                "QJQT", "JB",
                # voltaram do Yooga (18/08)
                "FFGOP", "HOD", "HODP", "DELI", "JO",
                # Também folhados (a massa é a categoria principal deles).
                "FFGO", "CRPQ",
                # Focaccia mora em Rústicos (a massa) e também é Salgados
                # (dono, 24/09: "Focaccias são Salgados") — como já estava no
                # alpha.
                "FOA", "FOB", "FOC", "FOAP", "FOBP", "FOCP"],
            "doces": ["PERDU", "MELSA", "MDLN",                 # voltaram do Yooga (18/08)
                "MA",
                # Recheados: doces de sabor, folhados/brioche de massa — e a massa
                # é a categoria principal deles.
                "PCHOC", "CRP", "CN", "BICH", "BRRSN",
                # Os pães doces de Macios (dono, 24/09: "Brioche Chocolat é Doce
                # sim. E tem mais opções que provavelmente deveriam estar em
                # doces"; e depois: "esses são todos doces", Cornet e Melonpan
                # incluídos). Macios continua a casa deles; Doces é a segunda.
                # O Kuro Pan NÃO: fica só em Macios (dono, 24/09).
                "BRCH", "COC", "COE", "URS", "PORQ", "CO", "MELON"],
            # Bundle não é categoria de produto: o combo tem coleção própria
            # para não inflar Rústicos nem Finos com um item que é os dois.
            "mercearia": [
                "TPND", "RTAT", "QUEIJO-CAMEMBERT-ILEDEFRANCE-125",
                # linha Chai Kãnfa (19/08)
                # A FOLHA seca é mercearia: leva-se para preparar em casa.
                "CHA-ACONCHEGO-KANFA-L50", "CHA-ACONCHEGO-KANFA-P50", "CHA-INTIMIDADE-KANFA-L50", "CHA-INTIMIDADE-KANFA-P50",
                "CHA-INTUICAO-KANFA-L70", "CHA-INTUICAO-KANFA-P50", "CHA-MAMA-KANFA-L70", "CHA-MAMA-KANFA-P50", "CHA-NAMASTE-KANFA-L70",
                "CHA-NAMASTE-KANFA-P50", "CHA-CHALOSOFIA-KANFA-P50", "CHA-VITAL-KANFA-P50"],
        }
        # As coleções rotativas "*-do-dia" morreram em 01/09 (decisão do dono):
        # rotativo é história de VITRINE/fornada (disponibilidade em tempo real),
        # não taxonomia. Os itens foram absorvidos pelas categorias estáveis.

        # Um produto pode aparecer em mais de uma lista: o croissant recheado é
        # Folhados e também é Doces. A PRIMEIRA aparição é a principal — é onde
        # ele mora; as outras são as outras. Sem estrutura paralela, sem conceito
        # novo: a ordem das listas já diz tudo (regra do dono, 02/09).
        has_primary: set[str] = set()
        for ref, skus in collection_skus.items():
            for i, sku in enumerate(skus):
                CollectionItem.objects.create(
                    collection=collections_by_ref[ref], product=products[sku],
                    sort_order=i, is_primary=sku not in has_primary,
                )
                has_primary.add(sku)

        # PRONTIDÃO DECLARADA — em que TURNO cada produto entra na encomenda.
        #
        # A encomenda da casa tem três slots (``Shop.defaults["pickup_slots"]``,
        # editáveis no Admin): *a partir das 09h / 12h / 15h*. O que se declara
        # aqui é em qual deles o produto cabe num dia normal — a regra do dono:
        #
        #   09h → folhados, croissants, madeleines, brioches e a ciabatta
        #   12h → o restante dos pães doces/macios (a coleção Finos)
        #   15h → o restante dos rústicos (a coleção Rústicos)
        #
        # Sai das COLEÇÕES em vez de uma lista de SKU escrita à mão porque é a
        # coleção que a casa curou e é ela que vai mudar. Uma lista literal
        # nasceria certa e envelheceria calada no primeiro produto novo.
        #
        # ⚠️ Isto é PISO, não resposta final. A mediana das WorkOrders é mais
        # precisa e tem preferência: ela EMPURRA o produto para um slot mais
        # tarde quando a fornada real vem saindo depois (um croissant declarado
        # 09h que há um mês sai 11h40 é ofertado às 12h). O que ela não faz é
        # puxar para mais cedo que o declarado — quem pagaria por uma mediana
        # enviesada seria o cliente na porta. Ver `shop/services/product_readiness`.
        PRONTOS_AS_09H = [
            # folhados e croissants
            "CRO", "CRP", "PCHOC", "BRRSN", "CN", "CO", "COC", "CRPQ", "BICH",
            # brioches
            "BRBB", "BRBB2", "BRCH", "BRNT", "BRBBP",
            # madeleines
            "MDLN",
            # a ciabatta, que é rústica mas sai cedo
            "CI"
        ]
        ready_from_by_sku: dict[str, str] = {}
        for sku in PRONTOS_AS_09H:
            if sku in products:
                ready_from_by_sku[sku] = "09:00"
        for colecao_ref, hora in (("macios", "12:00"), ("rusticos", "15:00")):
            colecao = collections_by_ref.get(colecao_ref)
            if not colecao:
                continue
            for item in CollectionItem.objects.filter(collection=colecao).select_related("product"):
                ready_from_by_sku.setdefault(item.product.sku, hora)

        for sku, ready_from in ready_from_by_sku.items():
            product = products.get(sku)
            if product:
                product.metadata = {
                    **(product.metadata if isinstance(product.metadata, dict) else {}),
                    "ready_from": ready_from,
                }
                product.save(update_fields=["metadata"])

        # Listings
        pdv, _ = Listing.objects.update_or_create(
            ref="pdv",
            defaults={"name": "PDV", "is_active": True, "priority": 10},
        )
        ifood, _ = Listing.objects.update_or_create(
            ref="ifood",
            defaults={"name": "iFood", "is_active": True, "priority": 3},
        )
        web, _ = Listing.objects.update_or_create(
            ref=STOREFRONT_REF,
            defaults={"name": "Loja online", "is_active": True, "priority": 7},
        )
        # WhatsApp: a vitrine do concierge. Espelha a loja online (mesmo recorte,
        # mesmo preço) porque é o mesmo cliente remoto, só que conversando. Quem
        # a preenche é o espelho (`pricing.listing_from` no canal, mais abaixo):
        # o laço de itens daqui não a toca.
        whatsapp, _ = Listing.objects.update_or_create(
            ref="whatsapp",
            defaults={"name": "WhatsApp", "is_active": True, "priority": 5},
        )

        # Listing items (all products in all listings)
        # iFood uses pricing.policy="external": the marketplace controls final prices,
        # so listing prices are reference-only — no markup stored on our side.
        markup_map = {"pdv": 0, "ifood": 0, STOREFRONT_REF: 0, "whatsapp": 0}

        # "O produto produzido é a unidade, mas são vendidos em packs" (dono,
        # 19/08). A alavanca disso é o CARDÁPIO, não o estoque: `is_sellable`
        # aqui significa "não prometo este saldo a ninguém" — com ele desligado
        # o `total_promisable` vai a zero e o pacote deixa de poder ser montado
        # do próprio pão. A unidade segue vendável e some das vitrines de
        # cliente; no PDV ela fica, porque no balcão alguém pede um pão só.
        so_no_balcao = {"HOL", "BRBB", "PIT"}

        for listing_obj in [pdv, ifood, web]:
            ListingItem.objects.filter(listing=listing_obj).delete()
            markup = Decimal(markup_map[listing_obj.ref]) / 100
            for _sku, product in products.items():
                if _sku in so_no_balcao and listing_obj.ref != "pdv":
                    continue
                price_q = int(product.base_price_q * (1 + markup))
                ListingItem.objects.create(
                    listing=listing_obj,
                    product=product,
                    price_q=price_q,
                    is_published=True,
                    is_sellable=product.is_sellable,
                )

        self.stdout.write(
            f"  ✅ {len(products)} produtos "
            f"({Product.objects.filter(unit_weight_g__isnull=False).count()} com peso), "
            f"{len(collection_refs)} colecoes, 4 listagens"
        )
        return products

    # ────────────────────────────────────────────────────────────────
    # Estoque (Stockman)
    # ────────────────────────────────────────────────────────────────

    def _seed_positions(self):
        self.stdout.write("  📍 Posicoes de estoque...")

        # A sobra NÃO tem posição própria: o LOTE (validade/conformidade) diz
        # o que fica e o que perde no fechamento (C4). A antiga "ontem" morreu.
        positions = {}
        for ref, name, kind, saleable, default in [
            ("deposito", "Depósito", PositionKind.PHYSICAL, False, False),
            ("vitrine", "Vitrine / Exposição", PositionKind.PHYSICAL, True, False),
            ("producao", "Área de Produção", PositionKind.PHYSICAL, False, False),
            ("massa", "Massa", PositionKind.PROCESS, False, True),
            ("molde", "Molde", PositionKind.PROCESS, False, False),
            ("forno", "Forno", PositionKind.PROCESS, False, False)
        ]:
            p, _ = Position.objects.update_or_create(
                ref=ref,
                defaults={
                    "name": name,
                    "kind": kind,
                    "is_saleable": saleable,
                    "is_default": default,
                },
            )
            positions[ref] = p

        self.stdout.write("  ✅ 7 posicoes")
        return positions

    def _seed_gift_box_packaging_stock(self):
        """A caixa física das caixas presente é estoque limitado (dono, 24/09).

        O ``apply_grocery`` cria a embalagem (``<SKU>-EMB``) antes de existir
        posição; aqui ela ganha um estoque inicial de demonstração onde a
        revenda é recebida (``receiving_position``: a vitrine).
        No alpha o saldo é zero até a primeira nota ou contagem — é real.
        """
        from config.management.commands.apply_grocery_catalog import GIFT_BOXES
        from shopman.shop.services.receiving_position import receiving_position

        for box in GIFT_BOXES:
            stock.receive(
                quantity=Decimal("10"),
                sku=box.packaging_sku,
                position=receiving_position(box.packaging_sku),
                reason=f"Estoque inicial seed Nelson: {box.packaging_sku}",
            )

    def _seed_stock(self, products, positions):
        self.stdout.write("  📊 Estoque inicial...")

        from shopman.stockman.shelflife import shelf_life_days_for

        vitrine = positions["vitrine"]
        # O dia que o seed abriu é lido uma vez: a conferência da compra web confere este
        # dia, mesmo que a meia-noite passe no meio da execução.
        opened_on = timezone.localdate()
        self._stock_opened_on = opened_on

        for sku, qty in STOCK_VITRINE.items():
            if sku in products:
                batch_ref = ""
                shelf_life_days = shelf_life_days_for(sku)
                if shelf_life_days is not None:
                    received_on = opened_on
                    batch_ref = _ensure_seed_standard_batch(
                        ref=f"{sku}-{received_on:%Y%m%d}-SEED",
                        sku=sku,
                        production_date=received_on,
                        expiry_date=received_on + timedelta(days=shelf_life_days),
                    )
                stock.receive(
                    quantity=Decimal(str(qty)),
                    sku=sku,
                    position=vitrine,
                    batch=batch_ref,
                    reason=f"Estoque inicial seed Nelson: {sku}",
                )

        from datetime import timedelta as _td

        yesterday = opened_on - _td(days=1)
        for sku, qty in LEFTOVER_ITEMS:
            if sku not in products:
                continue
            shelf = products[sku].shelf_life_days or 0
            lot_ref = f"{sku}-{yesterday:%Y%m%d}-SOBRA"
            _ensure_seed_standard_batch(
                ref=lot_ref,
                sku=sku,
                production_date=yesterday,
                expiry_date=yesterday + _td(days=shelf),
            )
            stock.receive(
                quantity=Decimal(str(qty)),
                sku=sku,
                position=positions["vitrine"],
                batch=lot_ref,
                reason=f"Sobra de ontem (lote datado): {sku}",
            )

        self.stdout.write(
            f"  ✅ Estoque para {len(STOCK_VITRINE)} produtos + {len(LEFTOVER_ITEMS)} sobras de ontem (lotes datados)"
        )

    # ────────────────────────────────────────────────────────────────
    # Receitas (Craftsman)
    # ────────────────────────────────────────────────────────────────

    def _seed_recipes(self):
        self.stdout.write("  📋 Receitas...")

        recipes_data = [
            # ── Bases (dono, 26/08: "Levain, Pasta Autolizada, Yudane" são
            # pré-preparos de verdade).
            #
            # ⚠️ As 14 fichas marcadas «publicada no alpha» são CÓPIA da ficha de
            # execução publicada no alpha em 02/10/2026 (inventário versionado,
            # `<ref>@2`): SKU, quantidade, ordem, rendimento e passos. O dono
            # autorizou («Seed: sim», 02/10) para que um reseed não volte às
            # versões antigas. Quatro vêm da aba Fx da planilha de custos
            # (`FX_RECIPE_PROVENANCE`); as outras dez só trocaram SKU antigo
            # pelo atual, e o seed já falava o atual. Mudar uma delas aqui sem
            # mudar no sistema é abrir divergência: a fonte é o publicado.
            {
                # Publicada no alpha (Fórmula da Fx). Sem passos: a versão
                # publicada não tem.
                "ref": "creme-levain",
                "name": "Levain",
                "output_sku": "LEVAIN",
                "batch_size": Decimal("3000"),
                "steps": [],
                "items": [
                    ("FARINHA-NOVARA-T55", Decimal("500")),
                    ("FARINHA-INTEGRAL-ORGANICA", Decimal("500")),
                    ("AGUA-FILTRADA", Decimal("1000")),
                    ("LEVAIN-LIQUIDO", Decimal("1000")),
                ],
            },
            {
                # Publicada no alpha (SKU corrigido).
                "ref": "massa-pasta-autolizada",
                "name": "Pasta Autolizada",
                "output_sku": "PASTA-AUTOLIZADA",
                "batch_size": Decimal("8400"),
                "items": [
                    ("FARINHA-NOVARA-T55", Decimal("5000")),
                    ("AGUA-FILTRADA", Decimal("3500"))
                ],
            },
            {
                # Farinha escaldada 1:1 — é o que faz Forma e Kuropan macios.
                # Publicada no alpha (SKU corrigido).
                "ref": "massa-yudane",
                "name": "Yudane",
                "output_sku": "YUDANE",
                "batch_size": Decimal("1900"),
                "items": [
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("1000")),
                    ("AGUA-FILTRADA", Decimal("1000"))
                ],
            },
            {
                # Publicada no alpha (Fórmula da Fx): toda a farinha da mistura
                # final passa pela Pasta Autolizada, sem malte (dono, 02/10).
                "ref": "massa-tradicao",
                "name": "Massa Tradição",
                "output_sku": "MASSA-TRADICAO",
                "batch_size": Decimal("1840"),
                "steps": [],
                "items": [
                    ("AGUA-FILTRADA", Decimal("20")),
                    ("SAL-REFINADO", Decimal("20")),
                    ("PASTA-AUTOLIZADA", Decimal("1700")),
                    ("LEVAIN", Decimal("100")),
                ],
            },
            {
                # Publicada no alpha (Fórmula da Fx).
                "ref": "massa-campagne",
                "name": "Massa Campagne",
                "output_sku": "MASSA-CAMPAGNE",
                "batch_size": Decimal("1800"),
                "steps": [],
                "items": [
                    ("FARINHA-NOVARA-T55", Decimal("700")),
                    ("FARINHA-INTEGRAL-ORGANICA", Decimal("200")),
                    ("FARINHA-CENTEIO-INTEGRAL-ORGANICA", Decimal("100")),
                    ("SAL-REFINADO", Decimal("20")),
                    ("AGUA-FILTRADA", Decimal("680")),
                    ("LEVAIN", Decimal("100")),
                ],
            },
            {
                # Publicada no alpha (Fórmula da Fx).
                "ref": "massa-ciabatta",
                "name": "Massa Ciabatta",
                "output_sku": "MASSA-CIABATTA",
                "batch_size": Decimal("2020"),
                "steps": [],
                "items": [
                    ("FARINHA-NOVARA-T55", Decimal("1000")),
                    ("AGUA-FILTRADA", Decimal("800")),
                    ("SAL-REFINADO", Decimal("20")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("50")),
                    ("LEVAIN", Decimal("150")),
                ],
            },
            {
                "ref": "massa-forma",
                "name": "Massa Forma",
                "output_sku": "MASSA-FORMA",
                # 8,360 kg de insumo (o leite entra por densidade) rendendo 8 kg
                # de massa: 4,3% de perda de mistura. Era 10, ou seja +19,6% de
                # massa nascendo do nada — ver `Recipe._validate_mass_balance`.
                # Publicada no alpha (SKU corrigido).
                "batch_size": Decimal("8200"),
                "items": [
                    # Com yudane (dono, 26/08).
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("4400")),
                    ("LEITE-INTEGRAL-A", Decimal("1854")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("700")),
                    ("ACUCAR-CRISTAL", Decimal("350")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("150")),
                    ("SAL-REFINADO", Decimal("100")),
                    ("YUDANE", Decimal("1000")),
                ],
            },
            {
                "ref": "massa-croissant",
                "name": "Massa Croissant",
                "output_sku": "MASSA-CROISSANT",
                # 9,456 kg de insumo → 9 kg de massa (4,8% de perda). Era 10.
                # Publicada no alpha (SKU corrigido).
                "batch_size": Decimal("9000"),
                "items": [
                    ("FARINHA-BAGATELLE-T45", Decimal("4800")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("2400")),
                    ("LEITE-INTEGRAL-A", Decimal("1236")),
                    ("ACUCAR-CRISTAL", Decimal("450")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("180")),
                    ("SAL-REFINADO", Decimal("90")),
                    ("OVOS", Decimal("300"))
                ],
            },
            {
                "ref": "massa-brioche",
                "name": "Massa Brioche",
                "output_sku": "MASSA-BRIOCHE",
                # 8,040 kg de insumo → 8 kg de massa (0,5% de perda). Era 10,
                # o pior dos três: +24,4% de massa saindo do nada.
                # Publicada no alpha (SKU corrigido).
                "batch_size": Decimal("8000"),
                "items": [
                    ("FARINHA-BAGATELLE-T45", Decimal("4000")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("2000")),
                    ("OVOS", Decimal("1200")),
                    ("ACUCAR-CRISTAL", Decimal("600")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("160")),
                    ("SAL-REFINADO", Decimal("80")),
                ],
            },
            {
                # Massa Kuropan própria (dono, 26/08) — o chocolate mora NA
                # massa, com yudane. Composição proposta.
                "ref": "massa-kuropan",
                "name": "Massa Kuropan",
                "output_sku": "MASSA-KUROPAN",
                "batch_size": Decimal("8200"),
                "items": [
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("4200")),
                    ("YUDANE", Decimal("1000")),
                    ("LEITE-INTEGRAL-A", Decimal("1854")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("600")),
                    ("ACUCAR-CRISTAL", Decimal("400")),
                    ("CHOCOLATE-GOTAS-MEIOAMARGO", Decimal("400")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("150")),
                    ("SAL-REFINADO", Decimal("100")),
                ],
            },
            {
                # Folhado SEM fermento (dono: Croissant e Folhado são massas
                # distintas) — chausson, bichon, maçã e folhados salgados.
                # Publicada no alpha (SKU corrigido).
                "ref": "massa-folhado",
                "name": "Massa Folhado",
                "output_sku": "MASSA-FOLHADO",
                "batch_size": Decimal("9500"),
                "items": [
                    ("FARINHA-BAGATELLE-T45", Decimal("4800")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("3200")),
                    ("AGUA-FILTRADA", Decimal("1800")),
                    ("SAL-REFINADO", Decimal("90"))
                ],
            },
            {
                # A madeleine vira massa nomeada (dono: Madeleine é uma das
                # massas dos Finos) — proporções da ficha calibrada de antes.
                # Publicada no alpha (SKU corrigido).
                "ref": "massa-madeleine",
                "name": "Massa Madeleine",
                "output_sku": "MASSA-MADELEINE",
                "batch_size": Decimal("4900"),
                "items": [
                    ("FARINHA-BAGATELLE-T45", Decimal("1414")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("1339")),
                    ("OVOS", Decimal("1228")),
                    ("ACUCAR-CRISTAL", Decimal("945")),
                    ("LIMAO-SICILIANO", Decimal("74"))
                ],
            },
            {
                # Preparo-base não-massa: a produção real tem recheios, cremes
                # e infusões prontos ANTES da montagem — não só massas.
                # Publicada no alpha (SKU corrigido).
                "ref": "recheio-maca",
                "name": "Recheio de Maçã & Canela",
                "output_sku": "RECHEIO-MACA",
                "batch_size": Decimal("5000"),
                "items": [
                    ("MACA-FUJI", Decimal("3800")),
                    ("ACUCAR-CRISTAL", Decimal("1100")),
                    ("CANELA-PO", Decimal("60")),
                    ("LIMAO-SICILIANO", Decimal("120"))
                ],
            },
            {
                # O coelhinho leva creme, e a ficha não sabia disso: contava só
                # a massa amanteigada. Recheio que a produção prepara e a ficha
                # ignora é insumo que ninguém compra — some da sugestão e do
                # custo por unidade.
                #
                # A versão de chocolate (o coelhinho) sai DESTE MESMO creme, com
                # chocolate derretido na finalização — confirmado pelo dono em
                # 23/09/2026, depois de eu ter apagado esta linha por achá-la
                # contraditória. Ela não era: o CREME-CHOCOLATE é este creme com
                # chocolate, não um creme feito do zero.
                #
                # ⚠️ Por isso a ficha do `creme-chocolate` (abaixo) CONSOME esta:
                # ela é este creme mais chocolate, não uma fórmula paralela. Até
                # 23/09 ela partia de leite, açúcar e manteiga como se fosse uma
                # ganache — corrigido.
                # Publicada no alpha (SKU corrigido).
                "ref": "creme-baunilha",
                "name": "Creme de Baunilha",
                "output_sku": "CREME-BAUNILHA",
                "batch_size": Decimal("5000"),
                "items": [
                    ("LEITE-INTEGRAL-A", Decimal("3502")),
                    ("ACUCAR-CRISTAL", Decimal("800")),
                    ("OVOS", Decimal("500")),
                    ("FARINHA-BAGATELLE-T45", Decimal("300")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("100")),
                ],
            },
            {
                # Recheio do Bichon au Citron = o «Recheio Citron» da ficha da
                # casa (Maysa), que rende 0,6 kg; aqui ×5. São DOIS limões: o
                # taiti só no suco, o siciliano no suco e nas raspas — as raspas
                # saem do mesmo limão espremido, então não pesam de novo.
                # ⚠️ A ficha dela diz «ovos: 0,075 Unidade», que é peso rotulado
                # como contagem (o creme do pain perdu escreve «2 un ≈ 110 g»):
                # lido como 75 g por receita — pergunta aberta ao dono.
                "ref": "creme-limao",
                "name": "Creme de Limão Siciliano",
                "output_sku": "CREME-LIMAO",
                "batch_size": Decimal("3000"),
                "items": [
                    ("LEITE-INTEGRAL-A", Decimal("1125")),
                    ("ACUCAR-REFINADO", Decimal("865")),
                    ("OVOS", Decimal("375")),
                    ("MANTEIGA-EXTRA-SEM-SAL", Decimal("375")),
                    ("LIMAO-TAHITI", Decimal("280"), Decimal("0.40")),     # suco
                    ("LIMAO-SICILIANO", Decimal("200"), Decimal("0.40")),  # suco + raspas
                    ("AMIDO-MILHO", Decimal("160")),
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("25")),
                ],
            },
            {
                "ref": "baguete",
                "name": "Baguette de Tradition",
                "output_sku": "TRADI",
                "batch_size": Decimal("1"),
                "items": [
                    # 280 g de massa por baguete, para 250 g assados.
                    ("MASSA-TRADICAO", Decimal("280"))
                ],
            },
            {
                "ref": "campagne",
                "name": "Pain de Campagne",
                "output_sku": "CPG",
                "batch_size": Decimal("1"),
                "items": [
                    # 340 g de massa por campagne, para 300 g assados.
                    # A rodada anterior manteve 820 g supondo pão de campanha
                    # grande; o pão da casa é bem menor que isso.
                    ("MASSA-CAMPAGNE", Decimal("340"))
                ],
            },
            {
                "ref": "ciabatta",
                "name": "Ciabatta",
                "output_sku": "CI",
                "batch_size": Decimal("1"),
                "items": [
                    # 205 g de massa por ciabatta, para 180 g assados.
                    ("MASSA-CIABATTA", Decimal("205"))
                ],
            },
            {
                "ref": "focaccia-dia",
                "name": "Focaccia do dia",
                "output_sku": "FOA",
                "batch_size": Decimal("1"),
                "items": [
                    # Dono, 24/09: 400 g de massa e, na finalização, 12 g de
                    # azeite, 4 g de sal grosso e 0,1 g de alecrim.
                    ("MASSA-CIABATTA", Decimal("400")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("12")),
                    ("SAL-GROSSO", Decimal("4")),
                    ("ALECRIM-FRESCO", Decimal("0.1")),
                ],
            },
            {
                "ref": "shokupan",
                "name": "Shokupan",
                "output_sku": "FORMA",
                "batch_size": Decimal("1"),
                "items": [
                    # 400 g de massa crua por pão (dono, 26/08), ~350 g assados.
                    ("MASSA-FORMA", Decimal("400"))
                ],
            },
            {
                "ref": "kuro-pan",
                "name": "Kuro Pan",
                "output_sku": "KUP",
                "batch_size": Decimal("1"),
                "items": [
                    # 280 g de Massa Kuropan crus (o chocolate mora na massa),
                    # para 250 g assados.
                    ("MASSA-KUROPAN", Decimal("280"))
                ],
            },
            {
                "ref": "croissant",
                "name": "Croissant Manteiga",
                "output_sku": "CRO",
                "batch_size": Decimal("1"),
                "items": [
                    # 80 g de massa por croissant, para 70 g assados.
                    ("MASSA-CROISSANT", Decimal("80"))
                ],
            },
            {
                "ref": "pain-chocolat",
                "name": "Pain au Chocolat",
                "output_sku": "PCHOC",
                "batch_size": Decimal("1"),
                "items": [
                    # 80 g de folhada + 20 g de bâton (os dois bâtons
                    # clássicos) = 100 g crus, para 90 g assados.
                    ("MASSA-CROISSANT", Decimal("80")),
                    ("CHOCOLATE-BATON-MEIOAMARGO", Decimal("20")),
                ],
            },
            {
                # Butter, não brioche (dono, 22/09): "Ursinho, porquinho,
                # coelhinho? A massa é butter".
                "ref": "coelhinho",
                "name": "Coelhinho de Chocolate",
                "output_sku": "COE",
                "batch_size": Decimal("1"),
                "items": [
                    # 60 g de massa amanteigada + 40 g de creme = 100 g
                    # crus, para 90 g assados.
                    #
                    # CHOCOLATE, não baunilha (dono, 23/09): a peça se chama
                    # Coelhinho de Chocolate e a ficha dizia baunilha — o nome
                    # e a ficha discordavam, e quem decide é quem faz. Os dois
                    # irmãos (ursinho e porquinho) seguem de baunilha.
                    ("MASSA-BUTTER", Decimal("60")),
                    ("CREME-CHOCOLATE", Decimal("40")),
                ],
            },
            {
                "ref": "folhado-dia",
                "name": "Folhado do dia",
                "output_sku": "CN",
                "batch_size": Decimal("1"),
                "items": [
                    # 62 g de folhada + 20 g de maçã caramelizada = 82 g
                    # crus (dono, 26/08), para ~72 g assados.
                    ("MASSA-FOLHADO", Decimal("62")),
                    ("RECHEIO-MACA", Decimal("20"))
                ],
            },
            {
                # O Bichon era produto de catálogo sem ficha: vendido todo dia,
                # invisível para custo, plano de fornada e sugestão de compra.
                # Mesma construção do chausson, trocando a maçã pelo creme de
                # limão.
                "ref": "bichon",
                "name": "Bichon au Citron",
                "output_sku": "BICH",
                "batch_size": Decimal("1"),
                "items": [
                    # 80 g de folhada + 20 g de creme de limão = 100 g crus
                    # (dono, 26/08), para ~90 g assados.
                    ("MASSA-FOLHADO", Decimal("80")),
                    ("CREME-LIMAO", Decimal("20"))
                ],
            },
            {
                "ref": "madeleine",
                "name": "Madeleine",
                "output_sku": "MDLN",
                "batch_size": Decimal("1"),
                "items": [
                    # 28 g de Massa Madeleine por peça, para 25 g assados —
                    # a massa virou pré-preparo nomeado (dono, 26/08).
                    ("MASSA-MADELEINE", Decimal("28"))
                ],
            },
            # ══ Seção 2b (dono, 26/08) — pré-preparos novos ══════════════════
            # Composições marcadas "proposta" são ponto de partida para a
            # bancada corrigir; os CRUS por unidade são a pesagem do dono.
            {
                # A "massa de Butter" da casa: família do hot dog, deli, cornet
                # e — por ora — da challah (dono: "tem sido feita na butter").
                # Batch 8,5 kg, ~4% de perda de mistura.
                # Publicada no alpha (SKU corrigido).
                "ref": "massa-butter",
                "name": "Massa Butter",
                "output_sku": "MASSA-BUTTER",
                "batch_size": Decimal("8500"),
                "items": [
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("5000")),
                    ("LEITE-INTEGRAL-A", Decimal("1648")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("1200")),
                    ("OVOS", Decimal("400")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("150")),
                    ("SAL-REFINADO", Decimal("100")),
                    ("ACUCAR-CRISTAL", Decimal("400")),
                ],
            },
            {
                # A cobertura do melonpan, massa própria "tipo biscoito" (dono,
                # 21/11/2026: "considere uma basica, a conferir depois"). Básica e
                # provisória: farinha, açúcar, manteiga e ovos, os insumos que a
                # casa já compra. Sem etapas: o dono escreve na tela da receita.
                "ref": "massa-cobertura-melonpan",
                "name": "Massa de Cobertura do Melonpan",
                "output_sku": "MASSA-COBERTURA-MELONPAN",
                "batch_size": Decimal("780"),
                "steps": [],
                "items": [
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("400")),
                    ("ACUCAR-CRISTAL", Decimal("160")),
                    ("MANTEIGA-PRESIDENT-SEM-SAL", Decimal("120")),
                    ("OVOS", Decimal("100")),
                ],
                "notes": dict.fromkeys(("FARINHA-ANACONDA-PREMIUM", "ACUCAR-CRISTAL", "MANTEIGA-PRESIDENT-SEM-SAL", "OVOS"), "Receita básica provisória, a conferir com o dono"),
            },
            {
                # Pita tem massa própria (dono, 26/08). Composição proposta.
                "ref": "massa-pita",
                "name": "Massa Pita",
                "output_sku": "MASSA-PITA",
                "batch_size": Decimal("8200"),
                "items": [
                    ("FARINHA-NOVARA-T55", Decimal("5000")),
                    ("AGUA-FILTRADA", Decimal("3000")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("137")),
                    ("FERMENTO-BIOLOGICO-FRESCO", Decimal("100")),
                    ("SAL-REFINADO", Decimal("100")),
                    ("ACUCAR-CRISTAL", Decimal("50"))
                ],
            },
            {
                # A ficha da casa (Maysa, 10/10/2022), na escala dela: 1 kg de
                # frango rende 2,94 kg de recheio. O «caldo» é o da panela de
                # pressão da receita anterior, guardado congelado — no estoque é
                # água; a ficha dela o pesa em 1,04 kg. O milho é «1 lt» = UMA
                # LATA, ~170 g escorrida (dono, 24/09). O frango é sassami, e
                # cozinha com uma folha de louro.
                "ref": "recheio-frango",
                "name": "Recheio de Frango",
                "output_sku": "RECHEIO-FRANGO",
                "batch_size": Decimal("2940"),
                "items": [
                    ("AGUA-FILTRADA", Decimal("1040")),
                    ("FRANGO", Decimal("1000")),
                    ("MILHO-VERDE-CONSERVA", Decimal("170")),
                    ("CEBOLA-BRANCA", Decimal("760"), Decimal("0.85")),
                    ("TOMATE", Decimal("760"), Decimal("0.63")),   # sem sementes
                    ("OLEO-GIRASSOL", Decimal("200")),  # o de soja só unta forma (dono, 24/12/2026)
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("120")),
                    ("SAL-REFINADO", Decimal("30")),
                    ("COLORAU", Decimal("20")),
                    ("LOURO", Decimal("0.34")),                       # 1 folha
                ],
            },
            {
                # Dez focaccias grandes pela «proporção da CBT grande» do dono
                # (24/09/2026): 200 g de cebola BRANCA, 38 de bacon e 2 folhas de
                # louro (0,34 g cada, pesadas por ele). Azeite, tomilho e pimenta
                # vêm da ficha da casa (Maysa). Sal e queijo colonial NÃO entram
                # aqui: vão na montagem, sobre a massa — estão na ficha da peça.
                # A mini leva a mesma mistura em 1/4 (50 g de cebola, 10 de bacon).
                "ref": "recheio-cebola-bacon-tomilho",
                "name": "Recheio de Cebola, Bacon e Tomilho",
                "output_sku": "RECHEIO-CEBOLA-BACON-TOMILHO",
                "batch_size": Decimal("2717"),
                "items": [
                    ("CEBOLA-BRANCA", Decimal("2000"), Decimal("0.84")),
                    ("BACON", Decimal("380")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("300")),
                    ("TOMILHO-FRESCO", Decimal("20"), Decimal("0.60")),  # só folhas
                    ("PIMENTA-PRETA", Decimal("10")),
                    ("LOURO", Decimal("7")),                          # 20 folhas
                ],
            },
            {
                "ref": "recheio-cebola-azapas",
                "name": "Recheio de Cebola Roxa & Azapas",
                "output_sku": "RECHEIO-CEBOLA-AZAPAS",
                "batch_size": Decimal("2800"),
                "items": [
                    ("CEBOLA-ROXA", Decimal("2200")),
                    ("AZEITONA-AZAPA", Decimal("700")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("137"))
                ],
            },
            {
                # O bechamel da casa (Maysa, 10/10/2022), ×3: leite infusionado
                # com vinho e aromáticos, coado; roux; nata e parmesão no fim.
                # Rende 0,945 kg por 1 L de leite — a redução está no batch_size.
                "ref": "molho-bechamel",
                "name": "Béchamel",
                "output_sku": "MOLHO-BECHAMEL",
                "batch_size": Decimal("2835"),
                "items": [
                    ("LEITE-INTEGRAL-A", Decimal("3000")),
                    ("MANTEIGA-EXTRA-SEM-SAL", Decimal("348")),
                    ("NATA-FRESCA", Decimal("255")),
                    ("FARINHA-ANACONDA-PREMIUM", Decimal("225")),
                    ("QUEIJO-PARMESAO", Decimal("108")),
                    ("VINHO-BRANCO-SECO", Decimal("105")),
                    ("TOMILHO-FRESCO", Decimal("12")),
                    ("SAL-REFINADO", Decimal("12")),
                    ("ALECRIM-FRESCO", Decimal("6")),
                    ("LOURO", Decimal("6")),
                ],
            },
            {
                # É o CREME-BAUNILHA com chocolate derretido na finalização —
                # dono, 23/09/2026: *"se o creme-baunilha não é uma ganache, por
                # que o creme-chocolate seria?"*. A proporção é a da ficha da
                # casa (Maysa): 500 g de creme de baunilha quente para 215 g de
                # chocolate 40% cacau — que É o meio amargo (dono, 24/09) — e
                # 65 g de ao leite; aqui ×3,75.
                "ref": "creme-chocolate",
                "name": "Creme de Chocolate",
                "output_sku": "CREME-CHOCOLATE",
                "batch_size": Decimal("2925"),
                "items": [
                    ("CREME-BAUNILHA", Decimal("1875")),
                    ("CHOCOLATE-GOTAS-MEIOAMARGO", Decimal("806")),
                    ("CHOCOLATE-GOTAS-AOLEITE", Decimal("244")),
                ],
            },
            {
                # A base do pain perdu = o «Creme Pain Perdu» da ficha da casa
                # (Maysa, 10/10/2022), que rende 762 g com 2 gotas de baunilha;
                # aqui ×2,5. A gota é 0,0625 g, pesada pelo dono (24/09/2026):
                # 5 gotas = 0,3125 g, arredondado para cima, como ele mandou.
                "ref": "creme-leite-ovos",
                "name": "Creme de Leite e Ovos",
                "output_sku": "CREME-LEITE-OVOS",
                "batch_size": Decimal("1900"),
                "items": [
                    ("LEITE-INTEGRAL-A", Decimal("1000")),
                    ("NATA-FRESCA", Decimal("375")),
                    ("OVOS", Decimal("275")),
                    ("ACUCAR-CRISTAL", Decimal("250")),
                    ("BAUNILHA-EXTRATO-NATURAL", Decimal("0.313")),   # 5 gotas
                ],
            },
            {
                # «Caramelo Salgado» da ficha da casa, ×2. A flor de sal entra
                # por cima depois de frio e não tem peso na ficha; a do prato
                # está na ficha do pain perdu.
                "ref": "molho-caramelo",
                "name": "Caramelo Salgado",
                "output_sku": "MOLHO-CARAMELO",
                "batch_size": Decimal("2100"),
                "items": [
                    ("ACUCAR-REFINADO", Decimal("1200")),
                    ("NATA-FRESCA", Decimal("1200")),
                    ("MANTEIGA-EXTRA-SEM-SAL", Decimal("120")),
                    ("SAL-REFINADO", Decimal("12")),
                ],
            },
            {
                # «Manteiga de Wassabi» da ficha da casa, ×5: President COM sal
                # e wasabi em PASTA — o teste com pó, de 30/08/2023, ele
                # reprovou na própria célula. Planada e cortada em retângulos
                # de 6 × 2 cm para o Jambon-Beurre.
                "ref": "manteiga-wasabi",
                "name": "Manteiga de Wasabi",
                "output_sku": "MANTEIGA-WASABI",
                "batch_size": Decimal("1035"),
                "items": [
                    ("MANTEIGA-PRESIDENT-COM-SAL", Decimal("1000")),
                    ("WASABI", Decimal("35")),
                ],
            },
            {
                # «Cebolas Assadas» da ficha da casa, ×2: marinadas 4 h e
                # assadas 12 h de um dia para o outro. Ela usa «o aproveitamento
                # da roxa + branca para completar» — no estoque, a branca.
                "ref": "recheio-cebolas-assadas",
                "name": "Cebolas Assadas",
                "output_sku": "RECHEIO-CEBOLAS-ASSADAS",
                "batch_size": Decimal("1470"),
                "items": [
                    ("CEBOLA-BRANCA", Decimal("3146"), Decimal("0.85")),
                    ("VINHO-BRANCO-SECO", Decimal("410")),
                    ("ACUCAR-CRISTAL", Decimal("40")),
                    ("SAL-REFINADO", Decimal("30")),
                    ("TOMILHO-FRESCO", Decimal("30")),
                    ("LOURO", Decimal("1")),
                ],
            },
            {
                # A «guarnição de salada verde e tomatinhos» da ficha da casa,
                # ×20: 80 g por prato, e 30 deles são o vinagrete. O dono (24/09)
                # manteve a americana e o cereja no lugar da crespa e do pera, e
                # a salada GANHOU o vinagrete — que por isso sai da ficha dos
                # croques como linha própria.
                "ref": "salada-da-casa",
                "name": "Salada da Casa",
                "output_sku": "SALADA-DA-CASA",
                "batch_size": Decimal("1600"),
                "items": [
                    ("VINAGRETE-FRANCES", Decimal("600")),
                    ("TOMATE-CEREJA", Decimal("500")),
                    ("ALFACE-AMERICANA", Decimal("200")),
                    ("ALFACE-ROXA", Decimal("200")),
                    ("RUCULA", Decimal("100")),
                ],
            },
            {
                # O «Vinagrete da Boulan» da ficha da casa (Maysa), ×5 — é outra
                # receita, não um ajuste da antiga: cebola BRANCA curtida no sal
                # e no vinagre de vinho tinto, depois dijon, pimenta, azeite e
                # girassol. Açúcar e limão não existem nela. A mostarda é a
                # Beaufor Dijon de food service (dele, 22/09/2026), não o produto
                # `MT` de prateleira.
                "ref": "vinagrete-frances",
                "name": "Vinagrete à Francesa",
                "output_sku": "VINAGRETE-FRANCES",
                "batch_size": Decimal("825"),
                "items": [
                    ("CEBOLA-BRANCA", Decimal("200")),
                    ("MOSTARDA-DIJON", Decimal("200")),
                    ("VINAGRE-VINHO-TINTO", Decimal("150")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("150")),
                    ("OLEO-GIRASSOL", Decimal("100")),
                    ("SAL-REFINADO", Decimal("20")),
                    ("PIMENTA-PRETA", Decimal("5")),
                ],
            },
            # ══ Seção 2b — fichas dos assados restaurados (crus do dono) ═════
            {
                # Ciabatta, não tradição (dono, 22/09): é a baguetinha sem
                # gergelim, de casca mais fina, que vai no Jambon-Beurre — e é
                # por isso que ela toma o lugar da Mini Baguete no cardápio.
                "ref": "baguete-lanche",
                "name": "Baguete Lanche",
                "output_sku": "BGL",
                "batch_size": Decimal("1"),
                # 170 g crus (dono, 21/11/2026: "vai ser a baguete lanche no lugar
                # [da Mini Baguete], 170g massa ciabatta"; "massa crua 170g").
                # Eram 260 g.
                "items": [("MASSA-CIABATTA", Decimal("170"))],  # 170 g/un
                "notes": {
                    "MASSA-CIABATTA": "170 g de massa crua (dono). Peso assado a conferir: o anunciado sai da perda de forno padrão da casa",
                },
            },
            {
                "ref": "batard",
                "name": "Bâtard",
                "output_sku": "BAT",
                "batch_size": Decimal("1"),
                "items": [("MASSA-TRADICAO", Decimal("320"))],  # 320 g/un
            },
            # Os três pãezinhos de tradição que vendiam sem ficha (#2925). O peso
            # é o da massa crua por peça na aba TRAD da RECEITAS 2.4, a mesma
            # coluna que dá os 320 g do Bâtard e os 480 g do Italiano Rústico
            # (dono, 21/11/2026: "use os pesos da RECEITAS 2.4"). Massa de
            # tradição pela aba e, no Pão de Hambúrguer, pela resposta 4 do dono
            # (02/10). Sem recheio nem cobertura na aba.
            {
                "ref": "fendu",
                "name": "Fendu",
                "output_sku": "FENDU",
                "batch_size": Decimal("1"),
                "items": [("MASSA-TRADICAO", Decimal("130"))],  # 130 g/un
            },
            {
                "ref": "tabatiere",
                "name": "Tabatière",
                "output_sku": "TABAT",
                "batch_size": Decimal("1"),
                "items": [("MASSA-TRADICAO", Decimal("130"))],  # 130 g/un
            },
            {
                "ref": "pao-hamburguer",
                "name": "Pão de Hambúrguer",
                "output_sku": "TRABB",
                "batch_size": Decimal("1"),
                "items": [("MASSA-TRADICAO", Decimal("130"))],  # 130 g/un
            },
            # Os itens da casa que vendiam sem ficha (#2925), pela palavra do dono
            # de 21/11/2026. O que ele mandou conferir sai com a nota «a conferir»
            # NA LINHA da ficha (`notes` → `RecipeItem.meta["note"]`, que a tela da
            # receita mostra), não só aqui no comentário.
            {
                # "280g massa ciabatta, considere 20g gergelim".
                "ref": "baguete-gergelim",
                "name": "Baguete Gergelim",
                "output_sku": "BGG",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CIABATTA", Decimal("280")),  # 280 g/un
                    ("GERGELIM", Decimal("20")),         # 20 g/un
                ],
                "notes": {"GERGELIM": "20 g provisórios, a conferir com o dono"},
            },
            {
                # Dono, 24/12/2026: "Massa = 450g, Recheio = 150g (1 parte de castanha
                # do brasil, 1 parte de castanha de caju e 2 partes de passas)".
                "ref": "campagne-passas-castanhas",
                "name": "Campagne Passas & Castanhas",
                "output_sku": "CPX",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CAMPAGNE", Decimal("450")),     # 450 g/un
                    ("PASSAS", Decimal("75")),              # 75 g/un
                    ("CASTANHA-CAJU", Decimal("37.5")),     # 37,5 g/un
                    ("CASTANHA-DO-PARA", Decimal("37.5")),  # 37,5 g/un
                ],
            },
            {
                # "sim! 60g massa de brioche".
                "ref": "brioche-burger-bun",
                "name": "Brioche Burger Bun",
                "output_sku": "BRBB",
                "batch_size": Decimal("1"),
                "items": [("MASSA-BRIOCHE", Decimal("60"))],  # 60 g/un
            },
            {
                # "60g massa de butter".
                "ref": "pao-hot-dog",
                "name": "Pão para Hot Dog",
                "output_sku": "HOL",
                "batch_size": Decimal("1"),
                "items": [("MASSA-BUTTER", Decimal("60"))],  # 60 g/un
            },
            {
                # "30g massa de butter. recheio de creme de baunilha OU creme de
                # chocolate (considere 40g a confirmar)". O recheio é UM dos dois:
                # o baunilha é o padrão; o chocolate é a alternativa que o Core já
                # modela (`is_optional`, "ingrediente alternativo"), fora da baixa.
                "ref": "cornet",
                "name": "Cornet",
                "output_sku": "CO",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("30")),      # 30 g/un
                    ("CREME-BAUNILHA", Decimal("40")),    # 40 g/un
                    ("CREME-CHOCOLATE", Decimal("40")),   # 40 g/un, alternativo
                ],
                "optional": {"CREME-CHOCOLATE"},
                "notes": {
                    "CREME-BAUNILHA": "Recheio do dia: baunilha ou chocolate. 40 g provisórios, a conferir com o dono",
                    "CREME-CHOCOLATE": "Alternativa ao creme de baunilha. 40 g provisórios, a conferir com o dono",
                },
            },
            {
                # "30g massa de butter, 22g massa de 'cobertura do melon'".
                "ref": "melonpan",
                "name": "Melonpan",
                "output_sku": "MELON",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("30")),                # 30 g/un
                    ("MASSA-COBERTURA-MELONPAN", Decimal("22")),    # 22 g/un
                ],
            },
            {
                # Ciabatta, não tradição (dono, 22/09): as baguetes de gergelim
                # saem da massa da ciabatta, que dá casca mais fina — é por isso
                # que a pequena sem gergelim (BAP) vai no Jambon-Beurre.
                "ref": "baguete-gergelim-pequena",
                "name": "Baguete Gergelim Pequena",
                "output_sku": "BGGP",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CIABATTA", Decimal("165")),  # 165 g/un
                    ("GERGELIM", Decimal("5")),        # 5 g/un
                ],
            },
            {
                # Tradição, não ciabatta (dono, 26/08 — pergunta 2).
                "ref": "italiano-rustico",
                "name": "Italiano Rústico",
                "output_sku": "ITA",
                "batch_size": Decimal("1"),
                "items": [("MASSA-TRADICAO", Decimal("480"))],  # 480 g/un
            },
            {
                "ref": "baguette-campagne",
                "name": "Baguette Campagne",
                "output_sku": "CPBG",
                "batch_size": Decimal("1"),
                "items": [("MASSA-CAMPAGNE", Decimal("300"))],  # 300 g/un
            },
            {
                "ref": "campagne-redondo",
                "name": "Pain de Campagne Redondo",
                "output_sku": "CPR",
                "batch_size": Decimal("1"),
                "items": [("MASSA-CAMPAGNE", Decimal("340"))],  # 340 g/un
            },
            {
                "ref": "pita",
                "name": "Pita",
                "output_sku": "PIT",
                "batch_size": Decimal("1"),
                "items": [("MASSA-PITA", Decimal("30"))],  # 30 g/un
            },
            {
                "ref": "focaccia-cebola-bacon-tomilho",
                "name": "Focaccia Cebola, Bacon e Tomilho",
                "output_sku": "FOB",
                "batch_size": Decimal("1"),
                "items": [
                    # A «proporção da CBT grande» do dono (24/09): 200 g de
                    # cebola, 38 de bacon, 40 de queijo e 2 folhas de louro, sobre
                    # 400 g de massa. O queijo vai na montagem; o sal é o grosso da
                    # finalização.
                    ("MASSA-CIABATTA", Decimal("400")),
                    ("RECHEIO-CEBOLA-BACON-TOMILHO", Decimal("272")),
                    ("QUEIJO-COLONIAL", Decimal("40")),
                    # Finalização (dono, 24/09): 12 g de azeite e 4 g de sal grosso.
                    ("AZEITE-EXTRAVIRGEM", Decimal("12")),
                    ("SAL-GROSSO", Decimal("4")),
                ],
            },
            {
                "ref": "focaccia-cebola-roxa",
                "name": "Focaccia Cebola Roxa",
                "output_sku": "FOC",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CIABATTA", Decimal("400")),          # 400 g/un (dono, 24/09)
                    ("RECHEIO-CEBOLA-AZAPAS", Decimal("45")),   # 45 g/un
                ],
            },
            {
                "ref": "mini-focaccia-alecrim",
                "name": "Mini Focaccia Alecrim",
                "output_sku": "FOAP",
                "batch_size": Decimal("1"),
                "items": [
                    # Dono, 24/09: 110 g de massa, 8 g de azeite, 1 g de sal grosso
                    # e 0,05 g de alecrim.
                    ("MASSA-CIABATTA", Decimal("110")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("8")),
                    ("SAL-GROSSO", Decimal("1")),
                    ("ALECRIM-FRESCO", Decimal("0.05")),
                ],
            },
            {
                "ref": "mini-focaccia-cebola-bacon-tomilho",
                "name": "Mini Focaccia Cebola, Bacon e Tomilho",
                "output_sku": "FOBP",
                "batch_size": Decimal("1"),
                "items": [
                    # «Proporção da CBT pequena» (dono, 24/09): 50 g de cebola,
                    # 10 de bacon, 16 de queijo, 1 folha de louro, sobre 110 g.
                    ("MASSA-CIABATTA", Decimal("110")),
                    ("RECHEIO-CEBOLA-BACON-TOMILHO", Decimal("68")),
                    ("QUEIJO-COLONIAL", Decimal("16")),
                    ("AZEITE-EXTRAVIRGEM", Decimal("8")),   # finalização
                    ("SAL-GROSSO", Decimal("1")),
                ],
            },
            {
                "ref": "mini-focaccia-cebola-roxa",
                "name": "Mini Focaccia Cebola Roxa",
                "output_sku": "FOCP",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CIABATTA", Decimal("110")),          # 110 g/un (dono, 24/09)
                    ("RECHEIO-CEBOLA-AZAPAS", Decimal("14")),   # 14 g/un
                ],
            },
            {
                "ref": "croissant-mini",
                "name": "Croissant Mini",
                "output_sku": "CRP",
                "batch_size": Decimal("1"),
                "items": [("MASSA-CROISSANT", Decimal("36"))],  # 36 g/un
            },
            {
                # Brioche, não croissant (dono, 22/09): "nosso pain au raisin é de
                # brioche, sim — folhado foi confusão de agente de IA". A ficha
                # errada não era só nome: é o que a produção consome e o que o
                # custo calcula.
                "ref": "pain-aux-raisins",
                "name": "Pain aux Raisins",
                "output_sku": "BRRSN",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BRIOCHE", Decimal("40")),     # 40 g/un
                    ("CREME-BAUNILHA", Decimal("18")),    # 18 g/un
                    ("PASSAS", Decimal("10")),            # 10 g/un
                ],
            },
            # A Maçã (MA) não tem ficha: é massa amanteigada com creme, a casa não a está
            # fazendo, e as quantidades esperam o dono (24/12/2026).
            {
                # Minas padrão + presunto DEFUMADO (Strass) — dono, 26/08 (P3).
                "ref": "croissant-presunto-queijo",
                "name": "Croissant Presunto e Queijo",
                "output_sku": "CRPQ",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-CROISSANT", Decimal("60")),        # 60 g/un
                    ("PRESUNTO-DEFUMADO", Decimal("15")),      # 15 g/un
                    ("QUEIJO-MINAS-PADRAO", Decimal("15")),    # 15 g/un
                ],
            },
            {
                "ref": "folhado-frango",
                "name": "Folhado de Frango",
                "output_sku": "FFGO",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-FOLHADO", Decimal("95")),   # 95 g/un
                    ("RECHEIO-FRANGO", Decimal("35")),    # 35 g/un
                ],
            },
            {
                "ref": "mini-folhado-frango",
                "name": "Mini Folhado de Frango",
                "output_sku": "FFGOP",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-FOLHADO", Decimal("58")),   # 58 g/un
                    ("RECHEIO-FRANGO", Decimal("22")),    # 22 g/un
                ],
            },
            {
                "ref": "caranguejo",
                "name": "Caranguejo",
                "output_sku": "JO",
                "batch_size": Decimal("1"),
                "items": [
                    # Butter, como os outros pães-bicho — ele corrigiu em 23/09.
                    # A ficha dizia FORMA; a gramatura não muda.
                    ("MASSA-BUTTER", Decimal("38")),  # 38 g/un
                    ("GERGELIM", Decimal("2")),     # 2 g/un
                ],
            },
            {
                # 90 g crus (estimativa aceita pelo dono — pergunta 4), na
                # proporção massa:chocolate do Kuro Pan. Massa Kuropan própria
                # (com yudane) fica para a leva 2c, com a composição do dono.
                "ref": "kuro-pan-burger",
                "name": "Kuro Pan Burger",
                "output_sku": "KUBB",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-KUROPAN", Decimal("90")),  # 90 g/un
                ],
            },
            {
                "ref": "brioche-nanterre",
                "name": "Brioche Nanterre",
                "output_sku": "BRNT",
                "batch_size": Decimal("1"),
                "items": [("MASSA-BRIOCHE", Decimal("240"))],  # 240 g/un
            },
            {
                "ref": "brioche-chocolat",
                "name": "Brioche Chocolat",
                "output_sku": "BRCH",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BRIOCHE", Decimal("34")),      # 34 g/un
                    ("CHOCOLATE-GOTAS-AOLEITE", Decimal("8")),    # 8 g/un
                ],
            },
            {
                "ref": "mini-brioche-bun-gergelim",
                "name": "Mini Brioche Burger Bun com gergelim",
                "output_sku": "BRBBP",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BRIOCHE", Decimal("30")),  # 30 g/un
                    ("GERGELIM", Decimal("2")),       # 2 g/un
                ],
            },
            {
                "ref": "ursinho",
                "name": "Ursinho",
                "output_sku": "URS",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("80")),    # 80 g/un
                    ("CREME-BAUNILHA", Decimal("30")),   # 30 g/un
                ],
            },
            {
                "ref": "porquinho",
                "name": "Porquinho",
                "output_sku": "PORQ",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("80")),    # 80 g/un
                    ("CREME-BAUNILHA", Decimal("30")),   # 30 g/un
                ],
            },
            {
                # "No momento, tem sido feita na massa de Butter" (dono, 26/08).
                "ref": "challah",
                "name": "Challah",
                "output_sku": "CHLH",
                "batch_size": Decimal("1"),
                "items": [("MASSA-BUTTER", Decimal("300"))],  # 300 g/un
            },
            {
                # 60 g de butter + 50 g de salsicha Vienna (Strass) — dono.
                "ref": "hot-dog-vienna",
                "name": "Hot Dog Vienna",
                "output_sku": "HOD",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("60")),       # 60 g/un
                    ("SALSICHA-VIENNA", Decimal("50")),    # 50 g/un
                ],
            },
            {
                # A mini leva MEIA salsicha (a mesma, cortada — dono, P6).
                "ref": "mini-hot-dog-vienna",
                "name": "Mini Hot Dog Vienna",
                "output_sku": "HODP",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("40")),       # 40 g/un
                    ("SALSICHA-VIENNA", Decimal("25")),    # 25 g/un
                ],
            },
            {
                "ref": "deli-milho-bacon",
                "name": "Deli Milho & Bacon",
                "output_sku": "DELI",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("70")),      # 70 g/un
                    ("MILHO-VERDE-CONSERVA", Decimal("20")),       # 20 g/un
                    ("BACON", Decimal("10")),             # 10 g/un
                    ("SALSINHA-DESIDRATADA", Decimal("1")),    # 1 g/un
                ],
            },
            {
                "ref": "cornet-chocolate",
                "name": "Cornet de Chocolate",
                "output_sku": "COC",
                "batch_size": Decimal("1"),
                "items": [
                    ("MASSA-BUTTER", Decimal("48")),      # 48 g/un
                    ("CREME-CHOCOLATE", Decimal("12")),   # 12 g/un
                ],
            },
            # ══ Seção 2b — fichas de MONTAGEM (modo "Na hora") ══════════════
            # Vigentes como qualquer ficha; o modo de produção diz que são
            # montadas na venda, nunca planejadas. A convenção dos
            # croques é do dono (P7): monsieur vai salada, madame vai ovo,
            # complet vai salada e ovo. O resto do croque é o da ficha da casa
            # (Croque / Tartine, Maysa 10/10/2022): pão CAMPAGNE fatiado fino,
            # bechamel, gouda ralado grosso (95% de aproveitamento), presunto e
            # parmesão ralado fino. ⚠️ A fatia é ~60 g (dono, 24/09) — A CONFIRMAR
            # na balança.
            #
            # A VENDA destes itens baixa o insumo da ficha (ADR-040, dono
            # 20/10/2026): o modo "Na hora" (`production_mode`) é o que a baixa,
            # o KDS e o planejamento leem. `is_active` é só vigente × arquivada.
            # Um nível só: o bechamel sai como bechamel. Cancelado antes de
            # preparar devolve; depois de preparado é perda.
            # `shop/services/made_to_order.py`.
            {
                # Ficha da casa: pão, prato, cebolas assadas, requeijão e o
                # queijo de acabamento — o parmesão «Precioso», da região, no
                # lugar do terreiro Atalaia da ficha antiga (dono, 24/09).
                "ref": "queijo-quente",
                "name": "Queijo-Quente",
                "output_sku": "QJQT",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"FORMA": "un"},
                "notes": {"FORMA": "110 g do pão de 350 g"},
                "items": [
                    ("FORMA", Decimal("0.314")),
                    ("REQUEIJAO-CORTE", Decimal("40")),
                    ("QUEIJO-PRATO", Decimal("36")),
                    ("RECHEIO-CEBOLAS-ASSADAS", Decimal("35")),
                    ("MANTEIGA-EXTRA-SEM-SAL", Decimal("10")),
                    ("QUEIJO-PARMESAO", Decimal("8")),
                ],
            },
            {
                "ref": "croque-monsieur",
                "name": "Croque Monsieur",
                "output_sku": "CQMO",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"CPG": "un"},
                "notes": {"CPG": "60 g: um quinto do pão de 300 g"},
                "items": [
                    ("CPG", Decimal("0.2")),      # a confirmar
                    ("MOLHO-BECHAMEL", Decimal("70")),
                    ("QUEIJO-GOUDA", Decimal("50"), Decimal("0.95")),
                    ("PRESUNTO-CASA", Decimal("50")),
                    ("QUEIJO-PARMESAO", Decimal("2")),
                    ("SALADA-DA-CASA", Decimal("80")),   # já com o vinagrete
                ],
            },
            {
                "ref": "croque-madame",
                "name": "Croque Madame",
                "output_sku": "CQMA",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"CPG": "un"},
                "notes": {"CPG": "60 g: um quinto do pão de 300 g"},
                "items": [
                    ("CPG", Decimal("0.2")),      # a confirmar
                    ("MOLHO-BECHAMEL", Decimal("70")),
                    ("QUEIJO-GOUDA", Decimal("50"), Decimal("0.95")),
                    ("PRESUNTO-CASA", Decimal("50")),
                    ("QUEIJO-PARMESAO", Decimal("2")),
                    ("OVO-CAIPIRA", Decimal("50"))    # o ovo do croque (dono, 29/12/2026)
                ],
            },
            {
                "ref": "croque-complet",
                "name": "Croque Complet",
                "output_sku": "CQCOM",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"CPG": "un"},
                "notes": {"CPG": "60 g: um quinto do pão de 300 g"},
                "items": [
                    ("CPG", Decimal("0.2")),      # a confirmar
                    ("MOLHO-BECHAMEL", Decimal("70")),
                    ("QUEIJO-GOUDA", Decimal("50"), Decimal("0.95")),
                    ("PRESUNTO-CASA", Decimal("50")),
                    ("QUEIJO-PARMESAO", Decimal("2")),
                    ("OVO-CAIPIRA", Decimal("50")),
                    ("SALADA-DA-CASA", Decimal("80")),   # já com o vinagrete
                ],
            },
            {
                # Ficha da casa: UMA Baguete Lanche inteira — massa ciabatta, não
                # a tradição (dono, 23/09) —, manteiga de wasabi em retângulos,
                # o presunto DA CASA dobrado e pepino cornichon fatiado.
                "ref": "jambon-beurre",
                "name": "Jambon-Beurre",
                "output_sku": "JB",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                # O pão entra por PEÇA (`units`): a montagem gasta uma baguete, e a
                # baixa e a expansão da ficha contam uma, não 230 gramas dela.
                "units": {"BGL": "un"},
                "notes": {"BGL": "o pão inteiro; antes a ficha dizia 230 g"},
                "assembly": True,
                "items": [
                    ("BGL", Decimal("1")),       # uma baguete lanche inteira
                    ("PRESUNTO-CASA", Decimal("85")),
                    ("MANTEIGA-WASABI", Decimal("30")),
                    ("PEPINO-CORNICHO-CONSERVA", Decimal("12")),
                ],
            },
            {
                # "melonpan + bola de sorvete de creme (peso a conferir)" (dono,
                # 21/11/2026). Montado na hora, como o Jambon-Beurre. O pão é o
                # melonpan da casa, não o shokupan que o cadastro dizia.
                "ref": "melon-iced-sando",
                "name": "Melon Iced Sando",
                "output_sku": "MELSA",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"MELON": "un"},
                "assembly": True,
                "items": [
                    ("MELON", Decimal("1")),            # um melonpan
                    ("SORVETE-CREME", Decimal("60")),   # uma bola
                ],
                "notes": {
                    "MELON": "Um melonpan; o peso por peça é o do cadastro do produto, a conferir",
                    "SORVETE-CREME": "Uma bola de sorvete de creme; 60 g provisórios, a conferir com o dono",
                },
            },
            {
                # "1 BN rende, em tese, 8. Nosso pain perdu é pequeno mesmo"
                # (dono, 26/08): a fatia é 1/8 do Nanterre assado (~26 g; a ficha
                # da casa diz 22 g). O resto é a ficha da casa: banhado no creme,
                # caramelo salgado (a porção dela é 25 g), manteiga para dourar,
                # chantilly e flor de sal. O açúcar e a canela do rascunho não
                # estão nela.
                "ref": "pain-perdu",
                "name": "Pain Perdu",
                "output_sku": "PERDU",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "units": {"BRNT": "un"},
                "notes": {"BRNT": "26 g do pão de 210 g"},
                "items": [
                    ("BRNT", Decimal("0.124")),
                    ("CREME-LEITE-OVOS", Decimal("65")),
                    ("MOLHO-CARAMELO", Decimal("25")),
                    ("NATA-FRESCA", Decimal("25")),     # chantilly
                    ("MANTEIGA-EXTRA-SEM-SAL", Decimal("10")),
                    ("FLOR-DE-SAL", Decimal("1")),
                ],
            },
            # ══ Seção 2b — fichas de BEBIDA (modo "Na hora") ═════════════════
            {
                "ref": "espresso",
                "name": "Espresso",
                "output_sku": "SP",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [("CAFE-ORFEU-CLASSICO", Decimal("18"))],
            },
            {
                "ref": "espresso-macchiato",
                "name": "Espresso Macchiato",
                "output_sku": "SPMC",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("21"))
                ],
            },
            {
                "ref": "cappuccino",
                "name": "Cappuccino",
                "output_sku": "CAP",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("155"))
                ],
            },
            {
                "ref": "mochaccino",
                "name": "Mochaccino",
                "output_sku": "CAPMO",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("155")),
                    ("CHOCOLATE-GOTAS-MEIOAMARGO", Decimal("20"))
                ],
            },
            {
                "ref": "mocha",
                "name": "Mocha",
                "output_sku": "MOCHA",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("185")),
                    ("CHOCOLATE-GOTAS-MEIOAMARGO", Decimal("25"))
                ],
            },
            {
                "ref": "caffe-latte",
                "name": "Caffè Latte",
                "output_sku": "CAFL",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("227"))
                ],
            },
            {
                "ref": "chocolate-quente",
                "name": "Chocolate Quente",
                "output_sku": "CHOQ",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("LEITE-INTEGRAL-A", Decimal("227")),
                    ("CHOCOLATE-GOTAS-MEIOAMARGO", Decimal("30"))
                ],
            },
            {
                "ref": "cha-camille",
                "name": "Chá Camille",
                "output_sku": "CHCAM",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-CAMILLE", Decimal("8")),
                    ("AGUA-FILTRADA", Decimal("400"))
                ],
            },
            {
                "ref": "cha-rouge",
                "name": "Chá Rouge",
                "output_sku": "CHROU",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-ROUGE", Decimal("8")),
                    ("AGUA-FILTRADA", Decimal("400"))
                ],
            },
            {
                "ref": "cha-sophie",
                "name": "Chá Sophie",
                "output_sku": "CHSOP",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-SOPHIE", Decimal("8")),
                    ("AGUA-FILTRADA", Decimal("400"))
                ],
            },
            {
                "ref": "cha-bleu",
                "name": "Chá Bleu",
                "output_sku": "CHBLU",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-BLEU", Decimal("8")),
                    ("AGUA-FILTRADA", Decimal("400"))
                ],
            },
            {
                "ref": "cha-hibisco",
                "name": "Chá Hibisco",
                "output_sku": "CHHIB",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-HIBISCO", Decimal("8")),
                    ("ACUCAR-CRISTAL", Decimal("15")),
                    ("AGUA-FILTRADA", Decimal("300"))
                ],
            },
            {
                "ref": "soft-chai-citrico",
                "name": "Soft Chai Cítrico",
                "output_sku": "SFTCH",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-CHAI", Decimal("8")),
                    ("LIMAO-SICILIANO", Decimal("20")),
                    ("ACUCAR-CRISTAL", Decimal("15")),
                    ("AGUA-FILTRADA", Decimal("250"))
                ],
            },
            {
                # ⚠️ Composição proposta — a pergunta 9 (como é o Vienna
                # gelado?) segue aberta com o dono.
                "ref": "vienna-gelado",
                "name": "Vienna",
                "output_sku": "VIEN",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CAFE-TAMURA-CHOCOMELO", Decimal("18")),
                    ("LEITE-INTEGRAL-A", Decimal("52")),
                    ("AGUA-FILTRADA", Decimal("200"))
                ],
            },
            {
                # A tônica comprada É insumo da bebida da casa (dono, P10) —
                # diferente da tônica de REVENDA, que o cardápio cortou.
                "ref": "cha-tonica-frutas-vermelhas",
                "name": "Chá Tônica Frutas Vermelhas",
                "output_sku": "CTFV",
                "batch_size": Decimal("1"),
                "production_mode": ProductionMode.MADE_TO_ORDER,
                "items": [
                    ("CHA-FRUTAS-VERMELHAS", Decimal("8")),
                    # ⅓ da lata de 350 ml por bebida (dono, 23/09) ≈ 115 g.
                    ("TONICA-ANTARCTICA", Decimal("115")),
                ],
            }
        ]

        # Perfil de insumo (valores aproximados por 100g). Alimenta
        # RecipeItem.meta e, via signal, materializa no PDP:
        # - nutrition → Product.nutrition_facts (soma) + ingredients_text (label);
        # - allergens + diet → Product.metadata.allergens/dietary_info (WP-7):
        #   alérgenos = união; vegano só se TODOS vegan; "sem X" se NENHUM tem X.
        # Ref: TACO / USDA simplificado — valores didáticos.
        #
        # `density_g_per_ml` é a ponte volume→massa dos líquidos: a ficha fala em
        # litro (unidade-base do insumo) e a nutrição precisa de grama. Sem ela o
        # item ficaria de fora da soma — ADR-024 (a ponte é declarada, nunca
        # deduzida) e shopman/shop/services/nutrition_from_recipe.py.
        #
        # O `label` é o que o cliente lê no texto de ingredientes. Ele também vira
        # `Material.name`, a não ser que o perfil traga `name` (o nome interno): "premium"
        # é o nome da casa para a Anaconda, não o que se diz ao cliente (DEV-2026-1705).
        # O nome não pode contradizer o SKU: a
        # Produção busca por um e lê o outro. A NOVARA-T55 se chamava "T65", a
        # ANACONDA-PREMIUM "T55" e o SAL-REFINADO "Sal marinho" (beta 05/11).
        # Trava: test_seed_catalog_coerente.py.
        INGREDIENT_PROFILES = {
            "FARINHA-NOVARA-T55":  {"label": "Farinha de trigo T55",   "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 364, "carbohydrates_g": 76, "sugars_g": 0.3, "proteins_g": 10, "total_fat_g": 1.0, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 2.7, "sodium_mg": 2}},
            "FARINHA-ANACONDA-PREMIUM":  {"name": "Farinha de trigo premium", "label": "Farinha de trigo",   "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 364, "carbohydrates_g": 76, "sugars_g": 0.3, "proteins_g": 10, "total_fat_g": 1.0, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 2.7, "sodium_mg": 2}},
            "FARINHA-BAGATELLE-T45":  {"label": "Farinha de trigo T45",   "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 364, "carbohydrates_g": 76, "sugars_g": 0.3, "proteins_g": 10, "total_fat_g": 1.0, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 2.7, "sodium_mg": 2}},
            "FARINHA-INTEGRAL-ORGANICA":  {"label": "Farinha de trigo integral", "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 340, "carbohydrates_g": 72, "sugars_g": 0.4, "proteins_g": 13, "total_fat_g": 2.5, "saturated_fat_g": 0.4, "trans_fat_g": 0, "fiber_g": 10.7, "sodium_mg": 2}},
            "FARINHA-CENTEIO-INTEGRAL-ORGANICA":      {"label": "Farinha de centeio",     "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 338, "carbohydrates_g": 76, "sugars_g": 1.0, "proteins_g": 10, "total_fat_g": 1.7, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 15.0, "sodium_mg": 2}},
            "AGUA-FILTRADA": {"label": "Água filtrada",         "allergens": [], "diet": "vegan", "density_g_per_ml": 1.0, "nutrition": {"energy_kcal": 0,   "carbohydrates_g": 0,  "sugars_g": 0,   "proteins_g": 0,  "total_fat_g": 0,   "saturated_fat_g": 0,   "trans_fat_g": 0, "fiber_g": 0,    "sodium_mg": 0}},
            "LEVAIN-LIQUIDO": {"label": "Fermento natural (levain)", "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 220, "carbohydrates_g": 45, "sugars_g": 0.5, "proteins_g": 7,  "total_fat_g": 0.5, "saturated_fat_g": 0.1, "trans_fat_g": 0, "fiber_g": 1.8,  "sodium_mg": 5}},
            "FERMENTO-BIOLOGICO-FRESCO": {"label": "Fermento biológico",     "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 105, "carbohydrates_g": 12, "sugars_g": 0,   "proteins_g": 13, "total_fat_g": 1.5, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 8.1,  "sodium_mg": 30}},
            "SAL-REFINADO":          {"label": "Sal refinado",            "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 0,   "carbohydrates_g": 0,  "sugars_g": 0,   "proteins_g": 0,  "total_fat_g": 0,   "saturated_fat_g": 0,   "trans_fat_g": 0, "fiber_g": 0,    "sodium_mg": 38758}},
            "ACUCAR-CRISTAL":       {"label": "Açúcar",                 "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 387, "carbohydrates_g": 100, "sugars_g": 100, "proteins_g": 0, "total_fat_g": 0,   "saturated_fat_g": 0,   "trans_fat_g": 0, "fiber_g": 0,    "sodium_mg": 1}},
            "MANTEIGA-PRESIDENT-SEM-SAL":  {"label": "Manteiga francesa",      "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 717, "carbohydrates_g": 0.1, "sugars_g": 0.1, "proteins_g": 0.9, "total_fat_g": 81, "saturated_fat_g": 51,  "trans_fat_g": 3.3, "fiber_g": 0,  "sodium_mg": 11}},
            "LEITE-INTEGRAL-A":        {"label": "Leite integral",         "allergens": ["leite"], "diet": "vegetarian", "density_g_per_ml": 1.03, "nutrition": {"energy_kcal": 61,  "carbohydrates_g": 4.8, "sugars_g": 4.8, "proteins_g": 3.2, "total_fat_g": 3.3, "saturated_fat_g": 1.9, "trans_fat_g": 0.1, "fiber_g": 0,  "sodium_mg": 40}},
            "OVOS":         {"label": "Ovos",                   "allergens": ["ovos"], "diet": "vegetarian", "nutrition": {"energy_kcal": 155, "carbohydrates_g": 1.1, "sugars_g": 1.1, "proteins_g": 13,  "total_fat_g": 11,  "saturated_fat_g": 3.3, "trans_fat_g": 0,   "fiber_g": 0,  "sodium_mg": 124}},
            # O do croque. O cliente lê só "Ovos": o dono disse "normalmente" (29/12/2026).
            "OVO-CAIPIRA":  {"name": "Ovo caipira vermelho", "label": "Ovos",                   "allergens": ["ovos"], "diet": "vegetarian", "nutrition": {"energy_kcal": 155, "carbohydrates_g": 1.1, "sugars_g": 1.1, "proteins_g": 13,  "total_fat_g": 11,  "saturated_fat_g": 3.3, "trans_fat_g": 0,   "fiber_g": 0,  "sodium_mg": 124}},
            "AZEITE-EXTRAVIRGEM":       {"label": "Azeite extra virgem",    "allergens": [], "diet": "vegan", "density_g_per_ml": 0.91, "nutrition": {"energy_kcal": 884, "carbohydrates_g": 0,   "sugars_g": 0,   "proteins_g": 0,  "total_fat_g": 100, "saturated_fat_g": 14,  "trans_fat_g": 0,   "fiber_g": 0,  "sodium_mg": 2}},
            "MALTE-EXTRATO":        {"label": "Malte",                  "allergens": ["glúten"], "diet": "vegan", "nutrition": {"energy_kcal": 360, "carbohydrates_g": 78, "sugars_g": 60,  "proteins_g": 10, "total_fat_g": 1.8, "saturated_fat_g": 0.3, "trans_fat_g": 0,   "fiber_g": 7,  "sodium_mg": 23}},
            "CHOCOLATE-GOTAS-MEIOAMARGO": {"label": "Gotas de chocolate meio amargo",   "allergens": ["soja"], "allergens_note": "Soja por precaução: rótulo não lido, a confirmar.", "diet": "vegan", "nutrition": {"energy_kcal": 598, "carbohydrates_g": 46, "sugars_g": 24,  "proteins_g": 7.8, "total_fat_g": 43, "saturated_fat_g": 24,  "trans_fat_g": 0,   "fiber_g": 11, "sodium_mg": 20}},
            "CEBOLA-ROXA":  {"label": "Cebola roxa",            "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 40,  "carbohydrates_g": 9,   "sugars_g": 4.2, "proteins_g": 1.1, "total_fat_g": 0.1, "saturated_fat_g": 0,   "trans_fat_g": 0,   "fiber_g": 1.7, "sodium_mg": 4}},
            "AZEITONA-AZAPA":     {"label": "Azeitona azapa",       "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 115, "carbohydrates_g": 6.3, "sugars_g": 0,   "proteins_g": 0.8, "total_fat_g": 10.7, "saturated_fat_g": 1.4, "trans_fat_g": 0,  "fiber_g": 3.2, "sodium_mg": 735}},
            "ALECRIM-FRESCO":      {"label": "Alecrim",                "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 131, "carbohydrates_g": 21, "sugars_g": 0,   "proteins_g": 3.3, "total_fat_g": 5.9, "saturated_fat_g": 2.8, "trans_fat_g": 0,   "fiber_g": 14, "sodium_mg": 26}},
            "GERGELIM":     {"label": "Gergelim",               "allergens": ["gergelim"], "diet": "vegan", "nutrition": {"energy_kcal": 573, "carbohydrates_g": 23, "sugars_g": 0.3, "proteins_g": 18,  "total_fat_g": 50, "saturated_fat_g": 7,   "trans_fat_g": 0,   "fiber_g": 12, "sodium_mg": 11}},
            "MACA-FUJI":         {"label": "Maçã",                   "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 52,  "carbohydrates_g": 14, "sugars_g": 10,  "proteins_g": 0.3, "total_fat_g": 0.2, "saturated_fat_g": 0,   "trans_fat_g": 0,   "fiber_g": 2.4, "sodium_mg": 1}},
            "CANELA-PO":       {"label": "Canela",                 "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 247, "carbohydrates_g": 81, "sugars_g": 2.2, "proteins_g": 4,   "total_fat_g": 1.2, "saturated_fat_g": 0.3, "trans_fat_g": 0,   "fiber_g": 53, "sodium_mg": 10}},
            "LIMAO-SICILIANO":        {"label": "Limão siciliano",                  "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 29,  "carbohydrates_g": 9,  "sugars_g": 2.5, "proteins_g": 1.1, "total_fat_g": 0.3, "saturated_fat_g": 0,   "trans_fat_g": 0,   "fiber_g": 2.8, "sodium_mg": 2}},
            # ── Seção 2b (dono, 26/08): insumos dos salgados, montados e bebidas ──
            # Fornecedores reais na Seção 3: Deleite, President, JR Ovos, São
            # Martinho, Strass, Embramex, France Panificação, Paullinia, Luglio,
            # Alto Alegre. Nutrição: TACO/USDA simplificado, valores didáticos.
            "PRESUNTO-CASA": {"label": "Presunto da casa (jambon blanc)", "allergens": [], "diet": "animal", "nutrition": {"energy_kcal": 145, "carbohydrates_g": 1.5, "sugars_g": 1.0, "proteins_g": 21, "total_fat_g": 6, "saturated_fat_g": 2.1, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1200}},
            "PRESUNTO-DEFUMADO": {"label": "Presunto defumado", "allergens": [], "diet": "animal", "nutrition": {"energy_kcal": 160, "carbohydrates_g": 1.5, "sugars_g": 1.0, "proteins_g": 20, "total_fat_g": 8, "saturated_fat_g": 2.8, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1300}},
            "QUEIJO-MINAS-PADRAO": {"label": "Queijo minas padrão", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 320, "carbohydrates_g": 3.0, "sugars_g": 1.5, "proteins_g": 21, "total_fat_g": 25, "saturated_fat_g": 15, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 580}},
            "QUEIJO-COLONIAL": {"label": "Queijo colonial", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 360, "carbohydrates_g": 2.5, "sugars_g": 1.0, "proteins_g": 24, "total_fat_g": 29, "saturated_fat_g": 18, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 620}},
            "QUEIJO-PRATO": {"label": "Queijo prato", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 360, "carbohydrates_g": 1.9, "sugars_g": 1.0, "proteins_g": 23, "total_fat_g": 29, "saturated_fat_g": 17, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 580}},
            "QUEIJO-PARMESAO": {"label": "Queijo parmesão", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 453, "carbohydrates_g": 1.7, "sugars_g": 0.8, "proteins_g": 36, "total_fat_g": 34, "saturated_fat_g": 20, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1200}},
            "QUEIJO-GOUDA": {"label": "Queijo gouda", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 413, "carbohydrates_g": 0.4, "sugars_g": 0.4, "proteins_g": 30, "total_fat_g": 32, "saturated_fat_g": 19, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 714}},
            "REQUEIJAO-CORTE": {"label": "Requeijão de corte artesanal", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 260, "carbohydrates_g": 3.0, "sugars_g": 2.5, "proteins_g": 12, "total_fat_g": 22, "saturated_fat_g": 14, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 520}},
            "SALSICHA-VIENNA": {"label": "Salsicha vienna artesanal", "allergens": [], "diet": "animal", "nutrition": {"energy_kcal": 290, "carbohydrates_g": 2.5, "sugars_g": 1.0, "proteins_g": 13, "total_fat_g": 25, "saturated_fat_g": 9, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1050}},
            # Sassami (filé interno do peito), não sobrecoxa — dono, 24/09/2026.
            "FRANGO": {"label": "Frango (sassami)", "allergens": [], "diet": "animal", "nutrition": {"energy_kcal": 120, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 23, "total_fat_g": 2.6, "saturated_fat_g": 0.6, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 65}},
            "MILHO-VERDE-CONSERVA": {"label": "Milho verde em conserva", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 98, "carbohydrates_g": 17, "sugars_g": 3.0, "proteins_g": 3.2, "total_fat_g": 2.4, "saturated_fat_g": 0.4, "trans_fat_g": 0, "fiber_g": 4.6, "sodium_mg": 230}},
            "BACON": {"label": "Bacon fatiado fino", "allergens": [], "diet": "animal", "nutrition": {"energy_kcal": 541, "carbohydrates_g": 1.4, "sugars_g": 0, "proteins_g": 37, "total_fat_g": 42, "saturated_fat_g": 14, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1717}},
            "SALSINHA-DESIDRATADA": {"label": "Salsinha desidratada", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 292, "carbohydrates_g": 51, "sugars_g": 7.3, "proteins_g": 27, "total_fat_g": 5.5, "saturated_fat_g": 1.4, "trans_fat_g": 0, "fiber_g": 30, "sodium_mg": 452}},
            "TOMILHO-FRESCO": {"label": "Tomilho fresco", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 101, "carbohydrates_g": 24, "sugars_g": 0, "proteins_g": 5.6, "total_fat_g": 1.7, "saturated_fat_g": 0.5, "trans_fat_g": 0, "fiber_g": 14, "sodium_mg": 9}},
            "PASSAS": {"label": "Uvas-passas", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 299, "carbohydrates_g": 79, "sugars_g": 59, "proteins_g": 3.1, "total_fat_g": 0.5, "saturated_fat_g": 0.1, "trans_fat_g": 0, "fiber_g": 3.7, "sodium_mg": 11}},
            # O recheio do Campagne Passas & Castanhas e a bola do Melon Iced Sando
            # (dono, 21/11/2026, #2925). Comprados; fornecedor ainda não declarado.
            # Nutrição por 100 g do USDA FoodData Central (SR Legacy), sem gordura
            # trans declarada (0): castanha de caju = "Nuts, cashew nuts, raw"
            # (FDC 170162, NDB 12087); castanha-do-brasil = "Nuts, brazilnuts,
            # dried, unblanched" (FDC 170569, NDB 12078); sorvete de creme = "Ice
            # creams, vanilla" (FDC 167575, NDB 19095).
            "CASTANHA-CAJU": {"label": "Castanha de caju", "allergens": ["castanha-de-caju"], "diet": "vegan", "nutrition": {"energy_kcal": 553, "carbohydrates_g": 30.19, "sugars_g": 5.91, "proteins_g": 18.22, "total_fat_g": 43.85, "saturated_fat_g": 7.783, "trans_fat_g": 0, "fiber_g": 3.3, "sodium_mg": 12}},
            "CASTANHA-DO-PARA": {"label": "Castanha-do-brasil", "allergens": ["castanha-do-brasil"], "diet": "vegan", "nutrition": {"energy_kcal": 659, "carbohydrates_g": 11.74, "sugars_g": 2.33, "proteins_g": 14.32, "total_fat_g": 67.1, "saturated_fat_g": 16.134, "trans_fat_g": 0, "fiber_g": 7.5, "sodium_mg": 3}},
            "SORVETE-CREME": {"label": "Sorvete de creme", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 207, "carbohydrates_g": 23.6, "sugars_g": 21.22, "proteins_g": 3.5, "total_fat_g": 11.0, "saturated_fat_g": 6.79, "trans_fat_g": 0, "fiber_g": 0.7, "sodium_mg": 80}},
            # Ao LEITE: o nome diz, e o rótulo tem de dizer também (dono, 24/09). Este
            # perfil vinha como "vegan" e sem alérgeno, herdado do genérico
            # "gotas de chocolate" — o rótulo do Brioche Chocolat só não mentia
            # porque a massa brioche já declara leite pela manteiga.
            "CHOCOLATE-GOTAS-AOLEITE": {"label": "Gotas de chocolate ao leite", "allergens": ["leite", "soja"], "allergens_note": "Soja por precaução: rótulo não lido, a confirmar.", "diet": "vegetarian", "nutrition": {"energy_kcal": 480, "carbohydrates_g": 60, "sugars_g": 47, "proteins_g": 4.2, "total_fat_g": 24, "saturated_fat_g": 14, "trans_fat_g": 0, "fiber_g": 6, "sodium_mg": 11}},
            "CHOCOLATE-BATON-MEIOAMARGO": {"label": "Bâton de chocolate meio amargo", "allergens": ["soja"], "allergens_note": "Soja por precaução: rótulo não lido, a confirmar.", "diet": "vegan", "nutrition": {"energy_kcal": 540, "carbohydrates_g": 57, "sugars_g": 45, "proteins_g": 5.0, "total_fat_g": 32, "saturated_fat_g": 19, "trans_fat_g": 0, "fiber_g": 7, "sodium_mg": 15}},
            "BAUNILHA-EXTRATO-NATURAL": {"label": "Baunilha (fava/pasta)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 288, "carbohydrates_g": 13, "sugars_g": 13, "proteins_g": 0.1, "total_fat_g": 0.1, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 9}},
            "NATA-FRESCA": {"label": "Creme de leite fresco", "allergens": ["leite"], "diet": "vegetarian", "density_g_per_ml": 1.01, "nutrition": {"energy_kcal": 292, "carbohydrates_g": 3.7, "sugars_g": 3.0, "proteins_g": 2.6, "total_fat_g": 30, "saturated_fat_g": 19, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 27}},
            # São DOIS cafés, e o `CAFE-GRAO` genérico escondia isso (dono,
            # 24/09/2026): o Orfeu Clássico fica no espresso puro e o Chocomelo
            # da Tamura nas seis bebidas com leite. Mesma nutrição — é café
            # torrado dos dois lados; o que difere é o blend e de quem se compra.
            "CAFE-ORFEU-CLASSICO": {"label": "Café Orfeu Clássico em grão", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 2, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0.3, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 2}},
            "CAFE-TAMURA-CHOCOMELO": {"label": "Café Tamura Chocomelo em grão", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 2, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0.3, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 2}},
            "CHA-CAMILLE": {"label": "Blend Camille (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-ROUGE": {"label": "Blend Rouge (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-SOPHIE": {"label": "Blend Sophie (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-BLEU": {"label": "Blend Bleu (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-HIBISCO": {"label": "Blend hibisco (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-CHAI": {"label": "Blend chai (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "CHA-FRUTAS-VERMELHAS": {"label": "Blend frutas vermelhas (folhas)", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 1, "carbohydrates_g": 0.2, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "TONICA-ANTARCTICA": {"label": "Água tônica", "allergens": [], "diet": "vegan", "density_g_per_ml": 1.0, "nutrition": {"energy_kcal": 34, "carbohydrates_g": 8.8, "sugars_g": 8.8, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 12}},
            "SAL-GROSSO": {"label": "Sal grosso", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 0, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 38758}},
            "ALFACE-AMERICANA": {"label": "Alface americana", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 14, "carbohydrates_g": 3.0, "sugars_g": 2.0, "proteins_g": 0.9, "total_fat_g": 0.1, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.2, "sodium_mg": 10}},
            "ALFACE-ROXA": {"label": "Alface roxa", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 16, "carbohydrates_g": 3.3, "sugars_g": 1.9, "proteins_g": 1.3, "total_fat_g": 0.2, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.9, "sodium_mg": 25}},
            "RUCULA": {"label": "Rúcula", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 25, "carbohydrates_g": 3.7, "sugars_g": 2.1, "proteins_g": 2.6, "total_fat_g": 0.7, "saturated_fat_g": 0.1, "trans_fat_g": 0, "fiber_g": 1.6, "sodium_mg": 27}},
            # Insumo de food service, não a mostarda de prateleira (dele,
            # 22/09/2026): Beaufor Dijon, balde de 1 kg, melhor preço que a
            # Maille. Substituiu o `MT` na ficha do Vinagrete à Francesa.
            "MOSTARDA-DIJON": {"label": "Mostarda Dijon Beaufor (balde 1 kg)", "allergens": ["mostarda"], "diet": "vegan", "nutrition": {"energy_kcal": 66, "carbohydrates_g": 5.8, "sugars_g": 2.3, "proteins_g": 4.4, "total_fat_g": 3.3, "saturated_fat_g": 0.2, "trans_fat_g": 0, "fiber_g": 4.0, "sodium_mg": 2360}},
            "TOMATE-CEREJA": {"label": "Tomatinho cereja", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 18, "carbohydrates_g": 3.9, "sugars_g": 2.6, "proteins_g": 0.9, "total_fat_g": 0.2, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.2, "sodium_mg": 5}},
            # ── Insumos que as fichas REAIS da casa usam (Ficha Técnica - Maysa,
            # 23/09/2026) e a lista não tinha. Nome, unidade e marca vêm da aba
            # `Insumos` da planilha viva; nutrição TACO/USDA simplificada, como
            # o resto desta tabela. Alérgeno falha FECHADO: sulfito no vinho e
            # no vinagre, soja no óleo de soja, e a pimenta-do-reino que a casa
            # declara por decisão do dono (ALERGENOS_CANONICOS).
            "CEBOLA-BRANCA": {"label": "Cebola branca", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 40, "carbohydrates_g": 9.3, "sugars_g": 4.2, "proteins_g": 1.1, "total_fat_g": 0.1, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.7, "sodium_mg": 4}},
            "ACUCAR-REFINADO": {"label": "Açúcar refinado", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 387, "carbohydrates_g": 100, "sugars_g": 100, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 1}},
            "AMIDO-MILHO": {"label": "Amido de milho", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 381, "carbohydrates_g": 91, "sugars_g": 0, "proteins_g": 0.3, "total_fat_g": 0.1, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0.9, "sodium_mg": 9}},
            "LIMAO-TAHITI": {"label": "Limão taiti", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 30, "carbohydrates_g": 10.5, "sugars_g": 1.7, "proteins_g": 0.7, "total_fat_g": 0.2, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 2.8, "sodium_mg": 2}},
            "MANTEIGA-EXTRA-SEM-SAL": {"label": "Manteiga extra sem sal Batavo", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 717, "carbohydrates_g": 0.1, "sugars_g": 0.1, "proteins_g": 0.9, "total_fat_g": 81, "saturated_fat_g": 51, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 11}},
            "VINHO-BRANCO-SECO": {"label": "Vinho branco seco", "allergens": ["sulfitos"], "diet": "vegetarian", "nutrition": {"energy_kcal": 82, "carbohydrates_g": 2.6, "sugars_g": 1.0, "proteins_g": 0.1, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 5}},
            "VINAGRE-VINHO-TINTO": {"label": "Vinagre de vinho tinto", "allergens": ["sulfitos"], "diet": "vegan", "nutrition": {"energy_kcal": 19, "carbohydrates_g": 0.3, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 8}},
            "LOURO": {"label": "Louro em folha", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 313, "carbohydrates_g": 75, "sugars_g": 0, "proteins_g": 7.6, "total_fat_g": 8.4, "saturated_fat_g": 2.3, "trans_fat_g": 0, "fiber_g": 26, "sodium_mg": 23}},
            "OLEO-GIRASSOL": {"label": "Óleo de girassol", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 884, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 100, "saturated_fat_g": 10, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 0}},
            "OLEO-SOJA": {"label": "Óleo de soja", "allergens": ["soja"], "diet": "vegan", "nutrition": {"energy_kcal": 884, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 100, "saturated_fat_g": 15.6, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 0}},
            "PIMENTA-PRETA": {"label": "Pimenta-do-reino preta em grão", "allergens": ["pimenta-do-reino"], "diet": "vegan", "nutrition": {"energy_kcal": 251, "carbohydrates_g": 64, "sugars_g": 0.6, "proteins_g": 10, "total_fat_g": 3.3, "saturated_fat_g": 1.4, "trans_fat_g": 0, "fiber_g": 25, "sodium_mg": 20}},
            "TOMATE": {"label": "Tomate", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 18, "carbohydrates_g": 3.9, "sugars_g": 2.6, "proteins_g": 0.9, "total_fat_g": 0.2, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.2, "sodium_mg": 5}},
            "COLORAU": {"label": "Colorau", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 351, "carbohydrates_g": 70, "sugars_g": 2, "proteins_g": 8, "total_fat_g": 5, "saturated_fat_g": 1, "trans_fat_g": 0, "fiber_g": 20, "sodium_mg": 30}},
            "MANTEIGA-PRESIDENT-COM-SAL": {"label": "Manteiga President com sal", "allergens": ["leite"], "diet": "vegetarian", "nutrition": {"energy_kcal": 717, "carbohydrates_g": 0.1, "sugars_g": 0.1, "proteins_g": 0.9, "total_fat_g": 81, "saturated_fat_g": 51, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 643}},
            "WASABI": {"label": "Wasabi em pasta", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 292, "carbohydrates_g": 46, "sugars_g": 23, "proteins_g": 2.7, "total_fat_g": 11, "saturated_fat_g": 1.2, "trans_fat_g": 0, "fiber_g": 6, "sodium_mg": 2400}},
            "PEPINO-CORNICHO-CONSERVA": {"label": "Pepino cornichon em conserva", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 12, "carbohydrates_g": 2.3, "sugars_g": 1.1, "proteins_g": 0.5, "total_fat_g": 0.2, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 1.0, "sodium_mg": 900}},
            "FLOR-DE-SAL": {"label": "Flor de sal", "allergens": [], "diet": "vegan", "nutrition": {"energy_kcal": 0, "carbohydrates_g": 0, "sugars_g": 0, "proteins_g": 0, "total_fat_g": 0, "saturated_fat_g": 0, "trans_fat_g": 0, "fiber_g": 0, "sodium_mg": 38000}},
        }

        # Buyman Material master — os insumos viram Material first-class (sku sem
        # prefixo; identidade própria, não Product). unit + shelf-life conforme a
        # tabela aprovada em docs/plans/completed/BUYMAN-PROCUREMENT-PLAN.md (todos frescos
        # mesmo). sku → (unit, shelf_life_days|None); None = não perecível.
        #
        # ⚠️ O SKU é um namespace só, dividido com o catálogo vendável: nomes
        # iguais fariam a venda e o consumo dividirem o mesmo quant no ledger —
        # ver shopman/shop/services/sku_namespace.py.
        #
        # A água do filtro se chama `AGUA-FILTRADA` porque `AGUA` já foi a
        # garrafa que se vende no balcão. A garrafa saiu desse código no rename
        # do catálogo (hoje é `AGUA-MINERAL-PRATA-310`), e em 23/09/2026 ele
        # decidiu que mesmo assim o insumo FICA como está: "Agua pode ser
        # AGUA-FILTRADA mesmo ok".
        from shopman.buyman.models import Material, Supplier

        # ── Fornecedores reais da casa (dono, 26/08) ─────────────────────────
        # Sem preço: custo por par (SupplierMaterialCost) espera a revisão de
        # preços/custos — cadastrar custo inventado alimentaria o custeio com
        # mentira. O vínculo insumo→fornecedor vai em Material.metadata
        # (supplier/brand/alt_suppliers — ver docs/reference/data-schemas.md).
        SUPPLIERS = {
            "deleite": "Deleite",
            "president": "President",
            "jr-ovos": "JR Ovos",
            "sao-martinho": "São Martinho",
            "strass": "Strass",
            "embramex": "Embramex",
            "france-panificacao": "France Panificação",
            "paullinia": "Paullinia",
            "anaconda": "Anaconda",
            "espaco-gastronomico": "Espaço Gastronômico",
            "alto-alegre": "Alto Alegre",
            # Direto do produtor, sem distribuidor (dono, 24/09/2026) — ao
            # contrário do Chocomelo, que vem pela Tamura.
            "orfeu": "Orfeu Cafés Especiais",
            "tamura": "INDUSTRIA E COMERCIO DE PRODUTOS ALIMENTICIOS TAMURA LTDA",
        }
        for ref, nome in SUPPLIERS.items():
            Supplier.objects.update_or_create(ref=ref, defaults={"name": nome, "is_active": True})
        self.stdout.write(f"  ✅ {len(SUPPLIERS)} fornecedores")

        # insumo → (fornecedor, marca, alternativos). O que não está aqui ou é
        # produção própria ou o dono ainda não declarou fornecedor.
        SUPPLIER_BY_MATERIAL = {
            "LEITE-INTEGRAL-A": ("deleite", "Leite A integral Deleite", []),
            "MANTEIGA-PRESIDENT-SEM-SAL": ("president", "President", []),
            "MANTEIGA-PRESIDENT-COM-SAL": ("president", "President", []),
            # Pasta S&B — o pó foi testado em 30/08/2023 e reprovado por ele.
            "WASABI": (None, "S&B", []),
            "OVOS": ("jr-ovos", "JR Ovos", []),
            "BACON": ("sao-martinho", "São Martinho", []),
            "SALSICHA-VIENNA": ("strass", "Strass", []),
            "PRESUNTO-DEFUMADO": ("strass", "Strass", []),
            "FARINHA-NOVARA-T55": ("embramex", "Novara/Pasini", ["anaconda"]),
            "FARINHA-ANACONDA-PREMIUM": ("embramex", "Novara/Pasini", ["anaconda"]),
            "FARINHA-BAGATELLE-T45": ("france-panificacao", "Foricher", []),
            "FARINHA-INTEGRAL-ORGANICA": ("paullinia", "Integral orgânica Paullinia", []),
            "FARINHA-CENTEIO-INTEGRAL-ORGANICA": ("paullinia", "Centeio orgânico Paullinia", []),
            "AZEITE-EXTRAVIRGEM": ("espaco-gastronomico", "Luglio", []),
            "ACUCAR-CRISTAL": ("alto-alegre", "Alto Alegre", []),
            "ACUCAR-REFINADO": ("alto-alegre", "Alto Alegre", []),
            # A manteiga extra é a Batavo (dono, 24/09); a President sem sal fica
            # com o folhado e o brioche. Fornecedor ainda não declarado.
            "MANTEIGA-EXTRA-SEM-SAL": (None, "Batavo", []),
            "CAFE-ORFEU-CLASSICO": ("orfeu", "Orfeu Clássico", []),
            "CAFE-TAMURA-CHOCOMELO": ("tamura", "Chocomelo", []),
            # «Precioso», premiado, produzido na região (dono, 24/09/2026).
            "QUEIJO-PARMESAO": (None, "Precioso", []),
            # SAL-REFINADO: sem marca fixa (dono) — sem vínculo de propósito.
        }

        # A unidade aqui é a UNIDADE-BASE: aquela em que o livro conta o insumo no
        # momento da verdade (ADR-024 §Regra 1). Ovo e limão entram por peso porque
        # é assim que a produção os usa — "0,300 de OVOS" é 300 g de ovo, e a
        # anotação "≈ 6 ovos" é derivada na tela de mise-en-place, nunca gravada.
        # Canela e alecrim também são pesados: base kg, e a precisão de custo é
        # problema do eixo de compra, não da unidade-base.
        #
        # Os líquidos da casa (água, leite, azeite, creme de leite) também contam
        # em kg desde o WP-BASE-UNIT-LIQUIDS-KG: a bancada os PESA, e é isso que a
        # R1 pergunta. A ponte da densidade saiu da produção diária e foi para o
        # recebimento, como uma MaterialConversion "litros" declarada abaixo.
        material_attrs = {
            "FARINHA-NOVARA-T55": ("g", 180), "FARINHA-ANACONDA-PREMIUM": ("g", 180),
            "FARINHA-BAGATELLE-T45": ("g", 180), "FARINHA-INTEGRAL-ORGANICA": ("g", 120),
            "FARINHA-CENTEIO-INTEGRAL-ORGANICA": ("g", 120), "MALTE-EXTRATO": ("g", 365),
            "ACUCAR-CRISTAL": ("g", None), "SAL-REFINADO": ("g", None), "GERGELIM": ("g", 180),
            "AGUA-FILTRADA": ("g", None), "LEITE-INTEGRAL-A": ("g", 7), "AZEITE-EXTRAVIRGEM": ("g", 540),
            "LEVAIN-LIQUIDO": ("g", 7), "FERMENTO-BIOLOGICO-FRESCO": ("g", 14),
            "MANTEIGA-PRESIDENT-SEM-SAL": ("g", 60), "OVOS": ("g", 28), "OVO-CAIPIRA": ("g", 28),
            "CHOCOLATE-GOTAS-MEIOAMARGO": ("g", 365), "AZEITONA-AZAPA": ("g", 180),
            "CEBOLA-ROXA": ("g", 30), "MACA-FUJI": ("g", 30), "LIMAO-SICILIANO": ("g", 21),
            "CANELA-PO": ("g", 365), "ALECRIM-FRESCO": ("g", 14),
            # Seção 2b (dono, 26/08)
            "PRESUNTO-CASA": ("g", 30), "PRESUNTO-DEFUMADO": ("g", 30),
            "QUEIJO-MINAS-PADRAO": ("g", 30), "QUEIJO-COLONIAL": ("g", 30),
            "QUEIJO-PRATO": ("g", 30), "QUEIJO-PARMESAO": ("g", 180),
            "QUEIJO-GOUDA": ("g", 60), "REQUEIJAO-CORTE": ("g", 30),
            "SALSICHA-VIENNA": ("g", 20), "FRANGO": ("g", 3),
            "MILHO-VERDE-CONSERVA": ("g", 365), "BACON": ("g", 15),
            "SALSINHA-DESIDRATADA": ("g", 365), "TOMILHO-FRESCO": ("g", 14),
            "PASSAS": ("g", 365), "CHOCOLATE-GOTAS-AOLEITE": ("g", 365),
            "CASTANHA-CAJU": ("g", 180), "CASTANHA-DO-PARA": ("g", 180), "SORVETE-CREME": ("g", 90),
            "CHOCOLATE-BATON-MEIOAMARGO": ("g", 365), "BAUNILHA-EXTRATO-NATURAL": ("g", 365),
            "NATA-FRESCA": ("g", 10),
            "CAFE-ORFEU-CLASSICO": ("g", 90), "CAFE-TAMURA-CHOCOMELO": ("g", 90),
            "CHA-CAMILLE": ("g", 365), "CHA-ROUGE": ("g", 365),
            "CHA-SOPHIE": ("g", 365), "CHA-BLEU": ("g", 365),
            "CHA-HIBISCO": ("g", 365), "CHA-CHAI": ("g", 365),
            "CHA-FRUTAS-VERMELHAS": ("g", 365),
            "TONICA-ANTARCTICA": ("g", 365), "SAL-GROSSO": ("g", None),
            "ALFACE-AMERICANA": ("g", 5), "ALFACE-ROXA": ("g", 5),
            "RUCULA": ("g", 5), "TOMATE-CEREJA": ("g", 7),
            # Sem validade: a Dijon industrializada não é fresca. A embalagem de
            # 1 kg é eixo de COMPRA (MaterialConversion), não unidade-base.
            "MOSTARDA-DIJON": ("g", None),
            # Fichas reais da casa (F2 do WP-FICHAS-REAIS-DA-CASA)
            "CEBOLA-BRANCA": ("g", 30), "TOMATE": ("g", 7), "LIMAO-TAHITI": ("g", 21),
            "LOURO": ("g", 180), "ACUCAR-REFINADO": ("g", None), "AMIDO-MILHO": ("g", 365),
            "MANTEIGA-EXTRA-SEM-SAL": ("g", 60), "VINHO-BRANCO-SECO": ("g", 365),
            "VINAGRE-VINHO-TINTO": ("g", None), "OLEO-GIRASSOL": ("g", 365),
            "OLEO-SOJA": ("g", 365), "PIMENTA-PRETA": ("g", 365), "COLORAU": ("g", 365),
            "MANTEIGA-PRESIDENT-COM-SAL": ("g", 60), "WASABI": ("g", 365),
            "PEPINO-CORNICHO-CONSERVA": ("g", 365), "FLOR-DE-SAL": ("g", None),
        }
        from config.management.commands.apply_fiscal_ncm import MATERIAL_NCM

        material_ncm = {sku: ncm for sku, ncm, _source in MATERIAL_NCM}
        for sku, profile in INGREDIENT_PROFILES.items():
            unit, shelf = material_attrs.get(sku, ("un", None))
            metadata = {k: v for k, v in profile.items() if k != "name" and (k != "label" or "name" in profile)}
            fornecedor = SUPPLIER_BY_MATERIAL.get(sku)
            if fornecedor:
                supplier_ref, marca, alternativos = fornecedor
                if supplier_ref:
                    metadata["supplier"] = supplier_ref
                metadata["brand"] = marca
                if alternativos:
                    metadata["alt_suppliers"] = alternativos
            elif sku == "PRESUNTO-CASA":
                metadata["supplier_note"] = "produção própria (jambon blanc da casa)"
            if sku in material_ncm:
                metadata["ncm"] = material_ncm[sku]
            if sku in ("AGUA-FILTRADA", "LEVAIN-LIQUIDO"):
                metadata["uncounted"] = True  # nem se compra nem se conta: não falta e custa zero
            Material.objects.update_or_create(
                sku=sku,
                defaults={
                    "name": profile.get("name") or profile.get("label", sku),
                    "unit": unit,
                    "shelf_life_days": shelf,
                    "metadata": metadata,
                },
            )
        self.stdout.write(f"  ✅ {len(INGREDIENT_PROFILES)} insumos (Material)")

        # Equivalências APROXIMADAS: o que se pesa dito na contagem que a bancada
        # usa. É o par que a ADR-024 §4 nomeia — ovo ≈ 50 g, limão ≈ 100 g — e o
        # que faz "0,300 kg de OVOS" aparecer na lista de separação como
        # "≈ 6 ovos". O número é derivado na tela, nunca gravado: corrigir o fator
        # aqui reprecifica toda a lista sozinho.
        from shopman.buyman.models import MaterialConversion

        # A procedência do fator vai como DADO, não como comentário: até hoje só
        # a salsicha dizia de onde veio o número, e dizia aqui, onde a tela não
        # lê. Fator que a casa nunca pesou e fator que o dono declarou valiam o
        # mesmo no banco — e sem distingui-los não há como saber qual calibrar.
        Source = MaterialConversion.Source
        counting_conversions = {
            # O fator está em GRAMAS por unidade contada (base g, 24/09/2026).
            # 50 g é o ovo médio do mercado, não uma pesagem da casa.
            "OVOS": ("ovos", Decimal("50"), Source.ESTIMATE),
            "OVO-CAIPIRA": ("Ovo", Decimal("50"), Source.ESTIMATE),
            "LIMAO-SICILIANO": ("limões", Decimal("100"), Source.ESTIMATE),
            # 50 g/un (dono, 26/08). A mini do hot dog é a MESMA salsicha
            # cortada ao meio — meio insumo, nunca um SKU próprio.
            "SALSICHA-VIENNA": ("salsichas", Decimal("50"), Source.OWNER),
            # Pesada pelo dono em balança de precisão (24/09/2026): 10 folhas
            # FRESCAS = 3,4 g. A ficha da casa anotava «5 folhas = 1 g», e as
            # tabelas dão 0,2–0,3 g — números da folha seca.
            "LOURO": ("folhas", Decimal("0.34"), Source.HOUSE_SCALE),
            # Pesadas pelo dono (24/09/2026): 16 gotas = 1 g (0,0625 g) e 10
            # gotas = 0,5 g (0,05 g). Ele mandou ficar com a de mais folga —
            # melhor achar que usa mais do que está usando.
            "BAUNILHA-EXTRATO-NATURAL": ("gotas", Decimal("0.0625"), Source.HOUSE_SCALE),
            # Lata de 350 ml (dono, 23/09); a grama sai da densidade de tabela.
            "TONICA-ANTARCTICA": ("latas", Decimal("350"), Source.ESTIMATE),
        }
        for sku, (label, factor, source) in counting_conversions.items():
            material = Material.objects.filter(sku=sku).first()
            if material is None:
                continue
            MaterialConversion.objects.update_or_create(
                material=material,
                supplier=None,
                label=label,
                defaults={
                    "to_base_factor": factor,
                    "kind": MaterialConversion.Kind.APPROXIMATE,
                    "source": source,
                    "is_active": True,
                },
            )
        pendentes = sum(1 for *_x, source in counting_conversions.values() if source == Source.ESTIMATE)
        self.stdout.write(
            f"  ✅ {len(counting_conversions)} conversões de contagem"
            + (f" ({pendentes} por calibrar)" if pendentes else "")
        )

        # Equivalências APROXIMADAS de volume: os líquidos contam em kg porque a
        # bancada os pesa, mas a NOTA fala em litro. Sem o fator declarado a
        # primeira nota em litro trava, e travar é o comportamento certo — a R4 da
        # ADR-024 manda recusar em vez de adivinhar. Então declaramos aqui o que a
        # casa já sabe: o fator é a densidade do próprio perfil do insumo.
        #
        # É APPROXIMATE, e não CONVENTIONAL, porque densidade é equivalência
        # física com incerteza (leite mais gordo pesa diferente), e a R3 manda o
        # número carregar o "≈" até a tela. Efeito visível e desejado: a linha de
        # mise en place do leite passa a anotar "≈ 3,4 litros" ao lado do peso,
        # que é como o padeiro despeja da caixa.
        #
        # AGUA-FILTRADA fica de FORA de propósito: ela é da torneira, não tem
        # fornecedor (ver SUPPLIER_BY_MATERIAL) e nunca entra por nota. Fator que
        # ninguém usa é configuração morta; se um dia a água vier numa nota, a R4
        # trava e alguém declara o fator no gesto.
        # O rótulo sai TAL COMO ESCRITO na anotação da separação, ao lado de
        # "≈ 17 ovos" e "≈ 1,5 limões" — daí o plural, que é como o padeiro fala.
        volume_conversions = {
            sku: (
                "litros",
                # g/ml × 1000 = gramas por litro: a base é o grama.
                Decimal(str(INGREDIENT_PROFILES[sku]["density_g_per_ml"])) * 1000,
            )
            for sku in ("LEITE-INTEGRAL-A", "AZEITE-EXTRAVIRGEM", "NATA-FRESCA")
        }
        for sku, (label, factor) in volume_conversions.items():
            material = Material.objects.filter(sku=sku).first()
            if material is None:
                continue
            MaterialConversion.objects.update_or_create(
                material=material,
                supplier=None,
                label=label,
                defaults={
                    "to_base_factor": factor,
                    "kind": MaterialConversion.Kind.APPROXIMATE,
                    # Densidade de tabela, não pesagem da casa: leite mais gordo
                    # pesa diferente, e é por isso que o tipo é aproximado.
                    "source": Source.ESTIMATE,
                    "is_active": True,
                },
            )
        self.stdout.write(f"  ✅ {len(volume_conversions)} conversões de volume (litro → g)")

        # O saldo de abertura de insumo entra DEPOIS do mise en place (abaixo):
        # ele deriva do plano do dia expandido pelas fichas, que ainda não
        # existem neste ponto do método.
        deposito = Position.objects.filter(ref="deposito").first()

        def _is_preparation(recipe_ref: str) -> bool:
            """Pré-preparo (massa, recheio, creme, molho…): sai em grama, não em unidade."""
            return recipe_ref.startswith(PREP_PREFIXES)

        def _recipe_item_unit(input_sku: str) -> str:
            """A ficha fala na unidade-base do insumo — explícito, não por default.

            Insumo pesado responde `g` — a unidade da balança da casa (dono,
            24/09/2026; ADR-024, emenda) —, e isso inclui os líquidos: a bancada
            os pesa. Entrada que não é Material (pré-preparo, produto) também
            fica em g, que é como a massa é medida.

            A função continua respeitando o cadastro em vez de assumir peso: um
            insumo que um dia nasça com base de volume responde `l`, que a ficha
            grafa `L` (`normalize_recipe_item_unit`), e a `density_g_per_ml` do
            perfil o leva até a nutrição, que conta em grama.
            """
            unit = material_attrs.get(input_sku, ("g", None))[0]
            return normalize_recipe_item_unit(unit)

        for rd in recipes_data:
            product = Product.objects.filter(sku=rd["output_sku"]).first()
            existing = Recipe.objects.filter(ref=rd["ref"]).only("meta").first()
            existing_meta = (
                dict(existing.meta or {})
                if existing is not None
                else dict(getattr(self, "_recipe_shelf_life_reviews", {}).get(rd["ref"], {}))
            )
            provisional = _pre_go_live_preparation_shelf_life(rd["ref"])
            shelf_review_meta: dict[str, object] = {}
            if provisional is not None:
                preparation_kind, provisional_days = provisional
                reviewed_days = existing_meta.get("shelf_life_reviewed_days")
                current_days = existing_meta.get("shelf_life_days")
                try:
                    reviewed_value = int(str(reviewed_days))
                    current_value = int(str(current_days))
                except (TypeError, ValueError):
                    reviewed_value = current_value = None
                is_reviewed = bool(
                    reviewed_value is not None
                    and reviewed_value == current_value
                    and existing_meta.get("shelf_life_reviewed_by")
                    and existing_meta.get("shelf_life_reviewed_at")
                )
                if is_reviewed:
                    shelf_life_days = current_value
                    shelf_review_meta = {
                        key: existing_meta[key]
                        for key in (
                            "shelf_life_reviewed_days",
                            "shelf_life_reviewed_by",
                            "shelf_life_reviewed_at",
                        )
                    }
                    shelf_review_meta["preparation_kind"] = preparation_kind
                    shelf_review_meta["shelf_life_source"] = "manager_review"
                else:
                    shelf_life_days = provisional_days
                    shelf_review_meta = {
                        "preparation_kind": preparation_kind,
                        "shelf_life_source": (
                            "house_recipe_sheet"
                            if rd["ref"] in HOUSE_SHEET_SHELF_LIFE_DAYS
                            else "pre_go_live_example"
                        ),
                        "shelf_life_review_required": True,
                    }
            else:
                shelf_life_days = product.shelf_life_days if product else None
            recipe, _ = Recipe.objects.update_or_create(
                ref=rd["ref"],
                defaults={
                    "name": rd["name"],
                    "output_sku": rd["output_sku"],
                    "batch_size": rd["batch_size"],
                    "steps": rd["steps"] if "steps" in rd else self._production_steps_for_recipe(rd["ref"]),
                    # Toda ficha do seed é a vigente do SKU. O que a monta na
                    # venda é o modo de produção, não a ficha desligada.
                    "is_active": True,
                    "production_mode": rd.get("production_mode", ProductionMode.BATCH),
                    "meta": {
                        "capacity_per_day": PROVISIONAL_CAPACITY_PER_DAY[rd["ref"]],
                        "max_started_minutes": self._max_started_minutes_for_recipe(rd["ref"]),
                        "requires_batch_tracking": shelf_life_days is not None,
                        "shelf_life_days": shelf_life_days,
                        **shelf_review_meta,
                        # Pré-preparo não existe no catálogo, então a unidade da
                        # saída não tem de onde vir sozinha — e adivinhar é o que
                        # a ADR-024 §R4 proíbe. Declarada aqui, é ela que liga o
                        # invariante de massa da ficha (`Recipe.clean`) e impede
                        # que uma massa volte a render mais do que pesa.
                        **({"output_unit": "g"} if _is_preparation(rd["ref"]) else {}),
                        # O croque sai na nota como produto de padaria (1905.90.90)
                        # enquanto o presunto não passar de 20% do peso do
                        # sanduíche: acima disso a Nota 2 do Cap. 16 o leva para
                        # 1602 (auditoria fiscal de 24/09).
                        **({"fiscal_note": CROQUE_FISCAL_NOTE} if rd["ref"].startswith("croque-") else {}),
                        # A montagem (Jambon-Beurre, Melon Iced Sando) não vai ao
                        # forno: perda 0 e sem folga de novo, porque a peça que ela
                        # gasta já entra pelo peso anunciado, que já é piso.
                        **({
                            "bake_loss_pct": "0",
                            "bake_loss_source": "estimated",
                            "weight_slack_pct": "0",
                        } if rd.get("assembly") else {}),
                    },
                },
            )
            RecipeItem.objects.filter(recipe=recipe).delete()
            # Linha = (insumo, quantidade LÍQUIDA) ou (insumo, líquida,
            # rendimento). O terceiro número é o «Rend. %» da ficha da casa, em
            # fração: cebola 0,84, tomilho só folhas 0,60, suco de limão 0,40. A bruta,
            # que sai do estoque, é derivada — nunca escrita aqui.
            #
            # `notes` põe a nota NA LINHA (`meta["note"]`, que a tela da receita
            # mostra): é onde o dono vê o que mandou conferir. `optional` marca o
            # ingrediente alternativo, que a baixa e a fórmula não contam.
            notes = rd.get("notes", {})
            optional = rd.get("optional", set())
            # `units` declara a linha em PEÇA quando o insumo é um produto da casa
            # (a baguete do Jambon-Beurre, um quinto do Campagne no croque): o
            # estoque dele conta peça, e "60" ali baixaria 60 pães.
            units_by_sku = rd.get("units", {})
            for input_sku, qty, *usable in rd["items"]:
                meta = {k: v for k, v in INGREDIENT_PROFILES.get(input_sku, {}).items() if k != "name"}
                if notes.get(input_sku):
                    meta["note"] = notes[input_sku]
                if input_sku in units_by_sku:
                    # A ponte da peça até grama é o peso que o próprio cadastro
                    # anuncia (o da BGL sai da ficha dela, que vem antes na lista).
                    # Sem ela a fórmula deixaria a linha fora da conta.
                    piece = Product.objects.filter(sku=input_sku).only("unit_weight_g").first()
                    if piece is not None and piece.unit_weight_g:
                        meta["unit_weight_g"] = meta["grams_per_unit"] = piece.unit_weight_g
                RecipeItem.objects.create(
                    recipe=recipe,
                    input_sku=input_sku,
                    quantity=qty,
                    usable_factor=usable[0] if usable else Decimal("1"),
                    unit=units_by_sku.get(input_sku) or _recipe_item_unit(input_sku),
                    is_optional=input_sku in optional,
                    meta=meta,
                )
            if product:
                # Peso vazio no cadastro: o anunciado sai da ficha já aqui, para a
                # ficha que gasta esta peça (o Jambon-Beurre gasta uma BGL) achar o
                # peso dela.
                fill_unit_weight_from_recipe(product)
                fill_nutrition_from_recipe(product)
                aggregate_dietary_from_recipe(product)

        # ── Segunda passada: a derivação não pode depender da ORDEM da lista ──
        #
        # A derivação expande pré-preparo (o coelhinho leva creme; o creme leva
        # leite, açúcar, chocolate) e por isso só acerta se a ficha do creme JÁ
        # existir quando a do acabado é gravada. Rodando uma vez por ficha, ela
        # depende de quem vem antes na lista — e em 23/09 isso mordeu: trocar o
        # recheio do coelhinho de CREME-BAUNILHA (linha 3759, antes dele) por
        # CREME-CHOCOLATE (linha 4016, DEPOIS) deixou o produto sem tabela
        # nutricional, e o seed parou no guardrail de catálogo publicável com
        # "COE: nutrition_facts". O sintoma acusa o produto; a causa é a ordem.
        #
        # Esta passada refaz a derivação com TODAS as fichas no banco. É
        # idempotente (a derivação recusa sobrescrever rótulo manual, pelo
        # `auto_filled`), custa um passe curto, e tira da lista a obrigação de
        # estar topologicamente ordenada — que ninguém garantiria por muito tempo.
        for rd in recipes_data:
            product = Product.objects.filter(sku=rd["output_sku"]).first()
            if product:
                # Peso vazio no cadastro (BGL, MELSA): o anunciado sai da ficha,
                # antes da tabela, que usa o peso para a porção. Peso posto à mão
                # nunca é sobrescrito (`weight_is_writable`).
                fill_unit_weight_from_recipe(product)
                fill_nutrition_from_recipe(product)
                aggregate_dietary_from_recipe(product)

        for product in Product.objects.filter(sku__in=BAKED_IN_GREASED_TINS):
            attributes.add_may_contain(product, "soja")

        # Cortado a olho, varia: a casa garante 500 g (dono, 24/12/2026).
        record_manual_audit(
            Product.objects.get(sku="CPX"), "unit_weight", actor="dono", note="Peso garantido; sai em média 550 g.",
        )

        # O pacote nasceu antes das fichas: o peso é a soma das peças, e o alérgeno que falta é o da peça.
        for component in ProductComponent.objects.filter(parent__sku__in=("HOL4", "BRBB2", "PIT4")).select_related("parent", "component"):
            component.parent.unit_weight_g = int((component.component.unit_weight_g or 0) * component.qty)
            component.parent.save(update_fields=["unit_weight_g"])
            allergens = attributes.get(component.component, "alergenos")
            if allergens and attributes.get(component.parent, "alergenos") is None:
                attributes.set(component.parent, "alergenos", allergens, source="recipe", reviewed=False)

        # A linha em PEÇA (`units`) leva a ponte até grama no peso que o cadastro
        # da peça anuncia AGORA, depois das derivações: o da BGL só existe depois
        # que a ficha dela fecha. Antes do inventário, que lê a ponte. São duas
        # chaves para o mesmo número: `unit_weight_g` é a da nutrição e do peso
        # (`recipe_bom`); `grams_per_unit`, a da fórmula do inventário.
        for rd in recipes_data:
            for input_sku in rd.get("units", {}):
                piece = Product.objects.filter(sku=input_sku).only("unit_weight_g").first()
                if piece is None or not piece.unit_weight_g:
                    continue
                for item in RecipeItem.objects.filter(recipe__ref=rd["ref"], input_sku=input_sku):
                    item.meta = {**(item.meta or {}), "unit_weight_g": piece.unit_weight_g, "grams_per_unit": piece.unit_weight_g}
                    item.save(update_fields=["meta"])

        # Inventário de receitas (RECIPE-INVENTORY-PLAN §2): uma entry por ficha,
        # com a versão 1 publicada e a fórmula na forma base (partes dissolvidas).
        # Idempotente: ficha que já tem entry é pulada, então o reseed não duplica.
        # As fichas de produto sem unidade declarada no catálogo ficam de fora, e
        # o bootstrap diz quais.
        from io import StringIO

        from shopman.craftsman.models import RecipeEntry

        entries_before = RecipeEntry.objects.count()
        call_command("bootstrap_recipe_book", stdout=StringIO())
        # As quatro fichas da aba Fx guardam de onde vieram, como no alpha. A
        # versão é a que o bootstrap acabou de escrever a partir da ficha; só
        # rótulo, fonte, origem e notas mudam.
        for ref, provenance in FX_RECIPE_PROVENANCE.items():
            entry = RecipeEntry.objects.select_related("current_version").get(ref=ref)
            version = entry.current_version
            version.label = provenance["label"]
            version.source = provenance["source"]
            version.origin = provenance["origin"]
            version.notes = provenance["notes"]
            version.save(update_fields=["label", "source", "origin", "notes"])
        self.stdout.write(
            f"  ✅ Inventário de receitas: {RecipeEntry.objects.count() - entries_before} entries criadas"
            f" ({RecipeEntry.objects.count()} no total)"
        )

        # Production data is intentionally time-relative. Re-running the seed on
        # another day creates the same operational story around that new date:
        # history behind, a busy current day, and planned work ahead.
        from shopman.craftsman.models import WorkOrderEvent

        # A produção do dia é a do dia que o seed abriu, não a do relógio desta
        # linha: se a meia-noite passar entre o estoque e aqui, o lote planejado
        # do PCHOC nasceria amanhã e a conferência da compra web (ancorada no
        # dia aberto, #4134) barraria o seed (#4812).
        today = self._stock_opened_on
        tz_info = timezone.get_current_timezone()

        # O plano vive no módulo (PRODUCTION_PLAN): o refresh_seed_dates
        # re-ancora o dia a partir do MESMO plano — fonte única.
        production_plan = PRODUCTION_PLAN
        # O índice carrega o plano E os pré-preparos: desde 21/08 o seed PRODUZ a
        # massa (fornadas de pré-preparo na matriz), e não só os acabados.
        _prep_refs = [rd["ref"] for rd in recipes_data if _is_preparation(rd["ref"])]
        recipes_by_ref = {
            r.ref: r
            for r in Recipe.objects.filter(ref__in=[row[0] for row in production_plan] + _prep_refs)
        }
        recipe_by_output = {r.output_sku: r for r in recipes_by_ref.values()}

        # ── Mise en place: pré-preparo pronto no depósito ────────────────────
        #
        # Onze das vinte receitas consomem massa ou recheio (baguete, croissant,
        # ciabatta, campagne, shokupan, kuro-pan, pain au chocolat, coelhinho,
        # focaccia, folhado, bichon), e o seed não estocava NENHUM quilo de
        # massa. O guardrail de insumo (Buyman WP-B5b, ligado desde o commit
        # 47cc1958) então reprovava toda fornada planejada delas: o operador
        # abria o modal "Insumos insuficientes" com o atalho "Concluir mesmo
        # assim" a um toque e um alerta ``production_stock_short`` de
        # severidade ``error`` era gravado. Alarme que toca todo dia e está
        # sempre errado vira botão que o operador aprende a apertar — e no dia
        # em que a manteiga acabar de verdade ele aperta igual.
        #
        # O guardrail estava certo; quem mentia era o seed. Corrigimos aqui, do
        # lado do dado, e não afrouxando o guardrail (a alternativa de "ignorar
        # insumo cuja produção está planejada para o mesmo dia" transformaria um
        # gate de estoque em previsão, e a fornada da tarde deixaria de ser
        # barrada quando a massa da manhã não saísse).
        #
        # A quantidade sai do PRÓPRIO plano do dia, não de um número redondo:
        # mudar o plano reajusta o mise en place sozinho. Três dias de folga
        # para a demonstração aguentar refazer fornada sem secar.
        #
        # ✅ Decidido pelo dono em 21/08: o seed PRODUZ as massas. As fornadas de
        # pré-preparo entram na matriz do dia (abaixo, "Pré-preparo do dia"), e a
        # tela de Produção passa a mostrar a manhã inteira — a massa antes do pão,
        # que é a ordem real da padaria.
        #
        # Este ``receive`` CONTINUA, e não é redundância: as fornadas FINISHED do
        # seed carimbam ``STOCK_CONSUMED``/``STOCK_REALIZED`` de propósito e NUNCA
        # escrevem o ledger (senão o sweeper as reexecuta — incidente de 19/08 no
        # staging, 280 movimentos de consumo em dois minutos). Quem põe quilo no
        # depósito é esta linha; quem conta a história é a fornada. Exatamente
        # como já vale para os 12 acabados, cujo estoque vem de ``_seed_stock``.
        # Kg/dia de cada pré-preparo, árvore inteira — fonte única no módulo,
        # compartilhada com o refresh_seed_dates.
        prep_needs = prep_daily_needs()
        for prep_sku, per_day in sorted(prep_needs.items()):
            stock.receive(
                quantity=(per_day * PREP_DAYS_OF_COVER).quantize(Decimal("0.001"), rounding=ROUND_CEILING),
                sku=prep_sku,
                position=deposito,
                reason="Mise en place: pré-preparo pronto (seed)",
                # MAKE e não ADJUST: massa não é saldo de abertura comprado, é
                # coisa que saiu da masseira. O ledger conta a história certa.
                kind="make",  # Move.Kind.MAKE
            )
        self.stdout.write(
            f"  ✅ mise en place para {len(prep_needs)} pré-preparos "
            f"({PREP_DAYS_OF_COVER} dias do plano)"
        )

        # ── Saldo de abertura de insumo: a despensa como a casa compra ──────
        #
        # Era um 500 chapado para TODO insumo — o oposto de verossímil, e um
        # número que ninguém rejuvenesce porque ninguém acredita nele. O alvo
        # agora vem de material_opening_targets() (módulo): demanda diária das
        # fichas (árvore inteira) × cobertura de compra real da casa (dono,
        # 26/08 — fresco ~1 semana com teto na validade, seco ~3 semanas),
        # arredondado à embalagem que entra pela porta (farinha em sacas de
        # 25 kg com teto de um pedido, açúcar 5 kg, sal 1 kg; piso de
        # prateleira para insumo ainda sem ficha). O refresh_seed_dates repõe
        # ao MESMO alvo num banco envelhecido — fonte única.
        # kind default (ADJUST = saldo de abertura), igual ao estoque de produto.
        # Onde o Compras receberia: revenda na loja (conta para a venda),
        # insumo no depósito (``shop/services/receiving_position.py``).
        from shopman.shop.services.receiving_position import receiving_position

        abertura = material_opening_targets()
        for sku, quantidade in abertura.items():
            stock.receive(
                quantity=quantidade,
                sku=sku,
                position=receiving_position(sku),
                reason="Saldo de abertura de insumo (seed)",
            )
        maiores = ", ".join(
            f"{sku} {qty}" for sku, qty in sorted(abertura.items(), key=lambda kv: -kv[1])[:4]
        )
        self.stdout.write(
            f"  ✅ saldo de abertura dimensionado para {len(abertura)} insumos "
            f"(fichas × cobertura de compra; maiores: {maiores})"
        )

        def at(day: date, hour_min: tuple[int, int]) -> datetime:
            return datetime.combine(day, time(hour_min[0], hour_min[1]), tzinfo=tz_info)

        def jittered(hour_min: tuple[int, int], minutes: int) -> tuple[int, int]:
            total = max(0, min(23 * 60 + 59, hour_min[0] * 60 + hour_min[1] + minutes))
            return total // 60, total % 60

        # O congelado do BOM tem UMA montagem só, no Craftsman. A cópia que
        # morava aqui perdeu a seção `production` e depois o aproveitamento do
        # insumo, e ninguém viu até o `finish` recusar.
        from shopman.craftsman.services.scheduling import build_recipe_snapshot as recipe_snapshot

        def reset_ledger(work_order: WorkOrder) -> None:
            work_order.events.all().delete()
            work_order.items.all().delete()

        def add_event(work_order: WorkOrder, seq: int, kind: str, payload: dict, actor: str, created_at: datetime) -> None:
            event = WorkOrderEvent.objects.create(
                work_order=work_order,
                seq=seq,
                kind=kind,
                payload=payload,
                actor=actor,
            )
            WorkOrderEvent.objects.filter(pk=event.pk).update(created_at=created_at)

        def seed_qc_partition(
            work_order: WorkOrder,
            started_qty: Decimal,
            finished_qty: Decimal,
        ) -> list[dict]:
            """Dados demo obedecem ao mesmo contrato KISS do QC real."""
            partition: list[dict] = []
            scope = str((work_order.meta or {}).get("scope") or "")
            grade_ref = "standard"
            defect_ref = ""

            # Um histórico variado alimenta BI e garante que o seed exercite
            # os quatro botões reais. A fornada de croissant de hoje demonstra
            # o caso importante: dois graus na mesma fornada, uma linha por
            # grau, com motivo apenas no grau Razoável/Mínimo.
            if scope == "today" and work_order.recipe.ref == "croissant":
                grade_ref, defect_ref = "fair", "overbaked"
            elif scope.startswith("history-"):
                selector = (work_order.target_date.toordinal() + work_order.recipe_id) % 4
                grade_ref, defect_ref = (
                    ("excellent", ""),
                    ("standard", ""),
                    ("fair", "overbaked"),
                    ("minimal", "misshapen"),
                )[selector]

            if finished_qty > 0:
                if grade_ref in {"fair", "minimal"}:
                    marked_qty = min(Decimal("1"), finished_qty)
                    normal_qty = finished_qty - marked_qty
                    if normal_qty > 0:
                        partition.append(
                            {
                                "quantity": str(normal_qty),
                                "quality_grade_ref": "standard",
                            }
                        )
                    partition.append(
                        {
                            "quantity": str(marked_qty),
                            "quality_grade_ref": grade_ref,
                            "quality_defect_ref": defect_ref,
                        }
                    )
                else:
                    partition.append(
                        {
                            "quantity": str(finished_qty),
                            "quality_grade_ref": grade_ref,
                        }
                    )

            loss_qty = max(started_qty - finished_qty, Decimal("0"))
            if loss_qty > 0:
                partition.append(
                    {
                        "quantity": str(loss_qty),
                        "quality_defect_ref": "overbaked",
                        "loss": True,
                    }
                )
            return partition

        def add_finished_items(
            work_order: WorkOrder,
            started_qty: Decimal,
            finished_qty: Decimal,
            recorded_at: datetime,
        ) -> list[dict]:
            coefficient = started_qty / work_order.recipe.batch_size
            for item in work_order.recipe.items.filter(is_optional=False).order_by("sort_order"):
                required = (item.quantity * coefficient).quantize(Decimal("0.001"))
                WorkOrderItem.objects.create(
                    work_order=work_order,
                    kind=WorkOrderItem.Kind.REQUIREMENT,
                    item_ref=item.input_sku,
                    quantity=required,
                    unit=item.unit,
                    recorded_at=recorded_at,
                    recorded_by="seed",
                )
                WorkOrderItem.objects.create(
                    work_order=work_order,
                    kind=WorkOrderItem.Kind.CONSUMPTION,
                    item_ref=item.input_sku,
                    quantity=required,
                    unit=item.unit,
                    recorded_at=recorded_at,
                    recorded_by="seed",
                )

            # O resolver canônico valida unicidade por grau, motivo obrigatório
            # em Razoável/Mínimo/perda e conservação exata da entrada.
            from shopman.backstage.services.production import (
                _record_batch_traceability,
                resolve_partition,
            )

            finished_items, wasted_items = resolve_partition(
                work_order,
                quantity=started_qty,
                partition=seed_qc_partition(work_order, started_qty, finished_qty),
            )
            for outcome in finished_items:
                WorkOrderItem.objects.create(
                    work_order=work_order,
                    kind=WorkOrderItem.Kind.OUTPUT,
                    item_ref=outcome["item_ref"],
                    quantity=outcome["quantity"],
                    unit="un",
                    recorded_at=recorded_at,
                    recorded_by="seed",
                    meta=outcome.get("meta", {}),
                    quality_grade_ref=outcome.get("quality_grade_ref", ""),
                    quality_defect_ref=outcome.get("quality_defect_ref", ""),
                    batch_ref=outcome.get("batch_ref", ""),
                )
            for outcome in wasted_items:
                WorkOrderItem.objects.create(
                    work_order=work_order,
                    kind=WorkOrderItem.Kind.WASTE,
                    item_ref=outcome["item_ref"],
                    quantity=outcome["quantity"],
                    unit="un",
                    recorded_at=recorded_at,
                    recorded_by="seed",
                    meta=outcome.get("meta", {}),
                    quality_grade_ref="",
                    quality_defect_ref=outcome.get("quality_defect_ref", ""),
                    batch_ref="",
                )

            # O seed pode atualizar seus próprios fatos conforme o contrato
            # evolui. Lote sem assinatura de seed é produção real: preserva e
            # interrompe a carga em vez de reclassificar silenciosamente.
            for line in WorkOrderItem.objects.filter(
                work_order=work_order,
                kind=WorkOrderItem.Kind.OUTPUT,
            ).exclude(batch_ref=""):
                _discard_owned_seed_output_batch(
                    ref=line.batch_ref,
                    sku=line.item_ref,
                    work_order_ref=work_order.ref,
                )
            _record_batch_traceability(work_order_id=work_order.pk, replay=True)
            for line in WorkOrderItem.objects.filter(
                work_order=work_order,
                kind=WorkOrderItem.Kind.OUTPUT,
            ).exclude(batch_ref=""):
                from shopman.stockman.models import Batch

                batch = Batch.objects.get(ref=line.batch_ref)
                expected_meta = line.meta or {}
                if (
                    batch.sku != line.item_ref
                    or batch.quality_grade_ref != line.quality_grade_ref
                    or batch.nonconformity_percent
                    != int(expected_meta.get("quality_markdown_percent") or 0)
                    or batch.nonconformity_reason
                    != str(expected_meta.get("quality_reason") or "")
                ):
                    raise CommandError(
                        f"Lote {batch.ref} já contém outro fato de QC; "
                        "o seed preservou o histórico e interrompeu a carga."
                    )
            return [
                {
                    "item_ref": item.item_ref,
                    "quantity": str(item.quantity),
                    "quality_grade_ref": item.quality_grade_ref,
                    "quality_defect_ref": item.quality_defect_ref,
                    "batch_ref": item.batch_ref,
                    **({"meta": item.meta} if item.meta else {}),
                }
                for item in WorkOrderItem.objects.filter(
                    work_order=work_order,
                    kind__in=(WorkOrderItem.Kind.OUTPUT, WorkOrderItem.Kind.WASTE),
                ).order_by("pk")
            ]

        def upsert_work_order(
            *,
            scope: str,
            recipe: Recipe,
            target_date: date,
            planned_qty: Decimal,
            status: str,
            started_qty: Decimal | None = None,
            finished_qty: Decimal | None = None,
            start_at: datetime | None = None,
            finish_at: datetime | None = None,
            operator_ref: str = "",
            position_ref: str = "producao",
        ) -> WorkOrder:
            source_ref = f"seed:production:{scope}:{target_date.isoformat()}:{recipe.ref}"
            work_order = WorkOrder.objects.filter(source_ref=source_ref).first()
            if work_order is None:
                work_order = WorkOrder(source_ref=source_ref)
            work_order.recipe = recipe
            work_order.output_sku = recipe.output_sku
            work_order.quantity = planned_qty
            work_order.finished = finished_qty
            work_order.status = status
            work_order.target_date = target_date
            work_order.started_at = start_at
            work_order.finished_at = finish_at
            work_order.position_ref = position_ref
            work_order.operator_ref = operator_ref
            work_order.meta = {"seed": True, "scope": scope, "_recipe_snapshot": recipe_snapshot(recipe)}
            if status == WorkOrder.Status.FINISHED:
                # As DUAS pernas do ledger de estoque, carimbadas na mão.
                #
                # O seed grava a fornada FINISHED direto no banco: não passa por
                # ``CraftExecution.finish``, não emite ``production_changed``, e
                # portanto nunca escreve o ledger (o estoque vendável do dia vem
                # pronto de ``_seed_stock``). Sem o carimbo, o
                # ``sweep_unrealized_production`` lê cada uma dessas fornadas
                # como "concluída com o ledger aberto" e reexecuta as duas
                # pernas — o ``maintenance_worker`` roda a cada 5 min, então o
                # primeiro ciclo depois de um reseed CONSOME os insumos de toda
                # a história. Aconteceu no staging em 19/08: 280 movimentos de
                # consumo somando −223,610 kg, 264 deles em dois minutos.
                #
                # O carimbo diz a verdade: para esta fornada não há perna
                # nenhuma a escrever. O piso de data do sweeper é a segunda
                # trava; esta é a primeira, e é a que fecha a causa.
                stamped_at = (finish_at or at(target_date, (8, 0))).isoformat()
                work_order.meta[STOCK_CONSUMED_KEY] = stamped_at
                work_order.meta[STOCK_REALIZED_KEY] = stamped_at
            work_order.save()

            reset_ledger(work_order)
            add_event(
                work_order,
                0,
                WorkOrderEvent.Kind.PLANNED,
                {
                    "quantity": str(planned_qty),
                    "recipe": recipe.ref,
                    "output_sku": recipe.output_sku,
                    "target_date": target_date.isoformat(),
                    "source_ref": source_ref,
                    "position_ref": position_ref,
                    "operator_ref": operator_ref,
                },
                "seed",
                # Planeja-se na véspera, e nunca depois do agora: às 3h do próprio
                # dia o plano nascia depois da massa (1h) e, para amanhã, no futuro.
                min(at(target_date - timedelta(days=1), (16, 0)), timezone.now() - timedelta(minutes=5)),
            )
            if status in (WorkOrder.Status.STARTED, WorkOrder.Status.FINISHED):
                effective_started = started_qty or planned_qty
                add_event(
                    work_order,
                    1,
                    WorkOrderEvent.Kind.STARTED,
                    {
                        "quantity": str(effective_started),
                        "operator_ref": operator_ref,
                        "position_ref": position_ref,
                        "note": (
                            "Quantidade ajustada na bancada (seed)"
                            if effective_started != planned_qty
                            else "seed operacional"
                        ),
                    },
                    SEED_BENCH_ACTOR,
                    start_at or at(target_date, (5, 0)),
                )
            if status == WorkOrder.Status.FINISHED and finished_qty is not None:
                effective_started = started_qty or planned_qty
                partition_payload = add_finished_items(
                    work_order,
                    effective_started,
                    finished_qty,
                    finish_at or at(target_date, (8, 0)),
                )
                add_event(
                    work_order,
                    2,
                    WorkOrderEvent.Kind.FINISHED,
                    {
                        "finished_qty": str(finished_qty),
                        "planned_qty": str(planned_qty),
                        "started_qty": str(effective_started),
                        "loss_qty": str(max(effective_started - finished_qty, Decimal("0"))),
                        "output_sku": recipe.output_sku,
                        "target_date": target_date.isoformat(),
                        "source_ref": source_ref,
                        "position_ref": position_ref,
                        "operator_ref": operator_ref,
                        "partition": partition_payload,
                        **(
                            {"context": {"production_outcome": {"kind": "total_loss"}}}
                            if finished_qty == 0
                            else {}
                        ),
                    },
                    SEED_BENCH_ACTOR,
                    finish_at or at(target_date, (8, 0)),
                )
            return work_order

        # Remove old seed rows outside the moving operational window. The active window
        # is overwritten below through stable source_ref values.
        stale_before = today - timedelta(days=45)
        WorkOrder.objects.filter(source_ref__startswith="seed:production:", target_date__lt=stale_before).delete()

        wo_count = 0
        history_count = 0
        future_count = 0

        # ── Cronograma de hoje: uma âncora só para a massa e para o pão ──────
        #
        # O dia é montado ANTES de gravar qualquer fornada porque os dois blocos
        # (pré-preparo e acabado) precisam sair do MESMO relógio. Um deles não é
        # fixo: a fornada travada (índice 2) nasce atrasada em relação ao AGORA,
        # senão o atraso da Produção só aparece se o seed for rodado na
        # hora certa do dia. Misturar esse horário flutuante com uma tabela de
        # horas fixas foi o que inverteu a ordem da padaria de madrugada — com o
        # seed rodado antes das ~5h25 a massa terminava DEPOIS de a primeira
        # fornada começar, e o dia ficava impossível (22/08).
        #
        # A tabela é de horas FIXAS, e o seed pode rodar antes delas: às 7h31 a
        # Produção mostrava "Madeleine · aberto às 09:00" e "Folhado · fechado
        # 11:00" (beta 05/11, PROD-20). Nenhum fato de hoje fica depois do agora:
        # lote fechado no futuro recua inteiro (mantém a duração), lote aberto
        # no futuro abre agora.
        today_ceiling = timezone.now() - timedelta(minutes=2)
        today_schedule = []
        for index, (ref, qty, start_hm, finish_hm) in enumerate(production_plan):
            if index in (0, 1, 5, 7, 9):
                status = WorkOrder.Status.FINISHED
            elif index in (2, 3, 4, 10, 11):
                status = WorkOrder.Status.STARTED
            else:
                status = WorkOrder.Status.PLANNED
            started = (qty + Decimal(str(index % 3))).quantize(Decimal("0.001"))
            finished = None
            finish_at = None
            if status == WorkOrder.Status.FINISHED:
                if ref == "croissant":
                    # A vitrine tem o que o lote fechado rendeu (#3404): o
                    # rendimento é o mesmo número do lote de abertura, e o
                    # iniciado cobre esse número. A diferença vira perda.
                    shelf = Decimal(str(STOCK_VITRINE["CRO"]))
                    started = max(started, shelf)
                    finished = shelf
                else:
                    finished = max(started - Decimal(str((index % 4) + 1)), Decimal("1"))
                finish_at = at(today, finish_hm)
            start_at = at(today, start_hm) if status != WorkOrder.Status.PLANNED else None
            if status == WorkOrder.Status.STARTED and index == 2:
                # A fornada travada: começou há mais tempo do que a janela da
                # ficha permite, medido do agora — é ela que acende o atraso na
                # tela de produção logo depois do reseed.
                start_at = timezone.now() - timedelta(
                    minutes=self._max_started_minutes_for_recipe(ref) + 15
                )
            else:
                start_at, finish_at = _not_after_now(start_at, finish_at, ceiling=today_ceiling)
            today_schedule.append((ref, qty, status, started, finished, start_at, finish_at))

        # A primeira fornada de acabado do dia é a âncora do pré-preparo abaixo.
        first_bake_at = min(row[5] for row in today_schedule if row[5] is not None)

        # ── Pré-preparo do dia: a massa sai ANTES do pão ─────────────────────
        #
        # Padaria artesanal faz a própria massa; encontrá-la pronta era ficção do
        # seed. Estas fornadas saem FINISHED e de madrugada, fechando antes de a
        # primeira fornada de acabado começar — porque é isso que a ordem de
        # produção significa: não dá para modelar a baguete com a massa que ainda
        # está na masseira.
        #
        # Os horários são CONTADOS PARA TRÁS a partir de ``first_bake_at``, e não
        # escritos à mão, justamente para que a ordem valha em qualquer hora em
        # que o seed rode. Escalonadas, não empilhadas: a Nelson tem UMA
        # masseira, e nove massas prontas no mesmo minuto seria uma tela que
        # ninguém reconhece. 10 min de defasagem entre as batidas — no dia
        # normal (primeira fornada 3h40, campagne) isso dá massas de 1h00 a 3h10,
        # que é a madrugada real da casa.
        #
        # A quantidade é a MESMA do mise en place (plano do dia × dias de folga),
        # para a ficha e o depósito contarem o mesmo número. Mudar o plano
        # reajusta os dois juntos.
        PREP_STAGGER = timedelta(minutes=10)   # defasagem entre batidas (uma masseira)
        PREP_DURATION = timedelta(minutes=50)  # da mistura ao ponto
        PREP_REST = timedelta(minutes=30)      # folga até a primeira fornada
        prep_batches = [
            (per_day, recipe_by_output[prep_sku])
            for prep_sku, per_day in sorted(prep_needs.items())
            # Pré-preparo sem ficha própria não vira fornada — e o mise en
            # place acima já garantiu o quilo. Silêncio aqui é correto.
            if prep_sku in recipe_by_output
        ]
        last_prep_finish = first_bake_at - PREP_REST
        prep_count = 0
        for prep_index, (per_day, prep_recipe) in enumerate(prep_batches):
            prep_finish_at = last_prep_finish - PREP_STAGGER * (len(prep_batches) - 1 - prep_index)
            upsert_work_order(
                scope="today-prep",
                recipe=prep_recipe,
                target_date=today,
                planned_qty=(per_day * PREP_DAYS_OF_COVER).quantize(Decimal("0.001"), rounding=ROUND_CEILING),
                status=WorkOrder.Status.FINISHED,
                started_qty=(per_day * PREP_DAYS_OF_COVER).quantize(Decimal("0.001"), rounding=ROUND_CEILING),
                finished_qty=(per_day * PREP_DAYS_OF_COVER).quantize(Decimal("0.001"), rounding=ROUND_CEILING),
                start_at=prep_finish_at - PREP_DURATION,
                finish_at=prep_finish_at,
                operator_ref=["chef:ana", "chef:joao"][prep_index % 2],
            )
            prep_count += 1

        # Current day: mixed statuses so the matrix is useful immediately.
        for index, (ref, qty, status, started, finished, start_at, finish_at) in enumerate(today_schedule):
            upsert_work_order(
                scope="today",
                recipe=recipes_by_ref[ref],
                target_date=today,
                planned_qty=qty,
                status=status,
                started_qty=started if status != WorkOrder.Status.PLANNED else None,
                finished_qty=finished,
                start_at=start_at,
                finish_at=finish_at,
                operator_ref=["chef:ana", "chef:joao", "chef:maria"][index % 3],
            )
            wo_count += 1

        # ── O físico do Croissant vem da fornada fechada ─────────────────────
        #
        # ``_seed_stock`` abriu a vitrine com o lote padrão ``CRO-...-SEED``, mas
        # o lote de hoje é uma fornada FECHADA (#3404): o físico tem de sair dos
        # lotes de OUTPUT dela, com as quantidades e os graus que o fechamento
        # gravou. Sem esta troca, o cronograma e o estoque contariam o mesmo
        # número por acaso, em lotes diferentes.
        from shopman.stockman.models import Quant

        vitrine_pos = Position.objects.get(ref="vitrine")
        croissant_lot = WorkOrder.objects.filter(
            source_ref=f"seed:production:today:{today.isoformat()}:croissant"
        ).first()
        if croissant_lot is not None:
            opening_batch = f"CRO-{today:%Y%m%d}-SEED"
            for quant in Quant.objects.filter(
                sku="CRO", position=vitrine_pos, batch=opening_batch, _quantity__gt=0
            ):
                stock.adjust(
                    quant,
                    Decimal("0"),
                    reason="A fornada fechada do Croissant assume a vitrine (#3404)",
                )
            for item in croissant_lot.items.filter(kind=WorkOrderItem.Kind.OUTPUT):
                stock.receive(
                    quantity=item.quantity,
                    sku="CRO",
                    position=vitrine_pos,
                    batch=item.batch_ref,
                    reason=(
                        "A fornada fechada do Croissant assume a vitrine "
                        f"(#3404): {croissant_lot.ref}"
                    ),
                )

        # Future horizon: planned production for one week ahead. Today and the
        # future are reconciled together below: the old implementation emitted
        # ``production_changed`` only here, which made future supply cumulative
        # on every seed run and left today's operator cards without a source
        # Quant. A board row that cannot be acted on is invalid seed data.

        for offset in range(1, 8):
            target = today + timedelta(days=offset)
            if not self._shop_operates_on(target):
                continue
            day_multiplier = Decimal("1.25") if target.weekday() in (4, 5) else Decimal("1")
            for index, (ref, qty, _start_hm, _finish_hm) in enumerate(production_plan):
                if offset > 2 and index % 3 == 2:
                    continue
                recipe = recipes_by_ref[ref]
                planned = (qty * day_multiplier).quantize(Decimal("1"))
                upsert_work_order(
                    scope=f"future-{offset}",
                    recipe=recipe,
                    target_date=target,
                    planned_qty=planned,
                    status=WorkOrder.Status.PLANNED,
                    operator_ref="chef:planejamento",
                )
                future_count += 1

        # Encomenda para o resto do catálogo fresco (além dos 14 heróis com receita
        # acima): todo produto vendável ``planned_ok`` — mini-baguetes, quiches,
        # focaccias individuais, pães de sanduíche, viennoiseries menores — também é
        # oferecido para os próximos dias úteis. Sem estoque planejado datado o gate de
        # encomenda reprova (o físico de hoje é inválido para data futura por
        # shelflife; ver shelflife.filter_valid_quants). Espelhamos a prateleira de
        # hoje como supply planejado nesses dias, na posição de produção — mesmo bucket
        # ``planned`` das WOs. Os SKUs com receita já receberam o seu via signal acima;
        # excluímos para não duplicar. Os ``demand_ok`` (café, sanduíches quentes)
        # vendem sem estoque (hold flutuante), então não precisam de supply planejado.
        from django.db.models import Sum
        from shopman.stockman.models import Quant

        producao_pos = Position.objects.filter(ref="producao").first()
        recipe_backed = {r.output_sku for r in Recipe.objects.all()}
        planned_extra = 0
        preorder_products = (
            Product.objects.filter(
                is_published=True, is_sellable=True, availability_policy="planned_ok",
            )
            .exclude(sku__in=recipe_backed)
        )
        for product in preorder_products:
            baseline = Quant.objects.filter(
                sku=product.sku, target_date__isnull=True, _quantity__gt=0,
            ).aggregate(t=Sum("_quantity"))["t"]
            if not baseline:
                continue  # sem prateleira física hoje = não estocado para venda direta
            for offset in range(1, 8):
                target = today + timedelta(days=offset)
                if not self._shop_operates_on(target):
                    continue
                day_multiplier = Decimal("1.25") if target.weekday() in (4, 5) else Decimal("1")
                stock.receive(
                    quantity=(baseline * day_multiplier).quantize(Decimal("1")),
                    sku=product.sku,
                    position=producao_pos,
                    target_date=target,
                    reason=f"Produção planejada (encomenda): {product.sku} {target.isoformat()}",
                    kind="make",  # Move.Kind.MAKE — produção
                )
                planned_extra += 1

        # Historical production: 35 relative days behind today for BI,
        # pickup slots and waste patterns.
        total_loss_seeded = False
        for days_ago in range(1, 36):
            target = today - timedelta(days=days_ago)
            if not self._shop_operates_on(target):
                continue
            weekday_multiplier = Decimal("1.20") if target.weekday() in (4, 5) else Decimal("1")
            for index, (ref, qty, start_hm, finish_hm) in enumerate(production_plan):
                recipe = recipes_by_ref[ref]
                jitter = random.randint(-12, 12)
                start = at(target, jittered(start_hm, jitter))
                finish = at(target, jittered(finish_hm, jitter + random.randint(-6, 10)))
                planned = (qty * weekday_multiplier).quantize(Decimal("1"))
                started = planned
                loss = Decimal(str((index + days_ago) % 4))
                is_total_loss_example = not total_loss_seeded and ref == "croissant"
                finished = Decimal("0") if is_total_loss_example else max(started - loss, Decimal("1"))
                total_loss_seeded = total_loss_seeded or is_total_loss_example
                upsert_work_order(
                    scope=f"history-{days_ago}",
                    recipe=recipe,
                    target_date=target,
                    planned_qty=planned,
                    status=WorkOrder.Status.FINISHED,
                    started_qty=started,
                    finished_qty=finished,
                    start_at=start,
                    finish_at=finish,
                    operator_ref=["chef:ana", "chef:joao", "chef:maria"][index % 3],
                )
                history_count += 1

        repaired_supply = _ensure_seed_active_production_supply()

        self.stdout.write(
            f"  ✅ {len(recipes_data)} receitas, {wo_count} ordens de hoje,"
            f" {future_count} futuras e {history_count} historico movel;"
            f" {repaired_supply} coordenadas de produção reconciliadas"
        )

    def _production_steps_for_recipe(self, ref: str) -> list[str]:
        # Não inventar um modo de preparo para cremes, molhos e preparações.
        # Etapas conhecidas vêm de rd["steps"]; sem elas a ficha pede cadastro.
        if ref.startswith(("creme-", "molho-", "salada-", "vinagrete-")):
            return []
        if "croissant" in ref or ref == "pain-chocolat" or "folhado" in ref:
            return ["Massa", "Laminação", "Forno"]
        if "focaccia" in ref:
            return ["Mistura", "Fermentação", "Cobertura", "Forno"]
        # O `coelhinho` SAIU desta linha em 23/09: ele casava por acidente, quando
        # o ref dele ainda era `animalzinho`, e por isso tinha três passos onde os
        # dois irmãos (`ursinho`, `porquinho`) tinham quatro — mesma massa, mesma
        # modelagem. O dono desempatou: "os 3 têm modelagem". Agora os três caem
        # juntos no padrão de baixo.
        if "brioche" in ref:
            return ["Mistura", "Descanso", "Forno"]
        if ref.startswith("massa-"):
            return ["Pesagem", "Mistura", "Fermentação"]
        if ref.startswith("recheio-"):
            return ["Pesagem", "Cocção", "Resfriamento"]
        if ref.startswith("manteiga-"):
            return ["Pesagem", "Mistura", "Resfriamento"]
        if ref in ("coelhinho", "ursinho", "porquinho"):
            return ["Mistura", "Fermentação", "Modelagem", "Forno"]
        return []

    def _max_started_minutes_for_recipe(self, ref: str) -> int:
        if "croissant" in ref or "chocolat" in ref or "folhado" in ref:
            return 150
        if "campagne" in ref:
            return 240
        if ref.startswith("massa-"):
            return 180
        if ref.startswith("recheio-"):
            return 90
        return 120

    def _assert_catalog_remote_purchase_data(self):
        from shopman.fiscalman.classification import from_metadata

        missing = []
        # Rotulagem de compra remota: hoje são ATRIBUTOS do registro, não mais
        # chaves soltas do metadata. O guarda continua o mesmo — quem vende de
        # longe declara alergênico, dieta e porção —, só mudou onde ele olha.
        required_attributes = ("alergenos", "dieta", "porcoes")
        # Todo produto publicado num canal onde o cliente compra de longe precisa
        # dos dados de compra remota (alergênicos, porções, fiscal). O WhatsApp
        # entra na lista porque o concierge vende sem o cliente ver a vitrine.
        # O PDV fica de fora: no balcão o cliente lê a embalagem, e o item que
        # vende só no balcão (publicado, remotos pausados) é a mercearia que
        # ainda não teve a embalagem digitada (beta 05/11, GES-10/CMP-08).
        listed_skus = ListingItem.objects.filter(
            listing__ref__in=("ifood", STOREFRONT_REF, "whatsapp"),
            listing__is_active=True,
            is_published=True,
        ).values_list("product__sku", flat=True).distinct()
        products = Product.objects.filter(
            sku__in=listed_skus,
            is_published=True,
        ).prefetch_related("keywords").order_by("sku")

        for product in products:
            gaps = []
            metadata = product.metadata if isinstance(product.metadata, dict) else {}
            for ref in required_attributes:
                # `is None` = não declarado. Lista vazia passa: é a casa
                # dizendo que conferiu e não há o que declarar.
                if attributes.get(product, ref) is None:
                    gaps.append(f"atributo.{ref}")
            fiscal = metadata.get("fiscal") if isinstance(metadata.get("fiscal"), dict) else {}
            if not fiscal:
                gaps.append("metadata.fiscal")
            else:
                # CFOP/CSOSN/origem/PIS-COFINS vêm do perfil fiscal (Fiscalman) na
                # emissão; por produto validamos só perfil + NCM (+ CEST se ST).
                classification = from_metadata(metadata)
                if classification.fiscal_profile is None:
                    gaps.append("metadata.fiscal.profile")
                for message in classification.errors():
                    gaps.append(f"metadata.fiscal ({message})")
            if product.unit_weight_g and not metadata.get("approx_dimensions"):
                gaps.append("metadata.approx_dimensions")
            if not product.keywords.exists():
                gaps.append("keywords")
            if not product.ingredients_text:
                gaps.append("ingredients_text")
            if not product.nutrition_facts:
                gaps.append("nutrition_facts")
            if gaps:
                missing.append(f"{product.sku}: {', '.join(gaps)}")

        if missing:
            raise CommandError(
                "Seed catalog remoto incompleto. Corrija os produtos publicados: "
                + "; ".join(missing)
            )

        self.stdout.write(f"  ✅ Dados remotos PDP: {products.count()} produtos completos")

    def _assert_storefront_products_orderable(self):
        from shopman.shop.projections import catalog_context

        blocked = []
        web_skus = ListingItem.objects.filter(
            listing__ref=STOREFRONT_REF,
            listing__is_active=True,
            is_published=True,
            is_sellable=True,
            product__is_published=True,
            product__is_sellable=True,
        ).values_list("product__sku", flat=True).distinct()
        products = Product.objects.filter(
            sku__in=web_skus,
            is_published=True,
            is_sellable=True,
        ).order_by("sku")
        for product in products:
            raw_availability = catalog_context.availability_for_sku(
                product.sku,
                channel_ref=STOREFRONT_REF,
                target_date=self._stock_opened_on,
            )
            availability = catalog_context.storefront_availability(
                raw_availability,
                is_sellable=product.is_sellable,
            )
            if not availability or not availability.get("can_order"):
                blocked.append(product.sku)

        if blocked:
            raise CommandError(
                "Seed storefront incompleto. Produtos publicados/vendáveis sem compra web: "
                + ", ".join(blocked)
            )

        self.stdout.write(f"  ✅ Compra web: {products.count()} produtos vendáveis orderable")

    # ────────────────────────────────────────────────────────────────
    # Clientes (Customers)
    # ────────────────────────────────────────────────────────────────

    def _seed_customers(self):
        self.stdout.write("  👥 Clientes...")

        # Faixas de preço: qual tabela cada cliente enxerga (`PriceTier.listing_ref`).
        # Varejo é o grupo PADRÃO: é nele que nasce o cadastro sem grupo escolhido
        # (o formulário do Gestor marca só o padrão, nunca o primeiro da lista).
        varejo, _ = PriceTier.objects.update_or_create(
            ref="varejo",
            defaults={"name": "Varejo", "is_default": True},
        )
        atacado, _ = PriceTier.objects.update_or_create(
            ref="atacado",
            defaults={"name": "Atacado"},
        )
        # Grupos comerciais com desconto automático (dono, 14/10/2026): o
        # desconto de cada um é a promoção `grupo-<ref>` logo abaixo, e o metadata
        # diz o tipo (B.I.), o arredondamento e a mensagem de economia.
        staff_tier, _ = PriceTier.objects.update_or_create(
            ref="staff",
            defaults={
                "name": "Equipe",
                "metadata": {
                    "discount_kind": "equipe",
                    "rounding": 50,
                    "savings_message": "Hoje você economizou {amount} por ser da Equipe",
                },
            },
        )
        PriceTier.objects.update_or_create(
            ref="alianca-francesa",
            defaults={
                "name": "Aliança Francesa",
                "metadata": {
                    "discount_kind": "parceiro",
                    "rounding": 50,
                    "savings_message": "Hoje você economizou {amount} por ser da Aliança Francesa",
                },
            },
        )

        customers_data = [
            ("CLI-001", "Maria", "Santos", "individual", varejo, "+5543991111111"),
            ("CLI-002", "Restaurante", "Sabor da Terra", "business", atacado, "+5543992222222"),
            ("CLI-003", "João", "Oliveira", "individual", varejo, "+5543993333333"),
            ("CLI-004", "Café", "Parisiense", "business", atacado, "+5543994444444"),
            ("CLI-005", "Ana", "Ferreira", "individual", varejo, "+5543995555555"),
            ("CLI-006", "Carlos", "Silva", "individual", staff_tier, "+5543996666666"),
            ("CLI-007", "Padaria", "do Bairro", "business", atacado, "+5543997777777")
        ]

        # Conta na casa (WP-10 do CASHMAN-PLAN): os dois clientes de negócio que
        # compram para revender e acertam por período. Só o Admin liga; aqui é o
        # retrato da Nelson, onde isso já existe de fato.
        house_accounts = {"CLI-002", "CLI-004"}

        customers = {}
        for ref, first, last, ctype, price_tier, phone in customers_data:
            extras = {}
            if ref == "CLI-001":
                extras["birthday"] = timezone.localdate()
            if ref in house_accounts:
                extras["metadata"] = {"house_account": True}
            c, _ = Customer.objects.update_or_create(
                ref=ref,
                defaults={
                    "first_name": first,
                    "last_name": last,
                    "customer_type": ctype,
                    "phone": phone,
                    **extras,
                },
            )
            if price_tier is not None:
                c.price_tiers.set([price_tier])
            # Clientes da casa que já falaram com a loja pelo WhatsApp: o número
            # está provado pelo canal. Sem a prova, o número não abre a conta
            # (D4, OC-08), e quem entra como estes clientes (o harness E2E, o
            # teste no ambiente de testes) ficaria trancado fora do código.
            ContactPoint.objects.update_or_create(
                customer=c,
                type="whatsapp",
                value_normalized=phone,
                defaults={
                    "is_primary": True,
                    "value_display": phone,
                    "is_verified": True,
                    "verification_method": ContactPoint.VerificationMethod.CHANNEL_ASSERTED,
                    "verified_at": timezone.now(),
                },
            )
            customers[ref] = c

        self._seed_customer_tags(customers)

        consented = self._seed_marketing_consent(customers)

        self.stdout.write(
            f"  ✅ {len(customers)} clientes, 3 faixas de preço, {consented} com consentimento de marketing"
        )
        return customers

    def _seed_marketing_consent(self, customers: dict) -> int:
        """Consentimento de WhatsApp — sem isto a audiência de campanha alcança NINGUÉM.

        A F1 deu um dono ao consentimento (`CommunicationConsent`) e a audiência passou a
        exigi-lo, corretamente. Só que o seed não criava nenhum: qualquer disparo resolvia
        zero destinatários, e o gestor não tinha como distinguir "regra errada" de "base
        sem consentimento". Feature que não se pode experimentar não existe para quem usa.

        **Nem todos consentem, de propósito.** Dois clientes ficam de fora para que o
        filtro seja visível na tela: o resumo do anúncio mostra "3 na faixa, 1 alcançado",
        e essa diferença é a LGPD funcionando, não um bug.
        """
        from shopman.guestman import ConsentService

        # Quem NÃO consente: fica de fora do disparo, e é isso que prova o filtro.
        without = {"CLI-004", "CLI-006"}

        granted = 0
        for ref, customer in customers.items():
            if ref in without or not (customer.phone or "").strip():
                continue
            try:
                ConsentService.grant_consent(customer.ref, "whatsapp", source="seed")
                granted += 1
            except Exception:
                self.stdout.write(f"  ⚠️  consentimento não gravado para {ref}")
        return granted

    # ────────────────────────────────────────────────────────────────
    # Canais (Orderman)
    # ────────────────────────────────────────────────────────────────

    def _seed_orders(self, products, customers, channels):
        self.stdout.write("  🛒 Pedidos...")

        now = timezone.now()
        order_count = 0
        customer_list = list(customers.values())
        product_list = list(products.values())
        channel_list = [channels["pdv"], channels[STOREFRONT_REF], channels["whatsapp"]]

        # Seasonal demand multiplier based on current month
        current_month = now.month
        if current_month in (10, 11, 12, 1, 2, 3):   # hot season
            season_multiplier = 1.1
        elif current_month in (6, 7, 8):               # cold season
            season_multiplier = 1.2
        else:                                           # mild
            season_multiplier = 1.0

        # O primeiro pedido de ONTEM (no fuso da loja) é da Ana Ferreira (CLI-005): a
        # jornada J7 do Gestor a acha pelo nome e amplia o período até ele. O sorteio
        # de cliente segue consumido igual; só esse pedido troca de dona. Sem isto,
        # havia seed com pedido dela ontem e seed sem, conforme a hora em que rodava,
        # e a J7 caía ao acaso (#3295).
        yesterday_anchor = customers.get("CLI-005")
        local_yesterday = timezone.localdate() - timedelta(days=1)

        for days_ago in range(35):  # 5 weeks of history
            day = now - timedelta(days=days_ago)
            weekday = day.weekday()  # 0=Mon, 4=Fri, 5=Sat, 6=Sun

            # Dia sem expediente não gera pedido. Quem responde "a loja abre
            # nesse dia?" é o calendário (Shop.opening_hours + feriados), nunca
            # um literal aqui — no staging 24/7 a resposta muda, e um literal
            # deixaria buracos de domingo num histórico de loja que abre todo dia.
            if not self._shop_operates_on(day.date()):
                continue

            # Base order count
            base_orders = random.randint(8, 15) if days_ago < 2 else random.randint(5, 10)

            # Weekday multiplier
            if weekday in (4, 5):    # Fri, Sat — alta demanda
                day_mult = 1.3
            elif weekday == 0:        # Mon — dia mais fraco (padrão dos XMLs NFC-e)
                day_mult = 0.85
            else:
                day_mult = 1.0

            # Volume de exemplos reduzido à metade (0.5): o board de pedidos fica legível
            # para demo/QA sem inflar a tela. O histórico segue representativo dos padrões
            # de dia/estação — só menos denso.
            num_orders = max(1, int(base_orders * day_mult * season_multiplier * 0.5))

            for _ in range(num_orders):
                channel = random.choice(channel_list)
                customer = random.choice(customer_list)
                # Horário de operação: 9h–18h (último pedido até ~17h59)
                max_hour = 17

                if days_ago == 0:
                    # Only completed orders from earlier today (morning hours)
                    morning_ceiling = max(9, now.hour - 2)
                    if morning_ceiling <= 9:
                        continue  # loja abriu há pouco — sem histórico concluído ainda
                    hour = random.randint(9, morning_ceiling)
                    minute = random.randint(0, 59)
                    status = "completed"
                else:
                    hour = random.randint(9, max_hour)
                    minute = random.randint(0, 59)
                    status = "completed"

                order_time = day.replace(hour=hour, minute=minute, second=0, microsecond=0)
                if yesterday_anchor is not None and timezone.localtime(order_time).date() == local_yesterday:
                    customer, yesterday_anchor = yesterday_anchor, None

                # Random items
                num_items = random.randint(1, 4)
                selected_products = random.sample(product_list, min(num_items, len(product_list)))

                items_data = []
                total_q = 0
                for prod in selected_products:
                    qty = random.randint(1, 5)
                    price_q = prod.base_price_q
                    line_total_q = price_q * qty
                    total_q += line_total_q
                    items_data.append({
                        "sku": prod.sku,
                        "name": prod.name,
                        "qty": qty,
                        "unit_price_q": price_q,
                        "line_total_q": line_total_q,
                    })

                ref = self._new_order_ref(channel.ref, order_time.date())

                # Get customer phone from contact points
                cp = customer.contact_points.filter(type="whatsapp").first()
                handle_ref = cp.value_normalized if cp else ""

                order = Order.objects.create(
                    ref=ref,
                    channel_ref=channel.ref,
                    session_key=generate_session_key(),
                    status=status,
                    total_q=total_q,
                    handle_type="phone",
                    handle_ref=handle_ref,
                    created_at=order_time,
                    # ⚠️ `customer_ref` é o ELO que o histórico do cliente usa
                    # (`CustomerOrderHistoryService` filtra por `data__customer_ref`). Sem
                    # ele, 1.169 pedidos existiam e NENHUM era atribuível: todo
                    # `CustomerInsight` nascia vazio, RFM dizia "lost" para todo mundo e
                    # todo público comportamental do Marketing resolvia zero.
                    # `customer`: o nome e o telefone que todo canal real grava no pedido
                    # (a loja, o que a pessoa digita; o PDV, o do cadastro). Sem eles o
                    # Histórico não achava a cliente pelo nome e a lista mostrava só o
                    # telefone (#2878, J7).
                    data={
                        "customer_ref": customer.ref,
                        "customer": {"name": customer.name, "phone": customer.phone or ""},
                        "fulfillment_type": "pickup",
                        "availability_decision": {"approved": True, "source": "seed", "decisions": []},
                    },
                    # ⚠️ `snapshot["items"]` é o que o HISTÓRICO do cliente lê
                    # (`CustomerOrderHistoryService` → `OrderSummary.items` → favoritos e
                    # recompra). Em produção quem grava é o `CommitService`, a partir da
                    # sessão; o seed cria o Order direto e pulava — então
                    # `favorite_products` nascia vazio e "comprou nos últimos N dias"
                    # resolvia ZERO, calado.
                    #
                    # Vai na CRIAÇÃO porque `snapshot` é campo SELADO: o orderman levanta
                    # `ImmutabilityError` em qualquer escrita posterior, e está certo.
                    snapshot={"items": items_data},
                )
                self._stamp_order(order, order_time)

                for _idx, item in enumerate(items_data):
                    OrderItem.objects.create(
                        order=order,
                        line_id=f"L-{uuid.uuid4().hex[:8]}",
                        sku=item["sku"],
                        name=item["name"],
                        qty=Decimal(str(item["qty"])),
                        unit_price_q=item["unit_price_q"],
                        line_total_q=item["line_total_q"],
                    )

                # Create events
                self._create_order_event(
                    order=order,
                    type="status_change",
                    seq=0,
                    payload={"new_status": "new"},
                    created_at=order_time,
                )

                if status in ("accepted", "preparing", "ready", "completed"):
                    self._create_order_event(
                        order=order,
                        type="status_change",
                        seq=1,
                        payload={"new_status": "accepted"},
                        created_at=order_time + timedelta(minutes=2),
                    )

                if status in ("preparing", "ready", "completed"):
                    self._create_order_event(
                        order=order,
                        type="status_change",
                        seq=2,
                        payload={"new_status": "preparing"},
                        created_at=order_time + timedelta(minutes=5),
                    )

                if status == "completed":
                    self._create_order_event(
                        order=order,
                        type="status_change",
                        seq=3,
                        payload={"new_status": "completed"},
                        created_at=order_time + timedelta(minutes=15),
                    )

                order_count += 1

        # ── Live orders — timestamps in minutes, not hours ────────────────
        # These represent what's happening RIGHT NOW in the kitchen/counter.
        from shopman.shop.handlers.production_order_sync import link_order_to_work_orders

        # O pedido aberto reserva pelo caminho do commit (``Order.data["hold_ids"]``): é
        # a régua das reservas que a Produção, a loja, o PDV e o Gestor leem (#3665).
        from shopman.shop.services.stock import hold as hold_order_stock

        # Coluna "Entrada" (status new) fica VAZIA de propósito: assim dá para testar a
        # CHEGADA de pedidos novos ao vivo sem ruído. O board nasce com o que já está em
        # andamento (em preparo / confirmado / pronto). Cenários determinísticos de borda
        # (ex.: iFood parado) continuam em _seed_security_reliability_edges.
        # O pedido em andamento leva só o que a vitrine tem agora, e com folga: 5 pedidos
        # de até 3 itens de até 3 un. somam no máximo 15 de um SKU. Com produto sem saldo
        # hoje a reserva falhava e o pedido virava aviso de falta (#3665).
        live_products = [p for p in product_list if STOCK_VITRINE.get(p.sku, 0) >= 15]
        live_specs = [
            ("preparing", random.randint(5, 15)),
            ("preparing", random.randint(5, 15)),
            ("accepted",  random.randint(2, 5)),
            ("accepted",  random.randint(2, 5)),
            # Pronto há 5 min: a trilha anda até 3 min depois da abertura, e com
            # 1 min o "pronto" e o ticket da cozinha concluíam no futuro.
            ("ready",      5)
        ]

        for live_status, minutes_ago in live_specs:
            channel = random.choice(channel_list)
            customer = random.choice(customer_list)
            order_time = now - timedelta(minutes=minutes_ago)

            num_items = random.randint(1, 3)
            selected_products = random.sample(live_products, min(num_items, len(live_products)))

            items_data = []
            total_q = 0
            for prod in selected_products:
                qty = random.randint(1, 3)
                price_q = prod.base_price_q
                line_total_q = price_q * qty
                total_q += line_total_q
                items_data.append({
                    "sku": prod.sku,
                    "name": prod.name,
                    "qty": qty,
                    "unit_price_q": price_q,
                    "line_total_q": line_total_q,
                })

            ref = self._new_order_ref(channel.ref, order_time.date())
            cp = customer.contact_points.filter(type="whatsapp").first()
            handle_ref = cp.value_normalized if cp else ""

            order = Order.objects.create(
                ref=ref,
                channel_ref=channel.ref,
                session_key=generate_session_key(),
                status=live_status,
                total_q=total_q,
                handle_type="phone",
                handle_ref=handle_ref,
                created_at=order_time,
                # `customer_ref`: o elo que o histórico do cliente usa. Ver o gêmeo acima.
                # `payment`: pedido sem forma de pagamento não existe (dono, 06/11,
                # GES-03). Em andamento, ninguém pagou ainda: recebe na retirada.
                # `fulfillment_type`: sem ele, o cartão do PDV dizia "Retirada" e o
                # painel, "entregar no endereço" (beta 07/11).
                data={
                    "customer_ref": customer.ref,
                    "customer": {"name": customer.name, "phone": customer.phone or ""},
                    "fulfillment_type": "pickup",
                    "availability_decision": {"approved": True, "source": "seed", "decisions": []},
                    "payment": self._live_order_payment(channel.ref, total_q),
                },
                # `snapshot["items"]`: o que o histórico do cliente lê. Ver o gêmeo acima.
                snapshot={"items": items_data},
            )
            self._stamp_order(order, order_time)

            for item in items_data:
                OrderItem.objects.create(
                    order=order,
                    line_id=f"L-{uuid.uuid4().hex[:8]}",
                    sku=item["sku"],
                    name=item["name"],
                    qty=Decimal(str(item["qty"])),
                    unit_price_q=item["unit_price_q"],
                    line_total_q=item["line_total_q"],
                )

            # Events: realistic minute progression
            self._create_order_event(
                order=order,
                type="status_change",
                seq=0,
                payload={"new_status": "new"},
                created_at=order_time,
            )

            if live_status in ("accepted", "preparing", "ready"):
                self._create_order_event(
                    order=order,
                    type="status_change",
                    seq=1,
                    payload={"new_status": "accepted"},
                    created_at=order_time + timedelta(minutes=1),
                )

            if live_status in ("preparing", "ready"):
                self._create_order_event(
                    order=order,
                    type="status_change",
                    seq=2,
                    payload={"new_status": "preparing"},
                    created_at=order_time + timedelta(minutes=2),
                )

                from shopman.shop.services.kds import dispatch
                tickets = dispatch(order)

                if live_status == "ready":
                    self._create_order_event(
                        order=order,
                        type="status_change",
                        seq=3,
                        payload={"new_status": "ready"},
                        created_at=order_time + timedelta(minutes=3),
                    )
                    for ticket in tickets:
                        ticket.status = "done"
                        ticket.completed_at = order_time + timedelta(minutes=3)
                        ticket.save(update_fields=["status", "completed_at"])

            if live_status in ("accepted", "preparing", "ready"):
                hold_order_stock(order)
                link_order_to_work_orders(order=order, event_type="status_changed", actor="seed")

            order_count += 1

        # Deterministic production-dependent order so Pedidos and Produção
        # always demonstrate the visual sync from WP-BS-9.
        produced_product = products.get("CRO") or products.get("TRADI")
        if produced_product:
            customer = customer_list[0]
            channel = channels["pdv"]
            order_time = now - timedelta(minutes=6)
            ref = self._new_order_ref(channel.ref, order_time.date())
            sync_order = Order.objects.create(
                ref=ref,
                channel_ref=channel.ref,
                session_key=generate_session_key(),
                status=Order.Status.ACCEPTED,
                total_q=produced_product.base_price_q * 3,
                handle_type="phone",
                handle_ref=customer.contact_points.filter(type="whatsapp").values_list("value_normalized", flat=True).first() or "",
                created_at=order_time,
                data={
                    "customer": {"name": customer.name},
                    "payment": {"method": "cash"},
                    "fulfillment_type": "pickup",
                    "availability_decision": {"approved": True, "source": "seed", "decisions": []},
                },
                snapshot={"items": [{
                    "sku": produced_product.sku,
                    "name": produced_product.name,
                    "qty": 3,
                    "unit_price_q": produced_product.base_price_q,
                    "line_total_q": produced_product.base_price_q * 3,
                }]},
            )
            self._stamp_order(sync_order, order_time)
            OrderItem.objects.create(
                order=sync_order,
                line_id=f"L-{uuid.uuid4().hex[:8]}",
                sku=produced_product.sku,
                name=produced_product.name,
                qty=Decimal("3"),
                unit_price_q=produced_product.base_price_q,
                line_total_q=produced_product.base_price_q * 3,
            )
            self._create_order_event(
                order=sync_order,
                type="status_change",
                seq=0,
                payload={"new_status": "new"},
                created_at=order_time,
            )
            self._create_order_event(
                order=sync_order,
                type="status_change",
                seq=1,
                payload={"new_status": "accepted"},
                created_at=order_time + timedelta(minutes=1),
            )
            hold_order_stock(sync_order)
            link_order_to_work_orders(order=sync_order, event_type="status_changed", actor="seed")
            order_count += 1

        # ── iFood operational orders ──────────────────────────────────────────
        if "ifood" in channels:
            ifood_ch = channels["ifood"]
            # Da vitrine, como os pedidos ao vivo: o pedido do iFood reserva de verdade
            # (com o café, que se vende sem estoque, a reserva era só o marcador).
            prod_b = live_products[1] if len(live_products) > 1 else live_products[0]

            # iFood order: confirmed (in queue, being handled). Nenhum pedido "new" aqui —
            # a coluna Entrada nasce vazia para testar a chegada de pedidos ao vivo.
            ref_confirmed = self._new_order_ref(ifood_ch.ref, (now - timedelta(minutes=9)).date())
            order_accepted = Order.objects.create(
                ref=ref_confirmed,
                channel_ref=ifood_ch.ref,
                session_key=generate_session_key(),
                status="accepted",
                total_q=prod_b.base_price_q,
                handle_type="phone",
                handle_ref="",
                created_at=now - timedelta(minutes=9),
                data={
                    "customer": {"name": "Rafael iFood"},
                    "payment": {"method": "external", "timing": "external"},
                    "fulfillment_type": "delivery",
                    "availability_decision": {"approved": True, "source": "seed", "decisions": []},
                },
                snapshot={"items": [{
                    "sku": prod_b.sku,
                    "name": prod_b.name,
                    "qty": 1,
                    "unit_price_q": prod_b.base_price_q,
                    "line_total_q": prod_b.base_price_q,
                }]},
            )
            self._stamp_order(order_accepted, now - timedelta(minutes=9))
            OrderItem.objects.create(
                order=order_accepted,
                line_id=f"L-{uuid.uuid4().hex[:8]}",
                sku=prod_b.sku,
                name=prod_b.name,
                qty=Decimal("1"),
                unit_price_q=prod_b.base_price_q,
                line_total_q=prod_b.base_price_q,
            )
            self._create_order_event(
                order=order_accepted,
                type="status_change",
                seq=0,
                payload={"new_status": "new"},
                created_at=now - timedelta(minutes=9),
            )
            self._create_order_event(
                order=order_accepted,
                type="status_change",
                seq=1,
                payload={"new_status": "accepted"},
                created_at=now - timedelta(minutes=7),
            )
            hold_order_stock(order_accepted)
            link_order_to_work_orders(order=order_accepted, event_type="status_changed", actor="seed")

            order_count += 1
            self.stdout.write("  ✅ 1 pedido iFood operacional adicionado")

        production_history_count = self._seed_production_demand_history(products, channels, now)
        order_count += production_history_count

        self.stdout.write(
            f"  ✅ {order_count} pedidos (35 dias + live + iFood + historico producao)"
        )

    def _seed_fiscal_example(self):
        """Um pedido concluído com NFC-e de HOMOLOGAÇÃO já 'emitida' (exemplo ilustrativo).

        Serve de "lampejo": o cupom aparece em /fiscal/danfe/<ref>/ logo após o seed, sem
        depender de rede. É explicitamente HOMOLOGAÇÃO ("SEM VALOR FISCAL"). Para uma
        emissão REAL de ponta a ponta, configure FOCUS_NFE_CNPJ_EMITENTE e rode
        `manage.py fiscal_emit` — que sobrescreve com a nota autorizada de verdade.
        """
        from shopman.orderman.models import Order

        order = (
            Order.objects.filter(status="completed")
            .exclude(items=None)
            .order_by("-created_at")
            .first()
        )
        if order is None:
            return

        # Chave de acesso NFC-e (44 dígitos): cUF(41=PR)+AAMM+CNPJ+mod(65)+série+nNF+
        # tpEmis(2=homolog)+cNF+cDV. Formato realista; exemplo de homologação.
        # O cNF sai do pedido: a chave é única no FiscalDocument, e um seed rodado
        # de novo que escolha outro pedido não pode repetir a chave do anterior.
        now = timezone.now()
        cnf = int(hashlib.sha256(order.ref.encode()).hexdigest(), 16) % 10**8
        chave = f"41{now:%y%m}99999999000191650010000012342{cnf:08d}0"
        # O exemplo não é autorizado na SEFAZ. Não fabrique uma consulta com
        # hash fictício: só uma emissão real do provedor fornece esse QR.

        data = order.data or {}
        data.setdefault("fiscal", {})["issue_document"] = True
        data.setdefault("customer", {}).setdefault("name", "Consumidor Final")
        data.setdefault("payment", {})["method"] = data.get("payment", {}).get("method") or "pix"
        order.data = data
        order.save(update_fields=["data", "updated_at"])

        # A nota mora no FiscalDocument (D-037, #3428), gravada pelo mesmo serviço
        # da emissão; o pedido não guarda nada dela (#3448).
        from django.db import transaction
        from shopman.fiscalman import services as fiscal_documents
        from shopman.fiscalman.contracts import FiscalDocumentResult

        with transaction.atomic():
            # Seed rodado de novo sobre o mesmo pedido: a nota que ele já tem fica.
            if fiscal_documents.document_for(order.ref) is None:
                fiscal_documents.record_authorized(
                    order.ref,
                    FiscalDocumentResult(
                        success=True,
                        access_key=chave,
                        document_number=1234,
                        document_series=1,
                        protocol_number=f"141{now:%y}0000012345",
                        danfe_url=f"https://homologacao.focusnfe.com.br/danfe/nfce/{chave}.pdf",
                        xml_url=f"https://homologacao.focusnfe.com.br/notas/nfce/{chave}.xml",
                        status="authorized",
                    ),
                )
        self.stdout.write(f"  🧾 NFC-e exemplo (homologação) no pedido {order.ref} — /fiscal/danfe/{order.ref}/")

    def _seed_security_reliability_edges(self, products, customers, channels):
        """Deterministic edge scenarios for adversarial QA and Omotenashi drills."""
        self.stdout.write("  🧪 Cenários de segurança/confiabilidade...")

        now = timezone.now()
        web = channels.get(STOREFRONT_REF)
        product = products.get("CRO") or next(iter(products.values()), None)
        if web is None or product is None:
            self.stdout.write("  ⏭️  Sem canal web/produto para cenários de borda")
            return

        low_attention = customers.get("CLI-001")
        if low_attention:
            low_attention.metadata = {
                **(low_attention.metadata if isinstance(low_attention.metadata, dict) else {}),
                "seed_persona": "low_attention",
                "qa_notes": [
                    "tende a clicar duas vezes em confirmar",
                    "abandona pagamento PIX e volta pelo tracking",
                    "precisa de mensagens curtas e recuperação clara"],
            }
            low_attention.save(update_fields=["metadata"])

        created = 0

        pending = self._create_edge_order(
            seed_key="security:payment-pending-near-expiry",
            channel_ref=web.ref,
            status=Order.Status.ACCEPTED,
            product=product,
            qty=Decimal("2"),
            customer=low_attention,
            created_at=now - timedelta(minutes=4),
            data={
                "customer": {"name": getattr(low_attention, "name", "Cliente distraído")},
                "payment": {
                    "method": "pix",
                    "amount_q": product.base_price_q * 2,
                    "expires_at": (now + timedelta(minutes=6)).replace(microsecond=0).isoformat(),
                },
                "fulfillment_type": "pickup",
                "edge_case": "low_attention_payment_pending",
                "availability_decision": {"approved": True, "source": "seed:edge", "decisions": []},
            },
        )
        if pending:
            self._attach_edge_payment_intent(
                pending,
                method=PaymentIntent.Method.PIX,
                status=PaymentIntent.Status.PENDING,
                gateway=self._pix_gateway(),
                gateway_id="seed-edge-pix-pending",
                expires_at=now + timedelta(minutes=6),
            )
            created += 1

        expired = self._create_edge_order(
            seed_key="security:payment-expired-low-attention",
            channel_ref=web.ref,
            status=Order.Status.ACCEPTED,
            product=product,
            qty=Decimal("1"),
            customer=low_attention,
            created_at=now - timedelta(minutes=18),
            data={
                "customer": {"name": getattr(low_attention, "name", "Cliente distraído")},
                "payment": {
                    "method": "pix",
                    "amount_q": product.base_price_q,
                    "expires_at": (now - timedelta(minutes=3)).replace(microsecond=0).isoformat(),
                },
                "fulfillment_type": "pickup",
                "edge_case": "low_attention_payment_expired",
                "availability_decision": {"approved": True, "source": "seed:edge", "decisions": []},
            },
        )
        if expired:
            self._attach_edge_payment_intent(
                expired,
                method=PaymentIntent.Method.PIX,
                status=PaymentIntent.Status.PENDING,
                gateway=self._pix_gateway(),
                gateway_id="seed-edge-pix-expired",
                expires_at=now - timedelta(minutes=3),
            )
            created += 1

        # Cenário "iFood parado" (pedido NEW há 46min + alerta stale) foi omitido de
        # propósito: a coluna Entrada nasce 100% vazia para testar a chegada de pedidos
        # novos ao vivo. O comportamento do alerta stale_new_order segue coberto em testes.

        self.stdout.write(f"  ✅ {created} cenários determinísticos de borda")

    def _create_edge_order(
        self,
        *,
        seed_key: str,
        channel_ref: str,
        status: str,
        product,
        qty: Decimal,
        customer,
        created_at: datetime,
        data: dict,
        external_ref: str | None = None,
    ) -> Order | None:
        existing = Order.objects.filter(snapshot__seed_key=seed_key).first()
        if existing:
            return None

        total_q = int(qty * product.base_price_q)
        ref = self._new_order_ref(channel_ref, created_at.date())
        handle_ref = ""
        if customer is not None:
            handle_ref = (
                customer.contact_points.filter(type="whatsapp")
                .values_list("value_normalized", flat=True)
                .first()
                or customer.phone
                or ""
            )
            data.setdefault("customer_ref", customer.ref)

        order = Order.objects.create(
            ref=ref,
            channel_ref=channel_ref,
            session_key=f"seed-edge-{ref}",
            status=status,
            total_q=total_q,
            handle_type="phone" if handle_ref else "marketplace_order",
            handle_ref=handle_ref,
            external_ref=external_ref,
            snapshot={
                "seed": "nelson",
                "seed_namespace": "security_reliability_edges",
                "seed_key": seed_key,
            },
            data=data,
        )
        self._stamp_order(order, created_at)
        OrderItem.objects.create(
            order=order,
            line_id=f"L-{uuid.uuid4().hex[:8]}",
            sku=product.sku,
            name=product.name,
            qty=qty,
            unit_price_q=product.base_price_q,
            line_total_q=total_q,
            meta={"seed": "nelson", "source": "security_reliability_edges"},
        )
        self._create_order_event(
            order=order,
            type="status_change",
            seq=0,
            payload={"new_status": status, "source": "seed:edge"},
            created_at=created_at,
        )
        return order

    def _pix_gateway(self) -> str:
        """Gateway do adapter de Pix EM USO — a cobrança semeada nasce como ele a criaria.

        O seed gravava ``efi`` fixo. Num ambiente com o Pix simulado (o alpha),
        o estorno de um pedido cancelado ia para o caminho da Efí com uma cobrança
        que nunca existiu lá, a trava de ambiente recusava e o Gestor recebia
        ``payment_reconciliation_failed`` crítico a cada reseed.
        """
        from shopman.shop.adapters import get_adapter
        from shopman.shop.services.payment import _gateway_for_adapter

        return _gateway_for_adapter(get_adapter("payment", method="pix")) or "mock"

    @staticmethod
    def _pix_gateway_data(gateway: str) -> dict:
        """Cobrança Efí carrega o ambiente de origem, como o adapter grava."""
        if gateway != "efi":
            return {}
        sandbox = (getattr(settings, "SHOPMAN_EFI", {}) or {}).get("sandbox", True)
        return {"provider_environment": "sandbox" if sandbox else "production"}

    def _attach_edge_payment_intent(
        self,
        order: Order,
        *,
        method: str,
        status: str,
        gateway: str,
        gateway_id: str,
        expires_at=None,
        captured_at=None,
    ) -> None:
        # A cobrança nasce junto com o pedido, não na hora do seed. O
        # ``created_at`` entra no próprio insert, com a data do pedido.
        intent = _insert_dated(
            PaymentIntent(
                ref=f"PI-EDGE-{uuid.uuid4().hex[:10].upper()}",
                order_ref=order.ref,
                method=method,
                status=status,
                amount_q=order.total_q,
                gateway=gateway,
                gateway_data=self._pix_gateway_data(gateway),
                gateway_id=f"{gateway_id}-{order.ref}",
                expires_at=expires_at,
                captured_at=captured_at,
            ),
            order.created_at,
        )
        payment = dict((order.data or {}).get("payment") or {})
        payment["intent_ref"] = intent.ref
        if status == PaymentIntent.Status.CAPTURED:
            # A transação é imutável: a data entra no próprio insert.
            _insert_dated(
                PaymentTransaction(
                    intent=intent,
                    type=PaymentTransaction.Type.CAPTURE,
                    amount_q=order.total_q,
                    gateway_id=intent.gateway_id,
                ),
                captured_at or order.created_at,
            )
        order.data = {**(order.data or {}), "payment": payment}
        order.save(update_fields=["data", "updated_at"])

    def _seed_production_demand_history(self, products, channels, now) -> int:
        """Stable same-weekday demand rows for Craftsman production suggestions."""
        pdv = channels["pdv"]
        # Demanda semanal ≈ produção típica de cada SKU (QA Pablo: o Sugerido
        # nasce de histórico + encomendas — deve sair PRÓXIMO do planejado,
        # nunca zerado/baixinho). 4 semanas com variação realista por SKU.
        def weeks(base: int) -> list[Decimal]:
            return [
                Decimal(str(max(1, round(base * factor))))
                for factor in (1.05, 1.15, 0.9, 1.1)
            ]

        # Espelha o production_plan calibrado com os XMLs de NFC-e (o Sugerido
        # deve sair PRÓXIMO do planejado — ver comentário acima).
        history = {
            "TRADI": weeks(22),
            "CPG": weeks(16),
            "CI": weeks(24),
            "FORMA": weeks(18),
            "KUP": weeks(8),
            "CRO": weeks(42),
            "PCHOC": weeks(36),
            "COE": weeks(16),
            "MDLN": weeks(68),
        }
        # Ancora no localdate (fuso da loja), não em now(): o backend de demanda
        # filtra o histórico por __week_day, que extrai o dia convertendo para
        # settings.TIME_ZONE. Perto da meia-noite UTC, now() cai no dia UTC — um
        # dia-da-semana adiante do fuso local — e a sugestão do mesmo-dia-da-semana
        # nasce zerada. localdate() faz histórico e consulta baterem no mesmo fuso.
        #
        # Duas âncoras porque a sugestão amostra o dia PLANEJADO: o padeiro
        # planeja hoje na tela e amanhã pelo comando, então os dois dias-da-semana
        # precisam de histórico. Uma âncora só deixaria metade dos casos de QA
        # com sugestão vazia.
        today = timezone.localdate()
        anchors = {today, today + timedelta(days=1)}
        created_or_updated = 0
        for sku, quantities in history.items():
            product = products.get(sku)
            if product is None:
                continue
            for anchor, (index, qty) in (
                (anchor, pair)
                for anchor in sorted(anchors)
                for pair in enumerate(quantities, start=1)
            ):
                order_time = timezone.make_aware(
                    datetime.combine(anchor - timedelta(days=7 * index), time(hour=10, minute=15))
                )
                seed_key = f"production-demand-history:{sku}:{anchor.weekday()}:{index}"
                # No perfil qa a ref precisa ser previsível/idempotente: _new_order_ref
                # sorteia sufixo via secrets (não-semeável), então usamos ref literal.
                if getattr(self, "profile", "demo") == "qa":
                    ref = f"QADH-{sku}-{anchor.weekday()}{index}"
                else:
                    ref = self._new_order_ref(pdv.ref, order_time.date())
                total_q = int(qty * product.base_price_q)
                order = Order.objects.filter(snapshot__seed_key=seed_key).first()
                if order is None:
                    order = Order.objects.create(
                        ref=ref,
                        channel_ref=pdv.ref,
                        session_key=f"seed-{ref}",
                        status=Order.Status.COMPLETED,
                        snapshot={
                            "seed": "nelson",
                            "source": "production_demand_history",
                            "seed_key": seed_key,
                        },
                        data={"availability_decision": {"approved": True, "source": "seed", "decisions": []}},
                        total_q=total_q,
                        completed_at=order_time,
                    )
                    self._stamp_order(order, order_time)
                    self._create_order_event(
                        order=order,
                        type="status_change",
                        seq=0,
                        payload={"new_status": "completed", "source": "seed"},
                        created_at=order_time,
                    )
                else:
                    Order.objects.filter(pk=order.pk).update(
                        status=Order.Status.COMPLETED,
                        completed_at=order_time,
                    )
                Order.objects.filter(pk=order.pk).update(created_at=order_time, updated_at=order_time)
                OrderItem.objects.update_or_create(
                    order=order,
                    line_id="production-history",
                    defaults={
                        "sku": sku,
                        "name": product.name,
                        "qty": qty,
                        "unit_price_q": product.base_price_q,
                        "line_total_q": total_q,
                        "meta": {"seed": "nelson", "source": "production_demand_history"},
                    },
                )
                created_or_updated += 1
        return created_or_updated

    # ────────────────────────────────────────────────────────────────
    # Cenários nomeados determinísticos (perfil qa) — Fase 2
    # ────────────────────────────────────────────────────────────────

    # Caminho linear canônico de status para reconstruir a trilha de eventos.
    _QA_STATUS_PATH = [
        Order.Status.NEW,
        Order.Status.ACCEPTED,
        Order.Status.PREPARING,
        Order.Status.READY,
        Order.Status.DISPATCHED,
        Order.Status.DELIVERED,
        Order.Status.COMPLETED
    ]

    def _qa_line(self, product, qty: int, name: str | None = None) -> dict:
        return {
            "sku": product.sku,
            "name": name or product.name,
            "qty": qty,
            "unit_price_q": product.base_price_q,
            "line_total_q": product.base_price_q * qty,
        }

    def _qa_status_events(self, order: Order, created_at: datetime, until: datetime) -> None:
        """Reconstrói a trilha de eventos até o status atual (determinística).

        Duas coerências que a tela de detalhe lê (beta 05/11, CEN-10):

        * pedido que não é de entrega não passa por "Saiu para entrega" nem por
          "Entregue": a retirada vai de pronto direto a concluído;
        * nenhum passo fica depois de ``until`` (a conclusão, ou o agora): a
          trilha andava um minuto por passo a partir da abertura e podia terminar
          no futuro, ou longe da hora em que o pedido foi carimbado.
        """
        status = order.status
        if status == Order.Status.CANCELLED:
            path = [Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.CANCELLED]
        elif status == Order.Status.RETURNED:
            path = [
                Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.PREPARING,
                Order.Status.READY, Order.Status.DISPATCHED, Order.Status.DELIVERED,
                Order.Status.RETURNED
            ]
        else:
            idx = self._QA_STATUS_PATH.index(status)
            path = self._QA_STATUS_PATH[: idx + 1]
        if (order.data or {}).get("fulfillment_type") != "delivery":
            path = [
                step for step in path
                if step not in (Order.Status.DISPATCHED, Order.Status.DELIVERED) or step == status
            ]
        for seq, step in enumerate(path):
            self._create_order_event(
                order=order,
                type="status_change",
                seq=seq,
                payload={"new_status": step, "source": "seed:qa"},
                created_at=min(created_at + timedelta(minutes=seq), until),
            )

    def _make_qa_order(
        self,
        *,
        ref: str,
        channel_ref: str,
        status: str,
        items: list[dict],
        data: dict,
        minutes_ago: int = 0,
        created_at: datetime | None = None,
        completed_at: datetime | None = None,
        handle_ref: str = "",
        handle_type: str = "phone",
        external_ref: str | None = None,
    ) -> Order:
        now = timezone.now()
        # ``created_at`` explícito é a hora do fato (venda em conta das 7h20);
        # sem ele, o pedido abriu ``minutes_ago`` atrás. Nunca no futuro.
        created_at = min(created_at or now - timedelta(minutes=minutes_ago), now)
        total_q = sum(item["line_total_q"] for item in items)
        order_data = {
            "availability_decision": {"approved": True, "source": "seed:qa", "decisions": []},
            **data,
        }
        if status in (Order.Status.COMPLETED, Order.Status.DELIVERED):
            completed_at = min(max(completed_at or created_at + timedelta(minutes=15), created_at), now)
        else:
            completed_at = None
        order = Order.objects.create(
            ref=ref,
            channel_ref=channel_ref,
            session_key=f"seed-qa-{ref}",
            status=status,
            total_q=total_q,
            handle_type=handle_type,
            handle_ref=handle_ref,
            external_ref=external_ref,
            completed_at=completed_at,
            snapshot={"seed": "nelson", "seed_namespace": "qa", "seed_key": ref, "items": items},
            data=order_data,
        )
        self._stamp_order(order, created_at)
        if status in (Order.Status.NEW, Order.Status.ACCEPTED, Order.Status.PREPARING, Order.Status.READY):
            # O pedido aberto reserva como no commit: a régua das reservas é a que a
            # Produção, a loja e o Gestor leem (#3665).
            from shopman.shop.services.stock import hold as hold_order_stock

            hold_order_stock(order)
        for index, item in enumerate(items):
            OrderItem.objects.create(
                order=order,
                line_id=f"L-QA-{ref}-{index}",
                sku=item["sku"],
                name=item["name"],
                qty=Decimal(str(item["qty"])),
                unit_price_q=item["unit_price_q"],
                line_total_q=item["line_total_q"],
                meta={"seed": "nelson", "source": "qa"},
            )
        self._qa_status_events(order, created_at, until=completed_at or now)
        return order

    def _seed_qa_orders(self, products, customers, channels):
        """Cria os pedidos-cenário nomeados do perfil qa (refs QA-*)."""
        self.stdout.write("  🎯 Cenários qa nomeados (pedidos)...")

        def pick(*skus):
            for sku in skus:
                if sku in products:
                    return products[sku]
            return next(iter(products.values()))

        croissant = pick("CRO", "TRADI")
        baguete = pick("TRADI", "CRO")
        # Não o Pain au Chocolat: o lote de hoje dele é planejado e a vitrine não tem
        # dele, então o pedido pago e pronto não pode levá-lo (#3404).
        pain = pick("FORMA", "CRO")

        web = channels["web"].ref
        pdv = channels["pdv"].ref
        today = timezone.localdate()
        tomorrow = (today + timedelta(days=1)).isoformat()

        created = 0

        # ── QA-PREORDER-* — encomenda para amanhã (novo + confirmado) ─────────
        preorder_data = {
            "fulfillment_type": "delivery",
            "delivery_date": tomorrow,
            "delivery_time_slot": "slot-09",
            "is_preorder": True,
            "customer": {"name": "Cliente Encomenda QA"},
            # Pedido sem forma de pagamento não existe (dono, 06/11, GES-03).
            "payment": {"method": "cash", "collection": "on_delivery"},
        }
        self._make_qa_order(
            ref="QA-PREORDER-01",
            channel_ref=web,
            status=Order.Status.NEW,
            items=[self._qa_line(croissant, 6), self._qa_line(baguete, 4)],
            data={**preorder_data},
            minutes_ago=12,
        )
        self._make_qa_order(
            ref="QA-PREORDER-02",
            channel_ref=web,
            status=Order.Status.ACCEPTED,
            items=[self._qa_line(pain, 8)],
            data={**preorder_data, "customer": {"name": "Cliente Encomenda Confirmada QA"}},
            minutes_ago=30,
        )
        created += 2

        # ── QA-PAID-READY-* — pago (PIX/cartão capturado) em ready/dispatched ──
        paid_pix = self._make_qa_order(
            ref="QA-PAID-READY-01",
            channel_ref=web,
            status=Order.Status.READY,
            items=[self._qa_line(croissant, 3), self._qa_line(pain, 2)],
            data={
                "fulfillment_type": "pickup",
                "customer": {"name": "Cliente Pago PIX QA"},
                "payment": {"method": "pix"},
            },
            minutes_ago=18,
        )
        self._attach_edge_payment_intent(
            paid_pix,
            method=PaymentIntent.Method.PIX,
            status=PaymentIntent.Status.CAPTURED,
            gateway=self._pix_gateway(),
            gateway_id="seed-qa-pix-captured",
            captured_at=paid_pix.created_at + timedelta(minutes=3),
        )
        paid_card = self._make_qa_order(
            ref="QA-PAID-READY-02",
            channel_ref=web,
            status=Order.Status.DISPATCHED,
            items=[self._qa_line(baguete, 5)],
            data={
                "fulfillment_type": "delivery",
                "customer": {"name": "Cliente Pago Cartão QA"},
                "payment": {"method": "card"},
            },
            minutes_ago=22,
        )
        self._attach_edge_payment_intent(
            paid_card,
            method=PaymentIntent.Method.CARD,
            status=PaymentIntent.Status.CAPTURED,
            gateway="stripe",
            gateway_id="seed-qa-card-captured",
            captured_at=paid_card.created_at + timedelta(minutes=4),
        )
        created += 2

        # ── QA-RETURNED-01 — entregue, devolvido e estornado ──────────────────
        returned = self._make_qa_order(
            ref="QA-RETURNED-01",
            channel_ref=web,
            status=Order.Status.RETURNED,
            items=[self._qa_line(croissant, 4)],
            data={
                "fulfillment_type": "delivery",
                "customer": {"name": "Cliente Devolução QA"},
                "payment": {"method": "pix", "refunded": True},
                "return_reason": "produto danificado no transporte",
            },
            minutes_ago=180,
        )
        # Cobrança, captura e estorno com a data do pedido, não a do seed.
        returned_intent = _insert_dated(
            PaymentIntent(
                ref="PI-QA-RETURNED-01",
                order_ref=returned.ref,
                method=PaymentIntent.Method.PIX,
                status=PaymentIntent.Status.REFUNDED,
                amount_q=returned.total_q,
                gateway=self._pix_gateway(),
                gateway_data=self._pix_gateway_data(self._pix_gateway()),
                gateway_id=f"seed-qa-refunded-{returned.ref}",
                captured_at=returned.created_at + timedelta(minutes=5),
            ),
            returned.created_at,
        )
        _insert_dated(
            PaymentTransaction(
                intent=returned_intent,
                type=PaymentTransaction.Type.CAPTURE,
                amount_q=returned.total_q,
                gateway_id=returned_intent.gateway_id,
            ),
            returned_intent.captured_at,
        )
        _insert_dated(
            PaymentTransaction(
                intent=returned_intent,
                type=PaymentTransaction.Type.REFUND,
                amount_q=returned.total_q,
                gateway_id=f"{returned_intent.gateway_id}-refund",
            ),
            returned.created_at + timedelta(minutes=90),
        )
        returned.data = {
            **(returned.data or {}),
            "payment": {**(returned.data or {}).get("payment", {}), "intent_ref": returned_intent.ref},
        }
        returned.save(update_fields=["data", "updated_at"])
        OperatorAlert.objects.get_or_create(
            type="order_returned",
            order_ref=returned.ref,
            defaults={
                "severity": "warning",
                "message": f"Pedido {returned.ref} devolvido e estornado. Conferir motivo e estoque.",
            },
        )
        created += 1

        # ── QA-PIX-PENDING-01 — confirmado, PIX pendente (não pago) ───────────
        pix_pending = self._make_qa_order(
            ref="QA-PIX-PENDING-01",
            channel_ref=web,
            status=Order.Status.ACCEPTED,
            items=[self._qa_line(pain, 2), self._qa_line(baguete, 2)],
            data={
                "fulfillment_type": "pickup",
                "customer": {"name": "Cliente PIX Pendente QA"},
                "payment": {
                    "method": "pix",
                    "expires_at": (timezone.now() + timedelta(minutes=8)).replace(microsecond=0).isoformat(),
                },
            },
            minutes_ago=5,
        )
        self._attach_edge_payment_intent(
            pix_pending,
            method=PaymentIntent.Method.PIX,
            status=PaymentIntent.Status.PENDING,
            gateway=self._pix_gateway(),
            gateway_id="seed-qa-pix-pending",
            expires_at=timezone.now() + timedelta(minutes=8),
        )
        created += 1

        # ── QA-IFOOD-01 — canal marketplace (fluxo de cancelamento iFood) ─────
        if "ifood" in channels:
            self._make_qa_order(
                ref="QA-IFOOD-01",
                channel_ref=channels["ifood"].ref,
                status=Order.Status.ACCEPTED,
                items=[self._qa_line(croissant, 2)],
                data={
                    "fulfillment_type": "delivery",
                    "customer": {"name": "Cliente iFood QA"},
                    "payment": {"method": "external", "timing": "external"},
                    "origin_channel": "ifood",
                },
                minutes_ago=9,
                handle_type="marketplace_order",
                external_ref="IFOOD-QA-0001",
            )
            created += 1

        # ── QA-NOTES-01 — pedido web com observação do cliente (order_notes) ──
        self._make_qa_order(
            ref="QA-NOTES-01",
            channel_ref=web,
            status=Order.Status.PREPARING,
            items=[self._qa_line(baguete, 3)],
            data={
                "fulfillment_type": "pickup",
                "customer": {"name": "Cliente Observação QA"},
                "order_notes": "Bem assadinha, por favor. Cortar ao meio.",
                "payment": {"method": "cash"},
            },
            minutes_ago=8,
        )
        created += 1

        # ── QA-NAMED-ITEMS-01 — OrderItem.name preenchido (regressão SKU cru) ─
        self._make_qa_order(
            ref="QA-NAMED-ITEMS-01",
            channel_ref=pdv,
            status=Order.Status.PREPARING,
            items=[
                self._qa_line(croissant, 2, name="Croissant Tradicional"),
                self._qa_line(pain, 1)
            ],
            data={
                "fulfillment_type": "pickup",
                "customer": {"name": "Cliente Itens Nomeados QA"},
                "payment": {"method": "cash", "collection": "on_delivery"},
            },
            minutes_ago=6,
        )
        created += 1

        self.stdout.write(f"  ✅ {created} pedidos-cenário qa (refs QA-*)")

    def _seed_qa_production_stuck_batch(self):
        """WorkOrder iniciada ONTEM e ainda em andamento (fornada de dia anterior presa).

        Cenário do QA: uma fornada que ficou 'started' virando o dia. Identificável
        pelo source_ref ``seed:production:qa-stuck:*``. As WOs de hoje (cada estado) e
        o histórico já vêm de _seed_recipes (base estática determinística no qa).
        """
        from shopman.craftsman.models import WorkOrderEvent

        recipe = Recipe.objects.filter(ref="baguete").first()
        if recipe is None:
            return
        yesterday = timezone.localdate() - timedelta(days=1)
        tz_info = timezone.get_current_timezone()
        source_ref = f"seed:production:qa-stuck:{yesterday.isoformat()}:{recipe.ref}"
        started_at = datetime.combine(yesterday, time(5, 0), tzinfo=tz_info)

        work_order = WorkOrder.objects.filter(source_ref=source_ref).first()
        if work_order is None:
            work_order = WorkOrder(source_ref=source_ref)
        work_order.recipe = recipe
        work_order.output_sku = recipe.output_sku
        work_order.quantity = Decimal("30")
        work_order.finished = None
        work_order.status = WorkOrder.Status.STARTED
        work_order.target_date = yesterday
        work_order.started_at = started_at
        work_order.finished_at = None
        work_order.position_ref = "producao"
        work_order.operator_ref = "chef:ana"
        work_order.meta = {"seed": True, "scope": "qa-stuck", "qa_scenario": "stuck_previous_day_batch"}
        work_order.save()
        work_order.events.all().delete()
        for seq, (kind, when, payload) in enumerate([
            (WorkOrderEvent.Kind.PLANNED, datetime.combine(yesterday, time(3, 0), tzinfo=tz_info),
             {"quantity": "30", "recipe": recipe.ref, "output_sku": recipe.output_sku,
              "target_date": yesterday.isoformat(), "source_ref": source_ref}),
            (WorkOrderEvent.Kind.STARTED, started_at,
             {"quantity": "30", "operator_ref": "chef:ana", "note": "seed qa: fornada presa"})
        ]):
            event = WorkOrderEvent.objects.create(
                work_order=work_order, seq=seq, kind=kind, payload=payload, actor="seed",
            )
            WorkOrderEvent.objects.filter(pk=event.pk).update(created_at=when)

        self.stdout.write("  ✅ 1 fornada presa de ontem (qa-stuck, started)")

    def _seed_qa_pos_tabs(self):
        """Comandas POS do perfil qa: base + uma com item JÁ disparado à cozinha."""
        self.stdout.write("  🧾 Comandas qa (POS)...")

        # Base de tabs (rows POSTab) — inclui 00001007 que _seed_sessions usa como
        # comanda aberta com itens.
        self._seed_pos_tabs()

        from shopman.shop.services.kds import fire_lines

        # Comanda com item já disparado à cozinha (KDS ticket criado).
        fired_tab = "00002001"
        POSTab.objects.update_or_create(
            ref=fired_tab,
            defaults={"label": "QA Disparada", "is_active": True},
        )
        session_key = f"seed-qa-postab-{fired_tab}"
        session, _ = Session.objects.update_or_create(
            channel_ref="pdv",
            state="open",
            handle_type="pos_tab",
            handle_ref=fired_tab,
            defaults={
                "session_key": session_key,
                "pricing_policy": "internal",
                "edit_policy": "open",
                "data": {
                    "origin_channel": "pos",
                    "fulfillment_type": "pickup",
                    "tab_ref": fired_tab,
                    "tab_display": fired_tab.lstrip("0"),
                    "pos_operator": "seed",
                },
            },
        )
        lines = [
            {"line_id": f"L-QA-{fired_tab}-0", "sku": "CRO", "name": "Croissant Tradicional",
             "qty": 2, "unit_price_q": 1300, "line_total_q": 2600},
            {"line_id": f"L-QA-{fired_tab}-1", "sku": "PCHOC", "name": "Pain au Chocolat",
             "qty": 1, "unit_price_q": 1500, "line_total_q": 1500}
        ]
        session.update_items(lines)
        # Dispara à cozinha: cria KDSTicket(s) para as linhas roteáveis.
        fire_lines(session_key=session.session_key, lines=lines)

        self.stdout.write("  ✅ Comanda qa 00002001 com item disparado à cozinha")

    #: Quanto depois de feito o pedido do seed fecha (o mesmo do evento "completed").
    SEED_CLOSE_AFTER = timedelta(minutes=15)

    def _stamp_closed_orders(self) -> int:
        """Carimba ``completed_at``/``cancelled_at`` do pedido fechado que nasceu sem."""
        stamped = 0
        for status, field in (
            (Order.Status.COMPLETED, "completed_at"),
            (Order.Status.CANCELLED, "cancelled_at"),
        ):
            stamped += Order.objects.filter(status=status, **{f"{field}__isnull": True}).update(
                **{field: F("created_at") + self.SEED_CLOSE_AFTER}
            )
        return stamped

    def _stamp_order(self, order: Order, created_at: datetime):
        Order.objects.filter(pk=order.pk).update(created_at=created_at, updated_at=created_at)
        order.created_at = created_at
        order.updated_at = created_at

    def _create_order_event(self, *, created_at: datetime | None = None, **fields) -> OrderEvent:
        """Evento de pedido na hora do fato, e não na hora do seed.

        ``OrderEvent.created_at`` é ``auto_now_add``: o ``created_at`` passado ao
        ``create`` é descartado em silêncio. Todo evento do seed nascia na hora em
        que o seed rodou, e a linha do tempo de um pedido das 7h20 dizia "Novo,
        Aceito, ..., Concluído, todos às 05:51" (beta 05/11, CEN-10).
        """
        event = OrderEvent.objects.create(**fields)
        if created_at is not None:
            OrderEvent.objects.filter(pk=event.pk).update(created_at=created_at)
            event.created_at = created_at
        return event

    def _new_order_ref(self, channel_ref: str, business_date: date) -> str:
        for _attempt in range(20):
            ref = generate_order_ref(channel_ref=channel_ref, business_date=business_date)
            if not Order.objects.filter(ref=ref).exists():
                return ref
        raise CommandError(f"Nao foi possivel gerar ORDER_REF unico para canal {channel_ref!r}.")

    def _seed_pos_tabs(self):
        self.stdout.write("  🧾 POS tabs...")

        tabs = [
            ("00001007", "1007"),
            ("00001008", "1008"),
            ("00001009", "1009"),
            ("00001010", "1010"),
            ("00001011", "1011"),
            ("00001012", "1012")
        ]
        for ref, label in tabs:
            POSTab.objects.update_or_create(
                ref=ref,
                defaults={"label": label, "is_active": True},
            )

        self.stdout.write(f"  ✅ {len(tabs)} POS tabs cadastradas")

    # ────────────────────────────────────────────────────────────────
    # Sessoes abertas (Orderman)
    # ────────────────────────────────────────────────────────────────

    def _seed_sessions(self, channels):
        self.stdout.write("  📝 Sessoes abertas...")

        for channel_ref, items in [
            ("pdv", [
                {"line_id": uuid.uuid4().hex[:8], "sku": "CRO", "name": "Croissant Tradicional", "qty": 2, "unit_price_q": 1300, "line_total_q": 2600},
                {"line_id": uuid.uuid4().hex[:8], "sku": "PCHOC", "name": "Pain au Chocolat", "qty": 1, "unit_price_q": 1500, "line_total_q": 1500}
            ]),
            ("web", [
                {"line_id": uuid.uuid4().hex[:8], "sku": "TRADI", "name": "Baguete Francesa", "qty": 3, "unit_price_q": 1300, "line_total_q": 3900},
                {"line_id": uuid.uuid4().hex[:8], "sku": "FOA", "name": "Focaccia Alecrim", "qty": 1, "unit_price_q": 2800, "line_total_q": 2800}
            ]),
            ("whatsapp", [
                {"line_id": uuid.uuid4().hex[:8], "sku": "TRADI", "name": "Baguete Francesa", "qty": 10, "unit_price_q": 1300, "line_total_q": 13000},
                {"line_id": uuid.uuid4().hex[:8], "sku": "CRO", "name": "Croissant Tradicional", "qty": 20, "unit_price_q": 1300, "line_total_q": 26000}
            ])
        ]:
            ch = channels[channel_ref]
            from shopman.shop.config import ChannelConfig

            cfg = ChannelConfig.for_channel(ch)
            defaults = {
                "session_key": generate_session_key(),
                "state": "open",
                "pricing_policy": cfg.pricing.policy,
                "edit_policy": cfg.editing.policy,
            }
            if channel_ref == "pdv":
                tab_ref = "00001007"
                defaults["handle_type"] = "pos_tab"
                defaults["handle_ref"] = tab_ref
                defaults["data"] = {
                    "origin_channel": "pos",
                    "fulfillment_type": "pickup",
                    "tab_ref": tab_ref,
                    "tab_display": tab_ref.lstrip("0"),
                    "pos_operator": "seed",
                    "last_touched_at": timezone.now().isoformat(),
                }
                session, _ = Session.objects.update_or_create(
                    channel_ref=ch.ref,
                    state="open",
                    handle_type="pos_tab",
                    handle_ref=tab_ref,
                    defaults=defaults,
                )
            else:
                session = Session.objects.create(
                    channel_ref=ch.ref,
                    **defaults,
                )
            session.update_items(items)

        self.stdout.write("  ✅ 3 sessoes abertas")

    # ────────────────────────────────────────────────────────────────
    # Alertas de estoque (Stockman)
    # ────────────────────────────────────────────────────────────────

    def _seed_stock_alerts(self, products, positions):
        self.stdout.write("  🔔 Alertas de estoque...")

        vitrine = positions["vitrine"]
        alerts_data = [
            ("TRADI", 10),
            ("BGL", 12),
            ("FENDU", 15),
            ("CRO", 15),
            ("PCHOC", 12),
            ("FORMA", 6),
            ("FOA", 4),
            ("CI", 8)
        ]

        for sku, min_qty in alerts_data:
            if sku in products:
                StockAlert.objects.update_or_create(
                    sku=sku,
                    position=vitrine,
                    defaults={
                        "min_quantity": Decimal(str(min_qty)),
                    },
                )

        self.stdout.write(f"  ✅ {len(alerts_data)} alertas configurados")

    def _seed_operator_alerts(self):
        self.stdout.write("  🚨 Alertas operacionais...")

        from shopman.shop.handlers.production_alerts import (
            create_stock_short_alert,
            ensure_late_check_scheduled,
            maybe_create_low_yield_alert,
        )

        # Sem aviso de atraso: lote do seed é ensaio, e a regra da casa o encerra
        # (alert_resolution.work_order_alert_end). A fornada travada segue atrasada
        # na Produção; aviso de lote atrasado é só de lote real (#5175).
        ensure_late_check_scheduled()
        created_yield = 0
        for work_order in WorkOrder.objects.filter(
            source_ref__startswith="seed:production:today:",
            status=WorkOrder.Status.FINISHED,
        ):
            if maybe_create_low_yield_alert(work_order):
                created_yield += 1

        shortage_target = (
            WorkOrder.objects.filter(
                source_ref__startswith="seed:production:today:",
                output_sku="CRO",
            )
            .order_by("created_at")
            .first()
        )
        if shortage_target:
            create_stock_short_alert(
                work_order_ref=shortage_target.ref,
                output_sku=shortage_target.output_sku,
                error="sementes de validação: manteiga francesa abaixo do ponto de reposição",
            )

        active_count = OperatorAlert.objects.filter(resolved_at__isnull=True).count()
        self.stdout.write(
            f"  ✅ Alertas operacionais ativos: {active_count}"
            f" ({created_yield} rendimento)"
        )

    # ────────────────────────────────────────────────────────────────
    # Enderecos de clientes (Customers)
    # ────────────────────────────────────────────────────────────────

    def _seed_addresses(self, customers):
        self.stdout.write("  📍 Enderecos de clientes...")

        addresses_data = [
            ("CLI-001", [
                {"label": "home", "formatted_address": "Rua Belo Horizonte, 540, Apto 12 - Centro, Londrina - PR, 86020-060",
                 "route": "Rua Belo Horizonte", "street_number": "540", "complement": "Apto 12",
                 "neighborhood": "Centro", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86020-060",
                 "latitude": Decimal("-23.3103000"), "longitude": Decimal("-51.1628000"), "is_default": True},
                {"label": "work", "formatted_address": "Av. Higienópolis, 350, Sala 201 - Higienópolis, Londrina - PR, 86020-080",
                 "route": "Av. Higienópolis", "street_number": "350", "complement": "Sala 201",
                 "neighborhood": "Higienópolis", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86020-080",
                 "latitude": Decimal("-23.3065000"), "longitude": Decimal("-51.1650000"), "is_default": False},
                # O endereço que um pedido de entrega (iFood incluído) grava sozinho no
                # cadastro, SEM etiqueta (`shop/services/customer.py`, #2775: "Outro" sem
                # nome). Está aqui para as listas de endereços (PDV, loja, Gestor) terem o
                # caso real: sem etiqueta, a tela mostra o endereço.
                {"label": "other", "label_custom": "",
                 "formatted_address": "Rua Sergipe, 890 - Centro, Londrina - PR, 86010-360",
                 "route": "Rua Sergipe", "street_number": "890", "complement": "",
                 "neighborhood": "Centro", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86010-360",
                 "latitude": Decimal("-23.3125000"), "longitude": Decimal("-51.1600000"), "is_default": False}
            ]),
            ("CLI-002", [
                {"label": "work", "formatted_address": "Rua Marselha, 191 - Jardim Piza, Londrina - PR, 86041-140",
                 "route": "Rua Marselha", "street_number": "191", "complement": "",
                 "neighborhood": "Jardim Piza", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86041-140",
                 "latitude": Decimal("-23.2960000"), "longitude": Decimal("-51.1520000"), "is_default": True}
            ]),
            ("CLI-003", [
                {"label": "home", "formatted_address": "Rua Paranaguá, 800, Bl B Apto 5 - Centro, Londrina - PR, 86020-030",
                 "route": "Rua Paranaguá", "street_number": "800", "complement": "Bl B Apto 5",
                 "neighborhood": "Centro", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86020-030",
                 "latitude": Decimal("-23.3080000"), "longitude": Decimal("-51.1595000"), "is_default": True}
            ]),
            ("CLI-004", [
                {"label": "work", "formatted_address": "Av. Madre Leônia Milito, 900 - Bela Suíça, Londrina - PR, 86050-270",
                 "route": "Av. Madre Leônia Milito", "street_number": "900", "complement": "",
                 "neighborhood": "Bela Suíça", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86050-270",
                 "latitude": Decimal("-23.3040000"), "longitude": Decimal("-51.1630000"), "is_default": True}
            ]),
            ("CLI-005", [
                {"label": "home", "formatted_address": "Rua Santos, 450, Apto 3 - Centro, Londrina - PR, 86020-040",
                 "route": "Rua Santos", "street_number": "450", "complement": "Apto 3",
                 "neighborhood": "Centro", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86020-040",
                 "latitude": Decimal("-23.3115000"), "longitude": Decimal("-51.1610000"), "is_default": True},
                {"label": "other", "label_custom": "Casa da mae",
                 "formatted_address": "Rua Pernambuco, 120 - Centro, Londrina - PR, 86020-120",
                 "route": "Rua Pernambuco", "street_number": "120", "complement": "",
                 "neighborhood": "Centro", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86020-120",
                 "latitude": Decimal("-23.3090000"), "longitude": Decimal("-51.1575000"), "is_default": False}
            ]),
            ("CLI-006", [
                {"label": "home", "formatted_address": "Av. Juscelino Kubitschek, 1200 - Ipiranga, Londrina - PR, 86010-540",
                 "route": "Av. Juscelino Kubitschek", "street_number": "1200", "complement": "",
                 "neighborhood": "Ipiranga", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86010-540",
                 "latitude": Decimal("-23.3150000"), "longitude": Decimal("-51.1500000"), "is_default": True}
            ]),
            ("CLI-007", [
                {"label": "work", "formatted_address": "Av. Ayrton Senna, 600 - Gleba Palhano, Londrina - PR, 86050-460",
                 "route": "Av. Ayrton Senna", "street_number": "600", "complement": "",
                 "neighborhood": "Gleba Palhano", "city": "Londrina", "state": "Paraná",
                 "state_code": "PR", "postal_code": "86050-460",
                 "latitude": Decimal("-23.3280000"), "longitude": Decimal("-51.1870000"), "is_default": True}
            ])
        ]

        count = 0
        for ref, addrs in addresses_data:
            if ref not in customers:
                continue
            customer = customers[ref]
            for addr in addrs:
                label_custom = addr.pop("label_custom", "")
                _, created = CustomerAddress.objects.get_or_create(
                    customer=customer,
                    formatted_address=addr["formatted_address"],
                    defaults={
                        "label": addr["label"],
                        "label_custom": label_custom,
                        "route": addr["route"],
                        "street_number": addr["street_number"],
                        "complement": addr["complement"],
                        "neighborhood": addr["neighborhood"],
                        "city": addr["city"],
                        "state": addr["state"],
                        "state_code": addr["state_code"],
                        "postal_code": addr["postal_code"],
                        "latitude": addr["latitude"],
                        "longitude": addr["longitude"],
                        "is_default": addr["is_default"],
                    },
                )
                if created:
                    count += 1

        self.stdout.write(f"  ✅ {count} enderecos de clientes")

    # ────────────────────────────────────────────────────────────────
    # Promotions e Coupons (Shop)
    # ────────────────────────────────────────────────────────────────

    def _seed_promotions(self):
        self.stdout.write("  🏷️  Promotions e coupons...")

        now = timezone.now()

        # Promotion 1: Semana do Pão — 15% off pães rústicos (auto, sem cupom)
        Promotion.objects.update_or_create(
            ref="semana-do-pao",
            defaults={
                "name": "Semana do Pão",
                "type": Promotion.PERCENT,
                "value": 15,
                "valid_from": now,
                "valid_until": now + timedelta(days=7),
                "collections": ["rusticos"],
                "is_active": True,
            },
        )

        # Promotion for NELSON10 coupon (10% off geral)
        promo_nelson10, _ = Promotion.objects.update_or_create(
            ref="nelson10",
            defaults={
                "name": "Desconto Nelson 10%",
                "type": Promotion.PERCENT,
                "value": 10,
                "valid_from": now,
                "valid_until": now + timedelta(days=30),
                "is_active": True,
            },
        )

        # Promotion for PRIMEIRACOMPRA coupon (R$5 off, min R$30)
        promo_primeira, _ = Promotion.objects.update_or_create(
            ref="primeira-compra",
            defaults={
                "name": "Primeira Compra",
                "type": Promotion.FIXED,
                "value": 500,
                "valid_from": now,
                "valid_until": now + timedelta(days=30),
                "min_order_q": 3000,
                "is_active": True,
            },
        )

        # Promotion for FUNCIONARIO coupon (20% off, restricted to staff group)
        promo_funcionario, _ = Promotion.objects.update_or_create(
            ref="funcionario",
            defaults={
                "name": "Desconto Funcionário",
                "type": Promotion.PERCENT,
                "value": 20,
                "valid_from": now,
                "valid_until": now + timedelta(days=365),
                "customer_segments": ["staff"],
                "is_active": True,
            },
        )

        # Grupos comerciais: o desconto do PriceTier, derivado pelo Admin do grupo
        # (ref `grupo-<ref>`). A Equipe é −30% e SÓ NA RETIRADA; a Aliança é −15%.
        Promotion.objects.update_or_create(
            ref="grupo-staff",
            defaults={
                "name": "Equipe",
                "type": Promotion.PERCENT,
                "value": 30,
                "valid_from": now,
                "valid_until": now + timedelta(days=3650),
                "customer_segments": ["staff"],
                "fulfillment_types": ["pickup"],
                "is_active": True,
            },
        )
        Promotion.objects.update_or_create(
            ref="grupo-alianca-francesa",
            defaults={
                "name": "Aliança Francesa",
                "type": Promotion.PERCENT,
                "value": 15,
                "valid_from": now,
                "valid_until": now + timedelta(days=3650),
                "customer_segments": ["alianca-francesa"],
                "is_active": True,
            },
        )

        # Promotion: Parabéns! — 10% off no dia do aniversário
        Promotion.objects.update_or_create(
            ref="aniversario",
            defaults={
                "name": "Parabéns! Desconto de aniversário",
                "type": Promotion.PERCENT,
                "value": 10,
                "valid_from": now,
                "valid_until": now + timedelta(days=365),
                "birthday_only": True,
                "is_active": True,
            },
        )

        # Coupons
        Coupon.objects.update_or_create(
            code="NELSON10",
            defaults={"promotion": promo_nelson10, "max_uses": 1, "is_active": True},
        )
        Coupon.objects.update_or_create(
            code="PRIMEIRACOMPRA",
            defaults={"promotion": promo_primeira, "max_uses": 1, "is_active": True},
        )
        Coupon.objects.update_or_create(
            code="FUNCIONARIO",
            defaults={"promotion": promo_funcionario, "max_uses": 0, "is_active": True},
        )

        self.stdout.write("  ✅ 5 promotions, 3 coupons")

    # ────────────────────────────────────────────────────────────────
    # Payments (PaymentIntent + PaymentTransaction)
    # ────────────────────────────────────────────────────────────────

    def _seed_payments(self):
        self.stdout.write("  💳 Payments...")

        orders = Order.objects.filter(status__in=["completed", "delivered"])
        now = timezone.now()
        count = 0
        linked = 0

        for i, order in enumerate(orders):
            existing_intent = PaymentIntent.objects.filter(order_ref=order.ref).order_by("-created_at").first()
            if existing_intent:
                if self._attach_order_payment_link(order, existing_intent):
                    linked += 1
                continue

            method = PaymentIntent.Method.PIX if i % 10 < 7 else PaymentIntent.Method.CARD
            gateway = self._pix_gateway() if method == PaymentIntent.Method.PIX else "stripe"
            intent_ref = f"PI-{uuid.uuid4().hex[:12].upper()}"

            # A cobrança é do dia do pedido: o ``created_at`` entra no insert com
            # a data do pedido, e a captura nunca passa do agora.
            captured_at = min(order.created_at + timedelta(minutes=5), now)
            intent = _insert_dated(
                PaymentIntent(
                    ref=intent_ref,
                    order_ref=order.ref,
                    method=method,
                    status=PaymentIntent.Status.CAPTURED,
                    amount_q=order.total_q,
                    gateway=gateway,
                    gateway_data=self._pix_gateway_data(gateway),
                    gateway_id=f"gw-{uuid.uuid4().hex[:16]}",
                    captured_at=captured_at,
                ),
                order.created_at,
            )
            _insert_dated(
                PaymentTransaction(
                    intent=intent,
                    type=PaymentTransaction.Type.CAPTURE,
                    amount_q=order.total_q,
                    gateway_id=intent.gateway_id,
                ),
                captured_at,
            )
            if self._attach_order_payment_link(order, intent):
                linked += 1
            count += 1

        self.stdout.write(f"  ✅ {count} payment intents + transactions ({linked} order links)")

    def _attach_order_payment_link(self, order: Order, intent: PaymentIntent) -> bool:
        payment = dict((order.data or {}).get("payment") or {})
        next_payment = {
            **payment,
            "method": intent.method,
            "intent_ref": intent.ref,
            "gateway": intent.gateway,
        }
        if payment == next_payment:
            return False
        order.data = {**(order.data or {}), "payment": next_payment}
        order.save(update_fields=["data", "updated_at"])
        return True

    # ────────────────────────────────────────────────────────────────
    # Fulfillments
    # ────────────────────────────────────────────────────────────────

    def _seed_fulfillments(self):
        self.stdout.write("  📦 Fulfillments...")

        count = 0

        # Completed/delivered orders: fulfilled
        for order in Order.objects.filter(status__in=["completed", "delivered"]):
            if Fulfillment.objects.filter(order=order).exists():
                continue

            is_delivery = order.channel_ref in ("whatsapp", "web")

            if is_delivery:
                tracking_code = f"BR{uuid.uuid4().hex[:12].upper()}"
                fulfillment = Fulfillment(
                    order=order,
                    status=Fulfillment.Status.DELIVERED,
                    tracking_code=tracking_code,
                    carrier="correios",
                    dispatched_at=order.created_at + timedelta(minutes=10),
                    delivered_at=order.created_at + timedelta(hours=2),
                )
            else:
                fulfillment = Fulfillment(
                    order=order,
                    status=Fulfillment.Status.DELIVERED,
                    delivered_at=order.created_at + timedelta(minutes=15),
                )

            # Bypass transition validation for seed
            fulfillment.save()

            # Create FulfillmentItems
            for item in order.items.all():
                FulfillmentItem.objects.create(
                    fulfillment=fulfillment,
                    order_item=item,
                    qty=item.qty,
                )

            count += 1

        # Preparing orders: fulfillment in progress
        for order in Order.objects.filter(status="preparing"):
            if Fulfillment.objects.filter(order=order).exists():
                continue

            is_delivery = order.channel_ref in ("whatsapp", "web")

            fulfillment = Fulfillment(
                order=order,
                status=Fulfillment.Status.IN_PROGRESS,
            )
            if is_delivery:
                fulfillment.carrier = "correios"

            fulfillment.save()
            count += 1

        self.stdout.write(f"  ✅ {count} fulfillments")

    # ────────────────────────────────────────────────────────────────
    # Directives
    # ────────────────────────────────────────────────────────────────

    def _seed_directives(self):
        self.stdout.write("  📋 Directives...")

        # Stock holds and payments are now handled inline (services.availability +
        # services.stock + services.payment), not via directives. Only notification
        # and fulfillment remain as async directives.
        NOTIFICATION_SEND = "notification.send"
        FULFILLMENT_CREATE = "fulfillment.create"

        count = 0
        for order in Order.objects.filter(status__in=["completed", "delivered", "preparing", "accepted"]):
            if Directive.objects.filter(payload__order_ref=order.ref).exists():
                continue

            is_terminal = order.status in ("completed", "delivered")
            directive_status = "done" if is_terminal else "queued"
            base_time = order.created_at

            Directive.objects.create(
                topic=NOTIFICATION_SEND,
                status=directive_status,
                payload={"order_ref": order.ref, "template": "order_accepted"},
                available_at=base_time + timedelta(minutes=2),
            )

            if is_terminal:
                Directive.objects.create(
                    topic=FULFILLMENT_CREATE,
                    status="done",
                    payload={"order_ref": order.ref},
                    available_at=base_time + timedelta(minutes=3),
                )

            count += 1

        self.stdout.write(f"  ✅ Directives para {count} pedidos")

    # ────────────────────────────────────────────────────────────────
    # Loyalty (fidelidade)
    # ────────────────────────────────────────────────────────────────

    def _seed_loyalty(self, customers):
        self.stdout.write("  🎖️  Loyalty...")

        try:
            from shopman.guestman.contrib.loyalty.service import LoyaltyService
        except ImportError:
            self.stdout.write("  ⏭️  Loyalty app nao instalado")
            return

        loyalty_data = [
            # (customer_ref, points_to_earn, stamps, tier_desc, redeem_points)
            ("CLI-001", 350, 7, "frequente", 100),
            ("CLI-002", 200, 4, "atacado", 0),
            ("CLI-003", 120, 3, "regular", 0),
            ("CLI-004", 80, 2, "cafe", 0),
            ("CLI-005", 45, 1, "novo", 0)
        ]

        count = 0
        for ref, points, stamps, _desc, redeem in loyalty_data:
            if ref not in customers:
                continue

            account = LoyaltyService.enroll(ref)
            if account.lifetime_points > 0:
                count += 1
                continue

            # Earn points in batches to simulate history
            batch_size = points // 3 or 1
            remaining = points
            order_num = 1
            while remaining > 0:
                earn = min(batch_size, remaining)
                LoyaltyService.earn_points(
                    customer_ref=ref,
                    points=earn,
                    description=f"Pedido #{order_num}",
                    reference=f"seed:order-{order_num}",
                    created_by="seed",
                )
                remaining -= earn
                order_num += 1

            # Add stamps
            for i in range(stamps):
                LoyaltyService.add_stamp(
                    customer_ref=ref,
                    description=f"Compra #{i + 1}",
                    reference=f"seed:stamp-{i + 1}",
                )

            # Redeem points (if specified)
            if redeem > 0:
                LoyaltyService.redeem_points(
                    customer_ref=ref,
                    points=redeem,
                    description="Resgate de pontos",
                    reference="seed:redeem-1",
                    created_by="seed",
                )

            count += 1

        self.stdout.write(f"  ✅ {count} contas de fidelidade")

    # ────────────────────────────────────────────────────────────────
    # KDS (Kitchen Display System)
    # ────────────────────────────────────────────────────────────────

    def _seed_timer_tags(self) -> None:
        """A fileira de disparo de um toque da página /timers do Produção.

        ⚠️ As QUATRO durações abaixo são CHUTE plausível de padaria, não medição
        desta casa: o Pablo nomeou as etiquetas, não os tempos. Ficam aqui para
        a tela nascer útil em vez de vazia, e são editáveis no Admin
        (Configuração → Produção e estoque → Etiquetas de timer) — o primeiro
        turno que cronometrar a estufa de verdade corrige o número em 10s.

        Referência do chute, para quem for corrigir:
        · Estufa   — fermentação final de peça modelada a ~28 °C: 60–90 min.
        · Descanso — repouso de bancada depois de dividir/pré-modelar: 15–30 min.
        · Freezer  — firmar massa laminada entre voltas: 20–30 min.
        · Pausa-café — não é processo, é gente; 15 min é convenção da casa.

        Idempotente pelo ``ref``: reeditar o rótulo ou o tempo no Admin
        sobrevive? Não — o seed é dono destes quatro refs e os reescreve. O que
        o operador criou no fournil (``origin=operator``) nunca é tocado aqui.
        """
        from shopman.backstage.models import TimerTag, TimerTagOrigin

        catalog = [
            ("estufa", "Estufa", 60, 10),
            ("descanso", "Descanso", 20, 20),
            ("freezer", "Freezer", 20, 30),
            ("pausa-cafe", "Pausa-café", 15, 40)
        ]
        for ref, label, minutes, position in catalog:
            TimerTag.objects.update_or_create(
                ref=ref,
                defaults={
                    "label": label,
                    "minutes": minutes,
                    "position": position,
                    "origin": TimerTagOrigin.ADMIN,
                    "is_active": True,
                },
            )
        self.stdout.write("  ⏱️  Etiquetas de timer: 4 disparos de um toque")

    def _seed_kds(self):
        self.stdout.write("  🖥️  KDS...")

        # Get collections for KDS routing
        col_salgados = Collection.objects.filter(ref="salgados").first()
        col_doces = Collection.objects.filter(ref="doces").first()
        col_bebidas_quentes = Collection.objects.filter(ref="bebidas-quentes").first()
        col_bebidas_geladas = Collection.objects.filter(ref="bebidas-geladas").first()

        # Remove old KDS instances that no longer exist
        KDSInstance.objects.filter(ref__in=["paes", "folhados", "salgados"]).delete()

        # KDS Lanches — Prep: montagem de lanches e salgados na hora. Uma
        # estação só recebe item do tipo dela: daqui só passa o que é "Na hora"
        # (croque, queijo-quente, o pain perdu dos doces); o salgado e o doce
        # de lote, prontos, são separação.
        kds_lanches, _ = KDSInstance.objects.update_or_create(
            ref="snacks",
            defaults={
                "name": "Lanches",
                "type": "prep",
                "target_time_minutes": 8,
                "sound_enabled": True,
                "is_active": True,
            },
        )
        kds_lanches.collections.clear()
        for col in [col_salgados, col_doces]:
            if col:
                kds_lanches.collections.add(col)

        # KDS Cafés — Prep: bebidas quentes e frias
        kds_cafes, _ = KDSInstance.objects.update_or_create(
            ref="coffee",
            defaults={
                "name": "Cafés",
                "type": "prep",
                "target_time_minutes": 3,
                "sound_enabled": True,
                "is_active": True,
            },
        )
        kds_cafes.collections.clear()
        for col in [col_bebidas_quentes, col_bebidas_geladas]:
            if col:
                kds_cafes.collections.add(col)

        # KDS Separação — Picking: separação de pedidos de balcão e agendados.
        KDSInstance.objects.update_or_create(
            ref="picking",
            defaults={
                "name": "Separação",
                "type": "picking",
                "target_time_minutes": 5,
                "sound_enabled": True,
                "is_active": True,
            },
        )

        # KDS Saída — pedidos prontos para entregar no balcão ou despachar.
        # "Expedição" é o fechamento de lote da Produção (decisão do dono,
        # 26/09/2026). O ref de cada estação é o caminho da bancada no kds-nuxt
        # (`/<ref>`), e URL de operador é em inglês: a migração backstage.0094
        # renomeou os refs em português de quem já os tinha.
        KDSInstance.objects.update_or_create(
            ref="exit",
            defaults={
                "name": "Saída",
                "type": "expedition",
                "target_time_minutes": 2,
                "sound_enabled": True,
                "is_active": True,
            },
        )

        KDSInstance.objects.filter(ref__in=["padaria"]).delete()

        self.stdout.write("  ✅ 4 estações KDS (Cafés, Lanches, Separação, Saída)")

    # ────────────────────────────────────────────────────────────────
    # Etiquetas de cliente
    # ────────────────────────────────────────────────────────────────

    def _seed_customer_tags(self, customers):
        """Etiquetas de exemplo — o único público que o operador monta sozinho.

        Existem no seed porque o seletor de público do Marketing nasce VAZIO sem elas, e
        tela vazia não ensina para que serve o recurso. São exemplos plausíveis de padaria,
        não dado real: quem etiqueta de verdade é quem atende.
        """
        self.stdout.write("  🏷️  Etiquetas de cliente...")

        etiquetas = {
            "CLI-001": ["corredores", "vizinho"],
            "CLI-003": ["corredores"],
            "CLI-005": ["sem glúten"],
            "CLI-002": ["entrega na segunda"],
            "CLI-004": ["entrega na segunda"],
        }
        for ref, tags in etiquetas.items():
            customer = customers.get(ref)
            if customer is None:
                continue
            # `resolve` em vez de `set(nomes)`: casar por slug é o que impede "sem glúten"
            # e "sem gluten" de virarem duas etiquetas (ver `guestman/models/tag.py`).
            customer.tags.set(CustomerTag.resolve(tags))

        self.stdout.write(f"  ✅ {len(etiquetas)} clientes etiquetados")

    # ────────────────────────────────────────────────────────────────
    # Insights de cliente
    # ────────────────────────────────────────────────────────────────

    def _seed_customer_insights(self):
        """Derivar RFM, churn e favoritos do histórico que acabamos de criar."""
        self.stdout.write("  📈 Insights de cliente (RFM, churn, favoritos)...")

        from shopman.guestman.contrib.insights import InsightService

        count = InsightService.recalculate_all()
        self.stdout.write(f"  ✅ {count} insights calculados")

    # ────────────────────────────────────────────────────────────────
    # Campanhas e templates de notificação
    # ────────────────────────────────────────────────────────────────

    def _seed_campaigns(self):
        """Campanhas de marketing — o engine que vira evento em anúncio.

        Sem isto o app de Marketing nasce VAZIO: a tela existe, o disparo existe, e não
        há sobre o que agir. Feature que não se pode experimentar é feature que não
        existe para quem usa.

        Duas campanhas, porque são os dois caminhos do domínio:

        · **por evento** — a fornada termina e o anúncio nasce sozinho, para revisão;
        · **manual** — o gestor decide agora, e escolhe o público na hora.
        """
        self.stdout.write("  📣 Campanhas de marketing...")

        from shopman.shop.models import AnnouncementTemplate, Campaign, Trigger

        fornada, _ = AnnouncementTemplate.objects.update_or_create(
            name="Lote disponível",
            defaults={
                "body": "{{product_name}} disponível a partir das {{time}}! {{price}} 🥖\n{{link}}",
                "variables": ["produto", "preco", "link"],
                "image_source": AnnouncementTemplate.ImageSource.PRODUCT,
                "is_active": True,
            },
        )
        # O update_or_create casa pelo nome: o modelo antigo "Saiu do forno" ficaria
        # órfão no alpha. As campanhas que apontavam para ele passam a apontar para o
        # novo, e o registro velho sai.
        antigo = AnnouncementTemplate.objects.filter(name="Saiu do forno").exclude(pk=fornada.pk).first()
        if antigo is not None:
            Campaign.objects.filter(template=antigo).update(template=fornada)
            antigo.delete()
        # ⚠️ Sem `{{product_name}}`: disparo manual não tem evento, logo não tem SKU, e a
        # variável resolveria vazia — o gestor veria "Novidade na Padaria: ." e teria de
        # consertar a copy toda vez. Modelo de recado se sustenta sozinho, e o gestor
        # completa no card de revisão.
        novidade, _ = AnnouncementTemplate.objects.update_or_create(
            name="Recado da casa",
            defaults={
                # `{{link}}` também sai: sem SKU não há produto para linkar, e a
                # variável vazia deixaria pontuação órfã. O gestor escreve o recado no
                # card de revisão, que é onde ele já revisa tudo.
                "body": "Um recado da {{store_name}}.",
                "variables": ["store_name"],
                "image_source": AnnouncementTemplate.ImageSource.NONE,
                "is_active": True,
            },
        )

        Campaign.objects.update_or_create(
            name="Lote pronto",
            defaults={
                "trigger": Trigger.PRODUCTION_FINISHED,
                # Piso de 90%: fornada boa COM até 10% de unidades fora ainda
                # dispara — perda pesa no denominador (previsto). ADR-017 §6.
                "trigger_filter": {"quality_min": "standard", "quality_min_share": 90},
                "template": fornada,
                "platforms": ["instagram", "whatsapp"],
                # Quem favoritou e quem pediu para ser avisado: a audiência mais quente
                # que existe, e as duas já têm consentimento explícito do produto.
                "audience_rules": {"favorites": True, "alerts": True, "vip_first_minutes": 15},
                "requires_approval": True,
                # Frescor é efêmero: anúncio de fornada não aprovado em 90 min caduca,
                # porque publicar "acabou de sair" três horas depois é mentira.
                "expires_after_minutes": 90,
                "is_active": True,
            },
        )

        Campaign.objects.update_or_create(
            name="Recado para os clientes",
            defaults={
                "trigger": Trigger.MANUAL,
                "template": novidade,
                "platforms": ["whatsapp"],
                # Público vazio DE PROPÓSITO: esta campanha existe para o gestor escolher
                # na hora do disparo ("Disparar" → "Escolher agora").
                "audience_rules": {},
                "requires_approval": True,
                "expires_after_minutes": 0,
                "is_active": True,
            },
        )

        # Agendada: o RELÓGIO é o evento. Existe no seed porque feature sem exemplo é
        # feature invisível — staging nasceria sem nenhuma campanha que dispara sozinha,
        # e ninguém descobre o recurso lendo o model. Sexta e sábado às 17h30, quando
        # sobra fornada e o movimento cai.
        Campaign.objects.update_or_create(
            name="Relâmpago de fim de tarde",
            defaults={
                "trigger": Trigger.SCHEDULE,
                "template": novidade,
                "platforms": ["whatsapp"],
                # Público vazio: quem dispara é o relógio, mas para QUEM continua sendo
                # escolha do gestor no card de revisão.
                "audience_rules": {},
                # Anuncia uma oferta de verdade: `semana-do-pao` nomeia a coleção
                # `rusticos`, então o clique no link monta a sacola com preço resolvido
                # na hora. Sem isto, o recurso existiria e nada em staging o exercitaria.
                "promotion_ref": "semana-do-pao",
                "schedule": {
                    "type": "recurring",
                    "windows": [["17:30", "18:30"]],
                    "weekdays": [4, 5],  # 0 = segunda
                },
                "requires_approval": True,
                # Relâmpago que ninguém revisou até as 19h não é mais relâmpago.
                "expires_after_minutes": 90,
                # Desligada: a janela cai com a casa fechada (dono, 24/12/2026). O exemplo fica no Marketing.
                "is_active": False,
            },
        )

        self.stdout.write("  ✅ 2 modelos e 3 campanhas")

    def _seed_notification_templates(self):
        self.stdout.write("  📨 Templates de notificação...")

        from shopman.shop.models import NotificationTemplate

        count = 0
        for event, tpl in NOTIFICATION_TEMPLATES.items():
            _, created = NotificationTemplate.objects.update_or_create(
                event=event,
                defaults={
                    "subject": tpl["subject"],
                    "body": tpl["body"],
                    "is_active": True,
                },
            )
            if created:
                count += 1

        self.stdout.write(f"  ✅ {len(NOTIFICATION_TEMPLATES)} templates de notificação ({count} novos)")

    def _seed_omotenashi_copy(self):
        """Brand overrides for generic interface copy.

        The pricing modifiers carry generic discount labels; Nelson overrides
        them with its own wording (e.g. "Hora da Xepa") via OmotenashiCopy rows.
        """
        self.stdout.write("  💬 Omotenashi copy (overrides de marca)...")

        COPY_OVERRIDES = [
            {"key": "CART_DISCOUNT_LABEL_TIME_WINDOW", "title": "Hora da Xepa"}
        ]

        count = 0
        for entry in COPY_OVERRIDES:
            _, created = OmotenashiCopy.objects.update_or_create(
                key=entry["key"],
                moment="*",
                audience="*",
                defaults={
                    "title": entry.get("title", ""),
                    "message": entry.get("message", ""),
                    "active": True,
                },
            )
            if created:
                count += 1

        self.stdout.write(f"  ✅ {len(COPY_OVERRIDES)} cópias omotenashi ({count} novas)")

    # ────────────────────────────────────────────────────────────────
    # DayClosing (fechamento do dia)
    # ────────────────────────────────────────────────────────────────

    def _seed_day_closing(self):
        self.stdout.write("  📊 Fechamento do dia...")

        yesterday = timezone.localdate() - timedelta(days=1)
        admin = User.objects.filter(is_superuser=True).first()
        if not admin:
            self.stdout.write("  ⏭️  Sem superuser, pulando DayClosing")
            return

        closing_items = [
            {"sku": "TRADI", "qty_reported": 6, "qty_applied": 6, "qty_discrepancy": 0, "qty_remaining": 6, "qty_kept": 4, "qty_expired": 2, "qty_nonconforming": 0},
            {"sku": "CI", "qty_reported": 3, "qty_applied": 3, "qty_discrepancy": 0, "qty_remaining": 3, "qty_kept": 2, "qty_expired": 1, "qty_nonconforming": 0},
            {"sku": "FENDU", "qty_reported": 7, "qty_applied": 7, "qty_discrepancy": 0, "qty_remaining": 7, "qty_kept": 5, "qty_expired": 2, "qty_nonconforming": 0},
            {"sku": "TABAT", "qty_reported": 5, "qty_applied": 5, "qty_discrepancy": 0, "qty_remaining": 5, "qty_kept": 4, "qty_expired": 1, "qty_nonconforming": 0},
            {"sku": "CI", "qty_reported": 4, "qty_applied": 4, "qty_discrepancy": 0, "qty_remaining": 4, "qty_kept": 3, "qty_expired": 1, "qty_nonconforming": 0},
            {"sku": "TRABB", "qty_reported": 8, "qty_applied": 8, "qty_discrepancy": 0, "qty_remaining": 8, "qty_kept": 6, "qty_expired": 2, "qty_nonconforming": 0}
        ]
        production_summary = {}
        for work_order in WorkOrder.objects.filter(target_date=yesterday).select_related("recipe"):
            row = production_summary.setdefault(
                work_order.recipe.ref,
                {
                    "recipe_ref": work_order.recipe.ref,
                    "output_sku": work_order.output_sku,
                    "planned": 0,
                    "finished": 0,
                    "loss": 0,
                },
            )
            row["planned"] += int(work_order.quantity or 0)
            if work_order.finished is not None:
                row["finished"] += int(work_order.finished or 0)
                row["loss"] += max(0, int((work_order.started_qty or work_order.quantity) - work_order.finished))

        _, created = DayClosing.objects.update_or_create(
            date=yesterday,
            defaults={
                "closed_by": admin,
                "notes": "Fechamento automatico (seed)",
                "data": {
                    "items": closing_items,
                    "production_summary": production_summary,
                    "reconciliation_errors": [],
                },
            },
        )
        self.stdout.write("  ✅ DayClosing criado" if created else "  ✅ DayClosing atualizado")

    # ────────────────────────────────────────────────────────────────
    # Caixa (cashman: terminal, turno, livro)
    # ────────────────────────────────────────────────────────────────

    def _seed_cash_register(self):
        """Um turno fechado ontem (com o livro populado) e um aberto hoje.

        Tudo pelos services do ``cashman``: o seed não escreve ``Entry`` na mão,
        porque o livro tem regras (sinal por tipo, segunda assinatura, contagem
        só no fechamento) e o único jeito de o dado de demonstração respeitá-las
        é passar por quem as guarda.
        """
        from shopman.cashman import services as cash
        from shopman.cashman.models import Entry as CashEntry
        from shopman.cashman.models import Shift as CashmanShift
        from shopman.cashman.models import Terminal as CashTerminal

        self.stdout.write("  💵 Turnos de caixa...")

        admin = User.objects.filter(is_superuser=True).first()
        if not admin:
            self.stdout.write("  ⏭️  Sem superuser, pulando o caixa")
            return

        yesterday = timezone.localdate() - timedelta(days=1)
        yesterday_open = timezone.make_aware(datetime.combine(yesterday, time(8, 30)))
        yesterday_close = timezone.make_aware(datetime.combine(yesterday, time(18, 15)))

        terminal = CashTerminal.default()

        # O dispositivo do balcão da Nelson: Epson TM-T20, USB, rolo de 80mm
        # (confirmado com o Pablo em 2026-08-12). Declarar a largura aqui é o que
        # faz o `@page` do recibo parar de depender do driver — a superfície
        # escreve `--pos-roll-width` a partir disto. 80mm é também o default do
        # print CSS, então a declaração não muda o desenho: ela torna explícito
        # o que hoje é sorte, e é o gancho para um balcão com rolo diferente.
        hardware = dict(terminal.metadata.get("hardware") or {})
        # A geometria e o papel operacional fazem parte do cenário canônico de
        # impressão. Preenchemos somente lacunas: `seed` sem `--flush` também é
        # usado para refrescar datas em ambientes vivos e jamais pode apagar a
        # configuração aferida no Admin (rolo, corte, geometria da etiqueta).
        printer = dict(hardware.get("printer") or {})
        printer.setdefault("enabled", True)
        # ⚠️ `adapter` e `model` não são semeados. Eram rótulos sem leitor: o
        # seed cunhava "driver", o Admin cunhava "relay", e o mesmo terminal
        # mudava de texto na saúde conforme quem tinha salvado por último. Quem
        # responde se este terminal imprime é `hardware.device_agent`.
        printer.setdefault("roll_width_mm", 80)
        printer.setdefault("columns", 48)
        printer.setdefault("cut_mode", "partial")
        printer.setdefault("label_width_mm", 60)
        printer.setdefault("label_height_mm", 40)
        printer.setdefault("label_print_width_mm", 52)
        printer.setdefault("label_cut_mode", "none")
        printer.setdefault("role", "preparation")
        hardware["printer"] = printer

        # A gaveta do balcão pendura no RJ11 dessa mesma TM-T20 e abre pelo
        # agente local. Declarar aqui, SEM token, é deliberado: o token nasce no
        # Admin e forma par com a máquina do balcão — inventar um no seed criaria
        # um par que não existe do outro lado.
        #
        # ⚠️ Isto existe porque o reseed apagava a gaveta em silêncio (o terminal
        # é recriado, e antes só a impressora era declarada). O PDV escondia o
        # card e ninguém entendia por quê. Declarado sem token, o estado passa a
        # ser "tem gaveta, falta instalar" — que aponta para a próxima ação em
        # vez de fingir que o balcão não tem gaveta.
        hardware.setdefault(
            "cash_drawer",
            {"enabled": True, "adapter": "agent", "agent_url": "http://127.0.0.1:47811", "token": ""},
        )
        terminal.metadata = {**terminal.metadata, "hardware": hardware}
        terminal.save(update_fields=["metadata"])

        # Ontem: turno fechado com o livro inteiro — fundo de troco, as vendas do
        # PDV de ontem (uma linha `sale` por pedido, efeito em dinheiro só para o
        # que foi pago em espécie), uma sangria autorizada e a contagem cega com
        # R$ 3 a menos. Idempotente: se o turno de ontem já existe, não repete.
        already = CashmanShift.objects.filter(opened_by=admin, opened_at=yesterday_open).exists()
        if not already and not cash.open_shift_for_terminal(terminal):
            shift_yesterday = cash.open_shift(operator=admin, terminal=terminal, float_q=20000, at=yesterday_open)
            for order in (
                Order.objects.filter(
                    channel_ref=terminal.channel_ref,
                    created_at__gte=yesterday_open,
                    created_at__lte=yesterday_close,
                )
                .exclude(status__in=["cancelled", "returned"])
                .order_by("created_at")
            ):
                payment = dict((order.data or {}).get("payment") or {})
                method = str(payment.get("method") or "external")
                if payment.get("collection", "terminal") == "on_delivery":
                    continue
                cash_q = 0
                if method == "cash":
                    cash_q = int(payment.get("cash_received_q") or order.total_q or 0)
                cash.record(
                    CashEntry.Kind.SALE,
                    shift=shift_yesterday,
                    operator=admin,
                    amount_q=max(0, cash_q),
                    order_ref=order.ref,
                    payment_ref=str(payment.get("intent_ref") or ""),
                    payload={"method": method, "collection": "terminal"},
                    at=order.created_at,
                )
            # Ontem também teve venda em conta (Restaurante Sabor da Terra): a
            # linha `sale` entra com efeito zero e o Payman fica devendo.
            self._seed_house_account_sales(shift_yesterday, admin, yesterday_open, "yesterday")
            # A sangria sai do que a gaveta TEM: R$ 300 num dia com vendas em
            # dinheiro, R$ 100 quando o histórico do perfil não trouxe venda de
            # ontem no PDV (o livro nunca pode ficar negativo por dado de demo).
            in_drawer_q = cash.balance(shift_yesterday)
            withdrawal_q = 30000 if in_drawer_q >= 30300 else 10000
            cash.record(
                CashEntry.Kind.CASH_OUT,
                shift=shift_yesterday,
                operator=admin,
                approved_by=admin,
                amount_q=-withdrawal_q,
                reason="Retirada para depósito",
                at=timezone.make_aware(datetime.combine(yesterday, time(14, 0))),
            )
            expected_q = cash.expected_before_count(shift_yesterday)
            cash.close_shift(
                shift_yesterday,
                counted_q=expected_q - 300,  # faltou R$ 3,00 na gaveta
                actor=admin,
                notes="Dia tranquilo, faltou R$3 no caixa.",
                at=yesterday_close,
            )

        # Hoje: turno aberto com fundo de troco.
        today_shift = cash.open_shift_for_terminal(terminal)
        if today_shift is None:
            # 08:45, ou agora se o seed roda antes disso: um turno aberto no futuro
            # mostrava "Turno aberto em 05/11, 08:45" com o relógio da loja em
            # 06:51 (beta 05/11, PDV2-24).
            today_open = min(
                timezone.make_aware(datetime.combine(timezone.localdate(), time(8, 45))),
                timezone.now(),
            )
            today_shift = cash.open_shift(operator=admin, terminal=terminal, float_q=20000, at=today_open)

        self.stdout.write("  ✅ 2 turnos de caixa (ontem fechado + hoje aberto)")

        if today_shift is not None and today_shift.opened_by_id == admin.pk:
            self._seed_house_account_sales(today_shift, admin, today_shift.opened_at, "today")
            self._seed_house_account_settlement(today_shift, admin)
            self._seed_courier_change_and_equipment(today_shift, admin)

    def _seed_house_account_sales(self, shift, admin, opened_at, which: str):
        """Vendas "em conta" no turno: `sale` com efeito zero + intent `account` autorizado (= deve)."""
        from shopman.cashman import services as cash
        from shopman.cashman.models import Entry as CashEntry
        from shopman.payman import PaymentService

        plan = {
            # (cliente, sku, qtd, hora): o Restaurante leva baguete e shokupan; o Café, croissant.
            # Horas DENTRO do turno (abre 8h30/8h45): às 7h a venda entrava no livro
            # antes de o caixa abrir.
            "yesterday": [("CLI-002", "TRADI", 10, 9), ("CLI-002", "FORMA", 4, 10)],
            "today": [("CLI-002", "TRADI", 8, 9), ("CLI-004", "CRO", 12, 10)],
        }[which]
        day = timezone.localtime(opened_at).date()
        now = timezone.now()
        for index, (customer_ref, sku, qty, hour) in enumerate(plan):
            # Convenção dos refs do seed: o 2º segmento é a data yymmdd.
            ref = f"CONTA-{day:%y%m%d}-{customer_ref.removeprefix('CLI-')}{sku}"
            if Order.objects.filter(ref=ref).exists():
                continue
            customer = Customer.objects.filter(ref=customer_ref).first()
            product = Product.objects.filter(sku=sku).first()
            if customer is None or product is None:
                continue
            # A hora da venda cabe entre a abertura do turno e o agora, na ordem do
            # plano: com hora fixa, o seed das 5h50 gravava venda das 8h20 (CEN-10).
            # O turno que acabou de abrir (seed antes das 8h45) põe as vendas no
            # agora: o pedido, a cobrança e o lançamento do livro, todos juntos.
            at = min(
                max(
                    min(
                        timezone.make_aware(datetime.combine(day, time(hour, 20))),
                        now - timedelta(minutes=5 * (len(plan) - index)),
                    ),
                    opened_at + timedelta(minutes=1 + index),
                ),
                now,
            )
            order = self._make_qa_order(
                ref=ref,
                channel_ref="pdv",
                status=Order.Status.COMPLETED,
                items=[self._qa_line(product, qty)],
                data={
                    "customer_ref": customer.ref,
                    "customer": {"name": customer.name, "phone": customer.phone or ""},
                    "fulfillment_type": "pickup",
                    "payment": {"method": "account", "collection": "terminal", "amount_q": product.base_price_q * qty},
                },
                created_at=at,
                completed_at=at,
                handle_ref=customer.phone or "",
            )
            intent = PaymentService.charge_to_account(
                order.ref,
                order.total_q,
                customer_ref=customer.ref,
                idempotency_key=f"order-payment:{order.ref}:account:terminal",
                gateway_data={"collection": "terminal", "terminal_ref": shift.terminal.ref},
            )
            PaymentIntent.objects.filter(pk=intent.pk).update(created_at=at, authorized_at=at)
            data = dict(order.data)
            data["payment"] = {**data["payment"], "intent_ref": intent.ref, "tenders": [
                {"method": "account", "amount_q": order.total_q, "collection": "terminal", "status": "received", "intent_ref": intent.ref}
            ]}
            Order.objects.filter(pk=order.pk).update(data=data)
            cash.record(
                CashEntry.Kind.SALE,
                shift=shift,
                operator=admin,
                amount_q=0,
                order_ref=order.ref,
                payment_ref=intent.ref,
                payload={"method": "account", "collection": "terminal", "intents": {"account": intent.ref}},
                at=at,
            )

    def _seed_house_account_settlement(self, shift, admin):
        """O Restaurante passou hoje e acertou a venda mais antiga em dinheiro; o resto segue em aberto."""
        from shopman.cashman.models import Entry as CashEntry

        from shopman.shop.services import house_account

        if CashEntry.objects.filter(shift=shift, kind=CashEntry.Kind.ACCOUNT_SETTLED).exists():
            return
        from shopman.payman import PaymentService

        oldest = PaymentService.account_open_intents("CLI-002").first()
        if oldest is None:
            return
        try:
            house_account.settle_account("CLI-002", oldest.amount_q, "cash", shift=shift, actor=admin)
        except house_account.HouseAccountError as exc:
            self.stdout.write(f"  ⚠️  acerto de conta não entrou: {exc}")

    def _seed_courier_change_and_equipment(self, shift, admin):
        """Entregas da casa hoje: uma já acertada (troco voltou, maquininha voltou) e uma na rua.

        - DLV-ACERTADA: 2 croissants (R$ 26), cliente paga com R$ 50: R$ 24 de troco levado
          e os mesmos R$ 24 de volta; maquininha foi junto e voltou no acerto.
        - DLV-NARUA: R$ 74, cliente paga com R$ 100: entregador levou R$ 26 de troco e a
          maquininha; ainda não voltou — aparece no quadro do gestor.

        ⚠️ O troco volta INTEGRAL porque o entregador nunca fica com troco: ele
        leva os R$ 24, entrega ao cliente e volta com a nota de R$ 50 — R$ 26 de
        venda e R$ 24 de troco de volta, gaveta +R$ 26. O seed gravava
        ``change_back_q=0`` ("usou tudo"), e com isso plantava R$ 24 de sobra
        fantasma no turno de demonstração: quem conferisse o fechamento cego à
        mão encontraria uma diferença que a casa nunca teve.
        """
        from shopman.shop.services import operator_orders

        if Order.objects.filter(ref__in=["DLV-ACERTADA", "DLV-NARUA"]).exists():
            return
        croissant = Product.objects.filter(sku="CRO").first()
        baguete = Product.objects.filter(sku="TRADI").first()
        customer = Customer.objects.filter(ref="CLI-003").first()
        if croissant is None or baguete is None or customer is None:
            return
        from shopman.backstage.models import DeliveryDevice

        # This method belongs only to the dynamic demo profile. A named demo
        # reader exercises the same allocation/return contract, never a bypass.
        device, _ = DeliveryDevice.objects.get_or_create(
            identification="DEMO-COURIER-READER", defaults={"label": "Maquininha de demonstração"},
        )
        equipment_ref = f"card_machine:{device.ref}"
        # Entrega a domicílio sai com NFC-e (a cobrança na porta a emite na
        # conclusão), e a SEFAZ exige CPF e endereço completo do destinatário.
        # Sem os dois, o seed plantava uma nota recusada e um alerta crítico
        # ``fiscal_emit_failed`` a cada reseed — defeito que a casa nunca teve.
        # Por isso o pedido é de telefone pelo PDV (o único lugar que pede o CPF
        # da nota) e o endereço é o cadastrado do cliente.
        home = CustomerAddress.objects.filter(customer=customer, is_default=True).first()
        if home is None:
            return
        structured = {
            "formatted_address": home.formatted_address,
            "route": home.route,
            "street_number": home.street_number,
            "complement": home.complement,
            "neighborhood": home.neighborhood,
            "city": home.city,
            "state_code": home.state_code,
            "postal_code": home.postal_code,
        }
        base_data = {
            "customer_ref": customer.ref,
            "customer": {"name": customer.name, "phone": customer.phone or ""},
            "fulfillment_type": "delivery",
            "delivery_address": home.formatted_address,
            "delivery_address_structured": {k: v for k, v in structured.items() if v},
            # CPF sintético de dígito verificador válido: dado de demonstração.
            "fiscal": {"issue_document": True, "tax_id": "12345678909"},
        }

        settled = self._make_qa_order(
            ref="DLV-ACERTADA",
            channel_ref="pdv",
            status=Order.Status.READY,
            items=[self._qa_line(croissant, 2)],
            data={**base_data, "payment": {"method": "cash", "collection": "on_delivery", "change_for_q": 5000}},
            minutes_ago=150,
            handle_ref=customer.phone or "",
        )
        change_out = operator_orders.change_out_suggested_q(settled)
        operator_orders.advance_order(
            settled, actor=admin.get_username(), change_out_q=change_out, cash_shift=shift, equipment=[equipment_ref]
        )
        settled.refresh_from_db()
        operator_orders.advance_order(settled, actor=admin.get_username())  # entregue
        settled.refresh_from_db()
        operator_orders.settle_delivery_cash(
            settled, cash_shift=shift, actor=admin.get_username(), change_back_q=change_out, equipment_back=True
        )

        on_the_road = self._make_qa_order(
            ref="DLV-NARUA",
            channel_ref="pdv",
            status=Order.Status.READY,
            items=[self._qa_line(baguete, 3), self._qa_line(croissant, 2)],
            data={**base_data, "payment": {"method": "cash", "collection": "on_delivery", "change_for_q": 10000}},
            minutes_ago=25,
            handle_ref=customer.phone or "",
        )
        operator_orders.advance_order(
            on_the_road,
            actor=admin.get_username(),
            change_out_q=operator_orders.change_out_suggested_q(on_the_road),
            cash_shift=shift,
            equipment=[equipment_ref],
        )
        self.stdout.write("  ✅ Conta na casa (2 clientes), acerto em dinheiro, entregas com troco e maquininha")

    # ────────────────────────────────────────────────────────────────
    # Operation checklists (abertura, rotina, fechamento)
    # ────────────────────────────────────────────────────────────────

    def _seed_operation_checklist_runs(self):
        self.stdout.write("  ✅ Execuções de checklists operacionais...")

        admin = User.objects.filter(is_superuser=True).first()
        if not admin:
            self.stdout.write("  ⏭️  Sem superuser, pulando execuções de checklists")
            return

        expected = {"nelson-opening", "nelson-routine", "nelson-closing"}
        checklists = {
            template.ref: template
            for template in OperationChecklistTemplate.objects.filter(ref__in=expected)
        }
        missing = sorted(expected - checklists.keys())
        if missing:
            raise CommandError(
                "descritor Nelson não materializou os templates operacionais: "
                f"{', '.join(missing)}"
            )

        today = timezone.localdate()
        yesterday = today - timedelta(days=1)
        OperationChecklistRun.objects.filter(context__seed="nelson").delete()

        opening_run = start_checklist_run(
            template=checklists["nelson-opening"],
            business_date=today,
            shift_ref="manha",
            user=admin,
            context={"seed": "nelson", "state": "completed_opening"},
        )
        for task in opening_run.task_runs.select_related("template"):
            if task.evidence_required == OperationEvidence.NUMBER:
                complete_task_run(task, user=admin, evidence_number=200, notes="Fundo de troco conferido.")
            elif task.evidence_required == OperationEvidence.DOUBLE_CHECK:
                complete_task_run(task, user=admin, notes="Equipamentos verificados.")
                supervise_task_run(task, user=admin, notes="Dupla conferência seed.")
            else:
                complete_task_run(task, user=admin, evidence_text="Conferido no seed operacional.")
        complete_checklist_run(opening_run, user=admin)

        routine_run = start_checklist_run(
            template=checklists["nelson-routine"],
            business_date=today,
            shift_ref="tarde",
            user=admin,
            context={"seed": "nelson", "state": "routine_in_progress"},
        )
        for task in routine_run.task_runs.filter(template__ref__in=["nelson-routine-tables-clean", "nelson-routine-showcase-restock"]):
            complete_task_run(task, user=admin, evidence_text="Conferido durante a rotina.")

        closing_run = start_checklist_run(
            template=checklists["nelson-closing"],
            business_date=yesterday,
            shift_ref="noite",
            user=admin,
            context={"seed": "nelson", "state": "completed_closing"},
        )
        for task in closing_run.task_runs.select_related("template"):
            if task.evidence_required == OperationEvidence.NUMBER:
                complete_task_run(task, user=admin, evidence_number=33, notes="Total agregado de não vendidos.")
            elif task.evidence_required == OperationEvidence.DOUBLE_CHECK:
                complete_task_run(task, user=admin, notes="Fechamento conferido.")
                supervise_task_run(task, user=admin, notes="Dupla conferência seed.")
            else:
                complete_task_run(task, user=admin, evidence_text="Conferido no fechamento.")
        complete_checklist_run(closing_run, user=admin)

        self.stdout.write("  ✅ 3 execuções de checklist operacional")

    # ── B.I.: a série que dá o que ver ──────────────────────────────────────
    #
    # O resto do seed grava pedidos e fornadas DIRETO no banco, sem passar pelo
    # lifecycle — rápido e determinístico, mas deixa o B.I. cego: sem movimento
    # de estoque não há prateleira, sem prateleira não há sobra nem falta, e as
    # métricas de abastecimento nascem vazias por construção.
    #
    # Esta seção fecha esse buraco escrevendo o que a operação real escreveria,
    # com PERFIS distintos e reconhecíveis: um produto que acaba cedo todo dia,
    # um que sobra sempre, um que só falha no fim de semana, um pausado. Sem
    # perfis, o gráfico vira ruído e ninguém consegue dizer se a tela está certa.

    BI_SHELF_PROFILES = {
        # sku: (produção/dia, hora que acaba ou None, dias de folga)
        "CRO": (42, 11, ()),          # some cedo: subprodução crônica
        "PCHOC": (36, 13, ()),      # some no meio da tarde
        "TRADI": (22, 16, ()),            # aguenta quase o dia
        "CPG": (16, None, ()),         # sempre sobra
        "MDLN": (68, 12, (5, 6)),      # só falta no fim de semana
    }

    # Dois anos: é o alcance do histórico real da casa, e sem ele nenhuma
    # pergunta de "o que esperar" tem o que comparar — um mês de dados não tem
    # duas quartas de dezembro nem um único dia das mães.
    BI_LONG_DAYS = 730

    def _seed_bi_history(self, products, positions, days: int = 42) -> None:
        """Prateleira, faltas, forno e contexto do dia — o que o B.I. lê.

        Duas escalas, e é assim na vida real: o **abastecimento** (prateleira,
        faltas, forno) só existe no presente curto, porque depende do ledger da
        casa; a **venda** vem de dois anos de histórico, que é o que sustenta
        sazonalidade e previsibilidade.
        """
        vitrine = positions.get("vitrine")
        if vitrine is None:
            return
        self._seed_episode_kinds()
        self._seed_consumption_roles()
        self._seed_consumption_tags()
        self._seed_seating()
        self._seed_bi_aliases()
        self._seed_bi_alert_rules()
        self._seed_business_days(days=days)
        self._seed_shelf_movements(products, vitrine, days=days)
        self._seed_shelf_outages(products, days=days)
        self._seed_oven_runs(days=days)
        self._seed_day_weather(days=self.BI_LONG_DAYS)
        self._seed_day_calendar(days=self.BI_LONG_DAYS)
        sales = self._seed_long_sales_history(products, days=self.BI_LONG_DAYS)
        native = self._seed_recent_native_volume(products, days=days)
        # A série diária materializada é derivada do que acabou de ser semeado:
        # recomputada do zero, senão a projeção leria a tabela de um seed antigo.
        from shopman.backstage.bi.daily_series import refresh_all

        materialized = refresh_all()
        self.stdout.write(
            f"  ✅ B.I.: {days} dias de prateleira/faltas/forno, "
            f"{self.BI_LONG_DAYS} dias de contexto, {sales} vendas históricas, "
            f"{native} pedidos nativos de volume e {materialized} dias materializados"
        )

    def _seed_episode_kinds(self) -> None:
        """As opções que o operador escolhe no fechamento.

        Vocabulário da casa, editável no Admin. ``affects_demand`` marca o que
        atrapalhou a venda — esses dias saem da amostra que ensina quanto
        produzir, porque vender pouco sem energia não é procura baixa.
        """
        from shopman.backstage.models import OperationEpisodeKind

        catalogo = [
            ("falta-de-energia", "Faltou energia", "A loja ficou sem luz", True, 10),
            ("falta-de-agua", "Faltou água", "Sem água na cozinha", True, 20),
            ("equipamento-parado", "Equipamento parado", "Forno, geladeira ou PDV fora", True, 30),
            # Duas causas diferentes, com ações diferentes: sem conexão se liga
            # para a operadora; sistema fora do ar se chama o suporte.
            ("falta-de-conexao", "Faltou internet", "A loja ficou sem conexão", True, 40),
            ("sistema-fora", "Sistema fora do ar", "Sistema indisponível, com internet ok", True, 45),
            ("rua-interditada", "Rua interditada", "Obra ou bloqueio na porta", True, 50),
            ("chuva-forte", "Chuva forte", "Temporal esvaziou a rua", True, 60),
            ("evento-na-regiao", "Evento na região", "Movimento fora do normal", False, 70),
            ("equipe-reduzida", "Equipe reduzida", "Faltou gente no turno", True, 80)
        ]
        for ref, label, hint, afeta, ordem in catalogo:
            OperationEpisodeKind.objects.update_or_create(
                ref=ref,
                defaults={
                    "label": label, "hint": hint,
                    "affects_demand": afeta, "position": ordem, "is_active": True,
                },
            )

    def _seed_consumption_roles(self) -> None:
        """O vocabulário que faz a cesta dizer quem sentou e quem levou.

        As LEITURAS são três, porque são três as coisas que a regra sabe usar.
        Os papéis são cinco porque bebida é um fato à parte da leitura: três
        perguntas do B.I. (strike rate, bebidas por pedido, receita de bebida
        pronta industrializada) precisam saber "esta linha é bebida? preparada
        ou pronta?" — e isso é dado do papel, não nome de categoria hardcoded.
        Bebida preparada e bebida pronta leem IGUAL a "consome aqui" (ancoram):
        trocar um SKU entre eles não muda perfil nenhum, só a conta de bebida.

        A âncora é a bebida: nesta casa, quem pede bebida pra levar é quantidade
        desprezível, então bebida na cesta significa alguém que sentou.

        ⚠️ Aqui nasce só o VOCABULÁRIO. Etiquetar produto a produto é curadoria
        do gestor, no Admin — e tem de ser, porque o nome engana: "Hambúrguer
        100g" é o pão, não o sanduíche.
        """
        from shopman.backstage.models import Beverage, ConsumptionRole, Reading

        # O peso (%) é a vocação em graus — P(consumido aqui | está na cesta).
        # Parte da leitura e é editável no Admin, por papel e por SKU: é o que
        # transforma a faixa piso–teto numa estimativa (passo 1 do
        # BI-CONSUMPTION-PROFILES §8; o passo 2 mede pela comanda).
        catalog = [
            ("bebida-preparada", "Bebida preparada",
             "Café, chá, frappé, soda da casa: feita aqui, bebida aqui",
             Reading.ANCHOR, Beverage.PREPARED, 95, 5),
            ("bebida-pronta", "Bebida pronta",
             "Água, refrigerante, suco de garrafa: abre e bebe aqui",
             Reading.ANCHOR, Beverage.READY, 95, 6),
            ("consome-aqui", "Consome aqui",
             "Prato quente, lanche montado, sobremesa servida", Reading.ANCHOR,
             Beverage.NONE, 95, 10),
            ("leva", "Leva",
             "Pão, geleia, café em grão: o que sai pela porta", Reading.TAKEAWAY,
             Beverage.NONE, 5, 20),
            ("hibrido", "Híbrido",
             "Croissant, doce, pão japonês: serve aos dois usos", Reading.HYBRID,
             Beverage.NONE, 50, 30)
        ]
        for ref, label, hint, reading, beverage, weight, position in catalog:
            ConsumptionRole.objects.update_or_create(
                ref=ref,
                defaults={
                    "label": label, "hint": hint, "reading": reading,
                    "beverage": beverage, "eat_in_weight": weight,
                    "ordering": position, "is_active": True,
                },
            )

    def _seed_consumption_tags(self) -> None:
        """A curadoria do dono, produto a produto (revisada em 17/08/2026).

        Etiqueta é decisão de negócio, não dedução: o `propose_consumption_tags`
        propõe a partir da coleção, mas quem confirma é quem conhece o cardápio.
        Estas 59 linhas entram como `reviewed=True` porque foram
        conferidas uma a uma — diferente de proposta, que nasce falsa.

        Duas correções que só a revisão pegaria: os **salgados** da casa são
        prato quente (croque, queijo-quente, jambon-beurre), então ancoram; e a
        **viennoiserie** é híbrida, não "de levar" — croissant, pain au
        chocolat, madeleine e os pães japoneses servem aos dois usos.
        """
        from shopman.backstage.models import ConsumptionRole, ProductConsumptionTag

        curated = {
            # Bebida é papel próprio (mesma leitura de "consome aqui"), porque
            # o B.I. conta bebida por pedido. Preparada = feita na casa; pronta
            # = industrializada. Água é pronta.
            "bebida-preparada": [
                "CAP", "CHBLU", "CHCAM", "CHROU", "CHSOP", "SP", "FRAP", "CAPMO",
                "SDLA"],
            "bebida-pronta": [
                "AGUA-MINERAL-PRATA-310"],
            "consome-aqui": [
                "CQCOM",
                "CQMA", "CQMO",
                "JB", "MELSA",
                "PERDU",
                "QJQT"],
            "leva": [
                "TRADI", "BGG",
                "BRBB", "CPG",
                "CPX",
                "KUP",
                "TRABB", "HOL", "HOL4", "BRBB2",
                "QUEIJO-CAMEMBERT-ILEDEFRANCE-125", "FORMA"],
            "hibrido": [
                "COE", "CI", "CO",
                "CRO", "FENDU", "MDLN", "MELON",
                "MIB", "PCHOC", "RTAT",
                "TABAT", "TPND"],
        }
        roles = {role.ref: role for role in ConsumptionRole.objects.all()}
        for role_ref, skus in curated.items():
            role = roles.get(role_ref)
            if role is None:
                continue
            for sku in skus:
                ProductConsumptionTag.objects.update_or_create(
                    sku=sku,
                    defaults={"role": role, "reviewed": True,
                              "note": "curadoria do cardápio 2027"},
                )

        self._seed_historical_consumption_tags(roles)

    def _seed_historical_consumption_tags(self, roles) -> None:
        """A curadoria dos SKUs do YOOGA — o histórico também tem dono.

        Os dois anos importados usam SKUs do sistema antigo (CT, PC, FA…), que
        não estão no cardápio 2027. Sem etiqueta própria, cada um cairia na
        reserva por categoria — e "Pães Finos" (55% da receita, de croissant a
        pão de forma) é grossa demais para decidir sozinha. O dono revisou os
        61 SKUs dessa categoria em 18/08/2026, linha a linha, e a decisão vale
        para qualquer ambiente que carregue o histórico — por isso mora aqui, e
        não só no banco do staging.

        A regra que ele fixou na revisão: **a bebida no pedido é que define**.
        Salgado montado (Hot Dog Vienna, Deli, Croissant Presunto, Folhado) NÃO
        ancora sozinho — é híbrido, como a viennoiserie. O que vira "leva" é o
        pão de abastecimento: forma, burger bun, pão de hot dog, pita, challah,
        nanterre, kuro pan (o dado concorda: 63–99% dessas vendas são de 4+
        unidades, e a bebida acompanha só 17–23% delas).

        Os combos do Yooga (jul/24–jul/25: 9 mil linhas sem SKU e sem
        categoria, em 5,5 mil vendas) entram pelo NOME (`nome:`) como "consome
        aqui" — confirmado pelo dono no Admin em 18/08. NÃO como bebida: a
        linha é o combo inteiro, e contá-la como refrigerante jogaria R$ 140
        mil de hotdog na receita de bebida pronta.
        """
        from shopman.backstage.models import ProductConsumptionTag

        note_a = "pão de levar, revisão do dono 18/08/2026 (Pães Finos do Yooga)"
        note_h = "híbrido confirmado pelo dono 18/08/2026: a bebida no pedido é que define"
        historical = {
            "leva": (note_a, [
                "FORMA", "MFA",              # Forma Artesanal - 6 Fatias
                "BRBB", "MBBB", "BRBBP",   # Brioche Burger Bun
                "HOL", "MPHO", "MIPHO",   # Pão Para Hot Dog
                "PIT", "MPI",              # Pita
                "CHLH", "MCH",              # Challah
                "BRNT", "MBN",              # Brioche Nanterre
                "KUP", "MKP",              # Kuro Pan
                "KUBB", "MKPB",            # Kuro Pan Burger
            ]),
            "hibrido": (note_h, [
                # viennoiserie e doces
                "PCHOC", "MPC", "CRO", "MCT", "CN", "MDLN", "MMD", "BICH", "MBH",
                "BRCH", "MBCH", "CRP", "MCM", "BRRSN", "MPR", "CO", "MCO",
                "COC", "MCOC", "MA", "MMA", "MELON", "MME",
                # os pães-bicho (melonpan): Coelhinho, Caranguejo, Ursinho, Porquinho
                "COE", "JO", "MJO", "URS", "MANU", "PORQ", "MANP",
                # salgados montados: a bebida define, não o salgado
                "HOD", "MHO", "HODP", "DELI", "MDL", "CRPQ", "MCPQ", "FFGO", "FFGOP",
                # os mesmos produtos com SKU do iFood (só entrega; a etiqueta é
                # coerência, a entrega precede a cesta)
                "IFOOD_7b8ad920c82b11eea8170d006",
                "IFOOD_7a2d5980c82b11eead2087b32",
                "IFOOD_7ee4ad50c82b11eea051db114",
                "IFOOD_a8feac8b-0c72-43b6-a067-b9e451585762"
            ]),
            "consome-aqui": ("combo do Yooga sem SKU: lanche + refrigerante, come aqui. Confirmado pelo dono 18/08/2026", [
                "nome:Combo Cola + Hotdog", "nome:Combo Citrus + Hotdog",
                "nome:Combo Cola + Donut", "nome:Combo Citrus + Donut"
            ]),
        }
        # Segunda rodada (19/08/2026): as 70 propostas que restavam — cafés,
        # pratos e pães rústicos do Yooga — revisadas pelo dono. Duas decisões
        # que o dado sozinho não daria: ciabatta, tabatière, fendu e mini
        # baguete ficam HÍBRIDOS (como seus gêmeos no cardápio 2027, para o
        # histórico não discordar do cardápio), embora só 14–18% das vendas
        # levem bebida; e as mini focaccias são lanchinho, híbridas também.
        # O café do Yooga vira "bebida preparada" por curadoria, não por
        # reserva de categoria.
        round_two = (
            ("bebida-preparada", "café/chá da casa, revisão do dono 19/08/2026 (SKUs do Yooga)", [
                "CAP", "SP", "SPMC", "CAFL", "CHOQ", "FRAP", "MOCHA", "CTFV", "CAPMO", "VIEN", "CHHIB", "SFTCH"
            ]),
            ("consome-aqui", "prato servido à mesa, revisão do dono 19/08/2026 (SKUs do Yooga)", [
                "CQMO", "QJQT", "CQMA", "CQCOM", "JB", "PERDU",   # croques, queijo quente, jambon, pain perdu
            ]),
            ("leva", "pão rústico / mercearia, revisão do dono 19/08/2026 (SKUs do Yooga)", [
                "ITA", "TRADI", "CPBG", "CPG", "CPX", "BGG", "BGL", "FOB", "TRABB", "FOA", "BAT", "CPR",
                "MBAX", "MBF", "MCF", "MCGO", "MCPX", "MBAP", "MCBT", "MFOA", "MBA", "MCGR",
                "BGGP", "FOC", "MPH",
                # chás Kãnfa em pouch/lata (mercearia, como CHA-LATA)
                "CHA-INTUICAO-KANFA-P50", "CHA-ACONCHEGO-KANFA-P50", "CHA-INTIMIDADE-KANFA-P50", "CHA-ACONCHEGO-KANFA-L50", "CHA-NAMASTE-KANFA-P50", "CHA-INTUICAO-KANFA-L70",
                "CHA-NAMASTE-KANFA-L70", "CHA-INTIMIDADE-KANFA-L50", "CHA-CHALOSOFIA-KANFA-P50", "CHA-VITAL-KANFA-P50", "CHA-MAMA-KANFA-L70", "CHA-MAMA-KANFA-P50",
                # pães com SKU do iFood (só entrega)
                "IFOOD_76da4710c82b11ee8012e9ac1", "IFOOD_7554d170c82b11ee9bb70dcd9"
            ]),
            ("hibrido", "serve aos dois usos (como no cardápio 2027; mini focaccia é lanchinho), revisão do dono 19/08/2026", [
                "CI", "CIQ", "MCI", "TABAT", "MTB", "FENDU", "MFE", "MIB",
                "FOBP", "FOAP", "FOCP", "MMICBT", "MMIF"
            ]),
        )
        entries = [(ref, note, skus) for ref, (note, skus) in historical.items()] + list(round_two)
        for role_ref, note, skus in entries:
            role = roles.get(role_ref)
            if role is None:
                continue
            for sku in skus:
                ProductConsumptionTag.objects.update_or_create(
                    sku=sku, defaults={"role": role, "reviewed": True, "note": note},
                )

    def _relink_bi_aliases(self) -> None:
        """Devolve aos de-paras de produto o alvo que o flush soltou, agora por SKU.

        Só faz algo depois de um `--flush` (é ele quem anota os SKUs). O pk do
        Product muda a cada seed; o SKU é o nome estável — é por ele que a
        curadoria atravessa o reseed inteira.
        """
        remembered = getattr(self, "_alias_product_keys", None)
        if not remembered:
            return
        from shopman.offerman.models import Product

        from shopman.backstage.models import ProductAlias

        # SKU primeiro; nome como segunda chance, e só quando é ÚNICO no catálogo
        # novo. A segunda chance não é luxo: o catálogo vivo do staging tem SKUs
        # editados à mão (CROISSANT), o seed tem os curtos do cardápio (CT) — o
        # produto é o mesmo e o nome diz isso ("Croissant" = "Croissant").
        product_by_sku: dict[str, object] = {}
        name_counts: dict[str, int] = {}
        product_by_name: dict[str, object] = {}
        for pk, sku, name in Product.objects.values_list("pk", "sku", "name"):
            product_by_sku[sku] = pk
            key = name.strip().casefold()
            name_counts[key] = name_counts.get(key, 0) + 1
            product_by_name[key] = pk
        by_target: dict[object, list[int]] = {}
        extinct = 0
        for alias_pk, (sku, name) in remembered.items():
            product_pk = product_by_sku.get(sku)
            if product_pk is None:
                key = name.strip().casefold()
                product_pk = product_by_name.get(key) if name_counts.get(key) == 1 else None
            if product_pk is None:
                extinct += 1
                continue
            by_target.setdefault(product_pk, []).append(alias_pk)
        relinked = 0
        for product_pk, alias_pks in by_target.items():
            relinked += ProductAlias.objects.filter(pk__in=alias_pks).update(product=product_pk)
        note = f" ({extinct} sem produto no catálogo novo: extintos)" if extinct else ""
        self.stdout.write(f"  ✅ {relinked} de-paras de produto religados por SKU ou nome{note}")

    def _restore_terminal_config(self) -> None:
        """Devolve aos terminais a config que o flush fotografou, e recria os que sumiram.

        Só faz algo depois de um `--flush` (é ele quem fotografa). O seed recria
        apenas o `pdv-main`, e nele replanta apenas `metadata["hardware"]` — todo o
        resto da config da loja (`station`, `default_fulfillment_type`,
        `favorite_collection_refs`, `auto_lock_seconds`) e todo terminal com outro
        `ref` dependem desta volta para existir.

        Quem vence o quê: a loja vence em tudo que declarou; o seed preenche as
        lacunas. No `hardware` isso é por periférico — a impressora que a loja
        cadastrou não é sobrescrita pela do seed, mas a gaveta que o seed declara
        entra se a loja não tinha nenhuma.
        """
        remembered = getattr(self, "_terminal_config", None)
        if not remembered:
            return
        from shopman.cashman.models import Terminal as CashTerminal

        restored = 0
        recreated = 0
        for ref, saved in remembered.items():
            terminal, created = CashTerminal.objects.get_or_create(ref=ref)
            recreated += created
            fresh = terminal.metadata or {}
            metadata = {**fresh, **saved["metadata"]}
            fresh_hardware = fresh.get("hardware") or {}
            saved_hardware = saved["metadata"].get("hardware") or {}
            hardware = {**fresh_hardware, **saved_hardware}
            # A loja vence campo a campo dentro do periférico. Assim uma aferição
            # de rolo de 58 mm continua intacta, mas uma versão nova do seed pode
            # acrescentar `columns`, `cut_mode` e `role` sem exigir que alguém
            # apague e recadastre a impressora inteira.
            for peripheral, saved_config in saved_hardware.items():
                fresh_config = fresh_hardware.get(peripheral)
                if isinstance(fresh_config, dict) and isinstance(saved_config, dict):
                    hardware[peripheral] = {**fresh_config, **saved_config}
            if hardware:
                metadata["hardware"] = hardware
            terminal.label = saved["label"]
            terminal.channel_ref = saved["channel_ref"]
            terminal.location_ref = saved["location_ref"]
            terminal.is_active = saved["is_active"]
            terminal.metadata = metadata
            terminal.save(update_fields=["label", "channel_ref", "location_ref", "is_active", "metadata"])
            restored += 1
        note = f" ({recreated} recriados do zero)" if recreated else ""
        self.stdout.write(f"  ✅ {restored} terminais com a config da loja de volta{note}")

    def _seed_bi_aliases(self) -> None:
        """Os vocabulários do B.I. — de-para de categoria e de forma de pagamento.

        Eram tuplas em código (a tabela de categoria do consumo, o vocabulário do
        histórico em ``bi_payments``); agora são linhas de ``CategoryAlias`` e
        ``PaymentMethodAlias``, editáveis no Admin. Nascem CONFIRMADAS porque
        são a curadoria já feita com o dono (17–18/08) — a máquina não decidiu
        nada aqui. A ordem manda: a primeira que casa vence, então o específico
        tem posição menor que o genérico ("pães finos" antes de "pão", senão
        38.369 linhas de viennoiserie cairiam em "leva").

        Só o de-para de PRODUTO fica de fora: ele é por SKU real do Yooga e é
        sugerido pelo ``suggest_aliases`` a partir do histórico carregado.
        """
        from shopman.backstage.models import AliasStatus, CategoryAlias, PaymentMethodAlias

        # As categorias do export real do Yooga (medidas em 18/08, linhas
        # afetadas entre parênteses); leituras decididas pelo dono.
        categories = (
            ("pães finos", "hybrid"),          # 38.369 — viennoiserie serve aos dois usos
            ("paes finos", "hybrid"),
            ("sanduíche", "anchor"),           # 907 — tartine é prato montado, come aqui
            ("sanduiche", "anchor"),
            ("tartine", "anchor"),
            ("sobremesa", "anchor"),           # 108 — decisão do dono: consumo local
            ("pães rústicos", "takeaway"),     # 15.299
            ("paes rusticos", "takeaway"),
            ("café", "anchor"),                # 5.211
            ("cafe", "anchor"),
            ("bebida", "anchor"),
            ("suco", "anchor"),
            ("refri", "anchor"),
            ("mercearia", "takeaway"),
            ("chai", "anchor"),                # 290 — "Festival Chai" é bebida (dono, 18/08).
                                               # Vem DEPOIS de mercearia: a lata de chai
                                               # da prateleira é compra, não consumo.
            ("doce", "hybrid"),
            ("salgado", "hybrid"),
            ("confeitaria", "hybrid"),
            ("lanche", "anchor"),              # lanche montado come aqui, como a tartine
            # Genéricos por último: só pegam o que os específicos não pegaram.
            ("pão", "takeaway"),
            ("pao", "takeaway"),
            ("padaria", "takeaway"),
        )
        for position, (pattern, reading) in enumerate(categories, start=1):
            CategoryAlias.objects.update_or_create(
                pattern=pattern,
                defaults={
                    "position": position * 10,
                    "reading": reading,
                    "status": AliasStatus.CONFIRMED,
                    "note": "curadoria do dono (17–18/08/2026)",
                },
            )

        # Forma de pagamento crua do histórico → forma canônica da casa. O
        # específico antes do genérico: "vale refeição" antes de "vale",
        # "cartão de crédito" antes de "cartão".
        payments = (
            ("pix", "pix"),
            ("dinheiro", "cash"),
            ("especie", "cash"),
            ("espécie", "cash"),
            ("credito", "credit"),
            ("crédito", "credit"),
            ("debito", "debit"),
            ("débito", "debit"),
            ("vale", "voucher"),
            ("ticket", "voucher"),
            ("alelo", "voucher"),
            ("sodexo", "voucher"),
            ("ifood", "ifood"),
            ("cartao", "card"),
            ("cartão", "card"),
        )
        for position, (pattern, method_key) in enumerate(payments, start=1):
            PaymentMethodAlias.objects.update_or_create(
                pattern=pattern,
                defaults={
                    "position": position * 10,
                    "method_key": method_key,
                    "status": AliasStatus.CONFIRMED,
                    "note": "vocabulário do histórico Yooga",
                },
            )

    def _seed_bi_alert_rules(self) -> None:
        """Os primeiros alarmes do B.I. — regras como dado, editáveis no Admin.

        Cinco regras, quatro ativas: o faturamento de ontem abaixo de 70% da média
        do mesmo dia da semana (4 semanas) avisa o operador uma vez por dia. A
        de importação silenciosa nasce DESLIGADA: o export do Yooga é único até
        hoje; quando um export passar a ser recorrente, ativa-se e ajusta-se a
        cadência — a regra existe para o gestor achar, não para disparar à toa.
        """
        from shopman.backstage.models import BIAlertRule

        rules = (
            {
                "ref": "faturamento-abaixo-do-esperado",
                "label": "Faturamento do dia abaixo do esperado",
                "metric": BIAlertRule.Metric.DAILY_REVENUE_VS_BASELINE,
                "is_active": True,
                "severity": "warning",
                "cooldown_minutes": 24 * 60,
                "threshold_percent": 70,
                "baseline_weeks": 4,
            },
            {
                "ref": "importacao-yooga-silenciosa",
                "label": "Importação do Yooga não chegou",
                "metric": BIAlertRule.Metric.IMPORT_SILENCE,
                "is_active": False,
                "severity": "warning",
                "cooldown_minutes": 24 * 60,
                "source": "yooga",
                "expected_every_days": 7,
            },
            # O guard da fusão como alarme: um pedido de teste num dia antigo apaga
            # ~110 vendas do Yooga daquele dia — certo por regra, mudo não.
            {
                "ref": "pedido-nativo-apagou-historico",
                "label": "Pedido nativo apagou histórico",
                "metric": BIAlertRule.Metric.NATIVE_OVERRIDES_HISTORY,
                "is_active": True,
                "severity": "warning",
                "cooldown_minutes": 7 * 24 * 60,
                "lookback_days": 7,
                "max_native_orders": 5,
                "min_historical_dropped": 20,
            },
            # Apuração: o aviso ao operador não carrega nome nem valor; o detalhe
            # é para quem audita. Régua inicial R$ 50,00 em 7 dias — ajuste do dono.
            {
                "ref": "quebra-de-caixa-acumulada",
                "label": "Quebra de caixa acumulada por operador",
                "metric": BIAlertRule.Metric.CASH_VARIANCE_BY_DRAWER,
                "is_active": True,
                "severity": "warning",
                "cooldown_minutes": 24 * 60,
                "lookback_days": 7,
                "threshold_q": 5000,
            },
            # Fecha o ciclo humano da camada canônica: lote novo com linhas sem
            # de-para confirmado é número ainda não confiável.
            {
                "ref": "de-para-de-produto-pendente",
                "label": "De-para de produto pendente",
                "metric": BIAlertRule.Metric.CURATION_PENDING,
                "is_active": True,
                "severity": "warning",
                "cooldown_minutes": 7 * 24 * 60,
                "source": "yooga",
                "threshold_percent": 20,
            },
        )
        for rule in rules:
            BIAlertRule.objects.update_or_create(ref=rule["ref"], defaults={k: v for k, v in rule.items() if k != "ref"})

    def _seed_seating(self) -> None:
        """O salão real da Nelson (informado pelo dono, 17/08).

        Capacidade oficial: 4 mesas internas + 4 externas + 6 lugares de balcão.
        Ficam FORA da conta as duas mesinhas altas de bistrô (em pé) e o bancão
        externo — eles existem e comportam gente em dia cheio, mas contá-los
        esconderia o momento em que a casa bateu no teto, que é exatamente o que
        a leitura precisa enxergar. Pelo mesmo motivo o sofá das mesas internas,
        que permite apertar mais gente com menos conforto, não vira lugar novo.
        """
        from shopman.backstage.models import SeatingSpot, SpotKind, SpotShape

        # (ref, rótulo, sigla, tipo, forma, área, lugares, conta, x, y): a planta
        # que o PDV › Ajustes › Salão desenha. Posição só entra em mesa ainda sem
        # posição: rodar o seed de novo não desfaz o desenho do operador.
        spots = []
        for index in range(1, 5):
            column, row = (index - 1) % 2, (index - 1) // 2
            spots.append((f"mesa-interna-{index}", f"Mesa interna {index}", f"M{index}",
                          SpotKind.TABLE, SpotShape.ROUND, "Salão interno", 2, True,
                          70 + column * 130, 80 + row * 130))
        for index in range(1, 5):
            spots.append((f"mesa-externa-{index}", f"Mesa externa {index}", f"E{index}",
                          SpotKind.TABLE, SpotShape.SQUARE, "Calçada", 2, True,
                          70 + (index - 1) * 130, 490))
        for index in range(1, 7):
            spots.append((f"balcao-{index}", f"Balcão {index}", f"B{index}",
                          SpotKind.COUNTER, SpotShape.STOOL, "Balcão", 1, True,
                          520, 60 + (index - 1) * 58))
        for index in range(1, 3):
            spots.append((f"bistro-{index}", f"Mesinha alta {index}", f"A{index}",
                          SpotKind.TABLE, SpotShape.ROUND, "Salão interno", 2, False,
                          340, 80 + (index - 1) * 130))
        spots.append(("bancao-externo", "Bancão externo", "BX",
                      SpotKind.COUNTER, SpotShape.LONG, "Calçada", 4, False, 600, 495))

        for ref, label, short_label, kind, shape, area, seats, counts, plan_x, plan_y in spots:
            spot, _ = SeatingSpot.objects.update_or_create(
                ref=ref,
                defaults={
                    "label": label, "kind": kind, "area": area,
                    "seats": seats, "counts_in_capacity": counts,
                },
            )
            if spot.plan_x is None or spot.plan_y is None:
                spot.short_label = spot.short_label or short_label
                spot.shape = shape
                spot.plan_x, spot.plan_y = plan_x, plan_y
                spot.save(update_fields=["short_label", "shape", "plan_x", "plan_y"])

    def _seed_business_days(self, *, days: int) -> None:
        """Expediente congelado por dia — o denominador das métricas de tempo."""
        from shopman.backstage.services.business_day import stamp_day

        today = timezone.localdate()
        for offset in range(1, days + 1):
            stamp_day(today - timedelta(days=offset))

    def _seed_shelf_movements(self, products, vitrine, *, days: int) -> None:
        """Fornada de manhã, venda ao longo do dia, sobra descartada no fim.

        Escreve o ledger como a operação escreveria: MAKE na chegada, SELL na
        saída, WASTE no fechamento. É isso que faz `shelf_history` enxergar
        quando o produto chegou e quando acabou.
        """
        from shopman.stockman.models import Move, Quant

        today = timezone.localdate()
        rng = random.Random(20260815)
        for sku, (base, soldout_hour, weekend_only) in self.BI_SHELF_PROFILES.items():
            if sku not in products:
                continue
            quant, _ = Quant.objects.get_or_create(
                sku=sku, position=vitrine, target_date=None, batch=""
            )
            for offset in range(1, days + 1):
                day = today - timedelta(days=offset)
                if not self._shop_operates_on(day):
                    continue
                produced = max(1, base + rng.randint(-4, 4))
                acaba = soldout_hour if not weekend_only or day.weekday() in weekend_only else None
                sold = produced if acaba else int(produced * 0.75)
                Move.objects.create(
                    quant=quant, delta=Decimal(produced), kind=Move.Kind.MAKE,
                    reason=f"Recebido de produção: seed {day}",
                    timestamp=self._at(day, 9),
                )
                Move.objects.create(
                    quant=quant, delta=Decimal(-sold), kind=Move.Kind.SELL,
                    reason=f"Entrega hold:seed-{day}",
                    timestamp=self._at(day, acaba or 16),
                )
                leftover = produced - sold
                if leftover:
                    Move.objects.create(
                        quant=quant, delta=Decimal(-leftover), kind=Move.Kind.WASTE,
                        reason=f"perda_vencido:{day}",
                        timestamp=self._at(day, 18),
                    )

    def _seed_shelf_outages(self, products, *, days: int) -> None:
        """Períodos sem poder vender: os que acabaram e um que ficou pausado.

        O registro nasce da observação em tempo real, que o seed não roda — então
        aqui ele é escrito direto, espelhando o que teria sido observado.
        """
        from shopman.backstage.models import OutageReason, ShelfOutage

        today = timezone.localdate()
        now = timezone.now()
        for sku, (_, soldout_hour, weekend_only) in self.BI_SHELF_PROFILES.items():
            if sku not in products or soldout_hour is None:
                continue
            for offset in range(1, days + 1):
                day = today - timedelta(days=offset)
                if not self._shop_operates_on(day):
                    continue
                if weekend_only and day.weekday() not in weekend_only:
                    continue
                ShelfOutage.objects.get_or_create(
                    sku=sku, channel_ref=STOREFRONT_REF,
                    started_at=self._at(day, soldout_hour),
                    defaults={
                        "reason": OutageReason.SOLD_OUT,
                        # Volta na abertura do dia seguinte; a falta de ontem,
                        # com o seed rodando antes das 9h, acaba agora, não no futuro.
                        "ended_at": min(self._at(day + timedelta(days=1), 9), now),
                    },
                )
        # Um produto parado por decisão: é o que a métrica de tempo pausado lê.
        pausado = "KUP"
        if pausado in products:
            ShelfOutage.objects.get_or_create(
                sku=pausado, channel_ref=STOREFRONT_REF,
                started_at=self._at(today - timedelta(days=9), 9),
                defaults={
                    "reason": OutageReason.PAUSED,
                    "ended_at": self._at(today - timedelta(days=4), 18),
                },
            )

    def _seed_oven_runs(self, *, days: int) -> None:
        """Fatos sintéticos de forno com cobertura PARCIAL para BI.

        Cobertura 100% esconderia o indicador que mostra se a equipe está mesmo
        usando o timer; aqui ~70% das fornadas têm medição. Não são timers locais
        persistidos: são medições concluídas, marcadas inequivocamente como seed.
        """
        from shopman.craftsman.models import WorkOrder

        from shopman.backstage.models import OvenRun

        rng = random.Random(20260816)
        finished = WorkOrder.objects.filter(
            source_ref__startswith="seed:production:",
            status=WorkOrder.Status.FINISHED,
            finished_at__isnull=False,
        ).order_by("-target_date")[: days * 4]
        OvenRun.objects.filter(metadata__seed="nelson").delete()
        for index, wo in enumerate(finished):
            if index % 10 < 3:  # 30% sem medição: fornada em que ninguém armou
                continue
            # Um operador pode ter usado o timer real sobre uma WO de cenário.
            # Esse fato sem marcador de seed vence e jamais é substituído.
            if OvenRun.objects.filter(work_order_ref=wo.ref).exists():
                continue
            planned = rng.choice((18, 22, 25, 30)) * 60
            real = planned + rng.randint(-180, 420)  # às vezes passa do ponto
            armed = wo.finished_at - timedelta(seconds=real)
            OvenRun.objects.create(
                work_order_ref=wo.ref,
                oven_ref=wo.position_ref or "",
                operator_ref=wo.operator_ref or "",
                planned_seconds=planned,
                armed_at=armed,
                concluded_at=wo.finished_at,
                status="concluded",
                metadata={
                    "seed": "nelson",
                    "source": "synthetic_bi_history",
                },
            )

    def _seed_day_weather(self, *, days: int) -> None:
        """Clima de exemplo, CARIMBADO como exemplo.

        Dado de demonstração não pode se passar por medição: `sources.weather`
        diz "seed", e quem injetar o arquivo real sobrescreve.
        """
        from shopman.backstage.models import DayContext

        today = timezone.localdate()
        rng = random.Random(20260817)
        for offset in range(1, days + 1):
            day = today - timedelta(days=offset)
            estacao = 1 if day.month in (12, 1, 2, 3) else 0
            tmax = Decimal(str(round(22 + estacao * 7 + rng.uniform(-4, 5), 1)))
            context, _ = DayContext.objects.get_or_create(date=day)
            context.temp_max_c = tmax
            context.temp_min_c = tmax - Decimal("9.0")
            context.temp_avg_c = tmax - Decimal("4.5")
            context.rain_mm = Decimal(str(round(max(0.0, rng.uniform(-8, 14)), 1)))
            context.sources = {**(context.sources or {}), "weather": "seed"}
            context.save()
        # Previsão de exemplo para hoje e os dois dias seguintes: o Planejamento
        # diz "previsão 24 °C e sol" no cabeçalho. Carimbada como previsão de
        # seed; o arquivo real de previsão (import_weather) sobrescreve.
        for offset in range(0, 3):
            day = today + timedelta(days=offset)
            estacao = 1 if day.month in (12, 1, 2, 3) else 0
            tmax = Decimal(str(round(22 + estacao * 7 + rng.uniform(-3, 4), 1)))
            context, _ = DayContext.objects.get_or_create(date=day)
            context.temp_max_c = tmax
            context.temp_min_c = tmax - Decimal("9.0")
            context.temp_avg_c = tmax - Decimal("4.5")
            context.rain_mm = Decimal(str(round(max(0.0, rng.uniform(-10, 6)), 1)))
            context.sources = {**(context.sources or {}), "weather": "seed-forecast"}
            context.save()

    def _at(self, day, hour: int):
        """Instante local do dia — o B.I. lê tudo em hora da loja."""
        return timezone.make_aware(datetime.combine(day, time(hour=hour)))

    # ── Calendário e histórico longo: a base de "o que esperar" ──────────────

    # Fixos nacionais + o aniversário de Londrina. Móveis saem da Páscoa.
    BI_FIXED_HOLIDAYS = {
        (1, 1): ("Confraternização Universal", "national"),
        (4, 21): ("Tiradentes", "national"),
        (5, 1): ("Dia do Trabalho", "national"),
        (9, 7): ("Independência", "national"),
        (10, 10): ("Aniversário de Londrina", "city"),
        (10, 12): ("Nossa Senhora Aparecida", "national"),
        (11, 2): ("Finados", "national"),
        (11, 15): ("Proclamação da República", "national"),
        (11, 20): ("Consciência Negra", "national"),
        (12, 25): ("Natal", "national"),
    }

    def _seed_day_calendar(self, *, days: int) -> None:
        """Feriados do período, com véspera e volta derivadas.

        Sem isso o recorte "tipo de dia" não existe num banco semeado: a regra
        da casa é que a dimensão só aparece quando há calendário carregado, e um
        banco de teste sem feriado nenhum esconderia a funcionalidade em vez de
        demonstrá-la.
        """
        from shopman.backstage.models import DayContext

        today = timezone.localdate()
        first = today - timedelta(days=days)
        holidays: dict[date, tuple[str, str]] = {}
        commercial: dict[date, str] = {}
        for year in range(first.year, today.year + 2):
            for (month, day_of), value in self.BI_FIXED_HOLIDAYS.items():
                holidays[date(year, month, day_of)] = value
            easter = self._easter(year)
            holidays[easter - timedelta(days=47)] = ("Carnaval", "national")
            holidays[easter - timedelta(days=2)] = ("Sexta-feira Santa", "national")
            holidays[easter + timedelta(days=60)] = ("Corpus Christi", "national")
            commercial.update(self._commercial_dates(year))

        # Véspera e volta saem da UNIÃO: o sábado antes do dia das mães enche
        # tanto quanto a véspera de um feriado. A véspera guarda DE QUAL data
        # ela é véspera — numa padaria fechada no domingo, é no sábado que o
        # dia das mães acontece.
        special = {
            **{day: name for day, (name, _scope) in holidays.items()},
            **commercial,  # data comercial nomeia o dia quando é os dois
        }

        # O calendário cobre até um ano à frente: perguntar "o que esperar no
        # dia das mães que vem" exige saber que ele vem.
        for offset in range(-365, days + 1):
            day = today - timedelta(days=offset)
            name, scope = holidays.get(day, ("", ""))
            context, _ = DayContext.objects.get_or_create(date=day)
            context.holiday_name = name
            context.holiday_scope = scope
            context.commercial_name = commercial.get(day, "")
            context.eve_of = special.get(day + timedelta(days=1), "")
            context.is_special_eve = bool(context.eve_of)
            context.is_post_special = (day - timedelta(days=1)) in special
            context.has_calendar = True
            context.sources = {**(context.sources or {}), "holiday": "seed"}
            context.save()

    def _commercial_dates(self, year: int) -> dict:
        """As datas que movem a Nelson sem serem feriado (lista do dono).

        O Natal e a Páscoa são feriado E data comercial: os dois campos convivem
        porque respondem perguntas diferentes (a loja abre? / o movimento sobe?).
        """
        easter = self._easter(year)
        return {
            self._nth_sunday(year, 5, 2): "Dia das Mães",
            self._nth_sunday(year, 8, 2): "Dia dos Pais",
            easter: "Páscoa",
            date(year, 6, 12): "Dia dos Namorados",
            date(year, 12, 25): "Natal",
        }

    @staticmethod
    def _nth_sunday(year: int, month: int, nth: int) -> date:
        first = date(year, month, 1)
        first_sunday = first + timedelta(days=(6 - first.weekday()) % 7)
        return first_sunday + timedelta(days=7 * (nth - 1))

    @staticmethod
    def _easter(year: int) -> date:
        """Domingo de Páscoa (algoritmo gregoriano anônimo)."""
        a, b, c = year % 19, year // 100, year % 100
        d, e = b // 4, b % 4
        g = (b - (b + 8) // 25 + 1) // 3
        h = (19 * a + b - d - g + 15) % 30
        i, k = c // 4, c % 4
        el = (32 + 2 * e + 2 * i - h - k) % 7
        m = (a + 11 * h + 22 * el) // 451
        month = (h + el - 7 * m + 114) // 31
        return date(year, month, (h + el - 7 * m + 114) % 31 + 1)

    # ── Calibração: os pesos abaixo vêm da OPERAÇÃO REAL, não de chute ──────
    #
    # Primeira versão destes números era palpite meu, e errava o volume em ~8×
    # (16 vendas/dia contra ~111 reais). Um seed que erra de ordem de grandeza
    # não demonstra a tela: ensina o dono a desconfiar dela.
    #
    # Fonte: painel do próprio Yooga da Nelson (81.255 pedidos, jul/2024 a
    # 20/jul/2026). Só a FORMA vem de lá; nenhuma venda real é copiada.

    # Pedidos/dia por dia da semana ÷ média dos dias abertos. O domingo real tem
    # 224 pedidos em dois anos (a casa não abre), e fica aqui só por completude.
    BI_WEEKDAY_WEIGHT = (0.87, 0.90, 0.90, 0.92, 1.11, 1.30, 0.02)

    # Pedidos/mês ÷ média. Duas surpresas contra a intuição: **julho é o pico**
    # (não dezembro), e **janeiro despenca** para um terço — é quando a casa
    # para. Dezembro é um mês comum.
    BI_MONTH_WEIGHT = (0.31, 0.86, 1.03, 0.96, 1.11, 1.03, 1.48, 1.24, 1.02, 1.08, 0.94, 0.94)

    # Pedidos por dia de expediente, na média (81.255 ÷ ~626 dias abertos).
    BI_DAILY_ORDERS = 128

    def _seed_long_sales_history(self, products, *, days: int) -> int:
        """Dois anos de venda com estrutura reconhecível.

        Vai para ``HistoricalSale`` e não para ``Order`` de propósito, e o
        motivo é o mesmo da vida real: o passado longo da casa não tem ledger,
        estoque nem fornada — é só venda. Gravar dois anos de pedidos nativos
        inventaria um passado operacional que nunca existiu, além de custar
        caro.

        A origem fica carimbada como ``seed``: dado de demonstração não pode se
        passar por um export real que ninguém carregou.
        """
        from shopman.backstage.models import (
            DayContext,
            HistoricalSale,
            HistoricalSaleItem,
            ImportBatch,
        )

        # Limpa o que ESTE seed criou antes — nunca o que veio de um export.
        # Vem antes de qualquer saída antecipada de propósito: faxina não pode
        # depender de haver catálogo, senão um ambiente sem produtos guarda
        # linhas sintéticas órfãs para sempre. As vendas saem antes do lote
        # (a FK protege o lote enquanto houver venda pendurada).
        HistoricalSale.objects.filter(source="seed").delete()
        ImportBatch.objects.filter(source="seed").delete()

        # ⚠️ Onde já existe histórico de verdade, não se inventa histórico.
        # Sem esta guarda, rodar o seed num ambiente com o export carregado
        # somava dois anos sintéticos aos dois anos reais, e TODA leitura do
        # B.I. passava a ser metade ficção — o `source` rotula a série, mas os
        # totais são a soma. Com o delete acima, um ambiente semeado no passado
        # se limpa sozinho ao atualizar.
        real = HistoricalSale.objects.exclude(source="seed")
        if real.exists():
            self.stdout.write(
                f"  ↷ histórico sintético pulado: já há {real.count()} vendas reais carregadas"
            )
            return 0

        catalogo = [p for sku, p in products.items() if sku in self.BI_SHELF_PROFILES]
        if not catalogo:
            catalogo = list(products.values())[:8]
        if not catalogo:
            return 0

        today = timezone.localdate()
        rng = random.Random(20260819)
        contexts = {
            row.date: row
            for row in DayContext.objects.filter(date__gte=today - timedelta(days=days))
        }

        sales, items_by_key = [], {}
        external_id = 1
        for offset in range(days, 0, -1):
            day = today - timedelta(days=offset)
            if not self._shop_operates_on(day):
                continue
            context = contexts.get(day)
            if context is not None and context.holiday_name:
                continue  # feriado de portas fechadas não vende
            count = self._bi_sales_count(day, context, offset=offset, days=days, rng=rng)
            price_factor = self._bi_price_factor(offset=offset, days=days)
            for _ in range(count):
                lines = [
                    (product, rng.randint(1, 3), int(product.base_price_q * price_factor))
                    for product in rng.sample(catalogo, k=min(len(catalogo), rng.randint(1, 3)))
                ]
                total_q = sum(unit * qty for _p, qty, unit in lines)
                sales.append(
                    HistoricalSale(
                        source="seed",
                        external_id=external_id,
                        occurred_at=self._at(day, rng.choice((8, 9, 10, 10, 11, 12, 15, 16, 17))),
                        total_q=total_q,
                        # Forma de pagamento crua, como o export externo entrega.
                        # Sem ela a previsão de troco não teria de onde tirar
                        # "quantas vendas em dinheiro num sábado", que é o único
                        # fator dela com dois anos de base.
                        payment=self._bi_historical_payment(day, rng),
                        is_delivery=rng.random() < 0.12,
                    )
                )
                items_by_key[external_id] = lines
                external_id += 1

        # Dado sintético também tem lote: a proveniência de TODA venda histórica
        # é declarada, e aqui ela diz "seed", sem arquivo nem hash.
        batch = ImportBatch.objects.create(
            source="seed",
            status=ImportBatch.Status.DONE,
            rows_read=len(sales),
            sales_created=len(sales),
            items_created=sum(len(lines) for lines in items_by_key.values()),
            notes="histórico sintético gerado pelo seed",
        )
        for sale in sales:
            sale.batch = batch
        HistoricalSale.objects.bulk_create(sales, batch_size=1000)
        ids = dict(
            HistoricalSale.objects.filter(source="seed").values_list("external_id", "id")
        )
        HistoricalSaleItem.objects.bulk_create(
            [
                HistoricalSaleItem(
                    sale_id=ids[key], seq=seq, product_name=product.name,
                    sku=product.sku, category=self._bi_category(product),
                    qty=Decimal(qty), unit_price_q=unit, line_total_q=unit * qty,
                )
                for key, lines in items_by_key.items()
                for seq, (product, qty, unit) in enumerate(lines, start=1)
            ],
            batch_size=1000,
        )
        return len(sales)

    def _bi_sales_count(self, day, context, *, offset: int, days: int, rng) -> int:
        """Quantas vendas naquele dia, com as estruturas que o B.I. deve achar.

        Cada fator existe para uma pergunta virar visível na tela: dia da
        semana, sazonalidade do ano, véspera e volta de feriado, data
        comercial, clima e crescimento da casa.
        """
        base = float(self.BI_DAILY_ORDERS)
        weight = self.BI_WEEKDAY_WEIGHT[day.weekday()] * self.BI_MONTH_WEIGHT[day.month - 1]
        if context is not None:
            if context.is_special_eve:
                # A véspera de uma data comercial carrega quase todo o peso
                # dela: a casa fecha no domingo do dia das mães, então é no
                # sábado que a compra acontece. Véspera de feriado comum tem o
                # empurrão modesto de sempre.
                commercial = self.BI_COMMERCIAL_WEIGHT.get(context.eve_of)
                weight *= 1 + (commercial - 1) * 0.9 if commercial else 1.35
            if context.is_post_special:
                weight *= 0.85
            if context.temp_max_c is not None and context.temp_max_c > 30:
                weight *= 0.9
            if context.rain_mm is not None and context.rain_mm > 6:
                weight *= 0.78
            # A data comercial vem do contexto já carregado, não de uma segunda
            # conta de calendário: duas contas divergiriam no primeiro ano em
            # que alguém editasse uma delas.
            weight *= self.BI_COMMERCIAL_WEIGHT.get(context.commercial_name, 1.0)
        return max(1, int(base * weight * rng.uniform(0.85, 1.15)))

    # A rampa do ticket, relativa ao preço do catálogo de hoje: o histórico real
    # começa em R$ 42,65 (jul/2024) e termina em R$ 66,30 (jul/2026).
    BI_TICKET_RAMP = (0.75, 1.19)

    def _bi_price_factor(self, *, offset: int, days: int) -> float:
        """O crescimento da casa mora no TICKET, não no volume.

        Nos dois anos reais o número de pedidos por mês ficou **estável** (até
        caiu um pouco) e o ticket médio subiu 55%. Inventar crescimento de
        volume, como a primeira versão fazia, contradiria o próprio dado — e o
        método de "nível do presente" ganha demonstração igual pelo preço.
        """
        start, end = self.BI_TICKET_RAMP
        return start + (end - start) * (days - offset) / max(days, 1)

    # Quanto cada data move o movimento, para a estrutura existir no dado.
    BI_COMMERCIAL_WEIGHT = {
        "Dia das Mães": 1.9,
        "Natal": 2.2,
        "Páscoa": 1.6,
        "Dia dos Pais": 1.4,
        "Dia dos Namorados": 1.2,
    }

    def _seed_recent_native_volume(self, products, *, days: int) -> int:
        """Volume de verdade nos dias recentes, do lado do Shopman.

        Sem isto o seed descreve uma casa que **não existe**: dois anos de
        histórico com ~128 vendas/dia e um presente com quatro pedidos de QA por
        dia. Como o dia nativo vence o histórico no mesmo dia (regra certa,
        evita contar a venda duas vezes), o presente medido virava 12% do
        passado — e a projeção inteira saía oito vezes baixa, com toda a
        aparência de estar certa.

        Os pedidos de QA continuam onde estão; estes só somam o movimento que
        uma casa em operação teria. Vão em lote, sem passar pelo lifecycle:
        aqui interessa a série de vendas, não o ciclo do pedido.

        A venda por Pix/cartão ganha o pagamento que o PDV registra no Payman
        (atestado no terminal, ``PaymentService.settle``). Sem ele, a
        conciliação diária achava um ``digital_order_missing_intent`` por venda
        e mandava ``payment_reconciliation_failed`` ao gestor todo dia.
        """
        from shopman.orderman.models import OrderItem

        catalogo = [p for sku, p in products.items() if sku in self.BI_SHELF_PROFILES]
        if not catalogo:
            return 0

        Order.objects.filter(ref__startswith="BIV-").delete()
        PaymentIntent.objects.filter(order_ref__startswith="BIV-").delete()
        today = timezone.localdate()
        rng = random.Random(20260821)
        contexts = {
            row.date: row
            for row in DayContext.objects.filter(date__gte=today - timedelta(days=days))
        }

        created = 0
        for offset in range(1, days + 1):
            day = today - timedelta(days=offset)
            if not self._shop_operates_on(day):
                continue
            context = contexts.get(day)
            if context is not None and context.holiday_name:
                continue
            count = self._bi_sales_count(
                day, context, offset=offset, days=self.BI_LONG_DAYS, rng=rng
            )
            price_factor = self._bi_price_factor(offset=offset, days=self.BI_LONG_DAYS)
            orders, lines_by_ref, intents = [], {}, []
            sold_at = self._at(day, 11)
            for index in range(count):
                # Convenção de ref da casa: PREFIXO-aammdd-sufixo (há teste cobrando).
                ref = f"BIV-{day:%y%m%d}-{index}"
                lines = [
                    (product, rng.randint(1, 3), int(product.base_price_q * price_factor))
                    for product in rng.sample(
                        catalogo, k=min(len(catalogo), rng.randint(1, 3))
                    )
                ]
                total_q = sum(unit * qty for _p, qty, unit in lines)
                data = self._bi_native_payment(day, total_q, rng)
                method = data["payment"]["method"]
                if method in (PaymentIntent.Method.PIX, PaymentIntent.Method.CARD):
                    intent_ref = f"PI-{ref}"
                    data["payment"]["intent_ref"] = intent_ref
                    intents.append(
                        PaymentIntent(
                            ref=intent_ref, order_ref=ref, method=method,
                            status=PaymentIntent.Status.CAPTURED, amount_q=total_q,
                            gateway="", gateway_id="",
                            gateway_data={"asserted_at_terminal": True},
                            captured_at=sold_at,
                        )
                    )
                orders.append(
                    Order(
                        ref=ref, channel_ref="pdv", session_key=f"seed-{ref}",
                        status=Order.Status.COMPLETED,
                        total_q=total_q,
                        data=data,
                        snapshot={"seed": "nelson", "source": "bi_native_volume"},
                    )
                )
                lines_by_ref[ref] = lines
            Order.objects.bulk_create(orders, batch_size=500)
            ids = dict(
                Order.objects.filter(ref__startswith=f"BIV-{day:%y%m%d}-")
                .values_list("ref", "id")
            )
            OrderItem.objects.bulk_create(
                [
                    OrderItem(
                        order_id=ids[ref], line_id=f"{ref}-{seq}", sku=product.sku,
                        name=product.name, qty=Decimal(qty), unit_price_q=unit,
                        line_total_q=unit * qty,
                    )
                    for ref, lines in lines_by_ref.items()
                    for seq, (product, qty, unit) in enumerate(lines, start=1)
                ],
                batch_size=500,
            )
            # A cobrança aceita update: o bulk_create grava e um update por dia
            # recoloca o ``created_at`` na data da venda.
            PaymentIntent.objects.bulk_create(intents, batch_size=500)
            PaymentIntent.objects.filter(order_ref__startswith=f"BIV-{day:%y%m%d}-").update(
                created_at=sold_at,
            )
            # A transação é imutável (nem ``update`` passa): a data da venda entra
            # no próprio insert, uma linha por vez, dentro de uma única transação.
            with transaction.atomic():
                for intent in PaymentIntent.objects.filter(order_ref__startswith=f"BIV-{day:%y%m%d}-"):
                    _insert_dated(
                        PaymentTransaction(
                            intent=intent, type=PaymentTransaction.Type.CAPTURE, amount_q=intent.amount_q,
                        ),
                        sold_at,
                    )
            # O pedido concluído leva a data da venda em todos os carimbos: só com o
            # created_at, o histórico do Gestor mostrava BIV-260924 "de 05/11", o
            # dia do seed (beta 05/11, GES-27).
            Order.objects.filter(ref__startswith=f"BIV-{day:%y%m%d}-").update(
                created_at=sold_at, completed_at=sold_at, updated_at=sold_at,
            )
            created += len(orders)
        return created

    # Fatia das vendas pagas em espécie no balcão. Fim de semana puxa dinheiro
    # para cima (movimento de bairro, compra pequena); dia útil puxa para baixo.
    BI_CASH_SHARE = (0.30, 0.30, 0.30, 0.32, 0.36, 0.44, 0.44)

    def _bi_historical_payment(self, day, rng) -> str:
        """Texto cru de forma de pagamento, no dialeto do export externo."""
        roll = rng.random()
        if roll < self.BI_CASH_SHARE[day.weekday()]:
            return "DINHEIRO"
        return "PIX" if roll < 0.72 else rng.choice(("CARTAO DE CREDITO", "CARTAO DE DEBITO"))

    def _bi_native_payment(self, day, total_q: int, rng) -> dict:
        """O bloco ``payment`` de uma venda de balcão, como o PDV grava.

        O troco entra **medido**, e não estimado: é o que separa a previsão de
        troco de um chute. Uma parte das vendas em dinheiro sai sem
        ``tendered_q`` de propósito — o operador nem sempre digita o valor
        recebido, e a tela precisa enxergar esse buraco de medição em vez de
        encontrar um mundo perfeito que a casa não tem.
        """
        payment = {"method": "pix", "collection": "terminal", "amount_q": total_q}
        roll = rng.random()
        if roll >= self.BI_CASH_SHARE[day.weekday()]:
            payment["method"] = "pix" if roll < 0.72 else "card"
            return {"payment": payment}

        payment.update({"method": "cash", "cash_received_q": total_q})
        if rng.random() < 0.12:
            return {"payment": payment}  # ninguém registrou o valor recebido
        # A nota que o cliente entrega quase sempre é a mais próxima do total;
        # a de R$ 50 aparece, mas é minoria. Uniformizar os degraus inflaria o
        # troco médio e a tela pediria muito mais dinheiro do que a casa precisa.
        step = rng.choice((500, 500, 500, 1000, 1000, 2000))
        tendered_q = total_q if rng.random() < 0.10 else -(-total_q // step) * step
        payment["tendered_q"] = tendered_q
        payment["change_q"] = max(0, tendered_q - total_q)
        return {"payment": payment}

    def _bi_category(self, product) -> str:
        """Categoria da linha histórica — o recorte barato de 2 anos."""
        return {
            "CRO": "Viennoiserie", "PCHOC": "Viennoiserie",
            "TRADI": "Pães", "CPG": "Pães", "MDLN": "Confeitaria",
        }.get(product.sku, "Pães")
