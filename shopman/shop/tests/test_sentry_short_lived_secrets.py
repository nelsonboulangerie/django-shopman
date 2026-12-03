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
import re

import pytest
import sentry_sdk
from sentry_sdk.integrations.logging import LoggingIntegration
from shopman.doorman.services.verification import AuthService

from shopman.shop.telemetry_redaction import scrub_sentry_event

OTP = "482913"
MAGIC = "tok-MAGICO-9f8e7d6c5b4a"
PIN = "7351"


#: O que o evento carrega ao acaso, a cada rodada: ids (event_id, trace_id, span_id), horas, o SHA da release e o
#: nome da máquina. Medido em 03/12 (run 47006352288): o PIN "7351" caiu dentro do trace_id aleatório
#: ("…ee7351a4…") com o PIN de verdade "[redacted]", e a trava reprovou sem vazamento.
_AO_ACASO = frozenset({"event_id", "trace_id", "span_id", "parent_span_id", "timestamp", "start_timestamp",
                       "release", "server_name"})
#: Endereço de memória e qualquer id hex longo no repr de uma variável local (``0x7f…``).
_HEX_LONGO = re.compile(r"[0-9a-fA-F]{12,}")


def _sem_o_acaso(valor):
    """O evento sem o que muda a cada rodada: a busca do segredo só acha o segredo, nunca um id que o contém."""
    if isinstance(valor, dict):
        return {chave: _sem_o_acaso(item) for chave, item in valor.items() if chave not in _AO_ACASO}
    if isinstance(valor, list):
        return [_sem_o_acaso(item) for item in valor]
    if isinstance(valor, str):
        return _HEX_LONGO.sub("<hex>", valor)
    return valor


@pytest.fixture
def eventos():
    capturados: list[dict] = []
    # Só o logging (é ele que transforma log em breadcrumb). Sem integrações
    # automáticas: a DjangoIntegration embrulha os receivers dos sinais do Django
    # pelo resto do processo, e o teste seguinte no mesmo worker que confere a ordem
    # dos receivers (test_waitlist_lifecycle) deixava de achar a função original.
    sentry_sdk.init(
        dsn="https://chave@o0.ingest.invalid/1",
        before_send=lambda event, hint: scrub_sentry_event(event),
        default_integrations=False,
        auto_enabling_integrations=False,
        integrations=[LoggingIntegration(level=logging.INFO, event_level=None)],
    )
    client = sentry_sdk.get_client()

    def guardar(envelope):
        for item in envelope.items:
            if item.headers.get("type") == "event":
                capturados.append(json.loads(item.payload.get_bytes()))

    client.transport.capture_envelope = guardar
    yield capturados
    # Desliga SEM integrações: um `init()` vazio sobe as padrão (a Django inclusive,
    # mesmo sem DSN) e embrulharia os sinais para o resto do worker.
    sentry_sdk.init(default_integrations=False, auto_enabling_integrations=False)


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
    texto = json.dumps(_sem_o_acaso(eventos), ensure_ascii=False)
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


def test_a_limpeza_do_acaso_nao_esconde_vazamento_de_verdade():
    """A trava continua pegando o segredo em qualquer campo que não seja id, hora ou máquina; só o hex aleatório sai."""
    evento = {"contexts": {"trace": {"trace_id": f"89468f96ee{PIN}a48be307"}}, "event_id": f"ab{OTP}cdef",
              "extra": {"vazou": f"pin={PIN}", "ponteiro": f"<obj at 0x7f{PIN}abcdef12>"},
              "breadcrumbs": {"values": [{"message": f"code {OTP}"}]}}

    texto = json.dumps(_sem_o_acaso(evento), ensure_ascii=False)

    assert f"pin={PIN}" in texto and f"code {OTP}" in texto
    assert "89468f96ee" not in texto and "0x7f" + PIN not in texto
