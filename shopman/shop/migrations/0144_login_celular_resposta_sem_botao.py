"""A resposta do login começado no celular, versão B escolhida pelo dono (DEV-2026-123).

Ela diz sem ambiguidade que deu certo e como voltar, para o lugar de onde a pessoa veio
(``{return_line}``: "toque em ◀ Safari, no alto da tela", o app da loja, o Chrome). Não há
mais botão de volta: no iPhone ele abria o navegador do WhatsApp por cima. A saída de
fraude ("Não fui eu") vai numa mensagem menor logo abaixo. Só o texto ainda igual ao
padrão anterior muda; o que a casa editou no Admin fica.
"""

from django.db import migrations

PHONE_EVENT = "access_link_site_phone"
OLD_SUBJECT = "Você já entrou na loja"
NEW_SUBJECT = "Você já entrou na loja"
OLD_BODY = "Pronto{customer_name_greeting}! {cart_note}Volte à loja, você já entrou."
NEW_BODY = "✅ *Pronto{customer_name_greeting}! Você já entrou na loja.*\n{cart_note}{return_line}"

TEXTS = [
    (PHONE_EVENT, OLD_SUBJECT, NEW_SUBJECT, OLD_BODY, NEW_BODY),
]


def forwards(apps, schema_editor):
    NotificationTemplate = apps.get_model("shop", "NotificationTemplate")
    NotificationTemplate.objects.filter(event=PHONE_EVENT, subject=OLD_SUBJECT, body=OLD_BODY).update(
        subject=NEW_SUBJECT, body=NEW_BODY,
    )


def backwards(apps, schema_editor):
    NotificationTemplate = apps.get_model("shop", "NotificationTemplate")
    NotificationTemplate.objects.filter(event=PHONE_EVENT, subject=NEW_SUBJECT, body=NEW_BODY).update(
        subject=OLD_SUBJECT, body=OLD_BODY,
    )


class Migration(migrations.Migration):
    dependencies = [("shop", "0143_login_celular_volta_a_aba")]

    operations = [migrations.RunPython(forwards, backwards)]
