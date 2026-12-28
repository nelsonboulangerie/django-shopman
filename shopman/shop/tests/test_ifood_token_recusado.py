"""O token que o iFood passou a recusar é renovado também no que a loja envia.

A leitura já renovava no 401. O aceite, o cancelamento e a resposta da negociação não:
o token recusado ficava em cache por até seis horas, cada tentativa levava a mesma recusa,
e o cancelamento terminava em "O iFood recusou", que o iFood nunca disse.
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
import requests
from django.test import override_settings
from shopman.orderman import dispatch
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.models import Channel
from shopman.shop.services import cancellation, ifood_auth, ifood_callbacks, ifood_handshake
from shopman.shop.tests.test_ifood_handshake import order as pedido_em_negociacao  # noqa: F401
from shopman.shop.tests.test_ifood_handshake import queued, record

pytestmark = pytest.mark.django_db

CFG = {"client_id": "c", "client_secret": "s", "merchant_id": "test-store", "token_retry_backoff": 0}
#: Os avisos que afirmam uma decisão do iFood sobre o cancelamento.
RECUSOU = "O iFood recusou o cancelamento"


def _resposta(status: int, corpo: bytes = b"{}") -> requests.Response:
    resposta = requests.Response()
    resposta.status_code = status
    resposta._content = corpo
    resposta.headers["Content-Type"] = "application/json"
    return resposta


class _IFood:
    """O iFood só aceita ``valido``; o token que ele emite é ``emite``."""

    def __init__(self, *, emite: str, valido: str = "novo", ok: int = 202):
        self.emite, self.valido, self.ok = emite, valido, ok
        self.renovacoes = 0
        self.enviados: list[tuple[str, int]] = []

    def __call__(self, url, *, headers, **_kwargs):
        if url.endswith("/oauth/token"):
            self.renovacoes += 1
            return _resposta(200, b'{"accessToken": "%s", "expiresIn": 21600}' % self.emite.encode())
        status = self.ok if headers["Authorization"] == f"Bearer {self.valido}" else 401
        self.enviados.append((url.rsplit("/", 1)[-1], status))
        return _resposta(status)


@pytest.fixture(autouse=True)
def _token_velho_em_cache():
    import time

    ifood_auth.reset_cache()
    ifood_auth._cache.update(token="velho", expires_at=time.monotonic() + 3600)
    with override_settings(SHOPMAN_IFOOD=CFG):
        yield
    ifood_auth.reset_cache()


@pytest.mark.parametrize("acao", ["confirm", "startPreparation", "readyToPickup", "dispatch", "requestCancellation"])
def test_o_envio_renova_o_token_recusado_e_chega(acao):
    ifood = _IFood(emite="novo")
    with patch("requests.post", side_effect=ifood):
        try:
            ifood_callbacks.send_action("pedido", acao)
        except ifood_callbacks.IFoodCallbackError:
            pass  # a prova é o que o iFood recebeu

    assert ifood.enviados == [(acao, 401), (acao, 202)]
    assert ifood.renovacoes == 1


def test_a_resposta_da_negociacao_renova_o_token_recusado_e_chega(pedido_em_negociacao):  # noqa: F811
    payload = queued(pedido_em_negociacao)
    ifood = _IFood(emite="novo", ok=201)
    with patch("requests.post", side_effect=ifood):
        ifood_handshake.deliver_response(payload)

    assert [status for _acao, status in ifood.enviados] == [401, 201]
    assert record(pedido_em_negociacao)["state"] == "sent"


def test_a_credencial_que_segue_recusada_nao_vira_recusa_do_cancelamento():
    from shopman.shop.handlers.ifood_status import IFoodStatusCallbackHandler

    Channel.objects.create(ref="ifood", name="iFood", config={
        "confirmation": {"mode": "manual"}, "payment": {"method": "external", "timing": "external"},
        "stock": {"check_on_commit": False}, "notification": {"backend": "console"},
    })
    pedido = Order.objects.create(
        ref="IFD-401", channel_ref="ifood", external_ref="ifood-401", status="new",
        data={"payment": {"method": "external", "gateway": "ifood"}, "ifood": {"display_id": "4821"}},
    )
    cancellation.cancel(
        pedido, reason="Sem estoque", actor="operator:ana", extra_data={"cancellation_reason_key": "out_of_stock"},
    )
    tarefa = Directive.objects.get(topic="ifood.status_callback", payload__order_ref=pedido.ref)
    ifood = _IFood(emite="tambem-recusado")
    with (
        patch("requests.post", side_effect=ifood),
        patch("shopman.orderman.registry.get_directive_handler", return_value=IFoodStatusCallbackHandler()),
    ):
        for _ in range(10):
            dispatch._process_directive(tarefa)
            tarefa.refresh_from_db()

    assert tarefa.status == "failed"
    avisos = [aviso.message for aviso in OperatorAlert.objects.filter(resolved_at__isnull=True)]
    assert not [texto for texto in avisos if RECUSOU in texto]
    assert [texto for texto in avisos if "não chegou ao iFood" in texto]
    pedido.refresh_from_db()
    assert pedido.status == "new"
