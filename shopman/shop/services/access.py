"""Access-link session service for customer-facing entry points."""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

SOURCE_TO_ORIGIN = {
    "manychat": "whatsapp",
    "api": "web",
    "internal": "web",
}


#: As audiências que a porta da loja (``/a`` → ``api/v1/auth/access/``) troca por sessão
#: (OC-09). Cada uma nomeia um lugar da loja: a entrada geral (WhatsApp, ``#menu``,
#: código NB, aviso, travessia de navegador, Concierge), o Finalizar (link pessoal de
#: campanha, ``campaign_identity``) e a Conta. ``web_support`` não tem porta na loja:
#: um link cunhado para suporte não abre sessão de cliente aqui.
STORE_ENTRY_AUDIENCES = ("web_general", "web_checkout", "web_account")

#: Teto do prazo de um link pedido pela API servidor a servidor (``api/auth/access/create/``).
#: O mesmo teto do link de campanha (``campaign_identity.MAX_HOURS``): a mensagem fica no
#: dispositivo para sempre, o crachá dentro dela não.
S2S_LINK_MAX_TTL_MINUTES = 24 * 60


def token_audience(token_str: str) -> str:
    """A audiência do token, lida antes do resgate (``""`` quando o token não existe)."""
    if not token_str:
        return ""
    try:
        from shopman.doorman.models import AccessLink

        token = AccessLink.get_by_token(token_str)
        return getattr(token, "audience", "") or "" if token else ""
    except Exception:
        logger.exception("access_link_token_audience_failed")
        return ""


def s2s_link_request_error(*, ttl_minutes, audience) -> str:
    """Por que a API servidor a servidor não cunha este link, ou ``""`` quando cunha.

    Prazo acima do teto é RECUSADO, não truncado: quem chama é uma máquina configurada
    uma vez (o External Request do ManyChat), e truncar em silêncio deixaria a
    configuração errada viva para sempre, prometendo um prazo que o link não tem. O
    contrato documentado não manda ``ttl_minutes`` (vale o padrão de 5 minutos), então
    a entrada pelo WhatsApp não muda. Audiência sem porta na loja também é recusada
    aqui, na hora de cunhar: um link que nenhuma porta aceita chegaria ao cliente como
    "este link expirou".
    """
    if ttl_minutes is not None:
        if isinstance(ttl_minutes, bool) or not isinstance(ttl_minutes, int | float):
            return "ttl_minutes deve ser um número de minutos."
        if ttl_minutes > S2S_LINK_MAX_TTL_MINUTES:
            return f"ttl_minutes passa do teto de {S2S_LINK_MAX_TTL_MINUTES} minutos (24 horas)."
    if audience is not None and audience not in STORE_ENTRY_AUDIENCES:
        return "audience sem porta na loja: use " + ", ".join(STORE_ENTRY_AUDIENCES) + "."
    return ""


def exchange_token(token_str: str, request):
    from shopman.doorman import get_access_link_service
    from shopman.doorman.error_codes import ErrorCode
    from shopman.doorman.services.access_link import AuthResult

    from shopman.shop.services.customer_sign_in import mark_method

    # A audiência é aplicada na troca (OC-09). O ``required_audience`` do doorman
    # compara UMA audiência; a porta da loja aceita as suas (``STORE_ENTRY_AUDIENCES``),
    # então a régua é lida aqui, antes do resgate. A audiência não muda depois de
    # cunhada, então ler antes do lock não abre corrida.
    audience = token_audience(token_str)
    if audience and audience not in STORE_ENTRY_AUDIENCES:
        logger.warning("access_link_exchange_wrong_audience audience=%s", audience)
        return AuthResult(
            success=False,
            error="Wrong audience for the store entry.",
            error_code=ErrorCode.TOKEN_INVALID,
        )

    AccessLinkService = get_access_link_service()
    mark_method(request, "access_link")
    return AccessLinkService.exchange(
        token_str=token_str,
        request=request,
        preserve_session_keys=["cart_session_key"],
    )


