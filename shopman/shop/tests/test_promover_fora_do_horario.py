"""Aceite DEV-2026-1690: a promoção não troca a versão com a loja aberta, salvo urgência escrita."""

from __future__ import annotations

import json
from datetime import datetime

import pytest
from django.utils import timezone

from shopman.shop.models import Channel, Shop
from shopman.shop.tests.test_release_promotion import PR, _workflow

API = "https://api.x"
WEEK = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _check(**kwargs) -> str:
    assert hasattr(PR, "check_hours"), "a promoção não pergunta se a loja está aberta"
    return PR.check_hours(API, **kwargs)


def _refusal(**kwargs) -> str:
    assert hasattr(PR, "check_hours"), "a promoção não pergunta se a loja está aberta"
    with pytest.raises(PR.Recusa) as refused:
        PR.check_hours(API, **kwargs)
    return str(refused.value)


@pytest.fixture
def house(db, client, monkeypatch):
    """A API de verdade respondendo, com a casa aberta das 9h às 17h, na hora pedida."""
    Shop.objects.create(
        name="Casa", timezone="America/Sao_Paulo", opening_hours={d: {"open": "09:00", "close": "17:00"} for d in WEEK}
    )
    Channel.objects.create(ref="web", name="Loja")

    def at(hour: int):
        now = datetime(2026, 12, 29, hour, 30, tzinfo=timezone.get_fixed_timezone(-180))
        monkeypatch.setattr(timezone, "now", lambda: now)

        def get(url):
            response = client.get(url.removeprefix(API))
            return response.status_code, response.content

        return get

    return at


def test_loja_aberta_recusa_e_loja_fechada_passa(house):
    refusal = _refusal(get=house(11))
    assert "a loja está aberta agora" in refusal and "urgency_reason" in refusal
    assert "loja fechada" in _check(get=house(20))


def test_feriado_cadastrado_na_casa_conta_como_fechada(house):
    shop = Shop.objects.get()
    shop.defaults = {**(shop.defaults or {}), "closed_dates": [{"date": "2026-12-29", "label": "Recesso"}]}
    shop.save()
    assert "loja fechada" in _check(get=house(11))


def test_urgencia_com_motivo_escrito_passa_e_fica_registrada(house):
    said = _check(urgency_reason="o caixa não abre desde as 11h", get=house(11))
    assert "o caixa não abre desde as 11h" in said and "aberta agora" in said
    assert "aberta agora" in _refusal(urgency_reason="   ", get=house(11))
    assert "loja fechada" in _check(urgency_reason="sem necessidade", get=house(20))


@pytest.mark.parametrize(
    "status, body, why",
    [
        (503, b"", "respondeu HTTP 503"),
        (200, b"<html>", "sem o estado da loja"),
        (200, b"[]", "sem o estado da loja"),
        (200, b'{"shell": {}}', "sem o estado da loja"),
        (200, b'{"shell": {"shop_status": {"is_open": null}}}', "sem o estado da loja"),
    ],
)
def test_sem_resposta_do_calendario_recusa_e_diz_por_que(status, body, why):
    refusal = _refusal(get=lambda url: (status, body))
    assert "não deu para saber se a loja está aberta" in refusal and why in refusal
    assert "Error" not in refusal and "urgency_reason" in refusal, "o motivo sai em português, com a saída"


def test_calendario_fora_do_ar_recusa_mas_nao_prende_a_urgencia():
    def down(url):
        raise TimeoutError("demorou demais")

    assert "não respondeu" in _refusal(get=down)
    assert "servidor caído na abertura" in _check(urgency_reason="servidor caído na abertura", get=down)


@pytest.mark.parametrize("address", ["", "api.x", "https://[api"])
def test_endereco_mal_configurado_recusa_e_aponta_a_variavel(address):
    assert hasattr(PR, "check_hours"), "a promoção não pergunta se a loja está aberta"
    with pytest.raises(PR.Recusa, match="PRODUCTION_API_URL"):
        PR.check_hours(address)


def test_o_workflow_confere_depois_da_aprovacao_e_antes_de_escrever():
    workflow = _workflow("promote-release.yml")
    steps = workflow["jobs"]["promote"]["steps"]
    checks = [i for i, step in enumerate(steps) if "check-hours" in (step.get("run") or "")]
    assert checks, "o workflow não confere o horário"
    retag = next(i for i, step in enumerate(steps) if "promote_release.py retag" in (step.get("run") or ""))
    step = steps[checks[0]]
    assert checks[0] < retag and step["if"] == "inputs.mode == 'promote'" and "continue-on-error" not in step
    assert "pipefail" in step["run"], "sem pipefail, o tee engole a recusa"
    # Texto livre do formulário entra por variável, nunca colado no comando.
    assert all("inputs.urgency_reason" not in (s.get("run") or "") for s in steps)
    register = next(s for s in steps if s.get("id") == "ghdeploy")
    assert "urgency_reason: $urgency" in register["run"], "o motivo não fica no GitHub Deployment"
    assert json.dumps(workflow["on"]["workflow_dispatch"]["inputs"]["urgency_reason"]["required"]) == "false"
