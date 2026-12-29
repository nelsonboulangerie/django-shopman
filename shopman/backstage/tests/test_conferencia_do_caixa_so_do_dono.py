"""Com o dia fechado, a conferência do caixa é SÓ do dono (decisão de 29/12/2026).

"Isso só pode ser visivel pelo DONO, absolutamente. Não pode vazar na tela que gerente e
operadores vêem!" A prova lê o JSON que o servidor manda a cada pessoa, não a tela.
"""

from __future__ import annotations

import json

from django.utils import timezone
from shopman.cashman import services as cash

from shopman.backstage.models import DayClosing
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.test_pos_cash_close_pendencies import User, _Base
from shopman.shop.models import Shop

URL = "/api/v1/backstage/closing/"
DO_QUADRO = ("cash_review", "80,00", "8000", "20,00", "100,00", "toler", "sem venda", "conferir troco", "PDV principal")


class ConferenciaSoDoDonoTests(_Base):
    def setUp(self):
        super().setUp()
        self.dono = User.objects.create_superuser("dono", password="x")
        # A escolha que abre a diferença a quem fecha vale até o dia fechar, não depois.
        Shop.objects.update(defaults={"pos": {"cash_difference_audience": "owner_and_closers"}})
        semvenda = {"purpose": "no_sale"}
        cash.record("drawer_open", shift=self.shift, operator=self.fran, reason="conferir troco", payload=semvenda)
        with self.captureOnCommitCallbacks(execute=True):
            pos_service.close_cash_shift(actor_user=self.joyce, closing_amount_raw="80,00")

    def _json(self, user):
        response = self._client(user).get(URL)
        return response.status_code, json.dumps(response.json(), ensure_ascii=False)

    def test_dia_fechado_so_o_dono_recebe_o_quadro(self):
        DayClosing.objects.create(date=timezone.localdate(), closed_by=self.joyce, data={"items": []})

        for pessoa, esperado in ((self.joyce, 200), (self.fran, 403)):
            status, corpo = self._json(pessoa)
            self.assertEqual(status, esperado)
            self.assertEqual([marca for marca in DO_QUADRO if marca in corpo], [], pessoa.username)

        corpo = self._json(self.dono)[1]
        for marca in ("-R$ 20,00", "R$ 80,00", "Fora da tolerância", "Gaveta aberta sem venda"):
            self.assertIn(marca, corpo)

    def test_dia_aberto_nada_muda_para_quem_fecha(self):
        _status, corpo = self._json(self.joyce)
        for marca in ("R$ 80,00", "Gaveta aberta sem venda", "-R$ 20,00"):
            self.assertIn(marca, corpo)
