"""O ciclo do FiscalDocument no serviço do fiscalman (D-037, #3428)."""

from __future__ import annotations

import pytest
from shopman.fiscalman import services
from shopman.fiscalman.contracts import FiscalCancellationResult, FiscalDocumentResult
from shopman.fiscalman.models import FiscalDocument

pytestmark = pytest.mark.django_db

KEY = "4" * 44


def _authorized(access_key=KEY, protocol="P-AUT"):
    return FiscalDocumentResult(
        success=True, access_key=access_key, document_number=7, document_series=1,
        protocol_number=protocol, authorization_date="2026-11-23T10:00:00-03:00", status="authorized",
    )


def test_open_pending_e_idempotente_e_diz_quem_abriu():
    first, opened = services.open_pending("REF-1")
    again, opened_again = services.open_pending("REF-1")

    assert first.pk == again.pk
    assert again.status == FiscalDocument.Status.PENDING
    assert (opened, opened_again) == (True, False)
    assert FiscalDocument.objects.count() == 1


def test_autorizacao_completa_a_linha_pendente():
    pending, _opened = services.open_pending("REF-1")

    document = services.record_authorized("REF-1", _authorized())

    assert document.pk == pending.pk
    assert document.status == FiscalDocument.Status.AUTHORIZED
    assert document.access_key == KEY
    assert document.protocol_number == "P-AUT"
    assert document.number == 7
    assert document.authorized_at is not None


def test_mesma_chave_de_novo_nao_reescreve_nada():
    services.record_authorized("REF-1", _authorized())

    document = services.record_authorized("REF-1", _authorized(protocol="OUTRO"))

    assert document.protocol_number == "P-AUT"


def test_contingencia_efetivada_completa_protocolo_e_hora_vazios():
    """A nota em contingência entra sem protocolo nem hora; a autorização posterior, pela mesma chave, os preenche."""
    contingency = _authorized(protocol="")
    contingency.authorization_date = None
    services.record_authorized("REF-1", contingency)

    document = services.record_authorized("REF-1", _authorized(protocol="P-EFETIVADA"))

    document.refresh_from_db()
    assert document.protocol_number == "P-EFETIVADA"
    assert document.authorized_at is not None
    assert document.authorized_at.isoformat() == "2026-11-23T13:00:00+00:00"


def test_mesma_chave_de_novo_nao_muda_protocolo_nem_hora_ja_gravados():
    services.record_authorized("REF-1", _authorized())
    later = _authorized(protocol="OUTRO")
    later.authorization_date = "2026-11-24T18:00:00-03:00"

    document = services.record_authorized("REF-1", later)

    document.refresh_from_db()
    assert document.protocol_number == "P-AUT"
    assert document.authorized_at.isoformat() == "2026-11-23T13:00:00+00:00"


def test_outra_chave_para_a_mesma_referencia_e_conflito():
    services.record_authorized("REF-1", _authorized())

    with pytest.raises(services.FiscalDocumentConflict):
        services.record_authorized("REF-1", _authorized(access_key="5" * 44))

    assert FiscalDocument.objects.get(reference="REF-1").access_key == KEY


def test_autorizacao_sem_chave_e_conflito():
    with pytest.raises(services.FiscalDocumentConflict):
        services.record_authorized("REF-1", FiscalDocumentResult(success=True, status="authorized"))


def test_cancelamento_preserva_chave_e_protocolo():
    authorized = services.record_authorized("REF-1", _authorized())

    cancelled = services.record_cancelled(
        "REF-1", FiscalCancellationResult(success=True, protocol_number="P-CAN", cancellation_date="2026-11-23T10:05:00-03:00"),
    )

    assert cancelled.pk == authorized.pk
    assert cancelled.status == FiscalDocument.Status.CANCELLED
    assert cancelled.access_key == KEY
    assert cancelled.protocol_number == "P-AUT"
    assert cancelled.cancellation_protocol == "P-CAN"
    assert cancelled.cancelled_at is not None


def test_cancelamento_e_idempotente():
    services.record_authorized("REF-1", _authorized())
    services.record_cancelled("REF-1", FiscalCancellationResult(success=True, protocol_number="P-CAN"))

    again = services.record_cancelled("REF-1", FiscalCancellationResult(success=True, protocol_number="OUTRO"))

    assert again.cancellation_protocol == "P-CAN"


def test_cancelamento_sem_nota_autorizada_e_conflito():
    services.open_pending("REF-1")

    with pytest.raises(services.FiscalDocumentConflict):
        services.record_cancelled("REF-1", FiscalCancellationResult(success=True, protocol_number="P-CAN"))


def test_chave_com_o_prefixo_nfe_do_provedor_e_gravada_sem_ele():
    """A Focus devolve ``chave_nfe`` como ``NFe`` + 44 dígitos (o ``Id`` do XML)."""
    document = services.record_authorized("REF-1", _authorized(access_key="NFe" + KEY))

    assert document.access_key == KEY
    assert services.record_authorized("REF-1", _authorized(access_key=KEY)).pk == document.pk


@pytest.mark.parametrize("raw", ["stub", "4" * 43, "4" * 45, "41a" + "4" * 41, "NFe" + "4" * 43])
def test_o_que_nao_e_chave_de_44_digitos_e_conflito(raw):
    services.open_pending("REF-1")

    with pytest.raises(services.FiscalDocumentConflict):
        services.record_authorized("REF-1", _authorized(access_key=raw))

    assert FiscalDocument.objects.get(reference="REF-1").status == FiscalDocument.Status.PENDING


def test_data_ilegivel_do_provedor_fica_vazia():
    result = _authorized()
    result.authorization_date = "ontem à tarde"

    document = services.record_authorized("REF-1", result)

    assert document.authorized_at is None
    assert document.access_key == KEY
