"""Quanto ESTA sacola pode pedir de um item num dia: uma conta só, para toda tela e todo canal.

A leitura do Stockman é a de todo mundo e já desconta as reservas desta sacola. Aqui a
parte dela volta, do jeito que a sacola faz de verdade:

- **no dia da sacola**, a quantidade muda por diferença (``availability.reconcile``): a
  linha fica com o que já segura e pede só o que falta. Volta a reserva da PRÓPRIA linha;
  a de outra linha (o pão que o pacote leva) segue presa;
- **em outro dia**, a sacola inteira solta tudo e refaz (``cart.change_cart_day``). Volta
  toda reserva dela que ocupa o que vale naquele dia, e sai o que as outras linhas levam
  junto para ele. A linha que não cabe lá não conta: a troca a nomeia e segue sem ela.

A conta é feita antes da margem de segurança, que é uma só: somar a reserva a um saldo já
cortado em zero promete a mais. Pacote não tem saldo próprio: a pergunta é feita a cada
componente, em nome da linha do pacote (``line``).
Só lê; pausa, política e teto continuam sendo do Stockman (``decision_from_availability``).
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date, timedelta
from decimal import Decimal
from functools import cached_property
from types import SimpleNamespace

from django.db.models import OuterRef, Subquery

from shopman.shop import request_memo
from shopman.shop.policies.promise_expiry_margin import expiry_margin_for_target

_ZERO = Decimal("0")


class SessionRoom:
    """As reservas vivas de uma sacola, prontas para voltar a uma leitura de estoque."""

    def __init__(self, holds: Iterable, *, channel_ref: str | None) -> None:
        self._channel_ref = channel_ref
        self._by_sku: dict[str, list] = {}
        for hold in holds:
            self._by_sku.setdefault(hold.sku, []).append(hold)
        dated = [h.target_date for own in self._by_sku.values() for h in own if h.quant_id and h.target_date]
        #: O dia da sacola pelas reservas dela, a mesma régua de ``cart._cart_date``.
        self.day: date | None = min(dated, default=None)

    def holds(self, skus: Iterable[str]) -> bool:
        return any(sku in self._by_sku for sku in skus)

    def line_qty(self, sku: str, *, on: date | None = None) -> Decimal:
        """Quanto a linha ``sku`` segura do próprio SKU; com ``on``, só o reservado para o dia."""
        return sum(
            (h.quantity for h in self._by_sku.get(sku, ()) if _line_of(h) == sku and on in (None, h.target_date)), _ZERO,
        )

    def reading(self, raw: dict | None, *, sku: str, on: date, line: str = "", keep: bool = False) -> dict | None:
        """``raw`` (Stockman, ``sku`` no dia ``on``) como a linha ``line`` desta sacola pode pedir.

        ``keep``: ninguém escolheu dia, então a sacola fica no dela, e o teto nunca é
        menor do que a linha já segura.
        """
        from shopman.stockman.services.availability import _policy_promisable_qty

        own = self._by_sku.get(sku)
        if raw is None or not own or raw.get("is_paused"):
            return raw
        line = line or sku
        ready = _number(raw, "ready_physical") - _number(raw, "held_ready") - _number(raw, "safety_margin")
        in_production = _number(raw.get("breakdown") or {}, "in_production")
        planned = _number(raw, "planned")
        others: dict[str, Decimal] = {}
        if on == self.day:
            back = _by_stage(h for h in own if _line_of(h) == line)
            available = max(ready, _ZERO) + back["ready"]
            expected = max(ready + in_production, _ZERO) + back["ready"] + back["in_production"]
        else:
            back = _by_stage(h for h in own if self._serves(h, on))
            available = max(ready + back["ready"], _ZERO)
            expected = max(ready + in_production + back["ready"] + back["in_production"], _ZERO)
            for hold in own:
                if hold.quant_id and _line_of(hold) != line:
                    others[_line_of(hold)] = others.get(_line_of(hold), _ZERO) + hold.quantity
        planned += back["planned"]
        policy = str(raw.get("availability_policy") or "")
        total = _policy_promisable_qty(policy, available=available, expected=expected, planned=planned)
        for taken in others.values():
            if taken <= total:  # sai do pronto primeiro, e o que faltar sai da fornada
                planned -= max(taken - expected, _ZERO)
                available, expected = max(available - taken, _ZERO), max(expected - taken, _ZERO)
                total = _policy_promisable_qty(policy, available=available, expected=expected, planned=planned)
        if keep:
            total = max(total, sum((h.quantity for h in own if _line_of(h) == line), _ZERO))
        return raw | {
            "available": available,
            "total_available": available,
            "expected": expected,
            "planned": planned,
            "total_promisable": total,
        }

    @cached_property
    def _expiry_margin_days(self) -> int:
        return request_memo.channel_config(self._channel_ref).stock.expiry_margin_days if self._channel_ref else 0

    @cached_property
    def _shelf_life(self) -> dict[str, int | None]:
        """Validade em dias dos SKUs reservados: uma leitura, só quando a pergunta é de outro dia."""
        from shopman.stockman.adapters.sku_validation import get_sku_validator

        infos = get_sku_validator().get_sku_infos(sorted(self._by_sku))
        return {sku: getattr(info, "shelflife_days", None) for sku, info in infos.items()}

    def _serves(self, hold, on: date) -> bool:
        """O saldo que a reserva ocupa vale no dia ``on``? As réguas de data da leitura do Stockman.

        Posição e qualidade não mudam com o dia: a reserva nasceu no recorte deste canal.
        """
        from shopman.stockman.services.scope import STARTED_BATCH
        from shopman.stockman.shelflife import is_valid_for_date

        quant = hold.quant
        if quant is None or (quant.position_id is None and not quant.is_future and quant.batch != STARTED_BATCH):
            return False  # demanda sem lote, ou plano que venceu sem sair: a leitura não conta esse saldo
        margin = expiry_margin_for_target(self._expiry_margin_days, on)
        if hold.lot_expiry_date is not None and hold.lot_expiry_date < on + timedelta(days=margin):
            return False
        product = SimpleNamespace(sku=hold.sku, shelf_life_days=self._shelf_life.get(hold.sku))
        return is_valid_for_date(
            quant, product, on, margin_days=margin, lot_production_date=hold.lot_production_date,
        )


def session_room(session_key: str, *, channel_ref: str | None = None) -> SessionRoom:
    """As reservas da sacola ``session_key``, de qualquer canal: uma consulta, uma vez por request de leitura."""
    if not session_key:
        return SessionRoom((), channel_ref=channel_ref)
    from shopman.stockman import StockHolds
    from shopman.stockman.models import Batch

    bucket = request_memo.stock_bucket(("session_room", session_key, channel_ref))
    if bucket is not None and "room" in bucket:
        return bucket["room"]
    lot = Batch.objects.filter(sku=OuterRef("sku"), ref=OuterRef("quant__batch"))
    room = SessionRoom(
        StockHolds.find_active_by_reference(session_key).select_related("quant__position").annotate(
            lot_expiry_date=Subquery(lot.values("expiry_date")[:1]),
            lot_production_date=Subquery(lot.values("production_date")[:1]),
        ),
        channel_ref=channel_ref,
    )
    if bucket is not None:
        bucket["room"] = room
    return room


def _line_of(hold) -> str:
    """A linha da sacola que criou a reserva: o próprio SKU, ou o do pacote."""
    from shopman.shop.services.availability import CART_SOURCE_SKU_META

    return str((hold.metadata or {}).get(CART_SOURCE_SKU_META) or hold.sku)


def _by_stage(holds: Iterable) -> dict[str, Decimal]:
    """As reservas pela etapa do saldo, como o Stockman o classifica na leitura."""
    from shopman.stockman.services.scope import STARTED_BATCH

    out = {"ready": _ZERO, "in_production": _ZERO, "planned": _ZERO}
    for hold in holds:
        quant = hold.quant
        if quant is None or (quant.is_future and quant.batch != STARTED_BATCH):
            stage = "planned"
        elif quant.batch == STARTED_BATCH or quant.position is None or (
            quant.position.kind == "process" or not quant.position.is_saleable
        ):
            stage = "in_production"
        else:
            stage = "ready"
        out[stage] += hold.quantity
    return out


def _number(raw: dict, key: str) -> Decimal:
    return Decimal(str(raw.get(key) or 0))
