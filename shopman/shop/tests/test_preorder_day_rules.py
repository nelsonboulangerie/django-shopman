"""A régua do dia e o rótulo que a troca de dia usa (auditoria #4654, lacuna 5).

O aceite da DEV-2026-283 conferia só as assinaturas de ``cart_day_refusal`` e
``day_label_for``. Uma implementação que aceitasse um dia fechado, ou que
rotulasse o dia errado, passava verde. Aqui as duas funções são chamadas e o
resultado é conferido, sem banco e sem rede além das configurações da casa.
"""

from datetime import date, timedelta

import pytest

pytestmark = pytest.mark.django_db


def test_a_closed_day_is_refused_for_the_whole_bag(monkeypatch):
    from shopman.shop.policies.preorder_date import cart_day_refusal
    from shopman.shop.services import business_calendar, preorder_dates

    today = date(2026, 12, 7)
    closed = today + timedelta(days=2)
    monkeypatch.setattr(
        preorder_dates,
        "preorder_config",
        lambda: (30, [{"date": closed.isoformat(), "label": "Folga"}]),
    )
    monkeypatch.setattr(business_calendar, "is_open_on", lambda day: True)

    assert cart_day_refusal(closed, today=today) == "Fechado: Folga. Escolha outra data."
    assert cart_day_refusal(closed + timedelta(days=1), today=today) is None


def test_the_day_label_is_the_one_the_store_says():
    from shopman.shop.projections.ready_promise import day_label_for

    today = date(2026, 12, 7)

    assert day_label_for(today, today=today) == "hoje"
    assert day_label_for(today + timedelta(days=1), today=today) == "amanhã, terça"
    assert day_label_for(today + timedelta(days=2), today=today) == "quarta, 09/12"
