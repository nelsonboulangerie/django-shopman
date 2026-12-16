"""NFC-e em contingência que a SEFAZ ainda não autorizou (L11 do PDV, DEV-2026-1270).

Com a SEFAZ fora do ar e a contingência offline automática ligada na conta, a Focus
devolve a NFC-e ``autorizado`` com ``contingencia_offline: true`` e
``contingencia_offline_efetivada: false``: a chave existe, a bobina sai como
contingência (DEV-2026-1243) e a Focus transmite a nota depois, pela mesma referência.
A nota só vale com essa autorização posterior, e a SEFAZ-PR dá 24 h da emissão para
ela (NPF 100/2014, item 3.5). Nenhum webhook avisa se a efetivação falhar: quem fica
sabendo é a conferência daqui.

- :func:`mark_pending`: a emissão (ou a adoção por consulta) gravou uma nota nesse
  estado. A pendência vai para ``Order.data["nfce_contingency"]`` e a conferência
  (``fiscal.confirm_contingency``) entra na fila.
- :func:`settle`: a consulta pela mesma referência diz que a nota efetivou. A pendência
  sai e o aviso fecha.
- :func:`alert_if_overdue`: passou do corte do dia da emissão (padrão 20h,
  ``Shop.defaults["fiscal"]["contingency_cutoff"]``) e a nota segue sem autorização.
- :func:`alert_refused`: a consulta respondeu que a nota não foi autorizada.

O ``FiscalDocument`` do fiscalman não muda: ele grava a nota pela chave, que a
contingência já tem (D-037). O estado da efetivação é do orquestrador.
"""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)

#: ``FiscalDocumentResult.status`` da nota em contingência ainda não efetivada. O
#: adapter que lê a contingência do provedor o devolve com ``success=True``: a nota
#: existe e tem chave, falta a autorização da SEFAZ.
PENDING_STATUS = "contingency"

#: Chave em ``Order.data``. Ver docs/reference/data-schemas.md.
PENDING_KEY = "nfce_contingency"

#: Tipo do aviso (``OperatorAlert.TYPE_CHOICES``).
ALERT_TYPE = "fiscal_contingency_unconfirmed"

#: Chave em ``Shop.defaults["fiscal"]``: o horário de corte, ``"HH:MM"``.
CUTOFF_KEY = "contingency_cutoff"
DEFAULT_CUTOFF = time(20, 0)

#: Prazo da SEFAZ-PR para a nota em contingência ser autorizada, contado da emissão.
LEGAL_WINDOW = timedelta(hours=24)


def is_pending_result(result) -> bool:
    """O provedor devolveu a nota em contingência, ainda sem a autorização da SEFAZ?"""
    return bool(result.success and result.status == PENDING_STATUS)


def pending(order) -> dict | None:
    """A pendência do pedido, ou ``None`` quando não há nota esperando a SEFAZ."""
    value = (order.data or {}).get(PENDING_KEY)
    return value if isinstance(value, dict) and value.get("since") else None


def mark_pending(order) -> None:
    """Guarda a pendência e põe a conferência na fila (uma viva por pedido)."""
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop import directives

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        data = dict(locked.data or {})
        if not isinstance(data.get(PENDING_KEY), dict):
            data[PENDING_KEY] = {"since": timezone.now().isoformat()}
            locked.data = data
            locked.save(update_fields=["data", "updated_at"])
        order.data = data
        directives.create_deduped(
            directives.FISCAL_CONFIRM_CONTINGENCY,
            payload={"order_ref": order.ref},
            dedupe_key=f"{directives.FISCAL_CONFIRM_CONTINGENCY}:{order.ref}",
        )
    logger.warning("fiscal.contingency: NFC-e em contingência, conferindo até a SEFAZ autorizar order=%s", order.ref)


