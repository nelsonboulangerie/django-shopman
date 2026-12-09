"""As vendas guardadas nos dispositivos do caixa (DEV-2026-298, #3758): cada dispositivo declara a
fila dele em ``Workstation.metadata["offline_queue"][<TrustedDevice.pk>]`` (``data-schemas.md``), e o
fechamento feito por OUTRO dispositivo nomeia cada venda (``pos.close_pendencies``). ``revision`` só
cresce por dispositivo: a lista velha que chega depois da nova não muda nada (``stale``).
"""

from __future__ import annotations

from datetime import UTC, datetime

from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

METADATA_KEY = "offline_queue"
STATUSES = ("pending", "conflict")


class OfflineQueueInvalid(ValueError):
    """Lista recusada: ``field`` diz o que corrigir (``sales`` ou ``revision``)."""

    def __init__(self, message: str, *, field: str = "sales"):
        super().__init__(message)
        self.field = field


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _aware(value) -> datetime | None:
    parsed = parse_datetime(value) if isinstance(value, str) else None
    return parsed if parsed is not None and not timezone.is_naive(parsed) else None


def normalize(payload) -> tuple[int, list[dict]]:
    """Valida o corpo. Recusa em vez de adivinhar; chave desconhecida não se grava."""
    if not isinstance(payload, dict):
        raise OfflineQueueInvalid("A fila do dispositivo precisa vir como objeto com revision e sales.")
    revision, sales = payload.get("revision"), payload.get("sales")
    if not _is_int(revision) or revision < 0:
        raise OfflineQueueInvalid("A revision precisa ser um número inteiro, zero ou mais.", field="revision")
    if not isinstance(sales, list) or len(sales) > 100:
        raise OfflineQueueInvalid("As vendas guardadas vêm numa lista de até 100.")
    out: list[dict] = []
    for sale in sales:
        sale_id = sale.get("id").strip() if isinstance(sale, dict) and isinstance(sale.get("id"), str) else ""
        if not (
            1 <= len(sale_id) <= 120 and sale_id not in {row["id"] for row in out}
            and _is_int(sale.get("total_q")) and sale["total_q"] >= 0
            and _aware(sale.get("captured_at")) and sale.get("status") in STATUSES
        ):
            raise OfflineQueueInvalid(
                f"A venda guardada {len(out) + 1} da lista está inválida: cada uma tem id só seu (1 a 120 "
                "caracteres), total em centavos, hora ISO 8601 com fuso e status pendente ou recusada."
            )
        out.append({"id": sale_id, **{key: sale[key] for key in ("total_q", "captured_at", "status")}})
    return revision, out


def save(workstation_ref: str, device_id: str, payload) -> dict | None:
    """Troca a entrada do dispositivo pela lista mais nova: ``{count, stale, revision}``, ou ``None`` sem caixa."""
    from shopman.backstage.models import Workstation

    revision, sales = normalize(payload)
    with transaction.atomic():
        workstation = (
            Workstation.objects.select_for_update()
            .filter(ref=str(workstation_ref or "").strip(), is_active=True, terminal__isnull=False)
            .first()
        )
        if workstation is None or not device_id:
            return None
        metadata = dict(workstation.metadata) if isinstance(workstation.metadata, dict) else {}
        queue = dict(metadata[METADATA_KEY]) if isinstance(metadata.get(METADATA_KEY), dict) else {}
        current = queue.get(device_id) if isinstance(queue.get(device_id), dict) else {}
        if _is_int(current.get("revision")) and revision <= current["revision"]:
            return {"count": len(current.get("sales") or []), "stale": True, "revision": current["revision"]}
        queue[device_id] = {"reported_at": timezone.now().isoformat(), "revision": revision, "sales": sales}
        workstation.metadata = {**metadata, METADATA_KEY: queue}
        workstation.save(update_fields=["metadata", "updated_at"])
    return {"count": len(sales), "stale": False, "revision": revision}


def unsent_sales(shift) -> list[dict]:
    """As vendas guardadas nos dispositivos que ainda valem como estação do caixa e que ainda não são
    pedido no canal dele (pelo ``client_request_id``), na ordem da cobrança. Sem entrada: uma consulta."""
    from django.db.models import Q
    from shopman.doorman.models import SubjectType, TrustedDevice
    from shopman.orderman.models import Order

    from shopman.backstage.models import Workstation

    terminal = shift.terminal
    metadata = Workstation.objects.filter(ref=terminal.ref).values_list("metadata", flat=True).first()
    queue = metadata.get(METADATA_KEY) if isinstance(metadata, dict) else None
    declared = {
        str(device_id): [sale for sale in entry["sales"] if isinstance(sale, dict) and sale.get("id")]
        for device_id, entry in (queue.items() if isinstance(queue, dict) else [])
        if isinstance(entry, dict) and isinstance(entry.get("sales"), list) and entry["sales"]
    }
    if not declared:
        return []
    labels = {
        str(device.pk): str(device.label or "").strip()
        for device in TrustedDevice.active_for(SubjectType.STATION, terminal.ref)
        if str(device.pk) in declared and device.is_valid
    }
    rows = [
        {**sale, "device_id": pk, "device_label": labels[pk]}
        for pk, sales in declared.items() if pk in labels for sale in sales
    ]
    ids = {str(row["id"]) for row in rows}
    arrived: set[str] = set()
    if ids:
        for data in (
            Order.objects.filter(channel_ref=terminal.channel_ref)
            .filter(Q(data__client_request_id__in=ids) | Q(data__pos__client_request_id__in=ids))
            .values_list("data", flat=True)
        ):
            pos = data.get("pos") if isinstance(data.get("pos"), dict) else {}
            arrived |= {str(data.get("client_request_id") or ""), str(pos.get("client_request_id") or "")}
    oldest = datetime.min.replace(tzinfo=UTC)
    return sorted(
        (row for row in rows if str(row["id"]) not in arrived),
        key=lambda row: (_aware(row.get("captured_at")) or oldest, str(row["id"])),
    )
