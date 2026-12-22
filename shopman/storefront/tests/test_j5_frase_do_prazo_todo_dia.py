"""Aceite do #5665: a régua da jornada J5 reconhece a frase do prazo em qualquer dia da semana.

A pilha da J5 começa às 19h do dia REAL em Brasília e fecha a casa 7 minutos depois; o prazo cai na próxima
abertura. Na sexta (run 50301584688, 18/12) ele cai no sábado, a frase vira "até amanhã, sábado, às 9h..." e a
régua `MONEY_LATER` da J5 (`[a-zç]+`, sem o "á") não a achava: a J5 reprovava às sextas e passava nos outros dias.
Aqui a régua da própria spec é executada contra a frase do checkout (`_acceptance_when`) em cada dia da semana.
"""

from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from shopman.shop.projections.checkout import AcceptanceWindow
from shopman.storefront.presentation.checkout import _acceptance_when

SPEC = Path(__file__).resolve().parents[3] / "surfaces/storefront-nuxt/tests/journeys/j5-casa-fechada.spec.ts"
BRASILIA = ZoneInfo("America/Sao_Paulo")


def _regua_da_j5() -> re.Pattern:
    literal = re.search(r"^const MONEY_LATER = /(.+)/$", SPEC.read_text(encoding="utf-8"), re.M)
    assert literal, "a J5 perdeu a régua MONEY_LATER"
    return re.compile(literal.group(1).replace(r"\/", "/"))


def test_a_regua_da_j5_acha_a_frase_do_prazo_em_todo_dia():
    regua, sexta = _regua_da_j5(), date(2026, 12, 18)
    for hoje in (sexta + timedelta(days=n) for n in range(7)):
        for adiante in (1, 2):  # "amanhã, sábado" e "domingo, 20/12"
            prazo = datetime.combine(hoje + timedelta(days=adiante), time(9, 30), tzinfo=BRASILIA)
            janela = AcceptanceWindow(minutes=120, deadline=prazo, runs_now=False)
            frase = f"A loja confirma o pedido {_acceptance_when(janela, today=hoje)}; se não confirmar"
            assert regua.search(frase), f"a J5 não acha a frase do prazo de {hoje:%a %d/%m}: {frase!r}"
