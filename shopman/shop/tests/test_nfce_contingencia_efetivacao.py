"""NFC-e em contingência que pode não efetivar (L11 do PDV, DEV-2026-1270).

A resposta da Focus passa pelo leitor real do adapter, a emissão pelo ``NFCeEmitHandler``
e a conferência pelo despacho de verdade, com o relógio de Django controlado pelo teste.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from shopman.fiscalman import services as fiscal_documents
from shopman.orderman import dispatch, registry
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop.adapters import fiscal_focusnfe
from shopman.shop.handlers import fiscal as fiscal_handlers
from shopman.shop.models import Channel, Shop
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import access_key_for

pytestmark = pytest.mark.django_db

REF = "ORD-CONTINGENCIA-1"
CONFIRM_TOPIC = "fiscal.confirm_contingency"


def _focus(*, efetivada: bool | None, status: str = "autorizado", **extra) -> dict:
    response = {
        "status": status,
        "ref": REF,
        "numero": "88",
        "serie": "1",
        "chave_nfe": "NFe" + access_key_for(REF),
        **extra,
    }
    if efetivada is not None:
        response["contingencia_offline"] = True
        response["contingencia_offline_efetivada"] = efetivada
    return response


class _Focus:
    """A Focus em contingência: cada resposta passa pelo leitor real do adapter."""

    def __init__(self, response: dict):
        self.response = response
        self.queried: list[str] = []

    def emit(self, **kwargs):
        return fiscal_focusnfe._document_result(self.response)

    def query_status(self, *, reference):
        self.queried.append(reference)
        return fiscal_focusnfe._document_result(self.response)


@pytest.fixture
def clock(monkeypatch):
    """O relógio de Django parado numa terça às 14h, no fuso da loja."""
    now = {"value": timezone.make_aware(datetime(2026, 12, 15, 14, 0))}
    monkeypatch.setattr(timezone, "now", lambda: now["value"])

    def set_local(hour: int, minute: int = 0, *, days: int = 0) -> None:
        now["value"] = timezone.make_aware(datetime(2026, 12, 15, hour, minute)) + timedelta(days=days)

    return set_local


@pytest.fixture
def order():
    Channel.objects.create(ref="pdv", name="PDV")
    return Order.objects.create(ref=REF, channel_ref="pdv", status=Order.Status.COMPLETED, total_q=1200, data={})


def _emit(order, focus) -> None:
    directive = Directive.objects.create(
        topic="fiscal.emit_nfce",
        payload={"order_ref": order.ref, "items": [], "payment": {"method": "cash", "amount_q": 1200}},
    )
    fiscal_handlers.NFCeEmitHandler(focus).handle(message=directive, ctx={})


def _confirm_directive(order) -> Directive | None:
    return Directive.objects.filter(topic=CONFIRM_TOPIC, payload__order_ref=order.ref).first()


def _route(monkeypatch, focus) -> None:
    """O registro só conhece a conferência, ligada à Focus do teste."""
    handler = fiscal_handlers.NFCeContingencyCheckHandler(focus)
    monkeypatch.setattr(
        registry, "get_directive_handler", lambda topic: handler if topic == CONFIRM_TOPIC else None,
    )


def _run_once(directive) -> Directive:
    Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now() - timedelta(seconds=1))
    directive.refresh_from_db()
    dispatch._process_directive(directive)
    directive.refresh_from_db()
    return directive


def _alerts(order):
    return OperatorAlert.objects.filter(type="fiscal_contingency_unconfirmed", order_ref=order.ref)


def test_focus_em_contingencia_nao_efetivada_nao_e_autorizada_comum():
    pending = fiscal_focusnfe._document_result(_focus(efetivada=False, data_emissao="2026-12-15T14:00:00-03:00"))
    done = fiscal_focusnfe._document_result(_focus(efetivada=True))
    plain = fiscal_focusnfe._document_result(_focus(efetivada=None))

    # A nota existe e tem chave (a bobina sai como contingência), mas o estado diz que falta a SEFAZ.
    assert pending.success and pending.access_key
    assert pending.status == "contingency"
    # Sem Autorização de Uso ainda: a hora da emissão não vira a da autorização.
    assert pending.authorization_date is None
    assert done.status == "authorized"
    assert plain.status == "authorized"


def test_emissao_em_contingencia_fica_pendente_no_pedido_e_e_conferida_pela_mesma_ref(clock, order, monkeypatch):
    focus = _Focus(_focus(efetivada=False))
    _emit(order, focus)

    order.refresh_from_db()
    document = fiscal_documents.document_for(order.ref)
    # A nota segue gravada pela chave: a bobina da contingência (DEV-2026-1243) não muda.
    assert document is not None and document.access_key == access_key_for(REF)
    assert order.data.get("fiscal_contingency", {}).get("since"), "a contingência não ficou pendente no pedido"
    directive = _confirm_directive(order)
    assert directive is not None, "ninguém confere a efetivação da nota em contingência"
    assert directive.status == "queued"

    _route(monkeypatch, focus)
    directive = _run_once(directive)

    assert focus.queried == [order.ref]
    # Antes do corte, ainda sem efetivar: confere de novo, sem aviso.
    assert directive.status == "queued"
    assert not _alerts(order).exists()


def test_sem_efetivar_ate_as_20h_o_gerente_e_avisado_e_a_efetivacao_limpa(clock, order, monkeypatch):
    focus = _Focus(_focus(efetivada=False))
    _emit(order, focus)
    directive = _confirm_directive(order)
    assert directive is not None, "ninguém confere a efetivação da nota em contingência"
    _route(monkeypatch, focus)

    clock(19, 59)
    directive = _run_once(directive)
    assert not _alerts(order).exists()

    clock(20, 1)
    directive = _run_once(directive)
    alert = _alerts(order).get()
    assert alert.severity == "critical"
    assert "ainda não a autorizou" in alert.message
    assert "16/12 às 14h" in alert.message, "o aviso não diz até quando a nota tem de ser autorizada"
    assert "chame o contador" in alert.message
    assert directive.status == "queued", "depois do aviso a conferência continua"

    clock(20, 30)
    directive = _run_once(directive)
    assert _alerts(order).count() == 1, "o mesmo aviso repetiu a cada conferência"
    focus.response = {**_focus(efetivada=True), "chave_nfe": None}
    assert _run_once(directive).status == "queued", "a resposta sem chave encerrou a conferência"
    focus.response = _focus(efetivada=True)
    assert _run_once(directive).status == "queued", "a resposta sem protocolo nem hora encerrou a conferência"

    focus.response = _focus(efetivada=True, protocolo="141260000000888", data_autorizacao="2026-12-15T20:50:00-03:00")
    clock(21, 0)
    directive = _run_once(directive)

    order.refresh_from_db()
    assert directive.status == "done"
    # A autorização posterior chega ao documento, e o prazo de cancelamento se mede dela.
    document = fiscal_documents.document_for(order.ref)
    assert document.protocol_number == "141260000000888"
    assert document.authorized_at is not None, "a efetivação não gravou a hora da Autorização de Uso"
    window = timedelta(minutes=fiscal.cancellation_window_minutes())
    assert fiscal.cancellation_path(order)["deadline"] == document.authorized_at + window
    assert "fiscal_contingency" not in order.data
    assert _alerts(order).get().resolved_at is not None, "a nota efetivou e o aviso ficou aberto"


def test_o_corte_e_da_loja(clock, order, monkeypatch):
    Shop.objects.create(name="Loja", defaults={"fiscal": {"contingency_cutoff": "17:30"}})
    focus = _Focus(_focus(efetivada=False))
    _emit(order, focus)
    directive = _confirm_directive(order)
    assert directive is not None, "ninguém confere a efetivação da nota em contingência"
    _route(monkeypatch, focus)

    clock(17, 31)
    _run_once(directive)

    assert _alerts(order).exists(), "o corte configurado na loja não valeu"


def test_sefaz_recusou_a_contingencia_avisa_na_hora(clock, order):
    focus = _Focus(_focus(efetivada=False))
    _emit(order, focus)
    directive = _confirm_directive(order)
    assert directive is not None, "ninguém confere a efetivação da nota em contingência"

    focus.response = _focus(
        efetivada=None, status="erro_autorizacao", status_sefaz="539", mensagem_sefaz="Duplicidade de NF-e",
    )
    clock(15, 0)
    from shopman.shop.handlers.fiscal import NFCeContingencyCheckHandler

    with pytest.raises(DirectiveTerminalError):
        NFCeContingencyCheckHandler(focus).handle(message=directive, ctx={})

    assert focus.queried == [order.ref]
    alert = _alerts(order).get()
    assert alert.severity == "critical"
    assert "não autorizou" in alert.message and "Duplicidade de NF-e" in alert.message
    order.refresh_from_db()
    assert order.data.get("fiscal_contingency"), "a nota recusada não está regularizada: a pendência fica"


def test_queda_entre_a_chave_e_a_pendencia_nao_perde_a_conferencia(clock, order, monkeypatch):
    from shopman.shop import directives

    real = directives.create_deduped
    calls = {"n": 0}

    def falls_once(topic, **kwargs):
        if topic == CONFIRM_TOPIC:
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("o processo caiu depois de gravar a chave")
        return real(topic, **kwargs)

    monkeypatch.setattr(directives, "create_deduped", falls_once)
    focus = _Focus(_focus(efetivada=False))
    fell = False
    try:
        _emit(order, focus)
    except RuntimeError:
        fell = True
    assert fell, "a emissão em contingência não tentou pôr a conferência na fila"

    _emit(order, focus)

    order.refresh_from_db()
    assert order.data.get("fiscal_contingency"), "o reenvio achou a chave e esqueceu a contingência"
    assert _confirm_directive(order) is not None


def test_recusa_depois_do_aviso_do_corte_deixa_um_aviso_so(clock, order, monkeypatch):
    focus = _Focus(_focus(efetivada=False))
    _emit(order, focus)
    directive = _confirm_directive(order)
    assert directive is not None, "ninguém confere a efetivação da nota em contingência"
    _route(monkeypatch, focus)

    clock(20, 5)
    directive = _run_once(directive)
    focus.response = _focus(
        efetivada=None, status="erro_autorizacao", status_sefaz="539", mensagem_sefaz="Duplicidade de NF-e",
    )
    clock(21, 0)
    _run_once(directive)

    open_alerts = _alerts(order).filter(resolved_at__isnull=True)
    assert open_alerts.count() == 1
    assert "não autorizou" in open_alerts.get().message
