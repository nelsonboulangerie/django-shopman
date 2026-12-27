"""Adapter Machine (courier): borda HTTP, conversão de dinheiro e trava de DEBUG."""

from __future__ import annotations

from unittest.mock import patch

import pytest
import requests
from django.test import override_settings

from shopman.shop.adapters import courier_machine, courier_mock
from shopman.shop.adapters.courier_machine import CourierError

MACHINE = {
    "base_url": "https://api.machine.test/api/integracao",
    "details_base": "https://api.machine.test/api/integracao/v1",
    "username": "user-1",
    "password": "pass-1",
    "api_key": "key-1",
    "forma_pagamento": "F",
    "timeout": 5,
}


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, text=""):
        self.status_code = status_code
        self._payload = payload
        self.text = text or (str(payload) if payload is not None else "")

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def _ok(response):
    return _FakeResponse(200, {"success": True, "response": response})


# ── conversão de dinheiro ───────────────────────────────────────────


def test_to_q_converts_reais_float_to_centavos():
    assert courier_machine._to_q(12.5) == 1250
    assert courier_machine._to_q(994.25) == 99425
    assert courier_machine._to_q("7.9") == 790
    assert courier_machine._to_q(None) == 0
    assert courier_machine._to_q("abc") == 0


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_estimate_returns_centavos_and_metrics():
    payload = {"estimativa_valor": 12.55, "estimativa_minutos": 18, "estimativa_km": 4.05}
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok(payload),
    ) as mock_request:
        est = courier_machine.estimate(
            pickup={"lat": "-23.30", "lng": "-51.16"},
            dropoff={"lat": "-23.31", "lng": "-51.17"},
        )
    assert est.value_q == 1255
    assert est.minutes == 18.0
    assert est.km == 4.05
    kwargs = mock_request.call_args.kwargs
    assert kwargs["auth"] == ("user-1", "pass-1")
    assert kwargs["headers"] == {"api-key": "key-1", "User-Agent": courier_machine.user_agent()}
    assert kwargs["params"]["lat_partida"] == "-23.30"
    assert kwargs["params"]["lng_desejado"] == "-51.17"


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_estimate_sends_the_address_the_delivery_api_requires():
    """Na API de entregas v1 o endereço é obrigatório nos dois pontos; a coordenada só refina."""
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"estimativa_valor": 9.9}),
    ) as mock_request:
        courier_machine.estimate(
            pickup={"lat": "-23.34", "lng": "-51.15", "street": "Av. Madre Leônia Milito 446",
                    "neighborhood": "Bela Suíça", "city": "Londrina", "state": "PR"},
            dropoff={"lat": "-23.31", "lng": "-51.16", "street": "Rua das Flores 123",
                     "neighborhood": "Centro", "city": "Londrina", "state": "PR"},
        )
    args, kwargs = mock_request.call_args
    assert args == ("GET", "https://api.machine.test/api/integracao/estimarSolicitacao")
    assert kwargs["params"] == {
        "lat_partida": "-23.34",
        "lng_partida": "-51.15",
        "endereco_partida": "Av. Madre Leônia Milito 446",
        "bairro_partida": "Bela Suíça",
        "cidade_partida": "Londrina",
        "estado_partida": "PR",
        "lat_desejado": "-23.31",
        "lng_desejado": "-51.16",
        "endereco_desejado": "Rua das Flores 123",
        "bairro_desejado": "Centro",
        "cidade_desejado": "Londrina",
        "estado_desejado": "PR",
    }


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_estimate_with_return_asks_the_round_trip_price():
    """``com_retorno`` é o retorno da cotação; sem ele a central cota só a ida."""
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"estimativa_valor": 18.0}),
    ) as mock_request:
        courier_machine.estimate(pickup={"lat": "-23.34", "lng": "-51.15"}, dropoff={"lat": "-23.31", "lng": "-51.16"})
        assert "com_retorno" not in mock_request.call_args.kwargs["params"]
        courier_machine.estimate(
            pickup={"lat": "-23.34", "lng": "-51.15"}, dropoff={"lat": "-23.31", "lng": "-51.16"}, with_return=True,
        )
        assert mock_request.call_args.kwargs["params"]["com_retorno"] == "true"


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_estimate_with_stops_sends_them_before_the_destination():
    """A corrida com várias paradas: as do meio vão em ``latlng_paradas``, a última é o destino."""
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"estimativa_valor": 26.0, "estimativa_km": 7.1}),
    ) as mock_request:
        result = courier_machine.estimate(
            pickup={"lat": "-23.34", "lng": "-51.15"}, dropoff={"lat": "-23.25", "lng": "-51.17"},
            stops=[{"lat": "-23.33", "lng": "-51.15"}, {"lat": "-23.30", "lng": "-51.16"}],
        )
    params = mock_request.call_args.kwargs["params"]
    assert params["latlng_paradas"] == "-23.33,-51.15|-23.30,-51.16"
    assert (params["lat_desejado"], params["lng_desejado"]) == ("-23.25", "-51.17")
    assert result.value_q == 2600


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_estimate_without_coordinates_returns_none_without_network():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        side_effect=AssertionError("must not call network without coords"),
    ):
        assert courier_machine.estimate(pickup={"lat": None, "lng": None}, dropoff={}) is None