def redeem_without_session(token_str: str) -> bool:
    """Gasta o link de uso único SEM abrir sessão: o convite que leva só a sacola (OC-18, #3529).

    A mesma régua da troca que abre sessão (``exchange_token``): a audiência da porta da
    loja e o portão de validade do doorman (``Gates.access_link_validity``: usado, vencido),
    sob a trava da linha do link. O link é marcado usado sem usuário: ninguém entrou. Quem
    o recebe é a sacola, nunca a conta (condição 1); ele vale uma vez e no mesmo prazo do
    convite de hoje (condição 2). ``False`` quando não vale, sem dizer por quê.
    """
    from django.db import transaction
    from shopman.doorman.exceptions import GateError
    from shopman.doorman.gates import Gates
    from shopman.doorman.models import AccessLink

    if not token_str:
        return False
    with transaction.atomic():
        token = AccessLink.get_by_token(token_str, for_update=True)
        if token is None or token.audience not in STORE_ENTRY_AUDIENCES:
            return False
        try:
            Gates.access_link_validity(token)
        except GateError:  # silêncio-deliberado: link vencido ou usado é recusa (False)
            return False
        token.mark_used(None)
    return True


def token_metadata(token_str: str) -> dict:
    """Return AccessLink metadata for a raw token without exposing token data."""
    if not token_str:
        return {}
    try:
        from shopman.doorman.models import AccessLink

        token = AccessLink.get_by_token(token_str)
        if token is None:
            return {}
        return token.metadata if isinstance(token.metadata, dict) else {}
    except Exception:
        logger.exception("access_link_token_metadata_failed")
        return {}


def mint_handoff_link(
    *, customer_uuid, next_path: str, identity_strength: str,
    cart_session_key: str = "", ttl_minutes: int = 3,
) -> str:
    """Link de uso único para a MESMA pessoa abrir no navegador do sistema.

    A travessia existe porque pote de cookie de webview não é pote de navegador — ver
    `storefront/api/auth.py::BrowserHandoffView`. A força da identidade viaja no metadata e é
    **reposta** do outro lado: a travessia carrega, nunca promove.

    A sacola viaja junto pelo mesmo motivo de sempre: sessão nova sem sacola é a pior surpresa
    possível para quem estava no meio de um pedido.
    """
    from datetime import timedelta

    from django.utils import timezone
    from shopman.doorman.models import AccessLink

    from shopman.shop.services import storefront_links

    metadata = {
        "next": next_path,
        "login_source": "handoff",
        "identity_strength": identity_strength,
    }
    if cart_session_key:
        metadata["cart_session_key"] = cart_session_key

    _link, raw_token = AccessLink.create_with_token(
        customer_id=customer_uuid,
        audience=AccessLink.Audience.WEB_GENERAL,
        source=AccessLink.Source.INTERNAL,
        expires_at=timezone.now() + timedelta(minutes=max(1, int(ttl_minutes))),
        metadata=metadata,
    )
    base = storefront_links.storefront_url(storefront_links.path_access())
    return f"{base}?t={raw_token}"


def token_source(token_str: str) -> str:
    """A ORIGEM do token (`manychat` | `internal` | `api`), lida antes do resgate.

    ⚠️ É esta a distinção que autoriza confiar no dispositivo, e ela é semântica, não técnica:

    - `manychat` — o link nasceu porque a pessoa MANDOU mensagem no WhatsApp. Enviar de um
      número prova posse dele, e é a mesma prova que o OTP dá (o código também chega naquele
      número). Então confiar no dispositivo aqui é coerente com o que já fazemos no login.
    - `internal` — nós empurramos o link (campanha). Prova que sabemos o número, não que
      quem tocou é a dona: mensagem se encaminha.

    Sem isto, ou nenhuma confirmação valeria para sempre (pedágio semanal), ou toda campanha
    passaria a confiar no dispositivo de quem tocasse primeiro.
    """
    if not token_str:
        return ""
    try:
        from shopman.doorman.models import AccessLink

        token = AccessLink.get_by_token(token_str)
        return getattr(token, "source", "") or "" if token else ""
    except Exception:
        logger.exception("access_link_token_source_failed")
        return ""


