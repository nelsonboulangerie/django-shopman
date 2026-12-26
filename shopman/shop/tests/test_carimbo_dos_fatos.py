"""Todo fato nasce dizendo quem, de que dispositivo e por causa de quê (#5986, D-038, item 3)."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.db import connection
from django.http import HttpResponse
from django.urls import path
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, WorkOrderEvent
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order, OrderEvent
from shopman.payman.service import PaymentService
from shopman.stockman import stock
from shopman.stockman.models import Move, Position

from config.management.commands.seed import Command
from shopman.shop.services import customer_orders

pytestmark = pytest.mark.django_db
CHAVE = "fact_context"
JSON_DO_FATO = ((OrderEvent, "payload"), (Directive, "payload"), (WorkOrderEvent, "payload"), (Move, "metadata"))


def _pedido() -> Order:
    return Order.objects.get_or_create(ref="CARIMBO", defaults={"channel_ref": "pdv", "status": "new", "total_q": 1000})[0]


def _gesto(request):
    """Um gesto que grava os cinco fatos pelos serviços do Core, sem falar em carimbo."""
    _pedido().emit_event("nota", actor="pos:joyce", payload={"a": 1, CHAVE: {"actor_ref": "forjado"}})
    Directive.objects.create(topic="notification.send", payload={"context": {"nome": "do aviso"}})
    loja, _ = Position.objects.get_or_create(ref="loja", defaults={"name": "Loja"})
    stock.receive(quantity=Decimal("5"), sku="PROVA", position=loja, reason="entrada")
    receita, _ = Recipe.objects.get_or_create(ref="r", defaults={"name": "R", "output_sku": "PROVA", "batch_size": 1})
    craft.plan(receita, 10, date=date.today())
    intent = PaymentService.settle("CARIMBO", 1000, "cash")
    PaymentService.refund(intent.ref, amount_q=300, reason="faltou um item")
    return HttpResponse("ok")


def _gesto_da_loja(request):
    return _gesto(request)


_gesto_da_loja.__module__ = "shopman.storefront.api.orders"
urlpatterns = [path("gesto/", _gesto), path("loja/", _gesto_da_loja)]


@pytest.fixture(autouse=True)
def balcao(settings, monkeypatch):
    settings.ROOT_URLCONF = __name__
    monkeypatch.setattr("shopman.backstage.station_trust.station_device_id", lambda request: "disp-7")


def _carimbos(model, campo) -> list[dict]:
    linhas = list(model.objects.order_by("pk").values_list(campo, flat=True))
    assert linhas, model
    return [linha.get(CHAVE) for linha in linhas]


def _do_dinheiro() -> list[dict]:
    nomes = {model.__name__ for model in apps.get_app_config("shop").get_models()}
    assert "PaymentTransactionContext" in nomes, "a transação não tem onde guardar o carimbo"
    linhas = apps.get_model("shop", "PaymentTransactionContext").objects.order_by("transaction__pk")
    return list(linhas.values("transaction__type", "actor_ref", "device_ref", "correlation_id", "causation_ref"))


def test_os_cinco_fatos_do_mesmo_gesto_dizem_quem_e_de_onde(client):
    pessoa = get_user_model().objects.create_user("joyce", password="x")
    client.force_login(pessoa)
    client.get("/gesto/")
    carimbos = [carimbo for model, campo in JSON_DO_FATO for carimbo in _carimbos(model, campo)]
    esperado = {"actor_ref": f"user:{pessoa.pk}", "device_ref": "disp-7", "correlation_id": (carimbos[0] or {}).get("correlation_id")}
    assert esperado["correlation_id"] and all(carimbo == esperado for carimbo in carimbos), carimbos
    dinheiro = _do_dinheiro()
    assert [linha.pop("transaction__type") for linha in dinheiro] == ["capture", "refund"]
    assert all(linha == {**esperado, "causation_ref": ""} for linha in dinheiro), dinheiro


def test_o_carimbo_so_acrescenta_e_cada_gesto_tem_a_sua_correlacao(client):
    client.get("/gesto/")
    client.get("/gesto/")
    primeiro, segundo = _carimbos(OrderEvent, "payload")
    assert primeiro and segundo and primeiro.get("correlation_id") != segundo.get("correlation_id")
    assert OrderEvent.objects.first().payload["a"] == 1
    assert Directive.objects.first().payload["context"] == {"nome": "do aviso"}


def test_o_que_a_fila_faz_aponta_a_causa_mesmo_resolvido_na_tela_do_cliente():
    vencida = Directive.objects.create(
        topic="confirmation.timeout",
        payload={"order_ref": _pedido().ref, "action": "cancel", "expires_at": "2026-01-01T00:00:00+00:00"},
        available_at=timezone.now() - timedelta(minutes=1),
    )
    vencida.payload[CHAVE] = {"actor_ref": "user:7", "device_ref": "disp-7", "correlation_id": "do-gesto"}
    vencida.save(update_fields=["payload"])
    assert customer_orders.resolve_confirmation_timeout_if_due(_pedido())
    efeito = OrderEvent.objects.get(type="status_changed").payload
    assert efeito.get(CHAVE) == {"correlation_id": "do-gesto", "causation_ref": f"directive:{vencida.pk}"}
    # Fora de requisição e de fila ninguém declarou contexto: o fato não inventa autor.
    assert _pedido().emit_event("rotina").payload == {}


def test_todo_handler_registrado_roda_com_a_causa():
    handlers = registry.get_directive_handlers().items()
    sem_causa = [topic for topic, handler in handlers if not hasattr(type(handler).handle, "caused_by_directive")]
    assert not sem_causa, sem_causa


@pytest.mark.parametrize("logado", [True, False])
def test_do_cliente_fica_so_que_foi_um_cliente(client, logado):
    if logado:
        client.force_login(get_user_model().objects.create_user("cliente", password="x"))
    client.get("/loja/")
    assert {(carimbo or {}).get("actor_ref") for carimbo in _carimbos(Move, "metadata")} == {"customer"}


def test_o_carimbo_do_dinheiro_nao_se_reescreve_nem_se_apaga(client):
    client.get("/gesto/")
    assert _do_dinheiro()
    linhas = apps.get_model("shop", "PaymentTransactionContext").objects
    for reescrita in (
        lambda: linhas.update(actor_ref="forjado"),
        lambda: linhas.all().delete(),
        lambda: linhas.first().save(),
        lambda: linhas.first().delete(),
    ):
        with pytest.raises(ValueError, match="imutável"):
            reescrita()
    # Refazer a base de ensaio leva os dois juntos, sem linha órfã.
    Command()._flush()
    assert not linhas.exists()
    connection.check_constraints()
