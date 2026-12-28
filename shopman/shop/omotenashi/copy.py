"""Omotenashi copy — single registry of user-facing interface strings.

This module holds the **defaults** (in code). Operators can override any entry
via the admin-backed `OmotenashiCopy` model; the resolver cascades from the
most specific (key + moment + audience) to the code-level default and always
returns a `CopyEntry`.

Keys follow UPPER_SNAKE_CASE; one key ⇒ one UX moment. A moment of "*" means
"same copy in every moment"; an audience of "*" means "same copy for anyone".

See docs/omotenashi.md and docs/plans/completed/OMOTENASHI-PLAN.md.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

from collections.abc import Iterable
from dataclasses import dataclass

from .context import (
    ALL_MOMENTS,
    AUDIENCE_ANON,
    AUDIENCE_NEW,
    AUDIENCE_RETURNING,
    AUDIENCE_VIP,
    MOMENT_ALMOCO,
    MOMENT_FECHADO,
    MOMENT_FECHANDO,
    MOMENT_MADRUGADA,
    MOMENT_MANHA,
    MOMENT_TARDE,
)

WILDCARD = "*"


@dataclass(frozen=True)
class CopyEntry:
    title: str = ""
    message: str = ""

    def __bool__(self) -> bool:
        return bool(self.title or self.message)


# ── Defaults ───────────────────────────────────────────────────────────
#
# Layout: OMOTENASHI_DEFAULTS[key][moment][audience] = CopyEntry
# Use WILDCARD ("*") for the moment/audience axis when tone doesn't shift.

OMOTENASHI_DEFAULTS: dict[str, dict[str, dict[str, CopyEntry]]] = {
    # ── PWA storefront ────────────────────────────────────────────
    "PWA_OFFLINE_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="A loja ficou sem conexão")},
    },
    "PWA_OFFLINE_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sem conexão agora. Assim que a internet voltar, você continua de onde parou.")},
    },
    "PWA_OFFLINE_RETRY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Tentar de novo")},
    },
    "PWA_INSTALL_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="A loja mais perto de você")},
    },
    "PWA_INSTALL_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Instale para abrir o cardápio e seus pedidos direto da Tela de Início.")},
    },
    "PWA_INSTALL_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Instalar")},
    },
    "PWA_INSTALL_DISMISS_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Agora não")},
    },
    # O passo a passo de instalação NÃO mora aqui, e a razão é de natureza: ele é fato
    # de plataforma e muda com o navegador de quem está lendo. Chave de copy é uma só
    # para todo mundo, então virava "no Safari, toque em Compartilhar" para quem estava
    # no Chrome, no Firefox ou dentro do navegador do WhatsApp — não é voz da casa, é
    # erro de fato. Quem escreve os passos é `installPlan()`, em
    # `surfaces/*/app/utils/installGuide.ts`. Daqui sai só o convite: título e botões.
    "PWA_MANUAL_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Coloque a loja na Tela de Início")},
    },
    "PWA_MANUAL_DONE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Já adicionei")},
    },
    # Aviso que BLOQUEIA a tela até o toque (D9): a mensagem tira a dúvida que o
    # bloqueio cria, "vou perder a sacola?". A sacola mora no servidor e sobrevive.
    "PWA_UPDATE_TITLE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="A loja tem uma versão nova",
                message="Atualize para continuar. Sua sacola fica guardada.",
            )
        },
    },
    "PWA_UPDATE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Atualizar")},
    },

    # ── Cart empty ────────────────────────────────────────────────
    "CART_EMPTY": {
        MOMENT_MADRUGADA: {
            WILDCARD: CopyEntry(
                title="Acordou cedo?",
                message="Abrimos em breve. Pode ir escolhendo o que quer.",
            ),
        },
        MOMENT_MANHA: {
            AUDIENCE_ANON: CopyEntry(
                title="Sacola vazia",
                message="Pão fresquinho acabou de ficar pronto.",
            ),
            AUDIENCE_RETURNING: CopyEntry(
                title="Vamos montar seu café da manhã?",
                message="Quer repetir o de sempre?",
            ),
            WILDCARD: CopyEntry(
                title="Vamos montar seu café da manhã?",
                message="Pão fresquinho acabou de ficar pronto.",
            ),
        },
        MOMENT_ALMOCO: {
            WILDCARD: CopyEntry(
                title="Já almoçou?",
                message="Fuja do óbvio com nossos sanduíches, tartines e sobremesas.",
            ),
        },
        MOMENT_TARDE: {
            WILDCARD: CopyEntry(
                title="Um café da tarde?",
                message="Encontre refúgio nas nossas delícias artesanais e bebidas especiais.",
            ),
        },
        MOMENT_FECHANDO: {
            WILDCARD: CopyEntry(
                title="Ainda dá tempo",
                message="Últimos pedidos do dia.",
            ),
        },
        MOMENT_FECHADO: {
            WILDCARD: CopyEntry(
                title="Já fechamos por hoje",
                message="Você pode encomendar para o próximo dia.",
            ),
        },
    },

    # ── Product states ────────────────────────────────────────────

    # ── Checkout microcopy ────────────────────────────────────────
    "CHECKOUT_SWITCH_ACCOUNT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Trocar conta?")},
    },
    "CHECKOUT_SWITCH_ACCOUNT_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você vai sair desta conta para entrar com outro telefone. Sua sacola continua guardada.")},
    },
    "CHECKOUT_SWITCH_ACCOUNT_KEEP_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Manter conta")},
    },
    "CHECKOUT_SWITCH_ACCOUNT_CONFIRM_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Trocar conta")},
    },
    "CHECKOUT_WHEN_REQUIRED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Escolha data e horário para seguir.")},
    },
    # "Economize até R$ 12,00" não dizia por que "até": o valor é o SALDO, e o desconto
    # para no total do pedido. Dizer de quem é o teto responde a pergunta sem o cliente
    # precisar ligar a chave para descobrir.
    "CHECKOUT_LOYALTY_SAVINGS_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seus pontos cobrem até")},
    },
    # Mensagem de economia do grupo comercial. O texto por grupo é
    # PriceTier.metadata.savings_message; este é o padrão. {amount} e {group}
    # são interpolados pelo modifier (decisão do dono, 14/10/2026).
    "CHECKOUT_GROUP_SAVINGS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Hoje você economizou {amount} por ser {group}")},
    },
    "CHECKOUT_CONFIRM_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Enviar pedido")},
    },

    # ── Cart microcopy ────────────────────────────────────────────
    # Discount-line labels for the rule-driven pricing modifiers. Generic by
    # function; a deployment overrides with its brand wording (e.g.
    # "Hora da Xepa") via an OmotenashiCopy row.
    "CART_DISCOUNT_LABEL_TIME_WINDOW": {
        WILDCARD: {WILDCARD: CopyEntry(title="Happy Hour")},
    },
    "CART_UNAVAILABLE_BANNER": {
        WILDCARD: {WILDCARD: CopyEntry(message="O estoque de alguns itens mudou. Veja as opções em cada item abaixo.")},
    },
    # Aviso da linha em LISTA DE ESPERA na sacola: orienta o cliente a enviar o
    # pedido para entrar na fila com prioridade (decisão Pablo 2026-07-14). O
    # "avisamos quando ficar pronto" migrou para a revisão do pedido.
    "CART_WAITLIST_NOTICE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Envie o pedido para garantir a sua prioridade.")},
    },
    # Data prevista da fornada na linha em lista de espera. ``{date}`` vira
    # "hoje" / "amanhã" / "sábado, 19/07" na presentation da sacola.
    "CART_WAITLIST_PLANNED_DATE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Previsto para {date}")},
    },
    # Motivos do botão de checkout desabilitado — antes hardcoded na presentation,
    # agora no registro para o operador reescrever como qualquer outra microcopy.
    "CART_CHECKOUT_BLOCK_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sacola vazia.")},
    },
    "CART_CHECKOUT_BLOCK_UNAVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Revise os itens que não estão disponíveis agora antes de finalizar.")},
    },
    "CART_CHECKOUT_BLOCK_MIN_ORDER": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido mínimo não atingido.")},
    },
    "CART_CHECKOUT_BLOCK_CHANNEL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Checkout indisponível para este canal.")},
    },
    # Título do cross-sell na página de produto (descoberta lateral por
    # keywords). Antes hardcoded na tela; agora admin-configurável.
    "PRODUCT_CROSS_SELL_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Você também pode gostar")},
    },
    # "Me avise quando disponível" — CTA de reposição no erro de esgotado do carrinho
    # (reaproveita o fluxo de StockAlertSubscribe já existente).
    "SOLDOUT_NOTIFY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Me avise quando disponível")},
    },
    # Checkout recusado por dia/horário fechado: enquadra a encomenda como caminho
    # adiante, em vez de só "escolha outra data".
    "CHECKOUT_CLOSED_PREORDER_HINT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você pode encomendar para o próximo dia disponível.")},
    },
    "MIN_ORDER_WARNING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Adicionar mais itens")},
    },
    "MIN_ORDER_WARNING_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Faltam")},
    },
    "MIN_ORDER_WARNING_MIDDLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="para o pedido mínimo de")},
    },

    # ── Menu empty state ──────────────────────────────────────────
    # Catálogo sem itens no canal (loja em preparo). Copy configurável no
    # payload do menu; o Vue mantém fallback só durante o carregamento.
    "CATALOG_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Cardápio em preparo",
            message="Estamos preparando as novidades. Volte em breve!",
        )},
    },
    # Busca client-side sem resultado — orienta a ajustar/limpar em vez de um beco.
    "SEARCH_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Nada por aqui",
            message="Não encontramos esse item. Tente outro termo ou veja o cardápio completo.",
        )},
    },
    "SEARCH_EMPTY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ver cardápio completo")},
    },

    # ── Home sections ─────────────────────────────────────────────
    "HOME_HERO_ORDER_TITLE_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="Peça. Acompanhe.")},
    },
    "HOME_HERO_ORDER_TITLE_SUFFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aproveite.")},
    },
    "HOME_HERO_ORDER_SUBTITLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Retire na loja ou receba em casa.")},
    },
    "HOME_HERO_REORDER_TITLE_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="Quer repetir seu")},
    },
    "HOME_HERO_REORDER_TITLE_SUFFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="último pedido")},
    },
    "HOME_HERO_REORDER_SUBTITLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Os itens do seu último pedido voltam para a sacola.")},
    },
    "HOME_HERO_HANDMADE_SUBTITLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Do forno para a sua mesa.")},
    },
    "HOME_HERO_HANDMADE_TITLE_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="Feito à mão,")},
    },
    "HOME_HERO_HANDMADE_TITLE_SUFFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="todo dia")},
    },
    "HOME_MENU_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ver cardápio")},
    },
    "HOME_BIRTHDAY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ver minha oferta de aniversário")},
    },
    "HOME_FULL_MENU_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ver cardápio completo")},
    },
    "HOME_AVAILABILITY_HEADING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Direto do forno",
                message="Disponibilidade em tempo real",
            ),
        },
    },
    # O rail da home sem fornada recente nele: os mais pedidos e o cardápio.
    "HOME_FEATURED_HEADING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Os mais pedidos",
                message="Disponibilidade em tempo real",
            ),
        },
    },
    # O rail da home sem fornada recente e sem mais pedidos: a ordem do cardápio.
    "HOME_MENU_RAIL_HEADING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Do nosso cardápio",
                message="Disponibilidade em tempo real",
            ),
        },
    },
    "HOME_HOW_IT_WORKS_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Como funciona")},
    },
    "HOME_FAQ_HEADING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Dúvidas frequentes",
                message="Respostas diretas para você decidir o próximo passo.",
            ),
        },
    },
    "HOME_HOW_ONLINE_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Peça online")},
    },
    "HOME_HOW_STORE_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Visite a loja")},
    },
    "HOME_HOW_STEP_CHOOSE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Escolha")},
    },
    "HOME_HOW_STEP_PAY": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pague")},
    },
    "HOME_HOW_STEP_FULFILL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Retire ou Receba")},
    },
    "HOME_HOW_SELF_SERVICE_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pães no autosserviço")},
    },
    "HOME_HOW_COUNTER_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cafés e doces no balcão")},
    },
    "HOME_HOW_HOURS_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Horários")},
    },
    "HOME_HOW_HOURS_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Consulte nossos horários")},
    },
    "HOME_TOMORROW_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Amanhã")},
    },
    "HOME_WHATSAPP_CTA_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Falar pelo WhatsApp")},
    },
    "HOW_IT_WORKS_META_DESCRIPTION": {
        WILDCARD: {WILDCARD: CopyEntry(message="Saiba como fazer seu pedido. Pedido online ou visita na loja.")},
    },
    "HOW_IT_WORKS_INTRO": {
        WILDCARD: {WILDCARD: CopyEntry(message="Do pedido à retirada, sem complicação.")},
    },
    "HOW_ONLINE_CHOOSE_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Navegue pelo cardápio e adicione à sacola. A disponibilidade aparece em tempo real.")},
    },
    "HOW_ONLINE_PAY_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pague pelo método disponível. O acompanhamento mostra quando o pagamento for confirmado.")},
    },
    "HOW_ONLINE_TRACK_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Acompanhe o status do pedido em tempo real. Retire na loja ou receba em casa.")},
    },
    "HOW_STORE_SELF_SERVICE_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Escolha direto da prateleira. Pese, embale e leve ao caixa.")},
    },
    "HOW_STORE_COUNTER_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Peça ao atendente. Preparamos na hora.")},
    },
    "HOW_PREORDER_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Encomendas com até {window} de antecedência.")},
    },
    "HOW_TRACKING_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Use seu telefone para consultar o status dos pedidos a qualquer momento.")},
    },
    "HOW_DELIVERY_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Entregamos em")},
    },
    "HOW_DELIVERY_SUFFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Retirada na loja no horário de funcionamento.")},
    },
    "HOW_QUALITY_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Produção artesanal com fermentação natural. Ingredientes selecionados.")},
    },
    "HOME_WHATSAPP_CTA": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Dúvidas? Ou algum pedido especial?",
                message="Respondemos rápido, de pessoa para pessoa.",
            ),
        },
    },
    # A mesma chamada quando a Concierge atende o WhatsApp da casa (OC-06): quem responde
    # primeiro é a assistente virtual (R8), e a home não promete pessoa para pessoa.
    "HOME_WHATSAPP_CTA_CONCIERGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Dúvidas? Ou algum pedido especial?",
                message="Nossa assistente virtual responde e chama a equipe quando precisa. Se preferir falar com uma pessoa, é só pedir.",
            ),
        },
    },

    # ── Tracking tail ─────────────────────────────────────────────
    "TRACKING_PAGE_META_DESCRIPTION": {
        WILDCARD: {WILDCARD: CopyEntry(message="Acompanhe seu pedido")},
    },
    "TRACKING_PAGE_KICKER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Acompanhamento")},
    },
    "TRACKING_ORDER_REF_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pedido")},
    },
    "TRACKING_REORDER_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Repetir pedido")},
    },
    "TRACKING_MENU_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ver cardápio")},
    },
    "TRACKING_SUPPORT_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ajuda")},
    },
    "TRACKING_ACTION_CANCEL_ORDER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cancelar pedido")},
    },
    "TRACKING_ACTION_RATE_ORDER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Avaliar pedido")},
    },
    "TRACKING_ACTION_MOCK_CONFIRM_PAYMENT": {
        WILDCARD: {WILDCARD: CopyEntry(title="Capturar pagamento teste")},
    },
    "TRACKING_PROGRESS_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Etapas do pedido")},
    },
    "TRACKING_LIVE_BADGE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Ao vivo")},
    },
    "TRACKING_POLLING_BADGE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Atualização periódica")},
    },
    "TRACKING_FINISHED_BADGE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Finalizado")},
    },
    "TRACKING_TOTAL_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Total")},
    },
    "TRACKING_DELIVERY_FEE_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Entrega")},
    },
    "TRACKING_PROMISE_FALLBACK_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Acompanhando seu pedido")},
    },
    "TRACKING_PROMISE_FALLBACK_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Acompanhando atualizações do pedido.")},
    },
    "TRACKING_RETRY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Tentar novamente")},
    },
    "TRACKING_NOT_FOUND_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pedido não encontrado")},
    },
    "TRACKING_NOT_FOUND_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Confira o link do pedido ou fale com a equipe.")},
    },
    "TRACKING_RATE_LIMIT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Atualização pausada por um instante")},
    },
    "TRACKING_CANCEL_SUCCESS_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pedido cancelado")},
    },
    "TRACKING_CANCEL_SUCCESS_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Recebemos o cancelamento. Acompanhe o status nesta página.")},
    },
    "TRACKING_CANCEL_FAILED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não foi possível cancelar este pedido agora.")},
    },
    # Antes de confirmar o cancelamento, o que acontece com o dinheiro. Antes do
    # preparo o cliente cancela pago ou não, e o valor volta inteiro (dono, 06/11/2026).
    "TRACKING_CANCEL_MONEY_REFUND_PIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="O preparo ainda não começou. Cancelamos agora e devolvemos os {amount} do seu Pix para a mesma conta.")},
    },
    "TRACKING_CANCEL_MONEY_REFUND_CARD": {
        WILDCARD: {WILDCARD: CopyEntry(message="O preparo ainda não começou. Cancelamos agora e estornamos os {amount} no seu cartão.")},
    },
    "TRACKING_CANCEL_MONEY_CARD_HOLD": {
        WILDCARD: {WILDCARD: CopyEntry(message="A reserva no seu cartão será desfeita, e nada será cobrado.")},
    },
    "TRACKING_CANCEL_MONEY_NOTHING_CHARGED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nada foi cobrado até agora.")},
    },
    "TRACKING_MOCK_PAYMENT_SUCCESS_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagamento teste capturado")},
    },
    "TRACKING_MOCK_PAYMENT_SUCCESS_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Atualizamos o pedido com o estado financeiro simulado.")},
    },
    "TRACKING_MOCK_PAYMENT_FAILED_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Não foi possível capturar o pagamento teste")},
    },
    "TRACKING_MOCK_PAYMENT_FAILED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Atualize o pedido e tente novamente.")},
    },
    "TRACKING_RATING_SUCCESS_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Avaliação registrada")},
    },
    "TRACKING_RATING_FAILED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não foi possível registrar a avaliação agora.")},
    },
    "TRACKING_RATING_COMMENT_PLACEHOLDER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Comentário opcional")},
    },
    "TRACKING_RATING_COMMENT_ARIA_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Comentário da avaliação")},
    },
    "TRACKING_RATING_SUBMIT_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Enviar avaliação")},
    },
    # Depois que o preparo começou, no lugar do cancelar: falar com o responsável.
    "TRACKING_CANCELLATION_CONTACT_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Quero falar com o responsável")},
    },
    "TRACKING_CANCELLATION_CONTACT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Quer cancelar?")},
    },
    # Depois que o cliente pediu o contato, "Quer cancelar?" mente: a pergunta já
    # foi respondida. O título vira a confirmação do que aconteceu.
    "TRACKING_CANCELLATION_CONTACT_DONE_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Contato solicitado")},
    },
    "TRACKING_CANCELLATION_CONTACT_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="O preparo já começou e o pedido é feito para você, então ele não pode mais ser cancelado. Se algo não está certo, fale com o responsável.")},
    },
    "TRACKING_RATING_CONTACT_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Quero falar com o responsável")},
    },
    "TRACKING_RATING_CONTACT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Sentimos muito que não foi como você esperava")},
    },
    "TRACKING_RATING_CONTACT_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="O responsável pela casa te chama no WhatsApp para entender o que houve.")},
    },
    "TRACKING_RATING_CONTACT_DONE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Combinado. O responsável pela casa vai te chamar no WhatsApp.")},
    },
    "TRACKING_RATING_GOOGLE_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Quer contar no Google também?")},
    },
    "TRACKING_RATING_GOOGLE_SHARE_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Coisa boa é pra compartilhar")},
    },
    "TRACKING_RATING_GOOGLE_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sua opinião ajuda outras pessoas a conhecer a casa.")},
    },
    "TRACKING_RATING_GOOGLE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Avaliar no Google")},
    },
    "TRACKING_RATING_GOOGLE_COPIED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Ao tocar, copiamos seu comentário. No Google, toque no campo de texto e cole.")},
    },
    "TRACKING_SUPPORT_WHATSAPP_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Oi! Preciso de ajuda com o pedido {order_ref}.")},
    },
    # Rótulo enxuto do countdown quando o prazo é a loja conferir disponibilidade
    # (deadline_kind="availability"). Consolidou o antigo par prefix/suffix num rótulo.
    "TRACKING_AUTO_CONFIRM_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Resposta em:")},
    },
    "TRACKING_STATUS_PAYMENT_PENDING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aguardando pagamento")},
    },
    "TRACKING_STATUS_PAYMENT_EXPIRED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagamento expirado")},
    },
    # Pedido cancelado cujo dinheiro já voltou / ainda está voltando (lista da Conta).
    "TRACKING_STATUS_REFUNDED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Devolvido")},
    },
    "TRACKING_STATUS_REFUND_IN_PROGRESS": {
        WILDCARD: {WILDCARD: CopyEntry(title="Devolução em andamento")},
    },
    "TRACKING_STATUS_WAITING_STORE_CONFIRMATION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aguardando a loja")},
    },
    "TRACKING_STATUS_CARD_AUTHORIZED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagamento autorizado")},
    },
    "TRACKING_STATUS_CARD_CAPTURE_FAILED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cobrança não concluída")},
    },
    "TRACKING_STATUS_READY_DELIVERY": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aguardando entregador")},
    },
    "TRACKING_STATUS_READY_PICKUP": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pronto para retirada")},
    },
    # Encomenda agendada (WP-D): pedido confirmado com data futura, entre a
    # confirmação e o dia combinado. ``{when}`` vira "sábado, 19/07 · A partir
    # das 09h" na presentation.
    "TRACKING_STATUS_PREORDER_SCHEDULED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Encomenda confirmada")},
    },
    "TRACKING_PROMISE_PREORDER_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Encomenda confirmada")},
    },
    "TRACKING_PROMISE_PREORDER_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido garantido para {when}. Preparamos tudo fresco no dia.")},
    },
    "TRACKING_PROMISE_PREORDER_MESSAGE_NO_DATE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido garantido. Preparamos tudo fresco no dia combinado.")},
    },
    # Títulos do PAINEL de status: manchete, com o substantivo. Os marcos da
    # linha do tempo (TRACKING_STEP_*) são curtos porque a lista inteira já é
    # sobre o pedido — repetir "Pedido" sete vezes era ruído.
    "TRACKING_PROMISE_RECEIVED_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pedido recebido")},
    },
    "TRACKING_PROMISE_PAYMENT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagamento recebido")},
    },
    "TRACKING_PROMISE_READY_PICKUP_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pronto para retirada")},
    },
    "TRACKING_PROMISE_DISPATCHED_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Saiu para entrega")},
    },
    "TRACKING_STEP_RECEIVED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Recebido")},
    },
    "TRACKING_STEP_AVAILABILITY_CONFIRMED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aceito")},
    },
    "TRACKING_STEP_PAYMENT_CONFIRMED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pago")},
    },
    "TRACKING_STEP_PREPARING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Em preparo")},
    },
    "TRACKING_STEP_READY_PICKUP": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pronto")},
    },
    "TRACKING_STEP_READY_DELIVERY": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pronto")},
    },
    "TRACKING_STEP_READY_GENERIC": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pronto")},
    },
    # Pronto para entrega, um fato por momento da corrida até a coleta (L2 da
    # revisão das Entregas, decisão 7 = B do dono, 16/11/2026). Sem "corrida",
    # "aceite" nem o nome da empresa de entrega; sem prometer aviso. ``{driver}``
    # é o primeiro nome do entregador ("o entregador" quando não há nome).
    "TRACKING_DELIVERY_WAITING_COURIER": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Seu pedido está pronto",
                message="Logo sai para entrega.",
            ),
        },
    },
    "TRACKING_DELIVERY_COURIER_CALLED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Seu pedido está pronto",
                message="Estamos chamando o entregador.",
            ),
        },
    },
    "TRACKING_DELIVERY_COURIER_LATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Seu pedido está pronto",
                message="Está demorando mais que o normal. Seguimos chamando o entregador.",
            ),
        },
    },
    "TRACKING_DELIVERY_COURIER_REPLACED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="{driver} não pôde vir",
                message="Estamos chamando outro entregador.",
            ),
        },
    },
    "TRACKING_DELIVERY_COURIER_COMING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="{driver} vem buscar seu pedido",
                message="Chega à loja por volta de {eta}.",
            ),
        },
    },
    "TRACKING_DELIVERY_COURIER_COMING_NO_ETA": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu pedido está pronto.")},
    },
    "TRACKING_DELIVERY_COURIER_AT_STORE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="{driver} chegou à loja",
                message="Logo sai com seu pedido.",
            ),
        },
    },
    "TRACKING_STEP_DISPATCHED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Saiu para entrega")},
    },
    "TRACKING_STEP_DELIVERED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Entregue")},
    },
    "TRACKING_STEP_COMPLETED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Concluído")},
    },
    "TRACKING_STEP_CANCELLED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cancelado")},
    },
    # O dinheiro que voltou, como marco do Histórico do pedido (com valor e hora).
    "TRACKING_STEP_REFUNDED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Devolvido")},
    },
    "TRACKING_CANCELLED_REASON_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Motivo do cancelamento")},
    },
    # Pedido cancelado: o destino do dinheiro numa frase, com o valor. {amount}
    # chega pronto ("R$ 13,60").
    "TRACKING_MONEY_REFUNDED_PIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Devolvemos os {amount} do seu Pix para a mesma conta.")},
    },
    "TRACKING_MONEY_REFUNDED_CARD": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estornamos os {amount} no seu cartão. O valor volta na fatura no prazo do seu banco.")},
    },
    "TRACKING_MONEY_REFUNDING_PIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos devolvendo os {amount} do seu Pix para a mesma conta.")},
    },
    "TRACKING_MONEY_REFUNDING_CARD": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos estornando os {amount} no seu cartão. O valor volta na fatura no prazo do seu banco.")},
    },
    "TRACKING_MONEY_LATE_PIX_REFUNDED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu Pix de {amount} chegou depois do prazo, e devolvemos o valor para a mesma conta.")},
    },
    "TRACKING_MONEY_LATE_PIX_REFUNDING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu Pix de {amount} chegou depois do prazo. Estamos devolvendo o valor para a mesma conta.")},
    },
    "TRACKING_MONEY_CARD_HOLD_RELEASED": {
        WILDCARD: {WILDCARD: CopyEntry(message="A reserva no seu cartão foi desfeita, e nada foi cobrado.")},
    },
    "TRACKING_MONEY_NOTHING_CHARGED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nada foi cobrado.")},
    },
    "TRACKING_PROMISE_COMPLETED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Obrigada pela preferência!")},
    },
    "TRACKING_STEP_RETURNED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Devolvido")},
    },
    "TRACKING_PAYMENT_REQUESTED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Falta só o pagamento",
            ),
        },
    },
    "TRACKING_PAYMENT_PIX_READY_MESSAGE_NEW": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
            ),
        },
    },
    "TRACKING_PAYMENT_PIX_READY_MESSAGE_ACCEPTED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pedido aceito. Pague com o Pix abaixo. A confirmação do Pix é automática; acompanhe os próximos passos por aqui.",
            ),
        },
    },
    "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pague com o Pix abaixo para confirmar sua encomenda para {when}.",
            ),
        },
    },
    "TRACKING_PAYMENT_PIX_PREORDER_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pague com o Pix abaixo para confirmar sua encomenda.",
            ),
        },
    },
    "TRACKING_PROMISE_PIX_ACTION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Copiar código Pix")},
    },
    "TRACKING_PROMISE_CARD_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pague com cartão")},
    },
    "TRACKING_PROMISE_CARD_MESSAGE_NEW": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Finalize no ambiente seguro para autorizar o cartão e acompanhar o pedido por aqui.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_MESSAGE_DEADLINE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Finalize no ambiente seguro até {deadline} para garantir o pedido.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_MESSAGE_ACCEPTED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Finalize no ambiente seguro para seguir com o pedido aceito.",
            ),
        },
    },
    # O LINK de pagamento (pedido remoto anotado no balcão): a encomenda só é
    # liberada contra o pagamento, e o cliente lê até quando — o mesmo prazo do
    # aviso por WhatsApp e da tela do PDV.
    "TRACKING_PROMISE_LINK_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pague pelo link")},
    },
    "TRACKING_PROMISE_LINK_MESSAGE_DEADLINE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Anotamos seu pedido. Pague até {deadline} para garantir.",
            ),
        },
    },
    "TRACKING_PROMISE_LINK_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Anotamos seu pedido. Finalize o pagamento no ambiente seguro para garantir.",
            ),
        },
    },
    "TRACKING_PROMISE_LINK_FOOTNOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Se o prazo passar, liberamos a reserva e avisamos você.")},
    },
    # A mesma consequência quando a frase do estado não diz o prazo (cartão
    # recusado, encomenda): a nota diz qual, para não apontar um prazo invisível.
    "TRACKING_PROMISE_CARD_DEADLINE_FOOTNOTE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Se o pagamento não for feito até {deadline}, liberamos a reserva e avisamos você.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_PREORDER_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Finalize no ambiente seguro para garantir sua encomenda para {when}.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_PREORDER_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Finalize no ambiente seguro para garantir sua encomenda.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_ACTION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagar com cartão")},
    },
    "TRACKING_PROMISE_RETRY_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Não conseguimos preparar o pagamento")},
    },
    "TRACKING_PROMISE_RETRY_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Seu pedido está registrado. Tente gerar o pagamento de novo e, se não der, fale conosco.",
            ),
        },
    },
    "TRACKING_PROMISE_CARD_OFF": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Pague com Pix",
                message=(
                    "O cartão não está disponível agora, e nada foi cobrado. "
                    "Pague com Pix para seguirmos com o seu pedido."
                ),
            ),
        },
    },
    "TRACKING_PROMISE_RETRY_ACTION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Tentar novamente")},
    },
    "TRACKING_PROMISE_PIX_PREPARING_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Gerando seu Pix")},
    },
    "TRACKING_PROMISE_PIX_PREPARING_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido aceito. O código Pix aparece aqui em instantes.")},
    },
    "TRACKING_PROMISE_PIX_PREPARING_WAITLIST_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Estamos gerando o Pix da sua reserva. O código aparece aqui em instantes.",
            ),
        },
    },
    "TRACKING_PROMISE_PIX_PREPARING_PREORDER_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Estamos gerando o Pix da sua encomenda. O código aparece aqui em instantes.",
            ),
        },
    },
    "TRACKING_PAYMENT_TIME_LEFT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Prazo para pagar:")},
    },
    "TRACKING_PAYMENT_EXPIRED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Pagamento expirado",
                message="O prazo para pagar acabou e cancelamos o pedido.",
            ),
        },
    },
    "TRACKING_CARD_AUTHORIZED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Pagamento autorizado",
            ),
        },
    },
    # A cobrança do cartão não passou depois do aceite e o cliente paga de novo.
    "TRACKING_PROMISE_CARD_REPAYMENT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="A cobrança no cartão falhou")},
    },
    "TRACKING_PROMISE_CARD_REPAYMENT_PIX_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Nada foi cobrado. Pague com Pix ou com outro cartão até {deadline} para seguirmos com o seu pedido.",
            ),
        },
    },
    "TRACKING_PROMISE_REPAYMENT_PIX_ACTION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagar com Pix")},
    },
    "TRACKING_PROMISE_CARD_REPAYMENT_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Nada foi cobrado. Pague com outro cartão até {deadline} para seguirmos com o seu pedido.",
            ),
        },
    },
    # A cobrança do cartão autorizado foi recusada no aceite.
    "TRACKING_CARD_CAPTURE_FAILED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Não conseguimos cobrar o cartão",
                message="A cobrança no seu cartão falhou, e nada foi cobrado. A loja já foi avisada; acompanhe por aqui.",
            ),
        },
    },
    # O pedido aberto só pelo link do aviso (DEV-2026-093): o convite para entrar no
    # lugar de cancelar, avaliar e pedir de novo. ``{gestures}`` é a lista do que
    # pede a entrada ("cancelar o pedido ou avaliar"); o título é o botão.
    "TRACKING_LOGIN_INVITE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Entrar com meu telefone",
                message="Para {gestures}, entre com seu telefone.",
            ),
        },
    },
    "TRACKING_PROMISE_UPDATED_NOW": {
        WILDCARD: {WILDCARD: CopyEntry(title="Atualizado agora")},
    },
    "TRACKING_PROMISE_LABEL_DEADLINE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Prazo:")},
    },
    # Affordância enxuta quando o dado está velho (um poll falhou): vira um "Atualizar"
    # tocável ao lado do carimbo de frescor, no lugar do técnico "reconectando…".
    "TRACKING_PROMISE_STALE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Atualizar")},
    },
    # Pago e conferindo é UM momento: a frase absorve o fato do pagamento em vez
    # de empilhar um "Pagamento recebido." solto (o histórico já registra o passo).
    "TRACKING_PROMISE_AVAILABILITY_MESSAGE_PAID": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pagamento recebido. Estamos conferindo a disponibilidade. Se não conseguirmos confirmar, devolvemos o valor.")},
    },
    "TRACKING_PROMISE_AVAILABILITY_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos conferindo a disponibilidade. Avisamos em seguida.")},
    },
    # O ramo com data só é escolhido PORQUE a data existe — e a frase antiga a
    # descartava: quem pagou sabia menos do que quem só olhou a sacola, onde a loja já
    # tinha dito "Previsto para {date}". A gêmea `_NO_DATE` fica sem `{when}` de
    # propósito: ali a frase é verdadeira.
    # ⚠️ O COPY-WAITLIST-001 (storefront-surface-parity-contract) proíbe transformar a
    # data do lote em disponibilidade, e a varredura bloqueia a expressão que faz isso:
    # o hold planejado não está materializado. Por isso a frase mantém "fila de espera"
    # como termo canônico e a data entra como PREVISÃO, não como promessa.
    "TRACKING_PROMISE_WAITLIST_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua reserva está na fila de espera da fornada prevista para {when}. Avisamos quando ficar pronta.",
            ),
        },
    },
    "TRACKING_PROMISE_WAITLIST_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua reserva está na fila de espera. Avisamos quando estiver pronto.",
            ),
        },
    },
    # Com o cartão da fila na tela (fornada de hoje, nada cobrado), a frase principal
    # diz onde a reserva está e para quando é a fornada; quem promete o aviso é o
    # cartão, logo abaixo. As duas frases de cima seguem para quando o cartão não
    # aparece. "Fila de espera" e a data como previsão ficam (COPY-WAITLIST-001).
    "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua reserva está na fila de espera da fornada prevista para {when}.",
            ),
        },
    },
    "TRACKING_PROMISE_WAITLIST_MESSAGE_QUEUED_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua reserva está na fila de espera da fornada.",
            ),
        },
    },
    "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message=(
                    "Pagamento recebido. Sua reserva está na fila de espera da fornada "
                    "prevista para {when}. Avisamos quando ficar pronta."
                ),
            ),
        },
    },
    "TRACKING_PROMISE_WAITLIST_MESSAGE_PAID_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message=(
                    "Pagamento recebido. Sua reserva está na fila de espera. "
                    "Avisamos quando estiver pronto."
                ),
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua encomenda está reservada para {when}. Preparamos tudo fresco no dia.",
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Sua encomenda está reservada. Preparamos tudo fresco no dia combinado.",
            ),
        },
    },
    # Encomenda esperando a loja. Até quando a loja confirma ({until} = "até 8h40",
    # "até amanhã, sexta, às 10h") e para quando é a encomenda são frases
    # separadas (#2749): juntas, "A loja confirma sua encomenda para amanhã, a
    # partir das 15h" lia como se a confirmação fosse amanhã às 15h. Sem prazo
    # publicado há duas frases do aceite: ``_NO_UNTIL`` quando o dia da encomenda
    # vem logo depois (em ``..._IS_FOR``) e, por isso, não nomeia a encomenda; e
    # ``_NO_DATE`` quando não há dia combinado, e a frase a nomeia.
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(message="A loja confirma {until} e avisa por aqui."),
        },
    },
    # A mesma encomenda, já paga: o título diz "Pagamento recebido" e a frase
    # promete a devolução se a loja não puder confirmar.
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="A loja confirma {until} e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(message="A loja confirma e avisa por aqui."),
        },
    },
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="A loja confirma e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    # Para quando é ({when} = "amanhã, a partir das 15h"), em frase própria.
    "TRACKING_PROMISE_PREORDER_IS_FOR": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sua encomenda é para {when}.")},
    },
    "TRACKING_PROMISE_ORDER_IS_FOR": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu pedido é para {when}.")},
    },
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_PAID_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="A loja confirma sua encomenda e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_AWAITING_STORE_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(message="A loja confirma sua encomenda e avisa por aqui."),
        },
    },
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pagamento recebido. A loja confirma {until} e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pagamento recebido. A loja confirma e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    "TRACKING_PROMISE_PREORDER_WAIT_MESSAGE_PAID_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pagamento recebido. A loja confirma sua encomenda e avisa por aqui. Se não puder, devolvemos o valor.",
            ),
        },
    },
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos fechados agora. Conferimos seu pedido assim que abrirmos.")},
    },
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_NEXT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos fechados agora. Conferimos seu pedido quando abrirmos, {next}.")},
    },
    # Pago com a loja fechada: o pagamento entra na frase, como no store_checking.
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pagamento recebido. Estamos fechados agora e conferimos seu pedido assim que abrirmos. Se não conseguirmos confirmar, devolvemos o valor.")},
    },
    "TRACKING_PROMISE_CLOSED_HOURS_MESSAGE_PAID_NEXT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pagamento recebido. Estamos fechados agora e conferimos seu pedido quando abrirmos, {next}. Se não conseguirmos confirmar, devolvemos o valor.")},
    },
    # O último cartão foi recusado e a sessão segue aberta para outro.
    "TRACKING_PROMISE_CARD_DECLINED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="O cartão não foi aprovado",
                message="Nada foi cobrado. Tente de novo com outro cartão no ambiente seguro.",
            ),
        },
    },
    # Recusado, com o Pix como saída (decisão do dono, beta 06/11, F3).
    "TRACKING_PROMISE_CARD_DECLINED_PIX": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="O cartão não foi aprovado",
                message="Nada foi cobrado. Tente outro cartão no ambiente seguro ou pague com Pix.",
            ),
        },
    },
    "TRACKING_PROMISE_PIX_SWITCH_ACTION": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pagar com Pix")},
    },
    "TRACKING_PIX_SWITCH_REFUSED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Não deu para trocar para Pix agora. Atualize a página e confira o pagamento.",
            ),
        },
    },
    # Preparo é o estado mais longo do pedido: a mensagem diz quando fica pronto e
    # promete o aviso, sem rótulo "Previsão:" no meio da frase.
    "TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Avisamos assim que estiver pronto.")},
    },
    "TRACKING_PROMISE_PREPARING_MESSAGE_PICKUP_ETA": {
        WILDCARD: {WILDCARD: CopyEntry(message="Deve ficar pronto às {eta}. Avisamos quando estiver.")},
    },
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Avisamos quando sair para entrega.")},
    },
    # O {eta} é a hora em que o pedido fica PRONTO, e a frase diz isso.
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_ETA": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fica pronto por volta de {eta}. Avisamos quando sair para entrega.")},
    },
    # Entrega com janela combinada: a promessa é a janela ({when} = "hoje, 15:00 às 15:30").
    "TRACKING_PROMISE_PREPARING_MESSAGE_DELIVERY_WINDOW": {
        WILDCARD: {WILDCARD: CopyEntry(message="Entrega combinada para {when}. Avisamos quando sair.")},
    },
    # Título do painel leva reticências ("em curso"); a etapa da linha do tempo
    # segue "Preparando", senão o passo concluído apareceria com check E reticências.
    # Fallback da máquina de estados. Na prática quem cai aqui é o pedido JÁ
    # confirmado, sem pagamento digital pendente, antes de a cozinha começar
    # (balcão, dinheiro, iFood). Dizer "conferindo a disponibilidade" seria falso.
    "TRACKING_PROMISE_CONFIRMED_WAITING": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Pedido aceito",
                message="Acompanhe o andamento por aqui.",
            ),
        },
    },
    # Notas de rodapé: complemento opcional, sem rótulo, em tom secundário.
    # Só existem onde há consequência que o cliente não precisa ler primeiro.
    "TRACKING_PROMISE_PAYMENT_FOOTNOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Se o prazo acabar, o pedido cancela automaticamente e avisamos você.")},
    },
    "TRACKING_PROMISE_EXPIRED_FOOTNOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você pode pedir de novo quando quiser.")},
    },
    "TRACKING_PROMISE_PREPARING_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Preparando…")},
    },
    "TRACKING_PROMISE_READY_PICKUP_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Está esperando por você no balcão.")},
    },
    # Pronto, mas a janela combinada não começou ou a loja está fechada
    # ({when} = "hoje às 15h").
    "TRACKING_PROMISE_READY_PICKUP_MESSAGE_FROM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Já está separado. Pode retirar a partir de {when}.")},
    },
    "TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_NEW": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos conferindo a disponibilidade. Se não conseguirmos confirmar, devolvemos o valor.")},
    },
    "TRACKING_PROMISE_PAYMENT_CONFIRMED_MESSAGE_CONFIRMED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido aceito. Acompanhe o andamento por aqui.")},
    },
    "TRACKING_CARD_AUTHORIZED_MESSAGE_NEW": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Cartão autorizado. Acompanhe o pedido por aqui.",
            ),
        },
    },
    "TRACKING_CARD_AUTHORIZED_MESSAGE_CONFIRMED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Cartão autorizado. Pedido aceito; acompanhe o andamento por aqui.",
            ),
        },
    },
    # Cartão reservado esperando a loja: o prazo vai nesta frase, e o dia do
    # pedido em ``TRACKING_PROMISE_ORDER_IS_FOR`` (#2749). O verbo é "confirmar",
    # como na revisão do checkout e nas frases do Pix: um ato, um verbo só.
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="O valor está reservado no seu cartão e só é cobrado quando a loja confirmar, {until}.",
            ),
        },
    },
    # Sem prazo publicado e com o dia do pedido na frase seguinte: não nomeia o
    # pedido, para o substantivo não se repetir. Sem dia combinado, ``_NO_DATE``.
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_UNTIL": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="O valor está reservado no seu cartão e só é cobrado quando a loja confirmar.",
            ),
        },
    },
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="O valor está reservado no seu cartão e só é cobrado quando a loja confirmar seu pedido.",
            ),
        },
    },
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pedido aceito para {when}. Estamos cobrando o valor reservado no seu cartão.",
            ),
        },
    },
    "TRACKING_CARD_AUTHORIZED_WAITLIST_MESSAGE_ACCEPTED_NO_DATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Pedido aceito. Estamos cobrando o valor reservado no seu cartão.",
            ),
        },
    },
    # Courier terceirizado, sem rastreio de chegada: não prometemos aviso de
    # entrega. Damos a janela e deixamos o cliente fechar o loop pelo botão.
    "TRACKING_PROMISE_DISPATCHED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Está a caminho. Confirme aqui quando receber.")},
    },
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_ETA": {
        WILDCARD: {WILDCARD: CopyEntry(message="Chega por volta de {eta}. Confirme aqui quando receber.")},
    },
    # Com o nome de quem leva (decisão 7 = B): a frase aprovada pelo dono.
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_ETA": {
        WILDCARD: {WILDCARD: CopyEntry(message="{driver} está a caminho. Deve chegar por volta de {eta}.")},
    },
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER": {
        WILDCARD: {WILDCARD: CopyEntry(message="{driver} está a caminho.")},
    },
    # A posição do entregador vira texto (#2509): aos 80 m do endereço, a frase aprovada.
    "TRACKING_PROMISE_DISPATCHED_MESSAGE_DRIVER_NEAR": {
        WILDCARD: {WILDCARD: CopyEntry(message="{driver} está chegando.")},
    },
    # Só quando a posição envelhece (passou de 1 min): a frase diz de quando é.
    "TRACKING_PROMISE_DISPATCHED_POSITION_AGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Última posição há {age}.")},
    },
    "TRACKING_ACTION_CONFIRM_RECEIVED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Recebi meu pedido")},
    },
    # O link da TaOn para seguir o entregador, o mesmo do aviso de saída.
    "TRACKING_ACTION_TRACK_COURIER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Acompanhar o entregador")},
    },
    "TRACKING_PROMISE_RETURNED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido devolvido.")},
    },
    "TRACKING_ITEMS_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Itens do pedido")},
    },
    "TRACKING_DELIVERY_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Entrega")},
    },
    "TRACKING_PICKUP_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Retirada")},
    },
    "TRACKING_PICKUP_DIRECTIONS_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Como chegar")},
    },
    "TRACKING_TRACK_SHIPMENT": {
        WILDCARD: {WILDCARD: CopyEntry(title="Rastrear envio")},
    },
    "TRACKING_TRACK_SHIPMENT_WITH_CARRIER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Acompanhar via {carrier}")},
    },
    "TRACKING_CANCEL_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cancelar pedido?")},
    },
    "TRACKING_CANCEL_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Cancelar pedido")},
    },
    "TRACKING_CANCEL_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Vamos avisar a loja e atualizar o acompanhamento.")},
    },
    "TRACKING_CANCEL_YES": {
        WILDCARD: {WILDCARD: CopyEntry(title="Sim, cancelar")},
    },
    "TRACKING_CANCEL_BACK": {
        WILDCARD: {WILDCARD: CopyEntry(title="Voltar")},
    },

    # ── Fila de espera (WP-P2E) ───────────────────────────────────
    # A fila é uma compra em duas fases, e cada fase tem a sua voz. Esperar não
    # é promessa vaga ("nada foi cobrado ainda" é o que tira o medo); o chamado
    # é alegre mas tem prazo; a saída é dita sem culpa e com a porta aberta.
    "TRACKING_WAITLIST_WAITING_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Você está na fila")},
    },
    "TRACKING_WAITLIST_WAITING_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Quando a fornada ficar pronta, avisamos para você confirmar. Nada foi cobrado ainda.",
        )},
    },
    # O chamado é a frase principal do acompanhamento (título e mensagem da
    # promessa, estado ``waitlist_confirming``); o cartão da fila fica com o
    # relógio e o botão. {until} = "até 9h52". O título fala da cliente ("a sua
    # vez"), não da fornada, que é da casa. A palavra é "vaga", a mesma das
    # outras telas da fila ("A vaga passou a vez", "liberamos a sua vaga").
    "TRACKING_WAITLIST_CONFIRM_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Chegou a sua vez!")},
    },
    "TRACKING_WAITLIST_CONFIRM_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message=(
                "Confirme seu pedido {until} para garantir a sua vaga. "
                "Depois desse horário, ela passa para a próxima pessoa da fila."
            ),
        )},
    },
    "TRACKING_WAITLIST_CONFIRM_MESSAGE_NO_DEADLINE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Confirme seu pedido para garantir a sua vaga na fila.",
        )},
    },
    "TRACKING_WAITLIST_CONFIRM_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Confirmar meu pedido")},
    },
    "TRACKING_WAITLIST_CONFIRMED_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Confirmado, já vamos separar")},
    },
    "TRACKING_WAITLIST_RELEASED_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="A vaga passou a vez")},
    },
    "TRACKING_WAITLIST_RELEASED_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message=(
                "O prazo de confirmação passou e liberamos a sua vaga. "
                "Nada foi cobrado, e você pode entrar na fila da próxima fornada."
            ),
        )},
    },

    # ── Order confirmation (momento yoin, no acompanhamento) ──────
    "CONFIRMATION_SHARE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Enviar resumo")},
    },

    # ── Payment (bloco de Pix/cartão inline no acompanhamento) ────
    # A tela de pagamento sumiu (PAYMENT-TRACKING-MERGE): o Pix/cartão viraram um
    # degrau do próprio acompanhamento, e a máquina de estados do pagamento com
    # sua copy morreu junto. Só a copy ESTÁTICA do bloco sobrevive, renomeada
    # TRACKING_* e servida no payload do acompanhamento.
    "TRACKING_PAYMENT_PIX_INSTRUCTION": {
        WILDCARD: {WILDCARD: CopyEntry(message="Escaneie o QR Code no app do banco ou copie o código Pix.")},
    },
    "TRACKING_PAYMENT_PIX_COPY_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pix Copia e Cola")},
    },
    "TRACKING_PAYMENT_PIX_COPY_BTN": {
        WILDCARD: {WILDCARD: CopyEntry(title="Copiar código")},
    },
    "TRACKING_PAYMENT_PIX_COPIED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Código Pix copiado.")},
    },
    "TRACKING_PAYMENT_PIX_EXPIRES_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tempo para pagar")},
    },
    "TRACKING_PAYMENT_PIX_PENDING_NOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="O prazo para pagar começa quando o código aparecer.")},
    },
    "TRACKING_PAYMENT_PIX_AUTO_UPDATE_NOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Quando o Pix for confirmado, atualizamos esta tela automaticamente.")},
    },
    "TRACKING_PAYMENT_CARD_INTRO": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Conclua o pagamento no nosso ambiente seguro. Assim que a confirmação chegar, atualizamos esta tela.",
            ),
        },
    },
    "TRACKING_PAYMENT_CARD_SECURITY_NOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pagamento processado por provedor seguro. Nós não recebemos os dados do seu cartão.")},
    },

    # ── Tracking / yoin ───────────────────────────────────────────
    "TRACKING_DELIVERED_YOIN": {
        WILDCARD: {WILDCARD: CopyEntry(message="Bom apetite!")},
    },
    "TRACKING_TOMORROW_HOOK": {
        MOMENT_FECHANDO: {WILDCARD: CopyEntry(message="Fornada fresca amanhã.")},
        MOMENT_FECHADO: {WILDCARD: CopyEntry(message="Fornada fresca amanhã.")},
    },

    # ── Auth ──────────────────────────────────────────────────────
    "LOGOUT_FAREWELL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Até logo.")},
    },
    "LOGIN_PHONE_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Entre pelo WhatsApp")},
    },
    "LOGIN_PHONE_SUBTITLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sem senha, rápido e seguro.")},
    },
    # Vindo do checkout, a sacola é o que importa dizer no subtítulo (uma linha, sem alarde).
    "LOGIN_WA_CART_KEPT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sua sacola está guardada.")},
    },
    # O PORQUÊ, antes do pedido. A mensagem explica a segurança sem transformar o
    # login numa justificativa de marketing ou suporte.
    "LOGIN_WA_WHY": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sem senha e sem código. A mensagem pronta confirma que o número é seu.",
        )},
    },
    # O QUE FAZER, em três passos (um por linha). A outra queixa: "o que eu tenho que
    # fazer?". O terceiro passo nomeia o botão da resposta: ``{button}`` vira o rótulo
    # que a mensagem traz ("Voltar à loja" no celular, "Liberar o Chrome" no computador).
    "LOGIN_WA_STEPS": {
        WILDCARD: {WILDCARD: CopyEntry(
            message=(
                "Toque em “Abrir o WhatsApp”\n"
                "Envie a mensagem que já está pronta\n"
                "Na resposta, toque em “{button}”"
            ),
        )},
    },
    # Depois do toque, no COMPUTADOR: a liberação espera o botão, e esta aba entra assim
    # que ele for tocado no celular.
    "LOGIN_WA_WAITING": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Mensagem enviada?",
            message="Na resposta do WhatsApp, toque em “{button}”. Esta tela entra logo depois.",
        )},
    },
    # No CELULAR (DEV-2026-112): a mensagem que chega já é a prova, e esta tela entra
    # quando a pessoa volta a ela. Nada a tocar na resposta: o botão de lá abre o
    # navegador do WhatsApp, que não é este.
    "LOGIN_WA_STEPS_PHONE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message=(
                "Toque em “Abrir o WhatsApp”\n"
                "Envie a mensagem que já está pronta\n"
                "Volte para esta tela. Ela entra sozinha"
            ),
        )},
    },
    "LOGIN_WA_WAITING_PHONE": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Mensagem enviada?",
            message="Volte para esta tela depois de enviar. Ela entra sozinha, assim que a mensagem chegar.",
        )},
    },
    # Envio manual (plano B da espera): título + instrução. ``{phone}`` vira o número
    # do WhatsApp da casa, em destaque; sem o marcador, a tela anexa o número ao fim.
    "LOGIN_WA_MANUAL_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="O WhatsApp não abriu?")},
    },
    "LOGIN_WA_MANUAL_INTRO": {
        WILDCARD: {WILDCARD: CopyEntry(message="Mande a mensagem abaixo para {phone} no WhatsApp.")},
    },
    # Handoff do site expirou: entrou logado, mas a sacola não veio (link do WhatsApp venceu).
    # Aviso gentil, com caminho de volta, sem culpar o cliente.
    "LOGIN_HANDOFF_EXPIRED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você entrou! Sua sacola não veio desta vez porque o link expirou. É só montar de novo.")},
    },
    "LOGIN_PHONE_CTA_WA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Abrir o WhatsApp")},
    },

    # ── Concierge de WhatsApp ──────────────────────────────────────────
    # O que o concierge diz SEM o modelo: abertura sugerida ao prompt e as saídas
    # fixas de política (modelo fora, mídia, equipe, teto diário, contato sem
    # telefone). Tudo aqui é lido por ``shopman/storefront/concierge/service.py`` via
    # ``copy_message(key)``; cada parte da conversa sai do executor da casa, com o
    # dinheiro nas ferramentas. Voz da casa: curta, calorosa, sem emoji, sem alarde.
    # Cortesia sem pergunta ("bom dia", "obrigado", "tchau"): resposta curta, sem
    # cardápio. O "Bom dia!" do começo sai do próprio cliente (small_talk.py).
    "CONCIERGE_SMALL_TALK_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(message="Em que posso ajudar? 💛")},
    },
    "CONCIERGE_SMALL_TALK_INTRO": {
        WILDCARD: {WILDCARD: CopyEntry(message="Aqui é a concierge da {shop_name}.")},
    },
    "CONCIERGE_SMALL_TALK_HOW_ARE_YOU": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tudo ótimo por aqui, obrigada.")},
    },
    "CONCIERGE_ENGINE_ASK_MORE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Desculpe, não entendi bem. Pode me dizer o que você gostaria?")},
    },
    "CONCIERGE_ENGINE_TOTAL_CHANGED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O total mudou; agora é {total}. Confira antes de confirmar.")},
    },
    "CONCIERGE_ENGINE_ORDER_PLACED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido {order} registrado. Total: {total}.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_CART_UPDATED": {
        WILDCARD: {WILDCARD: CopyEntry(message="{done}, sua sacola ficou assim:\n{items}\nTotal: {total}\nQuer mais alguma coisa? Quando terminar, é só escrever “pode fechar”.")},
    },
    "CONCIERGE_ENGINE_TERMS_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(message="{items}\nTotal: {total}\n{fulfillment}{conditions}\nPosso registrar?")},
    },
    "CONCIERGE_ENGINE_PAYMENT_SET": {
        WILDCARD: {WILDCARD: CopyEntry(message="Combinado: {method}.")},
    },
    "CONCIERGE_ENGINE_ADDRESS_SET": {
        WILDCARD: {WILDCARD: CopyEntry(message="Combinado: entrega na {address}.")},
    },
    "CONCIERGE_ENGINE_ADDRESS_DETAILS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Para a entrega, me diga {delivery_address_details}.")},
    },
    "CONCIERGE_ENGINE_ADDRESS_NOT_DELIVERED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Esse endereço está fora da nossa área de entrega. Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever rua, número, bairro e CEP.")},
    },
    "CONCIERGE_ENGINE_ADDRESS_NOT_LOCATED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não consegui localizar esse endereço para calcular a entrega. Confira a rua, o número e o bairro, ou envie sua localização pelo WhatsApp.")},
    },
    "CONCIERGE_ENGINE_ADDRESS_COMPLEMENT": {
        WILDCARD: {WILDCARD: CopyEntry(message='Tem complemento (apartamento, bloco, fundos)? Se não tiver, é só dizer "sem complemento".')},
    },
    # O horário pelo motor (#3709): cada espaço vem do calendário vivo (horário da loja, feriados e férias
    # cadastrados); nenhum horário mora no texto.
    "CONCIERGE_ENGINE_HOURS_OPEN": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos abertos agora, das {opens} às {closes}.")},
    },
    "CONCIERGE_ENGINE_HOURS_OPEN_CLOSURE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estamos abertos agora, das {opens} às {closes}. Não abrimos {closure}.")},
    },
    "CONCIERGE_ENGINE_HOURS_CLOSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fechado agora. Abrimos {next_open}.")},
    },
    "CONCIERGE_ENGINE_HOURS_CLOSED_FOR": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fechado agora. Não abrimos {closure}. Abrimos {next_open}.")},
    },
    "CONCIERGE_ENGINE_HOURS_CLOSED_UNTIL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fechado agora. Não abrimos {closure}.")},
    },
    # O dia perguntado ("abrem domingo?"): o expediente daquele dia, do calendário vivo (02/12/2026).
    "CONCIERGE_ENGINE_HOURS_ON": {
        WILDCARD: {WILDCARD: CopyEntry(message="Abrimos {day}, das {opens} às {closes}.")},
    },
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não abrimos {day}. Abrimos {reopens}.")},
    },
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED_FOR": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não abrimos {closed}. Abrimos {reopens}.")},
    },
    "CONCIERGE_ENGINE_HOURS_ON_CLOSED_ONLY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não abrimos {day}.")},
    },
    # O item dito que o cardápio não tem (teste ao vivo de 02/12: "folhado de maçã" saía "não entendi bem"): as
    # palavras do cliente entre aspas, como o nome do item nas outras frases.
    "CONCIERGE_ENGINE_NOT_ON_MENU": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não temos “{mention}” no cardápio.")},
    },
    # O "tem X?" e o "qual deles?" pelo motor (O6), aprovados pelo dono em 01/12 ("Aprovo todas"); o nome entre aspas,
    # sem artigo. Item da casa que não se vende agora, qualquer que seja o motivo (não cabe hoje, pausado, oculto),
    # é SEMPRE "não está disponível agora", sem preço e sem motivo (dono, 02/12/2026; trava em
    # ``storefront/tests/test_concierge_nao_disponivel_agora.py``).
    "CONCIERGE_ENGINE_ITEM_AVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="“{name}” ({price}) está disponível hoje.")},
    },
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM": {
        WILDCARD: {WILDCARD: CopyEntry(message="“{name}” ({price}) está disponível hoje a partir das {available_from}.")},
    },
    # A frase do dono (28/12): a mesma para "tem X?" e "quanto custa X?".
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_ASK": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tem, sim. “{name}” {price} cada. Quantas unidades você gostaria?")},
    },
    # A mesma, quando se sabe quantos há em mãos: "24 disponíveis", "1 disponível" (dono, 28/12).
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_ASK_COUNT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tem, sim. “{name}” {price} cada. Tenho {orderable}. Quantas unidades você gostaria?")},
    },
    # A quantidade pedida que não coube: quantos há, e a mesma pergunta.
    "CONCIERGE_ENGINE_ITEM_SHORT_ASK": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tenho {left}. Quantas unidades você gostaria?")},
    },
    "CONCIERGE_ENGINE_ITEM_AVAILABLE_FROM_ASK": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tem, sim: “{name}” ({price}), disponível hoje a partir das {available_from}. Quantas unidades separo para você?")},
    },
    "CONCIERGE_ENGINE_ITEM_UNAVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="“{name}” não está disponível agora.")},
    },
    "CONCIERGE_ENGINE_ITEM_NOT_FOR_SALE": {
        WILDCARD: {WILDCARD: CopyEntry(message="“{name}” não está disponível agora.")},
    },
    # O item que o cardápio não tem, com a sugestão da porta (dono, 02/12, "1, claro"): o nome quase igual vira
    # pergunta; sem nada parecido no nome, UMA alternativa da mesma espécie, e o "sim" responde por ela. O "confere?"
    # é do dono, 02/12: "mais educada, menos arrogante!".
    "CONCIERGE_ENGINE_DID_YOU_MEAN": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você quis dizer “{option_a}”, confere?")},
    },
    "CONCIERGE_ENGINE_NOT_ON_MENU_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não temos “{mention}” no cardápio. Temos “{option_a}” ({price}). Quer?")},
    },
    "CONCIERGE_ENGINE_ASK_WHICH": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual deles: “{option_a}” ou “{option_b}”?")},
    },
    "CONCIERGE_ENGINE_ASK_WHICH_OF_THREE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual deles: “{option_a}”, “{option_b}” ou “{option_c}”?")},
    },
    # A alternativa ao indisponível pelo motor (O8), linhas 6 e 7 da prévia da O6 aprovadas pelo dono em 01/12: UMA só,
    # da mesma função, na frase que o dono aprovou em 02/12 ("Temos “Y” (preço). Quer?": uma forma só para o gesto, igual no "não temos"); sem hora
    # quando já está em mãos.
    "CONCIERGE_ENGINE_SUBSTITUTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Temos “{name}” ({price}). Quer?")},
    },
    "CONCIERGE_ENGINE_SUBSTITUTE_FROM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Temos “{name}” ({price}), disponível hoje a partir das {available_from}. Quer?")},
    },
    # Pagar de novo e montar de novo o pedido vencido pelo motor (OC-12, DEV-2026-136): as frases de hoje da conversa
    # (``tools.REPAY_DONE``, ``REPAY_REFUSED``, ``REPEAT_*``), com o pedido e o "Acompanhar" no fim. O código Pix vai
    # sozinho na mensagem seguinte, como no pedido registrado pelo motor.
    "CONCIERGE_ENGINE_REPAY_RETRIED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, gerei de novo a cobrança do pedido {order}.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_SWITCHED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, troquei o pagamento do pedido {order} para {wanted}.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_UNCHANGED": {
        WILDCARD: {WILDCARD: CopyEntry(message="A cobrança do pedido {order} continua valendo.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_STILL_FAILING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Ainda não consegui gerar a cobrança do pedido {order}. Tente de novo daqui a pouco.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_EXPIRED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O prazo para pagar o pedido {order} venceu.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_EXPIRED_OLD_CODE": {
        WILDCARD: {WILDCARD: CopyEntry(message="O prazo para pagar o pedido {order} venceu. Não pague o código Pix antigo.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O prazo para pagar o pedido {order} venceu, e o pedido foi cancelado.\nSe quiser, monto o mesmo pedido de novo, com os preços de agora.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_EXPIRED_CANCELLED_OLD_CODE": {
        WILDCARD: {WILDCARD: CopyEntry(message="O prazo para pagar o pedido {order} venceu, e o pedido foi cancelado. Não pague o código Pix antigo.\nSe quiser, monto o mesmo pedido de novo, com os preços de agora.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_CANCELLED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O pedido {order} foi cancelado.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_ALREADY_PAID": {
        WILDCARD: {WILDCARD: CopyEntry(message="O pedido {order} já está pago.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_AUTHORIZED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O cartão do pedido {order} já foi autorizado.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_NOT_AWAITING": {
        WILDCARD: {WILDCARD: CopyEntry(message="O pedido {order} não está esperando pagamento agora.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_METHOD_NOT_ACCEPTED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Por aqui, não aceitamos pagamento com {wanted}.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_SWITCH_REFUSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Neste pedido, não dá para trocar o {current} por {wanted}.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPAY_SWITCH_NEEDS_DECLINE": {
        WILDCARD: {WILDCARD: CopyEntry(message="A troca do {current} por {wanted} só vale se o {current} for recusado.\nAcompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_REPEAT_DONE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, montei o pedido {order} de novo na sacola, com os preços de agora.\n{items}\nTotal: {total}\nQuer mais alguma coisa? Quando terminar, é só escrever “pode fechar”.")},
    },
    "CONCIERGE_ENGINE_REPEAT_DONE_SKIPPED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, montei o pedido {order} de novo na sacola, com os preços de agora.\nNão está disponível agora: {skipped}.\n{items}\nTotal: {total}\nQuer mais alguma coisa? Quando terminar, é só escrever “pode fechar”.")},
    },
    "CONCIERGE_ENGINE_REPEAT_DONE_SHORT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, montei o pedido {order} de novo na sacola, com os preços de agora.")},
    },
    "CONCIERGE_ENGINE_REPEAT_NOTHING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nenhum item do pedido {order} está disponível agora.")},
    },
    # A pergunta frequente pelo motor (O5): a resposta publicada no Admin, inteira, sem texto da Nice em volta.
    "CONCIERGE_ENGINE_FAQ": {
        WILDCARD: {WILDCARD: CopyEntry(message="{answer}")},
    },
    # A situação do pedido pelo motor: as linhas são as MESMAS da consulta de hoje (``order_status``), montadas pelo
    # formatador ``orders`` da Nice a partir do fato da porta; o molde não acrescenta palavra.
    # O que o cliente copia (o código Pix do pedido), sozinho em mensagem própria (OC-05).
    "CONCIERGE_ENGINE_COPY_TEXT": {
        WILDCARD: {WILDCARD: CopyEntry(message="{text}")},
    },
    "CONCIERGE_ENGINE_ORDERS": {
        WILDCARD: {WILDCARD: CopyEntry(message="{orders}")},
    },
    # A passagem entre a conversa e o site pelo motor (OC-18): as MESMAS frases do caminho de antes
    # (``site_passage``, ``tools.render_result``, ``cart_arrival``), com os espaços do motor.
    "CONCIERGE_ENGINE_SITE_LINK": {
        WILDCARD: {WILDCARD: CopyEntry(message='Continue no site: {url}')},
    },
    "CONCIERGE_ENGINE_SITE_LINK_WITH_CART": {
        WILDCARD: {WILDCARD: CopyEntry(message='Continue no site: {url}\nSua sacola vai junto.')},
    },
    "CONCIERGE_ENGINE_SITE_LINK_CART_STAYS": {
        WILDCARD: {WILDCARD: CopyEntry(message='Continue no site: {url}\nSua sacola continua aqui na conversa.')},
    },
    "CONCIERGE_ENGINE_SITE_LINK_CART_THERE": {
        WILDCARD: {WILDCARD: CopyEntry(message='Continue no site: {url}\nSua sacola já está no site.')},
    },
    "CONCIERGE_ENGINE_CART_BROUGHT": {
        WILDCARD: {WILDCARD: CopyEntry(message='{arrived}\n\n{items}\nTotal: {total}')},
    },
    "CONCIERGE_ENGINE_CART_BROUGHT_CHANGED": {
        WILDCARD: {WILDCARD: CopyEntry(message='{arrived}\n\nO que mudou:\n{changes}\n\n{items}\nTotal: {total}')},
    },
    "CONCIERGE_ENGINE_CART_BROUGHT_SHORT": {
        WILDCARD: {WILDCARD: CopyEntry(message='{arrived}')},
    },
    "CONCIERGE_ENGINE_CART_ELSEWHERE": {
        WILDCARD: {WILDCARD: CopyEntry(message='Sua sacola está {elsewhere}, com {count} ({subtotal}).')},
    },
    "CONCIERGE_ENGINE_CART_ELSEWHERE_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(message='Sua sacola está {elsewhere}, com {count} ({subtotal}). Posso trazer os itens para cá, se quiser.')},
    },
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE": {
        WILDCARD: {WILDCARD: CopyEntry(message='Claro, seguimos por aqui.\n\nSua sacola está {elsewhere}, com {count} ({subtotal}).')},
    },
    "CONCIERGE_ENGINE_STAY_HERE_CART_ELSEWHERE_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(message='Claro, seguimos por aqui.\n\nSua sacola está {elsewhere}, com {count} ({subtotal}). Posso trazer os itens para cá, se quiser.')},
    },
    "CONCIERGE_ENGINE_STAY_HERE_CART": {
        WILDCARD: {WILDCARD: CopyEntry(message='Claro, seguimos por aqui.\n\n{items}\nTotal: {total}')},
    },
    "CONCIERGE_ENGINE_CART_ALREADY_HERE": {
        WILDCARD: {WILDCARD: CopyEntry(message='Sua sacola já está aqui na conversa.\n\n{items}\nTotal: {total}')},
    },
    "CONCIERGE_ENGINE_STAY_HERE_ASK": {
        WILDCARD: {WILDCARD: CopyEntry(message='Claro, seguimos por aqui. O que você quer pedir?')},
    },
    "CONCIERGE_ENGINE_NO_SITE_CART": {
        WILDCARD: {WILDCARD: CopyEntry(message='Não encontrei sacola aberta no site. O que você quer pedir?')},
    },
    "CONCIERGE_ENGINE_OFFER_TEAM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Isso eu não consigo fazer por aqui. Quer que eu chame alguém da equipe?")},
    },
    "CONCIERGE_ENGINE_CART_UPDATED_SHORT": {
        WILDCARD: {WILDCARD: CopyEntry(message="{done}, a sacola foi atualizada.")},
    },
    "CONCIERGE_ENGINE_ASK_DELIVERY_WINDOW": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual janela de entrega fica melhor? {delivery_window}")},
    },
    "CONCIERGE_ENGINE_CONFIRM_READING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Só para confirmar: {reading}?")},
    },
    "CONCIERGE_ENGINE_CART_UPDATED_TOTAL": {
        WILDCARD: {WILDCARD: CopyEntry(message="{done}, a sacola foi atualizada. Total: {total}.")},
    },
    "CONCIERGE_ENGINE_FULFILLMENT_UPDATED": {
        WILDCARD: {WILDCARD: CopyEntry(message="{noted}, atualizei o recebimento.")},
    },
    "CONCIERGE_ENGINE_ORDER_PLACED_SHORT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pedido {order} registrado. Acompanhar: {track}")},
    },
    "CONCIERGE_ENGINE_EFFECT_PENDING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Ainda estou concluindo isso. Te confirmo por aqui até {deadline}.")},
    },
    "CONCIERGE_ENGINE_WAIT_OVERDUE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Desculpe a demora. Até {deadline}, {owner} te responde por aqui.")},
    },
    "CONCIERGE_ENGINE_WAIT_OVERDUE_NO_DEADLINE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Desculpe a demora. Ainda estou esperando {owner} e te aviso por aqui assim que tiver a resposta.")},
    },
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(message="Entregamos no endereço do seu cadastro, {delivery_address_saved}?")},
    },
    "CONCIERGE_ENGINE_SAVED_ADDRESS_OFFER_MANY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Entregamos no endereço do seu cadastro, {delivery_address_saved}? Se preferir outro endereço cadastrado, é só dizer qual.")},
    },
    "CONCIERGE_ENGINE_SAVED_ADDRESS_LIST": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seus endereços cadastrados: {delivery_address_saved_options}. Em qual entregamos?")},
    },
    "CONCIERGE_ENGINE_EFFECT_HELD": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, anotei. Já te confirmo os detalhes por aqui.")},
    },
    "CONCIERGE_ENGINE_EFFECT_FAILED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não consegui concluir esta ação. Suas escolhas foram preservadas. Se quiser, chamo alguém da equipe.")},
    },
    "CONCIERGE_ENGINE_HANDOFF_ROUTED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Solicitei atendimento a {owner} e preservei suas escolhas. Se ninguém assumir até {deadline}, te aviso por aqui.")},
    },
    "CONCIERGE_ENGINE_HANDOFF_ROUTED_NO_DEADLINE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Solicitei atendimento a {owner} e preservei suas escolhas. A equipe continuará por aqui conforme a disponibilidade.")},
    },
    "CONCIERGE_ENGINE_HANDOFF_NOT_ACCEPTED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Solicitei atendimento humano e preservei suas escolhas. Enquanto ninguém assume, sigo com você por aqui e te dou notícia até {deadline}.")},
    },
    "CONCIERGE_SMALL_TALK_THANKS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nós que agradecemos! Qualquer coisa, é só chamar. 💛")},
    },
    "CONCIERGE_SMALL_TALK_FAREWELL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Até logo! Quando precisar, é só chamar. 💛")},
    },
    # Alergia (dono, 03/10/2026, ``concierge/allergens.py``): a resposta é o
    # aviso de produção compartilhada da casa (``Shop.food_safety_notice``) e os
    # alérgenos declarados do produto citado. Daqui saem só a oferta da equipe,
    # a pergunta "a quê?" e as linhas de produto. Nenhuma delas pode afirmar
    # ausência de alérgeno: produto sem lista cadastrada NÃO é seguro.
    # ``{product}`` é o nome do produto; ``{allergens}``, os declarados.
    "CONCIERGE_ALLERGY_TEAM_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Se for caso de alergia grave, responda \"sim\" que eu chamo alguém da equipe para conversar com você. 💛",
        )},
    },
    "CONCIERGE_ALLERGY_ASK_WHICH": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Me conta a que é a alergia, por favor, que eu confiro o que a casa informa sobre isso.",
        )},
    },
    "CONCIERGE_ALLERGY_PRODUCT_DECLARED": {
        WILDCARD: {WILDCARD: CopyEntry(message="{product}, alérgenos declarados: {allergens}.")},
    },
    "CONCIERGE_ALLERGY_PRODUCT_UNDECLARED": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="{product}: ainda não há lista de alérgenos cadastrada, então vale o aviso abaixo (pode conter traços).",
        )},
    },
    # Memória da conversa (``shopman/storefront/concierge/dialogue.py``): o que a casa
    # diz quando a fala depende do que veio antes. Sem referente que ainda valha, ela
    # PERGUNTA, nunca supõe. ``{options}``, ``{item}``, ``{order}``, ``{status}``,
    # ``{qty}`` e ``{summary}`` saem do sistema (lista mostrada, pedido, sacola).
    "CONCIERGE_MEMORY_ASK_WHAT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Desculpe, não entendi a que você está respondendo. Pode me dizer o que você gostaria?")},
    },
    # A sacola na conversa (WP-12). Quantidade e total vêm do serviço da loja.
    "CONCIERGE_CART_UPDATED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, sua sacola ficou assim:")},
    },
    "CONCIERGE_CART_REMOVED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, tirei {item}. Sua sacola ficou assim:")},
    },
    "CONCIERGE_CART_ASK_QTY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Quantas unidades de {item} você quer?")},
    },
    "CONCIERGE_COMPLAINT_HEARD": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sinto muito por isso. Já levei à equipe e sigo com você por aqui.")},
    },
    "CONCIERGE_CART_NEXT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Quer mais alguma coisa? Quando terminar, é só escrever “pode fechar”.")},
    },
    "CONCIERGE_CART_NO_BATCH_ON_DAY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não há fornada de {item} {day}.")},
    },
    "CONCIERGE_CART_NEXT_BATCH": {
        WILDCARD: {WILDCARD: CopyEntry(message="A próxima sai {day}.")},
    },
    "CONCIERGE_CART_FULFILLMENT_NOTED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Combinado: {how} {when}.")},
    },
    "CONCIERGE_CART_NOW": {
        WILDCARD: {WILDCARD: CopyEntry(message="Sua sacola de agora:")},
    },
    "CONCIERGE_NOT_IN_MENU": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não encontrei “{part}” no cardápio de hoje. O que temos agora:")},
    },
    # O produto da casa que existe mas não está à venda agora (despublicado, ou fora do canal): "não encontrei"
    # negaria o que a casa faz (replay pago no ar, 30/11/2026). Ao cliente, a frase única (dono, 02/12/2026).
    "CONCIERGE_NOT_FOR_SALE": {
        WILDCARD: {WILDCARD: CopyEntry(message="{item} não está disponível agora.")},
    },
    # O item pedido numa pergunta, no cardápio mas fora de venda agora: frase de conversa, não a ficha do cardápio.
    # Só "não está disponível agora", sem motivo (R2 da tabela de regras da casa).
    "CONCIERGE_ASKED_UNAVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="{item} não está disponível agora.")},
    },
    "CONCIERGE_LATE_REPLY": {
        WILDCARD: {WILDCARD: CopyEntry(message="Desculpe a demora para responder.")},
    },
    "CONCIERGE_CART_UNAVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="{item}: não está disponível agora.")},
    },
    "CONCIERGE_ALTERNATIVES": {
        WILDCARD: {WILDCARD: CopyEntry(message="Temos {options}. Quer algum?")},
    },
    "CONCIERGE_CLOSE_ASK_DATE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Para quando é o pedido? Hoje, amanhã ou outro dia (dia/mês)?")},
    },
    "CONCIERGE_CLOSE_ASK_FULFILLMENT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você vai retirar aqui na loja ou prefere entrega?")},
    },
    "CONCIERGE_CLOSE_ASK_SLOT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual horário de retirada fica melhor? {options}")},
    },
    "CONCIERGE_CLOSE_NO_SLOTS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nesse dia não há mais horário de retirada. Para qual outro dia?")},
    },
    "CONCIERGE_CLOSE_SLOT_REFUSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="{slot} não está disponível: {reason}.")},
    },
    "CONCIERGE_CLOSE_NO_PICKUP_AT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Às {time} ainda não há retirada nesse dia.")},
    },
    "CONCIERGE_CLOSE_NO_DELIVERY_AT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Às {time} não entregamos nesse dia. As janelas de entrega são: {windows}. Qual delas fica melhor?")},
    },
    "CONCIERGE_CLOSE_ASK_ADDRESS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual é o endereço da entrega? Pode enviar a localização pelo WhatsApp ou escrever rua, número, bairro e CEP.")},
    },
    "CONCIERGE_CLOSE_ASK_PAYMENT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Como você prefere pagar? {options}")},
    },
    "CONCIERGE_CLOSE_NO_CASH": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pelo WhatsApp não recebemos em dinheiro. Como você prefere pagar? {options}")},
    },
    "CONCIERGE_CLOSE_GAVE_UP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Tudo bem, fica sem pedido por agora. Os itens continuam na sacola, se mudar de ideia.")},
    },
    "CONCIERGE_CLOSE_CONFIRM_CODE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Para registrar o pedido, responda: confirmo {code}")},
    },
    "CONCIERGE_MEMORY_ASK_WHICH": {
        WILDCARD: {WILDCARD: CopyEntry(message="Qual deles? {options}")},
    },
    # Duas ou mais coisas pedidas, cada uma com mais de um item: uma linha por coisa, na
    # ordem do pedido (#3597). {asked} é o que o cliente escreveu; {options}, "“A” ou “B”".
    "CONCIERGE_MEMORY_ASK_WHICH_EACH": {
        WILDCARD: {WILDCARD: CopyEntry(message="Para “{asked}”: {options}?")},
    },
    "CONCIERGE_MEMORY_STILL_HERE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estou aqui, sim!")},
    },
    "CONCIERGE_MEMORY_STILL_HERE_HELP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Estou aqui, sim! Em que posso ajudar?")},
    },
    "CONCIERGE_MEMORY_ASK_PRODUCT": {
        WILDCARD: {WILDCARD: CopyEntry(message="De qual produto você está falando?")},
    },
    "CONCIERGE_MEMORY_ASK_QTY_PRODUCT": {
        WILDCARD: {WILDCARD: CopyEntry(message="De qual produto você quer {qty}?")},
    },
    "CONCIERGE_MEMORY_ASK_ORDER_OR_NEW": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você quer acrescentar {item} ao seu pedido aberto ({order}) ou fazer um pedido novo? Responda 1 para acrescentar ou 2 para pedido novo.")},
    },
    "CONCIERGE_MEMORY_ASK_NEW_AFTER_CLOSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu último pedido ({order}) já foi {status}. Quer fazer um pedido novo com {item}?")},
    },
    "CONCIERGE_MEMORY_DECLINED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Combinado. Posso ajudar com mais alguma coisa?")},
    },
    "CONCIERGE_MEMORY_ARRIVED_THANKS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Que bom que chegou! Bom apetite 💛")},
    },
    "CONCIERGE_MEMORY_ORDER_THANKS": {
        WILDCARD: {WILDCARD: CopyEntry(message="Nós que agradecemos! Fica combinado: {summary}. 💛")},
    },
    # Acrescentar a um pedido já feito (``shopman/storefront/concierge/order_addition.py``):
    # a Concierge não oferece, faz quando o cliente pede, pelo mesmo serviço do PDV.
    # ``{items}``, ``{order}``, ``{order_ref}``, ``{total}``, ``{balance}``, ``{money}``
    # (o total novo e o destino da diferença, a frase do aviso ``order_updated``, que
    # nesse caso não é enviado) e ``{reason}`` saem do sistema.
    "CONCIERGE_ADD_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Acrescento {items} ao {order}? Total novo {total}, saldo a pagar {balance}. Responda sim ou não.")},
    },
    # Nada pago ainda: o saldo é o próprio total novo, e a frase não repete o número (coordenação, 02/12/2026).
    "CONCIERGE_ADD_CONFIRM_TOTAL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Acrescento {items} ao {order}? Total novo {total}. Responda sim ou não.")},
    },
    "CONCIERGE_ADD_DONE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pronto, acrescentei {items} ao pedido {order_ref}. {money} 💛")},
    },
    "CONCIERGE_ADD_REFUSED_NEW": {
        WILDCARD: {WILDCARD: CopyEntry(message="{reason} Quer que eu faça um pedido novo com {items}? Responda sim ou não.")},
    },
    "CONCIERGE_ADD_REFUSED_TEAM": {
        WILDCARD: {WILDCARD: CopyEntry(message="{reason} Já chamei a equipe para ver isso com você.")},
    },
    "CONCIERGE_UNAVAILABLE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Nossa concierge está fora do ar por alguns minutos, e a equipe já foi avisada. Se preferir, peça pelo site.",
        )},
    },
    "CONCIERGE_MEDIA_UNSUPPORTED": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Ainda não consigo ouvir áudios ou interpretar esta mídia. Suas escolhas anteriores estão preservadas. Você pode escrever apenas o que falta ou pedir atendimento humano.",
        )},
    },
    "CONCIERGE_HANDOFF_ACK": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Solicitei atendimento humano e preservei suas escolhas. A equipe continuará por aqui conforme a disponibilidade.",
        )},
    },
    "CONCIERGE_TURN_LIMIT": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Chegamos ao limite de mensagens automáticas por hoje nesta conversa. Para continuar, peça pelo site ou escreva \"quero falar com a equipe\".",
        )},
    },
    # Regras da casa (``shopman/storefront/concierge/house_rules.py``): as frases
    # fixas de R7 (nunca negociar preço) e R8 (diz que é a assistente da casa).
    # Nenhuma promete ação: a equipe fica a uma frase, pedida pelo cliente.
    "CONCIERGE_PRICE_NEGOTIATION": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Preço e condição especial quem decide é a equipe da casa, e eu não consigo negociar por aqui. Se quiser falar com alguém da equipe, é só pedir.",
        )},
    },
    # Intenções no plural (OBS0310-Q): cada parte da mensagem recebe resposta, inclusive
    # "isso eu não tenho". Só a de equipe afirma uma ação, e sai com o handoff feito.
    "CONCIERGE_PARTS_TEAM": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sobre {topic}, já chamei a equipe, que continua com você por aqui.",
        )},
    },
    "CONCIERGE_PARTS_ORDER_WITH_TEAM": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sobre o pedido, a equipe fecha com você por aqui.",
        )},
    },
    # "Quanto custa a entrega?" (coordenação, 20/11/2026): a taxa depende do endereço. Sem o
    # "Sim." da pergunta frequente, que responde a outra pergunta ("vocês fazem entrega?").
    "CONCIERGE_DELIVERY_FEE_ASK_ADDRESS": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="A taxa de entrega depende do endereço. Me manda o endereço completo com número que eu calculo.",
        )},
    },
    "CONCIERGE_PARTS_NOT_FOUND": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sobre “{part}”, não tenho essa informação aqui.",
        )},
    },
    "CONCIERGE_PARTS_OFFER_TEAM": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Se quiser, chamo alguém da equipe para confirmar.",
        )},
    },
    "CONCIERGE_PARTS_UNCLEAR": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sobre “{part}”, não entendi bem. Pode me dizer de outro jeito?",
        )},
    },
    # Pergunta repetida (OBS0310-R): "você não respondeu", "e a minha pergunta?". A
    # Concierge responde de novo o que ficou pendente; sem achar o quê, pede para repetir.
    "CONCIERGE_PARTS_REPEAT_LEAD": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Desculpe, ficou faltando a resposta. Aqui vai:",
        )},
    },
    "CONCIERGE_PARTS_REPEAT_ASK": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Desculpe, não encontrei a sua pergunta aqui. Pode me mandar de novo?",
        )},
    },
    # Vou verificar (WP-05, bloco 4 do V2): a parte sem fato vira pergunta à equipe no sino do
    # Gestor, e a resposta volta ao cliente pela Concierge. {minutes} é o primeiro prazo do canal
    # (ChannelConfig.confirmation.concierge_verify_nudge_minutes); {when} sai do calendário da casa
    # ("amanhã às 7h10", "seg. 24/11 às 7h10").
    "CONCIERGE_VERIFY_ASKED": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Já perguntei para a equipe e te respondo por aqui em até {minutes} minutos.",
        )},
    },
    "CONCIERGE_VERIFY_ASKED_LATER": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Já deixei a pergunta com a equipe e te respondo por aqui até {when}.",
        )},
    },
    "CONCIERGE_VERIFY_JOINED": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Juntei isso à pergunta que já fiz para a equipe e te respondo tudo junto por aqui.",
        )},
    },
    # Fora da janela de 24 horas do WhatsApp a resposta da equipe não chegaria: nada é prometido.
    "CONCIERGE_VERIFY_NO_PROMISE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Quem confirma isso é a equipe, que volta {when}. Se puder, me escreva de novo nesse horário.",
        )},
    },
    "CONCIERGE_VERIFY_NO_PROMISE_UNKNOWN": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Quem confirma isso é a equipe. Se puder, me escreva de novo no horário de atendimento da casa.",
        )},
    },
    "CONCIERGE_VERIFY_WAITING": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Ainda estou esperando a equipe confirmar sobre “{part}”. Assim que chegar, te aviso por aqui.",
        )},
    },
    "CONCIERGE_VERIFY_ANSWER": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="A equipe confirmou: {answer}",
        )},
    },
    # Os dois prazos sem resposta da equipe (WP-06): o aviso de uma vez só, e a conversa
    # que passa para a equipe (também quando alguém assume pelo cartão).
    "CONCIERGE_VERIFY_NUDGE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Ainda estou confirmando com a equipe. Assim que eu tiver a resposta, te aviso por aqui.",
        )},
    },
    "CONCIERGE_VERIFY_HANDOFF": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Alguém da equipe continua com você por aqui.",
        )},
    },
    "CONCIERGE_IDENTITY": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Sou a assistente virtual da {shop_name}: ajudo com cardápio, horários e pedidos. Se preferir falar com alguém da equipe, é só pedir.",
        )},
    },
    # Cancelamento pela Concierge (dono, 03/10/2026; ``storefront/concierge/cancellation.py``):
    # só quando o cliente poderia cancelar pelo site, e só depois do "sim". O que
    # aconteceu com o pagamento é anexado pelo sistema, lido depois do cancelamento.
    "CONCIERGE_CANCEL_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Cancelo o pedido {order_ref}, com {items}? Responda sim ou não.",
        )},
    },
    "CONCIERGE_CANCEL_DONE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Pronto, cancelei o pedido {order_ref}, como você pediu.",
        )},
    },
    "CONCIERGE_CANCEL_KEPT": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Combinado, o pedido {order_ref} segue como está.",
        )},
    },
    # Desconto da Concierge (dono, 03/10/2026; ``storefront/concierge/discount.py``):
    # até o teto da casa, como cupom do site. Os valores vêm do sistema
    # ({before}, {after}); acima do teto, quem decide é a equipe (R7).
    "CONCIERGE_DISCOUNT_GRANTED": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Consegui um arredondamento para você 💛 O total passa de {before} para {after}.",
        )},
    },
    # O desconto pelo motor: se aplica e se anuncia, nunca se pergunta, e sempre antes da instrução de pagamento
    # (dono, 02/12/2026: "desconto só se comunica"). ``{done}`` é o recibo ("Pronto").
    "CONCIERGE_DISCOUNT_APPLIED": {
        WILDCARD: {WILDCARD: CopyEntry(message="{done}, o total passa de {before} para {after}. 💛")},
    },
    "CONCIERGE_DISCOUNT_ABOVE_CAP": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Mais do que isso quem decide é a equipe da casa. Se quiser falar com alguém da equipe, é só pedir.",
        )},
    },
    "CONCIERGE_DISCOUNT_ALREADY_GIVEN": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Neste pedido eu já fiz o arredondamento que está ao meu alcance. Condição além disso quem decide é a equipe da casa; se quiser falar com alguém da equipe, é só pedir.",
        )},
    },
    "CONCIERGE_DISCOUNT_COUPON_IN_USE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Seu pedido já tem um cupom aplicado, e vale um cupom por pedido. Condição além disso quem decide é a equipe da casa; se quiser falar com alguém da equipe, é só pedir.",
        )},
    },
    "CONCIERGE_DISCOUNT_NO_CART": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Quando o pedido estiver montado, posso arredondar o total para você, dentro do que a casa permite. O que você gostaria de pedir?",
        )},
    },
    "CONCIERGE_NO_PHONE": {
        WILDCARD: {WILDCARD: CopyEntry(
            message="Este contato não tem um número de telefone associado, e eu preciso dele para registrar o pedido. Para pedir, entre pelo site com o seu número.",
        )},
    },
    "LOGIN_PHONE_CTA_SMS": {
        WILDCARD: {WILDCARD: CopyEntry(title="Receber por SMS")},
    },
    "LOGIN_TRUSTED_DEVICE_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Este aparelho já foi confirmado. Se quiser, entre direto.")},
    },
    "LOGIN_TRUSTED_DEVICE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Entrar sem código")},
    },
    "LOGIN_TRUSTED_OTHER_PHONE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Ou confirme outro telefone abaixo.")},
    },
    "LOGIN_TERMS_NOTE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Usamos seu telefone para autenticar a entrada. Seus dados não são compartilhados.")},
    },
    "LOGIN_CHANGE_PHONE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Trocar telefone")},
    },
    "LOGIN_CODE_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Informe o código")},
    },
    "LOGIN_CODE_HELP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Você pode colar o código. Ao completar, a confirmação é automática.")},
    },
    "LOGIN_NAME_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Como podemos te chamar?")},
    },
    "LOGIN_NAME_SUBTITLE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Pode ser só o primeiro nome ou um apelido.")},
    },
    "LOGIN_NAME_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Continuar")},
    },
    "LOGIN_AUTH_CONFIRMED": {
        WILDCARD: {WILDCARD: CopyEntry(title="Que bom te ver de novo", message="Tudo pronto. Levando você para a loja…")},
    },
    "DEVICE_TRUST_REDIRECTING": {
        WILDCARD: {WILDCARD: CopyEntry(message="Aparelho reconhecido. Entrando automaticamente…")},
    },
    # ``{period}`` vira o prazo da confiança (DEVICE_TRUST_TTL_DAYS do doorman,
    # "6 meses" com 180 dias). O prazo conta do ÚLTIMO uso, não da data em que o
    # aparelho foi salvo: cada entrada o renova. A copy dizia "30 dias" fixos
    # enquanto o doorman guardava 180 que se renovam (beta 06/11, SMS-09).
    "DEVICE_TRUST_PROMPT": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Salvar este aparelho?",
            message="Use só em um aparelho seu. Você entra sem código enquanto voltar dentro de {period}.",
        )},
    },
    "DEVICE_TRUST_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Salvar este aparelho")},
    },
    "DEVICE_TRUST_SKIP_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Agora não")},
    },
    "DEVICE_TRUST_SAVED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Aparelho salvo. Cada entrada renova o prazo de {period}.")},
    },

    # ── History / account empty states ────────────────────────────
    # Vazio da lista de pedidos — 3 estados por filtro (moment "active"/"past" e o
    # "*" padrão para "todos"). A tela recebe a copy do filtro atual no payload e
    # mantém um fallback client-side só para o intervalo de carregamento.
    "HISTORY_EMPTY": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                title="Você ainda não fez pedidos",
                message="Que tal começar? Escolha algo fresquinho no cardápio.",
            ),
        },
        "active": {
            WILDCARD: CopyEntry(
                title="Nenhum pedido em andamento",
                message="Quando você fizer um pedido, ele aparece aqui para você acompanhar de pertinho.",
            ),
        },
        "past": {
            WILDCARD: CopyEntry(
                title="Nenhum pedido finalizado ainda",
                message="Seus pedidos concluídos ficam guardados aqui para você repetir quando quiser.",
            ),
        },
    },
    "ADDRESSES_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Nenhum endereço salvo",
            message="Adicione um endereço para finalizar a próxima entrega com menos passos.",
        )},
    },
    # Vazio de Favoritos — mesma família de HISTORY_EMPTY/ADDRESSES_EMPTY, para a
    # copy do vazio vir do registro (configurável) e não ficar presa no Vue.
    "FAVORITES_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(
            title="Você ainda não salvou favoritos",
            message="Toque no coração de um produto para encontrá-lo aqui na próxima visita.",
        )},
    },
    # CTA do vazio de Favoritos (leva ao cardápio).
    "FAVORITES_EMPTY_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Descobrir o cardápio")},
    },
    "ACCOUNT_GREETING_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(title="Olá")},
    },
    "ACCOUNT_PAGE_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Minha Conta")},
    },
    "ACCOUNT_TRUSTED_DEVICES_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Controle os aparelhos confiáveis e seus dados pessoais.")},
    },
    "ACCOUNT_DELETE_WARNING": {
        # A frase é o que o sistema faz desde a correção do LOTE 6: a exclusão
        # alcança o PEDIDO (handle_ref, data e snapshot), não só o cadastro.
        # "Anonimizados conforme a LGPD" era vago o bastante para esconder que
        # o telefone ficava nos 29 pedidos do titular; a frase agora nomeia o que sai.
        WILDCARD: {WILDCARD: CopyEntry(message="Esta ação é irreversível. Apagamos seu nome, telefone, e-mail e endereços, inclusive dos pedidos antigos, e você sai da loja neste aparelho.")},
    },
    "DEVICE_LIST_EMPTY": {
        WILDCARD: {WILDCARD: CopyEntry(title="Nenhum aparelho confiável", message="Quando você optar por confiar neste aparelho no login, ele aparecerá aqui.")},
    },
    "DEVICE_LIST_UNKNOWN": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aparelho desconhecido")},
    },
    "DEVICE_LIST_CURRENT": {
        WILDCARD: {WILDCARD: CopyEntry(title="Este aparelho")},
    },
    "DEVICE_LIST_LAST_USED_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Último uso em")},
    },
    # "Próximo a Londrina, PR · Brasil". O "Próximo a" é o que diz que a localização é
    # aproximada, sem nota de rodapé — e é por isso que ele é prefixo e não legenda.
    # ⚠️ Esta é copy da LOJA, onde a palavra é "aparelho": a exenção do Storefront na
    # trava de vocabulário é decisão escrita do dono, não descuido.
    "DEVICE_LIST_NEAR_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Próximo a")},
    },
    "DEVICE_LIST_REGISTERED_PREFIX": {
        WILDCARD: {WILDCARD: CopyEntry(message="Registrado em")},
    },
    "DEVICE_REVOKE_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Remover")},
    },
    "DEVICE_REVOKE_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Remover este aparelho?")},
    },
    "DEVICE_REVOKE_ALL_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Remover todos os aparelhos")},
    },
    "DEVICE_REVOKE_ALL_CONFIRM": {
        WILDCARD: {WILDCARD: CopyEntry(message="Remover todos os aparelhos?")},
    },
    # Labels dos campos editáveis do Perfil — religados em perfil.vue via
    # ProfileView._profile_copy(). Nome dividido (given/family) é a decisão de UX
    # no ar: melhor pro autocomplete e pra saudar pelo primeiro nome.
    "PROFILE_FIRST_NAME_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="Primeiro nome")},
    },
    "PROFILE_LAST_NAME_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="Sobrenome")},
    },
    "PROFILE_EMAIL_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="E-mail")},
    },
    "PROFILE_BIRTHDAY_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="Aniversário")},
    },
    # ── Perfil "ler-depois-editar" (backlog, ainda não construído) ──
    # Um cartão de leitura do perfil (rótulo: valor, "Não informado" nos vazios)
    # com botão "Editar" e o convite humano "Como quer ser chamado?". A tela no
    # ar hoje é sempre-editável; estas guardam a intenção de omotenashi.
    # Ver docs/plans/completed/COPY-BACKLOG-UNBUILT.md.
    "PROFILE_SECTION_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Dados pessoais")},
    },
    "PROFILE_EDIT_CTA": {
        WILDCARD: {WILDCARD: CopyEntry(title="Editar")},
    },
    "PROFILE_NAME_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="Nome")},
    },
    "PROFILE_PHONE_FIELD": {
        WILDCARD: {WILDCARD: CopyEntry(title="Telefone")},
    },
    "PROFILE_MISSING_VALUE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Não informado")},
    },
    "PROFILE_NAME_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Como quer ser chamado?")},
    },

    # ── Kintsugi ──────────────────────────────────────────────────
    # ── Rating ────────────────────────────────────────────────────
    "TRACKING_RATE_THANKS": {
        WILDCARD: {WILDCARD: CopyEntry(title="Obrigada!", message="Valorizamos muito seu retorno.")},
    },
    # Agradecimento caloroso quando a nota é positiva (>= 4). Abaixo disso o
    # sheet usa o TRACKING_RATE_THANKS acima (sincero, mas sóbrio).
    "TRACKING_RATING_THANKS_CELEBRATE": {
        WILDCARD: {
            WILDCARD: CopyEntry(
                message="Ficamos muito felizes que você gostou. Esperamos você de novo em breve."
            )
        },
    },

    # ── Status banners ────────────────────────────────────────────
    "URGENCY_BANNER_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Últimos pedidos. Fechamos em breve")},
    },
    # BIRTHDAY_BANNER_* eram duplicatas órfãs do slide de aniversário do hero;
    # consolidadas aqui (o "!" veio do banner). O hero é o único lugar do aniversário.
    "BIRTHDAY_HERO_HEADING": {
        WILDCARD: {WILDCARD: CopyEntry(title="Feliz aniversário!")},
    },
    "BIRTHDAY_HERO_SUB": {
        WILDCARD: {WILDCARD: CopyEntry(message="Seu desconto especial de aniversário já está ativo.")},
    },
    "SHOP_STATUS_OPEN": {
        WILDCARD: {WILDCARD: CopyEntry(message="Aberto agora")},
    },
    "SHOP_STATUS_OPEN_UNTIL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Aberto até")},
    },
    "SHOP_STATUS_OPEN_CLOSING_SOON": {
        WILDCARD: {WILDCARD: CopyEntry(message="Últimos pedidos até")},
    },
    "SHOP_STATUS_CLOSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fechado agora")},
    },
    "SHOP_STATUS_CLOSED_OPENS_AT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Fechado agora. Abrimos")},
    },
    "FOOTER_COPYRIGHT": {
        WILDCARD: {WILDCARD: CopyEntry(message="Todos os direitos reservados.")},
    },

    # ── Kintsugi ──────────────────────────────────────────────────
    "KINTSUGI_CANCEL_REFUSED": {
        WILDCARD: {WILDCARD: CopyEntry(message="O preparo acabou de começar, e o pedido não pode mais ser cancelado. Se algo não está certo, fale com o responsável.")},
    },
    "KINTSUGI_SHORTAGE_GENERIC": {
        WILDCARD: {WILDCARD: CopyEntry(title="Não está disponível agora.")},
    },
    # A frase da folha quando nada sobrou: o título já disse "indisponível", e esta
    # leva direto à lista, com o nome do item (#2907). ``{name}`` é o produto; "de"
    # sem artigo, porque a loja não sabe o gênero de cada nome (da Tabatière, do Croissant).
    "KINTSUGI_SHORTAGE_SUBSTITUTES_INTRO": {
        WILDCARD: {WILDCARD: CopyEntry(message="Que tal um destes no lugar de {name}?")},
    },
    # O item acabou e há próximo lote: a folha diz quando ele fica disponível, e o
    # botão é "Reservar" (dono, 24/11/2026, KISS). ``{when}`` é o pedaço da promessa
    # do próximo lote: "a partir das 15h", "amanhã, quarta, a partir das 7h". Sobre o
    # produto a loja fala de disponibilidade, nunca de prontidão.
    "KINTSUGI_PLANNED_OFFER": {
        WILDCARD: {WILDCARD: CopyEntry(title="Disponível {when}")},
    },

    # ── Reorder ──────────────────────────────────────────────────
    "REORDER_CONFLICT_TITLE": {
        WILDCARD: {WILDCARD: CopyEntry(title="Sua sacola já tem itens")},
    },
    "REORDER_CONFLICT_MESSAGE": {
        WILDCARD: {WILDCARD: CopyEntry(message="Escolha como deseja repetir este pedido.")},
    },
    "REORDER_CONFLICT_CURRENT_CART_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Na sacola agora")},
    },
    "REORDER_CONFLICT_PREVIOUS_ORDER_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Pedido anterior")},
    },
    "REORDER_CONFLICT_APPEND_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Adicionar à sacola atual")},
    },
    "REORDER_CONFLICT_APPEND_HELP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Mantemos a sacola atual e somamos os itens disponíveis do pedido anterior.")},
    },
    "REORDER_CONFLICT_REPLACE_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Substituir sacola")},
    },
    "REORDER_CONFLICT_REPLACE_HELP": {
        WILDCARD: {WILDCARD: CopyEntry(message="Os itens atuais serão removidos antes de recriar o pedido anterior.")},
    },
    "REORDER_CONFLICT_REPLACE_ACK_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(message="Entendo que os itens atuais serão removidos.")},
    },
    "REORDER_CONFLICT_CANCEL_LABEL": {
        WILDCARD: {WILDCARD: CopyEntry(title="Manter minha sacola")},
    },

    # ── Order status labels (shared: storefront tracking + operator queue) ─
    # One key per Order status; tone/colour is carried separately as semantic
    # data (``ORDER_STATUS_TONES``) and mapped to classes by each surface.
    # Vocabulário do SISTEMA (card do operador, linha do tempo do backstage): o
    # nome do estado. O cliente não lê esta chave — ele lê a situação dele
    # (`TRACKING_STATUS_*`), e "Recebido" aqui colidia com o "Recebi meu pedido"
    # que o cliente aperta no fim da entrega.
    "ORDER_STATUS_NEW": {WILDCARD: {WILDCARD: CopyEntry(title="Novo")}},
    "ORDER_STATUS_ACCEPTED": {WILDCARD: {WILDCARD: CopyEntry(title="Aceito")}},
    "ORDER_STATUS_PREPARING": {WILDCARD: {WILDCARD: CopyEntry(title="Em Preparo")}},
    "ORDER_STATUS_READY": {WILDCARD: {WILDCARD: CopyEntry(title="Pronto")}},
    "ORDER_STATUS_DISPATCHED": {WILDCARD: {WILDCARD: CopyEntry(title="Saiu para entrega")}},
    "ORDER_STATUS_DELIVERED": {WILDCARD: {WILDCARD: CopyEntry(title="Entregue")}},
    "ORDER_STATUS_COMPLETED": {WILDCARD: {WILDCARD: CopyEntry(title="Concluído")}},
    "ORDER_STATUS_CANCELLED": {WILDCARD: {WILDCARD: CopyEntry(title="Cancelado")}},
    "ORDER_STATUS_RETURNED": {WILDCARD: {WILDCARD: CopyEntry(title="Devolvido")}},

    # ── Payment method labels (checkout, POS, operator queue) ─────────────
    #
    # ⚠️ Chave que não existe aqui não vira rótulo: `build_copy` só monta o
    # catálogo com as chaves declaradas, e `title(key, fallback)` devolve o
    # FALLBACK — que é o próprio ref. Sem estas duas linhas, o balcão leria
    # "credit" e "debit" na tela, em inglês e em minúsculas.
    "PAYMENT_METHOD_PIX": {WILDCARD: {WILDCARD: CopyEntry(title="Pix")}},
    #: Cartão sem distinção — a loja online, onde o gateway sabe a bandeira e o
    #: cliente não precisa saber. É também o rótulo do histórico.
    "PAYMENT_METHOD_CARD": {WILDCARD: {WILDCARD: CopyEntry(title="Cartão")}},
    #: No balcão a distinção existe: prazo e taxa da adquirente são outros, e é
    #: isso que o fechamento do dia separa.
    "PAYMENT_METHOD_CREDIT": {WILDCARD: {WILDCARD: CopyEntry(title="Crédito")}},
    "PAYMENT_METHOD_DEBIT": {WILDCARD: {WILDCARD: CopyEntry(title="Débito")}},
    #: O pedido remoto anotado no balcão: a cobrança vive numa URL que o cliente
    #: abre depois. "Link" sozinho seria ambíguo numa tela cheia de links.
    "PAYMENT_METHOD_LINK": {WILDCARD: {WILDCARD: CopyEntry(title="Link de pagamento")}},
    "PAYMENT_METHOD_CASH": {WILDCARD: {WILDCARD: CopyEntry(title="Dinheiro")}},
    "PAYMENT_METHOD_MIXED": {WILDCARD: {WILDCARD: CopyEntry(title="Pagamento misto")}},
    "PAYMENT_METHOD_EXTERNAL": {WILDCARD: {WILDCARD: CopyEntry(title="Pago online")}},
    "PAYMENT_METHOD_ACCOUNT": {WILDCARD: {WILDCARD: CopyEntry(title="Em conta")}},

    # ── Availability labels (storefront catalog + product detail) ─────────
    "AVAILABILITY_AVAILABLE": {WILDCARD: {WILDCARD: CopyEntry(title="Disponível")}},
    "AVAILABILITY_LOW_STOCK": {WILDCARD: {WILDCARD: CopyEntry(title="Últimas unidades")}},
    "AVAILABILITY_PLANNED_OK": {WILDCARD: {WILDCARD: CopyEntry(title="Lista de espera")}},
    # Selo do item que a casa declara como preparado na hora
    # (``Product.metadata["made_to_order"]``): café, Jambon-Beurre, croque —
    # finalizados no momento de servir. Diz o que o item É, e o que é, é bom.
    # ⚠️ Não é dedução da política de estoque: um croque da vitrine tem o selo, e
    # um pão que vende sem saldo (``demand_ok``) não tem.
    # Nasceu como ``CART_``, e o prefixo virou mentira quando a ficha do produto
    # passou a dizer a mesma coisa: a frase é do PRODUTO, e a sacola é só uma das
    # telas que a repete.
    "PRODUCT_MADE_TO_ORDER": {WILDCARD: {WILDCARD: CopyEntry(title="Preparado na hora")}},
    "AVAILABILITY_UNAVAILABLE": {WILDCARD: {WILDCARD: CopyEntry(title="Não disponível agora")}},
}


# ── Resolver ───────────────────────────────────────────────────────────

#: A copy é lida em todo processo (``web-storefront``, ``web-operator``, worker),
#: mas editada só no Admin, que mora em outro processo. Por isso o memo local de
#: cada processo obedece a duas coisas:
#:
#: - uma **versão** no cache compartilhado do Django (Valkey em produção), trocada
#:   a cada gravação (:func:`invalidate_cache`). Quem lê confere a versão uma vez
#:   por request (``request_memo``) e, se mudou, relê o banco;
#: - um **teto de idade** (:data:`LOCAL_MEMO_TTL`). Se o cache compartilhado cair,
#:   ou alguém gravar por fora do ORM, o memo vence sozinho: copy velha dura no
#:   máximo isso, nunca até o próximo deploy.
COPY_VERSION_CACHE_KEY = "shopman:omotenashi_copy:version"
LOCAL_MEMO_TTL = 60.0  # segundos

#: A versão não pôde ser lida (cache compartilhado fora do ar).
_UNREACHABLE = object()


class _ProcessMemo:
    """O memo de copy deste processo: as linhas ativas, de qual versão e de quando."""

    __slots__ = ("rows", "version", "loaded_at")

    def __init__(self) -> None:
        self.rows: dict[str, dict[tuple[str, str], CopyEntry]] | None = None
        self.version: object = None
        self.loaded_at = 0.0

    def is_fresh(self, version: object, now: float) -> bool:
        if self.rows is None or now - self.loaded_at >= LOCAL_MEMO_TTL:
            return False
        # Sem versão legível, só o teto de idade decide.
        return version is _UNREACHABLE or version == self.version

    def clear(self) -> None:
        self.rows = None


_memo = _ProcessMemo()


def _read_shared_version() -> object:
    from django.core.cache import cache

    try:
        return cache.get(COPY_VERSION_CACHE_KEY)
    except Exception:
        logger.error(
            "omotenashi.copy: cache compartilhado ilegível; a copy editada no Admin "
            "pode levar até %ss para chegar a este processo",
            int(LOCAL_MEMO_TTL),
            exc_info=True,
        )
        return _UNREACHABLE


def _shared_version() -> object:
    """A versão da copy no cache compartilhado, lida uma vez por request."""
    from shopman.shop.request_memo import memoized

    return memoized(COPY_VERSION_CACHE_KEY, _read_shared_version)


def _load_db_cache() -> dict[str, dict[tuple[str, str], CopyEntry]]:
    """As linhas ativas do banco, do memo do processo enquanto ele valer."""
    import time

    memo = _memo
    version = _shared_version()
    now = time.monotonic()
    if memo.is_fresh(version, now):
        return memo.rows

    cache: dict[str, dict[tuple[str, str], CopyEntry]] = {}
    try:
        from shopman.shop.models.omotenashi_copy import OmotenashiCopy
        for row in OmotenashiCopy.objects.filter(active=True).only(
            "key", "moment", "audience", "title", "message"
        ):
            cache.setdefault(row.key, {})[(row.moment, row.audience)] = CopyEntry(
                title=row.title or "",
                message=row.message or "",
            )
    except Exception:  # silêncio-deliberado: sem tabela (antes do migrate) ou sem banco, vale o padrão do código e o teto relê
        # Model not migrated yet, or DB not reachable — fall back to defaults.
        logger.debug("omotenashi.copy: DB cache load failed, using defaults", exc_info=True)

    memo.rows = cache
    memo.version = version
    memo.loaded_at = now
    return cache


def _publish_new_version() -> None:
    import uuid

    from django.core.cache import cache

    from shopman.shop.request_memo import forget

    _memo.clear()
    forget(COPY_VERSION_CACHE_KEY)
    try:
        # Ficha nova, não contador: uma chave despejada e recriada nunca repete
        # uma versão que algum processo ainda guarda.
        cache.set(COPY_VERSION_CACHE_KEY, uuid.uuid4().hex, timeout=None)
    except Exception:
        logger.error(
            "omotenashi.copy: não consegui publicar a versão nova da copy; os outros "
            "processos só a veem quando o memo deles vencer (até %ss)",
            int(LOCAL_MEMO_TTL),
            exc_info=True,
        )


def invalidate_cache() -> None:
    """Faz todo processo reler a copy do banco. Chame depois de gravar ``OmotenashiCopy``.

    Ligado ao ``post_save``/``post_delete`` do modelo; quem grava sem sinal
    (``QuerySet.update()``, ação em lote do Admin) chama direto. Este processo
    esquece o memo na hora; a versão compartilhada muda quando a transação
    confirma, para que nenhum outro processo releia o banco antes do commit e
    guarde o texto velho sob a versão nova.
    """
    from django.db import transaction

    _memo.clear()
    if transaction.get_connection().in_atomic_block:
        transaction.on_commit(_publish_new_version)
    else:
        # Fora de transação não há commit a esperar (e ``on_commit`` abriria
        # conexão só para descobrir isso).
        _publish_new_version()


def resolve_copy(
    key: str,
    *,
    moment: str,
    audience: str = AUDIENCE_ANON,
) -> CopyEntry:
    """Resolve a copy entry with cascade: DB → defaults, specific → generic.

    Order of precedence:
      1. DB: (key, moment, audience)
      2. DB: (key, moment, *)
      3. DB: (key, *, *)
      4. Code: OMOTENASHI_DEFAULTS[key][moment][audience]
      5. Code: OMOTENASHI_DEFAULTS[key][moment][*]
      6. Code: OMOTENASHI_DEFAULTS[key][*][*]

    Returns an empty CopyEntry as last resort — never raises.
    """
    db = _load_db_cache().get(key, {})
    for m in (moment, WILDCARD):
        for a in (audience, WILDCARD):
            entry = db.get((m, a))
            if entry:
                return entry

    defaults = OMOTENASHI_DEFAULTS.get(key, {})
    for m in (moment, WILDCARD):
        by_audience = defaults.get(m, {})
        for a in (audience, WILDCARD):
            entry = by_audience.get(a)
            if entry:
                return entry

    return CopyEntry()


# ── Introspection (useful for admin preview and tests) ─────────────────


def all_keys() -> Iterable[str]:
    return OMOTENASHI_DEFAULTS.keys()


def default_for(key: str, moment: str = WILDCARD, audience: str = WILDCARD) -> CopyEntry:
    """Return the code-level default for (key, moment, audience). No DB lookup."""
    by_moment = OMOTENASHI_DEFAULTS.get(key, {})
    for m in (moment, WILDCARD):
        by_audience = by_moment.get(m, {})
        for a in (audience, WILDCARD):
            entry = by_audience.get(a)
            if entry:
                return entry
    return CopyEntry()


MOMENT_CHOICES = [(WILDCARD, "(qualquer)")] + [(m, m) for m in ALL_MOMENTS]
AUDIENCE_CHOICES = [(WILDCARD, "(qualquer)")] + [
    (AUDIENCE_ANON, "anônima"),
    (AUDIENCE_NEW, "nova"),
    (AUDIENCE_RETURNING, "recorrente"),
    (AUDIENCE_VIP, "VIP"),
]
