"""O corte da Concierge (O7, D-045): o turno é só o do motor, e a decisão em sombra (N5) sai."""

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("shop", "0146_tela_inicial_se_chama_shopman")]

    operations = [
        migrations.RemoveField(model_name="shop", name="conversational_shadow_enabled"),
    ]
