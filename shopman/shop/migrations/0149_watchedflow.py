"""A hora do último movimento de cada fluxo vigiado (DEV-2026-265, #3960)."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("shop", "0148_motivos_de_rendimento_no_catalogo")]

    operations = [
        migrations.CreateModel(
            name="WatchedFlow",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ref", models.CharField(max_length=80, unique=True, verbose_name="fluxo")),
                ("last_seen_at", models.DateTimeField(verbose_name="último movimento")),
            ],
            options={
                "verbose_name": "fluxo vigiado",
                "verbose_name_plural": "fluxos vigiados",
                "ordering": ("ref",),
            },
        ),
    ]
