"""Todo fato nasce dizendo quem, de que dispositivo e por causa de quê (#5986, D-038, item 3)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.apps import apps
from django.contrib.auth import get_user_model
from django.http import HttpResponse
from django.urls import path
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, WorkOrderEvent
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order, OrderEvent
from shopman.payman.service import PaymentService
from shopman.stockman import stock
from shopman.stockman.models import Move, Position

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


urlpatterns = [path("gesto/", _gesto)]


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


def test_o_efeito_da_fila_aponta_a_causa_e_herda_a_correlacao(client, monkeypatch):
    client.get("/gesto/")
    tarefa = Directive.objects.get(topic="notification.send")
    handler = registry.get_directive_handler("notification.send")
    monkeypatch.setattr(type(handler), "handle", lambda self, *, message, ctx: _pedido().emit_event("efeito"))
    handler.handle(message=tarefa, ctx={})
    nasceu = tarefa.payload.get(CHAVE) or {}
    efeito = OrderEvent.objects.get(type="efeito").payload
    assert efeito == {CHAVE: {"correlation_id": nasceu.get("correlation_id"), "causation_ref": f"directive:{tarefa.pk}"}}
    # Fora de requisição e de fila ninguém declarou contexto: o fato não inventa autor.
    assert _pedido().emit_event("rotina").payload == {}


def test_todo_handler_registrado_roda_com_a_causa():
    sem_causa = [topic for topic, handler in registry.get_directive_handlers().items() if "handle" not in vars(handler)]
    assert not sem_causa, sem_causa


def test_do_cliente_fica_so_que_foi_um_cliente(client, monkeypatch):
    monkeypatch.setattr(
        "shopman.doorman.middleware.AuthCustomerMiddleware._resolve_customer", lambda self, request: SimpleNamespace(uuid="c-1")
    )
    client.force_login(get_user_model().objects.create_user("cliente", password="x"))
    client.get("/gesto/")
    assert {(carimbo or {}).get("actor_ref") for carimbo in _carimbos(Move, "metadata")} == {"customer"}
