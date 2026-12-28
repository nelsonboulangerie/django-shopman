"""
KDS (Kitchen Display System) dispatch service.

Bridge: KDS is reactive to the order lifecycle (unidirecional Order→KDS):
- dispatch()         — cria tickets quando o pedido é aceito (o trabalho físico é liberado); no
                       canal ``prep_start="operator"`` eles esperam "Iniciar preparo" no posto
- start_ticket()     — "Iniciar preparo" da Cozinha: a verdade; põe o pedido em PREPARING
- start_order_tickets() — o mesmo ato pelo atalho do Gestor, em todos os tickets do pedido
- cancel_tickets()   — cancela tickets abertos quando Order é CANCELLED
- on_all_tickets_done() — transiciona Order para READY; balcão encerra no próprio KDS

Invariantes garantidos:
- dispatch() é idempotente: não cria duplicatas se já há tickets para o pedido
- cancel_tickets() é idempotente: retorna 0 sem erro se não há tickets abertos
- Tickets órfãos (Order cancelado mas tickets ainda abertos) não podem ocorrer se
  lifecycle on_cancelled chamar cancel_tickets() corretamente

Core: KDSInstance, KDSTicket (models), Recipe (craftsman), CollectionItem (offerman)
"""

from __future__ import annotations

import logging
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop import product_options
from shopman.shop.services import payment_gate
from shopman.shop.services.order_helpers import (
    get_commitment_date,
    is_saved_offline_sale,
    is_test_order,
    json_quantity,
)

logger = logging.getLogger(__name__)

OPEN_TICKET_STATUSES = {"pending", "in_progress"}

class TicketCompletionBlocked(Exception):
    """Bump recusado: o lifecycle ainda não libera trabalho físico no pedido.

    Carrega a razão real (pedido não confirmado, pagamento não capturado…) para
    a superfície mostrar a mensagem certa — nunca o genérico "ticket não está
    aberto", que descreveria outro problema.
    """


class FutureWorkBlocked(ValueError):
    """Mutação recusada: a encomenda futura está disponível só para consulta."""


class TicketRecallBlocked(ValueError):
    """Desfazer o Pronto recusado: o pedido já saiu da cozinha."""


# Enquanto o pedido está num destes, a cozinha ainda responde por ele e o
# "desfazer o Pronto" tem o que desfazer. Depois (despachado, entregue,
# concluído, cancelado, devolvido) reabrir o ticket poria trabalho morto de volta
# na grade — e, num pedido pronto que já tinha saído, nada o traria de volta.
RECALLABLE_ORDER_STATUSES = frozenset({
    Order.Status.NEW,
    Order.Status.ACCEPTED,
    Order.Status.PREPARING,
    Order.Status.READY,
})


def kitchen_face(data) -> tuple:
    """O que o card da cozinha mostra da VENDA, fora dos itens (``Order.data``/``Session.data``).

    Os itens moram no ticket e avisam a tela sozinhos; isto aqui mora na origem, e quem
    grava compara o antes com o depois para saber se a estação precisa reler
    (``_sse_emitters.emit_kds_source_changed``).
    """
    data = data or {}
    pos = data.get("pos") or {}
    return (
        data.get("tab_display") or "",
        data.get("tab_ref") or "",
        data.get("order_notes") or "",
        data.get("kitchen_note") or "",
        (data.get("customer") or {}).get("name") or "",
        data.get("fulfillment_type") or data.get("delivery_method") or "",
        data.get("delivery_date") or "",
        data.get("delivery_time_slot") or "",
        # "Consumir aqui" / "Para levar" só existe na venda de balcão, que é o modo de
        # quem ainda não escolheu nenhum.
        (pos.get("counter_service") or "") if (pos.get("sales_mode") or "counter") == "counter" else "",
    )


def recall_block_reason(source) -> str:
    """Por que o ticket desta origem não pode voltar à cozinha; "" quando pode.

    ``source`` é o ``Order`` (ou a ``Session`` da comanda aberta, que ainda não
    virou pedido e por isso sempre pode). A lista de concluídos recentes do KDS
    lê a mesma régua que o servidor aplica, para não oferecer o que vai recusar.
    """
    if not isinstance(source, Order) or source.status in RECALLABLE_ORDER_STATUSES:
        return ""
    return f"O pedido já está {source.get_status_display()}: o Pronto não pode mais ser desfeito."


def dispatch(order) -> list:
    """
    Route an order's not-yet-fired lines to KDS, creating KDSTickets.

    Reconciliation at commit: a comanda may have fired courses progressively
    before commit, so dispatch fires only the remaining (unfired) lines. Delta
    is computed per ``line_id`` against the live ticket ledger, so a fresh order
    fires everything and an already-fired one fires nothing (idempotent).

    Returns list of created KDSTicket instances.

    SYNC — tickets must be ready for the KDS display.
    """
    # Pedido de teste de marketplace (homologação) não vira trabalho na
    # cozinha: o ticket nasceria no MESMO painel da produção, com som e meta de
    # tempo, e em horário de movimento ninguém lê o nome do item antes de
    # fornar. A homologação é demonstrada no Gestor, onde o pedido continua
    # visível e operável.
    if is_test_order(order):
        logger.info("kds.dispatch: pedido de teste order=%s — ticket suprimido", order.ref)
        return []

    # Venda cobrada SEM CONEXÃO: a mercadoria e o preparo já saíram na hora da
    # cobrança. Subir a venda depois não é trabalho novo na Cozinha; um ticket
    # aqui só poria som e meta de 5 minutos num café que o cliente já bebeu.
    if is_saved_offline_sale(order):
        logger.info("kds.dispatch: venda guardada order=%s — ticket suprimido", order.ref)
        return []

    lines = _order_to_lines(order)
    if not lines:
        return []
    tickets = fire_lines(
        session_key=order.session_key,
        lines=lines,
        prep_only=_customer_holds_the_goods(order),
    )
    if tickets:
        logger.info("kds.dispatch: %d tickets for order %s", len(tickets), order.ref)
    return tickets


def _customer_holds_the_goods(order) -> bool:
    """Venda de balcão presencial: item de prateleira já saiu pela porta.

    Nessa venda só o feito na hora vai à cozinha (o café, o lanche a montar); o
    pão pronto não vira ticket de picking — a estação "Separação" é para pedido
    remoto/agendado que alguém precisa separar, não para a sacola que o cliente
    já está segurando. Sem isto, toda venda de pão criava ticket com som e meta
    de 5 minutos para uma mercadoria já entregue.

    A resposta é a MESMA que o lifecycle usa para fechar a venda no ato
    (``order_helpers.customer_holds_the_goods``): o pedido de link, por exemplo,
    é remoto — alguém precisa separá-lo quando o cliente pagar.
    """
    from shopman.shop.services.order_helpers import customer_holds_the_goods

    return customer_holds_the_goods(order)


