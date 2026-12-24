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
    próxima passada (``sweep_unrealized_production``) tenta de novo e fecha o aviso.
    Devolve ``{sku: quantidade}`` do que foi (ou iria, com ``dry_run``).
    """
    stored: dict[str, Decimal] = {}
    pending: set[str] = set()
    try:
        with transaction.atomic():
            waiting = _in_house_waiting(skus)
    except Exception:
        logger.exception("in_house_material.read_failed")
        return stored
    for sku, landing in waiting:
        free = Decimal("0")
        try:
            with transaction.atomic():
                quants = _free_quants(sku, landing)
                free = sum((quant.available for quant in quants), Decimal("0"))
                if free and not dry_run:
                    _transfer_to_stock(quants, landing)
        except Exception as exc:
            logger.exception("in_house_material.store_failed", extra={"sku": sku, "quantity": str(free)})
            pending.add(sku)
            _tell_not_stored(sku, free, no_place=isinstance(exc, LookupError))
            continue
        if free:
            stored[sku] = free
    if not dry_run:
        _close_stored_alerts(skus, pending)
    return stored


def _in_house_waiting(skus) -> list[tuple]:
    from shopman.stockman.models import Position, Quant

    landing = Position.objects.filter(is_saleable=True).order_by("pk").first()
    if landing is None:
        return []
    rows = Quant.objects.filter(position=landing, target_date__isnull=True, _quantity__gt=0)
    if skus is not None:
        rows = rows.filter(sku__in=skus)
    return [(sku, landing) for sku in sorted(in_house_material_skus(rows.values_list("sku", flat=True)))]


def _free_quants(sku: str, landing) -> list:
    from shopman.stockman.models import Quant

    rows = Quant.objects.select_for_update().filter(
        sku=sku, position=landing, target_date__isnull=True, _quantity__gt=0,
    )
    return [quant for quant in rows.order_by("pk") if quant.available > 0]


def _transfer_to_stock(quants, landing) -> None:
    from shopman.stockman.services.movements import StockMovements

    destination = position_for_role(MATERIAL)
    if not _fits(destination, MATERIAL):
        raise LookupError("nenhuma posição física sem venda para o insumo")
    for quant in quants:
        StockMovements.transfer(
            quantity=quant.available, sku=quant.sku, from_position=landing, to_position=destination,
            batch=quant.batch, reason=IN_HOUSE_STORED_REASON,
        )


def _tell_not_stored(sku: str, quantity: Decimal, *, no_place: bool) -> None:
    """Um aviso aberto por insumo, com a quantidade de agora."""
    from shopman.craftsman.models import Recipe

    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    try:
        with transaction.atomic():
            recipe = Recipe.objects.filter(output_sku=sku, is_active=True).first()
            name = recipe.name if recipe else sku
            unit = str((recipe.meta or {}).get("output_unit") or "") if recipe else ""
            amount = f"{format(quantity.normalize(), 'f').replace('.', ',')} {unit}".strip() if quantity else "o saldo"
            gesture = (
                "Falta um lugar para guardar insumo. No Admin, em Posições, deixe um lugar do tipo físico com "
                '"Permite venda" desmarcado. O sistema guarda sozinho em alguns minutos e fecha este aviso.'
                if no_place
                else "O sistema tenta de novo em alguns minutos e fecha este aviso quando conseguir. "
                "Se ele continuar aberto depois de 15 minutos, chame o suporte técnico."
            )
            marker = f"in_house_not_stored:{sku}:fim"
            message = (
                f"{name}: {amount} ficou na vitrine e não foi para o estoque. "
                f"Até ir, o próximo lote que usa {name} acusa falta. {gesture}"
            )
            for pk, _ref, text in alert_adapter.open_rows(_NOT_STORED_ALERT):
                if marker in text:
                    if not text.startswith(message):
                        alert_adapter.revise(pk, message=f"{message}\n\nDedupe: {marker}")
                    return
            create_operator_alert(type=_NOT_STORED_ALERT, severity="error", message=message, dedupe_key=marker)
    except Exception:
        logger.exception("in_house_material.alert_failed", extra={"sku": sku})


def _close_stored_alerts(skus, pending: set[str]) -> None:
    from shopman.shop.adapters import alert as alert_adapter

    try:
        with transaction.atomic():
            for pk, _ref, text in alert_adapter.open_rows(_NOT_STORED_ALERT):
                found = _NOT_STORED_MARKER.search(text)
                sku = found.group("sku") if found else ""
                if sku and sku not in pending and (skus is None or sku in skus):
                    alert_adapter.resolve_pk(pk, actor="sistema: insumo guardado no estoque")
    except Exception:
        logger.exception("in_house_material.alert_close_failed")