def settle(order) -> None:
    """A nota efetivou: a pendência sai do pedido e o aviso fecha.

    O protocolo e a hora da autorização posterior não vão ao ``FiscalDocument``:
    ``fiscalman.record_authorized`` não reescreve a linha que já tem a chave, e
    completá-la é mudança no Core (#5272).
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.adapters import alert as alert_adapter

    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        data = dict(locked.data or {})
        if data.pop(PENDING_KEY, None) is not None:
            locked.data = data
            locked.save(update_fields=["data", "updated_at"])
        order.data = data
    alert_adapter.resolve(ALERT_TYPE, order_ref=order.ref, actor="nfce-contingency-confirmed")
    logger.info("fiscal.contingency: NFC-e em contingência autorizada pela SEFAZ order=%s", order.ref)


def cutoff_time() -> time:
    """O horário de corte da loja. Ausente ou ilegível vale o padrão (20h)."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    defaults = shop.defaults if shop is not None and isinstance(shop.defaults, dict) else {}
    fiscal = defaults.get("fiscal") if isinstance(defaults.get("fiscal"), dict) else {}
    raw = fiscal.get(CUTOFF_KEY)
    if raw in (None, ""):
        return DEFAULT_CUTOFF
    try:
        hour, minute = (int(part) for part in str(raw).split(":"))
        return time(hour, minute)
    except (TypeError, ValueError):
        logger.warning("fiscal.contingency: corte ilegível %r em Shop.defaults; usando 20h", raw)
        return DEFAULT_CUTOFF


def _since(entry: dict) -> datetime:
    parsed = datetime.fromisoformat(str(entry["since"]))
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def cutoff_for(entry: dict) -> datetime:
    """O corte do mesmo dia da emissão, no fuso da loja."""
    since = timezone.localtime(_since(entry))
    cutoff = cutoff_time()
    return since.replace(hour=cutoff.hour, minute=cutoff.minute, second=0, microsecond=0)


def _moment(value: datetime) -> str:
    local = timezone.localtime(value)
    return f"{local:%d/%m} às {local:%H:%M}"


def _alert(order, *, message: str, dedupe: str) -> None:
    from shopman.shop.services.observability import create_operator_alert

    create_operator_alert(
        type="fiscal_contingency_unconfirmed",
        severity="critical",
        order_ref=order.ref,
        message=message,
        dedupe_key=f"{ALERT_TYPE}:{dedupe}:{order.ref}",
    )


def alert_if_overdue(order, entry: dict) -> bool:
    """Passou do corte e a nota segue sem autorização: o gerente é avisado (uma vez)."""
    if timezone.now() < cutoff_for(entry):
        return False
    since = _since(entry)
    _alert(
        order,
        dedupe="overdue",
        message=(
            f"A NFC-e do pedido {order.ref} saiu em contingência em {_moment(since)} e a SEFAZ "
            "ainda não a autorizou. A Focus envia de novo sozinha quando a SEFAZ responde. "
            "Confira a nota no painel da Focus NFe; se ela não for autorizada até "
            f"{_moment(since + LEGAL_WINDOW)}, chame o contador: depois disso a SEFAZ pode recusar a nota."
        ),
    )
    return True


def alert_refused(order, entry: dict, reason: str | None) -> None:
    """A consulta respondeu que a nota não foi autorizada: a venda está sem nota válida.

    O aviso do corte, se aberto, dá lugar a este: um aviso aberto por nota.
    """
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_matching(
        ALERT_TYPE, message_contains=f"{ALERT_TYPE}:overdue:{order.ref}", actor="nfce-contingency-refused",
        order_ref=order.ref,
    )
    since = _since(entry)
    detail = f" ({reason.strip()})" if reason and reason.strip() else ""
    _alert(
        order,
        dedupe="refused",
        message=(
            f"A SEFAZ não autorizou a NFC-e do pedido {order.ref}, emitida em contingência em "
            f"{_moment(since)}{detail}. A venda está sem nota válida. Chame o contador ainda hoje: "
            f"o prazo para regularizar acaba em {_moment(since + LEGAL_WINDOW)}."
        ),
    )


def alert_open(order) -> bool:
    """Já há aviso aberto da contingência deste pedido?"""
    from shopman.shop.adapters import alert as alert_adapter

    return alert_adapter.recent_exists(ALERT_TYPE, timezone.now(), order_ref=order.ref)