def resolve_origin(result) -> str:
    """Determine origin_channel from exchange result metadata."""
    source = "web"
    try:
        from shopman.doorman.models import AccessLink

        token = (
            AccessLink.objects.filter(
                customer_id=result.customer.subject_id,
            )
            .order_by("-created_at")
            .first()
        )
        if token:
            source = token.source
            meta = token.metadata or {}
            if meta.get("channel") == "instagram":
                return "instagram"
            if meta.get("channel") == "whatsapp":
                return "whatsapp"
    except Exception:
        logger.exception("access_link_resolve_origin_failed")

    return SOURCE_TO_ORIGIN.get(source, "web")


# ── Login do site pelo WhatsApp: o destino fica com o navegador que começou ─────
#
# ⚠️ DEV-2026-092 (fala do dono): a cliente tocou em Finalizar, entrou pelo WhatsApp e
# caiu fora do checkout, tendo de tocar em Finalizar de novo. O destino viaja com a
# referência NB-… da mensagem pronta, e a referência é de uso único: a mesma mensagem
# processada duas vezes (reenvio, repetição do External Request), o texto que não chega
# ao ManyChat ou a referência vencida deixam o link da resposta só com o destino genérico
# do ManyChat (``"/menu"``). O botão da resposta abre a loja numa aba nova do MESMO
# navegador, e ali a sacola estava (o cookie é o mesmo), mas o destino não.
#
# Por isso o servidor guarda o destino também na SESSÃO do navegador que começou a
# entrar, junto da tentativa (``WhatsAppVerifyStartView``). A troca do link lê esse
# destino quando o link não traz o do site. Navegador que não começou a entrar não tem
# nada guardado, e quem decide é o link, como sempre.
LOGIN_DESTINATION_SESSION_KEY = "shopman:login-destination"
#: Rotas que nunca são destino de volta: voltar para a entrada é um laço.
_AUTH_ROUTES = ("/entrar", "/a")


def _destination_path(raw: str) -> str:
    """Só caminho interno da loja, e nunca a própria entrada."""
    value = str(raw or "").strip()
    if not value.startswith("/") or value.startswith("//") or "\\" in value:
        return ""
    bare = value.split("?", 1)[0].split("#", 1)[0].rstrip("/") or "/"
    if any(bare == route or bare.startswith(f"{route}/") for route in _AUTH_ROUTES):
        return ""
    return value


def remember_login_destination(request, next_path: str) -> None:
    """Guarda na sessão deste navegador para onde a tentativa de entrar volta.

    Vale pelo mesmo prazo da referência NB-… (``LINK_STATE_TTL_SECONDS``). Tentativa
    sem destino apaga o anterior: o que vale é o último gesto da pessoa.
    """
    import time

    from shopman.doorman.conf import get_doorman_settings

    session = getattr(request, "session", None)
    if session is None:
        return
    path = _destination_path(next_path)
    if not path:
        session.pop(LOGIN_DESTINATION_SESSION_KEY, None)
        return
    session[LOGIN_DESTINATION_SESSION_KEY] = {
        "path": path,
        "until": time.time() + get_doorman_settings().LINK_STATE_TTL_SECONDS,
    }


def pop_login_destination(request) -> str:
    """O destino que este navegador guardou ao começar a entrar (uso único), ou ``""``."""
    import time

    session = getattr(request, "session", None)
    if session is None:
        return ""
    stored = session.pop(LOGIN_DESTINATION_SESSION_KEY, None)
    if not isinstance(stored, dict):
        return ""
    try:
        until = float(stored.get("until") or 0)
    except (TypeError, ValueError):  # silêncio-deliberado: destino com prazo ilegível é descartado (falha fechada)
        return ""
    if until < time.time():
        return ""
    return _destination_path(str(stored.get("path") or ""))


