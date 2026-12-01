"""O login começado no celular entra na aba de origem (DEV-2026-112).

No iPhone o botão da resposta abre o navegador embutido do WhatsApp, e a loja entrava lá,
nunca no Safari, no Chrome ou no app instalado onde a pessoa estava. Agora a mensagem que
chega já libera a aba de origem, e a resposta do celular ganha texto próprio
(``access_link_site_phone``): "Volte à loja, você já entrou". A espera do celular na tela
de entrada pede para voltar a ela. Só textos ainda iguais ao padrão anterior mudam; o que
a casa editou no Admin fica.
"""

from django.db import migrations

PHONE_EVENT = "access_link_site_phone"
PHONE_SUBJECT = "Você já entrou na loja"
PHONE_BODY = "Pronto{customer_name_greeting}! {cart_note}Volte à loja, você já entrou."

# Mesmo formato das outras migrações de texto (0082, 0107…), lido pelo teste que confere
# que a cadeia de migrações chega ao texto do seed. Evento novo: não há texto anterior.
TEXTS = [
    (PHONE_EVENT, "", PHONE_SUBJECT, "", PHONE_BODY),
]

COPY_UPDATES = (
    (
        "LOGIN_WA_WAITING_PHONE",
        "Mensagem enviada?",
        "Na resposta do WhatsApp, toque em “{button}”. A loja abre com você dentro.",
        "Mensagem enviada?",
        "Volte para esta tela depois de enviar. Ela entra sozinha, assim que a mensagem chegar.",
    ),
)


def forwards(apps, schema_editor):
    NotificationTemplate = apps.get_model("shop", "NotificationTemplate")
    OmotenashiCopy = apps.get_model("shop", "OmotenashiCopy")

    NotificationTemplate.objects.get_or_create(
        event=PHONE_EVENT,
        defaults={"subject": PHONE_SUBJECT, "body": PHONE_BODY, "is_active": True},
    )
    for key, old_title, old_message, new_title, new_message in COPY_UPDATES:
        OmotenashiCopy.objects.filter(
            key=key, moment="*", audience="*", title=old_title, message=old_message, active=True,
        ).update(title=new_title, message=new_message)


def backwards(apps, schema_editor):
    NotificationTemplate = apps.get_model("shop", "NotificationTemplate")
    OmotenashiCopy = apps.get_model("shop", "OmotenashiCopy")

    NotificationTemplate.objects.filter(event=PHONE_EVENT, subject=PHONE_SUBJECT, body=PHONE_BODY).delete()
    for key, old_title, old_message, new_title, new_message in COPY_UPDATES:
        OmotenashiCopy.objects.filter(
            key=key, moment="*", audience="*", title=new_title, message=new_message, active=True,
        ).update(title=old_title, message=old_message)


class Migration(migrations.Migration):
    dependencies = [("shop", "0142_qualitygrade_textos_finalizacao")]

    operations = [migrations.RunPython(forwards, backwards)]
