"""Aceite do reparo #4811: o teste da remarcação aguenta o relógio virar o dia no meio dele.

Na fila do #4800 (03:00 UTC, meia-noite em Brasília) `test_data_nova_vai_pelo_reagendar_com_um_aviso_so` comparou
2026-12-14 com 2026-12-15: ele calcula a data no gesto e confere com outra leitura do relógio. Aqui o relógio anda um
dia inteiro a cada leitura; um teste que lê o relógio uma vez só (ou o fixa) passa igual.
"""
from __future__ import annotations

from datetime import timedelta
from itertools import count
from unittest.mock import patch

import pytest
from django.utils import timezone

from shopman.shop.tests.test_order_edit import (  # noqa: F401  (as fixtures do módulo, as autouse inclusive)
    _noop_sku_validator,
    casa,
    vitrine,
)
from shopman.shop.tests.test_order_edit import test_data_nova_vai_pelo_reagendar_com_um_aviso_so as remarcar

pytestmark = pytest.mark.django_db


def test_a_remarcacao_aguenta_a_virada_do_dia(vitrine):  # noqa: F811
    inicio, leituras = timezone.now(), count()

    def relogio_que_anda():
        return inicio + timedelta(days=next(leituras))

    with patch("django.utils.timezone.now", side_effect=relogio_que_anda):
        try:
            remarcar(vitrine)
        except Exception as exc:  # o que o relógio que anda quebra é o defeito: falha por assertion, com a causa
            raise AssertionError(f"o teste da remarcação depende de o dia não virar no meio dele: {exc!r}") from exc
