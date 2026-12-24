"""O Pain aux Raisins é de massa de brioche, e o texto da loja passa a dizer isso (DEV-2026-1613).

Só o BRRSN: a descrição curta e a palavra de busca "folhado", cada uma só quando ainda é a
antiga. O cardápio publicado se refaz sozinho pela reconciliação do worker. O reverse é inerte.
"""

from django.db import migrations

SKU = "BRRSN"
OLD_TEXT = "Folhado em espiral com creme e passas"
NEW_TEXT = "Brioche em espiral com creme e passas"


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    ContentType = apps.get_model("contenttypes", "ContentType")
    Tag = apps.get_model("taggit", "Tag")
    TaggedItem = apps.get_model("taggit", "TaggedItem")

    product = Product.objects.filter(sku=SKU).first()
    if product is None:
        return
    Product.objects.filter(pk=product.pk, short_description=OLD_TEXT).update(short_description=NEW_TEXT)

    content_type = ContentType.objects.filter(app_label="offerman", model="product").first()
    tagged = TaggedItem.objects.filter(content_type=content_type, object_id=product.pk)
    if tagged.filter(tag__name="folhado").exists():
        brioche, _ = Tag.objects.get_or_create(name="brioche", defaults={"slug": "brioche"})
        TaggedItem.objects.get_or_create(content_type=content_type, object_id=product.pk, tag=brioche)
        tagged.filter(tag__name="folhado").delete()


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0113_wewi_cest_vidro_descartavel"),
        ("offerman", "0007_historicallisting"),
        ("contenttypes", "0002_remove_content_type_name"),
        ("taggit", "0006_rename_taggeditem_content_type_object_id_taggit_tagg_content_8fc721_idx"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