# ── dispatch ────────────────────────────────────────────────────────


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_dispatch_posts_payload_and_returns_id_mch():
    body = {"forma_pagamento": "F", "partida": {}, "paradas": [{"id_externo": "ORD-1"}]}
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"id_mch": 678}),
    ) as mock_request:
        result = courier_machine.dispatch(body)
    assert result.courier_ref == "678"
    assert result.inert is False
    args, kwargs = mock_request.call_args
    assert args == ("POST", "https://api.machine.test/api/integracao/abrirSolicitacao")
    assert kwargs["json"] is body


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_dispatch_without_id_mch_is_terminal_error():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({}),
    ):
        with pytest.raises(CourierError) as exc:
            courier_machine.dispatch({})
    assert exc.value.transient is False


# ── erros: transient vs terminal ────────────────────────────────────


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_network_error_is_transient():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        side_effect=requests.ConnectionError("boom"),
    ):
        with pytest.raises(CourierError) as exc:
            courier_machine.get_status("123")
    assert exc.value.transient is True


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_5xx_is_transient():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_FakeResponse(502, text="bad gateway"),
    ):
        with pytest.raises(CourierError) as exc:
            courier_machine.get_status("123")
    assert exc.value.transient is True


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_api_refusal_is_terminal_with_error_detail():
    refusal = {"success": False, "errors": [{"code": 25, "message": "Solicitação não encontrada."}]}
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_FakeResponse(400, refusal),
    ):
        with pytest.raises(CourierError) as exc:
            courier_machine.cancel("999", reason_id=10)
    assert exc.value.transient is False
    assert "Solicitação não encontrada" in str(exc.value)
    # O código do erro sobe com a exceção: é por ele que o cancelamento reconhece o 102.
    assert exc.value.codes == (25,)


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_cancel_reason_refused_surfaces_code_102():
    """Motivo da fase errada: a central devolve 102, e o handler relê a letra e reenvia."""
    refusal = {"success": False, "errors": [{"code": "102", "message": "Motivo de cancelamento inválido."}]}
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_FakeResponse(400, refusal),
    ) as request:
        with pytest.raises(CourierError) as exc:
            courier_machine.cancel("77", reason_id=12)
    assert exc.value.codes == (courier_machine.CANCEL_REASON_REFUSED_CODE,)
    assert exc.value.outcome_unknown is False
    assert request.call_args.kwargs["json"] == {"id_mch": "77", "motivo_id": 12}


@override_settings(DEBUG=False, SHOPMAN_MACHINE={**MACHINE, "username": ""})
def test_missing_credentials_is_terminal():
    with pytest.raises(CourierError) as exc:
        courier_machine.get_status("123")
    assert exc.value.transient is False
    assert courier_machine.is_configured() is False


