"""O substituto é da mesma natureza do item que faltou: pão por pão, nunca bebida por pão (D-043, #3766).

A fronteira de ``suggestion.substitute`` cortava só o sabor, e um suco saiu como alternativa a um
pão na Concierge (replay de 30/11). ``natureza`` entra no ``must_match``, como no descritor da
Instância. Muda só a regra ainda igual à semeada: se o gestor mexeu nos params, a decisão é dele e
o deploy não a desfaz.
"""

from django.db import migrations

# Cópias congeladas: a migração representa um momento do banco.
SEEDED = {
    "must_match": ["sabor"],
    "prefer": ["collection"],
    "approximate": ["peso_unidade_g"],
    "price_band": 0.30,
    "cross_collection_when_empty": True,
}
WITH_NATURE = {**SEEDED, "must_match": ["sabor", "natureza"]}


def _move(apps, before, after):
    from shopman.shop.rules.engine import forget_rules_cache

    RuleConfig = apps.get_model("shop", "RuleConfig")
    RuleConfig.objects.filter(ref="suggestion.substitute", params=before).update(params=after)
    # ``.update()`` não dispara post_save: o cache das regras se esquece aqui.
    forget_rules_cache()


def forwards(apps, schema_editor):
    _move(apps, SEEDED, WITH_NATURE)


def backwards(apps, schema_editor):
    _move(apps, WITH_NATURE, SEEDED)


class Migration(migrations.Migration):
    dependencies = [("shop", "0144_login_celular_resposta_sem_botao")]

    operations = [migrations.RunPython(forwards, backwards)]
