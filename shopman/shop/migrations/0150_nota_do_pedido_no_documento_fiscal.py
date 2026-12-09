"""A nota gravada só no espelho ganha o documento fiscal (#3448, DEV-2026-279).

Antes do ``fiscalman.FiscalDocument`` (D-037, #3460) a nota de um pedido morava
só nas chaves ``nfce_*`` do ``Order.data``. Nenhuma migração a copiou, e os
leitores passam a perguntar ao documento: sem esta cópia, a nota de um pedido
antigo sumiria do Gestor, da DANFE e do acompanhamento (K2).

Para cada pedido com chave de 44 dígitos no espelho e sem documento com chave:
sem documento, cria; com o ``pending`` que nunca recebeu chave, completa esse
mesmo. Chave que já é de documento de outra referência para a migração sem
gravar nada: duas notas com a mesma chave é fato que uma pessoa precisa ver,
e seguir em frente esconderia a nota de um dos pedidos. Nada do ``Order.data``
se apaga.
"""

from __future__ import annotations

from django.db import migrations, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

ACCESS_KEY_LENGTH = 44


def _digits(raw) -> str:
    return "".join(ch for ch in str(raw or "") if ch.isdigit())


def _int(raw):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _moment(raw):
    parsed = parse_datetime(str(raw)) if raw else None
    if parsed is None:
        return None
    return parsed if timezone.is_aware(parsed) else timezone.make_aware(parsed)


def _fields(data: dict, access_key: str) -> dict:
    # A DANFE já lia ``nfce_status`` "cancelado", "cancelada" e "cancelled" como nota cancelada.
    status = str(data.get("nfce_status") or "").lower()
    cancelled = bool(data.get("nfce_cancelled")) or status in ("cancelado", "cancelada", "cancelled")
    return {
        "status": "cancelled" if cancelled else "authorized",
        "access_key": access_key,
        "number": _int(data.get("nfce_number")),
        "series": _int(data.get("nfce_series")),
        "protocol_number": str(data.get("nfce_protocol") or "")[:32],
        "authorized_at": _moment(data.get("nfce_authorized_at")),
        "xml_url": str(data.get("nfce_xml_url") or "")[:500],
        "danfe_url": str(data.get("nfce_danfe_url") or "")[:500],
        "qrcode_url": str(data.get("nfce_qrcode_url") or "")[:500],
        "cancellation_protocol": str(data.get("nfce_cancellation_protocol") or "")[:32] if cancelled else "",
    }


def copy_notes(apps, schema_editor):
    Order = apps.get_model("orderman", "Order")
    FiscalDocument = apps.get_model("fiscalman", "FiscalDocument")

    owners = dict(
        FiscalDocument.objects.filter(kind="nfce").exclude(access_key="").values_list("access_key", "reference")
    )
    conflicts = []
    with transaction.atomic():
        for ref, data in Order.objects.filter(data__has_key="nfce_access_key").values_list("ref", "data").iterator():
            data = data or {}
            access_key = _digits(data.get("nfce_access_key"))
            if len(access_key) != ACCESS_KEY_LENGTH:
                continue
            document = FiscalDocument.objects.filter(kind="nfce", reference=ref).first()
            if document is not None and document.access_key:
                continue
            owner = owners.get(access_key)
            if owner is not None and owner != ref:
                conflicts.append(f"{ref} (chave {access_key}, já do pedido {owner})")
                continue
            fields = _fields(data, access_key)
            if document is None:
                FiscalDocument.objects.create(kind="nfce", reference=ref, **fields)
            else:
                for name, value in fields.items():
                    setattr(document, name, value)
                document.save()
            owners[access_key] = ref
        if conflicts:
            raise RuntimeError(
                "A nota destes pedidos tem a chave de outro pedido; nada foi gravado. "
                "Confira cada um antes de migrar: " + "; ".join(conflicts)
            )


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0151_realtime_sem_payment_poll"),
        ("fiscalman", "0001_initial"),
        ("orderman", "0008_order_customer_ref_index"),
    ]

    operations = [
        migrations.RunPython(copy_notes, migrations.RunPython.noop),
    ]