# ── status e detalhes ───────────────────────────────────────────────


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_get_status_returns_raw_letter():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"status": "E"}),
    ):
        assert courier_machine.get_status("511") == "E"


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_get_details_uses_v1_base_and_unwrapped_body():
    details = {"request_id": 1, "driver": {"name": "João"}}
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_FakeResponse(200, details),
    ) as mock_request:
        assert courier_machine.get_details("42")["driver"]["name"] == "João"
    args = mock_request.call_args.args
    assert args == ("GET", "https://api.machine.test/api/integracao/v1/request/42")


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_get_position_none_when_driver_not_active():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"lat_condutor": None, "lng_condutor": None}),
    ):
        assert courier_machine.get_position("511") is None


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_tracking_links_returns_list():
    links = [{"parada_id": "1", "link_rastreio": "https://r/x", "codigo_confirmacao": 3622}]
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok(links),
    ):
        assert courier_machine.tracking_links("42") == links


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_tracking_links_understands_the_documented_single_link():
    """OpenAPI v1 de entregas: ``response`` é ``{"link": ...}``, não a lista por parada."""
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"link": "https://rastreio.taximachine.com.br/rastreio/XXXXX"}),
    ):
        assert courier_machine.tracking_links("42") == [
            {
                "parada_id": "",
                "link_rastreio": "https://rastreio.taximachine.com.br/rastreio/XXXXX",
                "codigo_confirmacao": None,
            }
        ]


def test_register_webhook_rejects_unknown_kind():
    with pytest.raises(ValueError):
        courier_machine.register_webhook("https://x/", kind="tudo")


# ── trava de DEBUG (inert) ──────────────────────────────────────────


@override_settings(DEBUG=True, SHOPMAN_MACHINE=MACHINE)
def test_inert_in_debug_makes_no_network_call():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        side_effect=AssertionError("external network call must not happen in DEBUG"),
    ):
        result = courier_machine.dispatch({"paradas": [{"id_externo": "ORD-1"}]})
        assert result.inert is True
        assert result.courier_ref == ""
        assert courier_machine.get_status("1") == ""
        assert courier_machine.estimate(pickup={"lat": 1, "lng": 1}, dropoff={"lat": 2, "lng": 2}) is None
        assert courier_machine.get_position("1") is None
        assert courier_machine.cancel("1", reason_id=10) is True


@override_settings(DEBUG=True, SHOPMAN_MACHINE=MACHINE, SHOPMAN_MACHINE_ALLOW_IN_DEBUG=True)
def test_opt_in_restores_real_calls_in_debug():
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"status": "A"}),
    ) as mock_request:
        assert courier_machine.get_status("511") == "A"
    assert mock_request.called


# ── mock adapter ────────────────────────────────────────────────────


def test_mock_adapter_dispatch_and_status_cycle():
    courier_mock.reset()
    result = courier_mock.dispatch({"paradas": [{"id_externo": "ORD-9"}]})
    assert result.courier_ref == "MOCK-ORD-9"
    assert courier_mock.get_status("MOCK-ORD-9") == "D"
    courier_mock.set_status("MOCK-ORD-9", "E")
    assert courier_mock.get_status("MOCK-ORD-9") == "E"
    assert courier_mock.get_position("MOCK-ORD-9") is not None
    courier_mock.set_status("MOCK-ORD-9", "F")
    with pytest.raises(CourierError):
        courier_mock.cancel("MOCK-ORD-9", reason_id=10)
    courier_mock.reset()
    with pytest.raises(CourierError):
        courier_mock.get_status("MOCK-ORD-9")


# ── endereços: o que o adapter monta é o que a doc da Machine publica ─────

#: Produção, conforme o OpenAPI v1 (servers) de docs.machine.global.
PRODUCTION_BASE = "https://api.taximachine.com.br/api/integracao"
CREDENTIALS_ONLY = {"username": "u", "password": "p", "api_key": "k"}


