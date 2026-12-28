"""O pedido com mais de 50 etiquetas sai inteiro, em vários trabalhos, na ordem da pesagem (DEV-2026-1980)."""

from __future__ import annotations

import itertools
from datetime import date
from decimal import Decimal

import pytest
from django.contrib.auth import get_user_model
from shopman.cashman.models import Terminal
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem

from shopman.backstage.models import PrintAgentCredential
from shopman.backstage.projections.production import build_production_weighing
from shopman.backstage.services import print_jobs

pytestmark = pytest.mark.django_db

INSUMOS = [f"INSUMO-{order:02d}" for order in range(1, 69)]
_keys = (f"gesto-{order}" for order in itertools.count())


class Balcao:
    """A preparadora toca em imprimir; o agente da impressora busca o papel e responde."""

    def __init__(self):
        printer = {"enabled": True, "adapter": "relay", "role": "preparation", "columns": 48}
        terminal = Terminal.objects.create(ref="prep-printer", metadata={"hardware": {"printer": printer}})
        self.credential, _bearer = PrintAgentCredential.issue(terminal=terminal)
        self.actor = get_user_model().objects.create_superuser("forneiro", "f@example.com", "pw")
        self.agent()  # o agente se apresenta

    def print_all(self, transport="relay"):
        projection = build_production_weighing(selected_date=date.today())
        try:
            return print_jobs.create_job(
                projection=projection, mode="blind", transport=transport, actor=self.actor,
                ticket_refs=[ticket.ticket_ref for ticket in projection.tickets], station_ref="prep-printer",
                source_revision="sha256:pesagem:x", idempotency_key=next(_keys),
            )  # fmt: skip
        except print_jobs.PrintJobError as error:
            raise AssertionError(f"o pedido foi recusado: {error.message}") from error

    def agent(self, status="spooled"):
        """Os insumos do papel que o agente pegou, ou ``None`` com a fila vazia."""
        claimed = print_jobs.claim_next_job(credential=self.credential, telemetry={})
        if claimed is None:
            return None
        job, _attempt, lease = claimed
        print_jobs.acknowledge_job(
            credential=self.credential, job_ref=job.ref, status=status, spooler_job_id="42", detail="",
            payload_sha256=job.payload_sha256, lease_token=lease, telemetry={},
        )  # fmt: skip
        return [label["ingredients"][0]["sku"] for label in job.document["tickets"]]

    def screen(self, job):
        return print_jobs.job_data(print_jobs.current_job(job))

    def confirm(self, job, result="confirmed"):
        current = print_jobs.current_job(job)
        print_jobs.confirm_job(job=current, actor=self.actor, result=result, detail="", idempotency_key=next(_keys))


@pytest.fixture
def balcao():
    recipe = Recipe.objects.create(ref="massa", name="Massa", output_sku="MASSA", batch_size=Decimal("1"))
    for order, sku in enumerate(INSUMOS):
        RecipeItem.objects.create(recipe=recipe, input_sku=sku, quantity=Decimal("0.1"), unit="kg", sort_order=order)
    craft.plan(recipe, Decimal("1"), date=date.today())
    return Balcao()


def test_um_gesto_manda_todas_na_ordem_da_pesagem(balcao):
    job = balcao.print_all()
    assert "Etiquetas 1 a 50 de 68" in balcao.screen(job)["message"]

    assert [balcao.agent(), balcao.agent(), balcao.agent()] == [INSUMOS[:50], INSUMOS[50:], None]
    balcao.confirm(job)
    assert (balcao.screen(job)["label_count"], balcao.screen(job)["can_confirm"]) == (18, True)
    balcao.confirm(job)
    assert balcao.screen(job)["status"] == "confirmed"


def test_falha_para_o_pedido_diz_quantas_sairam_e_continua_do_ponto(balcao):
    job = balcao.print_all()
    balcao.agent()
    balcao.agent(status="failed")

    assert balcao.agent() is None
    shown = balcao.screen(job)
    assert "50 de 68 etiquetas já foram para a impressora. Tente de novo para continuar da etiqueta 51" in shown["message"]
    print_jobs.retry_job(job=print_jobs.current_job(job), actor=balcao.actor, idempotency_key=next(_keys))
    assert [balcao.agent(), balcao.agent()] == [INSUMOS[50:], None]


def test_neste_dispositivo_o_proximo_vem_depois_do_anterior(balcao):
    job = balcao.print_all(transport="browser")
    print_jobs.record_browser_result(job=job, actor=balcao.actor, result="agent_spooled", idempotency_key=next(_keys))

    assert (balcao.screen(job)["status"], balcao.screen(job)["label_count"]) == ("prepared", 18)
