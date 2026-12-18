"""A venda em dinheiro fecha mesmo quando o ref sorteado é o de um pedido apagado pelo reset (#5500).

O ref do pedido é sorteado no dia (1 letra + 2 dígitos) e só é único contra ``Order``.
Na pilha da J6 o ``seed --flush`` apagou os pedidos da rodada anterior e deixou os
recibos de ``IdempotencyKey``; o pedido novo nasceu com o ref de um apagado
(``PDV-261217-Z38``), herdou o contexto da venda dele, com o turno que não existe mais,
e a venda em dinheiro voltou 409 ``sale_settlement_context_missing`` sem uma linha no log.
"""

import logging
from contextlib import contextmanager
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman.models import Entry

from shopman.shop.services.pos_intent import PosCommittedSaleError
from shopman.shop.tests.test_pos_cash_ledger import _Counter

pytestmark = pytest.mark.django_db(transaction=True)

REF = "PDV-261217-Z38"


def _close_or_code(counter, client_request_id: str) -> str:
    try:
        counter.close(client_request_id=client_request_id)
    except PosCommittedSaleError as exc:
        return exc.code
    return "fechou"


def _reseed() -> None:
    from config.management.commands.seed import Command

    command = Command()
    command.stdout = StringIO()
    command._flush()
    get_user_model().objects.filter(username="marina").delete()


@pytest.fixture
def same_ref():
    with patch("shopman.orderman.services.commit.generate_order_ref", return_value=REF):
        yield


def test_venda_em_dinheiro_com_o_ref_de_um_pedido_apagado_fecha_no_turno_novo(settings, same_ref):
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"cash": None}
    _Counter().close(client_request_id="rodada-anterior")
    _reseed()

    counter = _Counter()
    outcome = _close_or_code(counter, "rodada-nova")

    assert outcome == "fechou", f"a venda nova com o ref {REF} herdou o recibo apagado: {outcome}"
    lines = counter.sale_lines()
    assert [line.order_ref for line in lines] == [REF]
    assert Entry.objects.filter(kind=Entry.Kind.SALE).count() == 1


def test_recusa_da_venda_ja_criada_diz_pedido_e_codigo_no_log(settings, same_ref):
    from shopman.orderman.models import IdempotencyKey

    from shopman.shop.services.pos_sale_recovery import SCOPE

    settings.SHOPMAN_PAYMENT_ADAPTERS = {"cash": None}
    counter = _Counter()
    with patch("shopman.shop.services.pos._record_sale", side_effect=RuntimeError("livro fora")):
        assert _close_or_code(counter, "sem-livro") == "sale_settlement_failed"
    IdempotencyKey.objects.filter(scope=SCOPE, key=REF).delete()

    with _pos_log() as said:
        code = _close_or_code(counter, "sem-livro")

    assert code == "sale_settlement_context_missing"
    assert f"pos_sale_settlement_refused order={REF} code=sale_settlement_context_missing" in said


def test_falha_depois_do_commit_antes_da_retomada_tambem_vai_ao_log(settings, same_ref):
    settings.SHOPMAN_PAYMENT_ADAPTERS = {"cash": None}
    counter = _Counter()
    with _pos_log() as said, patch(
        "shopman.shop.services.pos._mark_tab_committed", side_effect=RuntimeError("carimbo fora"),
    ):
        code = _close_or_code(counter, "sem-carimbo")

    assert code == "sale_settlement_failed"
    assert said.count(f"pos_sale_settlement_refused order={REF} code=sale_settlement_failed") == 1


@contextmanager
def _pos_log():
    """As mensagens do logger do PDV, que não propaga à raiz (``LOGGING`` do projeto)."""
    said: list[str] = []
    handler = logging.Handler(level=logging.WARNING)
    handler.emit = lambda record: said.append(record.getMessage())
    pos_logger = logging.getLogger("shopman.shop.services.pos")
    pos_logger.addHandler(handler)
    try:
        yield said
    finally:
        pos_logger.removeHandler(handler)
