"""Alérgeno que a ficha comprova e a lista do produto não diz vira aviso.

A lista escrita à mão manda na da ficha, de propósito: a casa pode saber de um alérgeno
que a ficha não mostra. O outro lado não tem defesa: um insumo com soja entra na ficha, e
a lista manual segue sem dizer soja. Este comando compara as duas, só para FALTA, com a
mesma derivação que preenche a lista (``services.dietary_from_recipe``).

Um aviso por produto, com o alérgeno, o insumo que o traz e onde corrigir:

* a varredura inteira roda uma vez por dia (``--all`` roda na hora); interrompida no meio, volta no mesmo dia;
* enquanto há aviso aberto, o produto dele é reconferido a cada ciclo, e o aviso se fecha
  sozinho quando a lista passa a dizer o que faltava;
* se o que falta muda, o mesmo aviso muda de texto.

Uso:
    python manage.py check_allergen_gaps
    python manage.py check_allergen_gaps --all
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

ALERT_TYPE = "allergen_missing"
ACTOR = "sistema: alérgenos conferidos com a ficha"


class Command(BaseCommand):
    help = "Avisa quando a lista de alérgenos de um produto omite o que a ficha comprova."

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Confere todos os produtos agora.")

    def handle(self, *args, **options):
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.daily_sweep import DailySweep
        from shopman.shop.services.dietary_from_recipe import allergen_gaps
        from shopman.shop.services.observability import create_operator_alert

        # O SKU mora no rastro do aviso; o texto é só o que o operador lê.
        messages = {pk: message for pk, _order, message in alert_adapter.open_rows(ALERT_TYPE)}
        open_by_sku = {sku: pk for pk, _born, _done, sku in alert_adapter.rows_with_detail(ALERT_TYPE)}

        sweep = DailySweep("check_allergen_gaps")
        daily = not options["all"] and sweep.take_turn()
        whole = options["all"] or daily
        if not whole and not open_by_sku:
            return
        gaps = {gap.sku: gap for gap in allergen_gaps(None if whole else list(open_by_sku))}

        for sku, pk in open_by_sku.items():
            if sku not in gaps:
                alert_adapter.resolve_pk(pk, actor=ACTOR)
        untold = False
        for sku, gap in gaps.items():
            text = _message(gap)
            pk = open_by_sku.get(sku)
            if pk is None:
                untold |= create_operator_alert(
                    type=ALERT_TYPE, severity="error", message=text, technical_detail=sku, stamp_dedupe=False,
                ) is None
            elif messages.get(pk) != text:
                alert_adapter.revise(pk, message=text, reopen=True)
        if untold:
            sweep.redo()
        elif daily:
            sweep.finish()
        self.stdout.write(f"check_allergen_gaps: {len(gaps)} produto(s) com alérgeno faltando na lista")


def _message(gap) -> str:
    missing = "; ".join(f"{allergen} (vem de {', '.join(names)})" for allergen, names in gap.missing.items())
    return (
        f"{gap.name}: a lista de alérgenos não diz {missing}. "
        "Acrescente em Alérgenos, na ficha do produto no Catálogo. Se o insumo não tem, corrija o cadastro dele."
    )