def link_carries_site_context(metadata) -> bool:
    """O link nasceu da referência NB-… do site, resolvida (destino e sacola vieram nela).

    A referência sempre deixa uma marca no link: ``site_return`` (login começado no
    celular), ``released`` (a aba do computador ficou liberável) ou a sacola que viajou.
    Sem nenhuma delas, o ``next`` do link é o genérico de quem o pediu (o ``"/menu"`` do
    ManyChat), nunca o destino do site.
    """
    if not isinstance(metadata, dict):
        return False
    return bool(
        metadata.get("site_return") or metadata.get("released") or metadata.get("cart_session_key")
    )


# ── Login do site pelo WhatsApp: a aba de origem entra sozinha ──────────────────


def site_origin(request, *, create: bool = True) -> str:
    """Impressão digital da sessão deste navegador, criando a sessão se preciso.

    Visitante anônimo pode ainda não ter sessão gravada — e sem chave não há o que
    amarrar. Gravar agora faz o cookie sair nesta mesma resposta. Com ``create=False``
    (a espera da entrada, #3810), sem sessão não há impressão: devolve vazio.
    """
    from shopman.doorman.services.link_state import origin_fingerprint

    session = getattr(request, "session", None)
    if session is None:
        return ""
    if not session.session_key:
        if not create:
            return ""
        session.save()
    return origin_fingerprint(session.session_key or "")


def site_origin_label(request, *, installed: bool = False) -> str:
    """"Safari / iPhone": o nome que a mensagem usa para dizer onde a pessoa entrou.

    O app instalado na tela de início (PWA) não se apresenta como Safari: no iPhone o
    agente de usuário dele não traz o navegador, e "o navegador no iPhone" mandaria a
    pessoa procurar o lugar errado. A própria tela diz que está instalada.
    """
    from shopman.doorman.services.device_trust import describe_user_agent

    user_agent = str(request.META.get("HTTP_USER_AGENT", "") or "")
    label = describe_user_agent(user_agent)
    if "crios" in user_agent.lower():
        # O Chrome do iPhone se apresenta como "CriOS", e o rótulo do Doorman o lia Safari.
        _browser, system = _origin_parts(label)
        label = " / ".join(part for part in ("Chrome", system) if part)
    if installed:
        _browser, system = _origin_parts(label)
        label = " / ".join(part for part in (_INSTALLED_APP, system) if part)
    return label[:60]


# ⚠️ A escada sem fricção do Doorman (decisão do dono, 23/10; celular refeito no
# DEV-2026-112 e no DEV-2026-123, 01/12).
#
# - No CELULAR a mensagem que chega é a prova: a aba que apertou "Abrir o WhatsApp" entra
#   quando a pessoa volta a ela (``confirm_on_arrival``). A resposta não tem botão de
#   volta: no iPhone qualquer link dela abre o navegador embutido do WhatsApp, por cima, e
#   nenhum botão ou script fecha o WhatsApp. O "Não foi você?" (Encerrar acesso) vai junto.
# - No COMPUTADOR a mensagem chega no celular e a aba fica do outro lado da mesa. O botão
#   nomeia o que libera ("Liberar o Chrome no Windows"), e só o toque nele a solta: quem
#   convence alguém a enviar a mensagem com o código dele não entra só porque ela chegou.
#
# Agente de usuário desconhecido conta como celular.
_PHONE_USER_AGENT_MARKERS = ("iphone", "ipod", "mobi", "windows phone")
_INSTALLED_APP = "app da loja"
_KNOWN_BROWSERS = ("Chrome", "Firefox", "Safari", "Edge", _INSTALLED_APP)
_RELEASE_CONFIRM_KEY = "shopman:site-release-offer:{}"


def site_origin_is_phone(request) -> bool:
    """O login começou num celular? Decide o rótulo do botão da resposta."""
    user_agent = str(request.META.get("HTTP_USER_AGENT", "") or "").lower()
    if not user_agent:
        return True
    return any(marker in user_agent for marker in _PHONE_USER_AGENT_MARKERS)


