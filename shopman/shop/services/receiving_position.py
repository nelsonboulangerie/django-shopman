"""Onde a mercadoria que chega fica guardada — pelo papel do SKU.

O Compras recebia tudo na posição **padrão** do Stockman (``is_default``), que
no Nelson é ``massa`` — a massa em processo da Produção. A geleia recebida
contava como "em produção" e nunca ficava à venda até alguém a mover à mão.

A régua agora é o papel do SKU (``sku_records``):

- **revenda** (tem cadastro de venda com a venda ligada, e não é produzido
  aqui) → a posição que **conta para a venda**. A disponibilidade do Stockman
  só conta posição ``is_saleable`` (``availability`` / ``StockQueries``); no
  Nelson é a ``vitrine`` — a loja inteira, prateleira de mercearia incluída;
- **insumo** (só comprável) → o estoque de insumos, que não é vendável e é de
  onde a Produção consome (``deposito``). Nunca a ``massa``: ela é WIP.

Configurável por papel em ``Shop.defaults["purchase"]``:
``receive_position_resale`` e ``receive_position_material`` (``Position.ref``).
Sem configuração, vale o padrão acima; posição configurada que não existe (ou
que contradiz o papel — revenda numa posição que não vende, insumo numa que
vende) é ignorada e cai no padrão, em vez de esconder mercadoria.

Um SKU que é revenda E vai direto numa ficha, na mesma unidade, é recebido
para a venda; a produção o alcança abrindo a embalagem
(``package_opening``), que tira da loja por último.

O insumo FEITO aqui (a massa, o creme) segue a mesma régua pela outra porta. O
Core põe toda saída da Produção na posição de venda, de onde a ficha não
consome; :func:`store_in_house_materials` leva dali para o estoque de insumos o
que tem ficha ativa e não tem cadastro de venda.
"""

from __future__ import annotations

import logging
import re
from decimal import Decimal

from django.db import transaction

logger = logging.getLogger(__name__)

RESALE = "resale"
MATERIAL = "material"

#: Refs preferidos quando nada está configurado.
DEFAULT_REFS = {RESALE: "vitrine", MATERIAL: "deposito"}
CONFIG_KEYS = {RESALE: "receive_position_resale", MATERIAL: "receive_position_material"}

#: Motivo das duas pernas da guarda. É por ele que a correção de qualidade a reconhece.
IN_HOUSE_STORED_REASON = "Insumo feito na casa: da saída da Produção para o estoque"
_NOT_STORED_ALERT = "stock_discrepancy"
_NOT_STORED_MARKER = re.compile(r"Dedupe: in_house_not_stored:(?P<sku>[^\n]+):fim")


def role_for(sku: str) -> str:
    """``resale`` quando o SKU está à venda e não é produzido aqui; senão ``material``."""
    from shopman.shop.services.sku_records import sku_roles

    roles = sku_roles(sku)
    return RESALE if roles.sellable and not roles.produced else MATERIAL


def _configured_ref(role: str) -> str:
    from shopman.shop.models import Shop

    shop = Shop.load()
    defaults = getattr(shop, "defaults", None) if shop else None
    block = defaults.get("purchase") if isinstance(defaults, dict) else None
    value = block.get(CONFIG_KEYS[role]) if isinstance(block, dict) else None
    return str(value or "").strip()


def _fits(position, role: str) -> bool:
    if position is None or position.kind != "physical":
        return False
    return bool(position.is_saleable) is (role == RESALE)


def position_for_role(role: str):
    """A posição de recebimento do papel: configurada, senão a padrão, senão a primeira que serve."""
    from shopman.stockman import Position

    for ref in (_configured_ref(role), DEFAULT_REFS[role]):
        if ref:
            position = Position.objects.filter(ref=ref).first()
            if _fits(position, role):
                return position
    return (
        Position.objects.filter(kind="physical", is_saleable=(role == RESALE)).order_by("ref").first()
        or Position.objects.filter(is_default=True).first()
        or Position.objects.order_by("ref").first()
    )


def receiving_position(sku: str):
    """Onde a mercadoria de ``sku`` é recebida (compra, sobra de contagem, saldo de abertura)."""
    return position_for_role(role_for(sku))


def is_uncounted(material) -> bool:
    """A casa não compra nem conta este insumo (``Material.metadata["uncounted"]``: a água do filtro).

    Não falta, não sai do estoque, não se sugere comprar e custa zero. É a regra única da
    marca: quem tem só o SKU pergunta a ``uncounted_material_skus``.
    """
    return isinstance(material.metadata, dict) and material.metadata.get("uncounted") is True


def uncounted_material_skus(skus) -> set[str]:
    """Dos ``skus``, os que a casa não compra nem conta (``is_uncounted``)."""
    from shopman.buyman.models import Material

    return {material.sku for material in Material.objects.filter(sku__in=set(skus)).only("sku", "metadata") if is_uncounted(material)}


def in_house_material_skus(skus) -> set[str]:
    """Dos ``skus``, os que são insumo feito aqui: ficha ativa e nenhum cadastro de venda."""
    from shopman.craftsman.models import Recipe
    from shopman.offerman.models import Product

    produced = set(
        Recipe.objects.filter(output_sku__in=set(skus), is_active=True).values_list("output_sku", flat=True)
    )
    return produced - set(Product.objects.filter(sku__in=produced).values_list("sku", flat=True))


