# A linha gravada passa a dizer por qual definição de venda foi calculada. O padrão mora no
# banco: o worker da versão anterior, ainda vivo durante o deploy, grava sem a coluna.

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("backstage", "0133_kdsticket_known_notes")]

    operations = [
        migrations.AddField(
            model_name="dailysalesfact",
            name="definition",
            field=models.PositiveSmallIntegerField(
                db_default=1,
                default=1,
                help_text="A definição de venda pela qual o dia foi calculado (``bi.daily_series.DEFINITION``).",
                verbose_name="versão da definição",
            ),
        ),
    ]
