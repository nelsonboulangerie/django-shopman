"""O relay só diz que o papel seguiu quando ele saiu da fila do sistema (DEV-2026-1823).

O CUPS e o Windows aceitam trabalho com a impressora desligada ou fora da rede. O relay
respondia "entregue" ali, e a Via Cozinha da estação sem tela virava "impresso às 10:42"
com o papel parado na fila: a cozinha não sabia do pedido e ninguém era avisado.
"""

from __future__ import annotations

import base64
import hashlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import counter_agent  # noqa: E402

PAPEL = b"\x1b@2 x Croque\n"


@pytest.fixture
def cozinha(monkeypatch, tmp_path):
    """O relay da impressora da cozinha, com o servidor, o spooler e a fila dublados."""
    monkeypatch.setattr(counter_agent, "probe_queue", lambda queue: {"ok": True, "accepting": True, "reason": ""})
    monkeypatch.setattr(counter_agent, "PRAZO_DA_FILA", 0.0)
    fila = {"presa": True, "perguntas": []}

    def na_fila(queue, job):
        fila["perguntas"].append((queue, job))
        return fila["presa"]

    monkeypatch.setattr(counter_agent, "_trabalho_na_fila", na_fila)
    acks: list[dict] = []
    trabalho = {
        "job_ref": "job-1",
        "attempt": 1,
        "title": "via-cozinha",
        "payload_b64": base64.b64encode(PAPEL).decode(),
        "payload_sha256": hashlib.sha256(PAPEL).hexdigest(),
        "lease_token": "lease-token-de-teste-123456",
    }

    def post(config, path, body):
        if path == counter_agent.RELAY_CLAIM_PATH:
            return 200, trabalho
        acks.append(body)
        return 204, None

    impressora = counter_agent.ExtraPrinter(
        ref="lanches", queue="Cozinha-Lanches", server_url="https://gestor.example", station_ref="lanches",
        agent_id="balcao-lanches", relay_token="token-do-relay-com-folga-suficiente-123456",
    )
    enviados: list[bytes] = []

    def spool(payload, *, queue, title):
        enviados.append(payload)
        return "Cozinha-Lanches-42"

    worker = counter_agent.RelayWorker(
        impressora, journal=counter_agent.RelayJournal(tmp_path / "relay.sqlite3"), post=post, spool=spool,
    )
    return worker, fila, acks, enviados


def test_papel_parado_na_fila_nao_e_entregue(cozinha):
    worker, fila, acks, enviados = cozinha

    assert worker.poll_once() is True

    assert acks[-1]["status"] == "uncertain", "impressora desligada, e o servidor ouviu que o papel seguiu"
    assert "impressora está ligada" in acks[-1]["detail"]
    assert acks[-1]["spooler_job_id"] == "Cozinha-Lanches-42"
    assert fila["perguntas"][0] == ("Cozinha-Lanches", "Cozinha-Lanches-42")
    # O trabalho pode sair quando a impressora voltar: o agente não manda outro sozinho.
    assert worker.poll_once() is True
    assert enviados == [PAPEL]


@pytest.mark.parametrize("presa", [False, None], ids=["saiu da fila", "o sistema não diz"])
def test_papel_que_saiu_ou_sem_resposta_da_fila_segue_como_antes(cozinha, presa):
    worker, fila, acks, _enviados = cozinha
    fila["presa"] = presa

    assert worker.poll_once() is True

    assert acks[-1]["status"] == "spooled"
