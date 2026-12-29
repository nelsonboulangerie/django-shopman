"""O chamado da fila de espera diz até quando confirmar (dono, 29/12/2026).

O seed já lê o texto novo de ``notification_copy.py``; esta migração o leva ao banco que já
existe, só na linha que ainda tem o texto padrão. O personalizado no Admin fica como está.
"""

from django.db import migrations
from django.db.models import F

BEFORE = "Oi{customer_name_greeting}! A fornada que você esperava ficou pronta. Confirme seu pedido *{order_ref_short}* para garantir a sua vaga: {tracking_url}"
AFTER = "Oi{customer_name_greeting}! A fornada que você esperava ficou pronta. Confirme seu pedido *{order_ref_short}*{waitlist_deadline_note} para garantir a sua vaga: {tracking_url}"
TEXTS = [("waitlist_available", *["Chegou a sua vez: confirme o pedido {order_ref_short}"] * 2, BEFORE, AFTER)]


def _swap(apps, source: str, target: str) -> None:
    apps.get_model("shop", "NotificationTemplate").objects.filter(event="waitlist_available", body=source).update(
        body=target, version=F("version") + 1,
    )


def forwards(apps, schema_editor):
    _swap(apps, BEFORE, AFTER)


def backwards(apps, schema_editor):
    _swap(apps, AFTER, BEFORE)


class Migration(migrations.Migration):
    dependencies = [("shop", "0161_carimbo_da_transacao")]
    operations = [migrations.RunPython(forwards, backwards)]
