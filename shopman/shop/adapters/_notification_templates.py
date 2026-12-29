"""Templates de notificação editáveis no Admin — compartilhados entre canais.

O lojista edita ``NotificationTemplate`` no Admin; TODOS os canais (WhatsApp/
ManyChat, SMS, e-mail) leem o mesmo template. Placeholder ausente vai literal
(``{chave}``) em vez de quebrar o envio — melhor mensagem imperfeita que
cliente sem aviso.

⚠️ E é exatamente por isso que as chaves AUXILIARES (``customer_name_greeting``,
``order_ref_short``, ``payment_deadline_note``) moram aqui, em ``derive_context``, e não
dentro de um canal. Elas eram derivadas só no adapter do ManyChat; SMS e e-mail
liam o MESMO template do Admin e mandavam ``{customer_name_greeting}`` cru para o
cliente. A política de não quebrar o envio transforma chave faltante em texto
visível, então derivação que vale em metade das saídas não é derivação: é um
defeito com data marcada. Chave nova de conveniência entra AQUI.
"""

from __future__ import annotations

import logging
import re
from datetime import datetime

from django.utils.html import escape, urlize

logger = logging.getLogger(__name__)


# O template do Admin é escrito pensando no WhatsApp e usa `*negrito*` de markdown.
# Fora do WhatsApp o asterisco chega literal ("pedido *L32*"). Cada canal traduz na
# SAÍDA, e não no texto: o lojista escreve uma versão só e o negrito vale onde existe.
# Limite de 80 e sem quebra de linha: `*` solto no meio de uma frase não vira par.
_MARKDOWN_BOLD = re.compile(r"\*([^*\n]{1,80})\*")


def strip_markdown_bold(text: str) -> str:
    """Texto sem formatação (SMS, parte texto do e-mail): `*L32*` vira `L32`."""
    return _MARKDOWN_BOLD.sub(r"\1", text)


def markdown_bold_to_html(text: str) -> str:
    """O corpo do aviso em HTML de e-mail: `*L32*` vira `<strong>`, link vira link.

    Escapa antes de marcar (o texto vem do Admin), um parágrafo por linha.
    """
    paragraphs = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        html = urlize(escape(line), autoescape=False)
        html = _MARKDOWN_BOLD.sub(r"<strong>\1</strong>", html)
        paragraphs.append(f'<p style="margin:0 0 12px;line-height:1.5;">{html}</p>')
    return "\n".join(paragraphs)


class SafeFormatMap(dict):
    """format_map que preserva ``{chave}`` desconhecida em vez de levantar KeyError."""

    def __missing__(self, key):  # pragma: no cover - trivial
        return "{" + key + "}"


#: Eventos cujo texto é só vocabulário fechado do sistema: o Admin não o troca (#4345).
#: O e-mail de aviso crítico diz o que parou, desde quando e onde resolver; um texto
#: gravado no banco tirava isso e devolvia o código do tipo ao e-mail.
CODE_ONLY_EVENTS = frozenset({"operator_critical"})


def db_template(event: str) -> tuple[str | None, str | None]:
    """Retorna ``(subject, body)`` do NotificationTemplate ativo, ou ``(None, None)``."""
    if event in CODE_ONLY_EVENTS:
        return (None, None)
    try:
        from shopman.shop.models import NotificationTemplate

        obj = NotificationTemplate.objects.filter(event=event, is_active=True).first()
        if obj:
            return (obj.subject or None, obj.body or None)
    except Exception:
        # Alto: a mensagem sai com o texto padrão do código, e não com o que a loja escreveu
        # no Admin. Ninguém perceberia a troca sem esta linha (K2, #3918).
        logger.warning("notification_templates.lookup_failed event=%s", event, exc_info=True)
    return (None, None)


def render_template(tpl: str, context: dict) -> str:
    """Renderiza um template com SafeFormatMap, degradando ao template cru.

    ``str.format_map`` levanta ValueError/IndexError em chave malformada
    (chave solta, ``{0}`` posicional, spec inválido) — e SafeFormatMap só
    resgata chave AUSENTE. Um typo do lojista num assunto/corpo do Admin não
    pode suprimir a mensagem inteira; melhor o template cru que silêncio.
    """
    try:
        return tpl.format_map(SafeFormatMap(context or {}))
    except Exception:
        # O cliente recebe o template cru, com as chaves à mostra.
        logger.warning("notification_templates.render_failed", exc_info=True)
        return tpl


