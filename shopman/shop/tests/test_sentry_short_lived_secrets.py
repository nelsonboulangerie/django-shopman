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
FALA = "sou alérgica a castanha e moro na Rua das Flores"        # longe do teste: o evento leva as linhas do código em volta

# O que o próprio SDK sorteia a cada evento: ids, carimbos de hora, release, host e
# endereços de memória em hex. Medido em 03/12 (run 47006352288): o PIN "7351" saiu
# "[redacted]", mas o trace_id "…89468f96ee7351a48be307" o continha por acaso, e o
# teste reprovou um evento limpo (perto de 0,1% das rodadas). Os dígitos curtos (PIN,
# OTP) se procuram no evento sem esse ruído; o resto do evento continua inteiro.
_CAMPOS_SORTEADOS = frozenset(
    {"event_id", "trace_id", "span_id", "parent_span_id", "timestamp", "start_timestamp", "release", "server_name"}
)
_HEX_SORTEADO = re.compile(r"0x[0-9a-fA-F]+|\b[0-9a-fA-F]{12,}\b")


def _sem_sorteio(valor):
    if isinstance(valor, dict):
        return {chave: _sem_sorteio(item) for chave, item in valor.items() if chave not in _CAMPOS_SORTEADOS}
    if isinstance(valor, list):
        return [_sem_sorteio(item) for item in valor]
    if isinstance(valor, str):
        return _HEX_SORTEADO.sub("<hex>", valor)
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
    texto = json.dumps(eventos, ensure_ascii=False)
    frames = [
        frame
        for evento in eventos
        for valor in (evento.get("exception") or {}).get("values", [])
        for frame in (valor.get("stacktrace") or {}).get("frames", [])
    ]
    assert any(frame.get("function") == "verify_for_login" for frame in frames), "o erro não passou pelo fluxo de OTP"
    # O token longo se procura no evento cru: ele mesmo tem hex, e o filtro o esconderia.
    assert MAGIC not in texto, "o token de magic link/ponte chegou ao evento do Sentry"
    sem_sorteio = json.dumps(_sem_sorteio(eventos), ensure_ascii=False)
    assert OTP not in sem_sorteio, "o OTP chegou ao evento do Sentry"
    assert PIN not in sem_sorteio, "o PIN chegou ao evento do Sentry"
    assert "insufficient_funds" in texto, "o código de erro do provedor (diagnóstico) foi apagado junto"


def test_erro_no_meio_de_uma_conversa_nao_leva_o_que_a_pessoa_escreveu(eventos):
    """A fala mora em toda variável do turno, com qualquer nome, e nas do SDK que a manda à IA: nenhuma sai."""
    from shopman.shop.conversational.kernel.contracts import Table
    from shopman.shop.conversational.kernel.model import Attendant

    def provedor(instrucao, material, forma):        # como o SDK: um frame de fora, com o pedido inteiro
        pedido = {"mensagens": [material]}
        raise RuntimeError(f"o provedor caiu com {len(pedido)} pedido")

    try:
        Attendant(provedor, "voz").step(Table((FALA,), (), (), (), (), ""))
    except RuntimeError:
        sentry_sdk.capture_exception()
    sentry_sdk.flush(2)

    assert eventos and FALA not in json.dumps(eventos, ensure_ascii=False)
    funcoes = [frame["function"] for valor in eventos[0]["exception"]["values"] for frame in valor["stacktrace"]["frames"]]
    assert {"step", "provedor"} <= set(funcoes), "o caminho do erro, que é o diagnóstico, tem de ficar"
