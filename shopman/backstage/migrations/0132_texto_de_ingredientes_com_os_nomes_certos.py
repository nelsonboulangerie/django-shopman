"""O texto de ingredientes diz a farinha e o sal que a casa usa (DEV-2026-1705).

A Novara se lia "T65", a Anaconda "T55" e o sal refinado "Sal marinho". E 16 textos eram da
ficha de setembro: as massas mudaram em 02/10, o malte saiu da Massa Tradição e a farinha
integral do levain não aparecia. ``TEXTS`` guarda, por produto, o texto lido no alpha em
26/12/2026 e o que a ficha vigente dá com os nomes certos. Só troca o texto que ainda está
igual, letra por letra; o que mudou fica e vai para o log. Tabela nutricional, marca de
"escrito à mão" e alérgenos não mudam. O reverse devolve rótulos e textos, e só os que esta
migração trocou: o texto se sabe pelo histórico do produto, o rótulo por ``label_before``.
"""

import logging

from django.db import migrations

logger = logging.getLogger(__name__)

REASON = "Texto de ingredientes refeito pela ficha, com os nomes certos da farinha e do sal (DEV-2026-1705)"

#: Insumo, rótulo de antes e rótulo certo, na linha da ficha.
LABELS = (
    ("FARINHA-NOVARA-T55", "Farinha de trigo T65", "Farinha de trigo T55"),
    ("FARINHA-ANACONDA-PREMIUM", "Farinha de trigo T55", "Farinha de trigo"),
    ("SAL-REFINADO", "Sal marinho", "Sal refinado"),
)
#: Linha publicada sem rótulo: o cliente leria o código do insumo.
MISSING = (
    ("massa-tradicao", "AGUA-FILTRADA", "Água filtrada"),
    ("creme-levain", "FARINHA-INTEGRAL-ORGANICA", "Farinha de trigo integral"),
    ("massa-ciabatta", "FARINHA-NOVARA-T55", "Farinha de trigo T55"),
)
#: Insumo cujo nome interno não é o que o cliente lê.
HOUSE_LABEL = ("FARINHA-ANACONDA-PREMIUM", "Farinha de trigo")

#: Ao lado do rótulo trocado, o de antes (vazio se não havia): é o que a volta lê.
BEFORE = "label_before"

