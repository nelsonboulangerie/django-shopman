"""Entrega do link de acesso pelo WhatsApp — pela CASA, não pelo ManyChat.

O desenho anterior devolvia o `access_url` no corpo da resposta e confiava no
fluxo do ManyChat para gravá-lo num campo personalizado (Response Mapping) e
montar a mensagem com o botão. Custou caro: em 01 e 02/09, quatro links foram
criados e **nenhum** foi usado (`used_at` nulo nos quatro). O backend cumpria a
parte dele, a mensagem não chegava, e o cliente via "não consegui gerar o link".

O ponto é que a montagem da mensagem morava fora daqui, num lugar sem log, sem
teste e sem quem revisasse. Agora a casa manda a própria mensagem: o fluxo do
ManyChat volta a ser gatilho + External Request, e a copy passa a viver no
`NotificationTemplate` do Admin como todas as outras da loja.

A janela de 24h do WhatsApp está aberta por construção — a pessoa acabou de
mandar mensagem, é isso que dispara o fluxo. Não é envio iniciado pela loja.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

EVENT = "access_link"
EVENT_SITE = "access_link_site"
EVENT_SITE_PHONE = "access_link_site_phone"


def connect() -> None:
    from shopman.doorman.signals import access_link_created

    access_link_created.connect(on_access_link_created, weak=False)


def on_access_link_created(sender, token=None, customer=None, url="", **kwargs) -> None:
    """Manda o link para quem pediu — e nunca derruba a criação do token.

    O login não pode falhar porque o envio falhou: o `access_url` continua na
    resposta, então um fluxo configurado à moda antiga segue funcionando. Mas se
    o envio falhar, isso GRITA: é a diferença entre "o cliente desistiu" e "a
    mensagem nunca saiu", que foi exatamente o que não se conseguiu distinguir.
    """
    metadata = getattr(token, "metadata", None) or {}
    revoke_ref = str(metadata.get("revoke_ref") or "")
    phone = metadata.get("site_return") == "phone"
    if metadata.get("released") and revoke_ref:
        from shopman.shop.services import access as access_service

        if phone:
            # No CELULAR a mensagem que chegou é a prova: a aba de origem entra quando a
            # pessoa volta a ela, sem toque (DEV-2026-112). Antes da entrega, e independente
            # dela: a entrada não pode depender de a resposta sair.
            access_service.confirm_on_arrival(revoke_ref)
        # A aba de origem, se estiver na tela, pergunta na hora (#3810): no celular ela
        # entra; no computador ela diz que a mensagem chegou e falta liberar.
        access_service.announce_site_release(revoke_ref)
    if metadata.get("deliver") != "manychat":
        return

    # O assinante que MANDOU a mensagem, gravado pela view. O telefone é só
    # fallback: resolver por número faz o adapter procurar (e, não achando,
    # CRIAR) um contato no ManyChat — e contato recém-criado não tem janela de
    # 24h aberta, então o envio é recusado com o código 3011.
    recipient = str(metadata.get("deliver_to") or "") or (getattr(customer, "phone", "") or "")
    if not url or not recipient:
        logger.error(
            "access_link.delivery_no_recipient url=%s tem_telefone=%s — o link foi criado "
            "e não há como entregá-lo",
            bool(url), bool(recipient),
        )
        return

    from shopman.shop.notification_copy import ACCESS_BUTTON_COPY
    from shopman.shop.notifications import notify

    event = EVENT
    context_extra: dict = {}
    if metadata.get("released") and revoke_ref:
        # O login começou no site: a liberação da aba de lá está esperando. A mensagem não
        # leva o link de entrada; quem entra é a aba que apertou "Abrir o WhatsApp".
        # Ver `doorman.services.site_context.release_origin` e `access.pop_site_release`.
        from shopman.shop.services import access as access_service
        from shopman.shop.services import storefront_links

        origin_label = str(metadata.get("origin_label") or "")
        context_extra = {"revoke_url": storefront_links.login_revoke_url(revoke_ref)}
        if phone:
            # No celular a resposta só diz que ela já entrou, sem botão de volta
            # (DEV-2026-123): no iPhone o link abria o navegador do WhatsApp por cima, e
            # nenhum botão fecha o WhatsApp. Voltar ao Safari ou ao app é o gesto, e a
            # mensagem diz qual, para o lugar de onde ela veio.
            event = EVENT_SITE_PHONE
            context_extra["return_line"] = access_service.phone_return_line(origin_label)
        else:
            # No computador o botão nomeia o que libera ("Liberar o Chrome").
            event = EVENT_SITE
            context_extra.update({
                "release_url": storefront_links.login_release_url(
                    access_service.offer_site_release(revoke_ref)
                ),
                "release_target": access_service.release_target(origin_label),
                "release_caption": access_service.release_caption(origin_label),
            })
    elif metadata.get("site_return") == "phone":
        # Reserva: a liberação não pôde ser criada. O botão entra no navegador que abrir.
        context_extra = {"access_caption": ACCESS_BUTTON_COPY["return_to_store"]}

    context = {
        "access_url": url,
        "customer_name": getattr(customer, "name", "") or "",
        "has_cart_context": bool(metadata.get("cart_session_key")),
        # Sufixo auto-suprimível (padrão da casa). Aqui ele divide a LINHA com o
        # aviso de prazo, então termina em espaço e não em quebra: sem sacola, a
        # frase do prazo assume a linha inteira sem deixar buraco. Foi por isso
        # que os dois não viraram um texto só — o prazo vale sempre, a sacola não.
        "cart_note": (
            "Sua sacola está guardada. "
            if metadata.get("cart_session_key")
            else (
                "Sua sacola não veio desta vez. "
                if metadata.get("handoff_expired")
                else ""
            )
        ),
        **context_extra,
    }

    try:
        result = notify(event=event, recipient=recipient, context=context, backend="manychat")
    except Exception:
        logger.exception("access_link.delivery_failed recipient=%s", recipient[:6])
        return

    if result.success:
        logger.info("access_link.delivered via manychat")
    else:
        logger.error(
            "access_link.delivery_rejected erro=%s — o cliente NÃO recebeu o link",
            result.error,
        )
