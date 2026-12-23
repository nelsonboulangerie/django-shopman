"""O catálogo do Yooga volta ao balcão (decisão do dono, 23/12/2026, DEV-2026-1594).

O seed e o ``apply_catalog_decisions`` cobrem bancos novos e o Dia 1; esta é a
dívida do banco vivo, como o ``shop.0087`` e o ``shop.0093``. O GES-10 (05/11)
fez "oculto" sair de TODOS os canais, PDV incluído, e os itens que estavam
ocultos só para a loja caíram do balcão sem aviso. Aqui eles voltam só no
balcão: produto publicado, célula do PDV vendendo, canais remotos pausados
(publicado e vendável desligados, como o CMP-08 cria a revenda). O Mini Brie
saiu de linha e fica oculto.

Só toca produto que ainda está oculto: o que a gerente já publicou, com o canal
remoto que ela escolheu, fica como está. O de-para só muda onde ainda está sem
produto. O reverse é inerte: voltar o código não esconde o item do balcão.
"""

from django.conf import settings
from django.db import migrations

COUNTER_ONLY = (
    "MA", "FOC", "FOCP", "BRBBP", "BGGP", "CHA-NAMASTE-KANFA-L70", "CHA-INTIMIDADE-KANFA-L50",
    "GELEIA-LIMAO-STDALFOUR-284", "AZEITE-DEFUMADO-PICANTE-MIRANTE-250",
    "CHURRASQUINHO-PIMENTA-MIRANTE-120", "CREME-PARMESAO-POMERODE-90",
)
OUT_OF_LINE = ("QUEIJO-BRIE-ILEDEFRANCE-25",)

#: Nome no Yooga (a linha veio sem código) -> SKU de hoje.
ALIASES = {
    "Lemon Sour Wewi 255ml": "REFRI-LEMONSOUR-WEWI-255",
    "Ginger Tônica Wewi 255ml": "TONICA-GINGER-WEWI-255",
    "Tônica Rosé Wewi 255ml": "TONICA-ROSE-WEWI-255",
    "Refri Laranja Wewi 255ml": "REFRI-LARANJA-WEWI-255",
    "Refri Guaraná Wewi 255ml": "REFRI-GUARANA-WEWI-255",
    "Tônica Clássica Wewi 255ml": "TONICA-ORIGINAL-WEWI-255",
}
_BULE = "(CHBLU, CHCAM, CHROU, CHSOP)"
NOTES = {
    "Chá Kãfa Quente": f"sem produto por desenho: a venda não diz o sabor. Hoje são os chás do bule {_BULE} servidos quentes (23/12/2026)",
    "Chá Kãfa Gelado": f"sem produto por desenho: a venda não diz o sabor. Hoje são os chás do bule {_BULE} servidos gelados (23/12/2026)",
    "Chantilly Extra": "sem produto por desenho: hoje é o adicional Chantilly das bebidas (23/12/2026)",
}


def forwards(apps, schema_editor):
    Product = apps.get_model("offerman", "Product")
    ListingItem = apps.get_model("offerman", "ListingItem")
    ProductAlias = apps.get_model("backstage", "ProductAlias")
    remote = (settings.SHOPMAN_STOREFRONT_CHANNEL_REF, "whatsapp", "ifood")

    hidden = Product.objects.filter(sku__in=COUNTER_ONLY, is_published=False)
    ids = list(hidden.values_list("pk", flat=True))
    ListingItem.objects.filter(product_id__in=ids, listing__ref__in=remote).update(is_published=False, is_sellable=False)
    ListingItem.objects.filter(product_id__in=ids, listing__ref="pdv").update(is_published=True, is_sellable=True)
    Product.objects.filter(pk__in=ids).update(is_published=True, is_sellable=True)
    Product.objects.filter(sku__in=OUT_OF_LINE).update(is_published=False)

    products = dict(Product.objects.filter(sku__in=ALIASES.values()).values_list("sku", "pk"))
    for name, sku in ALIASES.items():
        if sku in products:
            ProductAlias.objects.filter(source="yooga", external_sku="", external_name=name, product__isnull=True).update(
                product_id=products[sku], note=f"reapontado para {sku}: o mesmo produto Wewi (dono, 23/12/2026)"[:200],
            )
    for name, note in NOTES.items():
        ProductAlias.objects.filter(source="yooga", external_sku="", external_name=name, product__isnull=True).update(note=note[:200])


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0109_print_agent_update_state"),
        ("offerman", "0007_historicallisting"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
