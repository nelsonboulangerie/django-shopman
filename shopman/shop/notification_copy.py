"""O texto dos avisos ao cliente — fonte única.

Revisão do dono, 25/09/2026 (doc "Revisão das frases das notificações"). O seed
grava estes textos no Admin (``NotificationTemplate``), e os fallbacks de cada canal
(ManyChat, e-mail, SMS) saem daqui também: antes eram quatro cópias à mão, e cada
revisão de voz esquecia uma delas.

Regras da voz, para quem for mexer:

- Voz da concierge, no FEMININO ("Obrigada").
- Abre com ``Oi{customer_name_greeting}!`` ("Oi, Ana!" / "Oi!"); notícia ruim com
  ponto ("Oi, Ana."). Nunca começar com o nome solto: sem nome, a frase quebra.
- O pedido é chamado pelo final do ref (``{order_ref_short}``); o link leva o ref.
- Emoji só os da casa: 💛✨, e 😌 / 😊 de vez em quando.
- ``{status_note}`` é a informação do pedido que muda (hora prevista, motivo) e
  NUNCA fica vazia: sem o dado, entra uma frase-padrão
  (``services/notification._status_note``). É assim que ela cabe no template do
  WhatsApp, que não aceita variável vazia.

O WhatsApp fora da janela de 24h fala pelo template aprovado na Meta, que é outro
texto (sem as linhas de link, que lá viram botão):
``docs/reference/whatsapp-templates-meta.md``.
"""

from __future__ import annotations

import unicodedata

#: O corpo aprovado na Meta, por evento ou variante; o teste do envio o compara com ``whatsapp-templates-meta.md``.
APPROVED_BODIES: dict[str, str] = {
    "order_received": "Oi, {customer_name}! Recebemos seu pedido {order_ref_short}. Estamos conferindo a disponibilidade e avisamos em seguida.",
    "order_received_outside_hours": "Oi, {customer_name}! Recebemos seu pedido {order_ref_short} fora do nosso horário. Vamos conferir assim que abrirmos e avisamos por aqui.",
    "order_accepted": "Seu pedido {order_ref_short} está confirmado. O total é {total}. Vamos preparar com todo carinho. ✨",
    "order_accepted_preorder": "Sua encomenda {order_ref_short} está confirmada para {status_note}. O total é {order_total_display}. Vamos preparar com todo carinho. ✨",
    "order_preparing": "Estamos preparando seu pedido {order_ref_short} com todo carinho. {status_note}. Qualquer dúvida, estamos à disposição.",
    "order_ready_pickup": "Seu pedido {order_ref_short} está pronto e esperando por você no balcão. ✨",
    "order_ready_delivery": "Seu pedido {order_ref_short} está pronto e aguardando o entregador. Avisamos assim que sair.",
    "order_dispatched": "Seu pedido {order_ref_short} saiu para entrega. Quando receber, é só confirmar.",
    "order_dispatched_courier": "Seu pedido {order_ref_short} saiu para entrega. No botão abaixo você acompanha o entregador até a sua porta. Quando receber, é só confirmar. ✨",
    "order_delivered": "Seu pedido {order_ref_short} foi entregue. Qualquer dúvida, estamos à disposição.",
    "fiscal_note_ready": "A nota fiscal do pedido {order_ref_short} está disponível.",
    "order_cancelled": "Oi, {customer_name}. Seu pedido {order_ref_short} foi cancelado. {status_note} Qualquer dúvida, estamos à disposição. 😌",
    "order_rejected": "Oi, {customer_name}. Não conseguimos confirmar seu pedido {order_ref_short} desta vez. {status_note} Se houve cobrança, devolvemos o valor. Qualquer dúvida, estamos à disposição. 😌",
    "preorder_reminder": "Oi, {customer_name}! Lembrando que seu pedido {order_ref_short} está agendado para amanhã. Vamos preparar com todo carinho. ✨",
    "order_rescheduled": "Oi, {customer_name}! Seu pedido {order_ref_short} foi reagendado para {status_note}. Qualquer dúvida, estamos à disposição.",
    "order_updated": "Oi, {customer_name}! Atualizamos seu pedido {order_ref_short} conforme combinado. {status_note} Qualquer dúvida, estamos à disposição.",
    "order_delayed": "Oi, {customer_name}! Aqui é da {shop_name} 💛 Seu pedido {order_ref_short} vai atrasar um pouco: a nova previsão é {status_note}, e sinto muito por isso. Qualquer dúvida, é só responder aqui.",
    "order_item_missing": "Oi, {customer_name}! Aqui é da {shop_name} 💛 No seu pedido {order_ref_short}, vai faltar o item {status_note}, e sinto muito por isso. Posso trocar por outro produto ou devolver esse valor. Me responde aqui como fica melhor para você.",
    "order_reschedule_needed": "Oi, {customer_name}! Aqui é da {shop_name} 💛 Não vamos conseguir aprontar seu pedido {order_ref_short} para {status_note}, como combinamos, e sinto muito por isso. Posso remarcar para outro dia ou cancelar e devolver o valor. Me responde aqui como fica melhor para você.",
    "payment_requested": "Oi, {customer_name}! Seu pedido {order_ref_short} está reservado. Falta só o pagamento.",
    "payment_requested_card_repayment": "Oi, {customer_name}! A cobrança no cartão do seu pedido {order_ref_short} falhou, e nada foi cobrado. Seu pedido segue reservado até {payment_deadline}: dá para pagar com Pix ou com outro cartão. 💛",
    "payment_link_sent": "Oi, {customer_name}! Anotamos seu pedido {order_ref_short} no valor de {total}. Pague até {payment_deadline} para garantir. Depois disso liberamos a reserva.",
    "payment_confirmed": "Obrigada, {customer_name}! Recebemos o pagamento do seu pedido {order_ref_short}. Vamos atualizando você por aqui.",
    "payment_reminder": "Oi, {customer_name}! Seu pedido {order_ref_short} ainda aguarda o pagamento via Pix.",
    "payment_failed": "Oi, {customer_name}. Não conseguimos gerar o pagamento do seu pedido {order_ref_short}. Qualquer dúvida, estamos à disposição.",
    "payment_refunded": "Oi, {customer_name}! Devolvemos {refund_amount_display} do seu pedido {order_ref_short}. {status_note}. Qualquer dúvida, estamos à disposição.",
    "order_returned": "Oi, {customer_name}. Registramos a devolução de todos os itens do seu pedido {order_ref_short}. {status_note}. Qualquer dúvida, estamos à disposição.",
    "waitlist_available": "Oi, {customer_name}! A fornada que você esperava ficou pronta. Confirme seu pedido {order_ref_short} para garantir a sua vaga.",
    "waitlist_released": "Oi, {customer_name}. O prazo para confirmar o pedido {order_ref_short} acabou e liberamos a reserva. Nada foi cobrado.",
    "loyalty_earned": "Parabéns, {customer_name}! 💛✨ Você ganhou pontos de fidelidade com o pedido {order_ref_short}. Obrigada por nos prestigiar!",
}

