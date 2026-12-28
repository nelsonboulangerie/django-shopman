"""O pedido com mais de 50 etiquetas sai inteiro, em vários trabalhos, na ordem da pesagem (DEV-2026-1980)."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework.test import APIClient
from shopman.cashman.models import Terminal
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.backstage import station_trust
from shopman.backstage.models import PrintAgentCredential, PrintJob
from shopman.backstage.services import print_jobs

pytestmark = pytest.mark.django_db

LABELS = 68
_keys = itertools.count()


@pytest.fixture
def printer(monkeypatch):
    terminal = Terminal.objects.create(
        ref="prep-printer",
        label="Preparação",
        metadata={"hardware": {"printer": {"enabled": True, "adapter": "relay", "role": "preparation", "columns": 48}}},
    )
    credential, _bearer = PrintAgentCredential.issue(terminal=terminal)
    print_jobs.claim_next_job(credential=credential, telemetry={})
    monkeypatch.setattr(station_trust, "station_ref", lambda request: terminal.ref)
    return credential


@pytest.fixture
def client():
    client = APIClient()
    client.force_authenticate(get_user_model().objects.create_superuser("forneiro", "f@example.com", "pw"))
    return client


@pytest.fixture
def dia_comum():
    recipe = Recipe.objects.create(
        ref="massa-grande", name="Massa grande", output_sku="MASSA-GRANDE", batch_size=Decimal("1")
    )
    for order in range(1, LABELS + 1):
        RecipeItem.objects.create(
            recipe=recipe, input_sku=f"INSUMO-{order:02d}", quantity=Decimal("0.100"), unit="kg", sort_order=order
        )
    craft.plan(recipe, Decimal("1"), date=date.today())
    return recipe


def _press_print(client, *, transport):
    """O gesto inteiro: a tela lida agora e o botão tocado uma vez, com chave nova."""
    projection = client.get(reverse("api-backstage-production-weighing")).json()["weighing"]
    action = next(item for item in projection["actions"] if item["kind"] == "print_labels")
    return client.post(
        action["href"],
        {
            "selected_date": projection["selected_date"],
            "position": projection["selected_position_ref"],
            "base_recipe": projection["selected_base_recipe"],
            "mode": "blind",
            "transport": transport,
            "ticket_refs": [ticket["ticket_ref"] for ticket in projection["tickets"]],
            "idempotency_key": f"gesto-{next(_keys)}",
            "projection_generated_at": projection["generated_at"],
            "source_revision": projection["source_revision"],
            "fresh_until": projection["fresh_until"],
            "contract_version": projection["contract_version"],
            "action_ref": action["ref"],
            "action_proof": action["proof"],
        },
        format="json",
    )


def _act(client, job, action, **body):
    body["idempotency_key"] = f"acao-{next(_keys)}"
    response = client.post(
        f"/api/v1/backstage/production/weighing/print-jobs/{job['ref']}/{action}/", body, format="json"
    )
    assert response.status_code == 200, response.json()
    return response.json()["print_job"]


def _read(client, job):
    return client.get(f"/api/v1/backstage/production/weighing/print-jobs/{job['ref']}/").json()["print_job"]


def _skus(document):
    return [ingredient["sku"] for ticket in document["tickets"] for ingredient in ticket["ingredients"]]


def _agent(credential, status="spooled"):
    """O agente busca o próximo trabalho e responde; devolve os insumos do papel, ou None sem nada na fila."""
    claimed = print_jobs.claim_next_job(credential=credential, telemetry={})
    if claimed is None:
        return None
    job, _attempt, lease = claimed
    print_jobs.acknowledge_job(
        credential=credential,
        job_ref=job.ref,
        status=status,
        spooler_job_id="42",
        detail="",
        payload_sha256=job.payload_sha256,
        lease_token=lease,
        telemetry={},
    )
    return _skus(job.document)


def test_um_gesto_manda_todas_na_ordem_da_pesagem(client, printer, dia_comum):
    response = _press_print(client, transport="relay")
    assert response.status_code == 201, response.json()
    job = response.json()["print_job"]
    assert "Etiquetas 1 a 50 de 68" in job["message"]

    first, second = _agent(printer), _agent(printer)

    assert (len(first), len(second)) == (50, 18)
    assert first + second == [f"INSUMO-{order:02d}" for order in range(1, LABELS + 1)]
    assert _agent(printer) is None
    # A confirmação do papel é de cada trabalho; a tela anda sozinha para o seguinte.
    job = _act(client, _read(client, job), "confirm", result="confirmed")
    assert (job["label_count"], job["can_confirm"]) == (18, True)
    assert _act(client, job, "confirm", result="confirmed")["status"] == "confirmed"


def test_falha_no_meio_diz_quantas_sairam_e_continua_do_ponto(client, printer, dia_comum):
    response = _press_print(client, transport="relay")
    assert response.status_code == 201, response.json()
    _agent(printer)
    _agent(printer, status="failed")

    job = _read(client, response.json()["print_job"])
    assert (job["status"], job["can_retry"]) == ("failed", True)
    assert "50 de 68 etiquetas já foram para a impressora" in job["message"]
    assert "etiqueta 51" in job["message"]

    _act(client, job, "retry")
    assert _agent(printer) == [f"INSUMO-{order:02d}" for order in range(51, LABELS + 1)]
    assert _agent(printer) is None


def test_falha_no_primeiro_nao_adianta_o_segundo(client, printer, dia_comum):
    response = _press_print(client, transport="relay")
    assert response.status_code == 201, response.json()
    _agent(printer, status="failed")

    assert _agent(printer) is None
    assert "0 de 68" in _read(client, response.json()["print_job"])["message"]


def test_repetir_o_gesto_continua_do_ponto_por_outro_caminho_sem_duplicar(client, printer, dia_comum):
    response = _press_print(client, transport="relay")
    assert response.status_code == 201, response.json()
    _agent(printer)
    _agent(printer, status="failed")

    # Fechou o diálogo e tocou em imprimir de novo, agora neste dispositivo.
    again = _press_print(client, transport="browser").json()["print_job"]

    assert again["status"] == "prepared"
    assert _skus(again["print_document"]) == [f"INSUMO-{order:02d}" for order in range(51, LABELS + 1)]
    assert again["payload_b64"]
    assert PrintJob.objects.count() == 2
    assert _agent(printer) is None

    # Pedido inteiro confirmado: um novo gesto é uma impressão nova, como sempre foi.
    job = _act(client, again, "browser-result", result="agent_spooled")
    job = _act(client, job, "confirm", result="confirmed")
    _act(client, job, "confirm", result="confirmed")
    assert _press_print(client, transport="relay").json()["print_job"]["label_count"] == 50
    assert PrintJob.objects.count() == 4


def test_neste_dispositivo_o_proximo_vem_na_resposta_do_anterior(client, printer, dia_comum):
    response = _press_print(client, transport="browser")
    assert response.status_code == 201, response.json()
    first = response.json()["print_job"]

    second = _act(client, first, "browser-result", result="agent_spooled")

    assert (second["status"], second["label_count"]) == ("prepared", 18)
    assert second["ref"] != first["ref"]


def test_papel_incerto_para_o_pedido_e_reimprimir_segue_ate_o_fim(client, printer, dia_comum):
    response = _press_print(client, transport="relay")
    assert response.status_code == 201, response.json()
    _agent(printer, status="uncertain")
    assert _agent(printer) is None

    job = _read(client, response.json()["print_job"])
    assert "confira antes de reimprimir" in job["message"]
    job = _act(client, job, "confirm", result="incomplete")
    assert "Reimprima" in job["message"]
    job = _act(client, job, "reprint", transport="relay")
    assert job["copy_number"] == 2

    assert (len(_agent(printer)), len(_agent(printer))) == (50, 18)


def test_pedido_que_cabe_num_trabalho_nao_muda(client, printer, dia_comum, monkeypatch):
    monkeypatch.setattr(print_jobs, "MAX_LABELS_PER_JOB", LABELS)
    job = _press_print(client, transport="relay").json()["print_job"]

    assert job["label_count"] == LABELS
    assert "batch" not in job["print_document"]
