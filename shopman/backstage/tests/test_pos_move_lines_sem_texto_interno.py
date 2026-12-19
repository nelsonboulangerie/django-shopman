"""Mover itens entre comandas: a falha chega ao operador na frase da casa, nunca na de máquina.

O ``move_pos_tab_lines`` pegava qualquer exceção do mover e punha ``str(exc)`` no
``detail`` da resposta, que o PDV mostra no toast: a recusa do Orderman ("line_id
não encontrado na origem: ...") ou a frase crua de uma falha do sistema.

A comanda que mudou em outro dispositivo já é recusada antes, pela revisão. O que
sobra é falha: vai ao log com o detalhe, e a tela lê a frase genérica que já existia.
"""

from __future__ import annotations

from unittest import mock

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from shopman.cashman import services as cash
from shopman.cashman.models import Terminal
from shopman.offerman.models import Listing, ListingItem, Product
from shopman.orderman.models import Session

from shopman.backstage.models import POSTab
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop
from shopman.shop.services import pos as pos_service
from shopman.shop.services.pos_intent import pos_session_revision

pytestmark = pytest.mark.django_db

MOVE_URL = "/api/v1/backstage/pos/tabs/move-lines/"

# O que só o Orderman ou o Python escrevem: nome de campo, "Sessão", a frase crua.
TEXTO_DE_MAQUINA = ("line_id", "Sessão", "origem:", "kernel boom")


@pytest.fixture
def balcao(client):
    Shop.objects.create(name="Nelson", brand_name="Nelson")
    Channel.objects.create(
        ref="pdv", name="PDV", is_active=True,
        config={"payment": {"method": "cash", "timing": "external"}, "stock": {"check_on_commit": False}},
    )
    POSTab.objects.create(ref="00000077", label="77")
    POSTab.objects.create(ref="00000078", label="78")
    listing = Listing.objects.create(ref="pdv", name="PDV", is_active=True)
    product = Product.objects.create(sku="PAO", name="Pão", base_price_q=1500, is_published=True, is_sellable=True)
    ListingItem.objects.create(listing=listing, product=product, price_q=1500)
    op = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    op.user_permissions.add(Permission.objects.get(codename="operate_pos"))
    client.force_login(op)
    terminal = Terminal.default()
    bind_station(client, terminal.ref)
    cash.open_shift(operator=op, terminal=terminal, float_q=0)
    return client


def _tab(tab_ref: str) -> Session:
    session = pos_service.open_pos_tab(channel_ref="pdv", tab_ref=tab_ref, actor="t", operator_username="marina")
    pos_service.save_pos_tab(
        channel_ref="pdv", actor="t", operator_username="marina",
        payload={
            "items": [{"line_id": "L1", "sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1500}],
            "payment_method": "cash",
            "tab_ref": tab_ref,
            "tab_session_key": session.session_key,
        },
    )
    return Session.objects.get(pk=session.pk)


def _mover(balcao, origem: Session, destino: Session, line_ids: list[str]):
    return balcao.post(
        MOVE_URL,
        {
            "from_session_key": origem.session_key,
            "expected_revision": pos_session_revision(origem),
            "to_session_key": destino.session_key,
            "target_revision": pos_session_revision(destino),
            "line_ids": line_ids,
        },
        content_type="application/json",
    )


def _sem_texto_de_maquina(detail: str) -> None:
    for trecho in TEXTO_DE_MAQUINA:
        assert trecho not in detail, f"texto interno na tela do operador: {detail!r}"


GENERICA = "Falha ao mover itens entre comandas."


def _logou_com_detalhe(warning, motivo: str) -> None:
    """O log guarda o porquê (o código ou a classe) e o traceback com a frase crua."""
    assert warning.call_args.kwargs.get("exc_info") is True
    assert motivo in warning.call_args.args


def test_recusa_do_orderman_nao_chega_a_tela(balcao):
    """O Orderman recusa o item que não está na origem; a frase dele fica no log."""
    origem, destino = _tab("77"), _tab("78")

    with mock.patch.object(pos_service.logger, "warning") as warning:
        response = _mover(balcao, origem, destino, ["nao-esta-aqui"])

    assert response.status_code == 422
    body = response.json()
    _sem_texto_de_maquina(body["detail"])
    assert body["detail"] == GENERICA
    assert body["error"]["code"] == "move_failed"
    assert body["error"]["field"] == "line_ids"
    # O1: além do fato, o próximo passo.
    assert body["error"]["recovery"] == "Os itens seguem na comanda de origem. Atualize as comandas e tente de novo."
    _logou_com_detalhe(warning, "unknown_line_id")
    origem.refresh_from_db()
    destino.refresh_from_db()
    assert len(origem.items) == 1 and len(destino.items) == 1


def test_falha_do_sistema_vai_ao_log_e_a_tela_le_a_frase_generica(balcao):
    origem, destino = _tab("77"), _tab("78")
    line_id = origem.items[0]["line_id"]

    with (
        mock.patch.object(pos_service.session_service, "move_session_lines", side_effect=RuntimeError("kernel boom")),
        mock.patch.object(pos_service.logger, "warning") as warning,
    ):
        response = _mover(balcao, origem, destino, [line_id])

    assert response.status_code == 422
    detail = response.json()["detail"]
    _sem_texto_de_maquina(detail)
    assert detail == GENERICA
    _logou_com_detalhe(warning, "RuntimeError")
