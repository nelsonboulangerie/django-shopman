"""O cliente pendente no ManyChat volta a tentar o WhatsApp, sem atrasar o aviso (DEV-2026-1712)."""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

import pytest
from django.utils import timezone
from shopman.guestman.adapters.auth import ManychatIdentityBridge
from shopman.guestman.contrib.manychat.resolver import (
    ManychatSubscriberResolver,
    _ProviderCreateOutcome,
    _ProviderLookupOutcome,
)
from shopman.guestman.models import Customer
from shopman.orderman import registry
from shopman.orderman.models import Directive

from shopman.shop.adapters import notification_manychat

TOPIC = "manychat.contact_retry"
MARK = "manychat_resolution_pending"
PHONE = "+5543999887766"

#: Todo tipo de aviso que o WhatsApp sabe enviar, e se ele agenda a nova tentativa.
#: Tipo novo no código entra aqui com a decisão, ou o teste do registro reprova.
SCHEDULES_RETRY = {
    "announcement_published": False,  # campanha: uma onda encheria a fila de tentativas
    **dict.fromkeys(
        (
            "access_link", "access_link_site", "access_link_site_phone", "concierge_answer_ready",
            "fiscal_note_ready", "loyalty_earned", "order_accepted", "order_accepted_preorder",
            "order_cancelled", "order_delayed", "order_delivered", "order_dispatched",
            "order_dispatched_courier", "order_item_missing", "order_preparing", "order_ready_delivery",
            "order_ready_pickup", "order_received", "order_received_outside_hours", "order_rejected",
            "order_reschedule_needed", "order_rescheduled", "order_returned", "order_updated",
            "payment_confirmed", "payment_failed", "payment_link_sent", "payment_refunded",
            "payment_reminder", "payment_requested", "payment_requested_card_repayment",
            "phone_confirmation_requested", "preorder_reminder", "production_ready", "purchase_receipt_rejected",
            "purchase_request", "stock_arrived", "waitlist_available", "waitlist_released",
        ),
        True,
    ),
}


def registered_templates() -> set[str]:
    """Os tipos de aviso como o código os declara: os textos e os contratos dos fluxos."""
    from shopman.shop.services import manychat_marketing_safety as safety

    return {
        *notification_manychat.MESSAGE_TEMPLATES,
        *safety.TRANSACTIONAL_FLOW_FIELDS,
        *safety.MARKETING_FLOW_FIELDS,
    }


class Provider:
    """O ManyChat simulado: conta cada chamada e responde o que o teste manda."""

    def __init__(self):
        self.calls: list[str] = []
        self.sent: list[int] = []
        self.created_id: int | None = None
        self.found_id: int | None = None
        self.answers = True

    def lookup(self, phone):
        self.calls.append("lookup")
        return _ProviderLookupOutcome(
            subscriber_id=self.found_id, conclusive_absence=self.answers and self.found_id is None
        )

    def create(self, phone):
        self.calls.append("create")
        return _ProviderCreateOutcome(subscriber_id=self.created_id)


@pytest.fixture(autouse=True)
def dez_da_manha(monkeypatch):
    """O relógio do Django parado às 10h de hoje: a rodada que cruza a meia-noite não muda de dia no meio do teste."""
    momento = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: momento)


@pytest.fixture
def provider(db, monkeypatch, settings):
    fake = Provider()
    settings.MANYCHAT_API_TOKEN = "t"
    settings.SHOPMAN_MANYCHAT = {**settings.SHOPMAN_MANYCHAT, "api_token": "t", "flow_map": {}}
    resolver = ManychatSubscriberResolver
    monkeypatch.setattr(resolver, "_lookup_by_whatsapp_id_custom_field_api", classmethod(lambda cls, phone: None))
    monkeypatch.setattr(resolver, "_mirror_whatsapp_id_custom_field_api", classmethod(lambda cls, pk, phone: True))
    monkeypatch.setattr(resolver, "_lookup_by_phone_api_outcome", classmethod(lambda cls, phone: fake.lookup(phone)))
    monkeypatch.setattr(resolver, "_create_whatsapp_subscriber_outcome", classmethod(lambda cls, p: fake.create(p)))

    def api(endpoint, payload, config):
        fake.sent.append(payload["subscriber_id"])
        return {"success": True}

    monkeypatch.setattr(notification_manychat, "_api_call", api)
    return fake


@pytest.fixture
def customer(provider):
    return Customer.objects.create(ref="C1", first_name="Ana", phone=PHONE, metadata={MARK: True})


def notify(template="order_accepted"):
    return notification_manychat.send(PHONE, template, {"order_ref": "PDV-1", "order_ref_short": "1"})


def retries():
    return list(Directive.objects.filter(topic=TOPIC).order_by("pk"))


def finish(directive, at=None):
    """O que a fila grava quando a tentativa roda."""
    Directive.objects.filter(pk=directive.pk).update(status="done", started_at=at or timezone.now())


def run(directive):
    registry.get_directive_handler(TOPIC).handle(message=directive, ctx={})
    finish(directive)


def marked(customer):
    customer.refresh_from_db()
    return MARK in customer.metadata


