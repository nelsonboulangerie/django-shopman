"""O B.I. mostra a causa de cada parte da perda (DEV-2026-306, #3536/#4826).

A perda do dia é a mesma conta dos Relatórios: declarada + rendeu menos, cada
parte com a causa, quem fechou e a hora. "Rendeu mais" aparece com a causa e não
abate a perda. O teste do B.I. cobre a série diária, o período anterior, a
diferença sem causa registrada e a resposta da API.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from itertools import count
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from shopman.craftsman.models import Recipe, WorkOrder, WorkOrderEvent
from shopman.stockman.models import Position

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.bi_production import build_bi_production
from shopman.backstage.projections.production import LOSS_WITHOUT_CAUSE
from shopman.backstage.services import production

pytestmark = pytest.mark.django_db

_keys = count(1)


@pytest.fixture(autouse=True)
def _postos(db):
    Position.objects.get_or_create(ref="vitrine", defaults={"name": "Vitrine", "is_saleable": True})
    Position.objects.get_or_create(ref="forno", defaults={"name": "Forno da frente", "is_default": True})


@pytest.fixture(autouse=True)
def _sem_insumo(monkeypatch):
    monkeypatch.setattr(production, "check_finish_materials", lambda work_order: [])


@pytest.fixture
def recipe(db):
    return Recipe.objects.create(ref="bi-baguete-v1", name="Baguete do B.I.", output_sku="BIBAG", batch_size=Decimal("10"))


@pytest.fixture(autouse=True)
def _cozinha(db):
    get_user_model().objects.create_user("ana", first_name="Ana", password="x", is_staff=True)


def _lote(recipe, quantity: str = "10", target: date | None = None) -> WorkOrder:
    target = target or timezone.localdate()
    _, ref, _, _ = production.apply_planned(
        recipe_id=recipe.pk,
        quantity=quantity,
        target_date_value=target.isoformat(),
        position_ref="forno",
        actor="production:ana",
        idempotency_key=f"bi-causa-plan-{next(_keys)}",
    )
    work_order = WorkOrder.objects.get(ref=ref)
    production.apply_start(
        work_order_id=work_order.pk,
        quantity=quantity,
        actor="production:ana",
        expected_rev=work_order.rev,
        idempotency_key=f"bi-causa-start-{next(_keys)}",
    )
    return WorkOrder.objects.get(pk=work_order.pk)


def _fechar(work_order: WorkOrder, quantity: str, partition: list[dict], **deviation) -> WorkOrder:
    production.apply_finish(
        work_order_id=work_order.pk,
        quantity=quantity,
        actor="production:ana",
        partition=partition,
        expected_rev=WorkOrder.objects.values_list("rev", flat=True).get(pk=work_order.pk),
        idempotency_key=f"bi-causa-finish-{next(_keys)}",
        **deviation,
    )
    return WorkOrder.objects.get(pk=work_order.pk)


def _dia():
    today = timezone.localdate()
    return build_bi_production(date_from=today, date_to=today)


def _partes(day) -> list:
    parts = getattr(day, "loss_parts", None)
    assert parts is not None, "o B.I. ainda não abre a perda do dia nas partes"
    return list(parts)


def test_dia_mostra_perda_declarada_e_rendeu_menos_com_causa_quem_e_hora(recipe):
    com_perda = _fechar(
        _lote(recipe),
        "10",
        [
            {"quantity": "8", "quality_grade_ref": "standard"},
            {"quantity": "2", "quality_defect_ref": "overbaked", "loss": True},
        ],
    )
    rendeu_menos = _fechar(
        _lote(recipe),
        "7",
        [{"quantity": "7", "quality_grade_ref": "standard"}],
        yield_deviation_confirmed=True,
        yield_deviation_reason="A massa rendeu menos peças",
    )

    day = _dia().days[-1]
    parts = _partes(day)
    by_kind = {part.kind: part for part in parts}

    assert day.loss == "5"
    assert day.finished == "15"
    assert {part.kind for part in parts} == {"declared", "yield_shortfall"}

    declared = by_kind["declared"]
    assert (declared.kind_label, declared.quantity, declared.cause, declared.who) == (
        "Perda declarada",
        "2",
        "Assou demais",
        "Ana",
    )
    assert declared.at
    assert declared.counts_as_loss is True

    short = by_kind["yield_shortfall"]
    assert (short.kind_label, short.quantity, short.cause, short.who) == (
        "Rendeu menos",
        "3",
        "A massa rendeu menos peças",
        "Ana",
    )
    assert short.at
    assert short.counts_as_loss is True
    assert sum(Decimal(part.quantity) for part in parts if part.counts_as_loss) == Decimal("5")
    assert com_perda.ref != rendeu_menos.ref


def test_rendeu_mais_nao_abate_a_perda_declarada(recipe):
    _fechar(
        _lote(recipe),
        "12",
        [
            {"quantity": "10", "quality_grade_ref": "standard"},
            {"quantity": "2", "quality_defect_ref": "overbaked", "loss": True},
        ],
        yield_deviation_confirmed=True,
        yield_deviation_reason="Peças menores que o padrão",
    )

    day = _dia().days[-1]
    parts = _partes(day)
    by_kind = {part.kind: part for part in parts}

    # O realizado de 10 contra o previsto de 10 faria started - finished = 0; a
    # perda declarada de 2 continua sendo perda e o rendeu mais de 2 não a abate.
    assert day.loss == "2"
    assert day.finished == "10"
    assert (by_kind["declared"].quantity, by_kind["declared"].cause) == ("2", "Assou demais")
    assert (by_kind["yield_overshoot"].quantity, by_kind["yield_overshoot"].cause) == ("2", "Peças menores que o padrão")
    assert by_kind["yield_overshoot"].counts_as_loss is False
    assert sum(Decimal(part.quantity) for part in parts if part.counts_as_loss) == Decimal("2")


def test_diferenca_sem_causa_registrada_aparece_e_nunca_some(recipe):
    lote = _fechar(
        _lote(recipe),
        "7",
        [{"quantity": "7", "quality_grade_ref": "standard"}],
        yield_deviation_confirmed=True,
        yield_deviation_reason="A massa rendeu menos peças",
    )
    event = WorkOrderEvent.objects.get(work_order=lote, kind=WorkOrderEvent.Kind.FINISHED)
    payload = dict(event.payload)
    payload["context"] = {key: value for key, value in payload["context"].items() if key != "yield_deviation"}
    WorkOrderEvent.objects.filter(pk=event.pk).update(payload=payload)

    day = _dia().days[-1]
    parts = _partes(day)

    assert day.loss == "3"
    [part] = parts
    assert (part.kind_label, part.quantity, part.cause) == ("Rendeu menos", "3", LOSS_WITHOUT_CAUSE)


def test_periodo_anterior_usa_a_mesma_conta(recipe):
    _fechar(
        _lote(recipe, target=timezone.localdate() - timedelta(days=28)),
        "12",
        [
            {"quantity": "10", "quality_grade_ref": "standard"},
            {"quantity": "2", "quality_defect_ref": "overbaked", "loss": True},
        ],
        yield_deviation_confirmed=True,
        yield_deviation_reason="Peças menores que o padrão",
    )

    previous = build_bi_production().previous

    assert (previous.started_total, previous.finished_total, previous.loss_total) == ("10", "10", "2")


def test_api_leva_as_partes_do_dia(client, recipe):
    _fechar(
        _lote(recipe),
        "10",
        [
            {"quantity": "8", "quality_grade_ref": "standard"},
            {"quantity": "2", "quality_defect_ref": "overbaked", "loss": True},
        ],
    )
    user = get_user_model().objects.create_user("bi-causa", password="pw", is_staff=True)
    perm = Permission.objects.get(
        content_type=ContentType.objects.get_for_model(DayClosing),
        codename="view_bi",
    )
    user.user_permissions.add(perm)
    client.force_login(user)

    response = client.get(reverse("api-backstage-bi-production"))

    assert response.status_code == 200
    body = response.json()["bi"]
    day = body["days"][-1]
    assert "loss_parts" in day, "a API do B.I. ainda não leva as partes da perda"
    [part] = day["loss_parts"]
    assert (part["kind"], part["quantity"], part["cause"], part["who"]) == ("declared", "2", "Assou demais", "Ana")


def test_a_leitura_nao_consulta_por_lote(recipe):
    """Uma `_ReportLookup()` por leitura: o número de consultas não cresce com os lotes."""
    hoje = timezone.localdate()
    _fechar(_lote(recipe, target=hoje), "10", [{"quantity": "10", "quality_grade_ref": "standard"}])
    with CaptureQueriesContext(connection) as um_lote:
        build_bi_production()

    for offset in range(1, 5):
        _fechar(
            _lote(recipe, target=hoje - timedelta(days=offset)),
            "10",
            [{"quantity": "10", "quality_grade_ref": "standard"}],
        )
    with CaptureQueriesContext(connection) as cinco_lotes:
        build_bi_production()

    assert len(cinco_lotes) == len(um_lote), "a leitura passou a pagar consulta por lote"


def test_a_ficha_do_bi_declara_a_tela_e_a_medida_das_consultas():
    """A auditoria #4829: o aceite da ficha declara a tela e mede as consultas.

    O teste Python sozinho não prova a jornada na tela; o vitest de
    `surfaces/bi-nuxt/tests/production.test.ts` lê `ProductionLots.vue` e prova a
    célula da perda. A ficha declara os dois lados no `aceite`, e o contrato de uma
    `_ReportLookup()` por leitura tem uma medida de consultas, não só prosa.
    """
    raiz = Path(__file__).resolve().parents[3]
    texto = (raiz / "docs/frentes/DEV-2026-306.md").read_text(encoding="utf-8")
    cabecalho = json.loads(texto.split("---", 2)[1])

    assert "surfaces/bi-nuxt/tests/production.test.ts" in cabecalho["aceite"]
    tarefa_1 = texto.split("### Tarefa 1:", 1)[1].split("### Tarefa 2:", 1)[0]
    assert "CaptureQueriesContext" in tarefa_1 or "número de consultas" in tarefa_1