def fire_lines(
    *, session_key: str, lines: list[dict], prep_only: bool = False, sent_by: str = "", on_top: bool = False,
) -> list:
    """
    Route the not-yet-fired delta of ``lines`` to KDS instances.

    Source-agnostic: ``lines`` may come from a committed Order (commit
    reconciliation) or an open Session (progressive comanda fire). Each line is
    a dict ``{line_id, sku, name, qty, notes, meta}``.

    For each routable item:
    - ficha vigente "Na hora" (``Recipe.production_mode``) → type "prep";
      em lote ou revenda → "picking"
    - match to KDSInstance of the SAME type by collection, preferring a
      collection-specific station over a generic catch-all

    ``prep_only=True`` (venda de balcão presencial): só o feito na hora vai à
    cozinha; o resto (pão de lote, revenda) é pulado em silêncio, sem ticket de
    separação nem alerta. A mercadoria já está com o cliente.

    Idempotent per ``line_id``: a line already on a live (non-cancelled) ticket
    is skipped; a cancelled line may re-fire (reprint). Returns created tickets.

    ``on_top=True``: ``lines`` é o que o pedido ganhou A MAIS numa linha que a Cozinha já
    fez (``reconcile_to_lines``), e vai mesmo com a linha já enviada.

    ``sent_by`` (o login de quem mandou, no envio do PDV) é gravado uma vez em cada
    item do ticket (``items[].sent_by``): o aviso de pedido novo não vai a quem enviou.
    Envio sem operador (lifecycle do pedido) não grava nada.

    ``session_key`` is the durable key linking a ticket to its source (open
    Session pre-commit, committed Order after). It is load-bearing and always
    non-empty for a real source — an empty key is invalid data (it would key the
    ticket to nothing and collide with every other empty-key ticket), so we
    refuse to fire rather than create an unresolvable orphan ticket.
    """
    from django.db import transaction

    from shopman.shop.adapters import get_adapter
    from shopman.shop.adapters import kds as kds_adapter

    if not session_key:
        logger.error("kds.fire_lines: empty session_key — refusing to fire %d lines", len(lines))
        return []

    # Serializa fires concorrentes da mesma comanda (double-tap, dois devices,
    # on_accepted × on_paid): o dedupe por line_id é check-then-create — sem
    # o lock na fonte, dois fires leem o ledger vazio e a cozinha produz 2×.
    # Pedidos externos têm chave própria e nenhum checkout Session: nesse
    # caso o próprio Order é a fonte estável que serializa a criação.
    with transaction.atomic():
        from shopman.orderman.models import Session

        source = Session.objects.select_for_update().filter(session_key=session_key).first()
        if source is None:
            source = Order.objects.select_for_update().filter(session_key=session_key).first()
        if source is None:
            raise ValueError("Pedido ou comanda de origem não encontrado para enviar à cozinha.")

        return _fire_lines_locked(
            session_key=session_key,
            lines=lines,
            get_adapter=get_adapter,
            kds_adapter=kds_adapter,
            prep_only=prep_only,
            sent_by=sent_by,
            on_top=on_top,
        )


def _unrouted_names(session_key: str) -> tuple[str, str]:
    """``(order_ref, onde)`` do trabalho que a cozinha não vai ver, para o aviso.

    O pedido pelo código que o balcão conhece (a origem travada pode ser a Session
    já fechada do checkout, então o pedido se procura pela chave); sem pedido, a
    comanda pelo nome que o balcão deu a ela (``tab_display``, "Mesa 5"), como no
    resto das telas.
    """
    from shopman.orderman.models import Session

    from shopman.shop.services.pos import display_tab_ref

    order_ref = (
        Order.objects.filter(session_key=session_key).order_by("-id").values_list("ref", flat=True).first() or ""
    )
    if order_ref:
        return order_ref, f"do pedido {order_ref}"
    session = Session.objects.filter(session_key=session_key).order_by("-id").only("handle_ref", "data").first()
    data = (session.data or {}) if session is not None else {}
    name = str(data.get("tab_display") or "").strip() or display_tab_ref(
        str(data.get("tab_ref") or (session.handle_ref if session is not None else "") or session_key)
    )
    return "", f"da comanda {name}"


def _fire_lines_locked(
    *, session_key: str, lines: list[dict], get_adapter, kds_adapter, prep_only: bool = False, sent_by: str = "",
    on_top: bool = False,
) -> list:
    already_fired = set() if on_top else kds_adapter.fired_line_ids_for_session(session_key)
    pending = [
        ln for ln in lines
        if ln.get("line_id") and ln["line_id"] not in already_fired
    ]
    if not pending:
        return []

    # Estações ativas (a Saída fica de fora). Com estações cadastradas e todas
    # desligadas, o roteamento segue mesmo assim: cada item cai no "não casou com
    # estação" logo abaixo e o operador recebe o aviso. Voltar vazio aqui sumia
    # com o pedido da cozinha em silêncio. Loja sem nenhuma estação não usa a
    # Cozinha: nada a rotear, nada a avisar.
    instances = kds_adapter.get_active_prep_instances()
    if not instances and not kds_adapter.has_prep_instances():
        return []

    catalog = get_adapter("catalog")
    routable_items = _build_routable_items(pending)
    skus = list({item["sku"] for item in routable_items})

    # Bulk-query primary collections: sku → collection_id
    sku_to_collection = catalog.bulk_sku_to_collection_id(skus)

    # O modo de produção da ficha decide preparo × separação (ADR-040).
    prep_skus = _made_to_order_skus(get_adapter("production"), skus)

    # Build instance lookup: (type, collection_id) → [instance, ...]
    type_col_map = defaultdict(list)
    catchall_map = defaultdict(list)

    for inst in instances:
        col_ids = {collection.pk for collection in inst.collections.all()}  # usa o prefetch
        if not col_ids:
            catchall_map[inst.type].append(inst)
        else:
            for col_id in col_ids:
                type_col_map[(inst.type, col_id)].append(inst)

    # Route each item. Bundles are expanded by _build_routable_items(), so
    # each component can land in the correct KDS station independently. The
    # component carries its parent line's line_id so dedup stays per-line.
    instance_items = defaultdict(list)
    unrouted = None  # (order_ref, onde), lido só se algum item ficar sem estação

    for item in routable_items:
        sku = item["sku"]
        item_type = "prep" if sku in prep_skus else "picking"
        if prep_only and item_type != "prep":
            continue
        col_id = sku_to_collection.get(sku)

        matched = _match_instances(
            item_type=item_type,
            collection_id=col_id,
            type_col_map=type_col_map,
            catchall_map=catchall_map,
        )

        if not matched:
            # Item que a cozinha NUNCA verá: com estações mal configuradas o
            # pedido pode ir a READY sem este item ser preparado — alertar.
            logger.warning(
                "kds.fire_lines: no KDS instance for sku=%s type=%s col=%s parent=%s - skipped",
                sku, item_type, col_id, item.get("parent_sku") or "-",
            )
            from shopman.shop.services.observability import create_operator_alert

            # O pedido pelo nome que o balcão conhece, e ligado ao aviso: quem lê
            # sabe qual pedido preparar à mão até a estação voltar.
            if unrouted is None:
                unrouted = _unrouted_names(session_key)
            order_ref, where = unrouted
            create_operator_alert(
                type="kds_unrouted_item",
                severity="warning",
                message=(
                    f"Item {item['qty']}× {item['name'] or sku} {where} "
                    "NÃO foi roteado para nenhuma estação KDS: a cozinha não vai vê-lo. "
                    "Confira as estações ativas e suas coleções."
                ),
                order_ref=order_ref,
                dedupe_key=f"kds_unrouted:{session_key}:{sku}",
            )
            continue

        item_dict = {
            "sku": sku,
            "name": item["name"],
            "qty": item["qty"],
            "notes": item["notes"],
            "line_id": item["line_id"],
        }
        if sent_by:
            item_dict["sent_by"] = sent_by

        for inst in matched:
            instance_items[inst.pk].append(item_dict)

    # Create KDSTickets
    tickets = []
    inst_by_pk = {inst.pk: inst for inst in instances}

    for inst_pk, items in instance_items.items():
        ticket = kds_adapter.create_ticket(session_key, inst_by_pk[inst_pk], items)
        tickets.append(ticket)

    return tickets


