"""O link de pagamento do pedido remoto sai da casa sozinho (Frente 2 do WP-PAGAMENTO).

Antes, o operador copiava a URL e mandava à mão — e quem manda à mão esquece,
sobretudo no pico, que é quando o pedido remoto entra. E mesmo que o código
mandasse, o canal `pdv` herdava o `console` da loja, que sempre "dá certo" e
curto-circuita a cadeia: nenhum aviso de PDV alcançava o cliente.

Cinco coisas, cada uma com o seu teste:

1. o prazo em copy de cliente ("hoje às 18h", "amanhã às 9h") — com a
   consequência ("depois disso a reserva é liberada") — e a frase inteira SOME
   quando não há prazo, em vez de sair "é só pagar até .";
2. o contexto exporta `checkout_url` (a cobrança), distinto do `payment_url`
   (o acompanhamento);
3. o canal `pdv` semeado avisa por WhatsApp → e-mail → SMS, e pula o backend
   sem destinatário;
4. a venda em link enfileira UMA Directive `payment_link_sent`, nunca quando o
   gateway falhou ou a forma é outra;
5. o ManyChat recebe os campos personalizados que o template aprovado lê.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.orderman.models import Directive, Order

from config.instance_descriptors import load_descriptor
from config.management.commands.seed import NELSON_INSTANCE_DESCRIPTOR, NOTIFICATION_TEMPLATES
from shopman.shop.adapters import notification_email, notification_manychat, notification_sms
from shopman.shop.adapters._notification_templates import derive_context, render_message, render_template
from shopman.shop.config import ChannelConfig
from shopman.shop.models import Channel, Shop
from shopman.shop.services import notification as notification_svc
from shopman.shop.services import pos as pos_service
from shopman.shop.services.business_calendar import format_deadline
from shopman.shop.services.notification import _build_context
from shopman.shop.services.pos_intent import PosCommittedSaleError

CHECKOUT_URL = "https://checkout.stripe.com/c/pay/cs_test_a1b2c3"


def _local(*args) -> datetime:
    return timezone.make_aware(datetime(*args))


def _declared_channel_config(ref: str) -> dict:
    """Configuração do canal na fonte versionada da Instância, sem tocar no DB."""
    descriptor = load_descriptor(NELSON_INSTANCE_DESCRIPTOR)
    channel = next(item for item in descriptor["bootstrap"]["channels"] if item["ref"] == ref)
    return channel["config"]["overrides"]


def _order(*, phone: str | None = "+5543999990001", email: str | None = None, expires_at: str | None = None):
    """Pedido do PDV: cliente por telefone e/ou e-mail, SEM `customer.uuid`, com link."""
    customer: dict = {"name": "Joyce", "ref": "CLI-1"}
    if phone:
        customer["phone"] = phone
    if email:
        customer["email"] = email
    payment = {"method": "link", "intent_ref": "PI-1", "amount_q": 3800, "checkout_url": CHECKOUT_URL}
    if expires_at:
        payment["expires_at"] = expires_at
    order = MagicMock()
    order.ref = "PDV-260925-A47"
    order.total_q = 3800
    order.status = "accepted"
    order.channel_ref = "pdv"
    order.handle_type = "phone"
    order.handle_ref = phone or ""
    order.data = {"customer": customer, "fulfillment_type": "pickup", "payment": payment}
    order.snapshot = {"items": []}
    return order


# ══════════════════════════════════════════════════════════════════════
# 1. O prazo em copy de cliente
# ══════════════════════════════════════════════════════════════════════


class TestFormatDeadline:
    NOW = _local(2026, 9, 2, 10, 0)  # quarta-feira

    def test_hoje(self):
        assert format_deadline(_local(2026, 9, 2, 18, 0), now=self.NOW) == "hoje às 18h"

    def test_amanha_com_minutos(self):
        assert format_deadline(_local(2026, 9, 3, 9, 30), now=self.NOW) == "amanhã às 9h30"

    def test_depois_de_amanha_leva_a_data(self):
        """"sábado às 14h" sem o dia deixa dúvida de QUAL sábado num link de dias."""
        assert format_deadline(_local(2026, 9, 5, 14, 0), now=self.NOW) == "sáb. 5/9 às 14h"

    def test_prazo_vencido_cala(self):
        """Dizer "vale até hoje às 9h" às 10h é promessa errada."""
        assert format_deadline(_local(2026, 9, 2, 9, 0), now=self.NOW) == ""

    def test_sem_prazo_cala(self):
        assert format_deadline(None, now=self.NOW) == ""

    def test_utc_vira_hora_local(self):
        """O gateway grava em UTC; o cliente lê no fuso da casa."""
        value = datetime(2026, 9, 2, 21, 0, tzinfo=UTC)  # 18h em São Paulo
        assert format_deadline(value, now=self.NOW) == "hoje às 18h"


class TestDeriveContextPrazo:
    def test_com_prazo_gravado_as_duas_chaves_existem(self):
        expires_at = (timezone.now() + timedelta(hours=2)).isoformat()
        ctx = derive_context({"payment": {"method": "link", "expires_at": expires_at}})

        assert ctx["payment_deadline"], "o prazo cru é o campo personalizado do ManyChat"
        assert ctx["payment_deadline_note"] == (
            f"\nAté {ctx['payment_deadline']}. Depois disso liberamos a reserva."
        )

    def test_sem_prazo_as_duas_chaves_sao_vazias(self):
        ctx = derive_context({"payment": {"method": "link", "checkout_url": CHECKOUT_URL}})
        assert ctx["payment_deadline"] == ""
        assert ctx["payment_deadline_note"] == ""

    def test_sem_pagamento_nenhum_as_chaves_existem_vazias(self):
        """Chamada direta ao adapter (campanha, compras) não pode deixar rótulo cru."""
        ctx = derive_context({})
        assert ctx["payment_deadline"] == ""
        assert ctx["payment_deadline_note"] == ""

    def test_prazo_ilegivel_cala_em_vez_de_quebrar(self):
        ctx = derive_context({"payment": {"expires_at": "amanhã de manhã"}})
        assert ctx["payment_deadline"] == ""
        assert ctx["payment_deadline_note"] == ""

    def test_idempotente(self):
        expires_at = (timezone.now() + timedelta(hours=2)).isoformat()
        once = derive_context({"payment": {"expires_at": expires_at}})
        assert derive_context(once) == once


# ══════════════════════════════════════════════════════════════════════
# 2. O contexto do pedido exporta a URL da cobrança
# ══════════════════════════════════════════════════════════════════════


@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://loja.test")
def test_build_context_exporta_checkout_url_distinto_do_payment_url():
    context = _build_context(_order(), {"order_ref": "PDV-260925-A47"}, "payment_link_sent")

    assert context["checkout_url"] == CHECKOUT_URL
    from shopman.shop.services import order_view_link

    # O acompanhamento é outro link: o do pedido, com a capacidade dele (DEV-2026-093).
    assert context["payment_url"] == f"https://loja.test/pedido/{order_view_link.link_ref(_order())}"
    assert context["payment_url"] != CHECKOUT_URL


@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://loja.test")
def test_build_context_sem_pagamento_exporta_checkout_url_vazio():
    order = _order()
    order.data.pop("payment")
    context = _build_context(order, {"order_ref": "PDV-260925-A47"}, "order_accepted")
    assert context["checkout_url"] == ""


# ══════════════════════════════════════════════════════════════════════
# 3. Nenhum canal manda rótulo pendurado
# ══════════════════════════════════════════════════════════════════════


def _renders(context: dict) -> dict[str, str]:
    ctx = derive_context(context)
    return {
        "whatsapp": notification_manychat._build_message("payment_link_sent", ctx),
        "sms": notification_sms._build_message("payment_link_sent", ctx),
        "email.body": render_message("payment_link_sent", ctx, notification_email.BODY_TEMPLATES),
        "email.subject": render_template(notification_email.SUBJECT_TEMPLATES["payment_link_sent"], ctx),
        "seed": render_template(NOTIFICATION_TEMPLATES["payment_link_sent"]["body"], ctx),
    }


@pytest.mark.django_db
class TestRenderDosTresCanais:
    @pytest.fixture
    def with_deadline(self):
        expires_at = (timezone.now() + timedelta(hours=3)).isoformat()
        return _build_context(_order(expires_at=expires_at), {"order_ref": "PDV-260925-A47"}, "payment_link_sent")

    @pytest.fixture
    def without_deadline(self):
        return _build_context(_order(), {"order_ref": "PDV-260925-A47"}, "payment_link_sent")

    def test_com_prazo_todo_canal_diz_ate_quando_e_a_consequencia(self, with_deadline):
        """A encomenda remota só é liberada contra o pagamento: o cliente lê até
        quando E o que acontece depois — não um detalhe técnico do link."""
        for channel, text in _renders(with_deadline).items():
            if channel == "email.subject":
                continue
            assert "Até " in text, f"{channel}: {text!r}"
            assert "liberamos a reserva" in text, f"{channel}: {text!r}"
            assert "Até ." not in text, f"{channel}: {text!r}"
            assert CHECKOUT_URL in text, f"{channel}: {text!r}"
            assert "{" not in text, f"placeholder cru em {channel}: {text!r}"

    def test_sem_prazo_nenhum_canal_deixa_rotulo_pendurado(self, without_deadline):
        """"Até ." é proibido — a frase inteira some."""
        for channel, text in _renders(without_deadline).items():
            assert "Até" not in text, f"{channel}: {text!r}"
            assert "reserva" not in text, f"{channel}: {text!r}"
            assert "{" not in text, f"placeholder cru em {channel}: {text!r}"
            if channel != "email.subject":
                assert CHECKOUT_URL in text, f"{channel}: {text!r}"

    def test_o_cliente_e_chamado_pelo_nome_e_ve_o_total(self, without_deadline):
        """⚠️ O total era `:,.2f` cru — "R$ 38.00" com ponto americano — na mensagem
        que o cliente recebe. O SMS de fallback não cumprimenta: é curto de propósito."""
        for channel, text in _renders(without_deadline).items():
            if channel == "email.subject":
                continue
            if channel != "sms":
                assert "Joyce" in text, f"{channel}: {text!r}"
            assert "R$ 38,00" in text, f"{channel}: {text!r}"
            assert "38.00" not in text, f"ponto decimal americano em {channel}: {text!r}"

    def test_o_sms_nao_leva_o_negrito_do_template_do_admin(self, without_deadline):
        from shopman.shop.models import NotificationTemplate

        seeded = NOTIFICATION_TEMPLATES["payment_link_sent"]
        NotificationTemplate.objects.create(event="payment_link_sent", is_active=True, **seeded)

        sms = notification_sms._build_message("payment_link_sent", without_deadline)
        assert "*" not in sms
        assert "pedido A47 " in sms and CHECKOUT_URL in sms


def _renders_expired(context: dict) -> dict[str, str]:
    ctx = derive_context(context)
    return {
        "whatsapp": notification_manychat._build_message("order_cancelled", ctx),
        "sms": notification_sms._build_message("order_cancelled", ctx),
        "email.body": render_message("order_cancelled", ctx, notification_email.BODY_TEMPLATES),
        "email.subject": render_template(notification_email.SUBJECT_TEMPLATES["order_cancelled"], ctx),
        "seed": render_template(NOTIFICATION_TEMPLATES["order_cancelled"]["body"], ctx),
        "seed.subject": render_template(NOTIFICATION_TEMPLATES["order_cancelled"]["subject"], ctx),
    }


@pytest.mark.django_db
class TestPrazoVencidoEmTodoCanal:
    """O vencimento é UM aviso só (P1-9): o ``order_cancelled`` com a frase do
    prazo vencido. Diz que o pedido foi cancelado, que nada foi cobrado e o que
    fazer se ainda quiser, igual em todo canal, sem vocabulário de sistema."""

    @pytest.fixture
    def expired(self):
        from shopman.shop.services import cancel_reasons

        order = _order()
        order.status = "cancelled"
        order.data["cancellation_reason"] = "payment_timeout"
        order.data["cancellation_reason_key"] = cancel_reasons.payment_deadline_reason_key("link")
        return _build_context(
            order,
            {"order_ref": "PDV-260925-A47", "status_note": cancel_reasons.customer_text(order.data)},
            "order_cancelled",
        )

    def test_todo_canal_diz_cancelado_nada_cobrado_e_como_pedir_de_novo(self, expired):
        for channel, text in _renders_expired(expired).items():
            assert "{" not in text, f"placeholder cru em {channel}: {text!r}"
            # O pedido é chamado pelo final; o ref inteiro só aparece no link.
            assert "A47" in text, f"{channel}: {text!r}"
            assert "PDV-260925" not in text.split("/pedido/")[0], f"{channel}: {text!r}"
            assert "expirou" not in text.lower(), f"vocabulário de sistema em {channel}: {text!r}"
            assert "payment_timeout" not in text, f"código de máquina em {channel}: {text!r}"
            assert "—" not in text, f"travessão em {channel}: {text!r}"
            if channel.endswith("subject"):
                assert "cancelado" in text, f"{channel}: {text!r}"
                continue
            assert "cancelado" in text.lower(), f"{channel}: {text!r}"
            assert "prazo para pagar acabou" in text, f"{channel}: {text!r}"
            assert "nada foi cobrado" in text, f"{channel}: {text!r}"
            assert "novo pedido" in text, f"{channel}: {text!r}"

    def test_o_pix_diz_que_o_pix_venceu(self):
        from shopman.shop.services import cancel_reasons

        text = cancel_reasons.cancel_reason(cancel_reasons.payment_deadline_reason_key("pix")).customer_text
        assert text.startswith("O Pix venceu e nada foi cobrado.")

    def test_o_sms_nao_leva_o_negrito_do_whatsapp(self, expired):
        sms = _renders_expired(expired)["sms"]
        assert "*" not in sms, sms
        assert "pedido A47 foi cancelado" in sms, sms


class TestSeedDoTemplate:
    def test_o_evento_tem_linha_no_seed(self):
        templates = NOTIFICATION_TEMPLATES
        assert "payment_link_sent" in templates, "sem linha, o lojista não edita nem cola o flow do ManyChat"
        body = templates["payment_link_sent"]["body"]
        assert "{checkout_url}" in body, "o aviso manda para a COBRANÇA, não para o acompanhamento"
        assert "{payment_url}" not in body
        assert "{payment_deadline_note}" in body, "só a chave auto-suprimível pode carregar o prazo"
        assert "{payment_deadline}" not in body.replace("{payment_deadline_note}", "")

    def test_o_evento_e_ativo_no_service(self):
        """Falha de entrega tem que gritar, não sumir: é a cobrança inteira."""
        assert "payment_link_sent" in notification_svc._ACTIVE_NOTIFICATION_TEMPLATES


# ══════════════════════════════════════════════════════════════════════
# 4. A cadeia do canal `pdv`
# ══════════════════════════════════════════════════════════════════════


def _seeded_pos_channel() -> Channel:
    cache.clear()
    return Channel.objects.create(
        ref="pdv",
        name="PDV",
        is_active=True,
        config=_declared_channel_config("pdv"),
    )


class TestCadeiaDoPdv:
    def test_a_config_semeada_declara_whatsapp_email_sms(self):
        """`ChannelConfig` descarta chave não declarada em silêncio — provar pela dataclass."""
        notifications = ChannelConfig.from_dict(_declared_channel_config("pdv")).notifications
        assert notifications.backend == "manychat"
        assert notifications.fallback_chain == ["email", "sms"]

    @pytest.mark.django_db
    def test_a_cadeia_resolvida_do_canal_nao_passa_pelo_console(self):
        Shop.objects.create(name="Test Shop", brand_name="Test")
        _seeded_pos_channel()

        chain = notification_svc._resolve_backend_chain(_order())

        assert chain == ["manychat", "email", "sms"]
        assert "console" not in chain, "o console sempre 'dá certo' e engole a cadeia"


def _deliver(order, *, outcomes: dict[str, bool], receipt: bool = True):
    """Roda a cadeia semeada com os backends de pé e devolve quem foi tentado.

    ``receipt``: o aceite volta com identificador do provedor. Sem ele, o
    ``payment_link_sent`` (aviso crítico) segue a cadeia; ver
    ``docs/reference/comprovante-de-entrega.md``.
    """
    backend = SimpleNamespace(is_available=lambda: True)

    def _notify(*, event, recipient, context, backend):
        ok = outcomes.get(backend, True)
        return SimpleNamespace(
            success=ok,
            error=None if ok else "down", sent=None,
            message_id=f"id-{backend}" if ok and receipt else None,
        )

    with patch("shopman.shop.notifications.get_backend", return_value=backend):
        with patch.object(notification_svc, "notify", side_effect=_notify) as mock_notify:
            success, error = notification_svc.deliver_order_notification(
                order, "payment_link_sent", {"order_ref": order.ref}
            )
    used = [call.kwargs["backend"] for call in mock_notify.call_args_list]
    return success, error, used


@pytest.mark.django_db
class TestACadeiaPulaQuemNaoTemDestinatario:
    @pytest.fixture(autouse=True)
    def _pdv(self, settings):
        settings.DEBUG = False
        Shop.objects.create(name="Test Shop", brand_name="Test")
        _seeded_pos_channel()

    def test_cliente_com_telefone_recebe_pelo_whatsapp(self):
        success, _, used = _deliver(_order(), outcomes={})
        assert success is True
        assert used == ["manychat"]

    def test_cliente_so_com_email_cai_direto_no_email(self):
        """WhatsApp e SMS não têm para quem mandar: o mecanismo pula, sem falhar."""
        success, _, used = _deliver(_order(phone=None, email="joyce@casa.com"), outcomes={})
        assert success is True
        assert used == ["email"]

    def test_whatsapp_sem_comprovante_segue_para_o_sms(self):
        """O ManyChat responde "ok" sem id: no link de pagamento isso não encerra a cadeia."""
        success, _, used = _deliver(_order(), outcomes={}, receipt=False)
        assert success is True
        assert used == ["manychat", "sms"]

    def test_whatsapp_fora_do_ar_cai_no_sms_quando_nao_ha_email(self):
        success, _, used = _deliver(_order(), outcomes={"manychat": False})
        assert success is True
        assert used == ["manychat", "sms"]

    def test_sem_contato_nenhum_o_aviso_ativo_grita(self):
        success, error, used = _deliver(_order(phone=None), outcomes={})
        assert used == []
        assert success is False
        assert error == "no active notification recipient available"


# ══════════════════════════════════════════════════════════════════════
# 5. O gatilho na venda do PDV
# ══════════════════════════════════════════════════════════════════════

_LINK_ADAPTERS = override_settings(
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_mock",
        "link": "shopman.shop.adapters.payment_mock",
        "cash": None,
        "external": None,
    }
)


class _Counter:
    """Um balcão com o canal `pdv` semeado, um item e um operador com turno aberto."""

    def __init__(self):
        from shopman.offerman.models import Product

        Shop.objects.create(name="Test Shop", brand_name="Test")
        _seeded_pos_channel()
        Product.objects.create(sku="PAO", name="Pão", base_price_q=1200, is_published=True, is_sellable=True)
        self.operator = get_user_model().objects.create_user(username="marina", password="x")
        self.shift = cash.open_shift(operator=self.operator, float_q=10000)

    def close(self, *, client_request_id: str, **overrides):
        from shopman.guestman.models import Customer

        # O link só existe no modo Encomendas (`link_requires_order_mode`): é o
        # pedido remoto anotado, com cliente identificado e data combinada.
        customer, _ = Customer.objects.get_or_create(ref="JOYCE", defaults={"first_name": "Joyce"})
        payload = {
            "sales_mode": "order",
            "customer_ref": customer.ref,
            "fulfillment_type": "pickup",
            "delivery_date": timezone.localdate().isoformat(),
            "items": [{"sku": "PAO", "name": "Pão", "qty": 1, "unit_price_q": 1200}],
            "customer_name": "Joyce",
            "customer_phone": "43999990000",
            "payment_tenders": [{"method": "link", "amount_q": 1200, "collection": "terminal"}],
            "client_request_id": client_request_id,
            "cash_shift_id": self.shift.pk,
        }
        payload.update(overrides)
        review = pos_service.review_sale(
            channel_ref="pdv", payload=payload, operator_username=self.operator.username,
        )
        payload["expected_total_q"] = review.total_q
        return pos_service.close_sale(
            channel_ref="pdv",
            payload=payload,
            actor=f"pos:{self.operator.username}",
            operator_username=self.operator.username,
        )


@pytest.fixture
def counter(db):
    return _Counter()


def _link_directives(order_ref: str):
    return Directive.objects.filter(
        topic=notification_svc.TOPIC, payload__template="payment_link_sent", payload__order_ref=order_ref
    )


@_LINK_ADAPTERS
def test_a_venda_em_link_enfileira_um_aviso_so(counter):
    result = counter.close(client_request_id="link-1")

    assert result.payment.get("checkout_url", "").startswith("http")
    (directive,) = _link_directives(result.order_ref)
    assert directive.status == "queued"
    assert directive.payload["requires_active_notification"] is True, "falha de entrega tem que gritar"


@_LINK_ADAPTERS
def test_o_retry_do_pdv_nao_manda_o_link_duas_vezes(counter):
    result = counter.close(client_request_id="link-2")
    order = Order.objects.get(ref=result.order_ref)

    notification_svc.send(order, "payment_link_sent")

    assert _link_directives(result.order_ref).count() == 1


@_LINK_ADAPTERS
def test_gateway_que_falhou_nao_manda_link_nenhum(counter):
    """Sem `checkout_url` não há o que mandar — e mandar seria prometer cobrança que não existe."""
    with patch.object(pos_service.payment_service, "initiate", side_effect=RuntimeError("gateway down")):
        with pytest.raises(PosCommittedSaleError) as caught:
            counter.close(client_request_id="link-3")

    # A tentativa voltou sem link: "não gerado", com as saídas (DEV-2026-1297), como o Pix.
    assert caught.value.code == "sale_charge_not_created"
    assert Order.objects.filter(ref=caught.value.order_ref).exists()
    assert not _link_directives(caught.value.order_ref).exists()


@_LINK_ADAPTERS
def test_outra_forma_de_pagamento_nao_manda_link(counter):
    result = counter.close(
        client_request_id="pix-1",
        payment_tenders=[{"method": "pix", "amount_q": 1200, "collection": "terminal"}],
    )
    assert not _link_directives(result.order_ref).exists()


@_LINK_ADAPTERS
def test_falha_ao_enfileirar_nao_derruba_a_venda(counter):
    """A cobrança já existe e a tela mostra a URL: o operador ainda manda à mão."""
    with patch.object(notification_svc, "send", side_effect=RuntimeError("fila fora do ar")):
        result = counter.close(client_request_id="link-4")

    assert result.payment.get("checkout_url", "").startswith("http")


# ══════════════════════════════════════════════════════════════════════
# 6. O ManyChat recebe os campos que o template aprovado lê
# ══════════════════════════════════════════════════════════════════════

#: Contrato aprovado + aliases dos flows criados antes da padronização.
MANYCHAT_FIELDS = {
    "order_ref",
    "order_ref_short",
    "customer_name",
    "customer_name_greeting",
    "total",
    "order_total_display",
    "checkout_url",
    "payment_deadline",
}


@pytest.fixture
def manychat_calls(monkeypatch, db):
    from shopman.shop.models import NotificationTemplate

    NotificationTemplate.objects.create(
        event="payment_link_sent", subject="x", body="y", whatsapp_flow_ns="content20260902120000_1",
    )
    seen: list[tuple[str, dict]] = []

    def _fake(endpoint, payload, config):
        seen.append((endpoint, payload))
        return {"success": True}

    monkeypatch.setattr(notification_manychat, "_api_call", _fake)
    monkeypatch.setattr(notification_manychat, "_get_config", lambda: {"api_token": "tok", "flow_map": {}})
    monkeypatch.setattr(notification_manychat, "_resolve_subscriber", lambda *a, **k: "sub-1")
    return seen


def _fields(calls) -> dict[str, str]:
    return {
        payload["field_name"]: payload["field_value"]
        for endpoint, payload in calls
        if endpoint.endswith("setCustomFieldByName")
    }


@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://loja.test")
def test_os_cinco_campos_chegam_ao_manychat(manychat_calls):
    expires_at = (timezone.now() + timedelta(hours=3)).isoformat()
    context = _build_context(_order(expires_at=expires_at), {"order_ref": "PDV-260925-A47"}, "payment_link_sent")

    assert notification_manychat.send("+5543999990001", "payment_link_sent", context)["success"] is True

    fields = _fields(manychat_calls)
    assert MANYCHAT_FIELDS <= set(fields), MANYCHAT_FIELDS - set(fields)
    # O botão `/pedido/{{1}}` leva o ref com a capacidade do pedido (DEV-2026-093).
    assert fields["order_ref"].startswith("PDV-260925-A47~")
    assert fields["order_ref_short"] == "A47"
    assert fields["customer_name"] == "Joyce"
    assert fields["customer_name_greeting"] == ", Joyce"
    assert fields["total"] == "R$ 38,00"
    assert fields["order_total_display"] == "R$ 38,00"
    assert fields["checkout_url"] == CHECKOUT_URL
    assert fields["payment_deadline"].startswith(("hoje às", "amanhã às"))
    assert "phone" not in fields, "no ManyChat o `phone` é NULO; nunca sai daqui"
    assert manychat_calls[-1][0].endswith("sendFlow")


@override_settings(SHOPMAN_STOREFRONT_BASE_URL="https://loja.test")
def test_sem_prazo_o_campo_e_limpo(manychat_calls):
    """Campo vazio limpa qualquer prazo persistente do envio anterior."""
    context = _build_context(_order(), {"order_ref": "PDV-260925-A47"}, "payment_link_sent")

    notification_manychat.send("+5543999990001", "payment_link_sent", context)

    fields = _fields(manychat_calls)
    assert fields["payment_deadline"] == ""
    assert fields["checkout_url"] == CHECKOUT_URL
