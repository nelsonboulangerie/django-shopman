"""Login por WhatsApp via access link (start leve).

O botão do site traz o cliente para o fluxo de access link do doorman: guardamos o
contexto ({cart_session_key, next}) sob um código ``NB-XxXx`` de uso único no cache e
devolvemos um deep link ``wa.me`` já preenchido. O cliente envia a mensagem; o ManyChat
casa a intenção ``#menu`` e cria o access link (``AccessLinkCreateView``), que loga a
sessão e adota a sacola quando a mensagem também traz um código ``NB-*``. A identidade é
o número que ENVIA a mensagem (zero-telefone).

O código também lembra QUAL navegador apertou o botão (impressão digital da sessão). Quando
a mensagem chega, a liberação daquele navegador fica esperando o toque no botão da
resposta; depois do toque, ele entra sozinho assim que a pessoa volta para ele. É isso que responde à queixa de "ir para o
WhatsApp e depois sair de novo por um link": o caminho principal termina onde começou.
"""

from __future__ import annotations

import logging
import re
import urllib.parse

from django.conf import settings

logger = logging.getLogger(__name__)


class WhatsAppVerifyUnavailable(RuntimeError):
    """A loja não tem um destinatário configurado para o login por WhatsApp."""


def _config() -> dict:
    return getattr(settings, "SHOPMAN_WA_VERIFY", {}) or {}


def _wa_number() -> str:
    """Número (só dígitos, E.164 sem '+') do WhatsApp da loja para o deep link.

    Sem ``SHOPMAN_WHATSAPP_VERIFY_NUMBER``, cai para ``Shop.phone`` — e isso é normal,
    não degradação: a casa pode ter UM número só, e um fixo com WhatsApp Business é o
    caso da Nelson. A env existe para quando o WhatsApp do bot é diferente do telefone
    de contato publicado.

    O que é defeito de verdade é não ter número NENHUM: ``start_access_link`` falha
    antes de criar o código, e a API devolve uma recuperação estruturada por SMS/ajuda.
    """
    num = re.sub(r"\D", "", str(_config().get("number") or ""))
    if num:
        return num
    try:
        from shopman.shop.models import Shop

        shop = Shop.objects.first()
        if shop and getattr(shop, "phone", ""):
            fallback = re.sub(r"\D", "", shop.phone)
            if fallback:
                logger.info("wa_access.number_from_shop_phone")
                return fallback
    except Exception:  # silêncio-deliberado: sem Shop legível cai no logger.error logo abaixo, que grita
        logger.debug("wa_verify: fallback para Shop.phone degradado", exc_info=True)
    logger.error(
        "wa_access.no_number — login por WhatsApp sem destinatário: nem "
        "SHOPMAN_WHATSAPP_VERIFY_NUMBER nem Shop.phone. O start será recusado e a "
        "superfície deverá oferecer SMS/ajuda."
    )
    return ""


def _safe_next(raw: str) -> str:
    """Destino pós-login. Só caminhos internos (guard de open-redirect): começa com
    '/' e não '//' (protocol-relative). Caso contrário, vazio."""
    value = (raw or "").strip()
    if value.startswith("/") and not value.startswith("//"):
        return value
    return ""


def is_checkout_next(path: str) -> bool:
    return bool(re.search(r"/(?:checkout|finalizar)(?:/|$)", path))


_DEFAULT_MESSAGE = "Olá! Quero entrar no site da {shop} (ref. {code})"


def _shop_name() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.objects.first()
        return str(getattr(shop, "name", "") or "").strip() or "loja"
    except Exception:  # silêncio-deliberado: sem nome, a frase diz "loja" e o login segue
        logger.debug("wa_access.shop_name_degraded", exc_info=True)
        return "loja"


def _access_message_text(code: str) -> str:
    """Mensagem pré-preenchida do botão do site.

    Uma frase que a pessoa mandaria por conta própria ("Olá! Quero entrar no site da
    …"), com o ``NB-XxXx`` no fim como referência. O ManyChat dispara o flow pela
    palavra-chave "quero entrar no site" (``#menu`` segue valendo para quem digita).
    O ``NB-XxXx`` é payload técnico para recuperar contexto, não gatilho.
    """
    template = str(_config().get("access_message_template") or _DEFAULT_MESSAGE)
    try:
        return template.format(code=code, shop=_shop_name())
    except (KeyError, IndexError, ValueError):
        return _DEFAULT_MESSAGE.format(code=code, shop=_shop_name())


