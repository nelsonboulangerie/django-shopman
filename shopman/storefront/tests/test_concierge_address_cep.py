"""Só o CEP na conversa: a Concierge usa a consulta da casa, a mesma da loja, e pergunta o número (DEV-2026-1805).

O Google, com um CEP sozinho, costuma devolver só a cidade ou o bairro. Aqui ele sabe apenas onde cada texto fica,
e a rua só pode ter vindo da consulta de CEP.
"""

from __future__ import annotations

import json
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from django.core.cache import cache
from shopman.orderman.models import Session

from shopman.storefront.concierge import address, tools
from shopman.storefront.concierge.effect_site import ConciergeEffectSite, address_of
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 (fixtures)
    SKU,
    _tomorrow,
    conversation,
    ctx,
    customer,
    surface,
)

pytestmark = pytest.mark.django_db

RUA_PARA = {"cep": "86010-450", "logradouro": "Rua Pará", "bairro": "Centro", "localidade": "Londrina", "uf": "PR"}
IBIPORA = {"cep": "86200-000", "logradouro": "", "bairro": "", "localidade": "Ibiporã", "uf": "PR"}
NAO_EXISTE = {"erro": "true"}
CTX = SimpleNamespace(tenant="t", environment="test", subject="conversation:1")


class _Reply:
    def __init__(self, body):
        self.body = json.dumps(body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *_):
        return self.body


@pytest.fixture(autouse=True)
def google(monkeypatch):
    """O Google do teste: localiza qualquer texto, só sabe a cidade, e anota o que lhe perguntaram."""
    from shopman.shop.services.geocoding import ReverseGeocodeResult

    cache.clear()
    asked: list[str] = []

    def locate(text, **parts):
        asked.append(text)
        values = dict.fromkeys(ReverseGeocodeResult.__dataclass_fields__, "")
        return ReverseGeocodeResult(**{**values, "city": "Londrina", "state_code": "PR", "latitude": -23.31,
                                       "longitude": -51.16, **parts})

    def structured(text):
        known = {"route": "Rua das Rosas", "street_number": "50", "neighborhood": "Vila Nova", "city": "Ibiporã"}
        return locate(text, **(known if "Rosas" in text else {}))

    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode_structured", structured)
    monkeypatch.setattr("shopman.shop.services.geocoding.forward_geocode",
                        lambda text: (locate(text).latitude, locate(text).longitude))
    return asked


def _viacep(reply):
    effect = {"side_effect": reply} if isinstance(reply, Exception) else {"return_value": _Reply(reply)}
    return patch("urllib.request.urlopen", **effect)


def _compose(text="", current=None, pin=None, **parts):
    return address.compose(current=current, pin=pin, text=text, parts=parts)


@pytest.fixture
def cart(ctx):  # noqa: F811
    """A sacola do turno, com a entrega já combinada e sem endereço."""
    tools.set_item(ctx, SKU, 1)
    session = Session.objects.get(session_key=ctx.conversation.session_key)
    session.data = {**session.data, "fulfillment_type": "delivery", "delivery_date": _tomorrow()}
    session.save(update_fields=["data"])
    return ctx


def _saved(ctx):  # noqa: F811
    return Session.objects.get(session_key=ctx.conversation.session_key).data


def _say(ctx, text):  # noqa: F811
    """A fala do cliente pelo caminho do motor, até a sacola."""
    done = ConciergeEffectSite(ctx).apply(CTX, SimpleNamespace(
        action="set_delivery_address", targets=(ctx.conversation.session_key,),
        parameters={"source": f"text:{text}"}))
    return done, _saved(ctx).get("delivery_address_structured") or {}


def test_so_o_cep_preenche_a_rua_e_a_conversa_pergunta_o_numero(cart):
    with _viacep(RUA_PARA):
        done, saved = _say(cart, "meu CEP é 86010-450")
    assert done.applied
    assert {k: saved.get(k) for k in ("route", "neighborhood", "city", "state_code", "postal_code")} == {
        "route": "Rua Pará", "neighborhood": "Centro", "city": "Londrina", "state_code": "PR",
        "postal_code": "86010-450"}
    assert address.missing_words(saved) == ["o número (ou S/N)"]
    done, saved = _say(cart, "140")
    assert done.applied and address.missing_words(saved) == []
    assert saved["formatted_address"] == "Rua Pará, 140 - Centro, Londrina - PR, CEP 86010-450"


@pytest.mark.parametrize(("text", "number"), [
    ("86010-450, número 140", "140"), ("CEP 86010450 nº 140", "140"), ("86.010-450, 140B", "140B"),
    ("o cep é 86010-450, sem número", "S/N"), ("86010-450 e o número é 140", "140"), ("CEP: 86010-450, 140", "140"),
    ("86010-450, número 140-A", "140-A"), ("86010-450, 140 E", "140 E"), ("86010-450, 140 a", "140 A"),
    ("86010-450, sem nº", "S/N"),
])
def test_o_cep_com_o_numero_fecha_o_endereco_numa_fala(text, number, google):
    with _viacep(RUA_PARA):
        found = _compose(address_of(text))
    assert (found.get("route"), found.get("street_number")) == ("Rua Pará", number)
    assert address.missing_words(found) == []
    assert "Rua Pará" in google[-1]  # a taxa sai da rua achada, não do meio da cidade


