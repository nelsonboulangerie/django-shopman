"""Com o dia fechado, a conferência do caixa é SÓ do dono (29/12/2026): o JSON que o servidor manda a cada pessoa."""

import json
from unittest.mock import patch

from django.db import transaction
from django.utils import timezone
from shopman.cashman import services as cash

from shopman.backstage.models import DayClosing
from shopman.backstage.services import pos as pos_service
from shopman.backstage.services.closing import _cash_shift_summary
from shopman.backstage.tests.test_pos_cash_close_pendencies import User, _Base
from shopman.shop.models import Shop

URL = "/api/v1/backstage/closing/"
CAMPOS = ("expected_display", "counted_display", "difference_display")  # na gaveta e no cartão
CONTAS = {
    -2000: ("-R$ 20,00", "R$ 80,00", "+R$ 100,00"),
    0: ("R$ 0,00", "R$ 80,00", "+R$ 80,00"),
    10000: ("R$ 100,00", "R$ 80,00", "-R$ 20,00"),
}
DO_CAIXA = ("cash_review", "R$", "toler", "conferir troco", "PDV principal")  # dia fechado: só o dono recebe


class ConferenciaSoDoDonoTests(_Base):
    def _fecha_turno(self, esperado_q: int):
        if saida_q := esperado_q - cash.expected_before_count(self.shift):
            cash.record("cash_out", shift=self.shift, operator=self.fran, approved_by=self.joyce, amount_q=saida_q, reason="cofre")
        cash.record("drawer_open", shift=self.shift, operator=self.fran, reason="conferir troco", payload={"purpose": "no_sale"})
        with patch("shopman.backstage.services.cash_noncash.expected_by_method", return_value={"card": esperado_q, "pix": 0}):
            pos_service.close_cash_shift(
                actor_user=self.joyce, closing_amount_raw="80,00", noncash_count={"card": ["80,00"], "pix": "0"})

    def _le(self, pessoa: str) -> tuple[int, list, list]:
        response = self._client(User.objects.get(username=pessoa)).get(URL)
        corpo = json.dumps(response.json(), ensure_ascii=False)
        turnos = response.json().get("closing", {}).get("cash_review") or []
        quadro = [tuple(q.get(campo, "") for campo in CAMPOS) for turno in turnos for q in (turno, turno["noncash"][0])]
        return response.status_code, quadro, [marca for marca in DO_CAIXA if marca in corpo]

    def test_quem_le_o_caixa_em_cada_momento_do_dia(self):
        User.objects.create_superuser("dono", password="x")
        # A escolha que abre a diferença a quem fecha vale até o dia fechar, não depois.
        Shop.objects.update(defaults={"pos": {"cash_difference_audience": "owner_and_closers"}})
        for esperado_q, conta in CONTAS.items():
            with self.subTest(esperado_q=esperado_q), transaction.atomic():
                for pessoa in ("dono", "joyce"):  # joyce fecha o dia; fran só vende
                    self.assertEqual(self._le(pessoa)[:2], (200, []), f"turno aberto: {pessoa}")
                self._fecha_turno(esperado_q)
                for pessoa in ("dono", "joyce"):  # como já era: a gaveta sem o esperado
                    self.assertEqual(self._le(pessoa)[:2], (200, [("", *conta[1:]), conta]), f"turno encerrado: {pessoa}")
                self.assertEqual(self._le("fran"), (403, [], []))
                DayClosing.objects.create(date=timezone.localdate(), closed_by=self.joyce, data={"cash_shift_summary": _cash_shift_summary(timezone.localdate())})
                lidos = {pessoa: self._le(pessoa) for pessoa in ("dono", "joyce", "fran")}
                self.assertEqual(lidos, {
                    "dono": (200, [conta, conta], list(DO_CAIXA)), "joyce": (200, [], []), "fran": (403, [], [])})
                transaction.set_rollback(True)
