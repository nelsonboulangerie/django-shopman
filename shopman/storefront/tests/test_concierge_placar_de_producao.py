"""Casos do placar de conversa em produção (21/11/2026), um por linha, no código de hoje.

- "Estarão abertos amanhã?" deu "não entendi" (m1983): a regra conhecia "aberto", não "abertos".
- "Aceitam pets?" (m1976): a regra conhecia "pet", não "pets".
"""

from __future__ import annotations

import pytest

from shopman.storefront.concierge import local_reader


@pytest.mark.parametrize(("text", "act"), [
    ("Estarão abertos amanhã?", "hours_delivery"),
    ("vocês estão abertos?", "hours_delivery"),
    ("Aceitam pets?", "house_info"),
    ("posso levar meu cachorro?", "house_info"),
])
def test_local_reader_knows_the_plural_forms(text, act):
    assert [a.act for a in local_reader.local_acts(text)] == [act]