#: SKU: (texto de 26/12/2026, texto certo).
TEXTS = {
    "BAT": (
        "Farinha de trigo T65, Água filtrada, Fermento natural (levain), Sal marinho, Malte.",
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Sal refinado, Farinha de trigo integral.",
    ),
    "BGGP": (
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Farinha de trigo T65, Gergelim, Azeite extra virgem, Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Gergelim, Fermento natural (levain), Azeite extra virgem, Farinha de trigo integral, Sal refinado.",
    ),
    "BGL": (
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Farinha de trigo T65, Azeite extra virgem, Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Azeite extra virgem, Farinha de trigo integral, Sal refinado.",
    ),
    "BICH": (
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Leite integral, Açúcar refinado, Ovos, Manteiga extra sem sal Batavo, Limão taiti, Limão siciliano, Amido de milho, Sal marinho, Farinha de trigo T55.",
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Leite integral, Açúcar refinado, Ovos, Manteiga extra sem sal Batavo, Limão taiti, Limão siciliano, Amido de milho, Sal refinado, Farinha de trigo.",
    ),
    "BRBBP": (
        "Farinha de trigo T45, Manteiga francesa, Ovos, Açúcar, Gergelim, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Ovos, Açúcar, Gergelim, Fermento biológico, Sal refinado.",
    ),
    "BRCH": (
        "Farinha de trigo T45, Manteiga francesa, Gotas de chocolate ao leite, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Gotas de chocolate ao leite, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "BRNT": (
        "Farinha de trigo T45, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "BRRSN": (
        "Farinha de trigo T45, Leite integral, Manteiga francesa, Uvas-passas, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Leite integral, Manteiga francesa, Uvas-passas, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "CHLH": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "CI": (
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Farinha de trigo T65, Azeite extra virgem, Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Azeite extra virgem, Farinha de trigo integral, Sal refinado.",
    ),
    "CN": (
        "Farinha de trigo T45, Manteiga francesa, Maçã, Água filtrada, Açúcar, Sal marinho, Limão siciliano, Canela.",
        "Farinha de trigo T45, Manteiga francesa, Maçã, Água filtrada, Açúcar, Sal refinado, Limão siciliano, Canela.",
    ),
    "COC": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Açúcar, Gotas de chocolate meio amargo, Ovos, Gotas de chocolate ao leite, Fermento biológico, Sal marinho, Farinha de trigo T45.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Açúcar, Gotas de chocolate meio amargo, Ovos, Gotas de chocolate ao leite, Fermento biológico, Sal refinado, Farinha de trigo T45.",
    ),
    "COE": (
        "Farinha de trigo T55, Leite integral, Gotas de chocolate meio amargo, Manteiga francesa, Açúcar, Ovos, Gotas de chocolate ao leite, Farinha de trigo T45, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Gotas de chocolate meio amargo, Manteiga francesa, Açúcar, Ovos, Gotas de chocolate ao leite, Farinha de trigo T45, Fermento biológico, Sal refinado.",
    ),
    "CPBG": (
        "Água filtrada, Farinha de trigo T65, Farinha de trigo integral, Farinha de centeio, Fermento natural (levain), Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Farinha de trigo integral, Farinha de centeio, Fermento natural (levain), Sal refinado.",
    ),
    "CPR": (
        "Água filtrada, Farinha de trigo T65, Farinha de trigo integral, Farinha de centeio, Fermento natural (levain), Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Farinha de trigo integral, Farinha de centeio, Fermento natural (levain), Sal refinado.",
    ),
    "CRO": (
        "Farinha de trigo T45, Manteiga francesa, Leite integral, Açúcar, Ovos, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Leite integral, Açúcar, Ovos, Fermento biológico, Sal refinado.",
    ),
    "CRP": (
        "Farinha de trigo T45, Manteiga francesa, Leite integral, Açúcar, Ovos, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Leite integral, Açúcar, Ovos, Fermento biológico, Sal refinado.",
    ),
    "CRPQ": (
        "Farinha de trigo T45, Manteiga francesa, Presunto defumado, Queijo minas padrão, Leite integral, Açúcar, Ovos, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Presunto defumado, Queijo minas padrão, Leite integral, Açúcar, Ovos, Fermento biológico, Sal refinado.",
    ),
    "FFGO": (
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Frango (sassami), Tomate, Cebola branca, Óleo de girassol, Milho verde em conserva, Farinha de trigo T55, Sal marinho, Colorau, Louro em folha.",
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Frango (sassami), Cebola branca, Tomate, Óleo de girassol, Milho verde em conserva, Farinha de trigo, Sal refinado, Colorau, Louro em folha.",
    ),
    "FFGOP": (
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Frango (sassami), Tomate, Cebola branca, Óleo de girassol, Milho verde em conserva, Farinha de trigo T55, Sal marinho, Colorau, Louro em folha.",
        "Farinha de trigo T45, Manteiga francesa, Água filtrada, Frango (sassami), Cebola branca, Tomate, Óleo de girassol, Milho verde em conserva, Farinha de trigo, Sal refinado, Colorau, Louro em folha.",
    ),
    "FOA": (
        "Farinha de trigo T55, Água filtrada, Azeite extra virgem, Fermento natural (levain), Farinha de trigo T65, Sal marinho, Sal grosso, Alecrim.",
        "Farinha de trigo T55, Água filtrada, Azeite extra virgem, Fermento natural (levain), Farinha de trigo integral, Sal grosso, Sal refinado, Alecrim.",
    ),
    "FOAP": (
        "Farinha de trigo T55, Água filtrada, Azeite extra virgem, Fermento natural (levain), Farinha de trigo T65, Sal marinho, Sal grosso, Alecrim.",
        "Farinha de trigo T55, Água filtrada, Azeite extra virgem, Fermento natural (levain), Farinha de trigo integral, Sal refinado, Sal grosso, Alecrim.",
    ),
    "FOB": (
        "Cebola branca, Farinha de trigo T55, Água filtrada, Azeite extra virgem, Queijo colonial, Bacon fatiado fino, Fermento natural (levain), Farinha de trigo T65, Sal marinho, Sal grosso, Tomilho fresco, Pimenta-do-reino preta em grão, Louro em folha.",
        "Farinha de trigo T55, Cebola branca, Água filtrada, Azeite extra virgem, Queijo colonial, Bacon fatiado fino, Fermento natural (levain), Farinha de trigo integral, Sal grosso, Sal refinado, Tomilho fresco, Pimenta-do-reino preta em grão, Louro em folha.",
    ),
    "FOBP": (
        "Farinha de trigo T55, Cebola branca, Água filtrada, Azeite extra virgem, Queijo colonial, Bacon fatiado fino, Fermento natural (levain), Farinha de trigo T65, Sal marinho, Sal grosso, Tomilho fresco, Pimenta-do-reino preta em grão, Louro em folha.",
        "Farinha de trigo T55, Cebola branca, Água filtrada, Azeite extra virgem, Queijo colonial, Bacon fatiado fino, Fermento natural (levain), Farinha de trigo integral, Sal refinado, Sal grosso, Tomilho fresco, Pimenta-do-reino preta em grão, Louro em folha.",
    ),
    "FOC": (
        "Farinha de trigo T55, Água filtrada, Cebola roxa, Fermento natural (levain), Farinha de trigo T65, Azeite extra virgem, Azeitona azapa, Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Cebola roxa, Azeite extra virgem, Azeitona azapa, Fermento natural (levain), Farinha de trigo integral, Sal refinado.",
    ),
    "FOCP": (
        "Farinha de trigo T55, Água filtrada, Cebola roxa, Fermento natural (levain), Farinha de trigo T65, Azeitona azapa, Azeite extra virgem, Sal marinho.",
        "Farinha de trigo T55, Água filtrada, Cebola roxa, Azeitona azapa, Azeite extra virgem, Fermento natural (levain), Farinha de trigo integral, Sal refinado.",
    ),
    "FORMA": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "HODP": (
        "Salsicha vienna artesanal, Farinha de trigo T55, Leite integral, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Salsicha vienna artesanal, Farinha de trigo, Leite integral, Manteiga francesa, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "ITA": (
        "Farinha de trigo T65, Água filtrada, Fermento natural (levain), Sal marinho, Malte.",
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Sal refinado, Farinha de trigo integral.",
    ),
    "JO": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Gergelim, Ovos, Açúcar, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Gergelim, Ovos, Açúcar, Fermento biológico, Sal refinado.",
    ),
    "KUBB": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Gotas de chocolate meio amargo, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Gotas de chocolate meio amargo, Fermento biológico, Sal refinado.",
    ),
    "KUP": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Gotas de chocolate meio amargo, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Água filtrada, Açúcar, Gotas de chocolate meio amargo, Fermento biológico, Sal refinado.",
    ),
    "PCHOC": (
        "Farinha de trigo T45, Manteiga francesa, Bâton de chocolate meio amargo, Leite integral, Açúcar, Ovos, Fermento biológico, Sal marinho.",
        "Farinha de trigo T45, Manteiga francesa, Bâton de chocolate meio amargo, Leite integral, Açúcar, Ovos, Fermento biológico, Sal refinado.",
    ),
    "PIT": (
        "Farinha de trigo T65, Água filtrada, Azeite extra virgem, Fermento biológico, Sal marinho, Açúcar.",
        "Farinha de trigo T55, Água filtrada, Azeite extra virgem, Fermento biológico, Sal refinado, Açúcar.",
    ),
    "PORQ": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Açúcar, Ovos, Farinha de trigo T45, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Açúcar, Ovos, Farinha de trigo T45, Fermento biológico, Sal refinado.",
    ),
    "TRADI": (
        "Farinha de trigo T65, Água filtrada, Fermento natural (levain), Sal marinho, Malte.",
        "Farinha de trigo T55, Água filtrada, Fermento natural (levain), Sal refinado, Farinha de trigo integral.",
    ),
    "URS": (
        "Farinha de trigo T55, Leite integral, Manteiga francesa, Açúcar, Ovos, Farinha de trigo T45, Fermento biológico, Sal marinho.",
        "Farinha de trigo, Leite integral, Manteiga francesa, Açúcar, Ovos, Farinha de trigo T45, Fermento biológico, Sal refinado.",
    ),
}