@pytest.mark.parametrize("text", ["O CEP daqui é 86010-450", "é no 86010-450, por favor", "é 86.010-450", "86010450"])
def test_o_cep_sozinho_e_reconhecido_como_se_fala(text):
    with _viacep(RUA_PARA):
        found = _compose(address_of(text))
    assert found.get("route") == "Rua Pará" and "street_number" not in found


def test_o_cep_dito_como_parte_tambem_e_consultado():
    with _viacep(RUA_PARA):
        found = _compose(current={"city": "Londrina", "latitude": -1.0, "longitude": -2.0}, postal_code="86010450")
    assert found.get("route") == "Rua Pará"
    assert (found["latitude"], found["longitude"]) == (-23.31, -51.16)


def test_cep_geral_de_cidade_pede_a_rua_e_a_rua_dita_depois_e_procurada_nessa_cidade(google):
    with _viacep(IBIPORA):
        town = _compose("86200-000")
    assert (town.get("city"), town.get("postal_code"), town.get("route")) == ("Ibiporã", "86200-000", None)
    assert address.question(town, from_pin=False).count("a rua") == 1
    street = _compose("Rua das Rosas, 50", current=town)
    assert google[-1] == "Rua das Rosas, 50, Ibiporã - PR, CEP 86200-000"
    assert (street["route"], street["postal_code"]) == ("Rua das Rosas", "86200-000")
    assert address.missing_words(street) == []


def test_cep_que_nao_existe_e_dito_e_nada_fica_gravado(cart):
    with _viacep(NAO_EXISTE):
        refused = tools.set_fulfillment(cart, "delivery", _tomorrow(), "", "99999-999")
    assert refused.get("error") == "address_not_located"
    assert refused["message"].startswith("Não achei esse CEP. Confira os números")
    assert not _saved(cart).get("delivery_address")


def test_consulta_fora_do_ar_nao_diz_que_o_cep_nao_existe(google):
    with _viacep(urllib.error.URLError("fora do ar")) as asked:
        found = _compose("86010-450")
    assert asked.called
    assert (found["city"], found["postal_code"]) == ("Londrina", "86010-450")
    assert "a rua" in address.question(found, from_pin=False)


@pytest.mark.parametrize(("text", "number", "complement"), [
    ("86010-450, número 140, apto 12", "140", "apto 12"), ("86010-450 140 apto 12, bloco B", "140", "apto 12, bloco B"),
    ("86010-450, 140 e casa 2", "140", "casa 2"), ("86010-450, 140, sem complemento", "140", ""),
    ("86010-450 fundos do mercado", None, "fundos do mercado"), ("86010-450, Londrina", None, None),
    ("86010-450, 140 A apto 12", "140 A", "apto 12"), ("86010-450, 140, apto R 12", "140", "apto R 12"),
    # Trecho que não se lê: só o CEP vale, e o número se pergunta (nada gravado pela metade).
    ("86010-450, 140 a casa amarela", None, None), ("86010-450, 140, Londrina", None, None),
    ("86010-450, 140, 12", None, None),
])
def test_o_cep_com_o_resto_do_endereco_tambem_e_consultado(text, number, complement):
    with _viacep(RUA_PARA):
        found = _compose(text)
    assert (found.get("route"), found.get("street_number"), found.get("complement")) == ("Rua Pará", number, complement)


@pytest.mark.parametrize("text", ["Rua das Rosas, 50, 86010-450", "Rosas 50, 86010-450", "86010-450, Rosas 50", "R. Sem Mapa, 50, 86010-450"])
def test_a_rua_dita_continua_com_a_geocodificacao(text, google):
    with _viacep(RUA_PARA) as asked:
        found = _compose(text)
    assert google == [text] and not asked.called
    assert found.get("route") != "Rua Pará"  # a rua do CEP nunca troca a que o cliente escreveu


def test_a_rua_para_sem_o_rua_nao_se_confunde_com_a_preposicao(google):
    with _viacep(RUA_PARA):
        found = _compose("86010-450, Pará 140")
    assert google[0] == "86010-450, Pará 140"  # pode ser a rua: a geocodificação responde primeiro
    assert (found.get("route"), found.get("street_number")) == ("Rua Pará", None)


def test_a_localizacao_enviada_nao_sai_do_lugar_por_causa_do_cep(monkeypatch):
    from shopman.shop.services.geocoding import GeocodingError

    def unavailable(*_):
        raise GeocodingError("fora do ar")

    monkeypatch.setattr("shopman.shop.services.geocoding.reverse_geocode", unavailable)
    with _viacep(RUA_PARA):
        found = _compose(pin=(-23.4, -51.2), postal_code="86010-450")
    assert found.get("route") == "Rua Pará"
    assert (found["latitude"], found["longitude"], found["coordinates_source"]) == (-23.4, -51.2, "pin")
