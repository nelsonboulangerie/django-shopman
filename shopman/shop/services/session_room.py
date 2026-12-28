"""Quanto ESTA sacola pode pedir de um item num dia: uma conta só, sem regra por canal.

A leitura do Stockman é a de todo mundo e já desconta as reservas desta sacola. Aqui a
parte dela volta, do jeito que a sacola faz de verdade:

- **no dia da sacola**, a quantidade muda por diferença (``availability.reconcile``): volta
  a reserva da PRÓPRIA linha; a de outra linha (o pão que o pacote leva) segue presa;
- **em outro dia**, a sacola solta tudo e refaz linha a linha (``cart.change_cart_day``):
  volta a reserva cujo saldo a leitura daquele dia conta, e sai o que as outras linhas levam.
  A que não cabe INTEIRA lá não leva nada: a troca a nomeia e segue sem ela.

A conta é feita antes da margem de segurança: somar a reserva a um saldo já cortado em zero
promete a mais. Pacote não tem saldo próprio: pergunta-se por componente, em nome da linha
dele (``line``). Só lê; quem decide se cabe é o Stockman (``decision_from_availability``).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from types import SimpleNamespace

from django.db.models import Exists, OuterRef, Subquery, Sum
from django.db.models.fields.json import KT
from django.utils import timezone
from shopman.stockman.services.availability import _policy_promisable_qty, decision_from_availability
from shopman.stockman.services.scope import STARTED_BATCH, is_in_production

from shopman.shop import request_memo
from shopman.shop.policies.promise_expiry_margin import expiry_margin_for_target

_ZERO = Decimal("0")


class SessionRoom:
    """As reservas vivas de uma sacola, prontas para voltar a uma leitura de estoque."""

    def __init__(self, holds: Iterable, *, channel_ref: str | None) -> None:
        self._channel_ref = channel_ref
        self._by_sku: dict[str, list] = {}
        #: O que cada linha leva, na ordem em que a troca de dia refaz a sacola.
        self._lines: dict[str, dict[str, Decimal]] = {}
        self._stay: set[str] = set()
        #: As linhas que a vitrine do canal recusa hoje: a troca de dia as deixa de fora, como ``availability.reserve``.
        self._refused: set[str] = set()
        self._read: dict[date, dict] = {}
        for hold in sorted(holds, key=lambda h: (h.line_pos is None, h.line_pos, h.pk)):
            self._by_sku.setdefault(hold.sku, []).append(hold)
            takes = self._lines.setdefault(_line_of(hold), {})
            takes[hold.sku] = takes.get(hold.sku, _ZERO) + hold.quantity
            if _has_lot_price(hold):
                self._stay.add(_line_of(hold))
            if _out_of_the_window(hold):
                self._refused.add(_line_of(hold))
        dated = [h.target_date for own in self._by_sku.values() for h in own if h.quant_id and h.target_date]
        #: O dia da sacola pelas reservas dela, a mesma régua de ``cart._cart_date``.
        self.day: date | None = min(dated, default=None)
        #: Tudo de que a conta de outro dia precisa: quem lê o estoque em lote inclui estes.
        self.skus: list[str] = sorted(self._by_sku)

    def line_qty(self, sku: str, *, on: date) -> Decimal:
        """Quanto a linha ``sku`` já reservou do próprio SKU para o dia ``on``."""
        own = self._by_sku.get(sku, ())
        return sum((h.quantity for h in own if _line_of(h) == sku and h.target_date == on), _ZERO)

    def reading(self, raws: Mapping[str, dict | None], *, sku: str, on: date, line: str = "", keep: bool = False):
        """A leitura de ``sku`` no dia ``on`` (``raws``: as do Stockman, por SKU) como a linha ``line`` pode pedir.

        ``keep``: ninguém escolheu dia, a sacola fica no dela, e o teto não é menor do que a linha já segura.
        """
        raw, own, line = raws.get(sku), self._by_sku.get(sku), line or sku
        if raw is None or not own or raw.get("is_paused"):
            return raw
        if on == self.day:
            return _refilled(raw, (h for h in own if _line_of(h) == line), kept=True)
        found = self._after_the_others(raws, on=on, line=line)[sku]
        if keep:
            found["total_promisable"] = max(found["total_promisable"], self._lines.get(line, {}).get(sku, _ZERO))
        return found

    def _after_the_others(self, raws: Mapping[str, dict | None], *, on: date, line: str) -> dict[str, dict]:
        """O que resta em ``on`` depois que a sacola solta tudo e as outras linhas vão para lá.

        Quem decide um item só não leu o estoque das outras linhas: elas se leem aqui, uma vez por dia.
        """
        from shopman.shop.services.availability import stock_on_dates

        if set(self._lines) - {line} and not raws.keys() >= set(self.skus):
            if on not in self._read:
                self._read[on] = stock_on_dates(self.skus, [on], **self._scope)[on]
            raws = {**self._read[on], **raws}
        left = {}
        for sku, own in self._by_sku.items():
            raw, back = raws.get(sku), [h for h in own if self._counts(h, h.quant, on)]
            if raw is None:
                continue
            if not _number(raw, "planned") and _by_stage(back)["planned"]:
                # O Stockman corta a fornada em zero: a reserva volta sobre a falta de verdade.
                batches = (q for q in self._batches if q.sku == sku and self._counts(q, q, on))
                raw = raw | {"planned": sum((q._quantity - (q.taken or _ZERO) for q in batches), _ZERO)}
            left[sku] = _refilled(raw, back, kept=False)
        for other, takes in self._lines.items():
            if other == line or other in self._stay or other in self._refused:
                continue
            takes = {sku: qty for sku, qty in takes.items() if sku in left}
            if all(decision_from_availability(sku, qty, left[sku], target_date=on).approved for sku, qty in takes.items()):
                left |= {sku: _without(left[sku], qty) for sku, qty in takes.items()}
        return left

    @cached_property
    def _scope(self) -> dict:
        from shopman.shop.services import waitlist

        return waitlist.scope_kwargs(self._channel_ref)

    @cached_property
    def _shelf_life(self) -> dict[str, int | None]:
        from shopman.stockman.adapters.sku_validation import get_sku_validator

        infos = get_sku_validator().get_sku_infos(sorted(self._by_sku))
        return {sku: getattr(info, "shelflife_days", None) for sku, info in infos.items()}

    @cached_property
    def _batches(self) -> list:
        """As fornadas dos itens da sacola, com o que está reservado em cada uma: uma consulta, só se alguma zerou."""
        from shopman.stockman.models import Hold, Quant

        taken = Hold.objects.active().filter(quant=OuterRef("pk")).order_by().values("quant").annotate(all=Sum("quantity"))
        batches = Quant.objects.filter(sku__in=self.skus, target_date__gt=timezone.localdate(), _quantity__gt=0)
        batches = batches.exclude(batch=STARTED_BATCH).select_related("position")
        return list(batches.annotate(taken=Subquery(taken.values("all")), **_lot_facts("batch")))

    def _counts(self, lot, quant, on: date) -> bool:
        """A leitura de ``on`` conta este saldo hoje? As regras de ``stockman.scope.quants_eligible_for``, na memória."""
        from shopman.stockman.shelflife import is_valid_for_date

        scope = self._scope
        if quant is None or quant._quantity <= 0:
            return False
        started = is_in_production(quant)
        place = quant.position.ref if quant.position else None
        if place is None and not quant.is_future and not started:
            return False  # plano que venceu sem sair: a leitura não o põe em etapa nenhuma
        allowed, grades = scope["allowed_positions"], scope["allowed_quality_grade_refs"]
        margin = expiry_margin_for_target(scope["expiry_margin_days"], on)
        if (allowed is not None and place not in allowed) or place in (scope["excluded_positions"] or ()):
            return False
        refused = lot.lot_quality_grade_ref not in grades if grades is not None else (
            not scope["include_nonconforming"] and (lot.lot_nonconformity_percent or 0) > 0)
        if refused and quant.batch and not started:
            return False
        if lot.lot_expiry_date is not None and lot.lot_expiry_date < on + timedelta(days=margin):
            return False
        product = SimpleNamespace(sku=quant.sku, shelf_life_days=self._shelf_life.get(quant.sku))
        return is_valid_for_date(quant, product, on, margin_days=margin, lot_production_date=lot.lot_production_date)


def session_room(session_key: str, *, channel_ref: str | None = None) -> SessionRoom:
    """As reservas da sacola ``session_key``, de qualquer canal: uma consulta, uma vez por request de leitura."""
    if not session_key:
        return SessionRoom((), channel_ref=channel_ref)
    from shopman.orderman.models import SessionItem
    from shopman.stockman import StockHolds

    from shopman.shop.services.availability import CART_SOURCE_SKU_META

    bucket = request_memo.stock_bucket(("session_room", session_key, channel_ref))
    if bucket is not None and "room" in bucket:
        return bucket["room"]
    item = SessionItem.objects.filter(session__session_key=session_key, sku=OuterRef("line_sku")).order_by("id")
    holds = StockHolds.find_active_by_reference(session_key).select_related("quant__position").annotate(
        line_sku=KT(f"metadata__{CART_SOURCE_SKU_META}"), **_lot_facts("quant__batch"),
    ).annotate(line_pos=Subquery(item.values("id")[:1]), line_meta=Subquery(item.values("meta")[:1]), **_window_facts(channel_ref))
    room = SessionRoom(holds, channel_ref=channel_ref)
    if bucket is not None:
        bucket["room"] = room
    return room


def _lot_facts(ref: str) -> dict:
    """O que o lote do saldo diz dele, para ``SessionRoom._counts``. ``ref``: onde está o lote na linha lida."""
    from shopman.stockman.models import Batch

    lot = Batch.objects.filter(sku=OuterRef("sku"), ref=OuterRef(ref))
    facts = ("expiry_date", "production_date", "quality_grade_ref", "nonconformity_percent")
    return {f"lot_{fact}": Subquery(lot.values(fact)[:1]) for fact in facts}


def _window_facts(channel_ref: str | None) -> dict:
    """O que a vitrine do canal diz da linha e do item reservado: vem na consulta das reservas, sem outra."""
    from shopman.offerman.models import Listing, ListingItem

    window = Listing.objects.filter(ref=channel_ref, is_active=True)
    items = ListingItem.objects.filter(listing__in=window)
    return {"window": Exists(window)} | {
        f"window_{name}": Subquery(items.filter(product__sku=OuterRef(ref)).values("is_sellable")[:1])
        for name, ref in (("line", "line_sku"), ("item", "sku"))
    }


def _out_of_the_window(hold) -> bool:
    """A vitrine recusa a linha desta reserva? A régua de ``availability._listing_gate_decision``.

    A linha precisa estar na vitrine e à venda nela. O que vai dentro do pacote só recusa se estiver pausado.
    """
    line = hold.window_item if _line_of(hold) == hold.sku else hold.window_line
    return hold.window and (not line or hold.window_item is False)


def _line_of(hold) -> str:
    """A linha da sacola que criou a reserva: o próprio SKU, ou o do pacote."""
    from shopman.shop.services.availability import CART_SOURCE_SKU_META

    return str((hold.metadata or {}).get(CART_SOURCE_SKU_META) or hold.sku)


def _has_lot_price(hold) -> bool:
    """A linha tem preço de lote, e por isso não muda de dia? A régua de ``cart._is_lot_line``."""
    meta = hold.line_meta or {}
    by_lot = hold.quant is not None and hold.quant.batch and hold.quant.batch == meta.get("batch_ref")
    return (meta.get("_disc") or {}).get("type") == "lot_discount" or bool(by_lot and (hold.lot_nonconformity_percent or 0) > 0)


def _refilled(raw: dict, holds: Iterable, *, kept: bool) -> dict:
    """A leitura com estas reservas de volta. ``kept``: elas ficam de pé, e a margem só morde o que está livre."""
    if raw.get("is_paused"):
        return raw
    back = _by_stage(holds)
    free = _number(raw, "ready_physical") - _number(raw, "held_ready") - _number(raw, "safety_margin")
    coming = free + _number(raw.get("breakdown") or {}, "in_production")
    ready, working = back["ready"], back["ready"] + back["in_production"]
    available = max(free, _ZERO) + ready if kept else max(free + ready, _ZERO)
    expected = max(coming, _ZERO) + working if kept else max(coming + working, _ZERO)
    return _shaped(raw, available, expected, max(_number(raw, "planned") + back["planned"], _ZERO))


def _without(info: dict, qty: Decimal) -> dict:
    """A leitura depois que outra linha leva ``qty``: do pronto primeiro, e o que faltar sai da fornada."""
    if qty > info["total_promisable"]:
        return info  # aprovado sem saldo (``demand_ok``): a reserva é de demanda e não ocupa nada
    available, expected = info["available"], info["expected"]
    planned = info["planned"] - max(qty - expected, _ZERO)
    return _shaped(info, max(available - qty, _ZERO), max(expected - qty, _ZERO), planned)


def _shaped(raw: dict, available: Decimal, expected: Decimal, planned: Decimal) -> dict:
    policy = str(raw.get("availability_policy") or "")
    return raw | {
        "available": available, "total_available": available, "expected": expected, "planned": planned,
        "total_promisable": _policy_promisable_qty(policy, available=available, expected=expected, planned=planned),
    }


def _by_stage(holds: Iterable) -> dict[str, Decimal]:
    """As reservas pela etapa do saldo, como o Stockman o classifica na leitura."""
    out = {"ready": _ZERO, "in_production": _ZERO, "planned": _ZERO}
    for hold in holds:
        quant, stage = hold.quant, "ready"
        if quant is None or (quant.is_future and quant.batch != STARTED_BATCH):
            stage = "planned"
        elif quant.batch == STARTED_BATCH or not quant.position or (
            quant.position.kind == "process" or not quant.position.is_saleable
        ):
            stage = "in_production"
        out[stage] += hold.quantity
    return out


def _number(raw: dict, key: str) -> Decimal:
    return Decimal(str(raw.get(key) or 0))