def kitchen_routes_for_skus(skus: list[str]) -> dict[str, dict]:
    """Para onde cada SKU iria na cozinha se fosse enviado agora.

    ``{sku: {"station": nome, "auto_fire": bool}}``. ``auto_fire`` é o envio
    automático da estação (``KDSInstance.config["auto_fire"]``, opcional por
    estação e desligado por padrão; PDV › Ajustes › Envio à cozinha).

    Leitura pura, sem ticket: a MESMA precedência do ``fire_lines`` (o modo
    de produção decide prep × picking, a coleção decide a estação do mesmo tipo,
    catch-all por último) e a
    mesma expansão de combo (o combo vai à cozinha se algum componente vai). O
    PDV usa para dizer "vai à cozinha" na linha nova antes do envio. SKU sem
    estação fica de fora (é mercadoria que o cliente já leva).
    """
    from shopman.offerman.models import ProductComponent

    from shopman.shop.adapters import get_adapter
    from shopman.shop.adapters import kds as kds_adapter

    skus = [str(sku) for sku in dict.fromkeys(skus or []) if sku]
    if not skus:
        return {}
    instances = kds_adapter.get_active_prep_instances()
    if not instances:
        return {}

    components: dict[str, list[str]] = defaultdict(list)
    for pc in ProductComponent.objects.filter(parent__sku__in=skus).select_related("component", "parent"):
        components[pc.parent.sku].append(pc.component.sku)
    concrete = sorted({c for sku in skus for c in (components.get(sku) or [sku])})

    catalog = get_adapter("catalog")
    sku_to_collection = catalog.bulk_sku_to_collection_id(concrete)
    prep_skus = _made_to_order_skus(get_adapter("production"), concrete)

    type_col_map = defaultdict(list)
    catchall_map = defaultdict(list)
    for inst in instances:
        col_ids = {collection.pk for collection in inst.collections.all()}  # usa o prefetch
        if not col_ids:
            catchall_map[inst.type].append(inst)
        else:
            for col_id in col_ids:
                type_col_map[(inst.type, col_id)].append(inst)

    def station(concrete_sku: str):
        item_type = "prep" if concrete_sku in prep_skus else "picking"
        matched = _match_instances(
            item_type=item_type,
            collection_id=sku_to_collection.get(concrete_sku),
            type_col_map=type_col_map,
            catchall_map=catchall_map,
        )
        return matched[0] if matched else None

    out: dict[str, dict] = {}
    for sku in skus:
        found = [inst for inst in (station(c) for c in (components.get(sku) or [sku])) if inst is not None]
        if found:
            out[sku] = {
                "station": str(found[0].name),
                # Combo: vai sozinho só se TODAS as estações dele forem automáticas.
                "auto_fire": all(bool((inst.config or {}).get("auto_fire")) for inst in found),
                # Feito na hora (estação de preparo)? Na venda de balcão em que o
                # cliente leva a mercadoria, SÓ isto vai à cozinha ao finalizar
                # (``dispatch`` com ``prep_only``); o de separação já está na mão
                # dele. O PDV lê para não prometer cozinha ao pão de vitrine (beta
                # 05/11, PDV-09).
                "prep": any(inst.type == "prep" for inst in found),
            }
    return out


def fired_line_ids(session_key: str) -> set:
    """Line ids already on a live (non-cancelled) ticket for this session_key."""
    from shopman.shop.adapters import kds as kds_adapter

    return kds_adapter.fired_line_ids_for_session(session_key)


def unfire_lines(*, session_key: str, line_ids: list[str], fractions: dict | None = None) -> dict:
    """Cancel the kitchen fire for specific lines, freeing them to re-fire.

    ``fractions``: cancelar só parte de uma linha (a conta diminuiu); ver
    ``adapters.kds.unfire_session_lines``.
    """
    from django.db import transaction

    from shopman.shop.adapters import kds as kds_adapter

    with transaction.atomic():
        _lock_source_for_session(session_key)
        return kds_adapter.unfire_session_lines(session_key, line_ids, fractions)


def _order_to_lines(order) -> list[dict]:
    """Normalize an Order's items to source-agnostic fire lines.

    Pedido + ajustes: quando o cliente alterou o pedido depois de ele existir
    (``ORDER_PATCHED`` do iFood), a cozinha tem de ver a lista que vale AGORA —
    e ela vem da leitura composta, nunca das linhas originais.
    """
    from shopman.shop.services import order_composition

    lines = []
    for item in order_composition.effective_items(order):
        meta = item.meta or {}
        lines.append({
            "line_id": item.line_id,
            "sku": item.sku,
            "name": item.name or item.sku,
            "qty": json_quantity(item.qty),
            "notes": meta.get("notes", ""),
            "meta": meta,
        })
    return lines


def order_lines(order) -> list[dict]:
    """As linhas de cozinha do pedido como ele está AGORA (leitura composta).

    Existe para quem precisa fotografar as linhas ANTES de gravar um ajuste,
    para depois comparar — ``reconcile_to_lines`` só sabe o que mudou porque
    alguém guardou o antes.
    """
    return _order_to_lines(order)


def _made_to_order_skus(production, skus) -> set[str]:
    """Os SKUs feitos na hora: vão à estação de preparo; o resto é separação.

    A leitura é o modo de produção da ficha vigente (``Recipe.production_mode``),
    a mesma que a baixa de insumo na venda usa. Em lote e revenda não são
    preparo: o pão já está pronto, a água já está na geladeira.
    """
    return production.get_made_to_order_skus(list(skus)) if production else set()


