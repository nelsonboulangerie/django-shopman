"""Nota autorizada segue autorizada quando a conexão cai no meio da leitura do XML.

O #2029 passou a ler a hora da autorização (``dhRecbto``) do XML da Focus quando a
resposta não a traz, e prometeu: "falha em ler o XML não derruba a emissão". A
promessa só cobria ``HTTPError``, ``URLError``, ``TimeoutError`` e ``ValueError``.
A queda de conexão no meio da leitura (``ConnectionResetError`` no ``read()``) e o
servidor que fecha antes de responder (``http.client.RemoteDisconnected`` no
``urlopen``) não são ``URLError``: escapam, e o ``emit`` de uma nota que a SEFAZ já
autorizou levanta exceção em vez de devolver a nota autorizada sem a hora.

O contrato vale para toda a família de transporte, pelas duas portas que leem o XML
(``emit`` e ``query_status``):

- ``OSError`` que não é reset (``ConnectionAbortedError``) e ``HTTPException`` que não
  é ``OSError`` (``IncompleteRead``) também não derrubam a nota. ``RemoteDisconnected``
  sozinha não separa nada: é ``ConnectionResetError`` e ``HTTPException`` ao mesmo tempo.
- A lista não se enumera exceção a exceção: o cano quebrado (``BrokenPipeError``), a
  rede fora (``OSError`` puro) e a linha de status inválida (``BadStatusLine``) também
  não derrubam a nota. A família é ``OSError`` e ``HTTPException``.
- O endereço do XML malformado (``ValueError`` ao montar o pedido) também não derruba a
  nota: o XML só completa a hora.
- A queda fica registrada (K2): um aviso do adapter carrega a própria exceção em
  ``exc_info``. Não se lê o texto do aviso.
- Defeito que não é de transporte não vira "nota sem hora": escapa, sem
  ``except Exception``.
"""

from __future__ import annotations

import errno
import logging
from http.client import BadStatusLine, IncompleteRead, RemoteDisconnected
from unittest.mock import patch

import pytest
from django.test import override_settings

FISCAL_STANDARD = {
    "ncm": "19059090",
    "cfop": "5102",
    "icms_origem": "0",
    "icms_situacao_tributaria": "102",
    "pis_situacao_tributaria": "99",
    "cofins_situacao_tributaria": "99",
}

LOGGER_DO_ADAPTER = "shopman.shop.adapters.fiscal_focusnfe"

QUEDAS_DE_TRANSPORTE = {
    "reset_no_read": lambda: ConnectionResetError(54, "Connection reset by peer"),
    "remote_disconnected": lambda: RemoteDisconnected("Remote end closed connection without response"),
    "incomplete_read": lambda: IncompleteRead(b"<nfe", 100),
    "conexao_abortada": lambda: ConnectionAbortedError(53, "Software caused connection abort"),
    "pipe_quebrado": lambda: BrokenPipeError(errno.EPIPE, "Broken pipe"),
    "rede_fora": lambda: OSError(errno.ENETDOWN, "Network is down"),
    "linha_de_status_invalida": lambda: BadStatusLine("HTTP/1.1 ???"),
}


def _settings():
    return {
        "environment": "homologacao",
        "token": "focus-token",
        "cnpj_emitente": "12.345.678/0001-99",
        "serie_nfce": "1",
        "timeout": 10,
    }


def _authorized_response():
    """A resposta real da Focus para NFC-e: autorizada, sem ``data_autorizacao``."""
    return {
        "status": "autorizado",
        "ref": "ORD-1",
        "numero": "723",
        "serie": "1",
        "protocolo": "141260001773024",
        "chave_nfe": "NFC-E-KEY",
        "caminho_xml_nota_fiscal": "https://example.test/nota.xml",
    }


