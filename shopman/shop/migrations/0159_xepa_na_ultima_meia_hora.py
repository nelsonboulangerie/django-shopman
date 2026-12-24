"""A Hora da Xepa passa para os últimos 30 minutos da casa aberta, das 16h30 às 17h (DEV-2026-1653).

Dono, 24/12/2026: "Pode mudar". A casa fecha às 17h, e a janela das 17h30 às 18h nunca valia.
Percentual, canal e nome não mudam. Só troca se a janela ainda for a antiga; o reverse é inerte.
"""

from django.core.cache import cache
from django.db import migrations, transaction

OLD, NEW = {"start": "17:30", "end": "18:00"}, {"start": "16:30", "end": "17:00"}
OLD_WORDS, NEW_WORDS = "17h30 às 18h", "16h30 às 17h"


def forwards(apps, schema_editor):
    RuleConfig = apps.get_model("shop", "RuleConfig")
    rule = RuleConfig.objects.filter(ref="happy_hour").first()
    if rule is None or {key: (rule.params or {}).get(key) for key in OLD} != OLD:
        return
    RuleConfig.objects.filter(pk=rule.pk).update(params={**rule.params, **NEW})
    # A migração não passa pelo sinal que limpa o cache das regras, que vale uma hora.
    # Depois do commit: antes dele, uma venda no meio guardaria de novo a janela antiga.
    transaction.on_commit(lambda: cache.delete("shopman_rules"))
    # A resposta que cita a Xepa troca só o horário; o resto do texto da casa fica.
    FAQEntry = apps.get_model("shop", "FAQEntry")
    for entry in FAQEntry.objects.filter(answer__icontains="xepa", answer__contains=OLD_WORDS):
        FAQEntry.objects.filter(pk=entry.pk).update(answer=entry.answer.replace(OLD_WORDS, NEW_WORDS))


class Migration(migrations.Migration):
    dependencies = [("shop", "0158_ficha_em_peca")]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
