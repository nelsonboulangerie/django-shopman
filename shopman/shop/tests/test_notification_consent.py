"""Consentimento × aviso do pedido — os três estados, com DEBUG desligado.

Dois defeitos moravam na mesma função (`_filter_backend_chain`), em direções
opostas, e a suíte não via nenhum dos dois:

1. **O botão que desligava o WhatsApp não desligava o WhatsApp.** Depois de
   filtrar por consentimento, o código fazia `if origin == "whatsapp":
   allowed_channels.add("whatsapp")`. Como o login principal da loja é o link de
   acesso por WhatsApp, todo cliente logado carrega `origin_channel="whatsapp"`
   — então o opt-out gravado pela tela de Preferências era desfeito na linha
   seguinte.

2. **"Avisamos você" era falso para todo cliente novo.** O consentimento só
   nasce em `/conta/preferencias`, desligado nos quatro canais, e o fluxo de
   compra não passa por lá — a cadeia ficava vazia e nem o `order_received`
   saía, enquanto o acompanhamento promete seis vezes que a loja avisa.

Por que a suíte não pegou: os testes vizinhos rodavam com o fallback de console
(`DEBUG=1`), que devolve `["console"]` quando nada é permitido e faz a entrega
"dar certo". Todo teste aqui fixa `settings.DEBUG = False` de propósito.
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from shopman.guestman import ConsentService
from shopman.guestman.models import Customer

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


def _order(**overrides):
    order = MagicMock()
    order.ref = overrides.get("ref", "ORD-CONSENT")
    order.total_q = 5000
    order.status = "new"
    order.channel_ref = overrides.get("channel_ref", "web")
    order.handle_type = overrides.get("handle_type", "phone")
    order.handle_ref = overrides.get("handle_ref", "+5543999001122")
    order.data = overrides.get("data", {})
    order.snapshot = {"items": [], "data": {}}
    return order


def _customer(ref="CLI-CONSENT", phone="+5543999001122"):
    return Customer.objects.create(ref=ref, first_name="Ana", phone=phone)


def _deliver(order, template="order_ready", chain=("manychat",), payload=None):
    """Executa a cadeia com os backends disponíveis e devolve quem foi chamado."""
    from shopman.shop.services import notification as notification_svc

    backend = SimpleNamespace(is_available=lambda: True)
    payload = payload if payload is not None else {"order_ref": order.ref}
    with patch.object(notification_svc, "_resolve_backend_chain", return_value=list(chain)):
        with patch("shopman.shop.notifications.get_backend", return_value=backend):
            with patch.object(
                notification_svc,
                "notify",
                return_value=SimpleNamespace(success=True, error=None),
            ) as mock_notify:
                success, error = notification_svc.deliver_order_notification(
                    order, template, payload
                )
    used = [call.kwargs.get("backend") for call in mock_notify.call_args_list]
    return success, error, used


def test_revogado_vence_a_origem_whatsapp(settings):
    """O defeito medido: opt-out gravado + origin whatsapp continuava mandando."""
    settings.DEBUG = False
    customer = _customer()
    ConsentService.revoke_consent(customer.ref, "whatsapp")

    order = _order(
        data={
            "customer_ref": customer.ref,
            "origin_channel": "whatsapp",
            "customer": {"name": "Ana", "phone": customer.phone},
        }
    )
    payload = {"order_ref": order.ref}
    success, error, used = _deliver(
        order,
        template="order_ready",
        chain=("manychat",),
        payload=payload,
    )

    assert used == [], "o canal revogado voltou pela porta da origem"
    assert success is True
    assert error is None
    assert payload["notification_delivery"]["status"] == "skipped"
    assert payload["notification_delivery"]["reason"] == "customer_opt_out"


def test_revogado_vence_ate_o_handle_manychat(settings):
    """Nem o pedido que nasceu DENTRO do WhatsApp escapa do opt-out."""
    settings.DEBUG = False
    customer = _customer()
    ConsentService.revoke_consent(customer.ref, "whatsapp")

    order = _order(
        handle_type="manychat",
        handle_ref="sub-123",
        data={
            "customer_ref": customer.ref,
            "origin_channel": "whatsapp",
            "customer": {"name": "Ana", "phone": customer.phone},
        },
    )
    _, _, used = _deliver(order, chain=("manychat",))
    assert used == []


def test_opt_out_explicitly_finishes_as_auditable_skip(settings):
    from shopman.orderman import registry
    from shopman.orderman.dispatch import _process_directive
    from shopman.orderman.models import Directive, Order

    from shopman.shop.handlers.notification import NotificationSendHandler
    from shopman.shop.services import notification as notification_svc

    settings.DEBUG = False
    customer = _customer()
    ConsentService.revoke_consent(customer.ref, "whatsapp")
    order = Order.objects.create(
        ref="ORD-CONSENT-DONE",
        channel_ref="web",
        session_key="session-ORD-CONSENT-DONE",
        status="new",
        total_q=5000,
        handle_type="phone",
        handle_ref=customer.phone,
        data={
            "customer_ref": customer.ref,
            "origin_channel": "whatsapp",
            "customer": {"name": "Ana", "phone": customer.phone},
        },
    )
    directive = Directive.objects.create(
        topic="notification.send",
        dedupe_key="notification.send:ORD-CONSENT-DONE:order_ready",
        payload={
            "order_ref": order.ref,
            "template": "order_ready",
            "customer_ref": customer.ref,
        },
    )

    with (
        patch.object(
            registry,
            "get_directive_handler",
            return_value=NotificationSendHandler(),
        ),
        patch.object(notification_svc, "_resolve_backend_chain", return_value=["manychat"]),
        patch.object(notification_svc, "notify") as mock_notify,
    ):
        _process_directive(directive)

    directive.refresh_from_db()
    assert directive.status == Directive.Status.DONE
    assert directive.payload["notification_delivery"]["status"] == "skipped"
    assert directive.payload["notification_delivery"]["reason"] == "customer_opt_out"
    mock_notify.assert_not_called()


def test_sem_registro_o_aviso_do_pedido_sai(settings):
    """Cliente que nunca abriu Preferências continua sendo avisado do pedido."""
    settings.DEBUG = False
    customer = _customer()
    assert ConsentService.get_consents(customer.ref) == []

    order = _order(
        data={
            "customer_ref": customer.ref,
            "origin_channel": "web",  # "Usar outro número": nem a origem salva
            "customer": {"name": "Ana", "phone": customer.phone},
        }
    )
    success, error, used = _deliver(order, chain=("manychat",))

    assert used == ["manychat"]
    assert success is True
    assert error is None


@pytest.mark.parametrize(
    "template",
    ["order_received", "payment_requested", "order_ready", "payment_failed"],
)
def test_os_quatro_templates_criticos_saem_sem_registro(settings, template):
    """Nem `order_received` escapava: a cadeia vinha vazia para todos."""
    settings.DEBUG = False
    customer = _customer()
    order = _order(
        data={
            "customer_ref": customer.ref,
            "origin_channel": "web",
            "customer": {"name": "Ana", "phone": customer.phone},
        }
    )
    success, _, used = _deliver(order, template=template, chain=("manychat",))
    assert used == ["manychat"], f"{template} não saiu"
    assert success is True


def test_revogar_um_canal_nao_derruba_os_outros(settings):
    """Desligar o WhatsApp não pode calar o SMS: a régua é por canal."""
    settings.DEBUG = False
    customer = _customer()
    ConsentService.revoke_consent(customer.ref, "whatsapp")

    order = _order(
        data={
            "customer_ref": customer.ref,
            "origin_channel": "whatsapp",
            "customer": {"name": "Ana", "phone": customer.phone},
        }
    )
    _, _, used = _deliver(order, chain=("manychat", "sms"))
    assert used == ["sms"]


@pytest.mark.parametrize(
    ("consent_state", "expected"),
    [
        ("allowed", True),
        ("revoked", False),
        ("lookup_failed", False),
    ],
)
def test_subscription_notification_consent_obeys_revocation_and_fails_closed(
    consent_state,
    expected,
):
    """A inscrição usa diretamente a mesma autoridade de consentimento."""
    from shopman.shop.services import account as account_svc
    from shopman.shop.services import notification as notification_svc

    customer = _customer()
    if consent_state == "allowed":
        ConsentService.grant_consent(customer.ref, "whatsapp")
    elif consent_state == "revoked":
        ConsentService.revoke_consent(customer.ref, "whatsapp")

    failure = (
        patch.object(
            ConsentService,
            "get_consents",
            side_effect=RuntimeError("consent store unavailable"),
        )
        if consent_state == "lookup_failed"
        else patch.object(ConsentService, "get_consents", wraps=ConsentService.get_consents)
    )
    with failure:
        allowed = notification_svc.subscription_notification_allowed(
            customer_ref=customer.ref,
            phone=customer.phone,
        )

    assert allowed is expected
    if consent_state != "lookup_failed":
        enabled_channels = account_svc.enabled_notification_channels(customer.ref)
        assert ("whatsapp" in enabled_channels) is expected


def test_a_tela_de_preferencias_grava_o_desligado(settings):
    """Mexer numa chave grava as quatro — "desligado" vira opt-out de verdade.

    Sem isto o roteamento transacional não teria como distinguir a chave que a
    pessoa deixou desligada da chave que ela nunca viu, e a tela mostraria "não"
    para um canal que o sistema trataria como permissão.
    """
    settings.DEBUG = False
    from shopman.shop.services import account as account_service

    customer = _customer()
    enabled = account_service.toggle_notification_consent(customer.ref, "email")

    assert enabled == {"email"}
    gravados = {c.channel: c.status for c in ConsentService.get_consents(customer.ref)}
    assert gravados["email"] == "opted_in"
    for channel in ("whatsapp", "sms", "push"):
        assert gravados[channel] == "opted_out", channel

    order = _order(
        data={
            "customer_ref": customer.ref,
            "origin_channel": "whatsapp",
            "customer": {"name": "Ana", "phone": customer.phone, "email": "ana@example.com"},
        }
    )
    # "Novidades" desligada não cala o aviso do pedido (dono, 29/12/2026): chaves separadas.
    _, _, used = _deliver(order, chain=("manychat", "email"))
    assert used == ["manychat"]


def test_leitura_de_consentimento_falha_e_o_canal_cala(settings):
    """Se não dá para saber, não manda: o fallback protege o consentimento."""
    settings.DEBUG = False
    customer = _customer()

    order = _order(
        data={
            "customer_ref": customer.ref,
            "customer": {"name": "Ana", "phone": customer.phone},
        }
    )
    with patch(
        "shopman.guestman.contrib.consent.ConsentService.get_consents",
        side_effect=RuntimeError("banco fora"),
    ):
        success, error, used = _deliver(order, chain=("manychat",))
    assert used == []
    assert success is False
    assert error == "notification preferences unavailable"


def test_falha_ao_resolver_identidade_por_telefone_fecha_o_canal(settings):
    """Falha do identity store não pode transformar opt-out desconhecido em envio."""
    settings.DEBUG = False
    order = _order(
        data={"customer": {"name": "Ana", "phone": "+5543999001122"}},
    )
    payload = {"order_ref": order.ref}

    with patch(
        "shopman.guestman.services.customer.get_by_phone",
        side_effect=RuntimeError("identity store unavailable"),
    ):
        success, error, used = _deliver(
            order,
            template="order_ready",
            chain=("manychat",),
            payload=payload,
        )

    assert used == []
    assert success is False
    assert error == "notification customer identity unavailable"
    assert payload["notification_delivery"]["status"] == "failed"
    assert payload["notification_delivery"]["error"] == error


def test_falha_ao_resolver_uuid_nao_vira_cliente_ausente_com_email(settings):
    """O helper de projeção degradava outage para None e abria o e-mail."""
    settings.DEBUG = False
    order = _order(
        handle_type="",
        handle_ref="",
        data={
            "customer": {
                "uuid": "00000000-0000-0000-0000-000000000042",
                "email": "ana@example.com",
            },
        },
    )
    payload = {"order_ref": order.ref}

    with patch(
        "shopman.guestman.services.customer.get_by_uuid",
        side_effect=RuntimeError("identity store unavailable"),
    ):
        success, error, used = _deliver(
            order,
            template="order_ready",
            chain=("email",),
            payload=payload,
        )

    assert used == []
    assert success is False
    assert error == "notification customer identity unavailable"
    assert payload["notification_delivery"]["status"] == "failed"
    assert payload["notification_delivery"]["error"] == error


def test_uuid_orfao_nao_cai_para_telefone_de_outro_cliente(settings):
    """Identidade forte inconsistente fecha, em vez de trocar de titular."""
    settings.DEBUG = False
    other = _customer(ref="CLI-OUTRA", phone="+5543999003344")
    order = _order(
        handle_ref=other.phone,
        data={
            "customer": {
                "uuid": "00000000-0000-0000-0000-000000000043",
                "phone": other.phone,
            },
        },
    )
    payload = {"order_ref": order.ref}

    success, error, used = _deliver(
        order,
        template="order_ready",
        chain=("manychat",),
        payload=payload,
    )

    assert used == []
    assert success is False
    assert error == "notification customer identity unavailable"


def test_pedido_sem_cliente_conhecido_nao_e_filtrado(settings):
    """Balcão/iFood sem `customer_ref`: a cadeia do canal vale como está."""
    settings.DEBUG = False
    order = _order(data={"customer": {"name": "Balcão", "phone": "+5543999887766"}})
    _, _, used = _deliver(order, chain=("manychat",))
    assert used == ["manychat"]
