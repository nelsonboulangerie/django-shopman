"""Aceite do #5672: o teste da janela compartilhada passa em qualquer instante, inclusive na borda.

Com o relógio real os dois gestos caíam em janelas de 15 s diferentes (`assert 2 == 1`, fila do #5666). Aqui o
relógio anda 5 s a cada leitura e atravessa a borda entre os gestos; o teste que o para na janela passa igual.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import count
from unittest.mock import patch

import pytest

from shopman.shop.tests.test_shelf_recheck import (
    test_gestures_of_the_same_bag_in_the_same_window_share_one_recheck as mesma_janela,
)

pytestmark = pytest.mark.django_db


def test_os_gestos_da_mesma_sacola_valem_na_borda_da_janela():
    inicio, leituras = datetime(2026, 11, 20, 18, 30, 14, tzinfo=UTC), count()

    def relogio_que_anda():
        return inicio + timedelta(seconds=5 * next(leituras))

    with patch("django.utils.timezone.now", side_effect=relogio_que_anda):
        mesma_janela()