def _origin_parts(origin_label: str) -> tuple[str, str]:
    parts = [part.strip() for part in str(origin_label or "").split("/") if part.strip()]
    browser = next((part for part in parts if part in _KNOWN_BROWSERS), "")
    system = next((part for part in parts if part not in _KNOWN_BROWSERS), "")
    return browser, system


def release_target(origin_label: str) -> str:
    """"o Chrome no Windows": o que o botão da mensagem libera, dito como a pessoa diria."""
    browser, system = _origin_parts(origin_label)
    if browser and system:
        return f"o {browser} no {system}"
    if browser:
        return f"o {browser}"
    if system:
        return f"o navegador no {system}"
    return "o navegador onde você começou"


def release_caption(origin_label: str) -> str:
    """O rótulo do botão, dentro do limite de 20 caracteres do botão do WhatsApp."""
    from shopman.shop.notification_copy import ACCESS_BUTTON_COPY, ACCESS_BUTTON_MAX_CHARS

    template = ACCESS_BUTTON_COPY["release"]
    full = template.format(target=release_target(origin_label))
    if len(full) <= ACCESS_BUTTON_MAX_CHARS:
        return full
    browser, _system = _origin_parts(origin_label)
    if browser:
        short = template.format(target=f"o {browser}")
        if len(short) <= ACCESS_BUTTON_MAX_CHARS:
            return short
    return ACCESS_BUTTON_COPY["release_fallback"]


def phone_return_line(origin_label: str) -> str:
    """Como voltar à loja, no celular, dito para o lugar de onde a pessoa veio.

    "Safari / iPhone" → "toque em ◀ Safari, no alto da tela"; o app instalado e o Android
    não têm esse atalho. Sem origem reconhecida, a frase genérica.
    """
    from shopman.shop.notification_copy import ACCESS_RETURN_COPY

    browser, system = _origin_parts(origin_label)
    if browser == _INSTALLED_APP:
        return ACCESS_RETURN_COPY["installed_app"]
    if browser and system in ("iPhone", "iPad"):
        return ACCESS_RETURN_COPY["ios_browser"].format(browser=browser)
    if browser:
        return ACCESS_RETURN_COPY["browser"].format(browser=browser)
    return ACCESS_RETURN_COPY["fallback"]


def offer_site_release(revoke_ref: str) -> str:
    """A referência do botão da resposta (vai no fragmento do link de ``/liberar-acesso``).

    É separada da referência do "Não foi você?": quem tem o link de liberar não ganha,
    só por isso, o poder de derrubar a conta inteira, e vice-versa.
    """
    import secrets

    from django.core.cache import cache
    from shopman.doorman.conf import get_doorman_settings

    if not revoke_ref:
        return ""
    release_ref = secrets.token_urlsafe(24)
    cache.set(
        _RELEASE_CONFIRM_KEY.format(release_ref),
        {"revoke_ref": revoke_ref},
        timeout=get_doorman_settings().LINK_STATE_TTL_SECONDS,
    )
    return release_ref


def _confirm(revoke_ref: str) -> dict | None:
    from django.utils import timezone
    from shopman.doorman.services.link_state import get_revocation, store_revocation

    record = get_revocation(revoke_ref) if revoke_ref else None
    if record is None:
        # O "Não foi você?" chegou antes: não há mais o que liberar.
        return None
    if not record.get("confirmed_at"):
        record["confirmed_at"] = timezone.now().isoformat()
        store_revocation(revoke_ref, record)
    return record