def _match_instances(
    *,
    item_type: str,
    collection_id: int | None,
    type_col_map: dict,
    catchall_map: dict,
) -> list:
    """As estações de UM item: do mesmo tipo do item, sempre.

    O modo de produção diz o tipo (feito na hora = preparo; em lote e revenda =
    separação); a coleção diz QUAL estação daquele tipo (Cafés × Lanches). A
    estação da coleção vence a genérica (sem coleção) do mesmo tipo. Um item
    nunca cai em estação de outro tipo: o feito na hora sem estação de preparo
    fica sem rota e vira alerta de configuração, em vez de virar separação.
    """
    if collection_id:
        exact = type_col_map.get((item_type, collection_id), [])
        if exact:
            return exact
    return catchall_map.get(item_type, [])


def _build_routable_items(lines: list[dict]) -> list[dict]:
    """Expand normalized fire lines to concrete SKUs for KDS routing.

    ``lines``: ``[{line_id, sku, name, qty, notes, meta}]`` — source-agnostic
    (Order or open Session). Bundles expand to their components; each component
    inherits the parent line's ``line_id`` so the fire-ledger stays per-line.
    """
    from shopman.offerman.models import ProductComponent

    skus = [ln["sku"] for ln in lines]
    bundle_components = defaultdict(list)
    for pc in (
        ProductComponent.objects
        .filter(parent__sku__in=skus)
        .select_related("component")
    ):
        bundle_components[pc.parent.sku].append((
            pc.component.sku,
            pc.component.name,
            pc.qty,
        ))

    routable_items = []
    for ln in lines:
        meta = ln.get("meta") or {}
        if meta.get("non_production") or meta.get("type") == "delivery_fee":
            continue
        # Escolhas no produto: o card mostra o produto pelo nome e o que foi
        # escolhido na observação ("+ Ovo frito", depois a nota do cliente). O
        # resumo é derivado de ``meta["options"]`` aqui, nunca gravado em
        # ``meta["notes"]``; opção sem ``ref`` (iFood) já vem na nota dele.
        notes = product_options.kitchen_note({**meta, "notes": ln.get("notes") or meta.get("notes", "")})
        line_id = ln.get("line_id", "")
        qty = Decimal(str(ln["qty"]))
        name = product_options.base_name(ln.get("name") or ln["sku"], product_options.line_options(meta))
        components = bundle_components.get(ln["sku"], [])
        if components:
            for comp_sku, comp_name, comp_qty in components:
                routable_items.append({
                    "sku": comp_sku,
                    "name": _component_line_name(comp_name, name, single=len(components) == 1),
                    "qty": json_quantity(qty * comp_qty),
                    "notes": _join_notes(_package_note(qty, comp_qty, single=len(components) == 1), notes),
                    "parent_sku": ln["sku"],
                    "line_id": line_id,
                })
            continue

        routable_items.append({
            "sku": ln["sku"],
            "name": name,
            "qty": json_quantity(qty),
            "notes": notes,
            "parent_sku": None,
            "line_id": line_id,
        })
    return routable_items


def _component_line_name(comp_name: str, package_name: str, *, single: bool) -> str:
    """O nome que a cozinha lê para um componente de pacote ou combo.

    Pacote de um componente só (``Brioche Burger Bun (pc. 2un.)`` = 2× Brioche
    Burger Bun): o nome do componente basta, e o pacote vai para a nota. Com
    ``Componente (Pacote)`` o card dizia ``2× Brioche Burger Bun (Brioche Burger
    Bun (pc. 2un.))``, e o cozinheiro podia ler "2 pacotes de 2" e fazer 4 (beta
    05/11, KDS-03). Combo de vários componentes: ``Componente · Combo``, sem
    parênteses aninhados.
    """
    comp_name = str(comp_name or "").strip()
    package_name = str(package_name or "").strip()
    if single or not package_name or package_name.startswith(comp_name):
        return comp_name or package_name
    return f"{comp_name} · {package_name}"


def _package_note(qty: Decimal, comp_qty, *, single: bool) -> str:
    """``1 pacote de 2``: quantos pacotes saíram e quantas unidades cada um leva.

    Só no pacote de um componente, onde o nome do pacote saiu da linha; o total já
    está na quantidade do item.
    """
    if not single:
        return ""
    packages = json_quantity(qty)
    per_package = json_quantity(Decimal(str(comp_qty)))
    # Fração (a granel, por kg) não é pacote: a quantidade do item já diz tudo.
    if not isinstance(packages, int) or not isinstance(per_package, int) or per_package <= 1:
        return ""
    word = "pacote" if packages == 1 else "pacotes"
    return f"{packages} {word} de {per_package}"


def _join_notes(*parts: str) -> str:
    return " · ".join(part for part in parts if part)


def cancel_tickets(order) -> int:
    """
    Cancel all open KDS tickets for this order.

    Called by lifecycle on_cancelled to prevent tickets from becoming orphans
    (kitchen producing items for an already-cancelled order).

    Idempotent: safe to call even if there are no open tickets.

    Returns count of cancelled tickets.

    SYNC — tickets must be cancelled immediately when order is cancelled.
    """
    from django.db import transaction

    from shopman.shop.adapters import kds as kds_adapter

    with transaction.atomic():
        _lock_source_for_session(order.session_key)
        count = kds_adapter.cancel_open_tickets(order)
    if count:
        logger.info("kds.cancel_tickets: cancelled %d tickets for order=%s", count, order.ref)
    return count