class _AvisosDoAdapter(logging.Handler):
    """Guarda os avisos direto no logger do adapter (ele não propaga ao ``caplog``)."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.registros = []

    def emit(self, record):
        self.registros.append(record)


class _RespostaQueFalhaNaLeitura:
    def __init__(self, erro):
        self.erro = erro

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        raise self.erro


def _falha_na_leitura(erro):
    return lambda request, timeout: _RespostaQueFalhaNaLeitura(erro)


def _falha_ao_abrir(erro):
    def _abrir(request, timeout):
        raise erro

    return _abrir


def _chamar(porta):
    from shopman.shop.adapters.fiscal_focusnfe import FocusNFeBackend

    if porta == "emit":
        return FocusNFeBackend().emit(
            reference="ORD-1",
            items=[{
                "sku": "SKU-1",
                "name": "Pao",
                "qty": "2",
                "unit": "un",
                "unit_price_q": 500,
                "total_q": 1000,
                "fiscal": FISCAL_STANDARD,
            }],
            payment={"method": "pix", "amount_q": 1000},
        )
    return FocusNFeBackend().query_status(reference="ORD-1")


@pytest.mark.parametrize("porta", ["emit", "query_status"])
@pytest.mark.parametrize("onde", ["no_read", "no_urlopen"])
@pytest.mark.parametrize("queda", list(QUEDAS_DE_TRANSPORTE))
def test_nota_autorizada_nao_se_perde_quando_a_conexao_cai_no_xml(porta, onde, queda):
    erro = QUEDAS_DE_TRANSPORTE[queda]()
    abrir = _falha_na_leitura(erro) if onde == "no_read" else _falha_ao_abrir(erro)
    avisos = _AvisosDoAdapter()
    logger_do_adapter = logging.getLogger(LOGGER_DO_ADAPTER)
    logger_do_adapter.addHandler(avisos)
    escapou = None
    with (
        patch("shopman.shop.adapters.fiscal_focusnfe._request", return_value=_authorized_response()),
        patch("shopman.shop.adapters.fiscal_focusnfe.urlopen", side_effect=abrir),
        override_settings(SHOPMAN_FOCUS_NFE=_settings()),
    ):
        try:
            result = _chamar(porta)
        except Exception as exc:  # o defeito: a exceção de transporte escapa da porta
            escapou = exc
            result = None
        finally:
            logger_do_adapter.removeHandler(avisos)

    assert escapou is None, f"{porta} levantou {type(escapou).__name__}: a nota autorizada se perdeu"
    assert result.success is True
    assert result.access_key == "NFC-E-KEY"
    assert result.authorization_date is None
    assert any(
        registro.levelno == logging.WARNING and registro.exc_info and registro.exc_info[1] is erro
        for registro in avisos.registros
    ), "a queda na leitura do XML não ficou registrada no aviso do adapter"


@pytest.mark.parametrize("porta", ["emit", "query_status"])
def test_defeito_que_nao_e_de_transporte_nao_vira_nota_sem_hora(porta):
    with (
        patch("shopman.shop.adapters.fiscal_focusnfe._request", return_value=_authorized_response()),
        patch("shopman.shop.adapters.fiscal_focusnfe.urlopen", side_effect=_falha_na_leitura(RuntimeError("bug"))),
        override_settings(SHOPMAN_FOCUS_NFE=_settings()),
        pytest.raises(RuntimeError),
    ):
        _chamar(porta)


@pytest.mark.parametrize("porta", ["emit", "query_status"])
def test_endereco_do_xml_malformado_nao_derruba_a_nota(porta):
    """A Focus devolve ``caminho_xml_nota_fiscal`` que não é URL: montar o pedido levanta
    ``ValueError``. A nota segue autorizada, sem a hora, e o aviso leva o ``ValueError``."""
    resposta = _authorized_response()
    resposta["caminho_xml_nota_fiscal"] = "https://[focus/nota.xml"
    avisos = _AvisosDoAdapter()
    logger_do_adapter = logging.getLogger(LOGGER_DO_ADAPTER)
    logger_do_adapter.addHandler(avisos)
    escapou = None
    with (
        patch("shopman.shop.adapters.fiscal_focusnfe._request", return_value=resposta),
        patch(
            "shopman.shop.adapters.fiscal_focusnfe.urlopen",
            side_effect=_falha_ao_abrir(ValueError("unknown url type")),
        ),
        override_settings(SHOPMAN_FOCUS_NFE=_settings()),
    ):
        try:
            result = _chamar(porta)
        except Exception as exc:  # o defeito: o ValueError escapa da porta
            escapou = exc
            result = None
        finally:
            logger_do_adapter.removeHandler(avisos)

    assert escapou is None, f"{porta} levantou {type(escapou).__name__}: a nota autorizada se perdeu"
    assert result.success is True
    assert result.access_key == "NFC-E-KEY"
    assert result.authorization_date is None
    assert any(
        registro.levelno == logging.WARNING and registro.exc_info and isinstance(registro.exc_info[1], ValueError)
        for registro in avisos.registros
    ), "o endereço malformado do XML não ficou registrado no aviso do adapter"