def confirm_site_release(release_ref: str) -> dict | None:
    """O toque em "Liberar o Chrome" na resposta: ``{"origin_label"}``, ou None se a
    oferta venceu ou foi encerrada.

    É este toque que deixa a aba do computador entrar. Repetir não estraga nada.
    """
    from django.core.cache import cache

    if not release_ref:
        return None
    offer = cache.get(_RELEASE_CONFIRM_KEY.format(release_ref))
    if not isinstance(offer, dict) or not offer.get("revoke_ref"):
        return None
    record = _confirm(str(offer["revoke_ref"]))
    if record is None:
        return None
    announce_site_release(str(offer["revoke_ref"]))
    return {
        "origin_label": str(record.get("origin_label") or ""),
    }


def confirm_on_arrival(revoke_ref: str) -> bool:
    """Login começado no CELULAR: a mensagem que chegou do WhatsApp dele É a prova de que
    o número é dele, e a aba de origem fica liberada na hora (DEV-2026-112, dono 30/11).

    No iPhone um link da resposta abre o navegador embutido do WhatsApp, que não tem nada
    em comum com o Safari, o Chrome ou o app instalado de onde a pessoa saiu. Pedir o toque
    lá para liberar a aba de cá fazia a entrada depender de um navegador que não é o dela.
    A defesa contra a "mensagem encomendada" continua: o "Encerrar acesso" vai na resposta.
    """
    return _confirm(revoke_ref) is not None


#: O aviso da espera da entrada (#3810): corpo vazio, só o gatilho. A verdade é o
#: ``claim`` (o fetch canônico); o canal é ``login-<impressão digital da sessão>``.
LOGIN_WAIT_EVENT = "login-wait"


def login_wait_channel(origin: str) -> str:
    return f"login-{origin}"


def announce_site_release(revoke_ref: str) -> None:
    """Avisa a aba de origem, por SSE, que a liberação dela mudou (chegou ou foi liberada).

    A aba visível pergunta o ``claim`` na hora, em vez de esperar o próximo poll (que segue
    como queda). Sai depois do commit: o ``claim`` troca o token, que tem de estar gravado.
    Falhar aqui nunca derruba a entrada: o poll e a volta à aba seguem achando a liberação.
    """
    from django.db import transaction
    from shopman.doorman.services.link_state import get_revocation

    try:
        record = get_revocation(revoke_ref) if revoke_ref else None
    except Exception:
        # O aviso é só gatilho: a mensagem que vem depois dele não pode cair junto.
        logger.warning("access_link.login_wait_push_failed", exc_info=True)
        return
    origin = str((record or {}).get("origin") or "")
    if not origin:
        return

    def _send() -> None:
        try:
            from django_eventstream import send_event

            send_event(login_wait_channel(origin), LOGIN_WAIT_EVENT, {})
        except Exception:
            logger.warning("access_link.login_wait_push_failed", exc_info=True)

    transaction.on_commit(_send)


def pop_site_release(request) -> dict | None:
    """A liberação para ESTE navegador (uso único), se o botão da mensagem já foi tocado.

    A mensagem deixa a liberação esperando; sem o toque em "Liberar o Chrome no Windows"
    ela volta para a espera e a aba continua do lado de fora.

    Três respostas, porque a tela diz coisas diferentes em cada uma (#3271):

    - ``None``: nada chegou para este navegador (a mensagem não chegou, ou o "Não foi
      você?" desfez a entrada);
    - ``{"confirmed": False}``: a mensagem chegou e a liberação espera o toque no botão
      da resposta. Ela volta para a espera intacta; o que sai daqui não abre nada;
    - ``{"confirmed": True, "token": …, "revoke_ref": …}``: o botão foi tocado, a aba
      pode entrar, e a liberação foi consumida.
    """
    from shopman.doorman.services.link_state import (
        get_revocation,
        origin_fingerprint,
        pop_release,
        release_to_origin,
    )

    session = getattr(request, "session", None)
    if session is None or not session.session_key:
        return None
    origin = origin_fingerprint(session.session_key)
    release = pop_release(origin)
    if not release:
        return None
    revoke_ref = str(release.get("revoke_ref") or "")
    record = get_revocation(revoke_ref) if revoke_ref else None
    if record is None:
        return None
    if not record.get("confirmed_at"):
        release_to_origin(origin, token=str(release.get("token") or ""), revoke_ref=revoke_ref)
        return {"confirmed": False}
    return {**release, "confirmed": True}