def derive_context(context: dict | None) -> dict:
    """As chaves auxiliares que TODO canal recebe, derivadas do contexto bruto.

    Ponto único: SMS, e-mail e WhatsApp/ManyChat leem o mesmo texto (do Admin ou do
    fallback do canal), então quem produz as chaves desse texto tem de ser um só.
    São chaves auto-suprimíveis de propósito — o sufixo some limpo quando o dado não
    existe, em vez de deixar rótulo solto ("Acompanhe: ") na tela do cliente.

    Idempotente: chamar duas vezes dá o mesmo resultado.
    """
    ctx = dict(context or {})

    # O nome do pedido NA MENSAGEM é o final do ref ("A47"): é o que o balcão fala e o
    # que o card mostra em destaque, e é único no dia entre os canais
    # (`orderman.ids.generate_order_ref`). O ref completo segue no link.
    order_ref = str(ctx.get("order_ref") or "").strip()
    from shopman.shop.services.operator_orders import short_ref

    ctx["order_ref_short"] = short_ref(order_ref) if order_ref else ""

    name = str(ctx.get("customer_name") or "").strip()
    ctx["customer_name_greeting"] = f", {name}" if name else ""

    # O motivo pedido pelo cliente completa a mesma frase, sem repetir cancelar.
    # Os demais motivos continuam frases inteiras, com sua própria pontuação.
    from shopman.shop.services.cancel_reasons import cancel_reason

    status_note = str(ctx.get("status_note") or "").strip()
    if status_note == cancel_reason("customer_request").customer_text:
        ctx["cancellation_reason_suffix"] = ", conforme sua solicitação."
    else:
        ctx["cancellation_reason_suffix"] = f". {status_note}" if status_note else "."

    # Link ausente sai vazio, nunca como "None" no texto do cliente.
    for link in ("tracking_url", "payment_url", "reorder_url"):
        if link in ctx and ctx[link] is None:
            ctx[link] = ""

    # Compras: do outro lado do pedido tem uma pessoa, e ela tem nome. Quando
    # ninguém foi cadastrado, cumprimenta-se a casa pelo nome fantasia — nunca
    # a razão social, que é nome de contrato e não de gente.
    contact_name = str(ctx.get("contact_name") or "").strip()
    supplier_name = str(ctx.get("supplier_name") or "").strip()
    ctx["supplier_greeting"] = contact_name or supplier_name
    supplier_contact = str(ctx.get("supplier_contact") or "").strip()
    ctx["supplier_contact_note"] = f"\n\nFalar com: {supplier_contact}" if supplier_contact else ""

    # Alertas operacionais precisam ser reconhecidos sem decorar SKU. Quando o
    # catálogo está disponível, a composição entrega `product_name`; chamadas
    # diretas ao adapter ainda degradam honestamente para o SKU.
    explicit_product_label = str(ctx.get("product_label") or "").strip()
    sku = str(ctx.get("sku") or "").strip()
    product_name = str(ctx.get("product_name") or "").strip()
    ctx["product_label"] = explicit_product_label or (
        f"{product_name} ({sku})" if product_name and sku else product_name or sku
    )

    total_q = ctx.get("total_q")
    if total_q and not ctx.get("order_total_display"):
        from shopman.utils.monetary import format_money

        ctx["order_total_display"] = f"R$ {format_money(int(total_q))}"
    # O contrato Meta padronizado chama o campo de `total`; flows mais antigos
    # já foram criados com `order_total_display`. Ambos recebem o mesmo valor
    # formatado durante a transição, sem duplicar cálculo monetário.
    if ctx.get("order_total_display") and not ctx.get("total"):
        ctx["total"] = ctx["order_total_display"]

    # Prazo do pagamento ("hoje às 18h", "amanhã às 9h"), lido do `expires_at` que
    # `payment.initiate()` grava em `order.data["payment"]`. Duas chaves de
    # propósito: `payment_deadline` é o valor cru, para o campo personalizado do
    # ManyChat; `payment_deadline_note` é a frase inteira, auto-suprimível — sem
    # prazo gravado, o aviso não pode sair com "pagar até ." pendurado.
    # A frase diz a CONSEQUÊNCIA, não só a hora: a encomenda remota só é
    # liberada contra o pagamento, e o cliente precisa saber que a reserva
    # dele tem prazo — "o link vale até" soava como detalhe técnico do link.
    if not ctx.get("payment_deadline"):
        ctx["payment_deadline"] = _payment_deadline(ctx.get("payment"))
    deadline = ctx["payment_deadline"]
    ctx["payment_deadline_note"] = (
        f"\nAté {deadline}. Depois disso liberamos a reserva."
        if deadline
        else ""
    )

    # O prazo do chamado da fila (" até as 9h15"), auto-suprimível: sem ele, a frase
    # segue inteira. Decisão do dono de 29/12/2026.
    ctx["waitlist_deadline_note"] = _waitlist_deadline_note(ctx.get("waitlist_deadline"))

    # Sufixos que `services/notification._build_context` preenche no fluxo de pedido;
    # o default vazio cobre a chamada DIRETA ao adapter (produção, compras, campanha),
    # que não passa por lá e deixaria o rótulo cru na mensagem.
    ctx.setdefault("courier_tracking_suffix", "")
    ctx.setdefault("pix_suffix", "")
    ctx.setdefault("status_note", "")
    if "availability_note" not in ctx:
        from shopman.shop.services.availability_copy import availability_note

        ctx["availability_note"] = availability_note(ctx.get("available_qty"))
    ctx.setdefault("management_url", "")
    ctx.setdefault("management_note", "")
    # O link da nota fiscal que ESTA mensagem de status leva (loja online;
    # `services/notification._fiscal_note_carriage`). Vazio em todas as outras.
    ctx.setdefault("fiscal_note_url", "")
    ctx.setdefault("fiscal_note_suffix", "")

    return ctx


