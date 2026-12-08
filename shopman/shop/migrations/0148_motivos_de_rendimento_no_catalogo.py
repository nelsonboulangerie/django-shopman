"""Os motivos de rendeu menos e de rendeu mais nascem no catálogo (#3395).

Eram constantes da tela de Finalização. Passam a ser linhas do mesmo catálogo dos
motivos de perda (`QualityDefect`), editáveis no mesmo lugar do Admin: o tipo diz onde
o motivo aparece, e a unidade diz se a frase serve a peça ou ao peso. Data migration,
como a 0013: o chão não pode depender do seed.
"""

from django.db import migrations, models

# (ref, label, kind, measure, position)
YIELD_REASONS = (
    ("yield_short_bigger_pieces", "Peças maiores que o padrão", "yield_shortfall", "count", 110),
    ("yield_short_dough_lost", "Massa perdida antes do forno", "yield_shortfall", "count", 120),
    ("yield_short_less_dough", "Receita feita com menos massa", "yield_shortfall", "count", 130),
    ("yield_short_left_in_bowl", "Ficou na bacia e no batedor", "yield_shortfall", "measured", 110),
    ("yield_short_evaporated_more", "Evaporou mais no cozimento", "yield_shortfall", "measured", 120),
    ("yield_short_less_input", "Receita feita com menos insumo", "yield_shortfall", "measured", 130),
    ("yield_over_smaller_pieces", "Peças menores que o padrão", "yield_overshoot", "count", 110),
    ("yield_over_leftover_dough", "Sobra de massa aproveitada", "yield_overshoot", "count", 120),
    ("yield_over_more_dough", "Receita feita com mais massa", "yield_overshoot", "count", 130),
    ("yield_over_evaporated_less", "Evaporou menos no cozimento", "yield_overshoot", "measured", 110),
    ("yield_over_leftover_used", "Sobra aproveitada no preparo", "yield_overshoot", "measured", 120),
    ("yield_over_more_input", "Receita feita com mais insumo", "yield_overshoot", "measured", 130),
)


def seed_yield_reasons(apps, schema_editor):
    QualityDefect = apps.get_model("shop", "QualityDefect")
    for ref, label, kind, measure, position in YIELD_REASONS:
        QualityDefect.objects.update_or_create(
            ref=ref,
            defaults={
                "label": label,
                "kind": kind,
                "measure": measure,
                "position": position,
                "forces_discard": False,
                "is_active": True,
            },
        )


class Migration(migrations.Migration):
    dependencies = [("shop", "0147_sem_decisao_em_sombra")]

    operations = [
        migrations.AddField(
            model_name="qualitydefect",
            name="kind",
            field=models.CharField(
                choices=[("loss", "perda"), ("yield_shortfall", "rendeu menos"), ("yield_overshoot", "rendeu mais")],
                default="loss",
                help_text="Perda é o motivo da perda e do desconto na Finalização. Rendeu menos e rendeu mais são os motivos da diferença para o previsto.",
                max_length=16,
                verbose_name="onde aparece",
            ),
        ),
        migrations.AddField(
            model_name="qualitydefect",
            name="measure",
            field=models.CharField(
                choices=[("any", "qualquer unidade"), ("count", "peças"), ("measured", "peso ou volume")],
                default="any",
                help_text="Só para rendeu menos e rendeu mais: a frase muda entre peça e peso.",
                max_length=8,
                verbose_name="unidade do lote",
            ),
        ),
        migrations.RunPython(seed_yield_reasons, migrations.RunPython.noop),
    ]