def record_site_release_login(revoke_ref: str, *, request, response) -> None:
    """Depois da troca: guarda a sessão e o dispositivo nascidos dela, para o
    "Não foi você?" da mensagem poder derrubar os dois."""
    from django.utils import timezone
    from shopman.doorman.conf import get_doorman_settings
    from shopman.doorman.models import TrustedDevice
    from shopman.doorman.services.link_state import get_revocation, store_revocation

    record = get_revocation(revoke_ref)
    if record is None:
        return
    # A hora do login marca a janela: passkey criada depois dela pode ser de quem
    # entrou no lugar da dona, e o "Não foi você?" a derruba junto.
    record["logged_in_at"] = timezone.now().isoformat()
    record["session_key"] = getattr(getattr(request, "session", None), "session_key", "") or ""
    cookie = response.cookies.get(get_doorman_settings().DEVICE_TRUST_COOKIE_NAME)
    if cookie is not None and cookie.value:
        device = TrustedDevice.verify_token(cookie.value)
        if device is not None:
            record["device_id"] = str(device.id)
    store_revocation(revoke_ref, record)


def revoke_site_release(ref: str) -> bool:
    """"Não foi você?": cancela a liberação pendente e derruba TUDO o que ela pode ter aberto.

    Quem tem a referência é quem recebeu a mensagem — o dono do número. Idempotente
    do ponto de vista dele: a segunda vez só não encontra mais nada.

    Derrubar só a sessão e o dispositivo nascidos da liberação não basta: na janela entre
    o login e o toque, quem entrou pode ter aberto outra sessão, confiado outro navegador
    ou cadastrado uma passkey, e cada um desses sobrevive sozinho. Por isso o toque
    encerra todas as sessões e todos os dispositivos lembrados da conta, e apaga as
    passkeys criadas depois daquele login. A dona volta a entrar com um código, que só
    chega no número dela.
    """
    from datetime import datetime
    from importlib import import_module

    from django.conf import settings
    from shopman.doorman.models import CustomerUser, Passkey, TrustedDevice
    from shopman.doorman.services.link_state import pop_release, pop_revocation

    from shopman.shop.services import customer_sign_in
    from shopman.shop.services import devices as device_service

    record = pop_revocation(ref)
    if record is None:
        return False

    pop_release(str(record.get("origin") or ""))

    session_key = str(record.get("session_key") or "")
    if session_key:
        store = import_module(settings.SESSION_ENGINE).SessionStore
        store(session_key=session_key).delete()

    device_id = str(record.get("device_id") or "")
    if device_id:
        device = TrustedDevice.objects.filter(id=device_id).first()
        if device is not None:
            device.revoke()

    # Todas as sessões e dispositivos lembrados do cliente; passkeys desde o login. Sem
    # hora de login (a liberação ainda não tinha sido trocada quando a dona tocou), nenhuma
    # passkey nasceu daquele acesso, e as dela ficam.
    customer_id = str(record.get("customer_id") or "")
    sessions = devices = passkeys = 0
    if customer_id:
        link = CustomerUser.objects.filter(customer_id=customer_id).select_related("user").first()
        if link is not None:
            sessions = customer_sign_in.revoke_other_sessions(user=link.user, current_session_key="")
        devices = device_service.revoke_all(customer_id=customer_id)
        try:
            since = datetime.fromisoformat(str(record.get("logged_in_at") or ""))
        except ValueError:
            since = None
        if since is not None:
            passkeys, _ = Passkey.objects.filter(customer_id=customer_id, created_at__gte=since).delete()

    logger.warning(
        "access_link.site_release_revoked tinha_sessao=%s tinha_dispositivo=%s "
        "sessoes=%s dispositivos=%s passkeys=%s",
        bool(session_key), bool(device_id), sessions, devices, passkeys,
    )
    return True