def reconcile_to_lines(order, *, previous_lines: list[dict]) -> dict:
    """A cozinha passa a ver o pedido que o cliente alterou.

    Chamada depois de o ajuste já estar gravado (``order.data["adjustment"]``),
    então ``_order_to_lines(order)`` já devolve a lista nova. O trabalho aqui é
    só a DIFERENÇA contra o que já foi disparado:

    - linha que já tem Pronto e só mudou de quantidade: o que foi feito fica. A mais,
      a Cozinha recebe só a diferença, num ticket novo; a menos, sai só a diferença;
    - outra linha que saiu, ou cuja quantidade ou observação mudou, é **desfirada**
      (``unfire_session_lines``). Isso não apaga o fato: o adapter recorta a
      linha do ticket vivo e cria um ticket ``cancelled`` só com ela, que é o
      comprovante que o board mostra e que alguém precisa confirmar em "Recebi o
      cancelamento". A
      cozinha não descobre por adivinhação que parou de fazer alguma coisa.
    - a lista nova é **firada** em seguida. ``fire_lines`` é idempotente por
      ``line_id``, então o que não mudou não vira ticket de novo, e a linha
      recém-desfirada volta com a quantidade certa (reimpressão = desfirar +
      firar, que é o contrato do adapter).
    - se saiu ticket novo de um pedido **Pronto**, ele volta ao preparo, como quando a
      estação reabre um ticket;
    - se o que saiu era a última coisa que faltava, o pedido fica **Pronto**
      (``_ready_after_reconcile``), como no toque da última estação.

    Pedido sem ticket nenhum não entra aqui: o ``dispatch`` que vier depois já
    lê a lista composta. Devolve ``{unfired, refired}``.
    """
    from shopman.shop.adapters import kds as kds_adapter

    if is_test_order(order):
        logger.info("kds.reconcile_to_lines: pedido de teste order=%s — cozinha intocada", order.ref)
        return {"unfired": 0, "refired": 0, "skipped": "test_order"}

    fired = kds_adapter.fired_line_ids_for_session(order.session_key)
    if not fired:
        return {"unfired": 0, "refired": 0}

    lines = _order_to_lines(order)
    current_by_id = {line["line_id"]: line for line in lines}
    done = kds_adapter.done_line_ids_for_session(order.session_key)
    stale: list[str] = []
    fewer: dict[str, Decimal] = {}
    more: list[dict] = []
    for before in previous_lines:
        line_id = before["line_id"]
        now = current_by_id.get(line_id)
        if line_id not in fired:
            continue
        if now is None or now["notes"] != before["notes"]:
            stale.append(line_id)
            continue
        had, wants = Decimal(str(before["qty"])), Decimal(str(now["qty"]))
        if wants == had:
            continue
        if line_id not in done:
            stale.append(line_id)
        elif wants < had:
            stale.append(line_id)
            fewer[line_id] = (had - wants) / had
        else:
            more.append({**now, "qty": json_quantity(wants - had)})
    if stale:
        unfire_lines(session_key=order.session_key, line_ids=stale, fractions=fewer)

    prep_only = _customer_holds_the_goods(order)
    tickets = fire_lines(session_key=order.session_key, lines=lines, prep_only=prep_only)
    if more:
        tickets += fire_lines(session_key=order.session_key, lines=more, prep_only=prep_only, on_top=True)
    if tickets:
        # Continuando Pronto, a sacola saía sem o item novo, e o ticket dele fechava como feito.
        _back_to_preparing(order, actor="system:kds_reconcile")
    if stale:
        # O que saiu podia ser a única coisa que faltava. Com o resto já no Pronto, nenhum
        # toque de estação chamaria a regra do último toque e o pedido ficava em preparo
        # para sempre. Depois do COMMIT, quando a edição inteira (valor, data) já vale.
        from django.db import transaction

        transaction.on_commit(lambda pk=order.pk: _ready_after_reconcile(pk), robust=True)
    logger.info(
        "kds.reconcile_to_lines: order=%s %d linha(s) desfirada(s), %d ticket(s) novo(s)",
        order.ref, len(stale), len(tickets),
    )
    return {"unfired": len(stale), "refired": len(tickets)}


def _ready_after_reconcile(order_pk: int) -> None:
    """A regra do último toque, chamada pela retirada do último item que faltava."""
    from django.db import transaction

    with transaction.atomic():
        order = Order.objects.select_for_update().get(pk=order_pk)
        try:
            _ensure_source_due(order)
        except FutureWorkBlocked:
            # Sem falha: a mesma edição levou o pedido para outro dia, e o dia dele resolve.
            logger.info("kds.ready_after_reconcile: order=%s é de outro dia", order.ref)
            return
        on_all_tickets_done(order, actor="system:kds_reconcile", via="item_removed")


def cancel_tickets_for_session(session_key: str) -> int:
    """Cancel open tickets for a POS tab, always locking its source first."""
    from django.db import transaction

    from shopman.shop.adapters import kds as kds_adapter

    with transaction.atomic():
        _lock_source_for_session(session_key)
        return kds_adapter.cancel_open_tickets_for_session(session_key)


def close_open_tickets(order, *, actor: str) -> int:
    """O pedido saiu da cozinha por fora do KDS: os tickets abertos fecham junto.

    O "Marcar pronto" do Gestor (``operator_orders.advance_order``) leva o
    pedido a READY sem passar pelos cards. Os tickets que ficavam abertos
    penduravam o pedido na grade das estações — e, na Saída, como "em
    preparo" — muito depois de a sacola ter saído. Quem avançou o pedido
    afirmou que a cozinha terminou; os tickets abertos são concluídos com esse
    ator e ``via = order_advanced``, para a trilha dizer que a baixa não veio
    da estação.

    Chamado com o pedido já travado (``advance_order``); a ordem de lock é a
    de sempre, origem → ticket. Idempotente: sem ticket aberto, devolve 0.
    """
    from django.db import transaction

    from shopman.shop.adapters import kds as kds_adapter

    if not order.session_key:
        return 0
    with transaction.atomic():
        _lock_source_for_session(order.session_key)
        count = kds_adapter.complete_open_tickets_for_session(
            order.session_key,
            actor=actor,
            via="order_advanced",
        )
    if count:
        logger.info(
            "kds.close_open_tickets: %d ticket(s) concluído(s) com o pedido order=%s status=%s actor=%s",
            count, order.ref, order.status, actor,
        )
    return count


def kitchen_done_session_keys(session_keys) -> set[str]:
    """As vendas (comanda ou pedido, por ``session_key``) cuja cozinha terminou.

    A regra é uma só, e é a do pedido que vira READY: nenhum ticket aberto e ao
    menos um no Pronto. Cancelado não conta (reprint, unfire, item retirado nunca
    será concluído, e incluí-lo travaria o pronto para sempre); só cancelados é
    nada produzido. A comanda pré-pagamento não tem pedido para mudar de status,
    então quem pergunta por ela (o quadro do PDV, o painel de retirada) usa esta
    mesma conta.
    """
    from shopman.shop.adapters import kds as kds_adapter

    keys = [key for key in session_keys if key]
    if not keys:
        return set()
    done: set[str] = set()
    open_: set[str] = set()
    for session_key, status in kds_adapter.get_ticket_statuses(keys):
        if status == "done":
            done.add(session_key)
        elif status != "cancelled":
            open_.add(session_key)
    return done - open_


def _last_done_ticket_id(order) -> int | None:
    from shopman.shop.adapters import kds as kds_adapter

    done = kds_adapter.get_tickets(order).filter(status="done")
    return done.order_by("-completed_at", "-pk").values_list("pk", flat=True).first()


