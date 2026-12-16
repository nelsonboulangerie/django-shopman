"""O pedido do iFood que não entra avisa o operador e volta no próximo poll (DEV-2026-1273).

Até aqui um PLACED que falhava (o GET do pedido, o mapeamento ou o banco) só ia
ao log: o evento ficava sem ACK e a idempotência deixava o próximo poll tentar
de novo, mas ninguém na loja sabia. O heartbeat do poll seguia verde (o iFood
respondia), e o iFood cancela em 8 minutos o pedido que ninguém aceitar.

Agora o operador recebe o aviso com o que fazer (aceitar pelo Portal do
Parceiro ou pelo app do iFood), um por pedido; o evento continua sem ACK e sem
marca de processado; e quando o pedido finalmente entra, o aviso se resolve
sozinho.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.orderman.models import IdempotencyKey, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import ifood_events, webhook_idempotency

pytestmark = pytest.mark.django_db

ALERT_TYPE = "ifood_order_not_ingested"
_FIXTURE = Path(__file__).parent / "fixtures" / "ifood_order_real.json"


def _real_order() -> dict:
    return json.loads(_FIXTURE.read_text())


@pytest.fixture(autouse=True)
def _canal():
    # O prazo de aceite do iFood é config do canal (``nelson.json``: 8 minutos).
    Channel.objects.update_or_create(ref="ifood", defaults={
        "name": "iFood", "is_active": True,
        "config": {"confirmation": {"mode": "manual", "external_sla_minutes": 8}},
    })


def _event(order_id: str, *, created_at: str = "") -> dict:
    return {
        "id": f"evt-plc-{order_id}", "fullCode": "PLACED", "orderId": order_id,
        "createdAt": created_at or timezone.now().isoformat(),
    }


def _poll(event: dict, *, fetch):
    with patch("shopman.shop.services.ifood_orders.fetch_order", **fetch):
        with patch("shopman.shop.services.ifood_events.acknowledge", return_value=True) as ack:
            summary = ifood_events.process_events([event])
    return summary, ack


def _open_alerts():
    return list(OperatorAlert.objects.filter(type=ALERT_TYPE, resolved_at__isnull=True))


def _the_alert():
    alerts = _open_alerts()
    assert len(alerts) == 1, "o pedido que não entrou precisa de UM aviso ao operador"
    return alerts[0]


def _claim_status(event_id: str) -> str:
    key = f"event:{webhook_idempotency.stable_webhook_key(event_id)}"
    return IdempotencyKey.objects.get(scope="webhook:ifood", key=key).status


def test_pedido_que_nao_entrou_avisa_o_operador_com_o_que_fazer():
    event = _event("pedido-que-falha")

    summary, ack = _poll(event, fetch={"side_effect": RuntimeError("500 do iFood")})

    assert summary["failed"] == 1 and summary["ingested"] == 0
    ack.assert_not_called()
    alert = _the_alert()
    assert alert.audience == "orders"
    assert "não entrou" in alert.message
    assert "Portal do Parceiro" in alert.message
    assert "8 minutos" in alert.message
    assert "—" not in alert.message
    # O prazo é o do iFood: 8 minutos depois do pedido, não do aviso.
    placed = datetime.fromisoformat(event["createdAt"])
    assert alert.respond_by == placed + timedelta(minutes=8)


def test_falha_no_banco_depois_de_ler_o_pedido_tambem_avisa_e_nomeia_o_pedido():
    order = _real_order()
    event = _event(order["id"])

    with patch("shopman.shop.services.ifood_ingest.ingest", side_effect=RuntimeError("banco fora")):
        summary, ack = _poll(event, fetch={"return_value": order})

    assert summary["failed"] == 1
    ack.assert_not_called()
    alert = _the_alert()
    assert f"pedido {order['displayId']} do iFood" in alert.message


def test_reentrega_tenta_de_novo_sem_repetir_o_aviso_e_resolve_quando_entra():
    order = _real_order()
    event = _event(order["id"])

    _poll(event, fetch={"side_effect": RuntimeError("403 de borda")})
    # O evento não ficou como processado: a idempotência deixa o próximo poll tentar.
    assert _claim_status(event["id"]) == "failed"

    summary, ack = _poll(event, fetch={"side_effect": RuntimeError("403 de borda")})
    assert summary["failed"] == 1
    ack.assert_not_called()
    assert len(_open_alerts()) == 1  # um aviso por pedido, não um por poll

    summary, ack = _poll(event, fetch={"return_value": order})

    assert summary["ingested"] == 1
    ack.assert_called_once_with([event["id"]])
    assert Order.objects.filter(channel_ref="ifood", external_ref=order["id"]).exists()
    assert _open_alerts() == []
    assert OperatorAlert.objects.filter(type=ALERT_TYPE, resolved_at__isnull=False).count() == 1


def test_reentrega_do_evento_ja_ingerido_fecha_o_aviso_que_ficou_aberto():
    """A resolução falhou quando o pedido entrou: a reentrega do mesmo evento fecha o aviso."""
    order = _real_order()
    event = _event(order["id"])
    _poll(event, fetch={"side_effect": RuntimeError("403 de borda")})
    with patch("shopman.shop.adapters.alert.resolve_matching", side_effect=RuntimeError("banco piscou")):
        _poll(event, fetch={"return_value": order})
    assert len(_open_alerts()) == 1

    summary, ack = _poll(event, fetch={"return_value": order})

    assert summary["deduped"] == 1
    assert _open_alerts() == []


def test_pedidos_de_id_parecido_tem_cada_um_o_seu_aviso():
    """Um id que é prefixo do outro não engole o aviso do outro nem o fecha."""
    longo, curto = _event("pedido-1234"), _event("pedido-123")
    _poll(longo, fetch={"side_effect": RuntimeError("500")})
    _poll(curto, fetch={"side_effect": RuntimeError("500")})
    assert len(_open_alerts()) == 2

    order = _real_order()
    order["id"] = "pedido-123"
    _poll(curto, fetch={"return_value": order})

    abertos = _open_alerts()
    assert len(abertos) == 1 and "pedido-1234" in abertos[0].message


def test_aviso_que_falha_nao_derruba_o_poll():
    """Sem o canal materializado o aviso não sai, mas o lote segue e o evento fica sem ACK."""
    Channel.objects.filter(ref="ifood").delete()
    event = _event("pedido-sem-canal")

    summary, ack = _poll(event, fetch={"side_effect": RuntimeError("500")})

    assert summary["failed"] == 1
    ack.assert_not_called()
    assert _claim_status(event["id"]) == "failed"

