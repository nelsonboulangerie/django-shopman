"""Reprocessar a NFC-e pelas Últimas vendas do PDV: o que a lista manda basta para o servidor aceitar (DEV-2026-1730)."""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission
from django.urls import reverse
from shopman.orderman.models import Directive, Order

from shopman.shop.directives import FISCAL_EMIT_NFCE
from shopman.shop.models import Channel, Shop

pytestmark = pytest.mark.django_db


@pytest.fixture
def caixa(client, django_user_model):
    Shop.objects.create(name="Padaria")
    Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={})
    user = django_user_model.objects.create_user("caixa", password="x", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(codename="operate_pos", content_type__app_label="cashman"),
        Permission.objects.get(codename="manage_orders", content_type__app_label="shop"),
    )
    client.force_login(user)
    return user


def _venda(ref: str, *, falhou: bool) -> Directive | None:
    order = Order.objects.create(ref=ref, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=600,
                                 data={"fiscal": {"issue_document": True}, "payment": {"method": "cash"}})
    return Directive.objects.create(topic=FISCAL_EMIT_NFCE, status="failed", payload={"order_ref": order.ref},
                                    last_error="Rejeição") if falhou else None


def _na_lista(client, ref: str) -> dict:
    vendas = client.get(reverse("api-backstage-pos-recent-sales")).json()["sales"]
    return next(venda for venda in vendas if venda["order_ref"] == ref)


def _reprocessar(client, ref: str, corpo: dict):
    return client.post(reverse("api-backstage-order-requeue-fiscal", args=[ref]), corpo, content_type="application/json")


def test_o_que_a_lista_manda_reprocessa_a_nota_uma_vez(client, caixa):
    directive = _venda("PDV-NOTA", falhou=True)
    pedido = _na_lista(client, "PDV-NOTA").get("fiscal_requeue") or {}

    primeira = _reprocessar(client, "PDV-NOTA", {**pedido, "idempotency_key": "toque"})
    repetida = _reprocessar(client, "PDV-NOTA", {**pedido, "idempotency_key": "toque"})

    assert (primeira.status_code, repetida.status_code) == (200, 200), primeira.content
    directive.refresh_from_db()
    assert directive.status == "queued"
    assert Order.objects.get(ref="PDV-NOTA").events.filter(type="fiscal_requeued").count() == 1


def test_a_nota_que_mudou_depois_da_lista_nao_e_reprocessada(client, caixa):
    directive = _venda("PDV-MUDOU", falhou=True)
    pedido = _na_lista(client, "PDV-MUDOU").get("fiscal_requeue") or {}
    assert pedido.get("base_revision"), "a lista não diz que nota ela leu"
    Order.objects.filter(ref="PDV-MUDOU").update(status=Order.Status.CANCELLED)

    assert _reprocessar(client, "PDV-MUDOU", {**pedido, "idempotency_key": "toque"}).status_code == 409
    directive.refresh_from_db()
    assert directive.status == "failed"


def test_a_venda_sem_falha_nao_traz_o_reprocessar(client, caixa):
    _venda("PDV-BOA", falhou=False)
    venda = _na_lista(client, "PDV-BOA")
    assert (venda["can_requeue_fiscal"], venda.get("fiscal_requeue")) == (False, None)
