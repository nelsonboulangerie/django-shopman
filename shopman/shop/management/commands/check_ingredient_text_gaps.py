"""Ficha que mudou depois do texto de ingredientes escrito à mão vira aviso (DEV-2026-1708).

O texto escrito à mão manda no da ficha, de propósito. O que ninguém via era a ficha mudar por
baixo dele: tirar o malte da massa e a loja seguir dizendo malte. A regra mora em
``services.nutrition_from_recipe.ingredient_text_gaps``.

Um aviso por produto, com o que a ficha diz hoje e onde corrigir:

* a varredura inteira roda uma vez por dia (``--all`` roda na hora); interrompida no meio, volta no mesmo dia;
* o aviso se fecha sozinho quando o texto é editado ou volta a ser igual ao da ficha;
* com o Visto, ele fica quieto, e só volta à tela se a ficha mudar de novo.

Uso:
    python manage.py check_ingredient_text_gaps
    python manage.py check_ingredient_text_gaps --all
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

ALERT_TYPE = "ingredients_text_outdated"
ACTOR = "sistema: texto de ingredientes conferido com a ficha"


class Command(BaseCommand):
    help = "Avisa quando a ficha mudou e o texto de ingredientes escrito à mão não."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Confere todos os produtos agora.")

    def handle(self, *args, **options):
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.daily_sweep import DailySweep
        from shopman.shop.services.nutrition_from_recipe import ingredient_text_gaps, mark_ingredients_checked
        from shopman.shop.services.observability import create_operator_alert

        open_by_sku = {sku: pk for pk, _born, _done, sku in alert_adapter.rows_with_detail(ALERT_TYPE)}
        sweep = DailySweep("check_ingredient_text_gaps")
        daily = not options["all"] and sweep.take_turn()
        whole = options["all"] or daily
        if not whole and not open_by_sku:
            return
        gaps, waiting = ingredient_text_gaps(None if whole else list(open_by_sku))

        still_open = waiting | {gap.sku for gap in gaps}
        for sku, pk in open_by_sku.items():
            if sku not in still_open:
                alert_adapter.resolve_pk(pk, actor=ACTOR)
        untold = False
        for gap in gaps:
            text = (
                f"{gap.name}: a ficha mudou e o texto de ingredientes não. A ficha diz hoje: {gap.recipe_text} "
                "Corrija em Ingredientes, na ficha do produto no Catálogo. Se o texto já está certo, marque Visto."
            )
            pk = open_by_sku.get(gap.sku)
            if pk is None:
                told = create_operator_alert(
                    type=ALERT_TYPE, severity="warning", message=text, technical_detail=gap.sku, stamp_dedupe=False,
                )
            else:
                told = alert_adapter.revise(pk, message=text, reopen=True)
            if told:
                mark_ingredients_checked(gap.sku, gap.recipe_text, alerted=True)
            else:
                # O aviso não saiu: a mudança continua por avisar, e o próximo ciclo tenta de novo.
                untold = True
        if untold:
            sweep.redo()
        elif daily:
            sweep.finish()
        self.stdout.write(f"check_ingredient_text_gaps: {len(gaps)} produto(s) com texto de ingredientes a conferir")