def _label_changes(apps):
    """(registro, campo JSON, rótulo de antes, rótulo certo) de cada linha de ficha e do insumo da casa."""
    RecipeItem = apps.get_model("craftsman", "RecipeItem")
    for sku, before, after in LABELS:
        for line in RecipeItem.objects.filter(input_sku=sku):
            yield line, "meta", before, after
    for ref, sku, label in MISSING:
        for line in RecipeItem.objects.filter(recipe__ref=ref, input_sku=sku):
            yield line, "meta", "", label
    sku, label = HOUSE_LABEL
    for material in apps.get_model("buyman", "Material").objects.filter(sku=sku):
        yield material, "metadata", "", label


def _write(record, field, data):
    type(record).objects.filter(pk=record.pk).update(**{field: data})


def _relabel(apps):
    for record, field, before, after in _label_changes(apps):
        data = getattr(record, field) or {}
        if (data.get("label") or "") == before:
            _write(record, field, {**data, "label": after, BEFORE: before})


def _put_labels_back(apps):
    for record, field, before, after in _label_changes(apps):
        data = dict(getattr(record, field) or {})
        if data.get("label") == after and data.get(BEFORE) == before:
            del data["label"], data[BEFORE]
            _write(record, field, {**data, "label": before} if before else data)


def _rewrite(apps, sku, before, after, *, only_if=None):
    """Troca o texto que ainda é ``before``. Devolve ``False`` se o produto tem outro texto."""
    current = apps.get_model("offerman", "Product").objects.filter(sku=sku).values_list("ingredients_text", flat=True).first()
    if current != before:
        return current in (None, after)
    # O modelo de verdade, para a troca entrar no histórico do produto com o motivo.
    from shopman.offerman.models import Product

    product = Product.objects.get(sku=sku)
    if only_if and not product.history.filter(history_change_reason=only_if).exists():
        return True
    product.ingredients_text = after
    product._change_reason = f"Volta: {only_if}"[:100] if only_if else REASON
    product.save(update_fields=["ingredients_text"])
    return True


def forwards(apps, schema_editor):
    _relabel(apps)
    for sku, (before, after) in TEXTS.items():
        if not _rewrite(apps, sku, before, after):
            logger.warning("0132: %s tem outro texto de ingredientes; fica como está. Confira com a ficha.", sku)


def backwards(apps, schema_editor):
    _put_labels_back(apps)
    for sku, (before, after) in TEXTS.items():
        _rewrite(apps, sku, after, before, only_if=REASON)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0131_partida_de_servidor"),
        ("buyman", "0014_historicalsuppliermaterialcost"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
        ("offerman", "0007_historicallisting"),
        ("shop", "0160_agua_e_levain_liquido_nao_se_contam"),
    ]

    operations = [migrations.RunPython(forwards, backwards)]
