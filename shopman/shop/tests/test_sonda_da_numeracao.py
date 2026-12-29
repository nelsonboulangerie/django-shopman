"""``fiscal_probe_numbering``: a sonda só termina bem com a nota cancelada.

Em produção ela emite uma NFC-e real. O cancelamento que falhava terminava sem erro e a
nota aparecia entre as "CANCELADAS"; a emissão sem resposta virava "rejeitada".
"""

from __future__ import annotations

import io
import json
from urllib.error import HTTPError, URLError

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings

from shopman.shop.adapters import fiscal_focusnfe as focus

pytestmark = pytest.mark.django_db

AUTHORIZED = {"status": "autorizado", "numero": "1", "serie": "2", "chave_nfe": "NFe4101"}
CANCELLED = {"status": "cancelado", "protocolo": "141"}
DUPLICITY = {"status": "erro_autorizacao", "status_sefaz": "539", "mensagem_sefaz": "Rejeicao: Duplicidade de NF-e"}
TIMEOUT = URLError("timed out")


def _http(code: int, message: str) -> HTTPError:
    return HTTPError("url", code, "", {}, io.BytesIO(json.dumps({"mensagem": message}).encode()))


@pytest.fixture
def probe(monkeypatch):
    """Roda a sonda da série 2 com a Focus trocada por respostas prontas, por método HTTP."""

    def run(environment="producao", **answers):
        calls = []

        def fake_request(method, path, payload, config):
            calls.append(method)
            answer = answers[method]
            if isinstance(answer, Exception):
                raise answer
            return dict(answer)

        monkeypatch.setattr(focus, "_request", fake_request)
        out, err = io.StringIO(), io.StringIO()
        config = {"environment": environment, "token": "x", "cnpj_emitente": "00000000000191"}
        with override_settings(SHOPMAN_FOCUS_NFE=config):
            try:
                call_command("fiscal_probe_numbering", serie="2", start=1, stdout=out, stderr=err, no_color=True)
            except CommandError as exc:
                return out.getvalue(), str(exc), calls
        return out.getvalue(), "", calls

    return run


def test_numero_livre_e_sonda_cancelada_terminam_bem(probe):
    out, error, calls = probe(POST=AUTHORIZED, DELETE=CANCELLED)

    assert error == ""
    assert calls == ["POST", "DELETE"]
    assert "sonda cancelada" in out and "iniciar em 2" in out
    assert "Ambiente: producao | CNPJ 00000000000191" in out


def test_cancelamento_que_falha_termina_em_erro_com_a_chave_e_o_prazo(probe):
    out, error, _ = probe(POST=AUTHORIZED, DELETE=TIMEOUT, GET=AUTHORIZED)

    assert "A SONDA FICOU VALENDO" in error
    assert "NFe4101" in error and "PROBE-S2-N1" in error
    assert "30 minutos da autorização" in error and "Rode este mesmo comando de novo" in error
    assert "CANCELADAS" not in out and "RESULTADO" not in out


def test_cancelamento_sem_resposta_que_valeu_na_focus_termina_bem(probe):
    out, error, _ = probe(POST=AUTHORIZED, DELETE=TIMEOUT, GET=CANCELLED)

    assert (error, "iniciar em 2" in out) == ("", True)


def test_emissao_sem_resposta_consulta_a_focus_e_cancela_a_nota_que_saiu(probe):
    out, error, calls = probe(POST=TIMEOUT, GET=AUTHORIZED, DELETE=CANCELLED)

    assert (error, calls) == ("", ["POST", "GET", "DELETE"])
    assert "sonda cancelada" in out


def test_emissao_e_consulta_sem_resposta_dizem_que_nao_se_sabe(probe):
    _, error, calls = probe(POST=TIMEOUT, GET=TIMEOUT)

    assert "NÃO SEI SE A NOTA SAIU" in error and "PROBE-S2-N1" in error
    assert calls == ["POST", "GET"]


def test_emissao_que_a_focus_nao_tem_diz_que_a_nota_nao_saiu(probe):
    _, error, _ = probe(POST=_http(422, "CSC não configurado"), GET=_http(404, "Nota não encontrada"))

    assert "não saiu" in error and "CSC não configurado" in error


@pytest.mark.parametrize("answer", [AUTHORIZED, CANCELLED])
def test_repetir_o_comando_acha_a_sonda_da_primeira_vez(probe, answer):
    out, error, _ = probe(POST=_http(422, "A nota fiscal já foi autorizada"), GET=answer, DELETE=CANCELLED)

    assert (error, "iniciar em 2" in out) == ("", True)


def test_contingencia_nao_conta_como_numero_livre(probe):
    out, error, _ = probe(POST={**AUTHORIZED, "contingencia_offline": True}, DELETE=CANCELLED)

    assert "contingência" in error and "LIVRE" not in out


@pytest.mark.parametrize(("environment", "probes"), [("producao", 1), ("homologacao", 30)])
def test_em_producao_a_sonda_para_no_primeiro_numero(probe, environment, probes):
    _, error, calls = probe(environment, POST=DUPLICITY)

    assert calls == ["POST"] * probes
    assert f"Teto de {probes} sondas" in error
