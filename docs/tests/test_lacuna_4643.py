"""Aceite da lacuna #4643: o aceite da ficha DEV-2026-279 cobre os três leitores da nota.

A auditoria do PR #4588 mediu três buracos no aceite da Tarefa 3: o pedido devolvido com documento e sem
espelho não estava no caso da nota de estorno; a chave torta da migração só aparecia no contrato, não no
aceite; e nenhum caso conferia o valor do payload do PrintJob. No main de antes este teste falha por
assertion, porque o parágrafo de testes da ficha só cita a chave vazia e o cancelamento do pedido
desfeito. No PR ele passa, com os três casos escritos e os testes que os exercem no arquivo da ficha.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

FICHA = Path(__file__).resolve().parents[2] / "docs/frentes/DEV-2026-279.md"


def _texto() -> str:
    return FICHA.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _testes_da_tarefa_3(texto: str) -> str:
    inicio = texto.index("- Testes: os listados no `pode_tocar`")
    fim = texto.index("### Tarefa 4", inicio)
    return texto[inicio:fim]


def test_o_pedido_devolvido_entra_no_aceite_da_nota_de_estorno():
    testes = _testes_da_tarefa_3(_texto())
    clausula = re.search(
        r"(?:pedido devolvido|pedido que voltou|`returned`).{0,400}?abre a nota de estorno por `fiscal.cancel`",
        testes,
        re.S,
    )

    assert clausula, "a ficha não promete que o pedido devolvido abre a nota de estorno"
    assert "não" not in clausula.group(0), clausula.group(0)
    assert "fiscal.cancel" in clausula.group(0)
    assert "docs/tests/test_lacuna_4643.py" in testes


def test_a_chave_torta_entra_no_aceite_da_migracao():
    testes = _testes_da_tarefa_3(_texto())
    clausula = re.search(
        r"(?<!não )ignora[^.\n]{0,160}chave vazia[^.\n]{0,160}chave torta[^.\n]{0,40}NFe123",
        testes,
    )

    assert clausula, "a ficha não manda ignorar a chave vazia e a torta NFe123"
    assert "não" not in clausula.group(0)


def test_o_payload_do_printjob_confere_o_valor_da_chave():
    testes = _testes_da_tarefa_3(_texto())
    clausula = re.search(
        r"payload.{0,240}chave do documento.{0,80}job\.document\[\"nfce_access_key\"\]",
        testes,
        re.S,
    )

    assert clausula, "a ficha não manda o payload do PrintJob carregar a chave do documento"
    assert "não" not in clausula.group(0)


def test_a_prova_do_printjob_le_a_chave_do_documento():
    provas = _cabecalho(_texto())["provas"]
    printjob = next((prova for prova in provas if "fiscal.note(order)" in prova["comando"]), None)

    assert printjob is not None, "a prova do PrintJob não lê fiscal.note(order)"
    assert 'getattr(note, "number", "")' in printjob["comando"]


# Os três casos de comportamento da lacuna. Ficam neste aceite para o PR ser só de docs; o código já
# os resolve desde o #4706, e o que a #4643 pede é o aceite que os nomeia e os trava.


class _Dest:
    terminal = None


@pytest.mark.django_db
def test_a_returned_order_with_only_the_document_opens_the_return_note(monkeypatch):
    import datetime

    from django.utils import timezone
    from shopman.orderman.models import Order

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.fiscal import fiscal_pool
    from shopman.shop.models import Channel
    from shopman.shop.services import fiscal
    from shopman.shop.tests.fiscal_document_support import authorized_note

    monkeypatch.setattr(fiscal_pool, "get_backend", lambda *a, **k: object())

    Channel.objects.get_or_create(ref="pdv", defaults={"name": "PDV"})
    order = Order.objects.create(
        ref="DEV-4643-ESTORNO", channel_ref="pdv", status=Order.Status.RETURNED, total_q=100, data={},
    )
    authorized_note(
        order,
        access_key="4" * 44,
        authorized_at=(timezone.now() - datetime.timedelta(minutes=5)).isoformat(),
    )
    order.refresh_from_db()
    assert (order.data or {}).get("nfce_access_key") is None

    fiscal.cancel(order)

    order.refresh_from_db()
    assert order.data[fiscal.RETURN_NOTES_KEY]
    assert OperatorAlert.objects.filter(
        type=fiscal.RETURN_NOTE_ALERT_TYPE, order_ref=order.ref,
    ).exists()


@pytest.mark.django_db
def test_a_crooked_key_never_aborts_the_migration():
    import importlib

    from django.apps import apps
    from shopman.fiscalman.models import FiscalDocument
    from shopman.orderman.models import Order

    from shopman.shop.models import Channel

    Channel.objects.get_or_create(ref="pdv", defaults={"name": "PDV"})
    Order.objects.create(
        ref="DEV-4643-TORTA", channel_ref="pdv", status=Order.Status.COMPLETED, total_q=100,
        data={"nfce_access_key": "NFe123", "nfce_status": "authorized"},
    )

    migration = importlib.import_module("shopman.shop.migrations.0150_nota_do_pedido_no_documento_fiscal")
    migration.copy_notes(apps, None)

    assert not FiscalDocument.objects.filter(reference="DEV-4643-TORTA").exists()


@pytest.mark.django_db
def test_the_print_job_payload_carries_the_document_key():
    from django.utils import timezone
    from shopman.orderman.models import Order

    from shopman.backstage.services import order_danfe
    from shopman.shop.models import Channel
    from shopman.shop.tests.fiscal_document_support import authorized_note

    Channel.objects.get_or_create(ref="pdv", defaults={"name": "PDV"})
    order = Order.objects.create(
        ref="DEV-4643-PAYLOAD", channel_ref="pdv", status=Order.Status.DISPATCHED, total_q=100, data={},
    )
    authorized_note(order, access_key="5" * 44, authorized_at=timezone.now().isoformat())
    order.refresh_from_db()
    assert (order.data or {}).get("nfce_access_key") is None

    job = order_danfe._create_job(order, _Dest(), payload=b"x", reprint=False)

    assert job.document["nfce_access_key"] == "5" * 44