CUSTOMER_COPY: dict[str, dict[str, str]] = {
    # ── Ciclo do pedido ──────────────────────────────────────────────────
    "order_received": {
        "subject": "Pedido {order_ref_short} recebido",
        "body": (
            "Oi{customer_name_greeting}! Recebemos seu pedido *{order_ref_short}*.\n"
            "Estamos conferindo a disponibilidade e avisamos em seguida.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    "order_received_outside_hours": {
        "subject": "Pedido {order_ref_short} recebido",
        "body": (
            "Oi{customer_name_greeting}! Recebemos seu pedido *{order_ref_short}* fora do nosso horário. "
            "Vamos conferir assim que abrirmos e avisamos por aqui.\n"
            "{tracking_url}"
        ),
    },
    # Só sai quando não falta nada (quem ainda paga recebe o payment_requested).
    # ``{commitment_suffix}`` é a data da ENCOMENDA (" para retirada amanhã, a partir
    # das 9h"), sem ponto final; vazio no pedido de hoje
    # (``services/notification._commitment_suffix``).
    "order_accepted": {
        "subject": "Pedido {order_ref_short} confirmado",
        "body": (
            "Seu pedido *{order_ref_short}* está confirmado{commitment_suffix}. O total é *{order_total_display}*. "
            "Vamos preparar com todo carinho. ✨\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    # {status_note} vem SEM ponto final: o ponto é do texto, porque o template da Meta
    # não pode terminar em variável.
    "order_preparing": {
        "subject": "Pedido {order_ref_short} em preparo",
        "body": (
            "Estamos preparando seu pedido *{order_ref_short}*. {status_note}.\nAcompanhe por aqui: {tracking_url}"
        ),
    },
    "order_ready_pickup": {
        "subject": "Pedido {order_ref_short} pronto para retirada",
        "body": (
            "Seu pedido *{order_ref_short}* está pronto e esperando por você no balcão. ✨\n"
            "Endereço e detalhes: {tracking_url}"
        ),
    },
    "order_ready_delivery": {
        "subject": "Pedido {order_ref_short} pronto, aguardando o entregador",
        "body": (
            "Seu pedido *{order_ref_short}* está pronto e aguardando o entregador. Avisamos assim que sair.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    "order_dispatched": {
        "subject": "Pedido {order_ref_short} saiu para entrega",
        "body": (
            "Seu pedido *{order_ref_short}* saiu para entrega.{courier_tracking_suffix}\n"
            "Quando receber, é só confirmar por aqui: {tracking_url}"
        ),
    },
    "order_delivered": {
        "subject": "Pedido {order_ref_short} entregue",
        "body": (
            "Seu pedido *{order_ref_short}* foi entregue.\n"
            "Esperamos que tenha gostado{customer_name_greeting}! Obrigada por nos prestigiar! 💛✨"
        ),
    },
    "order_cancelled": {
        "subject": "Pedido {order_ref_short} cancelado",
        "body": (
            "Oi{customer_name_greeting}. Seu pedido *{order_ref_short}* foi cancelado{cancellation_reason_suffix} "
            "Qualquer dúvida, estamos à disposição. 😌\n"
            "Veja os detalhes: {tracking_url}"
        ),
    },
    # "Se houve cobrança": quem pagou no checkout e teve o pedido recusado foi
    # cobrado e recebe estorno; quem ia pagar depois, não. A frase serve aos dois.
    "order_rejected": {
        "subject": "Pedido {order_ref_short} não confirmado",
        "body": (
            "Oi{customer_name_greeting}. Não conseguimos confirmar seu pedido *{order_ref_short}* desta vez. "
            "{status_note} Se houve cobrança, devolvemos o valor. "
            "Qualquer dúvida, estamos à disposição. 😌\n"
            "Veja os detalhes: {tracking_url}"
        ),
    },
    "preorder_reminder": {
        "subject": "Lembrete: pedido {order_ref_short} agendado para amanhã",
        "body": (
            "Oi{customer_name_greeting}! Lembrando que seu pedido *{order_ref_short}* está agendado para amanhã. "
            "Vamos preparar com todo carinho. ✨\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    # A data combinada mudou (``services/reschedule``). Quase sempre foi o próprio
    # cliente que pediu: o tom é de confirmação ("Tudo certo"), não de notícia.
    # ``{status_note}`` é a data nova por extenso ("sábado, 04/10, a partir das 9h").
    "order_rescheduled": {
        "subject": "Pedido {order_ref_short}: nova data",
        "body": (
            "Oi{customer_name_greeting}! Seu pedido *{order_ref_short}* foi reagendado para "
            "{status_note}. Qualquer dúvida, estamos à disposição.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    # A encomenda foi editada no balcão (``services/order_edit``): itens,
    # recebimento, data ou observação. Quase sempre a pedido do cliente — tom de
    # confirmação. ``{status_note}`` diz o que mudou, o total novo e o destino da
    # diferença, em frases INTEIRAS com o próprio ponto ("Saiu 1 Baguete e entrou
    # 1 Croissant. O novo total é R$ 42,00. Devolvemos R$ 6,00 no seu cartão.") —
    # o padrão do "Motivo: …." do cancelado. Texto aprovado pelo dono em 28/09/2026.
    "order_updated": {
        "subject": "Pedido {order_ref_short} atualizado",
        "body": (
            "Oi{customer_name_greeting}! Atualizamos seu pedido *{order_ref_short}* conforme combinado. "
            "{status_note} Qualquer dúvida, estamos à disposição.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    # ── "Avisar o cliente" (WP-G07) ──────────────────────────────────────
    # O Caixa avisa com um toque, no detalhe do pedido (``services/customer_notice``).
    # Notícia ruim que a casa dá antes de o cliente perceber: a voz é a do diálogo
    # "Resolver" ("Aqui é da … 💛 … e sinto muito por isso"), aprovada em 19/11, e o
    # texto é o que o dono aprovou em 20/11/2026. O modelo da Meta é o mesmo texto,
    # com o link no botão ``Acompanhar pedido``
    # (``docs/reference/whatsapp-templates-meta.md``). ``{status_note}``, sem ponto
    # final: a nova hora ("hoje, às 16h30"), o que vai faltar ("Focaccia (2
    # unidades)") ou a data combinada ("retirada amanhã, a partir das 9h").
    "order_delayed": {
        "subject": "Pedido {order_ref_short}: nova previsão",
        "body": (
            "Oi{customer_name_greeting}! Aqui é da {shop_name} 💛 Seu pedido *{order_ref_short}* "
            "vai atrasar um pouco: a nova previsão é {status_note}, e sinto muito por isso. "
            "Qualquer dúvida, é só responder aqui.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    "order_item_missing": {
        "subject": "Pedido {order_ref_short}: item em falta",
        "body": (
            "Oi{customer_name_greeting}! Aqui é da {shop_name} 💛 No seu pedido *{order_ref_short}*, "
            "vai faltar o item {status_note}, e sinto muito por isso. Posso trocar por outro "
            "produto ou devolver esse valor. Me responde aqui como fica melhor para você.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    "order_reschedule_needed": {
        "subject": "Pedido {order_ref_short}: precisamos remarcar",
        "body": (
            "Oi{customer_name_greeting}! Aqui é da {shop_name} 💛 Não vamos conseguir aprontar "
            "seu pedido *{order_ref_short}* para {status_note}, como combinamos, e sinto muito "
            "por isso. Posso remarcar para outro dia ou cancelar e devolver o valor. Me responde "
            "aqui como fica melhor para você.\n"
            "Acompanhe por aqui: {tracking_url}"
        ),
    },
    "fiscal_note_ready": {
        "subject": "Nota fiscal do pedido {order_ref_short}",
        "body": "A nota fiscal do pedido *{order_ref_short}* está disponível: {danfe_url}{fiscal_test_note}",
    },
    # ── Pagamento ────────────────────────────────────────────────────────
    # Sai no lugar do order_accepted quando a loja confere antes de o cliente pagar.
    "payment_requested": {
        "subject": "Pedido {order_ref_short}: falta só o pagamento",
        "body": (
            "Oi{customer_name_greeting}! Seu pedido *{order_ref_short}* está reservado. "
            "Falta só o pagamento: {payment_url}{pix_suffix}"
        ),
    },
    # Pedido remoto anotado no PDV: a venda fechou e o cliente paga pelo link.
    "payment_link_sent": {
        "subject": "Pedido {order_ref_short}: link de pagamento",
        "body": (
            "Oi{customer_name_greeting}! Anotamos seu pedido *{order_ref_short}* no valor de *{order_total_display}*. "
            "Pague por aqui para garantir: {checkout_url}{payment_deadline_note}"
        ),
    },
    "payment_confirmed": {
        "subject": "Pagamento do pedido {order_ref_short} recebido",
        "body": (
            "Obrigada{customer_name_greeting}! Recebemos o pagamento do seu pedido *{order_ref_short}*. "
            "Vamos atualizando você por aqui: {tracking_url}"
        ),
    },
    "payment_reminder": {
        "subject": "Pedido {order_ref_short} aguarda pagamento",
        "body": (
            "Oi{customer_name_greeting}! Seu pedido *{order_ref_short}* ainda aguarda o pagamento via Pix.\n"
            "Pague por aqui: {payment_url}{pix_suffix}"
        ),
    },
    "payment_failed": {
        "subject": "Pedido {order_ref_short}: não conseguimos gerar o pagamento",
        "body": (
            "Oi{customer_name_greeting}. Não conseguimos gerar o pagamento do seu pedido *{order_ref_short}*.\n"
            "Tente de novo por aqui: {payment_url}"
        ),
    },
    # Sai quando o GATEWAY devolveu (Pix/cartão), uma vez por estorno
    # (``services/payment._notify_refund``). `{refund_amount_display}` é o valor
    # DESTE estorno (a devolução parcial não devolve o total); `{status_note}` diz
    # por onde o dinheiro volta e quanto pode demorar, sem prometer o prazo do
    # banco, que a casa não controla.
    "payment_refunded": {
        "subject": "Pedido {order_ref_short}: valor devolvido",
        "body": (
            "Oi{customer_name_greeting}! Devolvemos *{refund_amount_display}* do seu pedido *{order_ref_short}*. "
            "{status_note}. Qualquer dúvida, estamos à disposição."
        ),
    },
    # Devolução do pedido INTEIRO (a parcial não muda o status). O estorno vem
    # depois, no aviso próprio (`payment_refunded`); aqui `{status_note}` diz o que
    # acontece com o dinheiro conforme a forma de pagamento
    # (``services/notification._returned_money_note``).
    "order_returned": {
        "subject": "Pedido {order_ref_short} devolvido",
        "body": (
            "Oi{customer_name_greeting}. Registramos a devolução de todos os itens do seu pedido *{order_ref_short}*. "
            "{status_note}. Qualquer dúvida, estamos à disposição.\n"
            "Veja os detalhes: {tracking_url}"
        ),
    },
    # ── Fila de espera, fidelidade, acesso e produto ─────────────────────
    "waitlist_available": {
        "subject": "Chegou a sua vez: confirme o pedido {order_ref_short}",
        "body": (
            "Oi{customer_name_greeting}! A fornada que você esperava ficou pronta. "
            "Confirme seu pedido *{order_ref_short}*{waitlist_deadline_note} para garantir a sua vaga: {tracking_url}"
        ),
    },
    "waitlist_released": {
        "subject": "Pedido {order_ref_short}: reserva liberada",
        "body": (
            "Oi{customer_name_greeting}. O prazo para confirmar o pedido *{order_ref_short}* acabou "
            "e liberamos a reserva. Nada foi cobrado.\n"
            "Para pedir de novo: {tracking_url}"
        ),
    },
    "loyalty_earned": {
        "subject": "Você ganhou pontos de fidelidade!",
        "body": (
            "Parabéns{customer_name_greeting}! 💛✨ Você ganhou pontos de fidelidade "
            "com o pedido *{order_ref_short}*.\n"
            "Veja seu saldo: {account_url}"
        ),
    },
    # Sempre resposta a uma mensagem que a pessoa acabou de mandar: dentro da janela
    # de 24h, sem template da Meta. `{cart_note}` termina em espaço (divide a linha).
    "access_link": {
        "subject": "Seu acesso à loja",
        "body": (
            "Pronto{customer_name_greeting}! Toque abaixo para entrar.\n"
            "{cart_note}O acesso vale por 5 minutos."
        ),
    },
    # Login que começou no site de um COMPUTADOR (decisão do dono, 23/10): o botão da
    # resposta nomeia o que libera ("Liberar o Chrome no Windows") e só o toque nele
    # deixa a aba de lá entrar. ``{release_target}`` nunca vem vazio ("o Chrome no
    # Windows", ou "o navegador onde você começou"). O "Não foi você?" vai na bolha de
    # cima, a defesa contra quem pede a alguém que envie a mensagem com o código dele.
    "access_link_site": {
        "subject": "Liberar a loja no computador",
        "body": (
            "Pronto{customer_name_greeting}! Toque abaixo para entrar na loja com {release_target}.\n"
            "{cart_note}Depois, é só voltar ao computador."
        ),
    },
    # Login que começou no site do CELULAR (DEV-2026-112, dono 30/11): a mensagem que
    # chegou já é a prova, e a aba de onde a pessoa saiu entra sozinha quando ela volta.
    # O botão "Voltar à loja" é só conforto: devolve ao navegador de origem. No iPhone
    # ele abre o navegador do WhatsApp, que nunca foi onde ela estava.
    "access_link_site_phone": {
        "subject": "Você já entrou na loja",
        # Versão B escolhida pelo dono (01/12, DEV-2026-123): a confirmação sozinha, sem
        # botão; a saída "Não fui eu" vem numa mensagem menor logo abaixo (adapter).
        "body": "✅ *Pronto{customer_name_greeting}! Você já entrou na loja.*\n{cart_note}{return_line}",
    },
    # Telefone digitado pela equipe (D4, OC-08; ``services/phone_confirmation.py``).
    # Sem nome, de propósito: se o número foi digitado errado, quem o recebe não lê
    # o nome de outra pessoa. A resposta do próprio número é a confirmação (o
    # vínculo do ManyChat marca o contato como verificado pelo canal), por isso o
    # texto pede que quem não fez o cadastro NÃO responda. Fora da janela de 24h
    # sai o modelo `confirmar_numero` (whatsapp-templates-meta.md), com o botão.
    "phone_confirmation_requested": {
        "subject": "Confirme que este número é seu",
        "body": (
            "Oi! Este número acabou de ser cadastrado na nossa loja. "
            "Se ele é seu, responda *Sim, é meu* para confirmar. "
            "Se não foi você, é só ignorar esta mensagem."
        ),
    },
    # Dois usos: o "Me avise" (sem reserva, CTA "Garanta o seu:") e a reserva que a
    # loja separou (`handlers/_stock_receivers`: "Sua reserva está garantida.", prazo
    # para confirmar, CTA "Finalize seu pedido:"). As notas começam com espaço e
    # somem vazias no primeiro caso.
    "stock_arrived": {
        "subject": "{product_name} disponível",
        "body": (
            "Oi{customer_name_greeting}! Você pediu pra avisar quando *{product_name}* estivesse disponível "
            "e agora está! 💛✨{reserve_note}{deadline_note}\n"
            "{cta} {action_url}{management_note}"
        ),
    },
    # `{availability_note}` nunca vem vazia e vem SEM ponto final (o ponto é daqui:
    # o template da Meta não termina em variável). services/availability_copy.py.
    # "Fornada pronta", e não "{product_name} ficou pronto": o nome do produto pode
    # ser feminino (a Tabatière, a Baguette) e "pronto" erraria a concordância. A
    # fornada é sempre feminina.
    "production_ready": {
        "subject": "Fornada pronta: {product_name}",
        "body": (
            "Olha só a fornada que acabou de ficar pronta: *{product_name}*! {availability_note}.\n"
            "Garanta já o seu: {action_url}{management_note}"
        ),
    },
}

# Os rótulos dos botões nativos das mensagens de acesso. O WhatsApp corta o rótulo de
# botão em 20 caracteres (limite da Meta para botão de link), então "Liberar o Chrome
# no Windows" (27) não cabe inteiro: o rótulo encurta para o navegador ("Liberar o
# Chrome") e o corpo da mensagem diz o resto ("com o Chrome no Windows").
ACCESS_BUTTON_MAX_CHARS = 20
ACCESS_BUTTON_COPY: dict[str, str] = {
    # Reserva do login começado no CELULAR, quando a aba de origem não pôde ser liberada:
    # o link de entrada vai no botão.
    "return_to_store": "Voltar à loja",
    # Login pedido direto no WhatsApp (sem site antes).
    "enter_store": "Entrar na loja",
    "continue_order": "Continuar pedido",
    # Login começado no site do COMPUTADOR: o botão nomeia o que libera.
    "release": "Liberar {target}",
    "release_fallback": "Liberar o computador",
    "revoke": "Encerrar acesso",
    "revoke_lead": "Não reconhece este acesso?",
    # Celular (DEV-2026-123): a saída de fraude vem depois da confirmação, com pouco
    # destaque, e o nome não parece um passo do login.
    "not_me": "Não fui eu",
    "not_me_lead": "Se não foi você que pediu, encerre este acesso.",
}

# Como voltar à loja depois do login começado no CELULAR, conforme de onde a pessoa veio
# (``access.phone_return_line``). No iPhone o "◀ Safari" no alto da tela é do próprio
# sistema: aparece porque o WhatsApp foi aberto por ele, e um toque volta à loja.
ACCESS_RETURN_COPY: dict[str, str] = {
    "ios_browser": "Pode voltar ao {browser}: toque em ◀ {browser}, no alto da tela. A loja já está aberta com a sua conta.",
    "browser": "Pode voltar ao {browser}. A loja já está aberta com a sua conta.",
    "installed_app": "Pode voltar ao app da loja. Ela já está aberta com a sua conta.",
    "fallback": "Pode voltar à loja. Ela já está aberta com a sua conta.",
}


# ── Promessa em risco: a proposta que o operador leva ao cliente (WP-G08) ────
#
# NÃO é aviso automático: não tem ``NotificationTemplate`` nem modelo na Meta, e
# nada aqui é enviado pelo sistema. É o texto que o diálogo "Resolver" do Gestor
# monta para o operador CONFERIR e levar ao cliente (copiar, ou abrir a conversa
# no WhatsApp com ele já escrito). Mora aqui porque é frase ao cliente sobre o
# pedido, e a voz é a mesma: a concierge, no feminino, sem travessão.
#
# Três regras a mais, porque quem manda é uma pessoa e o cliente ainda não decidiu:
#
# - é PROPOSTA ("Posso trocar…?"), nunca fato consumado: o operador só conclui
#   depois da resposta;
# - fala a língua do cliente: "não vamos ter Focaccia amanhã", nunca "lote",
#   "reserva" ou "fornada cancelada";
# - não depende do gênero do produto (#2809 item 6, decisão da coordenação em
#   22/11/2026): o catálogo não sabe se é "o" ou "a", e "O item Focaccia" soava
#   como sistema. A oração carrega o nome sem concordar com ele;
# - no máximo um 💛 (na abertura) e um ✨ (no fecho) por mensagem.
#
# ``{customer_name_greeting}`` é ", Ana" ou vazio (o primeiro nome); sem o nome da
# loja a abertura não diz "Aqui é da".
PROMISE_PROPOSAL_COPY: dict[str, str] = {
    "opening": "Oi{customer_name_greeting}! Aqui é da {shop_name} 💛",
    "opening_without_shop": "Oi{customer_name_greeting}! 💛",
    # O que houve, com um item ou com vários: as orações de PROMISE_ITEM_SITUATION,
    # cada uma já com o nome do produto. Vários itens na MESMA situação viram uma
    # oração só (coordenação, 21/11/2026, #2809 item 5): "não vamos ter Focaccia e
    # Brioche amanhã".
    "happened": "No seu pedido {order_ref_short}, {items}, e sinto muito por isso.",
    # O que a casa propõe, uma frase por escolha do diálogo.
    "swap": "Posso trocar por {offer}? Me avisa e eu ajusto por aqui ✨",
    "swap_named": "Posso trocar {item} por {offer}? Me avisa e eu ajusto por aqui ✨",
    "reschedule": "Posso remarcar o seu pedido para outro dia? Me diz qual fica melhor para você ✨",
    "remove_refund": "Posso tirar {removed} do pedido e devolver {amount} {route}? Me avisa e eu ajusto por aqui ✨",
    "remove": "Posso tirar {removed} do pedido? O total fica em {total}. Me avisa e eu ajusto por aqui ✨",
    "cancel_refund": (
        "Se preferir, cancelo o pedido e devolvo {amount} {route}. Me avisa como fica melhor para você ✨"
    ),
    "cancel": "Se preferir, cancelo o pedido. Me avisa como fica melhor para você ✨",
}

#: O que houve com o item, nas palavras do cliente, numa oração que traz o nome do
#: produto (``{item}``) sem concordar com ele. ``{day}`` é " hoje", " amanhã",
#: " para sábado, 21/11" ou vazio; ``{lacking}`` é "falta 1 de 3" / "faltam 2 de 4".
#: O verbo só afirma o que a casa sabe: o que a Produção ainda pode fazer e a reserva
#: que se soltou "pode ser que" faltem; o lote cancelado "não vamos ter".
PROMISE_ITEM_SITUATION: dict[str, str] = {
    "not_ready": "não vamos ter {item}{day}",
    "not_ready_partial": "vamos ter menos {item} do que você pediu{day} ({lacking})",
    "may_not_be_ready": "pode ser que não tenhamos {item}{day}",
    "may_not_be_ready_partial": "pode ser que tenhamos menos {item} do que você pediu{day} ({lacking})",
    "late": "o preparo de {item} atrasou",
    "out_of_stock": "estamos sem {item}",
    "out_of_stock_partial": "temos menos {item} do que você pediu ({lacking})",
    "may_be_missing": "pode ser que falte {item}",
    "may_be_missing_partial": "pode ser que falte parte de {item} ({lacking})",
}

#: A mesma oração para vários itens na mesma situação (#2809 item 5), com
#: ``{item}`` = "Focaccia e Brioche". A falta em parte não junta: cada item diz
#: quanto falta dele, numa oração própria.
PROMISE_ITEMS_SITUATION: dict[str, str] = {
    "not_ready": "não vamos ter {item}{day}",
    "may_not_be_ready": "pode ser que não tenhamos {item}{day}",
    "late": "o preparo de {item} atrasou",
    "out_of_stock": "estamos sem {item}",
    "may_be_missing": "pode ser que faltem {item}",
}

#: O que sai do pedido no "tirar o item": um item inteiro, vários inteiros, ou só a parte que falta.
PROMISE_REMOVED: dict[str, str] = {"one": "esse item", "many": "esses itens", "part": "o que falta"}

#: Por onde o dinheiro volta, na frase do cliente (as mesmas palavras do ``order_updated``).
PROMISE_REFUND_ROUTE: dict[str, str] = {"pix": "pelo Pix", "card": "no seu cartão", "cash": "em dinheiro"}


def promise_proposal(
    proposal: str,
    *,
    shop_name: str,
    customer_name: str,
    order_ref_short: str,
    items: list[dict[str, str]],
    **values: str,
) -> str:
    """A mensagem de uma escolha do diálogo "Resolver": abertura, o que houve e a proposta.

    ``proposal`` é uma chave de :data:`PROMISE_PROPOSAL_COPY` ("swap",
    "swap_named", "reschedule", "remove", "remove_refund", "cancel",
    "cancel_refund"). ``items`` são os itens em risco, cada um ``{"name",
    "situation", "day", "lacking"}`` com ``situation`` de
    :data:`PROMISE_ITEM_SITUATION`. ``values`` preenche a proposta (``offer``,
    ``item``, ``removed``, ``amount``, ``route``, ``total``). Uma linha só, sem
    quebra: é o que cabe no ``?text=`` do WhatsApp e no botão de copiar.
    """
    name = str(customer_name or "").strip()
    greeting = f", {name}" if name else ""
    shop = str(shop_name or "").strip()
    opening = PROMISE_PROPOSAL_COPY["opening" if shop else "opening_without_shop"].format(
        customer_name_greeting=greeting, shop_name=shop,
    )
    happened = PROMISE_PROPOSAL_COPY["happened"].format(
        items=_listed(_grouped_entries(items)), order_ref_short=order_ref_short,
    )
    return " ".join((opening, happened, PROMISE_PROPOSAL_COPY[proposal].format(**values)))


def _listed(parts: list[str]) -> str:
    """ "A", "A e B", "A, B e C"."""
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " e " + parts[-1]


def _grouped_entries(items: list[dict[str, str]]) -> list[str]:
    """Uma oração por situação: os itens na mesma situação (e no mesmo dia) juntos.

    A ordem é a da primeira aparição de cada situação. A falta em parte fica sozinha:
    cada item diz quanto falta dele.
    """
    groups: dict[tuple[str, str], list[str]] = {}
    order: list[tuple[str, ...]] = []
    for index, item in enumerate(items):
        situation, day = str(item["situation"]), str(item.get("day", ""))
        if situation in PROMISE_ITEMS_SITUATION:
            key = (situation, day)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(str(item["name"]))
        else:
            order.append(("single", str(index)))
    entries = []
    for key in order:
        if key[0] == "single":
            item = items[int(key[1])]
            entries.append(PROMISE_ITEM_SITUATION[item["situation"]].format(
                item=item["name"], day=item.get("day", ""), lacking=item.get("lacking", ""),
            ))
            continue
        situation, day = key
        names = groups[key]
        if len(names) == 1:
            entries.append(PROMISE_ITEM_SITUATION[situation].format(item=names[0], day=day, lacking=""))
        else:
            entries.append(PROMISE_ITEMS_SITUATION[situation].format(item=_listed(names), day=day))
    return entries


def plain_bodies() -> dict[str, str]:
    """Os corpos sem o `*negrito*` do WhatsApp — para o e-mail."""
    return {event: copy["body"].replace("*", "") for event, copy in CUSTOMER_COPY.items()}


def subjects() -> dict[str, str]:
    return {event: copy["subject"] for event, copy in CUSTOMER_COPY.items()}


def sms_bodies() -> dict[str, str]:
    """Os corpos em ASCII: acento fora do GSM-7 força UCS-2 e dobra o custo do SMS.

    Só o fallback. O texto do Admin, que vale quando existe, segue acentuado.
    """
    return {event: _gsm_ascii(copy["body"].replace("*", "")) for event, copy in CUSTOMER_COPY.items()}


def _gsm_ascii(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    ascii_only = "".join(ch for ch in decomposed if ord(ch) < 128)
    # Emoji some por inteiro; o espaço que o antecedia não fica pendurado.
    return "\n".join(" ".join(line.split()) for line in ascii_only.split("\n"))


#: Nomes genéricos que o lifecycle pede e o envio só qualifica depois
#: (``order_ready`` vira ``order_ready_pickup``/``order_ready_delivery``). Quando o
#: envio falha antes de qualificar, a diretiva fica com o genérico, e a tela lia
#: "Order ready" (beta 06/11, W3).
_GENERIC_TEMPLATE_LABELS = {
    "order_ready": "Pedido pronto",
}


def template_label(template: str) -> str:
    """O nome do aviso na língua de quem opera ("Pedido pronto"), nunca a chave."""
    from shopman.shop.services.marketing_platform_configuration import WHATSAPP_EVENT_LABELS

    key = str(template or "")
    return (
        WHATSAPP_EVENT_LABELS.get(key)
        or _GENERIC_TEMPLATE_LABELS.get(key)
        or key.replace("_", " ").strip().capitalize()
        or "Aviso"
    )
