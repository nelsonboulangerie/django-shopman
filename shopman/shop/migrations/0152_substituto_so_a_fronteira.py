"""A regra de substituto guarda só a fronteira da casa (``must_match``) (#3766).

``prefer``, ``approximate``, ``price_band`` e ``cross_collection_when_empty`` saíram do esquema de
``suggestion.substitute``: nenhum código os lia, e a similaridade que eles prometiam já é do Offerman.
Tira as quatro chaves de toda regra ``suggestion.substitute``, inclusive a que o gestor editou (o valor
dele nunca mudou o resultado), e mantém o ``must_match`` e o resto como estão. Sem isso o próximo save
da regra no Admin recusaria as chaves que o esquema não conhece. A mudança entra na história da regra.
"""

from django.db import migrations
from django.utils import timezone

GONE = ("prefer", "approximate", "price_band", "cross_collection_when_empty")
# Cópia congelada do que a 0145 semeou, para o caminho de volta.
SEEDED = {
    "prefer": ["collection"],
    "approximate": ["peso_unidade_g"],
    "price_band": 0.30,
    "cross_collection_when_empty": True,
}
REASON = "Deploy (migração 0152): as chaves que nenhum código lia saíram do esquema da regra (#3766)."
REASON_BACK = "Volta da migração 0152: as chaves que tinham saído do esquema da regra voltam (#3766)."


def _record(apps, rule, reason):
    """Uma linha na história da regra, como o save do Admin deixaria."""
    History = apps.get_model("shop", "HistoricalRuleConfig")
    names = {f.attname for f in History._meta.concrete_fields}
    values = {f.attname: getattr(rule, f.attname) for f in rule._meta.concrete_fields if f.attname in names}
    History.objects.create(
        **values,
        history_date=timezone.now(),
        history_type="~",
        history_change_reason=reason,
    )


def _rewrite(apps, change, reason):
    from shopman.shop.rules.engine import forget_rules_cache

    RuleConfig = apps.get_model("shop", "RuleConfig")
    for rule in RuleConfig.objects.filter(ref="suggestion.substitute"):
        params = change(dict(rule.params or {}))
        if params == (rule.params or {}):
            continue
        rule.params = params
        # ``.update()`` não dispara o save do modelo (que valida) nem o post_save.
        RuleConfig.objects.filter(pk=rule.pk).update(params=params)
        _record(apps, rule, reason)
    forget_rules_cache()


def forwards(apps, schema_editor):
    _rewrite(apps, lambda params: {k: v for k, v in params.items() if k not in GONE}, REASON)


def backwards(apps, schema_editor):
    _rewrite(apps, lambda params: {**params, **{k: v for k, v in SEEDED.items() if k not in params}}, REASON_BACK)


class Migration(migrations.Migration):
    dependencies = [("shop", "0150_nota_do_pedido_no_documento_fiscal")]

    operations = [migrations.RunPython(forwards, backwards)]
