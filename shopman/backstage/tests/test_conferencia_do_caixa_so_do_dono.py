"""Com o dia fechado, a conferência do caixa é SÓ do dono (decisão de 29/12/2026).

"Isso só pode ser visivel pelo DONO, absolutamente. Não pode vazar na tela que gerente e
operadores vêem!" A prova lê o JSON que o servidor manda a cada pessoa, não a tela.
"""

from __future__ import annotations

import json
from unittest.mock import patch

from django.utils import timezone
from shopman.cashman import services as cash

from shopman.backstage.models import DayClosing
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.test_pos_cash_close_pendencies import User, _Base
from shopman.shop.models import Shop

URL = "/api/v1/backstage/closing/"
# Quem lê o quê do caixa de um dia fechado, na API. A tela do Fim do dia está em
# sessionClosing.donoVeConferencia; o Admin, em test_fechamento_no_admin_so_mostra_o_permitido.
CAIXA = {
    "gaveta: esperado": "R$ 100,00", "gaveta: contado": "R$ 80,00", "gaveta: diferença": "-R$ 20,00",
    "cartão: esperado": "R$ 1.250,00", "cartão: contado": "R$ 1.225,00", "cartão: diferença": "-R$ 25,00",
    "o quadro": "cash_review", "o veredito": "toler", "gaveta aberta sem venda": "conferir troco", "o caixa": "PDV principal",
}
QUEM_LE = {"dono": (200, set(CAIXA)), "joyce": (200, set()), "fran": (403, set())}  # joyce fecha o dia


class ConferenciaSoDoDonoTests(_Base):
    def setUp(self):
        super().setUp()
        User.objects.create_superuser("dono", password="x")
        # A escolha que abre a diferença a quem fecha vale até o dia fechar, não depois.
        Shop.objects.update(defaults={"pos": {"cash_difference_audience": "owner_and_closers"}})
        cash.record(
            "drawer_open", shift=self.shift, operator=self.fran, reason="conferir troco", payload={"purpose": "no_sale"})
        esperado = patch("shopman.backstage.services.cash_noncash.expected_by_method", return_value={"card": 125000, "pix": 0})
        with esperado, self.captureOnCommitCallbacks(execute=True):
            pos_service.close_cash_shift(
                actor_user=self.joyce, closing_amount_raw="80,00", noncash_count={"card": ["1.225,00"], "pix": "0"})

    def _le(self, pessoa: str) -> tuple[int, set[str]]:
        response = self._client(User.objects.get(username=pessoa)).get(URL)
        corpo = json.dumps(response.json(), ensure_ascii=False)
        return response.status_code, {nome for nome, valor in CAIXA.items() if valor in corpo}

    def test_dia_fechado_so_o_dono_recebe_o_quadro(self):
        DayClosing.objects.create(date=timezone.localdate(), closed_by=self.joyce, data={"items": []})
        self.assertEqual({pessoa: self._le(pessoa) for pessoa in QUEM_LE}, QUEM_LE)

    def test_dia_aberto_nada_muda_para_quem_fecha(self):
        self.assertEqual(self._le("joyce"), (200, set(CAIXA) - {"gaveta: esperado"}))