def _called_url(call, *args, **kwargs):
    with patch(
        "shopman.shop.adapters.courier_machine.requests.request",
        return_value=_ok({"status": "success" if call is courier_machine.cancel else "D", "id_mch": 1,
                          "lat_condutor": None, "lng_condutor": None}),
    ) as mock_request:
        call(*args, **kwargs)
    method, url = mock_request.call_args.args
    return method, url, mock_request.call_args.kwargs


@override_settings(DEBUG=False, SHOPMAN_MACHINE=CREDENTIALS_ONLY)
def test_adapter_fallback_builds_the_documented_details_url():
    """Sem base configurada, o adapter cai no endereço de produção documentado."""
    assert _called_url(courier_machine.get_details, "123")[:2] == (
        "GET",
        "https://api.taximachine.com.br/api/integracao/v1/request/123",
    )


@override_settings(DEBUG=False)
def test_settings_details_url_is_the_documented_one():
    """O SHOPMAN_MACHINE carregado (settings_test espelha o padrão do settings.py)."""
    from django.conf import settings

    with override_settings(SHOPMAN_MACHINE={**settings.SHOPMAN_MACHINE, **CREDENTIALS_ONLY}):
        assert _called_url(courier_machine.get_details, "123")[:2] == (
            "GET",
            "https://api.taximachine.com.br/api/integracao/v1/request/123",
        )


def test_settings_py_defaults_are_the_documented_addresses():
    """Trava o padrão escrito no config/settings.py (o que vale quando a env não existe).

    O settings_test sobrescreve as duas bases, então só a leitura do arquivo prova o
    padrão de produção. Medido em 01/10/2026: o padrão dos detalhes era
    ``.../integracao/v1``, sem o ``/api``.
    """
    import re
    from pathlib import Path

    source = (Path(__file__).resolve().parents[3] / "config" / "settings.py").read_text(encoding="utf-8")
    defaults = dict(re.findall(r'os\.environ\.get\("(MACHINE_(?:API|DETAILS)_BASE)", "([^"]+)"\)', source))
    assert defaults == {
        "MACHINE_API_BASE": PRODUCTION_BASE,
        "MACHINE_DETAILS_BASE": f"{PRODUCTION_BASE}/v1",
    }


@override_settings(DEBUG=False, SHOPMAN_MACHINE={**CREDENTIALS_ONLY, "base_url": PRODUCTION_BASE})
@pytest.mark.parametrize(
    ("call", "args", "kwargs", "method", "url", "query", "body"),
    [
        (courier_machine.estimate, (), {"pickup": {"lat": 1, "lng": 2}, "dropoff": {"lat": 3, "lng": 4}},
         "GET", "/estimarSolicitacao", {"lat_partida": 1, "lng_partida": 2, "lat_desejado": 3, "lng_desejado": 4},
         None),
        (courier_machine.dispatch, ({"paradas": []},), {}, "POST", "/abrirSolicitacao", None, {"paradas": []}),
        (courier_machine.get_status, ("77",), {}, "GET", "/solicitacaoStatus", {"id_mch": "77"}, None),
        (courier_machine.get_position, ("77",), {}, "GET", "/posicaoCondutor", {"id_mch": "77"}, None),
        (courier_machine.cancel, ("77",), {"reason_id": 2}, "POST", "/cancelar", None,
         {"id_mch": "77", "motivo_id": 2}),
        (courier_machine.tracking_links, ("77",), {}, "GET", "/obterLinkRastreio/77", None, None),
        (courier_machine.register_webhook, ("https://x.test/h",), {"kind": "status"}, "POST", "/cadastrarWebhook",
         None, {"tipo": "status", "url": "https://x.test/h", "responsabilidade": "solicitante"}),
    ],
)
def test_each_call_hits_the_documented_v1_path(call, args, kwargs, method, url, query, body):
    """Método, caminho e parâmetros principais de cada chamada, um por um, contra o OpenAPI v1."""
    called_method, called_url, sent = _called_url(call, *args, **kwargs)
    assert (called_method, called_url) == (method, f"{PRODUCTION_BASE}{url}")
    assert sent["params"] == query
    assert sent["json"] == body
    assert sent["headers"] == {"api-key": "k", "User-Agent": courier_machine.user_agent()}
    assert sent["auth"] == ("u", "p")