def _access_deep_link(code: str, number: str) -> str:
    query = urllib.parse.quote(_access_message_text(code))
    return f"https://wa.me/{number}?text={query}"


def _access_app_link(code: str, number: str) -> str:
    """O mesmo envio, direto pelo app do WhatsApp (celular, DEV-2026-120).

    O ``wa.me`` é página: aberto do celular, o Safari o abre numa aba nova (no app
    instalado, numa folha por cima da loja), e é ELA que aparece quando a pessoa volta do
    WhatsApp. A aba de /entrar, que é quem entra sozinha, fica escondida atrás. O endereço
    do app abre o WhatsApp sem a página sair do lugar.
    """
    query = urllib.parse.quote(_access_message_text(code))
    return f"whatsapp://send?phone={number}&text={query}"


def start_access_link(
    *, cart_session_key: str = "", next_path: str = "", origin: str = "", origin_label: str = "",
    from_phone: bool = True, return_via: str = "",
) -> dict:
    """Guarda o contexto do site ({cart_session_key, next}) sob um código NB-XxXx
    (uso único, no cache) e devolve o deep link com o código pré-preenchido.

    A identidade é o número que envia a mensagem no WhatsApp; o código só carrega
    contexto (destino + sacola), consumido na criação do access link
    (``AccessLinkCreateView``). A aba de origem consulta a liberação pelo ``claim``.
    """
    from shopman.doorman.services.link_state import store_state

    # Falhar antes de criar o NB evita um estado órfão e, principalmente, evita
    # devolver ``wa.me/?text=...``: esse link abre o seletor de contatos e faz a
    # pessoa acreditar que escolheu o destinatário errado. A superfície recebe um
    # erro recuperável e promove SMS/ajuda.
    number = _wa_number()
    if not number:
        raise WhatsAppVerifyUnavailable("WhatsApp da loja sem número configurado")

    from shopman.shop.notification_copy import ACCESS_BUTTON_COPY
    from shopman.shop.services import access as access_service

    state: dict = {}
    # A sessão que apertou o botão (impressão digital, nunca a chave): a mensagem deixa a
    # liberação esperando por ela (``doorman.services.site_context.release_origin``).
    # - No CELULAR a mensagem que chega do WhatsApp dele já é a prova, e a aba entra assim
    #   que a pessoa volta a ela (DEV-2026-112). No iPhone o botão da resposta abre o
    #   navegador embutido do WhatsApp, que não é o Safari, o Chrome nem o app instalado:
    #   a entrada nunca pode depender dele. ``return_via`` diz por onde a página do botão
    #   devolve a pessoa ao navegador de onde ela veio.
    # - No COMPUTADOR o botão da resposta nomeia o navegador que libera, e só o toque nele
    #   o solta (decisão do dono, 23/10).
    if origin:
        state["origin"] = origin
        if origin_label:
            state["origin_label"] = origin_label
    if from_phone:
        state["site_return"] = "phone"
        # "phone": celular de navegador que nenhum endereço reabre; a página só diz para voltar.
        state["return_via"] = return_via or "phone"
        return_mode = "same_device"
        return_button = ACCESS_BUTTON_COPY["return_to_store"]
    else:
        return_mode = "other_device"
        return_button = access_service.release_caption(origin_label)
    if cart_session_key:
        state["cart_session_key"] = str(cart_session_key)
    safe_next = _safe_next(next_path)
    if safe_next and (cart_session_key or not is_checkout_next(safe_next)):
        state["next"] = safe_next

    code = store_state(state)
    has_cart_context = bool(cart_session_key)
    logger.info(
        "wa_access.start code_issued has_cart=%s has_next=%s",
        has_cart_context,
        bool(state.get("next")),
    )
    return {
        "code": code,
        "message": _access_message_text(code),
        "deep_link": _access_deep_link(code, number),
        # No celular o botão abre o app por este, sem trocar de aba; o ``deep_link`` fica
        # como plano B (sem WhatsApp instalado) e para o computador.
        "app_link": _access_app_link(code, number) if from_phone else "",
        "wa_number": number,
        "has_context": has_cart_context,
        "has_cart_context": has_cart_context,
        # A tela diz qual botão da resposta tocar, com o mesmo rótulo da mensagem, e se
        # a resposta chega neste celular (é preciso voltar a esta tela) ou noutro dispositivo.
        "return_mode": return_mode,
        "return_button": return_button,
    }
