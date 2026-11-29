"""O OTP (e os outros segredos de vida curta) nunca chega ao Sentry (#3736, 29/11).

Medido em 29/11: um erro dentro do fluxo de OTP mandava o código cru nas variáveis
locais do evento (`code_input`), porque o `scrub_sentry_event` só conhecia nomes como
`token` e `phone`. Aqui um erro estoura DE VERDADE dentro do `verify_for_login` do
doorman, com o código numa variável local, num log (vira breadcrumb) e num `extra`;
o evento é capturado num transporte local (DSN `.invalid`, nada sai da máquina) e
não pode conter o código, nem o token de magic link, nem o PIN, em lugar nenhum.
"""

from __future__ import annotations

import json
import logging

import pytest
import sentry_sdk

from shopman.doorman.services.verification import AuthService
from shopman.shop.telemetry_redaction import scrub_sentry_event

OTP = "482913"
MAGIC = "tok-MAGICO-9f8e7d6c5b4a"
PIN = "7351"


@pytest.fixture
def eventos():
    capturados: list[dict] = []
    sentry_sdk.init(
        dsn="https://chave@o0.ingest.invalid/1",
        before_send=lambda event, hint: scrub_sentry_event(event),
        default_integrations=True,
    )
    client = sentry_sdk.get_client()

    def guardar(envelope):
        for item in envelope.items:
            if item.headers.get("type") == "event":
                capturados.append(json.loads(item.payload.get_bytes()))

    client.transport.capture_envelope = guardar
    yield capturados
    sentry_sdk.init()  # desliga: os outros testes seguem sem Sentry


@pytest.mark.django_db
def test_erro_no_fluxo_de_otp_nao_leva_o_codigo_ao_sentry(eventos, monkeypatch):
    def explode(*args, **kwargs):
        raise RuntimeError("falha simulada no meio da verificação")

    monkeypatch.setattr(AuthService, "_get_valid_code", classmethod(explode))
    logging.getLogger("shopman.doorman").warning("Code for +5543999998888 via sms: %s", OTP)
    sentry_sdk.set_extra("raw_token", MAGIC)
    sentry_sdk.set_extra("bridge_token", MAGIC)
    sentry_sdk.set_extra("pin", PIN)
    sentry_sdk.set_extra("provedor", {"code": "insufficient_funds"})  # código de erro: fica
    try:
        AuthService.verify_for_login("+5543999998888", OTP)
    except RuntimeError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush(2)

    assert eventos, "nenhum evento capturado: o teste não provou nada"
    texto = json.dumps(eventos, ensure_ascii=False)
    frames = [
        frame
        for evento in eventos
        for valor in (evento.get("exception") or {}).get("values", [])
        for frame in (valor.get("stacktrace") or {}).get("frames", [])
    ]
    assert any(frame.get("function") == "verify_for_login" for frame in frames), "o erro não passou pelo fluxo de OTP"
    assert OTP not in texto, "o OTP chegou ao evento do Sentry"
    assert MAGIC not in texto, "o token de magic link/ponte chegou ao evento do Sentry"
    assert PIN not in texto, "o PIN chegou ao evento do Sentry"
    assert "insufficient_funds" in texto, "o código de erro do provedor (diagnóstico) foi apagado junto"
