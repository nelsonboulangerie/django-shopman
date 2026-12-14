"""O provedor de IA sem saldo (HTTP 402) vira aviso ao dono, e a frase ao operador diz a causa (#5128).

No ar, a conexão DeepSeek recusou 89 chamadas em 7 dias com ``PaymentRequiredError``
("Insufficient Balance"). Cada função caía sem IA, calada: o fato ficava só no
``AiInvocation`` e no Sentry, e o operador lia "tente novamente mais tarde".
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest import mock

import anthropic
import httpx
import pytest

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import recipe_capture
from shopman.shop import ai
from shopman.shop.models import AiInvocation, AiOutcome, Shop
from shopman.shop.services import copy_assist
from shopman.shop.tests.ai_support import configure_ai

pytestmark = pytest.mark.django_db

DEEPSEEK = "https://api.deepseek.com/anthropic"


def _no_balance() -> anthropic.PaymentRequiredError:
    request = httpx.Request("POST", f"{DEEPSEEK}/v1/messages")
    body = {"type": "error", "error": {"type": "billing_error", "message": "Insufficient Balance"}}
    return anthropic.PaymentRequiredError(
        f"Error code: 402 - {body}", response=httpx.Response(402, request=request), body=body
    )


def _server_error() -> anthropic.InternalServerError:
    request = httpx.Request("POST", f"{DEEPSEEK}/v1/messages")
    return anthropic.InternalServerError("Error code: 500", response=httpx.Response(500, request=request), body=None)


class FakeMessages:
    def __init__(self):
        self.error: Exception | None = None

    def create(self, **request):
        if self.error:
            raise self.error
        usage = SimpleNamespace(input_tokens=10, output_tokens=5)
        return SimpleNamespace(usage=usage, content=[SimpleNamespace(type="text", text="ok")], stop_reason="end_turn")


@pytest.fixture
def deepseek():
    Shop.load() or Shop.objects.create(name="Loja")
    configure_ai(ref="deepseek", model="deepseek-flash", base_url=DEEPSEEK)
    messages = FakeMessages()
    with mock.patch("anthropic.Anthropic", return_value=SimpleNamespace(messages=messages)):
        yield messages


def _call(purpose: str = "copy"):
    client, model = ai.anthropic_client(purpose)
    return client.messages.create(model=model, max_tokens=50, messages=[{"role": "user", "content": "oi"}])


def _open_alerts():
    return OperatorAlert.objects.filter(type="ai_no_balance", resolved_at__isnull=True)


def test_recusa_por_falta_de_saldo_abre_um_aviso_ao_dono(deepseek):
    deepseek.error = _no_balance()

    for _ in range(3):
        with pytest.raises(anthropic.PaymentRequiredError):
            _call()

    row = AiInvocation.objects.filter(outcome=AiOutcome.ERROR).first()
    assert row is not None and row.error_type == "PaymentRequiredError"
    alerts = list(_open_alerts())
    assert len(alerts) == 1, "um aviso por conexão, e não um por recusa"
    alert = alerts[0]
    assert alert.severity == "error"
    assert alert.audience == "finance", "saldo é decisão do dono, como o teto de gasto"
    assert "'deepseek'" in alert.message and "sem saldo" in alert.message
    assert ai.PURPOSES["copy"] in alert.message, "o aviso diz qual função foi recusada"
    assert "Recarregue o saldo" in alert.message and "Inteligência artificial" in alert.message
    assert "—" not in alert.message


def test_o_aviso_fecha_quando_a_conexao_volta_a_responder(deepseek):
    deepseek.error = _no_balance()
    with pytest.raises(anthropic.PaymentRequiredError):
        _call()
    assert _open_alerts().count() == 1

    deepseek.error = None
    _call()

    assert _open_alerts().count() == 0
    assert OperatorAlert.objects.filter(type="ai_no_balance", resolved_at__isnull=False).count() == 1


def test_outra_falha_do_provedor_nao_vira_aviso_de_saldo(deepseek):
    deepseek.error = _server_error()

    with pytest.raises(anthropic.InternalServerError):
        _call()

    assert not OperatorAlert.objects.filter(type="ai_no_balance").exists()


def test_operador_le_que_falta_saldo_e_nao_tente_mais_tarde(deepseek):
    deepseek.error = _no_balance()

    with pytest.raises(copy_assist.CopyAssistError) as caught:
        copy_assist.suggest("Descreva o croissant", voice="Voz da casa")

    assert "sem saldo" in str(caught.value)
    assert "Tente novamente" not in str(caught.value)


def test_leitura_de_receita_diz_que_falta_saldo_e_nao_o_codigo(deepseek):
    deepseek.error = _no_balance()

    with pytest.raises(recipe_capture.RecipeCaptureError) as caught:
        recipe_capture.read_recipe(text="Farinha 1 kg, manteiga 500 g")

    assert "sem saldo" in str(caught.value)
    assert "402" not in str(caught.value)
