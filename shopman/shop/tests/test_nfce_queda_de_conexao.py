"""Queda de conexão depois do POST de emissão da NFC-e (D2 do balcão, DEV-2026-1244).

A Focus pode ter recebido o POST e autorizado a nota quando a conexão cai antes
da resposta inteira: ``RemoteDisconnected``/``ConnectionResetError`` no
``getresponse``, ``IncompleteRead`` no corpo, ou um corpo que não é JSON (página
de erro de proxy). Nada disso é ``URLError``: caía em
``focus_nfe_unexpected_error``, recusa terminal na 1ª tentativa, e o balcão
ficava sem DANFE até alguém reprocessar. O desfecho é desconhecido, então é
transiente: a próxima tentativa consulta a referência antes de reenviar.
"""

from __future__ import annotations

import io
from http.client import IncompleteRead, RemoteDisconnected
from unittest.mock import patch

import pytest
from django.test import override_settings
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive, Order

from shopman.shop.adapters.fiscal_focusnfe import FocusNFeBackend
from shopman.shop.handlers.fiscal import NFCeEmitHandler
from shopman.shop.models import Channel

pytestmark = pytest.mark.django_db

FOCUS = {"environment": "homologacao", "token": "focus-token", "cnpj_emitente": "12.345.678/0001-99", "timeout": 5}
FISCAL = {
    "ncm": "19059090", "cfop": "5102", "icms_origem": "0", "icms_situacao_tributaria": "102",
    "pis_situacao_tributaria": "99", "cofins_situacao_tributaria": "99",
}
ITEM = {"sku": "PAO", "name": "Pão", "qty": "1", "unit": "un", "unit_price_q": 1000, "total_q": 1000, "fiscal": FISCAL}


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _CutBody:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        raise IncompleteRead(b'{"status": "autoriz', 120)


DROPS = {
    "servidor fechou sem responder": RemoteDisconnected("Remote end closed connection without response"),
    "conexão resetada": ConnectionResetError(54, "Connection reset by peer"),
    "corpo cortado": _CutBody(),
    "corpo que não é JSON": _Response(b"<html>502 Bad Gateway</html>"),
}


@pytest.fixture
def emission(db):
    Channel.objects.create(ref="pdv", name="PDV")
    order = Order.objects.create(
        ref="ORD-QUEDA-1", channel_ref="pdv", status=Order.Status.ACCEPTED, total_q=1000, data={},
    )
    return order, Directive.objects.create(
        topic="fiscal.emit_nfce",
        payload={"order_ref": order.ref, "items": [ITEM], "payment": {"method": "cash", "amount_q": 1000}},
    )


@pytest.mark.parametrize("drop", list(DROPS), ids=list(DROPS))
@override_settings(SHOPMAN_FOCUS_NFE=FOCUS)
def test_queda_depois_do_post_e_transiente_e_nao_recusa_a_nota(emission, drop):
    order, directive = emission
    outcome = DROPS[drop]

    def fake_urlopen(request, timeout):
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    with patch("shopman.shop.adapters.fiscal_focusnfe.urlopen", side_effect=fake_urlopen):
        try:
            NFCeEmitHandler(FocusNFeBackend()).handle(message=directive, ctx={})
            verdict = "concluída"
        except DirectiveTransientError:
            verdict = "transiente"
        except DirectiveTerminalError as exc:
            verdict = f"terminal: {exc}"

    assert verdict == "transiente"

    directive.refresh_from_db()
    assert "emitter_answer" not in (directive.payload or {}), "a queda virou recusa do emissor"