def on_all_tickets_done(order, *, actor: str = "kds.all_done", trigger_ticket_id: int | None = None, via: str = "station") -> bool:
    """
    Check if all KDS tickets are done and transition order to READY.

    Called when a ticket is marked as done. If all tickets for the order
    are now done, transitions the order to READY status. Uma venda imediata de
    balcão pertence ao PDV/KDS, não ao Gestor; nesse caso READY é só o degrau
    obrigatório da máquina de estados e o mesmo bump conclui a venda, desde que
    a régua canônica de pagamento libere a entrega.

    Returns True if transitioned, False otherwise.

    SYNC — checks and transitions immediately.

    Fora do balcão, o pronto é AUTOMÁTICO (``fulfillment.auto_ready``, ligado
    por padrão) e ganha a janela de desfazer: o registro
    ``order.data["auto_ready"]`` é gravado antes da transição, com o ticket que
    fechou o pedido, e o que sai da casa (aviso de pronto, iFood) espera a
    janela (``order_undo``). Com ``auto_ready`` desligado, o pedido fica em
    preparo e o Gestor marca pronto à mão.

    ``via`` é a porta do toque que fechou a última estação (``complete_ticket``), ou
    ``item_removed`` quando o que faltava saiu do pedido: vai para o registro, para a
    tela dizer de onde veio o pronto.
    """
    if order.session_key not in kitchen_done_session_keys([order.session_key]):
        return False

    if order.status == Order.Status.READY:
        return False
    from shopman.shop.services import order_undo
    from shopman.shop.services.pos_sales_mode import is_pos_counter_order

    counter = is_pos_counter_order(order)
    if not counter and not order_undo.auto_ready_enabled(order):
        return False
    if order.status == Order.Status.ACCEPTED:
        if not _ensure_order_preparing_for_work(order, actor=actor):
            return False
    if not order.can_transition_to(Order.Status.READY):
        return False

    if not counter:
        # Sem toque que feche o pedido (item retirado, comanda paga com tudo pronto), o
        # desfazer reabre o último Pronto: sem ticket nenhum, o pedido voltava ao preparo
        # sem card para tocar.
        record_ids = [trigger_ticket_id or _last_done_ticket_id(order)]
        order_undo.record_auto_ready(order, ticket_ids=record_ids, actor=actor, via=via)
    order.transition_status(Order.Status.READY, actor=actor)
    logger.info("kds.on_all_tickets_done: order %s → READY", order.ref)

    if (
        counter
        and order.can_transition_to(Order.Status.COMPLETED)
        and not payment_gate.payment_blocks_transition(
            order,
            current_status=Order.Status.READY,
            target_status=Order.Status.COMPLETED,
        )
    ):
        order.transition_status(Order.Status.COMPLETED, actor="system:counter_kds_handoff")
        logger.info("kds.on_all_tickets_done: order %s → COMPLETED (counter)", order.ref)
    return True


def _ticket_order(ticket, *, for_update: bool = False):
    """Resolve a ticket's ``session_key`` to its committed Order, if any.

    A ticket fired from an open comanda (pre-commit) has no Order yet — the
    same ``session_key`` only resolves to an Order after ``commit``. The
    done-loop (advance to PREPARING / READY) is a no-op until then: kitchen
    progress on an open comanda does not move an order that does not exist.
    """
    return _order_for_session_key(ticket.session_key, for_update=for_update)


def _order_for_session_key(session_key: str, *, for_update: bool = False):
    qs = Order.objects.filter(session_key=session_key).order_by("-id")
    if for_update:
        qs = qs.select_for_update()
    return qs.first()


def _ticket_source(ticket, *, for_update: bool = False):
    """Resolve Order ou a comanda aberta que originou um ticket legado."""
    if for_update:
        return _lock_source_for_session(ticket.session_key)

    order = _ticket_order(ticket, for_update=for_update)
    if order is not None:
        return order
    from shopman.orderman.models import Session

    return (
        Session.objects.filter(session_key=ticket.session_key, state="open")
        .order_by("-id")
        .first()
    )


def _lock_source_for_session(session_key: str):
    """Lock the authoritative source before any KDSTicket for the same work.

    The global writer order is ``Session/Order -> KDSTicket``.  A POS commit
    holds the Session while creating the Order, so after waiting for a Session
    lock we must check Order once more: the source may have changed ownership
    while this transaction was blocked.

    Chave vazia não tem origem (``fire_lines`` a recusa): travar por ela
    pegaria o pedido mais novo sem chave, de OUTRA venda, e cruzaria com quem o
    segura (deadlock de dois despachos com maquininha, #5716).
    """
    if not session_key:
        return None
    order = _order_for_session_key(session_key, for_update=True)
    if order is not None:
        return order

    from shopman.orderman.models import Session

    session = (
        Session.objects.select_for_update()
        .filter(session_key=session_key)
        .order_by("-id")
        .first()
    )
    if session is None:
        return None

    # We may have waited behind Session -> Order commit. Prefer and lock the
    # newly committed aggregate before proceeding to its kitchen tickets.
    return _order_for_session_key(session_key, for_update=True) or session


def _lock_source_then_ticket(ticket):
    session_key = ticket.session_key
    source = _lock_source_for_session(session_key)
    locked_ticket = _lock_ticket_after_source(ticket)
    if locked_ticket.session_key != session_key:
        raise RuntimeError("A origem do ticket mudou durante a operação.")
    return source, locked_ticket


def _ensure_source_due(source) -> None:
    commitment = get_commitment_date(source)
    today = timezone.localdate()
    if commitment is not None and commitment > today:
        raise FutureWorkBlocked(
            f"Esta encomenda é para {commitment.strftime('%d/%m/%Y')}. "
            "A prévia é somente para consulta; as ações serão liberadas no dia combinado."
        )


def ensure_ticket_due(ticket) -> None:
    """Read guard used by the facade before idempotent-replay shortcuts."""
    _ensure_source_due(_ticket_source(ticket))


def start_ticket(ticket, *, actor: str) -> bool:
    """Põe o ticket em preparo — o primeiro toque da cozinha no card.

    O preparo é estado do TICKET, não do item. A marcação por item mandava o
    índice da linha, e o índice não é identidade: cancelar um item de um pedido
    em preparo apara o JSON do ticket vivo (``unfire_session_lines``) e desloca
    os índices, de modo que um toque em voo riscava o item vizinho. Estado alvo,
    sem índice, não tem esse buraco.

    Idempotente por construção: escreve o estado desejado dentro do lock, então
    dois tablets tocando o mesmo card convergem para "em preparo". Retorna False
    só quando o ticket não está aberto (concluído ou cancelado).
    """
    from django.db import transaction

    with transaction.atomic():
        source, ticket = _lock_source_then_ticket(ticket)
        return _start_ticket_locked(ticket, source=source, actor=actor)


def _start_ticket_locked(ticket, *, source, actor: str) -> bool:
    _ensure_source_due(source)
    if ticket.status not in OPEN_TICKET_STATUSES:
        return False
    first_start = ticket.status == "pending"
    if first_start:
        ticket.status = "in_progress"
        fields = ["status"]
        if ticket.started_at is None:
            # O marco do preparo mora no ticket: vale para a comanda ainda não paga
            # (Session), que não tem ``Order.data`` onde gravar.
            ticket.started_at = timezone.now()
            ticket.started_by = str(actor or "")[:150]
            ticket.open_tickets_at_start = (
                ticket.__class__.objects.filter(status__in=OPEN_TICKET_STATUSES).exclude(pk=ticket.pk).count()
            )
            fields += ["started_at", "started_by", "open_tickets_at_start"]
        ticket.save(update_fields=fields)

    order = source if isinstance(source, Order) else None
    if order is not None:
        _ensure_order_preparing_for_work(order, actor=actor)
        if first_start:
            _record_ticket_start(order, ticket, actor=actor)
    return True


