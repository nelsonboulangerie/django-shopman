"""Desconto por horário que nunca encontra a casa aberta vira aviso (#5893).

A regra liga, o Admin aceita, e ninguém percebe que a janela cai depois de a loja fechar:
a Hora da Xepa ficou das 17h30 às 18h numa casa que fecha às 17h. Conferir ao salvar não
basta, porque o que muda pode ser o horário da loja. O estado se descobre varrendo.

Um aviso enquanto durar: ele acompanha a regra e o horário, e se fecha sozinho quando a
janela pega ao menos um minuto de casa aberta, a regra é desligada ou a loja fica sem
horário cadastrado (não há com o que comparar).

Uso:
    python manage.py check_discount_hours
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

ALERT_TYPE = "discount_outside_opening_hours"
ACTOR = "sistema: o desconto por horário encontra a casa aberta"


def meets_opening(start, end, shifts) -> bool:
    """A janela ``[start, end)`` tem ao menos um minuto dentro de algum turno?"""
    from shopman.shop.modifiers import in_time_window

    if start == end:
        return False
    return any(in_time_window(start, end, opens) or opens <= start < closes for opens, closes in shifts)


class Command(BaseCommand):
    help = "Avisa quando o desconto por horário não encontra nenhum minuto de casa aberta."

    def handle(self, *args, **options):
        from shopman.shop.adapters import alert as alert_adapter
        from shopman.shop.services.observability import create_operator_alert

        text = self._problem()
        open_pks = [pk for pk, _born, _done, _detail in alert_adapter.rows_with_detail(ALERT_TYPE)]
        if not text:
            for pk in open_pks:
                alert_adapter.resolve_pk(pk, actor=ACTOR)
        elif not open_pks:
            create_operator_alert(
                type=ALERT_TYPE, severity="warning", message=text, technical_detail=text, stamp_dedupe=False,
            )
        else:
            known = alert_adapter.rows_with_detail(ALERT_TYPE)[-1][3]
            if known != text:
                alert_adapter.revise(open_pks[-1], message=text, technical_detail=text, reopen=True)
        self.stdout.write(f"check_discount_hours: {'fora do horário' if text else 'ok'}")

    def _problem(self) -> str:
        from shopman.utils.formatting import format_clock

        from shopman.shop.models import RuleConfig
        from shopman.shop.rules.pricing import HappyHourRule
        from shopman.shop.services import business_calendar

        rule = RuleConfig.objects.filter(ref="happy_hour", enabled=True).first()
        shifts = [shift for day in business_calendar.weekly_shifts().values() for shift in day]
        if rule is None or not shifts:
            return ""
        try:
            _percent, start, end = HappyHourRule.parse_params(rule.params)
        except ValueError:
            # silêncio-deliberado: regra sem janela legível já não dá desconto e grita em time_window_offer
            return ""
        if meets_opening(start, end, shifts):
            return ""
        opens, closes = min(shift[0] for shift in shifts), max(shift[1] for shift in shifts)
        return (
            f"{rule.label} vale das {format_clock(start)} às {format_clock(end)}, mas a casa abre das "
            f"{format_clock(opens)} às {format_clock(closes)}: o desconto nunca acontece. "
            "Mude o horário da regra no Admin, ou desligue-a."
        )
