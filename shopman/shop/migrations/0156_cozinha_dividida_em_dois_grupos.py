"""O grupo "Cozinha" vira dois: "Produção" e "Cozinha" (decisão do dono, 21/12/2026, #5579).

Antes, um grupo só, "Cozinha", dava o lote, a ficha e o estoque (o que é da
Produção, que faz os pães) e também o KDS. Agora o descritor declara "Produção"
(lote, ficha, estoque) e estreita "Cozinha" ao KDS (preparo, lanches, cafés).

Quem dá as permissões é o descritor, pelo ``setup_groups``, que o release roda
logo depois do ``migrate``. Ele não move gente: cria o grupo novo vazio e deixa
as pessoas onde estão. Esta migração faz só isso, e uma vez: quem está no grupo
antigo entra também em "Produção", e ninguém perde acesso. O ajuste fino de quem
fica só num dos dois é feito depois, no Admin.

O grupo antigo se reconhece pela forma dele: "Cozinha" que ainda dá
``backstage.operate_production``. Banco novo (sem grupo) e banco que o release já
estreitou passam sem mudança, então ninguém que só tinha o KDS ganha a Produção.
Idempotente. O reverse é inerte: não há como saber quem foi posto à mão depois.
"""

from django.conf import settings
from django.db import migrations

OLD_GROUP = "Cozinha"
NEW_GROUP = "Produção"


def forwards(apps, schema_editor):
    Group = apps.get_model("auth", "Group")
    User = apps.get_model(*settings.AUTH_USER_MODEL.split("."))
    old = Group.objects.filter(
        name=OLD_GROUP,
        permissions__content_type__app_label="backstage",
        permissions__codename="operate_production",
    ).first()
    if old is None:
        return
    members = list(User.objects.filter(groups=old))
    if not members:
        return
    new, _created = Group.objects.get_or_create(name=NEW_GROUP)
    for user in members:
        user.groups.add(new)


class Migration(migrations.Migration):
    dependencies = [
        ("shop", "0155_alter_campaign_trigger"),
        ("auth", "0012_alter_user_first_name_max_length"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
