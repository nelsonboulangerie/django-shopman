"""Aceite do reparo das lacunas da auditoria #4829 na ficha DEV-2026-306.

A auditoria do PR #4825 mediu duas lacunas que sobraram depois do conserto:

1. O `aceite` da ficha declarava só o teste Python, embora a jornada também dependa da tela; o
   vitest de `surfaces/bi-nuxt/tests/production.test.ts` já lê `ProductionLots.vue` e prova a
   célula da perda, mas não estava no `aceite`.
2. O contrato de uma `_ReportLookup()` por leitura não tinha medida de consultas; só a prosa
   dizia que a leitura não pagava uma consulta por lote.

O código e o vitest já estão no `main`. Este aceite lê a ficha real e mede o B.I. de verdade: no
`main` de antes ele falha por `AssertionError` no primeiro teste (a ficha sem o vitest no `aceite`
e sem a medida); no PR, passa. O teste de consultas não toca rede nem browser.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.stockman.models import Position

from shopman.backstage.projections.bi_production import build_bi_production
from shopman.backstage.services import production

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-306.md"
CHAVES = count(1)

pytestmark = pytest.mark.django_db


@pytest.fixture(autouse=True)
def _postos(db):
    Position.objects.get_or_create(ref="vitrine", defaults={"name": "Vitrine", "is_saleable": True})
    Position.objects.get_or_create(ref="forno", defaults={"name": "Forno da frente", "is_default": True})


@pytest.fixture(autouse=True)
def _sem_insumo(monkeypatch):
    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])


@pytest.fixture
def recipe(db):
    return Recipe.objects.create(
        ref="bi-baguete-v1",
        name="Baguete do B.I.",
        output_sku="BIBAG",
        batch_size=Decimal("10"),
    )


@pytest.fixture(autouse=True)
def _cozinha(db):
    get_user_model().objects.create_user("ana", first_name="Ana", password="x", is_staff=True)


def _lote(recipe: Recipe, quantity: str = "10", target: date | None = None) -> WorkOrder:
    target = target or timezone.localdate()
    _, ref, _, _ = production.apply_planned(
        recipe_id=recipe.pk,
        quantity=quantity,
        target_date_value=target.isoformat(),
        position_ref="forno",
        actor="production:ana",
        idempotency_key=f"lacuna-4829-plan-{next(CHAVES)}",
    )
    work_order = WorkOrder.objects.get(ref=ref)
    production.apply_start(
        work_order_id=work_order.pk,
        quantity=quantity,
        actor="production:ana",
        expected_rev=work_order.rev,
        idempotency_key=f"lacuna-4829-start-{next(CHAVES)}",
    )
    return WorkOrder.objects.get(pk=work_order.pk)


def _fechar(work_order: WorkOrder, quantity: str, partition: list[dict]) -> WorkOrder:
    production.apply_finish(
        work_order_id=work_order.pk,
        quantity=quantity,
        actor="production:ana",
        partition=partition,
        expected_rev=WorkOrder.objects.values_list("rev", flat=True).get(pk=work_order.pk),
        idempotency_key=f"lacuna-4829-finish-{next(CHAVES)}",
    )
    return WorkOrder.objects.get(pk=work_order.pk)


def _padrao(quantity: str = "10") -> list[dict]:
    return [{"quantity": quantity, "quality_grade_ref": "standard"}]


def _ficha() -> tuple[dict, str]:
    texto = FICHA.read_text(encoding="utf-8")
    return json.loads(texto.split("---", 2)[1]), texto


def test_a_ficha_do_bi_declara_a_tela_e_a_medida_das_consultas():
    """O `aceite` tem os dois lados da jornada e a Tarefa 1 diz como as consultas são medidas."""
    cabecalho, texto = _ficha()
    assert "surfaces/bi-nuxt/tests/production.test.ts" in cabecalho["aceite"]
    assert "docs/tests/test_lacunas_4829.py" in cabecalho["aceite"]
    tarefa_1 = texto.split("### Tarefa 1:", 1)[1].split("### Tarefa 2:", 1)[0]
    assert "mede com `CaptureQueriesContext`" in tarefa_1
    assert "mesmo número de consultas" in tarefa_1


def test_a_leitura_nao_consulta_por_lote(recipe):
    """Uma `_ReportLookup()` por leitura: o número de consultas não cresce com os lotes."""
    hoje = timezone.localdate()
    _fechar(_lote(recipe, target=hoje), "10", _padrao())
    with CaptureQueriesContext(connection) as um_lote:
        build_bi_production()

    for offset in range(1, 5):
        _fechar(_lote(recipe, target=hoje - timedelta(days=offset)), "10", _padrao())
    with CaptureQueriesContext(connection) as cinco_lotes:
        build_bi_production()

    assert len(cinco_lotes) == len(um_lote), "a leitura passou a pagar consulta por lote"
