"""O número de cartão não chega à IA, seja qual for o sinal entre os dígitos (DEV-2026-2059)."""

from __future__ import annotations

import random
import sys

import pytest

from shopman.storefront.concierge.observation_privacy import redact_observation_text
from shopman.storefront.concierge.triage import _redacted as team_card_text

OMITTED = "[número identificador omitido]"
SIGNS = [chr(code) for code in range(1, sys.maxunicode) if not 0xD800 <= code <= 0xDFFF and not chr(code).isalnum()]
#: Início e tamanhos reais de cada bandeira.
BRANDS = {
    "visa": ("4", 16, 19), "mastercard": ("51", 16), "mastercard 2221": ("2221", 16), "mastercard 2720": ("2720", 16),
    "amex 34": ("34", 15), "amex 37": ("37", 15), "diners": ("36", 14, 16, 19), "hipercard": ("606282", 16),
    "hipercard antigo": ("384100", 16, 19), "elo 4": ("438935", 16), "elo 5": ("506699", 16), "elo 6": ("650031", 16),
    "vale": ("603389", 16), "jcb": ("3528", 16), "discover": ("6011", 16),
}
BEFORE = ["", "2 ", "5/", "99999-", "3322-", "43 99999-7011, ", "29/12/2026-", "9:30, ", "R$ 26,00 ", "86010-190 ", "x"]
AFTER = ["", "/12", " 12/29 123", "123", "—123", ", 29/12/2026", " R$ 26,00", " 43 99999-7011", ", 2 croissants", "x"]


def _card(dice, prefix, size):
    body = prefix + "".join(str(dice.randrange(10)) for _ in range(size - 1 - len(prefix)))
    total = sum(sum(divmod(int(d) * 2, 10)) if place % 2 == 0 else int(d) for place, d in enumerate(body[::-1]))
    return body + str(-total % 10)


def _written(dice, digits, signs):
    """Cortes sorteados em qualquer lugar, com um a três sinais em cada um."""
    chance = dice.choice([0.1, 0.3, 1])
    return digits[0] + "".join(
        ("".join(dice.choices(signs, k=dice.randint(1, 3))) if dice.random() < chance else "") + d for d in digits[1:]
    )


@pytest.mark.parametrize("read", [lambda said: redact_observation_text(said).text, team_card_text], ids=["ia", "equipe"])
@pytest.mark.parametrize("brand", BRANDS)
def test_nunca_sobram_seis_digitos_seguidos_do_cartao(brand, read):
    prefix, *sizes = BRANDS[brand]
    dice, leaked = random.Random(brand), []
    for turn in range(300):
        card = _card(dice, prefix, dice.choice(sizes))
        said = dice.choice(BEFORE) + _written(dice, card, SIGNS if turn % 2 else " /-.,:—|") + dice.choice(AFTER)
        left = read(f"anota {said} ok")
        digits = "".join(char for char in left if char.isdecimal())
        if OMITTED not in left or any(card[i : i + 6] in digits for i in range(len(card) - 5)):
            leaked.append((said, left))
    assert leaked == []


@pytest.mark.parametrize("said, left", [
    ("4111—1111—1111—1111", OMITTED), ("3782/822463/10005", OMITTED), ("4111—1111—1111—11 11/12", f"{OMITTED}/12"),
    ("99999-4111/1111/1111/1111", OMITTED), ("4111 1111 1111 1111 123", OMITTED),
    ("retiro 29/12/2026, 9:30, 10 croissants", "retiro 29/12/2026, 9:30, 10 croissants"),
    # O engano conhecido: telefone, data e hora sem palavra no meio. A marca fica, e a IA pergunta de novo.
    ("43 98130-8928, 09/05 10:00", f"{OMITTED}:00"),
])
def test_o_que_ja_escapou_sai_e_o_que_some_deixa_a_marca(said, left):
    assert redact_observation_text(f"anota {said}").text == f"anota {left}"
