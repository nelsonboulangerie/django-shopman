"""Observa quando um produto deixa (e volta) de estar disponível para oferecer.

Quem responde "posso oferecer este SKU neste canal?" continua sendo o stockman
(``availability_for_skus`` + o escopo do canal). Aqui só se observa a
**transição** dessa resposta e se carimba o período — uma pergunta, um dono.

Dois gatilhos, porque nenhum sozinho cobre tudo:

- **evento**: mudou estoque ou reserva, então a resposta pode ter mudado.
- **reconciliação periódica**: reserva que expira não emite evento (o sweep
  usa update em massa), e sem uma varredura calma a volta do produto ficaria
  registrada tarde demais.

A reconciliação é idempotente e recomputa do estado atual: rodar duas vezes
seguidas não cria nem fecha nada a mais.

Só se observa o que tem cadastro de venda (``Product``). Farinha e massa também se
movem no estoque, mas ninguém as pede: não vendê-las não é falta (#5905).
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

#: ``ShelfOutage.metadata``: tempo de um SKU que não estava à venda (insumo). O B.I. não o conta.
NOT_FOR_SALE = "not_for_sale"


def offering_channel_refs() -> list[str]:
    """Canais que efetivamente vendem — vitrine de exposição não conta."""
    from shopman.shop.models import Channel

    return list(
        Channel.objects.filter(is_active=True, commerce_policy="order")
        .values_list("ref", flat=True)
    )


def offer_block_reason(sku: str, *, channel_ref: str) -> str | None:
    """Por que o cliente não consegue comprar este SKU agora, se for o caso.

    Três respostas distintas, e a distinção importa:

    - ``""`` — dá para comprar;
    - ``"paused"`` / ``"sold_out"`` — não dá, e por quê;
    - ``None`` — **não sabemos** (a consulta falhou). Nesse caso nada é aberto
      nem fechado: ausência de resposta não é resposta.

    Pausa tem precedência sobre falta: produto pausado não é vendável nem com
    estoque cheio, então é a pausa que explica o bloqueio.
    """
    from shopman.shop.projections.catalog_context import availability_for_sku

    info = availability_for_sku(sku, channel_ref=channel_ref)
    return _reason_from(info)


def _reason_from(info: dict | None) -> str | None:
    from shopman.backstage.models import OutageReason

    if info is None:
        return None
    if info.get("is_paused"):
        return OutageReason.PAUSED
    return "" if _is_offerable(info) else OutageReason.SOLD_OUT


def _is_offerable(info: dict) -> bool:
    """O que a promessa do Stockman diz: pronto, ou fornada planejada com vaga.

    Encomenda para amanhã não é falta: o cliente consegue pedir. Fornada já
    toda reservada é falta, e SKU sem ledger não é (a promessa não tem teto).
    """
    from shopman.shop.projections.catalog_context import promised_ceiling

    can_order, _ceiling = promised_ceiling(info)
    return can_order


def observe(sku: str, *, channels: list[str] | None = None) -> None:
    """Abre ou fecha a falta de um SKU conforme a resposta de agora.

    Best-effort: uma falha aqui nunca pode derrubar uma venda ou uma fornada —
    perde-se precisão da medição, e a reconciliação corrige no ciclo seguinte.
    """
    from shopman.offerman.models import Product

    try:
        if not Product.objects.filter(sku=sku).exists():
            return
        for channel_ref in channels if channels is not None else offering_channel_refs():
            _apply(sku, channel_ref, offer_block_reason(sku, channel_ref=channel_ref))
    except Exception:
        # Agora também carrega o reenvio aos canais de fora: a operação precisa
        # ver a falha, e a reconciliação refaz a transição no ciclo seguinte.
        logger.warning("shelf_outage.observe falhou para %s", sku, exc_info=True)


def _apply(sku: str, channel_ref: str, reason: str | None) -> None:
    """Abre, fecha ou troca o motivo do período aberto.

    Mudança de motivo fecha um período e abre outro no mesmo instante: o
    bloqueio continua ininterrupto para o cliente, e o tempo fica atribuído ao
    motivo certo para o gestor.
    """
    from shopman.backstage.models import ShelfOutage

    if reason is None:  # não sabemos: não afirmar nada
        return
    now = timezone.now()
    with transaction.atomic():
        open_outage = (
            ShelfOutage.objects.select_for_update()
            .filter(sku=sku, channel_ref=channel_ref, ended_at__isnull=True)
            .first()
        )
        changed = False
        if open_outage is not None and (not reason or open_outage.reason != reason):
            open_outage.ended_at = now
            open_outage.save(update_fields=["ended_at"])
            open_outage = None
            changed = True
        if reason and open_outage is None:
            ShelfOutage.objects.create(
                sku=sku, channel_ref=channel_ref, reason=reason, started_at=now
            )
            changed = True
        if changed:
            # A passagem por zero (e a volta) é o gatilho dos canais empurrados:
            # iFood e catálogo da Meta passam a mostrar o produto como o portão de
            # pedido o vê. Na mesma transação: período sem reenvio não existe.
            from shopman.shop.services import external_availability

            external_availability.on_offer_changed(sku, channel_ref=channel_ref)


def reconcile_outages() -> dict[str, int]:
    """Alinha os bloqueios abertos com o estado atual. Idempotente.

    Cobre dois buracos dos eventos: reserva que expira por varredura em massa
    não dispara signal (sem isto a volta do produto ficaria registrada só no
    próximo movimento de estoque, que pode ser no dia seguinte), e **pausar ou
    despausar** um produto acontece no catálogo, longe de estoque e reserva.

    Usa a consulta em LOTE: o ciclo roda a cada poucos minutos sobre o catálogo
    inteiro, e uma consulta por SKU custaria centenas de idas ao banco.
    """
    from shopman.backstage.models import ShelfOutage

    retired = _retire_unsold()
    channels = offering_channel_refs()
    if not channels:
        return {"opened": 0, "closed": retired, "checked": 0}

    skus = sorted(_watched_skus())
    if not skus:
        return {"opened": 0, "closed": retired, "checked": 0}

    before_open = set(
        ShelfOutage.objects.filter(ended_at__isnull=True).values_list(
            "sku", "channel_ref"
        )
    )
    for channel_ref in channels:
        for sku, reason in _reasons_for_channel(skus, channel_ref).items():
            try:
                _apply(sku, channel_ref, reason)
            except Exception:
                # A transição desfeita volta no próximo ciclo; um SKU com
                # problema não pode travar a reconciliação dos outros.
                logger.warning(
                    "shelf_outage.reconcile falhou para %s@%s", sku, channel_ref, exc_info=True
                )
    after_open = set(
        ShelfOutage.objects.filter(ended_at__isnull=True).values_list(
            "sku", "channel_ref"
        )
    )

    return {
        "opened": len(after_open - before_open),
        "closed": retired + len(before_open - after_open),
        "checked": len(skus) * len(channels),
    }


def _reasons_for_channel(skus: list[str], channel_ref: str) -> dict[str, str | None]:
    from shopman.shop.projections.catalog_context import availability_for_skus

    infos = availability_for_skus(skus, channel_ref=channel_ref)
    return {sku: _reason_from(infos.get(sku)) for sku in skus}


def _watched_skus() -> set[str]:
    """O que a casa se propõe a vender: todo cadastro de venda, com ou sem estoque.

    Não bastam os SKUs com estoque: **produto pausado costuma não ter quant
    nenhum**, e é justamente o tempo dele parado que se quer medir.
    """
    from shopman.offerman.models import Product

    return {sku for sku in Product.objects.values_list("sku", flat=True) if sku}


def _retire_unsold() -> int:
    """Encerra o período aberto de SKU sem cadastro de venda. Devolve quantos encerrou.

    Quem saiu do catálogo teve falta de verdade até sair: o período só se fecha. O insumo, sem
    cadastro hoje nem no histórico, é marcado (:data:`NOT_FOR_SALE`): aquele tempo não foi
    falta. "Esgotado" nunca é marcado, porque só tem essa resposta quem estava à venda: sem
    cadastro ela é "pausado". A marca fica no período, e não na leitura, para que o insumo que
    um dia passe a ser vendido não traga de volta o tempo marcado. Nada é apagado.
    """
    from shopman.offerman.models import Product

    from shopman.backstage.models import OutageReason, ShelfOutage

    unsold = ShelfOutage.objects.exclude(sku__in=Product.objects.values("sku"))
    with transaction.atomic():
        never = list(
            unsold.filter(reason=OutageReason.PAUSED)
            .exclude(sku__in=Product.history.values("sku"))
            .exclude(metadata__has_key=NOT_FOR_SALE)
            .select_for_update()
        )
        for outage in never:
            outage.metadata = {**(outage.metadata or {}), NOT_FOR_SALE: True}
        ShelfOutage.objects.bulk_update(never, ["metadata"], batch_size=500)
        return unsold.filter(ended_at__isnull=True).update(ended_at=timezone.now())
