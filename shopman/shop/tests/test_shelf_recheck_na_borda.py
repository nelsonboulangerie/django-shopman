"""Aceite do #5672: o teste da janela compartilhada passa em qualquer instante, inclusive na borda.

Na fila do #5666 (22/12, run 50974152507) `test_gestures_of_the_same_bag_in_the_same_window_share_one_recheck`
fez os dois gestos com o relógio real, e eles caíram em janelas de 15 s diferentes (`shelf_recheck.bucket_end`):
nasceram duas releituras (`assert 2 == 1`). Aqui o relógio anda 5 s a cada leitura, como num runner lento: entre
um gesto e o outro ele atravessa a borda de uma janela. O teste que para o relógio dentro da janela passa igual.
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
