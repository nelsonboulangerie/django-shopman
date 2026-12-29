"""``fiscal_emit``: ensaio de emissão, nunca nota de verdade.

Laudo 23/10 (F4): o comando marca a intenção fiscal à força e roda o handler
fora da fila. Contra a Focus de produção ele emitia NFC-e com valor fiscal.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from shopman.fiscalman.contracts import FiscalDocumentResult
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order

from shopman.backstage.services.orders import requeue_fiscal_emission
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers.fiscal import NFCeContingencyCheckHandler, NFCeEmitHandler
from shopman.shop.services import fiscal_contingency
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db
KEY = access_key_for("ENSAIO")


class ProductionBackend:
    is_homologation = False

    def emit(self, **kwargs):
        raise AssertionError("fiscal_emit emitiu contra produção")


class UndeclaredBackend:
    """Backend que não diz o ambiente conta como produção (falha fechado)."""

    def emit(self, **kwargs):
        raise AssertionError("fiscal_emit emitiu sem ambiente declarado")


class HomologationBackend(ProductionBackend):
    is_homologation = True


@pytest.fixture
def use_backend(settings):
    def _use(name):
        settings.SHOPMAN_FISCAL_ADAPTER = f"shopman.shop.tests.test_fiscal_emit_command.{name}"
        fiscal_pool.reset()

    yield _use
    fiscal_pool.reset()


@pytest.mark.parametrize("backend", ["ProductionBackend", "UndeclaredBackend"])
def test_refuses_to_run_outside_homologation(use_backend, backend):
    use_backend(backend)
    Order.objects.create(ref="QUALQUER", status="completed", total_q=1200)

    with pytest.raises(CommandError, match="não está em homologação"):
        call_command("fiscal_emit", "--order", "QUALQUER")


def test_homologation_backend_passes_the_guard(use_backend):
    use_backend("HomologationBackend")

    # Passou da trava: para adiante, no pedido que não existe.
    with pytest.raises(CommandError, match="não encontrado"):
        call_command("fiscal_emit", "--order", "INEXISTENTE")


def _emissor(*, homologacao=True, **answer):
    calls = []

    def emit(*, reference, **note):
        calls.append(reference)
        return FiscalDocumentResult(**{"success": True, "status": "authorized", "access_key": KEY, **answer})
    return SimpleNamespace(is_homologation=homologacao, calls=calls, emit=emit, query_status=emit)


@pytest.fixture
def ensaio(monkeypatch):
    monkeypatch.setattr(fiscal_pool, "_backends", [_emissor()])
    return Order.objects.create(ref="ENSAIO", status="completed", total_q=1200, data={"payment": {"method": "cash", "amount_q": 1200}})


def _roda(capsys) -> str:
    try:
        call_command("fiscal_emit", "--order", "ENSAIO")
    except CommandError as exc:
        return f"ERRO {exc}"
    return capsys.readouterr().out


def _worker(monkeypatch, handler) -> None:
    monkeypatch.setitem(registry._registry._directive_handlers, handler.topic, handler)
    call_command("process_directives", topics=[handler.topic], verbosity=0)


def test_reprocess_com_emissor_de_producao_nunca_o_chama(ensaio, monkeypatch, capsys):
    producao = _emissor(homologacao=False)
    assert "Nota pedida" in _roda(capsys)
    _worker(monkeypatch, NFCeEmitHandler(producao))
    assert "não está em homologação" in _roda(capsys)
    requeue_fiscal_emission(ensaio, actor="operador")
    _worker(monkeypatch, NFCeEmitHandler(producao))
    assert (producao.calls, Directive.objects.get(topic="fiscal.emit_nfce").status) == ([], "failed")


def test_historico_a_nota_que_o_worker_grava_no_meio_nao_se_perde(ensaio, monkeypatch, capsys):
    def lido_antes_da_nota(self, *args):
        authorized_note(ensaio, access_key=KEY)
        fiscal_contingency.mark_pending(Order.objects.get(pk=ensaio.pk))
        return ensaio
    monkeypatch.setattr("shopman.shop.management.commands.fiscal_emit.Command._pick_order", lido_antes_da_nota)
    assert "em contingência" in _roda(capsys)
    ensaio.refresh_from_db()
    assert fiscal_contingency.pending(ensaio) and not Directive.objects.filter(topic="fiscal.emit_nfce").exists()


def test_recusada_na_conferencia_mostra_o_motivo_gravado(ensaio, monkeypatch, capsys):
    _roda(capsys)
    _worker(monkeypatch, NFCeEmitHandler(_emissor(status="contingency")))
    recusa = _emissor(success=False, error_code="focus_nfe_http_400", error_message="NCM inválido")
    _worker(monkeypatch, NFCeContingencyCheckHandler(recusa))
    out = _roda(capsys)
    assert "NCM inválido" in out and "se vê no Gestor" in out and "Autorizada" not in out


def test_com_nota_mostra_a_nota_mesmo_em_producao(ensaio, monkeypatch, capsys):
    monkeypatch.setattr(fiscal_pool, "_backends", [ProductionBackend()])
    authorized_note(ensaio, access_key=KEY)
    out = _roda(capsys)
    assert KEY in out and "Autorizada" in out and not Directive.objects.exists()