def start_order_tickets(order, *, actor: str) -> int:
    """O "Iniciar preparo" do Gestor: o MESMO ato da Cozinha, nas estações do pedido.

    Decisão do dono (06/11/2026): a verdade é da Cozinha, o Gestor é um atalho.
    O pedido aceito já está na Cozinha, com os tickets esperando "Iniciar
    preparo" no posto; o gerente que adianta pelo Gestor faz exatamente o que o
    operador do posto faria, em cada ticket que ainda espera: põe em preparo com
    ``started_by`` = quem tocou, e o pedido entra em preparo junto
    (``_start_ticket_locked``). Nunca cria ticket: quem cria é o aceite.

    Idempotente: ticket que a Cozinha já iniciou fica como está (o primeiro toque
    é o que vale), e um segundo toque não acha ticket esperando. Retorna quantos
    tickets este toque iniciou; 0 quando o pedido não tem item de cozinha.
    """
    from django.db import transaction

    from shopman.shop.adapters import kds as kds_adapter

    if not order.session_key:
        return 0
    started = 0
    with transaction.atomic():
        source = _lock_source_for_session(order.session_key)
        if not isinstance(source, Order):
            return 0
        waiting = list(kds_adapter.get_tickets(source).filter(status="pending").order_by("created_at", "pk"))
        for ticket in waiting:
            ticket = _lock_ticket_after_source(ticket)
            if ticket.status == "pending" and _start_ticket_locked(ticket, source=source, actor=actor):
                started += 1
    if started:
        logger.info("kds.start_order_tickets: %d ticket(s) order=%s actor=%s", started, order.ref, actor)
    return started


def _record_ticket_start(order, ticket, *, actor: str) -> None:
    """Quem iniciou o ticket e quando, em ``Order.data["kds_started"]``.

    Chave = ``str(ticket.pk)``, valor ``{at, by}``. Só o PRIMEIRO início conta
    (o recall reabre em preparo sem apagar). Comanda ainda não paga (``Session``)
    não registra aqui; o marco dela (e de todo ticket) mora no próprio ticket,
    ``KDSTicket.started_at``/``started_by``, gravado em ``_start_ticket_locked``.
    Ver ``docs/reference/data-schemas.md``.
    """
    data = dict(order.data or {})
    started = dict(data.get("kds_started") or {})
    key = str(ticket.pk)
    if key in started:
        return
    started[key] = {"at": timezone.now().isoformat(), "by": actor}
    data["kds_started"] = started
    order.data = data
    order.save(update_fields=["data", "updated_at"])


def complete_ticket(ticket, *, actor: str, via: str = "station") -> bool:
    """Mark a KDS ticket done; advance the order as a best-effort side effect.

    Retorna True quando o BUMP aconteceu (ticket salvo como done) — nunca
    conflar com "o pedido avançou": num pedido de várias estações o primeiro
    bump é sucesso com o pedido ainda em preparo; num ticket recalled o pedido
    pode já estar READY/DISPATCHED e o bump continua válido; comanda
    pré-commit nem tem pedido ainda.

    Retorna False só quando o ticket não está aberto. Bump barrado pelo
    lifecycle (pedido não confirmado, pagamento não capturado) levanta
    ``TicketCompletionBlocked`` com a razão real — são estados distintos e a
    superfície precisa da mensagem certa para cada um.

    ``via`` diz por qual porta a baixa veio (``KDSTicket.COMPLETED_VIA_*``): a
    tela da própria estação, ou — na estação sem tela — a Saída, o PDV ou o
    leitor de código. Fica gravado no ticket com o ``actor``.
    """
    from django.db import transaction

    with transaction.atomic():
        source, ticket = _lock_source_then_ticket(ticket)
        return _complete_ticket_locked(ticket, source=source, actor=actor, via=via)


def _complete_ticket_locked(ticket, *, source, actor: str, via: str = "station") -> bool:
    _ensure_source_due(source)
    if ticket.status not in OPEN_TICKET_STATUSES:
        return False
    if (
        ticket.__class__.objects.filter(
            session_key=ticket.session_key,
            kds_instance_id=ticket.kds_instance_id,
            status="cancelled",
            acknowledged_at__isnull=True,
        )
        .exclude(pk=ticket.pk)
        .exists()
    ):
        raise TicketCompletionBlocked(
            "Há item cancelado neste pedido. Toque em Recebi o cancelamento, no cartão vermelho, "
            "para poder marcar Pronto."
        )
    if via == ticket.COMPLETED_VIA_STATION and ticket.notes_changed():
        # O toque saiu de uma tela que ainda não mostrava a nota de agora ("alérgico a
        # nozes" escrito com a rede da cozinha caída, ou na janela do Desfazer). O card
        # com a nota nova só pede Visto; sem esta recusa ela sumiria com o Pronto.
        raise TicketCompletionBlocked(
            "A nota deste pedido mudou. Leia no cartão e toque em Visto para poder marcar Pronto."
        )
    order = source if isinstance(source, Order) else None
    if order is not None and order.status in (Order.Status.NEW, Order.Status.ACCEPTED):
        # Gate de pagamento: trabalho físico só começa quando o lifecycle deixa.
        blocked = _advance_to_preparing_block_reason(order, actor=actor)
        if blocked:
            raise TicketCompletionBlocked(blocked)
    ticket.status = "done"
    ticket.completed_at = timezone.now()
    ticket.completed_by = str(actor or "")[:150]
    ticket.completed_via = via
    ticket.save(update_fields=["status", "completed_at", "completed_by", "completed_via"])

    logger.info("kds_done ticket=%d session=%s via=%s", ticket.pk, ticket.session_key, via)
    if order is not None:
        on_all_tickets_done(order, actor=actor, trigger_ticket_id=ticket.pk, via=via)
    return True


def reopen_ticket(ticket, *, actor: str) -> bool:
    """Recall a done ticket back to work (operator un-bump / desfazer o Pronto).

    Reverses ``complete_ticket``: ``done`` → ``in_progress``. If the order had
    advanced to READY because this was its last open ticket, it is pulled back to
    PREPARING (it is no longer ready). Best-effort on the order side — the recall
    of the ticket always lands; the order back-transition only if the lifecycle
    allows it. Returns False if the ticket was not ``done``; raises
    ``TicketRecallBlocked`` when the order already left the kitchen
    (``RECALLABLE_ORDER_STATUSES``).
    """
    from django.db import transaction

    with transaction.atomic():
        source, ticket = _lock_source_then_ticket(ticket)
        return _reopen_ticket_locked(ticket, source=source, actor=actor)