def test_user_agent_is_never_the_requests_default():
    """A borda da Machine devolve 403 em HTML para `python-requests/x.y` (01/10/2026)."""
    assert not courier_machine.user_agent().lower().startswith("python-requests")
    assert courier_machine.user_agent().strip()


def test_user_agent_points_to_this_store_not_to_a_written_domain(settings):
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.example"
    assert courier_machine.user_agent() == "Shopman/1.0 (+https://loja.example)"
    settings.SHOPMAN_STOREFRONT_BASE_URL = ""
    assert courier_machine.user_agent() == "Shopman/1.0"


# ── leitura da corrida (read_ride) ──────────────────────────────────

#: A recusa que o alpha recebeu em toda batida de ``/solicitacaoStatus`` na
#: primeira corrida real (13/10/2026, corrida 776722699).
REFUSED_67 = _FakeResponse(
    400,
    {"success": False, "errors": [{"code": 67, "message": "O usuário informado não pode realizar essa operação."}]},
)

DETAILS_ACCEPTED = {
    "request_id": 776722699,
    "short_code": "A",
    "full_code": "ACCEPTED",
    "driver": {"name": "Carlos", "phone": "(43) 99876-5432", "vehicle_plate": "ABC1D23", "vehicle_model": "CG 160"},
    "progress": {
        "accepted_at": "2026-10-13T18:42:00Z",
        "accept_eta_seconds": 420,
        "accept_eta_km": 1.8,
        "estimated_duration_minutes": 9,
        "estimated_distance_km": 3.4,
        "pickup_arrival": None,
        "start_trip": None,
    },
    "finished": {},
    "cancellation": [],
}


@pytest.fixture
def _clear_read_via():
    from django.core.cache import cache

    cache.delete(courier_machine._READ_VIA_CACHE_KEY)
    yield
    cache.delete(courier_machine._READ_VIA_CACHE_KEY)


def test_details_snapshot_has_status_driver_and_pickup_eta():
    snap = courier_machine.snapshot_from_details(DETAILS_ACCEPTED)
    assert snap["status"] == "A"
    assert snap["driver"]["name"] == "Carlos"
    assert snap["driver"]["vehicle_plate"] == "ABC1D23"
    # "Tempo até o local de coleta" da TaOn = aceite + accept_eta_seconds
    assert snap["progress"]["pickup_eta_at"].startswith("2026-10-13T18:49:00")
    assert snap["progress"]["pickup_eta_minutes"] == 7
    assert snap["progress"]["trip_minutes"] == 9


def test_details_snapshot_derives_state_when_code_is_an_event():
    payload = {**DETAILS_ACCEPTED, "short_code": "AP", "full_code": "ARRIVED_AT_LOCATION",
               "progress": {**DETAILS_ACCEPTED["progress"], "pickup_arrival": "2026-10-13T18:50:00Z"}}
    snap = courier_machine.snapshot_from_details(payload)
    assert snap["status"] == "A"
    assert snap["progress"]["arrived_pickup_at"] == "2026-10-13T18:50:00Z"

    finished = {**payload, "finished": {"finished_at": "2026-10-13T19:05:00Z", "final_value": 8.5}}
    snap = courier_machine.snapshot_from_details(finished)
    assert snap["status"] == "F"
    assert snap["final_value_q"] == 850


