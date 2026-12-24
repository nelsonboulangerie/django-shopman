"""A tela Receitas passa a mostrar a ficha que a produção usa hoje (DEV-2026-1634).

As fichas de verdade entraram no banco vivo por migração e comando, e a versão publicada
no livro ficou a do cadastro inicial de setembro, sem a impressão digital que acusaria a
diferença. Outras fichas nunca tiveram entrada, e a tela não as mostrava. Aqui cada uma
ganha a versão lida da ficha em uso. Rascunho não se toca, e rodar de novo não cria nada. O
reverse é inerte: a versão antiga continua no histórico.

Uma ficha só muda: a massa do Campagne Passas & Castanhas estava marcada como opcional desde
o cadastro à mão de 08/12, e produzir o pão não baixava a massa.
"""

from graphlib import TopologicalSorter

from django.db import migrations

REASON = (
    "Lida da ficha que a produção usa em 24/12/2026. A versão anterior era a do cadastro "
    "inicial e não acompanhou as mudanças da ficha. A ficha em uso não mudou."
)
DOUGH = ("CPX", "MASSA-CAMPAGNE")
DOUGH_REASON = (
    "A massa deixou de ser opcional em 24/12/2026: sem ela, produzir não baixava o estoque nem "
    "contava o custo. Faltam as passas e as castanhas, que esperam as quantidades da casa."
)


def forwards(apps, schema_editor):
    Recipe = apps.get_model("craftsman", "Recipe")
    RecipeItem = apps.get_model("craftsman", "RecipeItem")
    dough = RecipeItem.objects.filter(
        recipe__output_sku=DOUGH[0], recipe__is_active=True, input_sku=DOUGH[1], is_optional=True,
    ).update(is_optional=False)

    sheets = {sheet.output_sku: sheet for sheet in Recipe.objects.filter(is_active=True)}
    if not sheets:
        return
    from shopman.backstage.services.recipe_book import version_from_sheet

    # O ingrediente antes de quem o usa: a fórmula guarda de que versão dele saiu.
    order = TopologicalSorter({
        sku: {item.input_sku for item in sheet.items.all()} & sheets.keys() for sku, sheet in sorted(sheets.items())
    })
    for sku in order.static_order():
        version_from_sheet(sheets[sku], reason=DOUGH_REASON if dough and sku == DOUGH[0] else REASON)


class Migration(migrations.Migration):
    dependencies = [
        ("backstage", "0118_fiscal_folhados_tonicas_hot_dog_soda"),
        ("shop", "0158_ficha_em_peca"),
        ("craftsman", "0024_alter_recipeitem_usable_factor"),
    ]

    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
