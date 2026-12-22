"""O aviso do iFood desligado se prova em qualquer dia (DEV-2026-1533).

O teste do 403 com o canal desligado fixava a hora desligada em 22/12/2026, das 10h às 11h, e o aviso lia o
relógio de verdade: às 11h desse dia o main ficou vermelho. Aqui o mesmo teste roda com o relógio do sistema uma
semana depois; ele só passa se fixar o próprio relógio dentro da hora desligada.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

import pytest

from shopman.shop.tests.test_ifood_merchant import TUESDAY_10H, fake  # noqa: F401 (a fixture do teste original)
from shopman.shop.tests.test_ifood_merchant import (
    test_pausa_recusada_de_vez_avisa_que_o_ifood_pode_seguir_aberto as aviso_com_o_ifood_desligado,
)

pytestmark = pytest.mark.django_db


def test_o_aviso_do_ifood_desligado_nao_depende_do_dia(fake):  # noqa: F811
    with patch("django.utils.timezone.now", return_value=TUESDAY_10H + timedelta(days=7)):
        aviso_com_o_ifood_desligado(fake)
