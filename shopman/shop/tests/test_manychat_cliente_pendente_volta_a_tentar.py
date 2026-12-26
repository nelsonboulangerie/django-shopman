"""O cliente pendente no ManyChat volta a tentar o WhatsApp, sem atrasar o aviso (DEV-2026-1712)."""

from __future__ import annotations

from datetime import timedelta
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


def run(directive):
    registry.get_directive_handler(TOPIC).handle(message=directive, ctx={})
    Directive.objects.filter(pk=directive.pk).update(status="done")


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
    assert notify() is True and provider.sent == [77]


def test_o_contato_que_agora_aparece_na_busca_nao_e_criado_de_novo(provider, customer):
    notify()
    provider.found_id = 88
    assert len(retries()) == 1
    run(retries()[0])

    assert provider.calls == ["lookup"] and not marked(customer)
    assert notify() is True and provider.sent == [88]


def test_recusado_de_novo_nao_repete_no_mesmo_dia_e_tenta_no_outro(provider, customer):
    notify()
    assert len(retries()) == 1
    from shopman.shop.services import manychat_retry

    assert manychat_retry.retry("C1") == "refused"
    Directive.objects.filter(topic=TOPIC).update(status="done")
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
    assert notify() is True and provider.sent == [555]
    assert provider.calls == [] and retries() == []


def test_campanha_e_telefone_sem_cadastro_nao_agendam(provider, customer):
    from shopman.shop.services import manychat_marketing_safety

    with patch.object(manychat_marketing_safety, "recipient_refusal", return_value=None):
        notify("announcement_published")
    Customer.objects.filter(pk=customer.pk).delete()
    notify()
    assert retries() == []
