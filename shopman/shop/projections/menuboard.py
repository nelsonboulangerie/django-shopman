"""
Menuboard projection — o quadro de cardápio numa TV da loja.

Um canal de exibição (``Channel`` com ``commerce_policy="display"`` e formato vazio)
compõe N coleções; no menuboard cada coleção é uma SEÇÃO (Pães, Doces, Bebidas…).
Pausar o produto globalmente apaga o item no quadro; pausar em ``display.paused_skus``
apaga só neste quadro. Ocultar (o produto, ou em ``display.hidden_skus`` só aqui) tira
o item da tela.

**O preço vem do canal apontado por ``display.prices_from``, não de
``Product.base_price_q``.** A TV do balcão aponta para o PDV porque está na loja e
tem de concordar com o caixa. Antes ela mostrava o preço de tabela, que não é o preço
de nenhum canal em particular — invisível enquanto todos cobram igual, e mentira no
dia em que o PDV tiver preço próprio. Ver ``services/display_prices.py``.

Superfície INTERNA, não pública: preço alcançável publicamente é preço a honrar (ver
``menuboard_access.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace


@dataclass(frozen=True)
class MenuboardItem:
    sku: str
    name: str
    price_q: int  # centavos — a superfície formata (appearance na apresentação)
    available: bool
    description: str
    # A polaroid do item: ``Product.image_url``, só para os SKUs que a casa
    # escolheu em ``display.board.photos``. Vazio = o item não ganha foto.
    image_url: str = ""


@dataclass(frozen=True)
class MenuboardGroup:
    title: str
    items: tuple[MenuboardItem, ...] = field(default_factory=tuple)
    # ``display.board.sections`` (item com ``ref`` da coleção): a linha em versal sob o
    # título (ex.: "Chaud", "Hot", "ホット") e o ícone dos itens ("hot", "cold").
    ref: str = ""
    subtitle: tuple[str, ...] = field(default_factory=tuple)
    icon: str = ""

    @property
    def available_items(self) -> tuple[MenuboardItem, ...]:
        """O que a pintura do servidor mostra: indisponível some da TV."""
        return tuple(it for it in self.items if it.available)


@dataclass(frozen=True)
class MenuboardArt:
    """Os textos e escolhas visuais da casa (``display.board``), já saneados."""

    lead: tuple[str, ...] = field(default_factory=tuple)
    seal: str = ""
    seal_icon: str = ""
    footer: str = ""
    texture: str = ""


@dataclass(frozen=True)
class MenuboardPage:
    """Uma TELA da rotação: seções inteiras agrupadas até o teto de itens."""

    groups: tuple[MenuboardGroup, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class MenuboardProjection:
    ref: str
    title: str
    subtitle: str
    groups: tuple[MenuboardGroup, ...] = field(default_factory=tuple)
    available_count: int = 0
    is_display: bool = True
    # Rotação de páginas: `pages` sempre tem ao menos 1 página (a página única =
    # todos os groups). `groups` segue completo — é a pintura do servidor, que
    # falha aberta mostrando o cardápio inteiro quando o JS não roda.
    pages: tuple[MenuboardPage, ...] = field(default_factory=tuple)
    rotate_seconds: int = 0
    # Canal desligado no Gestor (toggle "Ativo" da aba Canais): a TV continua
    # servida, mas sem produto nenhum — tela preta com ``off_message``. Um 404
    # deixaria a última pintura parada na tela (o JS só troca o quadro quando a
    # leitura dá certo), e o cardápio velho seguiria à vista de quem entra.
    is_active: bool = True
    off_message: str = ""
    # Canal ativo + automático fora da janela: a TV segue ligada, mas descansa.
    is_sleeping: bool = False
    sleep_messages: tuple[str, ...] = field(default_factory=tuple)
    # Em descanso: quando a loja abre de novo ("amanhã às 7h"); vazio = sem grade.
    sleep_opens: str = ""
    art: MenuboardArt = field(default_factory=MenuboardArt)

    @property
    def has_available(self) -> bool:
        return any(g.available_items for g in self.groups)


#: A frase da tela preta. Fala com quem está na loja olhando a TV: o que fazer
#: agora, não por que a tela apagou.
OFF_MESSAGE = "Consulte o cardápio no balcão."


class MenuboardError(Exception):
    """Raised when a ref is not a menuboard channel."""


def resolve_menuboard(ref: str):
    """Valida que ``ref`` é um canal de exibição do tipo quadro, e o devolve.

    Formato VAZIO é o que identifica um menuboard: ele é uma rota nossa, não um
    dialeto de terceiro. Google e Meta declaram formato porque têm dialeto.
    """
    from shopman.shop.models import Channel

    channel = Channel.objects.filter(
        ref=ref, commerce_policy=Channel.CommercePolicy.DISPLAY
    ).first()
    if channel is None:
        raise MenuboardError(f"Menuboard '{ref}' não encontrado.")
    if ((channel.config or {}).get("display") or {}).get("format"):
        raise MenuboardError(f"Canal '{ref}' é um feed de plataforma, não um quadro.")
    return channel


def _display(channel) -> dict:
    return (channel.config or {}).get("display") or {}


#: Ícones que a tela sabe desenhar à esquerda do item.
SECTION_ICONS = frozenset({"hot", "cold"})
#: Selos que a tela sabe desenhar no canto do cabeçalho.
SEAL_ICONS = frozenset({"clock", "wheat"})
#: Acabamentos do traço: "paint" = tinta pintada à mão (leve); "" = liso.
TEXTURES = frozenset({"paint"})


def _board(display: dict) -> dict:
    board = display.get("board")
    return board if isinstance(board, dict) else {}


def _text(value, *, limit: int = 120) -> str:
    """Texto de config editável: só string, sem espaço sobrando, com teto."""
    if not isinstance(value, str):
        return ""
    return " ".join(value.split())[:limit]


def _choice(value, allowed: frozenset) -> str:
    """Valor de vocabulário fechado: só string conhecida; o resto (até lista ou objeto) vira vazio."""
    return value if isinstance(value, str) and value in allowed else ""


def _texts(values, *, limit: int) -> tuple[str, ...]:
    if isinstance(values, str):
        values = [values]
    if not isinstance(values, (list, tuple)):
        return ()
    return tuple(t for t in (_text(v) for v in values) if t)[:limit]


def _art(display: dict) -> MenuboardArt:
    """A arte da casa, saneada: chave torta vira ausência, nunca erro na TV."""
    board = _board(display)
    seal_icon = _choice(board.get("seal_icon"), SEAL_ICONS)
    texture = _choice(board.get("texture"), TEXTURES)
    return MenuboardArt(
        lead=_texts(board.get("lead"), limit=3),
        seal=_text(board.get("seal"), limit=40),
        seal_icon=seal_icon,
        footer=_text(board.get("footer"), limit=160),
        texture=texture,
    )


def _nonneg_int(value) -> int:
    """Config vem de JSONField editável: valor torto vira 0 (sem paginação)."""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(value, 0)


def _paginate(groups: tuple[MenuboardGroup, ...], items_per_page: int) -> tuple[MenuboardPage, ...]:
    """Quebra as seções em páginas de até ``items_per_page`` itens.

    Seções entram INTEIRAS, na ordem; a que não cabe abre página nova. Seção
    maior que o teto quebra em partes com o mesmo título + sufixo de
    continuação — a última parte pode dividir a página com as seções seguintes.
    ``items_per_page <= 0`` = página única com tudo (comportamento clássico).
    """
    if items_per_page <= 0 or not groups:
        return (MenuboardPage(groups=groups),)

    # Seções maiores que o teto viram partes de até `items_per_page` itens.
    parts: list[MenuboardGroup] = []
    for group in groups:
        if len(group.items) <= items_per_page:
            parts.append(group)
            continue
        for start in range(0, len(group.items), items_per_page):
            chunk = group.items[start : start + items_per_page]
            title = group.title if start == 0 else f"{group.title} (cont.)"
            parts.append(replace(group, title=title, items=chunk))

    pages: list[MenuboardPage] = []
    current: list[MenuboardGroup] = []
    count = 0
    for part in parts:
        if current and count + len(part.items) > items_per_page:
            pages.append(MenuboardPage(groups=tuple(current)))
            current, count = [], 0
        current.append(part)
        count += len(part.items)
    if current:
        pages.append(MenuboardPage(groups=tuple(current)))
    return tuple(pages)


def build_menuboard(ref: str, *, now=None) -> MenuboardProjection:
    """Monta o quadro: uma seção por coleção do canal, na ordem das coleções."""
    from shopman.offerman.models import Collection

    from shopman.shop.services.channel_switch import effective_active
    from shopman.shop.services.display_prices import resolve_prices

    channel = resolve_menuboard(ref)
    if not effective_active(channel, now=now):
        return MenuboardProjection(
            ref=ref,
            title=_text(_board(_display(channel)).get("title")) or channel.name,
            subtitle="",
            pages=(MenuboardPage(),),
            is_active=False,
            off_message=OFF_MESSAGE,
        )
    from shopman.shop.services.menuboard_schedule import resolve_menuboard_automatic_state

    automatic = resolve_menuboard_automatic_state(channel, now=now)
    if automatic.is_sleeping:
        return MenuboardProjection(
            ref=ref,
            title=_text(_board(_display(channel)).get("title")) or channel.name,
            subtitle="",
            pages=(MenuboardPage(),),
            is_sleeping=True,
            sleep_messages=automatic.idle_messages,
            sleep_opens=automatic.opens_line,
            art=_art(_display(channel)),
        )
    display = _display(channel)
    board_cfg = _board(display)
    photo_skus = set(_texts(board_cfg.get("photos"), limit=60))
    # Lista de ``{ref, subtitle, icon}``, não mapa por ref: ref de coleção tem
    # hífen e o descritor de instância só aceita chave-identificador.
    sections_cfg = {
        s["ref"]: s
        for s in (board_cfg.get("sections") if isinstance(board_cfg.get("sections"), list) else [])
        if isinstance(s, dict) and isinstance(s.get("ref"), str)
    }
    collection_refs = list(display.get("collections") or [])
    paused = set(display.get("paused_skus") or [])
    hidden = set(display.get("hidden_skus") or [])

    # Coleções na ordem do canal; ordenação de exibição = sort_order da coleção.
    colls = {c.ref: c for c in Collection.objects.filter(ref__in=collection_refs)}

    # Uma passada para juntar os produtos, outra para os preços: o quadro tem
    # dezenas de itens e recarrega a cada evento de estoque.
    by_collection: dict[str, list] = {}
    everything = []
    for coll_ref in collection_refs:
        coll = colls.get(coll_ref)
        if coll is None:
            continue
        products = list(coll.product_queryset().order_by("name"))
        by_collection[coll_ref] = products
        everything.extend(products)

    prices = resolve_prices(channel, everything)

    groups: list[MenuboardGroup] = []
    available_count = 0
    for coll_ref in collection_refs:
        coll = colls.get(coll_ref)
        if coll is None:
            continue
        items: list[MenuboardItem] = []
        for product in by_collection.get(coll_ref, []):
            if not product.is_published or product.sku in hidden:
                continue
            available = product.is_sellable and product.sku not in paused
            if available:
                available_count += 1
            items.append(
                MenuboardItem(
                    sku=product.sku,
                    name=product.name,
                    price_q=prices.get(product.sku, product.base_price_q),
                    available=available,
                    description=product.short_description or "",
                    image_url=(product.image_url or "") if product.sku in photo_skus else "",
                )
            )
        if items:
            section = sections_cfg.get(coll_ref, {})
            icon = _choice(section.get("icon"), SECTION_ICONS)
            groups.append(
                MenuboardGroup(
                    title=coll.name,
                    items=tuple(items),
                    ref=coll_ref,
                    subtitle=_texts(section.get("subtitle"), limit=3),
                    icon=icon,
                )
            )

    rotate_seconds = _nonneg_int(display.get("rotate_seconds"))
    items_per_page = _nonneg_int(display.get("items_per_page"))
    # Config incoerente (um sem o outro, editada por fora) falha ABERTA: página
    # única com o cardápio inteiro — nunca uma primeira tela parada escondendo
    # o resto.
    if rotate_seconds == 0 or items_per_page == 0:
        rotate_seconds, items_per_page = 0, 0

    return MenuboardProjection(
        ref=ref,
        title=_text(board_cfg.get("title")) or channel.name,
        subtitle="",
        art=_art(display),
        groups=tuple(groups),
        available_count=available_count,
        pages=_paginate(tuple(groups), items_per_page),
        rotate_seconds=rotate_seconds,
    )
