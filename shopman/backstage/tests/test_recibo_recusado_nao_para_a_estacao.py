"""O recibo que o servidor já não aceita não segura as próximas impressões da estação (DEV-2026-1827).

O agente de verdade, com o diário em disco, contra a API de verdade: a rede cai depois do papel, o operador
confere o papel e responde na tela, a rede volta. O recibo atrasado é recusado e a fila tem de andar.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import sys
import urllib.error
from datetime import timedelta
from urllib.parse import urlsplit

import pytest
from django.contrib.auth import get_user_model
from django.utils import timezone
from shopman.cashman.models import Terminal

from shopman.backstage.models import PrintAgentCredential, PrintAttempt, PrintJob
from shopman.backstage.projections.pos_agent import AGENT_SOURCE
from shopman.backstage.services import print_jobs

pytestmark = pytest.mark.django_db


def _trabalho(terminal, texto: bytes) -> PrintJob:
    return PrintJob.objects.create(
        kind=PrintJob.Kind.PRODUCTION_WEIGHING,
        transport=PrintJob.Transport.RELAY,
        target_terminal=terminal,
        requested_by_ref="teste",
        source_revision="sha256:teste",
        document={"tickets": []},
        document_sha256=hashlib.sha256(b"documento").hexdigest(),
        payload=texto,
        payload_sha256=hashlib.sha256(texto).hexdigest(),
        payload_size=len(texto),
        label_count=1,
        expires_at=timezone.now() + print_jobs.JOB_LIFETIME,
    )


class _Balcao:
    """O agente do arquivo distribuído; a rede dele é o cliente de teste, com um cabo que se tira."""

    def __init__(self, monkeypatch, client, tmp_path) -> None:
        spec = importlib.util.spec_from_file_location("agente_do_balcao", AGENT_SOURCE)
        self.agente = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, spec.name, self.agente)
        spec.loader.exec_module(self.agente)
        monkeypatch.setattr(self.agente, "probe_queue", lambda queue: {"ok": True})
        monkeypatch.setattr(self.agente.urllib.request, "build_opener", lambda *handlers: self)
        self.terminal = Terminal.objects.create(ref="pdv-main", label="PDV principal")
        self.client, self.diario = client, tmp_path / "relay.sqlite3"
        self.papeis: list[bytes] = []
        self.cai_no_recibo = False
        self.parear()

    def parear(self) -> None:
        self.credencial, segredo = PrintAgentCredential.issue(terminal=self.terminal, label="relay")
        config = self.agente.AgentConfig.from_dict(
            {
                "queue": "TM-T20",
                "token": "t" * 32,
                "server_url": "https://gestor.example",
                "station_ref": "pdv-main",
                "agent_id": "balcao",
                "relay_token": segredo,
            }
        )
        self.worker = self.agente.RelayWorker(
            config, journal=self.agente.RelayJournal(self.diario), spool=self._imprime
        )

    def _imprime(self, payload: bytes, *, queue: str, title: str) -> str:
        self.papeis.append(bytes(payload))
        return f"job-{len(self.papeis)}"

    def open(self, request, timeout):
        caminho = urlsplit(request.full_url).path
        if self.cai_no_recibo and caminho.endswith("/ack/"):
            raise urllib.error.URLError("sem rede")
        resposta = self.client.post(
            caminho,
            request.data,
            content_type="application/json",
            HTTP_AUTHORIZATION=request.get_header("Authorization"),
        )
        if resposta.status_code >= 400:
            raise urllib.error.HTTPError(request.full_url, resposta.status_code, "", {}, io.BytesIO(resposta.content))
        corpo = io.BytesIO(resposta.content)
        corpo.status = resposta.status_code
        return corpo

    def busca(self, vezes: int = 4) -> None:
        for _ in range(vezes):
            try:
                self.worker.poll_once()
            except self.agente.RelayError:
                continue


@pytest.fixture
def balcao(monkeypatch, client, tmp_path):
    return _Balcao(monkeypatch, client, tmp_path)


def _imprime_e_perde_a_rede(balcao) -> PrintJob:
    trabalho = _trabalho(balcao.terminal, b"primeiro")
    balcao.cai_no_recibo = True
    balcao.busca(2)
    balcao.cai_no_recibo = False
    assert balcao.papeis == [b"primeiro"]
    return trabalho


def _operador_responde(trabalho: PrintJob, resultado: str) -> None:
    PrintAttempt.objects.filter(job=trabalho).update(lease_expires_at=timezone.now() - timedelta(seconds=1))
    print_jobs.reconcile_job_state(trabalho)
    ator = get_user_model().objects.create_user("caixa")
    print_jobs.confirm_job(job=trabalho, actor=ator, result=resultado, detail="", idempotency_key="conferi")


@pytest.mark.parametrize("resultado", ["confirmed", "incomplete"])
def test_papel_conferido_na_tela_com_a_rede_fora_nao_para_a_estacao(balcao, resultado):
    trabalho = _imprime_e_perde_a_rede(balcao)
    _operador_responde(trabalho, resultado)
    trabalho.refresh_from_db()
    decidido = trabalho.status

    _trabalho(balcao.terminal, b"segundo")
    balcao.busca()
    assert balcao.papeis == [b"primeiro", b"segundo"], "o recibo recusado parou as impressões da estação"
    trabalho.refresh_from_db()
    assert trabalho.status == decidido, "o recibo atrasado mudou o que o operador respondeu"
    assert balcao.worker.journal.pending_acknowledgements() == []


def test_parear_de_novo_com_recibo_pendente_nao_para_a_estacao(balcao):
    _imprime_e_perde_a_rede(balcao)
    balcao.parear()
    _trabalho(balcao.terminal, b"segundo")
    balcao.busca()
    assert balcao.papeis == [b"primeiro", b"segundo"], "o recibo da credencial anterior parou as impressões"


def test_recibo_que_o_servidor_ainda_aceita_continua_sendo_entregue(balcao):
    trabalho = _imprime_e_perde_a_rede(balcao)
    balcao.busca()
    trabalho.refresh_from_db()
    assert trabalho.status == PrintJob.Status.SPOOLED
    assert balcao.papeis == [b"primeiro"]


def test_recusa_sem_codigo_do_servidor_guarda_o_recibo(balcao, monkeypatch):
    """Um 404 do caminho (deploy, proxy) não é decisão sobre o trabalho: o recibo fica para a próxima."""
    trabalho = _imprime_e_perde_a_rede(balcao)

    def proxy(request, timeout):
        raise urllib.error.HTTPError(request.full_url, 404, "", {}, io.BytesIO(b"<html>"))

    with monkeypatch.context() as desvio:
        desvio.setattr(balcao, "open", proxy)
        balcao.busca(2)
    assert len(balcao.worker.journal.pending_acknowledgements()) == 1
    balcao.busca()
    trabalho.refresh_from_db()
    assert trabalho.status == PrintJob.Status.SPOOLED