def _reopen_ticket_locked(ticket, *, source, actor: str) -> bool:
    _ensure_source_due(source)
    if ticket.status != "done":
        return False
    blocked = recall_block_reason(source)
    if blocked:
        raise TicketRecallBlocked(blocked)
    ticket.save(update_fields=ticket.undo_completion(actor=actor))

    if isinstance(source, Order):
        _back_to_preparing(source, actor=actor)
    logger.info("kds_recall ticket=%d session=%s", ticket.pk, ticket.session_key)
    return True


def _back_to_preparing(order, *, actor: str) -> None:
    """A Cozinha voltou a ter trabalho deste pedido: Pronto ele já não está."""
    if order.status != Order.Status.READY or not order.can_transition_to(Order.Status.PREPARING):
        return
    from shopman.shop.services import order_undo

    # O pronto automático deixa de valer: as directives seguradas pelo
    # token dele viram no-op, e o próximo pronto nasce com outro token.
    order_undo.clear_auto_ready(order)
    order.transition_status(Order.Status.PREPARING, actor=actor)


def acknowledge_ticket(ticket, *, actor: str) -> bool:
    """Operador dá baixa num ticket cancelado — ele sai do board (read-side).

    Não toca no Order (já cancelado); só marca ``acknowledged_at`` para o board
    parar de mostrar. Idempotente. Retorna False se não estiver cancelado.
    """
    from django.db import transaction

    with transaction.atomic():
        source, ticket = _lock_source_then_ticket(ticket)
        if not _acknowledge_ticket_locked(ticket, source=source, actor=actor):
            return False
        _tell_station_it_was_seen(ticket)
        return True


def _tell_station_it_was_seen(ticket) -> None:
    """A ciência dada numa tela apaga o aviso das outras telas da estação.

    O ``post_save`` do ticket só conta status, estação e itens; a ciência não muda
    nenhum deles, e o segundo tablet seguia vermelho e tocando.
    """
    from shopman.shop.handlers._sse_emitters import emit_kds_change

    emit_kds_change(ticket)


def _acknowledge_ticket_locked(ticket, *, source, actor: str) -> bool:
    _ensure_source_due(source)
    if ticket.status != "cancelled" or ticket.acknowledged_at is not None:
        return False
    ticket.acknowledged_at = timezone.now()
    ticket.acknowledged_by = str(actor or "")[:150]
    ticket.save(update_fields=["acknowledged_at", "acknowledged_by"])
    logger.info("kds_ack ticket=%d session=%s actor=%s", ticket.pk, ticket.session_key, actor)
    return True


def acknowledge_changes(
    ticket, *, cancelled_pks, known_ref: str, actor: str, known_notes: dict | None = None,
) -> dict:
    """A estação deu Visto nas mudanças de um card vivo (decisão do dono, 10/10/2026).

    Dá baixa nos tickets cancelados que o card resumia (os mesmos que travam o
    Pronto em ``_complete_ticket_locked``) e regrava o nome e as notas com que a
    cozinha conhece o pedido (``known_ref``, ``known_notes``). Só os cancelados da MESMA venda e da MESMA
    estação, listados por quem tocou: um cancelamento que chegou depois do que a
    tela mostrava continua pedindo Visto. Se o card caiu inteiro entre a leitura
    e o toque, os cancelados que ele mostrava recebem a baixa do mesmo jeito (a
    estação viu); o nome só se regrava em ticket aberto. Idempotente. Devolve
    ``{"acknowledged": n, "renamed": bool}``.
    """
    from django.db import transaction

    pks = {int(pk) for pk in (cancelled_pks or []) if str(pk).strip().lstrip("-").isdigit()}
    with transaction.atomic():
        source, ticket = _lock_source_then_ticket(ticket)
        _ensure_source_due(source)
        acknowledged = 0
        if pks:
            for cancelled in ticket.__class__.objects.select_for_update().filter(
                pk__in=pks,
                session_key=ticket.session_key,
                kds_instance_id=ticket.kds_instance_id,
                status="cancelled",
                acknowledged_at__isnull=True,
            ):
                if _acknowledge_ticket_locked(cancelled, source=source, actor=actor):
                    acknowledged += 1
        renamed = False
        fields: list[str] = []
        known_ref = str(known_ref or "")[:150]
        if known_ref and ticket.status in OPEN_TICKET_STATUSES and ticket.known_ref != known_ref:
            ticket.known_ref = known_ref
            fields.append("known_ref")
            renamed = True
        if known_notes is not None and ticket.status in OPEN_TICKET_STATUSES and ticket.known_notes != known_notes:
            ticket.known_notes = known_notes
            fields.append("known_notes")
        if ticket.status == "pending" and ticket.seen_at is None:
            # O item que voltou com outra quantidade chega num ticket NOVO: quem deu
            # Visto na mudança viu o pedido, e o aviso de pedido novo para junto.
            ticket.seen_at = timezone.now()
            ticket.seen_by = str(actor or "")[:150]
            fields += ["seen_at", "seen_by"]
        if fields:
            ticket.save(update_fields=fields)
        if fields or acknowledged:
            _tell_station_it_was_seen(ticket)
    logger.info(
        "kds_changes_seen ticket=%d session=%s acknowledged=%d renamed=%s actor=%s",
        ticket.pk, ticket.session_key, acknowledged, renamed, actor,
    )
    return {"acknowledged": acknowledged, "renamed": renamed}


def _lock_ticket_after_source(ticket):
    """Lock one ticket only after its Session/Order source is already locked."""
    return ticket.__class__.objects.select_for_update().get(pk=ticket.pk)


def _payment_allows_physical_work(order) -> bool:
    """Delegado ao ``payment_gate``: o KDS não tem régua de dinheiro própria."""
    return not payment_gate.payment_blocks_transition(
        order, current_status=Order.Status.ACCEPTED, target_status=Order.Status.PREPARING
    )


def _ensure_order_preparing_for_work(order, *, actor: str) -> bool:
    return _advance_to_preparing_block_reason(order, actor=actor) == ""


def _advance_to_preparing_block_reason(order, *, actor: str) -> str:
    """Advance the order to PREPARING if the lifecycle allows; else say why not.

    Retorna "" quando o pedido já está (ou acabou de entrar) em PREPARING, ou a
    razão humana do bloqueio — a mensagem que a superfície mostra ao operador.
    """
    if order.status == Order.Status.PREPARING:
        return ""
    if order.status != Order.Status.ACCEPTED:
        return "Pedido ainda não foi confirmado."
    if not order.can_transition_to(Order.Status.PREPARING):
        return "Pedido não pode entrar em preparo agora."
    if not _payment_allows_physical_work(order):
        return "Pagamento ainda não foi confirmado. Aguarde a confirmação antes de concluir o preparo."
    order.transition_status(Order.Status.PREPARING, actor=actor)
    return ""
