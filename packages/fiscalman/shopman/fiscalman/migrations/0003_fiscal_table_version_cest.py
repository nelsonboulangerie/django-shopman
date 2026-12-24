"""A tabela do CEST também chega sem deploy: só a lista de escolhas muda, nenhuma coluna."""

from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [("fiscalman", "0002_fiscal_table_version")]

    operations = [
        migrations.AlterField(
            model_name="fiscaltableversion",
            name="table",
            field=models.CharField(
                choices=[("ncm", "NCM (Siscomex)"), ("cest", "CEST (CONFAZ)")], max_length=16, verbose_name="tabela"),
        ),
    ]
