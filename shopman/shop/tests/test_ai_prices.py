"""O preço da IA é o da hora da chamada; o que a tabela não diz conta pelo mais alto (DEV-2026-2041)."""
from datetime import UTC, datetime, timedelta

import pytest
from django.utils import timezone

from shopman.shop.services import ai_pricing

MONDAY = datetime(2027, 1, 4, tzinfo=UTC)
USAGE = {"input_tokens": 1_000_000, "cache_read_input_tokens": 1_000_000, "cache_creation_input_tokens": 1_000_000, "output_tokens": 1_000_000}
HIGH = {"deepseek-flash": 0.30 + 0.006 + 0.30 + 1.20, "deepseek-v4-pro": 1.32 + 0.044 + 1.32 + 3.96}


def _cost(model, *moments):
    assert hasattr(ai_pricing, "rates"), "o preço ainda não olha a hora da chamada"
    return ai_pricing.usage_cost(model, USAGE, *moments)


@pytest.mark.parametrize("model", HIGH)
def test_cada_hora_da_semana_custa_o_que_a_pagina_da_deepseek_diz(model):
    for minutes in (hour * 60 + minute for hour in range(7 * 24) for minute in (0, 30, 59)):  # a borda exata também
        moment = MONDAY + timedelta(minutes=minutes)
        peak = moment.weekday() < 5 and (1 <= moment.hour < 4 or 6 <= moment.hour < 10)  # segunda a sexta, 1h às 4h e 6h às 10h UTC
        assert _cost(model, moment) == pytest.approx(HIGH[model] if peak else HIGH[model] / 2), moment


@pytest.mark.parametrize("model", HIGH)
def test_o_que_a_tabela_nao_diz_conta_pelo_mais_alto(model):
    noon = MONDAY.replace(hour=15)
    assert _cost(model) == pytest.approx(HIGH[model])  # sem hora
    assert _cost(model, noon - timedelta(days=30)) == pytest.approx(HIGH[model])  # antes da versão lida
    assert _cost(model, MONDAY.replace(minute=59), MONDAY.replace(hour=1)) == pytest.approx(HIGH[model])  # atravessa a virada
    assert ai_pricing.model_prices(model) == ai_pricing.LLM_PRICES[model]


def test_quem_nao_cobra_por_horario_segue_igual():
    moment = MONDAY.replace(hour=15)
    assert _cost("claude-opus-5-5", moment) == _cost("claude-opus-5-5") == pytest.approx(4 + 0.4 + 5 + 20) and _cost("inventado", moment) is None


@pytest.mark.django_db
@pytest.mark.parametrize(("hour", "part"), [(15, 0.5), (8, 1.0)], ids=["fora do pico", "no pico"])
def test_o_gasto_do_dia_e_o_do_admin_saem_pelo_preco_da_hora(monkeypatch, hour, part):
    from shopman.shop import ai_governor
    from shopman.shop.models import AiInvocation, AiSpendDay

    monkeypatch.setattr(timezone, "now", lambda: MONDAY.replace(hour=hour))
    usage = {key: value // 10 for key, value in USAGE.items()}
    with ai_governor.metered("concierge", connection_ref="deepseek", model="deepseek-v4-pro", estimate_usd_value=0.5) as box:
        assert {row.reserved_usd_micros for row in AiSpendDay.objects.all()} == {500_000}  # a reserva não olha a hora: é a mais alta
        box["usage"] = usage
    spent = AiInvocation.objects.get().cost_usd_micros
    assert spent == pytest.approx(HIGH["deepseek-v4-pro"] / 10 * part * 1_000_000, abs=2) and {row.spent_usd_micros for row in AiSpendDay.objects.all()} == {spent}
