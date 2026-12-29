"""``fiscal_emit``: ensaio de emissão, nunca nota de verdade.

Laudo 23/10 (F4): o comando marca a intenção fiscal à força. Contra a Focus de
produção ele emitia NFC-e com valor fiscal. Ele pede a nota e espera: quem chama o
emissor e escreve na tarefa é o worker (DEV-2026-2011).
"""

from __future__ import annotations

from itertools import count
from types import SimpleNamespace

import pytest
from django.core.management import CommandError, call_command
from shopman.fiscalman.contracts import FiscalDocumentResult
from shopman.orderman import registry
from shopman.orderman.models import Directive, Order

from shopman.backstage.models import OperatorAlert
from shopman.shop import lifecycle
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.handlers.fiscal import NFCeEmitHandler
from shopman.shop.management.commands import fiscal_emit
from shopman.shop.models import Channel
from shopman.shop.services import fiscal
from shopman.shop.tests.fiscal_document_support import access_key_for, authorized_note

pytestmark = pytest.mark.django_db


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

    with pytest.raises(CommandError, match="não está em homologação"):
        call_command("fiscal_emit", "--order", "QUALQUER")


def test_homologation_backend_passes_the_guard(use_backend):
    use_backend("HomologationBackend")

    # Passou da trava: para adiante, no pedido que não existe.
    with pytest.raises(CommandError, match="não encontrado"):
        call_command("fiscal_emit", "--order", "INEXISTENTE")


class Ensaio(HomologationBackend):
    """O emissor da homologação. ``no_ar``: o worker passa a cada espera do comando, e só ele pode chamá-lo."""

    def __init__(self):
        self.no_ar, self.no_worker, self.answer, self.stray, self.states = True, False, {}, [], []

    def passa(self, seconds=0):
        if self.no_ar:
            self.no_worker = True
            call_command("process_directives", topics=["fiscal.emit_nfce"], verbosity=0)
            self.no_worker = False

    def emit(self, *, reference, **note):
        self.stray += [] if self.no_worker else [reference]
        self.states += Directive.objects.filter(topic="fiscal.emit_nfce").order_by("pk").values_list("status", flat=True)
        return FiscalDocumentResult(**{"success": True, "status": "authorized", "access_key": access_key_for(reference), **self.answer})


@pytest.fixture
def ensaio(monkeypatch):
    backend = Ensaio()
    monkeypatch.setattr(fiscal_pool, "_backends", [backend])
    monkeypatch.setitem(registry._registry._directive_handlers, "fiscal.emit_nfce", NFCeEmitHandler(backend))
    monkeypatch.setattr(fiscal_emit, "time", SimpleNamespace(monotonic=count(step=25).__next__, sleep=backend.passa), raising=False)
    monkeypatch.setattr(lifecycle, "_payment_is_captured", lambda order: True)
    Channel.objects.create(ref="pdv", name="PDV")
    data = {"origin_channel": "pos", "payment": {"method": "cash", "amount_q": 1200}}
    backend.order = Order.objects.create(ref="ENSAIO", channel_ref="pdv", status="completed", total_q=1200, data=data)
    return backend


def _roda(capsys) -> str:
    """O que a pessoa lê: a saída, ou o motivo do erro."""
    try:
        call_command("fiscal_emit", "--order", "ENSAIO")
    except Exception as exc:  # noqa: BLE001  (o código de antes deixava escapar a exceção do handler)
        return f"ERRO {exc}"
    return capsys.readouterr().out


def _tarefas() -> list:
    return list(Directive.objects.order_by("pk").values_list("topic", "status", "attempts", "last_error"))


def test_a_nota_e_emitida_pelo_worker_com_a_tarefa_em_andamento(ensaio, capsys):
    """Em andamento, e não ``failed``: "Reprocessar NFC-e" não a pega no meio do ensaio."""
    assert "NFC-e autorizada" in _roda(capsys)
    assert (ensaio.stray, ensaio.states) == ([], ["running"])
    assert _tarefas() == [("fiscal.emit_nfce", "done", 1, "")]


def test_a_contingencia_e_dita_e_a_conferencia_segue_na_fila(ensaio, capsys):
    ensaio.answer = {"status": "contingency"}
    out = _roda(capsys)
    assert "em contingência" in out and "autoriza" not in out
    assert ("fiscal.confirm_contingency", "queued", 0, "") in _tarefas()


def test_o_pedido_com_nota_mostra_a_nota_e_nao_mexe_na_historia(ensaio, capsys):
    payload = fiscal.build_emission_payload(ensaio.order)
    Directive.objects.create(topic="fiscal.emit_nfce", payload=payload, status="failed", attempts=8, last_error="recusa")
    authorized_note(ensaio.order, access_key=access_key_for("ENSAIO"))
    before = list(Order.objects.values()), list(Directive.objects.values())
    assert access_key_for("ENSAIO") in _roda(capsys)
    assert (list(Order.objects.values()), list(Directive.objects.values())) == before


def test_a_recusa_sai_com_o_motivo_e_a_tarefa_termina(ensaio, capsys):
    ensaio.answer = {"success": False, "access_key": "", "error_code": "focus_nfe_http_400", "error_message": "NCM inválido"}
    out = _roda(capsys)
    assert out.startswith("ERRO") and "NCM inválido" in out
    assert [task[:3] for task in _tarefas()] == [("fiscal.emit_nfce", "failed", 1)]


def test_sem_worker_o_comando_diz_e_nao_emite(ensaio, capsys):
    ensaio.no_ar = False
    assert "suba o directive-worker" in _roda(capsys)
    assert (ensaio.stray, _tarefas()) == ([], [("fiscal.emit_nfce", "queued", 0, "")])


def test_o_worker_com_emissor_de_producao_recusa_o_ensaio_sem_chamar_o_emissor(ensaio, monkeypatch, capsys):
    producao = NFCeEmitHandler(ProductionBackend())
    monkeypatch.setitem(registry._registry._directive_handlers, "fiscal.emit_nfce", producao)
    assert "não está em homologação" in _roda(capsys)
    assert [task[:3] for task in _tarefas()] == [("fiscal.emit_nfce", "failed", 1)]
    assert not OperatorAlert.objects.filter(type="fiscal_emit_failed").exists()
