"""O checklist vivo de cada canal na aba Canais do Gestor.

A pergunta que cada card responde: *o que falta para este canal funcionar, e
onde se resolve?* Não é tutorial que se faz uma vez — é lido de novo a cada
abertura, a partir do que a casa já registra:

- **iFood**: credenciais (``SHOPMAN_IFOOD``), a conferência do módulo Merchant
  (``IFoodStoreStatus``: horário gravado, polling, erro de leitura), os vínculos
  do cardápio importado (``CatalogSnapshot`` × ``CatalogBinding``) e o resultado
  do envio de produtos (``CatalogSyncState``).
- **TV (menuboard)**: ligada, coleções escolhidas e com produto, e as TVs
  autorizadas (``TrustedDevice`` com ``subject_type="display"``) — a TV busca o
  quadro a cada 30 s, e cada busca carimba ``last_used_at``.
- **Feed Google/Meta**: ligado (pausado, a plataforma recebe tudo fora de estoque) e com coleções
  que têm produto. No Google, também o código da loja do Perfil da Empresa (sem ele não vai
  retirada nem estoque da loja) e o estado dos dois recursos da loja física que o Google
  revisa à parte, a retirada no mesmo dia e a disponibilidade na loja
  (``services/google_store_review``, lido pelo worker; abrir Canais não chama o Google).
- **Loja online**: a prontidão de Pix, cartão e código de login
  (``integration_readiness``) — sem eles o cliente não entra ou não paga.

Cada item traz a AÇÃO que o resolve, com destino declarado (``gestor`` = rota do
app, ``admin`` = Admin, ``pair`` = mostrar o endereço e o QR para abrir na TV,
``collections`` = abrir a escolha de coleções do próprio card, ``external`` = endereço
completo fora do sistema, como o Merchant Center). Item que exigiria
dado que a casa não guarda fica de fora, em vez de adivinhado.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.conf import settings
from django.db.models import Count, Q
from django.utils import timezone
from shopman.utils.formatting import format_clock, format_local

#: A conferência com o iFood roda no maintenance-worker a cada ~5 min; duas voltas
#: sem ela é o worker parado, não atraso.
IFOOD_CHECK_STALE_AFTER = timedelta(minutes=10)
#: A TV busca o quadro a cada 30 s. Cinco minutos sem busca é TV desligada, sem
#: rede ou com a página fechada.
DISPLAY_SEEN_STALE_AFTER = timedelta(minutes=5)
#: Uma TV só conta como "em uso" se buscou o quadro no último dia — autorização
#: antiga de uma TV trocada não deve acender aviso de vencimento.
DISPLAY_IN_USE_WINDOW = timedelta(days=1)
#: A autorização da TV vence ``DEVICE_TRUST_TTL_DAYS`` depois do ÚLTIMO uso, e ela
#: passa a receber 403. Cada busca do quadro renova o prazo, então uma TV em uso
#: (``DISPLAY_IN_USE_WINDOW``) só chega a uma semana do vencimento se o prazo
#: configurado for menor que isso. Avisar com uma semana de folga.
DISPLAY_EXPIRY_WARNING = timedelta(days=7)

OK = "ok"
TODO = "todo"

# O Gestor é tela de operador: nenhum item cita variável de ambiente, worker ou
# deploy (defeito D6 de docs/reference/omotenashi-copy.md). Quando a correção não
# está ao alcance dele, o item diz o efeito e a quem recorrer; o detalhe técnico
# mora no Admin (diagnóstico de integrações).
_ASK_SUPPORT = "Avise o responsável pelo sistema."
_ASK_SUPPORT_LOWER = "avise o responsável pelo sistema."

_DISPLAY_SUBJECT = "display"


@dataclass(frozen=True)
class ChannelHealthItem:
    key: str
    state: str  # ok | todo
    label: str
    hint: str = ""
    action_label: str = ""
    # gestor | admin | pair | collections | external — quem resolve o caminho.
    action_target: str = ""
    action_path: str = ""


@dataclass(frozen=True)
class ChannelHealthLink:
    label: str
    target: str  # django | external
    path: str


@dataclass(frozen=True)
class ChannelHealthProjection:
    ref: str
    ready: bool
    summary: str
    items: tuple[ChannelHealthItem, ...]
    preview: tuple[ChannelHealthLink, ...] = ()


@dataclass(frozen=True)
class ChannelHealthBoardProjection:
    channels: tuple[ChannelHealthProjection, ...]


def _hhmm(value: datetime, now: datetime) -> str:
    local = timezone.localtime(value)
    if local.date() == timezone.localtime(now).date():
        return format_clock(local)
    return format_local(local, "%d/%m às {clock}")


def _plural(count: int, one: str, many: str) -> str:
    return one if count == 1 else many


def _health(ref: str, items: list[ChannelHealthItem], preview=()) -> ChannelHealthProjection:
    todo = sum(1 for item in items if item.state == TODO)
    summary = "Tudo certo" if not todo else f"{todo} {_plural(todo, 'pendência', 'pendências')}"
    return ChannelHealthProjection(ref=ref, ready=not todo, summary=summary, items=tuple(items), preview=tuple(preview))


# ── iFood ─────────────────────────────────────────────────────────────────────


def _ifood_items(channel, *, now: datetime) -> list[ChannelHealthItem]:
    from shopman.shop.models import CatalogBinding, CatalogSnapshot, IFoodStoreStatus
    from shopman.shop.models.catalog_sync import CatalogSyncState
    from shopman.shop.services import business_calendar, ifood_merchant

    cfg = getattr(settings, "SHOPMAN_IFOOD", {}) or {}
    items: list[ChannelHealthItem] = []

    has_credentials = bool(str(cfg.get("client_id") or "").strip() and str(cfg.get("client_secret") or "").strip())
    items.append(ChannelHealthItem(
        key="credentials",
        state=OK if has_credentials else TODO,
        label="A casa está conectada ao iFood" if has_credentials else "A casa não está conectada ao iFood: nenhum pedido do iFood entra",
        hint="" if has_credentials else _ASK_SUPPORT,
    ))
    merchant = ifood_merchant.merchant_id()
    items.append(ChannelHealthItem(
        key="merchant",
        state=OK if merchant else TODO,
        label="Loja do iFood vinculada" if merchant else "A casa não sabe qual é a loja dela no iFood",
        hint="" if merchant else _ASK_SUPPORT,
    ))

    # Horário: só é "gravado" quando o módulo Merchant está ligado E a casa
    # declarou grade semanal — sem grade não há o que gravar (ver `governs`).
    status = IFoodStoreStatus.objects.filter(merchant_id=merchant).first() if merchant else None
    merchant_on = ifood_merchant.enabled()
    if not merchant_on:
        # Escolha da casa, não defeito: dito como efeito, sem acender pendência.
        items.append(ChannelHealthItem(
            key="hours", state=OK,
            label="O horário do iFood segue o do Portal do Parceiro",
            hint="Feriados e pausas do iFood também se fazem lá.",
        ))
    elif not business_calendar.has_regular_hours():
        items.append(ChannelHealthItem(
            key="hours", state=TODO,
            label="A loja não tem horário semanal declarado",
            hint="Sem ele, não há horário para gravar no iFood.",
            action_label="Declarar horário", action_target="admin", action_path="/admin/shop/shop/",
        ))
    elif status is None or status.synced_at is None:
        items.append(ChannelHealthItem(
            key="hours", state=TODO,
            label="O horário da loja ainda não foi gravado no iFood",
            hint="A gravação sai na próxima conferência do iFood.",
        ))
    else:
        items.append(ChannelHealthItem(
            key="hours", state=OK, label=f"Horário da loja gravado no iFood ({_hhmm(status.synced_at, now)})",
        ))

    # Conferência e polling: só se sabe com o módulo Merchant ligado — é ele que lê
    # o `GET /status`, e é o `is-connected` do iFood que diz se o polling chega.
    if merchant_on and business_calendar.has_regular_hours():
        if status is not None and status.last_error:
            items.append(ChannelHealthItem(
                key="polling", state=TODO,
                label="A última conferência com o iFood falhou",
                hint="A casa tenta de novo sozinha em alguns minutos. Se continuar, " + _ASK_SUPPORT_LOWER,
            ))
        elif status is None or status.checked_at is None:
            items.append(ChannelHealthItem(
                key="polling", state=TODO,
                label="O iFood ainda não foi conferido",
                hint="A primeira conferência sai em até 5 minutos.",
            ))
        elif now - status.checked_at > IFOOD_CHECK_STALE_AFTER:
            items.append(ChannelHealthItem(
                key="polling", state=TODO,
                label=f"A casa parou de conferir o iFood (última às {_hhmm(status.checked_at, now)})",
                hint="Sem a conferência, a casa não percebe o iFood fechado. " + _ASK_SUPPORT,
            ))
        elif any(isinstance(p, dict) and p.get("code") == "is-connected" for p in status.problems or []):
            items.append(ChannelHealthItem(
                key="polling", state=TODO,
                label="O iFood não está ouvindo a casa e fecha a loja para pedidos",
                hint=_ASK_SUPPORT,
            ))
        else:
            items.append(ChannelHealthItem(
                key="polling", state=OK,
                label=f"O iFood está ouvindo a casa (conferido às {_hhmm(status.checked_at, now)})",
            ))

    # Vínculos: o cardápio importado do iFood × os produtos da casa.
    catalog_path = f"/channels/{channel.ref}/catalog"
    snapshot = CatalogSnapshot.objects.filter(channel=channel).defer("raw_json").first()
    if snapshot is None:
        items.append(ChannelHealthItem(
            key="bindings", state=TODO,
            label="O cardápio do iFood ainda não foi importado",
            hint="Importe para ligar cada item do iFood a um produto da casa.",
            action_label="Importar", action_target="gestor", action_path=catalog_path,
        ))
    else:
        bound = CatalogBinding.objects.filter(
            channel=channel, provider=snapshot.provider, account_ref=snapshot.account_ref,
            catalog_ref=snapshot.catalog_ref, context=snapshot.context,
        ).count()
        unbound = max(snapshot.item_count - bound, 0)
        if unbound:
            items.append(ChannelHealthItem(
                key="bindings", state=TODO,
                label=f"{unbound} {_plural(unbound, 'item do iFood sem produto vinculado', 'itens do iFood sem produto vinculado')}",
                action_label="Vincular", action_target="gestor", action_path=catalog_path,
            ))
        else:
            items.append(ChannelHealthItem(key="bindings", state=OK, label="Todos os itens do iFood vinculados"))

    # Recusas: o envio de produtos que o iFood devolveu com erro.
    sync = CatalogSyncState.objects.filter(channel_ref=channel.ref).aggregate(
        observed=Count("pk"), errors=Count("pk", filter=Q(status="error")),
    )
    if sync["errors"]:
        errors = sync["errors"]
        items.append(ChannelHealthItem(
            key="refused", state=TODO,
            label=f"{errors} {_plural(errors, 'produto recusado', 'produtos recusados')} pelo iFood",
            action_label="Ver e corrigir", action_target="gestor",
            action_path=f"/catalog?surface={channel.ref}&sync=error",
        ))
    elif sync["observed"]:
        items.append(ChannelHealthItem(key="refused", state=OK, label="Nenhum produto recusado pelo iFood"))
    return items


# ── Menuboard e feeds ─────────────────────────────────────────────────────────


def _collection_items(display: dict) -> list[ChannelHealthItem]:
    from shopman.offerman.models import Collection

    refs = [str(ref) for ref in (display.get("collections") or [])]
    if not refs:
        return [ChannelHealthItem(
            key="collections", state=TODO, label="Nenhuma coleção escolhida: nada a exibir",
            action_label="Escolher coleções", action_target="collections",
        )]
    existing = {c.ref: c for c in Collection.objects.filter(ref__in=refs, is_active=True)}
    items: list[ChannelHealthItem] = []
    gone = [ref for ref in refs if ref not in existing]
    if gone:
        items.append(ChannelHealthItem(
            key="collections_gone", state=TODO,
            label=f"{len(gone)} {_plural(len(gone), 'coleção escolhida não existe mais', 'coleções escolhidas não existem mais')}",
            action_label="Revisar coleções", action_target="collections",
        ))
    if not any(collection.product_queryset().exists() for collection in existing.values()):
        items.append(ChannelHealthItem(
            key="collections", state=TODO, label="As coleções escolhidas estão sem produtos",
            action_label="Escolher coleções", action_target="collections",
        ))
    elif not gone:
        count = len(existing)
        items.append(ChannelHealthItem(
            key="collections", state=OK,
            label=f"{count} {_plural(count, 'coleção escolhida', 'coleções escolhidas')}, com produtos",
        ))
    return items


def _is_on(channel, now: datetime) -> bool:
    """O toggle "Ativo" AGORA: a janela do gesto pelo relógio, não pelo carimbo."""
    from shopman.shop.services.channel_switch import effective_active

    return effective_active(channel, now=now)


def _active_item(channel, *, paused_label: str, now: datetime) -> ChannelHealthItem:
    if _is_on(channel, now):
        return ChannelHealthItem(key="active", state=OK, label="Ligado")
    return ChannelHealthItem(key="active", state=TODO, label=paused_label, hint="Ligue no botão Ativo do card.")


def _display_player_item(players, *, now: datetime) -> ChannelHealthItem | None:
    """Pulso do controlador CEC, separado dos navegadores que pintam as TVs."""
    if not players:
        return None
    last_seen = max((device.last_used_at for device in players if device.last_used_at), default=None)
    if last_seen is None:
        return ChannelHealthItem(
            key="player", state=TODO, label="Player do Raspberry Pi ainda não conectou",
            hint="Confira o serviço do player e a rede do Raspberry Pi. " + _ASK_SUPPORT,
        )
    if now - last_seen > DISPLAY_SEEN_STALE_AFTER:
        return ChannelHealthItem(
            key="player", state=TODO, label=f"Player do Raspberry Pi sem contato desde {_hhmm(last_seen, now)}",
            hint="As TVs podem não acordar no próximo horário. " + _ASK_SUPPORT,
        )
    return ChannelHealthItem(
        key="player", state=OK, label=f"Player do Raspberry Pi conectado às {_hhmm(last_seen, now)}",
    )


def _display_devices(channel, *, now: datetime) -> list[ChannelHealthItem]:
    """TVs autorizadas, a última busca do quadro e o vencimento da autorização."""
    from shopman.doorman.conf import doorman_settings
    from shopman.doorman.models import TrustedDevice

    from shopman.shop.menuboard_access import is_menuboard_player_device

    # Menuboard público (escotilha explícita) ou sem confiança de dispositivo: a TV
    # não precisa de autorização, e a busca dela não deixa rastro — nada a medir.
    if getattr(settings, "SHOPMAN_MENUBOARD_PUBLIC", False) or not doorman_settings.DEVICE_TRUST_ENABLED:
        return []
    trusted = [d for d in TrustedDevice.active_for(_DISPLAY_SUBJECT, channel.ref) if d.expires_at > now]
    players = [device for device in trusted if is_menuboard_player_device(device)]
    devices = [device for device in trusted if not is_menuboard_player_device(device)]
    player_item = _display_player_item(players, now=now)
    if not devices:
        items = [ChannelHealthItem(
            key="paired", state=TODO, label="Nenhuma TV autorizada a mostrar este quadro",
            hint="Abra o endereço na TV e entre uma vez com um operador.",
            action_label="Parear uma TV", action_target="pair",
        )]
        if player_item:
            items.append(player_item)
        return items
    items = [ChannelHealthItem(
        key="paired", state=OK,
        label=f"{len(devices)} {_plural(len(devices), 'TV autorizada', 'TVs autorizadas')}",
    )]
    seen = [d.last_used_at for d in devices if d.last_used_at]
    last_seen = max(seen) if seen else None
    if last_seen is None:
        items.append(ChannelHealthItem(
            key="seen", state=TODO, label="Nenhuma TV buscou o quadro ainda",
            hint="Confira se a TV está ligada e com o endereço aberto.",
            action_label="Parear uma TV", action_target="pair",
        ))
    elif now - last_seen > DISPLAY_SEEN_STALE_AFTER:
        items.append(ChannelHealthItem(
            key="seen", state=TODO, label=f"Nenhuma TV buscou o quadro desde {_hhmm(last_seen, now)}",
            hint="Confira se a TV está ligada, com rede e com o endereço aberto.",
            action_label="Parear uma TV", action_target="pair",
        ))
    else:
        items.append(ChannelHealthItem(key="seen", state=OK, label=f"A TV buscou o quadro às {_hhmm(last_seen, now)}"))
    in_use = [d for d in devices if d.last_used_at and now - d.last_used_at <= DISPLAY_IN_USE_WINDOW]
    expiring = [d for d in in_use if d.expires_at - now <= DISPLAY_EXPIRY_WARNING]
    if expiring:
        soonest = min(d.expires_at for d in expiring)
        days = max((soonest - now).days, 0)
        when = "hoje" if days == 0 else "amanhã" if days == 1 else f"em {days} dias"
        items.append(ChannelHealthItem(
            key="expiry", state=TODO, label=f"A autorização da TV vence {when}",
            hint="Vencida, a TV para de mostrar o quadro. Renove abrindo o endereço na TV com um operador.",
            action_label="Renovar", action_target="pair",
        ))
    if player_item:
        items.append(player_item)
    return items


def _display_health(channel, *, now: datetime) -> ChannelHealthProjection:
    from shopman.backstage.projections.feeds import _output_path

    display = (channel.config or {}).get("display") or {}
    fmt = display.get("format") or ""
    output = _output_path(channel.ref, fmt)
    if not fmt:
        items = [_active_item(channel, paused_label="Pausado: a TV não mostra o cardápio", now=now)]
        items += _collection_items(display)
        items += _display_devices(channel, now=now)
        preview = (ChannelHealthLink(label="Ver a tela da TV", target="django", path=output),)
    else:
        platform = "o Google" if fmt == "google_merchant" else "a Meta" if fmt == "meta_catalog" else "a plataforma"
        items = [_active_item(channel, paused_label=f"Pausado: {platform} recebe todos os produtos como fora de estoque", now=now)]
        items += _collection_items(display)
        if fmt == "google_merchant":
            items += _google_store_items(now=now)
        preview = (ChannelHealthLink(label="Ver o feed", target="django", path=output),) if output else ()
    return _health(channel.ref, items, preview)


# ── Google: a loja física ────────────────────────────────────────────────────

#: Onde o operador acerta o código da loja e a conta do Google.
_GOOGLE_ADMIN_PATH = "/admin/shop/shopintegrations/"
#: O motivo de uma recusa não vem pela API: mora no Merchant Center.
_MERCHANT_CENTER_URL = "https://merchants.google.com/mc/overview?a={account}"
#: Leitura mais velha que isto é worker parado, não revisão lenta do Google.
GOOGLE_REVIEW_STALE_AFTER = timedelta(hours=26)

#: Os dois recursos que o Google revisa, na ordem da tela.
_GOOGLE_FEATURES = (
    ("google_pickup", "pickup", "A retirada no mesmo dia"),
    ("google_in_stock", "in_stock", "A disponibilidade na loja"),
)


def _google_store_items(*, now: datetime) -> list[ChannelHealthItem]:
    """O código da loja e o estado, no Google, da retirada e da disponibilidade na loja."""
    from shopman.shop.adapters import catalog_projection_google as google
    from shopman.shop.services import google_store_review as review

    cfg = google._get_config()
    if not google._configured(cfg):
        return [ChannelHealthItem(
            key="google_account", state=TODO, label="O envio ao Google está parado: falta a conta do Merchant Center",
            hint="Sem ela, nenhum produto chega ao Google.",
            action_label="Abrir integrações", action_target="admin", action_path=_GOOGLE_ADMIN_PATH,
        )]
    merchant_center = _MERCHANT_CENTER_URL.format(account=cfg.get("account_id"))
    items: list[ChannelHealthItem] = []
    if google._store_code(cfg):
        items.append(ChannelHealthItem(
            key="google_store_code", state=OK, label="Código da loja do Perfil da Empresa preenchido",
        ))
    else:
        items.append(ChannelHealthItem(
            key="google_store_code", state=TODO,
            label="Falta o código da loja do Perfil da Empresa: o Google não mostra retirada nem estoque da loja",
            hint="Copie o código da loja no Perfil da Empresa no Google e preencha na conta do Merchant Center.",
            action_label="Abrir integrações", action_target="admin", action_path=_GOOGLE_ADMIN_PATH,
        ))

    reading = review.last_review()
    if reading is None:
        for key, _field, name in _GOOGLE_FEATURES:
            items.append(ChannelHealthItem(
                key=key, state=TODO, label=f"{name}: o estado no Google ainda não foi lido",
                hint="O sistema confere a cada hora. Se não aparecer até amanhã, " + _ASK_SUPPORT_LOWER,
            ))
        return items
    # "às 15h" hoje; "em 16/11 às 15h" em outro dia.
    when = _hhmm(reading.checked_at, now)
    when = f"às {when}" if timezone.localtime(reading.checked_at).date() == timezone.localtime(now).date() else f"em {when}"
    if not reading.ok:
        for key, _field, name in _GOOGLE_FEATURES:
            items.append(ChannelHealthItem(
                key=key, state=TODO, label=f"{name}: não deu para ler o estado no Google {when}",
                hint="O estado pode ser qualquer um até a próxima leitura. " + _ASK_SUPPORT,
                action_label="Abrir o Merchant Center", action_target="external", action_path=merchant_center,
            ))
        return items
    stale = now - reading.checked_at > GOOGLE_REVIEW_STALE_AFTER
    for key, field, name in _GOOGLE_FEATURES:
        items.append(_google_feature_item(
            key, name, getattr(reading, field), when=when, stale=stale, merchant_center=merchant_center,
        ))
    return items


def _google_feature_item(
    key: str, name: str, state: str, *, when: str, stale: bool, merchant_center: str,
) -> ChannelHealthItem:
    from shopman.shop.services import google_store_review as review

    if stale:
        return ChannelHealthItem(
            key=key, state=TODO, label=f"{name}: a última leitura no Google foi {when}",
            hint="O estado pode ter mudado desde então. " + _ASK_SUPPORT,
            action_label="Abrir o Merchant Center", action_target="external", action_path=merchant_center,
        )
    if state == review.ACTIVE:
        return ChannelHealthItem(key=key, state=OK, label=f"{name}: aprovada pelo Google (conferido {when})")
    if state == review.RUNNING:
        return ChannelHealthItem(
            key=key, state=TODO, label=f"{name}: em análise no Google",
            hint=f"Nada a fazer agora: o Google avisa quando terminar. Conferido {when}.",
        )
    labels = {
        review.FAILED: (f"{name}: negada pelo Google", "O motivo está no Merchant Center."),
        review.ACTION_REQUIRED: (f"{name}: o Google pede uma ação", "O que falta está no Merchant Center."),
    }
    label, hint = labels.get(
        state, (f"{name}: não foi pedida ao Google", "Peça no Merchant Center.")
    )
    return ChannelHealthItem(
        key=key, state=TODO, label=label, hint=f"{hint} Conferido {when}.",
        action_label="Abrir o Merchant Center", action_target="external", action_path=merchant_center,
    )


# ── Loja online ───────────────────────────────────────────────────────────────


def _storefront_health(channel, *, now: datetime) -> ChannelHealthProjection:
    from shopman.backstage.services.integration_readiness import (
        efi_pix_readiness,
        otp_delivery_readiness,
        stripe_card_readiness,
    )

    items: list[ChannelHealthItem] = []
    if not _is_on(channel, now):
        items.append(ChannelHealthItem(
            key="active", state=TODO, label="A loja online está desligada", hint="Ligue no botão Ativo do card.",
        ))
    for key, readiness, ok_label, todo_label in (
        ("login", otp_delivery_readiness(), "O cliente recebe o código para entrar", "O cliente não recebe o código para entrar"),
        ("pix", efi_pix_readiness(), "Pix pronto para cobrar", "O Pix não está pronto para cobrar"),
        ("card", stripe_card_readiness(), "Cartão pronto para cobrar", "O cartão não está pronto para cobrar"),
    ):
        if readiness.ready:
            items.append(ChannelHealthItem(key=key, state=OK, label=ok_label))
        elif readiness.disabled:
            # Desligado de propósito: não é pendência, e a loja não oferece.
            items.append(ChannelHealthItem(key=key, state=OK, label="Cartão online desligado: a loja não oferece"))
        else:
            items.append(ChannelHealthItem(
                key=key, state=TODO, label=todo_label,
                action_label="Ver integrações", action_target="admin", action_path="/admin/diagnostics/",
            ))
    base = str(getattr(settings, "SHOPMAN_STOREFRONT_BASE_URL", "") or "").strip().rstrip("/")
    preview = ()
    if base.startswith(("http://", "https://")):
        preview = (ChannelHealthLink(label="Ver a loja como o cliente", target="external", path=base),)
    return _health(channel.ref, items, preview)


# ── Board ─────────────────────────────────────────────────────────────────────


def build_channel_health(*, now: datetime | None = None) -> ChannelHealthBoardProjection:
    from shopman.shop.models import Channel

    now = now or timezone.now()
    storefront_ref = settings.SHOPMAN_STOREFRONT_CHANNEL_REF
    channels: list[ChannelHealthProjection] = []
    for channel in Channel.objects.order_by("name", "ref"):
        if channel.commerce_policy == Channel.CommercePolicy.DISPLAY:
            channels.append(_display_health(channel, now=now))
        elif channel.ref == "ifood":
            channels.append(_health(channel.ref, _ifood_items(channel, now=now)))
        elif channel.ref == storefront_ref:
            channels.append(_storefront_health(channel, now=now))
    return ChannelHealthBoardProjection(channels=tuple(channels))


__all__ = [
    "ChannelHealthBoardProjection",
    "ChannelHealthItem",
    "ChannelHealthLink",
    "ChannelHealthProjection",
    "build_channel_health",
]