def _payment_deadline(payment) -> str:
    """O `expires_at` do pagamento em copy de cliente, ou vazio quando não há prazo."""
    if not isinstance(payment, dict):
        return ""
    raw = str(payment.get("expires_at") or "").strip()
    if not raw:
        return ""
    try:
        expires_at = datetime.fromisoformat(raw)
    except ValueError:
        # O aviso de cobrança sai sem o prazo do pagamento.
        logger.warning("notification_templates.expires_at_unreadable raw=%r", raw)
        return ""

    from shopman.shop.services.business_calendar import format_deadline

    return format_deadline(expires_at)


def _waitlist_deadline_note(value) -> str:
    """" até as 9h15" (hoje) ou " até amanhã às 0h05"; vazio sem prazo ou com ele vencido."""
    from django.utils.dateparse import parse_datetime

    from shopman.shop.services.business_calendar import format_deadline

    when = format_deadline(parse_datetime(str(value or "")))
    if when.startswith("hoje às "):
        return f" até as {when.removeprefix('hoje às ')}"
    return f" até {when}" if when else ""


def render_message(event: str, context: dict, fallback_templates: dict[str, str]) -> str:
    """Corpo da mensagem: Admin (DB) → fallback hardcoded do canal → genérico."""
    ctx = derive_context(context)
    _, body = db_template(event)
    tpl = body or fallback_templates.get(event)
    if tpl:
        rendered = _with_stock_alert_management(event, render_template(tpl, ctx), ctx)
        if event == "waitlist_available":
            rendered = _with_waitlist_deadline(tpl, rendered, ctx)
        return _with_fiscal_note(rendered, ctx)

    order_ref = ctx.get("order_ref", "")
    return f"Notificação: {event}, pedido {order_ref}" if order_ref else f"Notificação: {event}"


def _with_stock_alert_management(event: str, rendered: str, context: dict) -> str:
    """Customized DB templates cannot silently omit control of a persistent alert."""
    if event not in {"stock_arrived", "production_ready"}:
        return rendered
    management_url = str(context.get("management_url") or "").strip()
    if not management_url or management_url in rendered:
        return rendered
    note = str(context.get("management_note") or "").strip()
    return f"{rendered.rstrip()}\n{note}" if note else rendered


def _with_waitlist_deadline(tpl: str, rendered: str, context: dict) -> str:
    """O texto próprio da loja que não traz o prazo da vaga o ganha no fim, uma vez."""
    note = context["waitlist_deadline_note"]
    if not note or ("waitlist_deadline_note" in tpl and note in rendered):
        return rendered
    return f"{rendered.rstrip()}\nVocê tem{note} para confirmar."


def _with_fiscal_note(rendered: str, context: dict) -> str:
    """A mensagem que leva a nota não pode perdê-la por causa do texto do Admin.

    O texto editado no Admin (``NotificationTemplate``) é anterior à decisão de
    pôr a nota dentro da mensagem de status (25/09/2026) e não tem
    ``{fiscal_note_suffix}``. Reservada a menção, o link tem de sair: se o texto
    não o trouxe, ele entra no fim. Com o marcador no texto, nada muda.
    """
    url = str(context.get("fiscal_note_url") or "").strip()
    suffix = str(context.get("fiscal_note_suffix") or "")
    if not url or not suffix or url in rendered:
        return rendered
    return f"{rendered.rstrip()}{suffix}"
