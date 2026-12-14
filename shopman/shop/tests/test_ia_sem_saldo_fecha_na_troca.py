"""O aviso de IA sem saldo fecha quando o dono troca a conexão (#5155).

O aviso ``ai_no_balance`` oferece duas saídas: recarregar o saldo, ou trocar a conexão em
Loja → Inteligência artificial. Só a primeira fechava o aviso: quem trocava a conexão das
funções (ou desativava, ou apagava a que ficou sem saldo) seguia com o aviso aberto para
sempre, porque a conexão antiga não recebia mais chamada nenhuma.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx
import pytest

from shopman.backstage.models import OperatorAlert
from shopman.shop import ai
from shopman.shop.models import AIConnection, Shop, ShopIntegrations
from shopman.shop.tests.ai_support import configure_ai

pytestmark = pytest.mark.django_db

DEEPSEEK = "https://api.deepseek.com/anthropic"


def _no_balance() -> anthropic.PaymentRequiredError:
    request = httpx.Request("POST", f"{DEEPSEEK}/v1/messages")
    body = {"type": "error", "error": {"type": "billing_error", "message": "Insufficient Balance"}}
    return anthropic.PaymentRequiredError(
        f"Error code: 402 - {body}", response=httpx.Response(402, request=request), body=body
    )


class RefusingMessages:
    def create(self, **request):
        raise _no_balance()


def _route(**routes: str) -> None:
    """A loja aponta cada função (ou ``default``) para uma conexão, como a página do Admin grava."""
    shop = Shop.load()
    shop.ai_routes = {key: {"connection": ref} for key, ref in routes.items()}
    shop.save()


def _open_alerts():
    return OperatorAlert.objects.filter(type="ai_no_balance", resolved_at__isnull=True)


@pytest.fixture
def sem_saldo():
    """Duas conexões ativas; todas as funções na ``deepseek``, que recusa por falta de saldo."""
    Shop.load() or Shop.objects.create(name="Loja")
    configure_ai(ref="deepseek", model="deepseek-flash", base_url=DEEPSEEK)
    reserve = AIConnection.objects.create(ref="reserva", name="Reserva", protocol="anthropic", model="claude-opus-5")
    reserve.set_api_key("test-key")
    reserve.save()
    _route(default="deepseek")
    with mock.patch("anthropic.Anthropic", return_value=SimpleNamespace(messages=RefusingMessages())):
        client, model = ai.anthropic_client("copy")
        with pytest.raises(anthropic.PaymentRequiredError):
            client.messages.create(model=model, max_tokens=50, messages=[{"role": "user", "content": "oi"}])
    assert _open_alerts().count() == 1
    return AIConnection.objects.get(ref="deepseek")


def test_o_aviso_fecha_quando_o_dono_troca_a_conexao_das_funcoes(sem_saldo):
    _route(default="reserva")

    assert _open_alerts().count() == 0, "a saída que o próprio aviso oferece tem de fechá-lo"
    closed = OperatorAlert.objects.get(type="ai_no_balance")
    assert closed.resolved_at is not None and closed.resolved_by, "o fechamento fica com quem e quando"


def test_o_aviso_fecha_na_troca_pela_pagina_da_loja(sem_saldo):
    """Loja → Inteligência artificial grava pelo proxy ``ShopIntegrations``, e o sinal sai com ele."""
    integrations = ShopIntegrations.objects.get(pk=Shop.load().pk)
    integrations.ai_routes = {"default": {"connection": "reserva"}}
    integrations.save()

    assert _open_alerts().count() == 0


def test_o_aviso_fecha_quando_a_conexao_e_desativada(sem_saldo):
    sem_saldo.is_active = False
    sem_saldo.save()

    assert _open_alerts().count() == 0


def test_o_aviso_fecha_quando_a_conexao_e_apagada(sem_saldo):
    sem_saldo.delete()

    assert _open_alerts().count() == 0


def test_o_aviso_segue_aberto_enquanto_alguma_funcao_usa_a_conexao(sem_saldo):
    shop = Shop.load()
    shop.ai_routes = {"default": {"connection": "deepseek"}, "copy": {"connection": "reserva"}}
    shop.save()

    assert _open_alerts().count() == 1, "as outras funções seguem na conexão sem saldo"