def store_in_house_materials(skus=None, *, dry_run: bool = False) -> dict[str, Decimal]:
    """Leva ao estoque o insumo feito aqui que está onde o Core pôs a saída da Produção.

    Olha só aquela posição (a primeira que vende, a escolha do ``realize``) e só o
    saldo físico livre: o reservado fica com a reserva. O lote vai junto. É pelo
    saldo, então repetir não move de novo. Nunca levanta: o que não foi vira aviso, e a
    próxima passada (``sweep_unrealized_production``) tenta de novo.
    Devolve ``{sku: quantidade}`` do que foi (ou iria, com ``dry_run``, que não grava nada).
    """
    stored: dict[str, Decimal] = {}
    failed: set[str] = set()
    try:
        with transaction.atomic():
            waiting = _physical_at_landing()
            if skus is not None:
                waiting = waiting.filter(sku__in=skus)
            waiting = sorted(in_house_material_skus(waiting.values_list("sku", flat=True)))
    except Exception:
        logger.exception("in_house_material.read_failed")
        return stored
    for sku in waiting:
        free = Decimal("0")
        try:
            with transaction.atomic():
                quants = _free_quants(sku)
                free = sum((quant.available for quant in quants), Decimal("0"))
                if free:
                    destination = _material_place()
                    if not dry_run:
                        _transfer(quants, destination)
        except Exception as exc:
            logger.exception("in_house_material.store_failed", extra={"sku": sku, "quantity": str(free)})
            if not dry_run:
                failed.add(sku)
                _tell_not_stored(sku, free, "no_place" if isinstance(exc, LookupError) else "failed")
            continue
        if free:
            stored[sku] = free
    if not dry_run:
        _settle_alerts(skus, failed)
    return stored


def _physical_at_landing():
    """O saldo físico na posição para onde o ``realize`` do Core manda a saída."""
    from shopman.stockman.models import Position, Quant

    landing = Position.objects.filter(is_saleable=True).order_by("pk").first()
    if landing is None:
        return Quant.objects.none()
    return Quant.objects.filter(position=landing, target_date__isnull=True, _quantity__gt=0)


def _free_quants(sku: str) -> list:
    rows = _physical_at_landing().filter(sku=sku).select_for_update(of=("self",)).select_related("position")
    return [quant for quant in rows.order_by("pk") if quant.available > 0]


def _material_place():
    position = position_for_role(MATERIAL)
    if not _fits(position, MATERIAL):
        raise LookupError("nenhuma posição física sem venda para o insumo")
    return position


def _transfer(quants, destination) -> None:
    from shopman.stockman.services.movements import StockMovements

    for quant in quants:
        StockMovements.transfer(
            quantity=quant.available, sku=quant.sku, from_position=quant.position, to_position=destination,
            batch=quant.batch, reason=IN_HOUSE_STORED_REASON,
        )


_NOT_STORED_GESTURES = {
    "no_place": (
        "Falta um lugar para guardar insumo. No Admin, em Posições, deixe um lugar do tipo físico com "
        '"Permite venda" desmarcado. O sistema guarda sozinho em alguns minutos e fecha este aviso.'
    ),
    "failed": (
        "O sistema tenta de novo em alguns minutos e fecha este aviso quando conseguir. "
        "Se ele continuar aberto depois de 15 minutos, chame o suporte técnico."
    ),
    "reserved": "Está em reserva: o sistema guarda e fecha este aviso quando a reserva terminar.",
}


def _tell_not_stored(sku: str, quantity: Decimal, cause: str) -> None:
    """Um aviso aberto por insumo, com a quantidade e a causa de agora."""
    from shopman.craftsman.models import Recipe

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    try:
        with transaction.atomic():
            recipe = Recipe.objects.filter(output_sku=sku, is_active=True).first()
            name = recipe.name if recipe else sku
            unit = str((recipe.meta or {}).get("output_unit") or "") if recipe else ""
            amount = f"{format(quantity.normalize(), 'f').replace('.', ',')} {unit}".strip() if quantity else "o saldo"
            marker = f"in_house_not_stored:{sku}:fim"
            message = (
                f"{name}: {amount} ficou na vitrine e não foi para o estoque. "
                f"Até ir, o próximo lote que usa {name} tira do estoque os insumos dela outra vez. {_NOT_STORED_GESTURES[cause]}"
            )
            for pk, _ref, text in alert_adapter.open_rows(_NOT_STORED_ALERT):
                if marker in text:
                    if not text.startswith(message):
                        alert_adapter.revise(pk, message=f"{message}\n\nDedupe: {marker}")
                    return
            create_operator_alert(type=_NOT_STORED_ALERT, severity="error", message=message, dedupe_key=marker)
    except Exception:
        logger.exception("in_house_material.alert_failed", extra={"sku": sku})


def _settle_alerts(skus, failed: set[str]) -> None:
    """Fecha o aviso do insumo que não está mais lá; o que resta em reserva o mantém aberto."""
    from django.db.models import Sum

    from shopman.shop.adapters import alert as alert_adapter

    try:
        with transaction.atomic():
            for pk, _ref, text in alert_adapter.open_rows(_NOT_STORED_ALERT):
                found = _NOT_STORED_MARKER.search(text)
                sku = found.group("sku") if found else ""
                if not sku or sku in failed or (skus is not None and sku not in skus):
                    continue
                left = _physical_at_landing().filter(sku=sku).aggregate(total=Sum("_quantity"))["total"]
                if left and in_house_material_skus([sku]):
                    _tell_not_stored(sku, left, "reserved")
                else:
                    alert_adapter.resolve_pk(pk, actor="sistema: insumo fora da vitrine")
    except Exception:
        logger.exception("in_house_material.alert_close_failed")
