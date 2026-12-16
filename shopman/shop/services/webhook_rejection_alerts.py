"""A porta que parou de receber chega no sino de quem gerencia os pedidos (DEV-2026-230, #3960).

Na quinta recusa seguida de um webhook de entrada (``observability.observe_webhook_response``),
cada pessoa com ``shop.manage_orders`` recebe um aviso ``critical`` no sino pessoal (e no
celular, se ligou os avisos), pela mesma via de ``order_acceptance_alerts``. Quem cuida do
sistema recebe o ``webhook_failed`` no Admin e por e-mail; ``SYSTEM_TYPES`` não muda.

A série de SAÍDA (``observability.observe_provider_response``: o provedor recusa a nossa
credencial) tem a direção na chave, ``saida:<provider>``, e vira ``integration_failed``.

Some sozinho: ``resolve`` é chamado no primeiro 2xx do provedor e ``reconcile`` é a rede da
leitura do sino (o aviso do Admin foi resolvido por alguém). Sem link no sino: o gesto mora
no texto, que não usa jargão (nada de webhook, servidor, API, token, payload).
"""

from __future__ import annotations

from shopman.utils.formatting import format_local

WEBHOOK_REJECTION_SERIES = "webhook_rejection_series"
#: Prefixo da série de saída: a nossa chamada recusada pelo provedor.
OUTBOUND = "saida:"
CONDITIONS = (WEBHOOK_REJECTION_SERIES,)
PERMISSION = "shop.manage_orders"
OWNER_ORDERS = "orders"

_NO_ACTION = "Não há o que fazer no balcão."
#: provedor -> (rótulo, ação). Provedor fora da tabela vale pelo nome que veio na rota.
_PROVIDERS = {
    "efi": ("Pix da Efí", "Até lá, confira no app da Efí se o Pix caiu antes de entregar um pedido pago por Pix."),
    "stripe": (
        "pagamentos com cartão da Stripe",
        "Até lá, confira no painel da Stripe se o pagamento entrou antes de entregar um pedido pago com cartão.",
    ),
    "ifood": ("pedidos do iFood", "Até lá, acompanhe os pedidos pelo Gestor de Pedidos do iFood."),
    "machine": ("corridas da Machine", "Até lá, acompanhe as corridas pelo app da Machine."),
    "concierge": ("mensagens do WhatsApp", "Até lá, responda os clientes pelo Live Chat do ManyChat."),
    "manychat": ("contatos do WhatsApp", _NO_ACTION),
}
#: Na saída, o que deixa de sair e o gesto de quem está no balcão.
_OUTBOUND_PROVIDERS = {
    "manychat": (
        "mensagens do WhatsApp",
        "Até lá, os avisos de pedido não chegam ao cliente: fale com ele pelo Live Chat do ManyChat.",
    ),
    "efi": (
        "cobranças Pix à Efí",
        "Até lá, o Pix novo não sai pelo sistema: receba de outro jeito e confira no app da Efí o que já entrou.",
    ),
    "stripe": (
        "cobranças de cartão à Stripe",
        "Até lá, o cartão online não cobra pelo sistema: confira no painel da Stripe o que já entrou.",
    ),
}


def alert_type(series: str) -> str:
    """O tipo do aviso da série: a saída é falha de integração; a entrada, de webhook."""
    return "integration_failed" if series.startswith(OUTBOUND) else "webhook_failed"


def source_ref(provider: str) -> str:
    return f"webhook:{provider}"


def provider_from_source(value: str) -> str:
    head, separator, raw = str(value or "").partition(":")
    return raw if head == "webhook" and separator else ""


def provider_text(provider: str) -> tuple[str, str]:
    """O ``(rótulo, ação)`` do provedor no sino; fora da tabela, o nome da rota e nenhum gesto.

    O contrato proíbe jargão no sino mesmo quando o nome chega como dado: nome que carrega webhook,
    servidor, API, token ou payload vira o rótulo neutro. O aviso do Admin e o ``source_ref``
    guardam o nome cru.
    """
    if provider in _PROVIDERS:
        return _PROVIDERS[provider]
    label = str(provider or "").strip()
    prohibited = ("webhook", "servidor", "api", "token", "payload")
    if not label or any(word in label.casefold() for word in prohibited):
        label = "um provedor"
    return label, _NO_ACTION


def notify(provider: str, *, alert, since) -> int:
    """A série abriu o aviso ``alert``: avisa quem gerencia pedidos. Devolve quantos avisos nasceram."""
    from django.contrib.auth import get_user_model

    from shopman.shop.models import NotificationCategory, NotificationSeverity
    from shopman.shop.services.user_notifications import create_condition_alert

    label, action = provider_text(provider)
    title = f"{label[0].upper()}{label[1:]}: o sistema parou de receber"
    message = (
        f"Desde {format_local(since, '%d/%m às {clock}')}, o sistema recusa o que chega de {label}. "
        f"{action} Quem cuida do sistema também recebeu este aviso. "
        "Ele some sozinho quando voltar a entrar."
    )
    if provider.startswith(OUTBOUND):
        name = provider.removeprefix(OUTBOUND)
        label, action = _OUTBOUND_PROVIDERS.get(name) or provider_text(name)
        title = f"{label[0].upper()}{label[1:]}: o sistema parou de enviar"
        message = (
            f"Desde {format_local(since, '%d/%m às {clock}')}, o sistema não consegue enviar {label}: o provedor "
            f"recusa o acesso. {action} Quem cuida do sistema também recebeu este aviso. Ele some sozinho quando "
            "o envio voltar."
        )
    managers = get_user_model().objects.with_perm(
        PERMISSION,
        is_active=True,
        backend="django.contrib.auth.backends.ModelBackend",
    )
    created = 0
    for manager in managers.iterator():
        result = create_condition_alert(
            user=manager,
            category=NotificationCategory.SYSTEM,
            title=title,
            message=message,
            source_condition=WEBHOOK_REJECTION_SERIES,
            source_ref=source_ref(provider),
            source_version=alert.pk,
            action_data={},
            severity=NotificationSeverity.CRITICAL,
            owner_role=OWNER_ORDERS,
        )
        created += int(result.created)
    return created


def resolve(provider: str, *, outcome_code: str) -> int:
    """O provedor voltou a entregar: o sino some. Barato quando não há nenhum."""
    from shopman.shop.models import NotificationLifecycle
    from shopman.shop.services.user_notifications import reconcile_condition

    return reconcile_condition(
        source_condition=WEBHOOK_REJECTION_SERIES,
        source_ref=source_ref(provider),
        state=NotificationLifecycle.RESOLVED,
        outcome_code=outcome_code,
    )


def reconcile(source_condition: str, value: str) -> int:
    """Rede de recuperação na leitura do sino: sem aviso aberto no Admin, o sino fecha."""
    from shopman.shop.adapters import alert as alert_adapter

    provider = provider_from_source(value)
    if not provider:
        return 0
    marker = f"Dedupe: {provider}:recusa_em_serie"
    if any(marker in message for _pk, _ref, message in alert_adapter.open_rows(alert_type(provider))):
        return 0
    return resolve(provider, outcome_code="alert_closed")


__all__ = ["CONDITIONS", "OUTBOUND", "alert_type", "notify", "provider_text", "reconcile", "resolve", "source_ref"]