def test_listing_snapshot_reads_the_documented_row():
    row = {"id": "776722699", "status_solicitacao": "E", "nome_condutor": "Carlos",
           "telefone_condutor": "(43) 99876-5432", "veiculo": "CG 160", "placa_veiculo": "ABC1D23",
           "cor_veiculo": "Vermelha", "data_hora_aceite_utc": "2026-10-13T18:42:00Z",
           "data_hora_chegada_local_utc": "2026-10-13T18:50:00Z", "data_hora_inicio": "2026-10-13T18:52:00Z",
           "data_hora_finalizacao_utc": None, "valor_corrida": "7.00", "distancia_coleta_km": "1.80"}
    snap = courier_machine.snapshot_from_listing(row)
    assert snap["status"] == "E"
    assert snap["driver"]["vehicle_color"] == "Vermelha"
    assert snap["progress"]["picked_up_at"] == "2026-10-13T18:52:00Z"
    assert snap["final_value_q"] is None  # valor só vale com a corrida finalizada


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_survives_the_status_refusal_seen_in_the_alpha(_clear_read_via):
    """O elo quebrado de 13/10: ``/solicitacaoStatus`` recusava (67) e a corrida parava em D."""

    def fake(method, url, **kwargs):
        assert method == "GET"
        if url.endswith("/v1/request/776722699"):
            return _FakeResponse(200, DETAILS_ACCEPTED)
        return REFUSED_67

    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=fake):
        snap = courier_machine.read_ride("776722699")
    assert snap["status"] == "A"
    assert snap["via"] == "details"


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_falls_back_to_the_listing_and_remembers_it(_clear_read_via):
    row = {"id": "776722699", "status_solicitacao": "A", "nome_condutor": "Carlos"}
    calls = []

    def fake(method, url, **kwargs):
        calls.append(url)
        if url.endswith("/solicitacao"):
            return _ok([row])
        return REFUSED_67

    with patch("shopman.shop.adapters.courier_machine.requests.request", side_effect=fake):
        assert courier_machine.read_ride("776722699")["via"] == "listing"
        calls.clear()
        assert courier_machine.read_ride("776722699")["status"] == "A"
    assert calls == ["https://api.machine.test/api/integracao/solicitacao"]  # a via que respondeu vem primeiro


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_raises_with_every_refusal_when_all_vias_fail(_clear_read_via):
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=REFUSED_67):
        with pytest.raises(CourierError) as excinfo:
            courier_machine.read_ride("776722699")
    assert "[67]" in str(excinfo.value)
    assert excinfo.value.transient is False


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_only_reads(_clear_read_via):
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=REFUSED_67) as mock_request:
        with pytest.raises(CourierError):
            courier_machine.read_ride("1")
    assert {call.args[0] for call in mock_request.call_args_list} == {"GET"}


# ── desistência não é cancelamento ──────────────────────────────────


def test_details_snapshot_never_concludes_cancelled_from_the_cancellation_list():
    """``cancellation[]`` guarda a desistência de um entregador; a corrida segue viva.

    Antes, um código de evento com a lista preenchida virava ``C``: a corrida
    que a TaOn já redistribuía era arquivada e o operador mandado chamar outra.
    """
    withdrawn = {**DETAILS_ACCEPTED, "short_code": "AP", "full_code": "ARRIVED_AT_LOCATION",
                 "cancellation": [{"cancelled_at": "2026-10-13T18:50:00Z", "cancelled_reason": "Desistência"}]}
    snap = courier_machine.snapshot_from_details(withdrawn)
    assert snap["status"] == ""  # sem letra não há conclusão: outra via responde
    assert snap["progress"]["cancelled_at"] == "2026-10-13T18:50:00Z"

    searching = {**withdrawn, "short_code": "D", "full_code": "DISTRIBUTING"}
    assert courier_machine.snapshot_from_details(searching)["status"] == "D"
    cancelled = {**withdrawn, "short_code": "C", "full_code": "CANCELLED"}
    assert courier_machine.snapshot_from_details(cancelled)["status"] == "C"


# ── HTTP 429: a TaOn limitou as chamadas ────────────────────────────


