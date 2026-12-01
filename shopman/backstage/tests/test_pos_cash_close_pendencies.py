"""Fechar o caixa confere o que ficou pendurado; o fechamento do dia lê as causas (WP-E11).

P2-11 do plano de excelência do PDV: fechar o caixa não olhava comanda enviada à
cozinha, troco pedido nem devolução pendente. Agora o servidor lista o pendurado
(``close_pendencies``), o PDV mostra cada item pelo nome, e o fechamento só passa
com as chaves do que a tela mostrou (``acknowledged_pending``). O que aparecer
depois da última leitura da tela volta como 409 ``cash_close_pending``.

Depois do fechamento, o fechamento do dia (``build_day_closing``) mostra por turno
o que o livro mediu e que costuma explicar diferença na gaveta. A diferença e o
veredito da tolerância vêm juntos e só para quem a loja deixa ver (padrão: só o
dono, decisão de 30/11/2026): a Caixa e a gerência fecham às cegas e não conferem.
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.models import Shift
from shopman.orderman.models import Session

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import pos as pos_service
from shopman.backstage.services.exceptions import POSClosePending
from shopman.shop.models import Shop

User = get_user_model()
URL = "/api/v1/backstage/pos/cash/close/"


def _grant(user, model, codename):
    ct = ContentType.objects.get_for_model(model)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))
    return User.objects.get(pk=user.pk)


class _Base(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test", brand_name="Test")
        self.fran = _grant(User.objects.create_user("fran", password="x", is_staff=True), Shift, "operate_pos")
        self.joyce = _grant(
            _grant(User.objects.create_user("joyce", password="x", is_staff=True), Shift, "operate_pos"),
            DayClosing,
            "perform_closing",
        )
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="100,00")
        self.channel_ref = self.shift.terminal.channel_ref

    def _fired_tab(self, tab_ref="7"):
        return Session.objects.create(
            session_key=f"S-{tab_ref}",
            channel_ref=self.channel_ref,
            handle_type="pos_tab",
            handle_ref=tab_ref,
            state="open",
            data={"tab_ref": tab_ref, "fired_lines": ["L-1"]},
        )

    def _client(self, user):
        from shopman.backstage.tests.pos_test_runtime import bind_station

        client = APIClient()
        client.force_authenticate(user)
        bind_station(client, self.shift.terminal.ref)
        return client


class ClosePendenciesTests(_Base):
    def test_caixa_limpo_nao_tem_pendurado(self):
        self.assertEqual(pos_service.close_pendencies(self.shift), [])

    def test_comanda_que_foi_a_cozinha_aparece_pelo_nome(self):
        self._fired_tab("7")
        # Comanda aberta que NÃO foi à cozinha não é pendurado: ainda é venda em curso.
        Session.objects.create(
            session_key="S-8", channel_ref=self.channel_ref, handle_type="pos_tab",
            handle_ref="8", state="open", data={"tab_ref": "8"},
        )

        pendencies = pos_service.close_pendencies(self.shift)

        self.assertEqual([p["key"] for p in pendencies], ["tab:7"])
        self.assertEqual(pendencies[0]["kind"], "kitchen_tab")
        self.assertEqual(pendencies[0]["label"], "Comanda 7")
        self.assertIn("cozinha", pendencies[0]["detail"])

    def test_troco_pedido_e_nao_atendido_aparece(self):
        pos_service.request_change(operator=self.fran, amount_raw="50,00", denominations=[1000] * 5)

        pendencies = pos_service.close_pendencies(self.shift)

        self.assertEqual(len(pendencies), 1)
        self.assertEqual(pendencies[0]["kind"], "change_request")
        self.assertEqual(pendencies[0]["label"], "Troco de R$ 50,00")
        self.assertTrue(pendencies[0]["key"].startswith("change:"))

    def test_fechar_sem_ter_visto_o_pendurado_e_recusado_pelo_nome(self):
        self._fired_tab("7")

        with self.assertRaises(POSClosePending) as caught:
            pos_service.close_cash_shift(actor_user=self.joyce, closing_amount_raw="100,00")

        self.assertIn("Comanda 7", str(caught.exception))
        self.shift.refresh_from_db()
        self.assertEqual(self.shift.status, Shift.Status.OPEN)

    def test_fechar_com_o_pendurado_conferido_fecha(self):
        self._fired_tab("7")

        pos_service.close_cash_shift(
            actor_user=self.joyce, closing_amount_raw="100,00", acknowledged_pending=["tab:7"],
        )

        self.shift.refresh_from_db()
        self.assertEqual(self.shift.status, Shift.Status.CLOSED)

    def test_pendurado_novo_depois_da_leitura_da_tela_recusa_de_novo(self):
        self._fired_tab("7")
        self._fired_tab("9")

        with self.assertRaises(POSClosePending) as caught:
            pos_service.close_cash_shift(
                actor_user=self.joyce, closing_amount_raw="100,00", acknowledged_pending=["tab:7"],
            )

        self.assertEqual([p["key"] for p in caught.exception.pendencies], ["tab:9"])

    def test_api_responde_409_com_a_lista(self):
        self._fired_tab("7")

        resp = self._client(self.joyce).post(
            URL, {"closing_amount": "100,00", "client_request_id": "close-1"}, format="json",
        )

        self.assertEqual(resp.status_code, 409, resp.content)
        body = resp.json()
        self.assertEqual(body["error"]["code"], "cash_close_pending")
        self.assertIn("Comanda 7", body["detail"])
        self.assertEqual([p["key"] for p in body["error"]["pendencies"]], ["tab:7"])

        # A recusa não queima a chave: a mesma tentativa, agora com o conferido, fecha.
        resp = self._client(self.joyce).post(
            URL,
            {"closing_amount": "100,00", "client_request_id": "close-1", "acknowledged_pending": ["tab:7"]},
            format="json",
        )
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_projecao_do_pdv_leva_o_pendurado(self):
        from shopman.backstage.projections.pos import _close_pendencies

        self._fired_tab("7")

        rows = _close_pendencies(self.shift)

        self.assertEqual([(r.key, r.label) for r in rows], [("tab:7", "Comanda 7")])


class DayClosingCashReviewTests(_Base):
    def _close(self, amount="100,00"):
        # O veredito da tolerância nasce no ``shift_closed``, que o pacote manda no
        # ``on_commit``: o teste roda os callbacks como a transação real rodaria.
        with self.captureOnCommitCallbacks(execute=True):
            pos_service.close_cash_shift(actor_user=self.joyce, closing_amount_raw=amount)

    def test_turno_fechado_aparece_com_quem_fechou(self):
        self._close()

        review = build_day_closing(operator=self.joyce).cash_review

        self.assertEqual(len(review), 1)
        self.assertIn("por joyce", review[0].closed_display)
        self.assertEqual(review[0].causes, ())

    def test_causas_do_livro_aparecem_uma_a_uma(self):
        cash.record(
            "sale", shift=self.shift, operator=self.fran, amount_q=1200, order_ref="PDV-T1",
            payload={"method": "cash", "collection": "terminal", "intents": {}, "received_q": 10000, "change_q": 8800},
        )
        cash.record(
            "cash_out", shift=self.shift, operator=self.fran, approved_by=self.joyce,
            amount_q=-5000, reason="pagamento do gás",
        )
        cash.record(
            "drawer_open", shift=self.shift, operator=self.fran, reason="conferir troco",
            payload={"purpose": "no_sale"},
        )
        self._close("50,00")

        causes = build_day_closing(operator=self.joyce).cash_review[0].causes

        self.assertEqual([c.kind for c in causes], ["high_change", "cash_out_no_receipt", "drawer_no_sale"])
        self.assertIn("PDV-T1", causes[0].detail)
        self.assertIn("troco de R$ 88,00", causes[0].detail)
        self.assertIn("R$ 50,00", causes[1].detail)
        self.assertIn("pagamento do gás", causes[1].detail)
        self.assertIn("conferir troco", causes[2].detail)
        # Nenhuma linha usa travessão (regra de copy).
        for cause in causes:
            self.assertNotIn("—", cause.label + cause.detail)

    def test_saida_com_comprovante_impresso_nao_e_causa(self):
        entry = cash.record(
            "cash_out", shift=self.shift, operator=self.fran, approved_by=self.joyce,
            amount_q=-5000, reason="pagamento do gás",
        )
        pos_service.record_receipt_result(operator=self.fran, entry_id=entry.pk, status="printed")
        self._close("50,00")

        causes = build_day_closing(operator=self.joyce).cash_review[0].causes

        self.assertEqual(causes, ())

    def test_a_gerencia_nao_ve_a_diferenca(self):
        self._close("80,00")

        review = build_day_closing(operator=self.joyce).cash_review[0]

        self.assertEqual(review.difference_display, "")

    def _dono(self):
        return _grant(User.objects.create_user("dono", password="x", is_staff=True), Shift, "audit_shift")

    def test_o_dono_ve_a_diferenca_e_o_veredito_juntos(self):
        dono = self._dono()
        self._close("80,00")

        review = build_day_closing(operator=dono).cash_review[0]

        self.assertEqual(review.difference_display, "-R$ 20,00")
        self.assertEqual(review.verdict, "outside")
        self.assertEqual(review.verdict_display, "Fora da tolerância de R$ 2,00")

    def test_dentro_da_tolerancia(self):
        dono = self._dono()
        self._close("101,50")

        review = build_day_closing(operator=dono).cash_review[0]

        self.assertEqual(review.difference_display, "+R$ 1,50")
        self.assertEqual((review.verdict, review.verdict_display), ("within", "Dentro da tolerância de R$ 2,00"))

    def test_a_gerencia_nao_ve_nem_o_veredito_por_padrao(self):
        self._close("80,00")

        review = build_day_closing(operator=self.joyce).cash_review[0]

        self.assertEqual((review.difference_display, review.verdict, review.verdict_display), ("", "", ""))

    def test_a_loja_pode_abrir_para_quem_fecha_o_dia(self):
        shop = Shop.objects.get()
        shop.defaults = {"pos": {"cash_difference_audience": "owner_and_closers"}}
        shop.save(update_fields=["defaults"])
        self._close("80,00")

        joyce = build_day_closing(operator=self.joyce).cash_review[0]
        fran = build_day_closing(operator=self.fran).cash_review[0]

        self.assertEqual((joyce.difference_display, joyce.verdict), ("-R$ 20,00", "outside"))
        # Quem não fecha o dia segue sem ver, qualquer que seja a escolha.
        self.assertEqual((fran.difference_display, fran.verdict), ("", ""))

    def test_api_do_fechamento_do_dia_nao_manda_a_diferenca_a_gerencia(self):
        self._close("80,00")
        client = APIClient()
        client.force_authenticate(self.joyce)

        resp = client.get("/api/v1/backstage/closing/")

        self.assertEqual(resp.status_code, 200, resp.content)
        review = resp.json()["closing"]["cash_review"]
        self.assertEqual(len(review), 1)
        self.assertEqual(review[0]["difference_display"], "")