def test_o_aviso_segue_na_hora_e_a_tentativa_fica_para_depois(provider, customer):
    assert notify() is False
    assert provider.calls == []  # nenhuma consulta no caminho da venda

    assert len(retries()) == 1
    from shopman.shop.services import manychat_retry

    assert retries()[0].available_at > timezone.now() + manychat_retry.RETRY_DELAY - timedelta(minutes=1)
    assert retries()[0].payload == {"customer_ref": "C1"}


def test_o_provedor_aceita_e_o_aviso_seguinte_sai_pelo_whatsapp(provider, customer):
    notify()
    provider.created_id = 77
    assert len(retries()) == 1
    from shopman.shop.handlers.manychat_retry import ManychatContactRetryHandler

    ManychatContactRetryHandler().handle(message=retries()[0], ctx={})

    assert not marked(customer)
    assert notify()["success"] is True and provider.sent == [77]


def test_o_contato_que_agora_aparece_na_busca_nao_e_criado_de_novo(provider, customer):
    notify()
    provider.found_id = 88
    assert len(retries()) == 1
    run(retries()[0])

    assert provider.calls == ["lookup"] and not marked(customer)
    assert notify()["success"] is True and provider.sent == [88]


def test_recusado_de_novo_nao_repete_no_mesmo_dia_e_tenta_no_outro(provider, customer):
    notify()
    assert len(retries()) == 1
    from shopman.shop.services import manychat_retry

    assert manychat_retry.retry("C1") == "refused"
    finish(retries()[0])
    assert provider.calls.count("create") == 1 and marked(customer)

    assert notify() is False and notify("order_preparing") is False
    assert len(retries()) == 1 and provider.calls.count("create") == 1

    tomorrow = timezone.now() + timedelta(days=1)
    with patch("django.utils.timezone.now", return_value=tomorrow):
        notify()
    assert len(retries()) == 2


def test_sem_resposta_do_provedor_nada_e_criado(provider, customer):
    notify()
    provider.answers = False
    assert len(retries()) == 1
    run(retries()[0])
    assert provider.calls == ["lookup"] and marked(customer)


def test_a_primeira_recusa_ja_agenda_a_tentativa(provider):
    new = Customer.objects.create(ref="C2", first_name="Bia", phone=PHONE)
    assert notify() is False
    assert marked(new) and len(retries()) == 1


def test_conta_em_exclusao_ou_encerrada_nao_ganha_contato(provider, customer):
    notify()
    assert len(retries()) == 1
    Customer.objects.filter(pk=customer.pk).update(metadata={MARK: True, "manychat_erasure_pending": True})
    run(retries()[0])
    Customer.objects.filter(pk=customer.pk).update(metadata={MARK: True}, is_active=False)
    run(retries()[0])
    assert provider.calls == []


@pytest.mark.parametrize("whatsapp_id", ["+5543999887766", "5543999887766", "554399887766"])
def test_o_cliente_que_escreve_ganha_vinculo_mesmo_marcado(provider, customer, whatsapp_id):
    ManychatIdentityBridge().upsert_subscriber({"id": "555", "whatsapp_id": whatsapp_id, "first_name": "Ana"})
    assert Customer.objects.count() == 1
    assert notify()["success"] is True and provider.sent == [555]
    assert provider.calls == [] and retries() == []


def test_todo_tipo_de_aviso_diz_se_agenda():
    assert set(SCHEDULES_RETRY) == registered_templates()


@pytest.mark.parametrize("template", sorted(registered_templates()))
def test_cada_tipo_de_aviso_agenda_ou_nao(provider, customer, template):
    from shopman.shop.services import manychat_marketing_safety

    with patch.object(manychat_marketing_safety, "recipient_refusal", return_value=None):
        assert notify(template) is False
    assert (len(retries()) == 1) is SCHEDULES_RETRY[template]


@pytest.mark.parametrize("ran_at", [(26, 23, 59), (27, 0, 1), None])
def test_o_dia_conta_pela_hora_em_que_a_tentativa_roda(provider, customer, ran_at):
    def at(day, hour, minute):
        return timezone.make_aware(datetime(2026, 12, day, hour, minute))

    with patch("django.utils.timezone.now", return_value=at(26, 23, 58)):
        notify()
    assert len(retries()) == 1
    if ran_at:
        finish(retries()[0], at(*ran_at))
    with patch("django.utils.timezone.now", return_value=at(27, 0, 2)):
        notify()
    # Rodou ainda no dia 26: o dia 27 tem a sua. Rodou no 27, ou segue na fila: não há segunda.
    assert len(retries()) == (2 if ran_at == (26, 23, 59) else 1)


def test_o_dia_e_o_do_fuso_da_loja(provider, customer):
    from zoneinfo import ZoneInfo

    from shopman.shop.models import Shop

    Shop.objects.create(name="Casa de teste", timezone="America/Manaus")

    def at(hour):  # hora de Manaus, uma a menos que a do servidor
        return datetime(2026, 12, 26, hour, 30, tzinfo=ZoneInfo("America/Manaus"))

    with patch("django.utils.timezone.now", return_value=at(12)):
        notify()
    assert len(retries()) == 1
    finish(retries()[0], at(12))
    with patch("django.utils.timezone.now", return_value=at(23)):
        notify()  # em São Paulo já é dia 27; na loja, ainda é 26
    assert len(retries()) == 1


def test_telefone_sem_cadastro_nao_agenda(provider, customer):
    Customer.objects.filter(pk=customer.pk).delete()
    notify()
    assert retries() == []