class _RateLimited(_FakeResponse):
    def __init__(self, headers=None):
        super().__init__(429, {"success": False, "errors": [{"code": 429, "message": "Too Many Requests"}]})
        self.headers = headers or {}


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_429_is_a_known_transient_refusal_with_the_wait_the_provider_asked():
    limited = _RateLimited({"Retry-After": "42", "X-RateLimit-Remaining": "0"})
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=limited):
        with pytest.raises(courier_machine.CourierRateLimited) as raised:
            courier_machine.dispatch({"paradas": []})
    assert raised.value.retry_after == 42
    assert raised.value.transient is True
    # Nada foi aplicado do lado de lá: repetir a chamada não arrisca corrida em dobro.
    assert raised.value.outcome_unknown is False
    assert isinstance(raised.value, CourierError)


@pytest.mark.parametrize(("header", "expected"), [
    (None, courier_machine.RATE_LIMIT_DEFAULT_SECONDS),
    ("", courier_machine.RATE_LIMIT_DEFAULT_SECONDS),
    ("não é número", courier_machine.RATE_LIMIT_DEFAULT_SECONDS),
    ("0", 1),
    ("7.6", 7),
    ("86400", courier_machine.RATE_LIMIT_MAX_SECONDS),
    ("Wed, 21 Oct 2015 07:28:00 GMT", 1),  # data no passado: tenta logo
])
def test_retry_after_is_read_and_bounded(header, expected):
    assert courier_machine._retry_after_seconds(header) == expected


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_under_rate_limit_does_not_try_the_other_vias(_clear_read_via):
    """Sob limite, bater nas outras duas vias só gasta mais cota."""
    with patch("shopman.shop.adapters.courier_machine.requests.request",
               return_value=_RateLimited({"Retry-After": "20"})) as mock_request:
        with pytest.raises(courier_machine.CourierRateLimited):
            courier_machine.read_ride("1")
    assert mock_request.call_count == 1


# ── Corrida juntada pela TaOn (#2497, medido em 08/12/2026) ─────────

REFUSED_97 = _FakeResponse(400, {"success": False, "errors": [{
    "code": 97, "message": "Solicitação foi agrupada, realize o filtro pela solicitação agrupadora",
    "solicitacao_agrupadora_id": 802562401}]})


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_the_grouped_refusal_carries_the_grouper_ride():
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=REFUSED_97):
        with pytest.raises(CourierError) as excinfo:
            courier_machine.get_status("802562465")
    assert excinfo.value.codes == (97,)
    assert excinfo.value.grouped_into == "802562401"


@pytest.mark.parametrize("errors", [
    [{"code": "97", "message": "Solicitação foi agrupada", "solicitacao_agrupadora_id": "802562401"}],
    [{"code": 67, "message": "Não pode"},
     {"code": 97, "message": "Solicitação foi agrupada", "solicitacao_agrupadora_id": 802562401}],
])
@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_the_grouper_comes_from_any_97_entry_code_as_text_or_number(errors):
    refused = _FakeResponse(400, {"success": False, "errors": errors})
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=refused):
        with pytest.raises(CourierError) as excinfo:
            courier_machine.get_status("802562465")
    assert excinfo.value.grouped_into == "802562401"


@pytest.mark.parametrize("error", [
    {"code": 97, "message": "Solicitação foi agrupada"},
    {"code": 67, "message": "Não pode", "solicitacao_agrupadora_id": 802562401},
])
@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_a_refusal_without_the_grouper_has_none(error):
    refused = _FakeResponse(400, {"success": False, "errors": [error]})
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=refused):
        with pytest.raises(CourierError) as excinfo:
            courier_machine.get_status("802562465")
    assert excinfo.value.grouped_into == ""


@override_settings(DEBUG=False, SHOPMAN_MACHINE=MACHINE)
def test_read_ride_stops_at_the_first_grouped_refusal(_clear_read_via):
    with patch("shopman.shop.adapters.courier_machine.requests.request", return_value=REFUSED_97) as mock_request:
        with pytest.raises(CourierError) as excinfo:
            courier_machine.read_ride("802562465")
    assert excinfo.value.grouped_into == "802562401"
    assert mock_request.call_count == 1  # a TaOn já disse onde ler: as outras vias não são chamadas
