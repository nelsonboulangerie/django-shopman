"""Fundo de troco digitado errado: corrige com PIN de gerente e motivo, só antes da primeira venda.

Decisão do dono em 28/12/2026 ("Fazer como na prévia", DEV-2026-1967).
"""

from __future__ import annotations

import json
import uuid
from itertools import product
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from rest_framework.test import APIClient
from shopman.cashman import services as cash
from shopman.cashman.contrib.admin_unfold.admin import entry_detail
from shopman.cashman.models import Entry, Shift
from shopman.doorman.models import PinCredential

from shopman.backstage.projections.closing import _shift_causes
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

URL = "/api/v1/backstage/pos/cash/float-correction/"


class CorrigirFundoTests(TestCase):
    def setUp(self):
        loja = Shop.objects.create(name="Test", brand_name="Test")
        Channel.objects.create(ref="pdv", name="Balcão", shop=loja)
        self.fran = self._pessoa("fran", "operate_pos")
        self.gerente = self._pessoa("gerente", "operate_pos", "adjust_shift")
        PinCredential.set_for(self.gerente, "4321")
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="1500")

    def _pessoa(self, nome, *permissoes):
        user = get_user_model().objects.create_user(nome, password="x", is_staff=True)
        tipo = ContentType.objects.get_for_model(Shift)
        user.user_permissions.add(*Permission.objects.filter(content_type=tipo, codename__in=permissoes))
        return get_user_model().objects.get(pk=user.pk)

    def _corrige(self, valor=15000, motivo="Digitei errado", pin="4321", chave="", **mostrado):
        client = APIClient()
        client.force_authenticate(self.fran)
        bind_station(client, self.shift.terminal.ref)
        corpo = {"amount_q": valor, "reason": motivo, "client_request_id": chave or f"pos-cash:{uuid.uuid4().hex}",
            "shift": self.shift.pk, "previous_q": 150000} | mostrado
        if pin:
            corpo["manager_approval"] = {"username": "gerente", "pin": pin}
        return client.post(URL, corpo, format="json")

    def test_corrige_para_menos_e_guarda_quem_quanto_e_por_que(self):
        motivo = "Corrigi de R$ 1.500,00 para R$ 150,00. Somei a reserva."
        resposta = self._corrige(motivo=motivo)
        self.assertEqual(resposta.status_code, 200, resposta.content)
        self.assertEqual((resposta.json()["previous_q"], resposta.json()["float_q"]), (150000, 15000))
        self.assertEqual((cash.balance(self.shift), pos_service.recorded_float_q(self.shift)), (15000, 15000))
        abertura, linha = self.shift.entries.order_by("pk")
        self.assertEqual(abertura.amount_q, 150000)  # o livro não edita: o valor errado continua lá
        self.assertEqual((linha.parent, linha.operator, linha.approved_by), (abertura, self.fran, self.gerente))
        self.assertEqual([linha.payload[campo] for campo in ("previous_q", "corrected_q", "reason")], [150000, 15000, motivo])
        self.assertEqual(linha.reason, f"Correção do fundo: de R$ 1.500,00 para R$ 150,00. {motivo}")
        causa, = _shift_causes(self.shift, [linha])  # o Fim do dia diz o motivo inteiro, uma vez, e a hora
        self.assertTrue(causa.detail.startswith(f"de R$ 1.500,00 para R$ 150,00. {motivo} (às "), causa.detail)
        self.assertIn(linha.reason, entry_detail(linha))  # a linha do tempo do Admin

    def test_valor_e_motivo_sao_lidos_inteiros_ou_recusados_antes_do_pin(self):
        casos = [({"valor": ruim}, "Informe o valor certo.") for ruim in (None, "", "0", "15000", "150,00", "1\n2", "R$", -1, 150.0, 1.5, True, False, [15000], {})]
        casos += [({"valor": v}, "O fundo passa de R$ 100.000,00. Confira o valor.") for v in (10_000_001, 2**63 - 1, 2**63)]
        casos += [({"motivo": ruim}, "Informe o motivo da correção.") for ruim in ("", " \n", None, 0, 42, True, ["Digitei errado"], {})]
        casos += [({"motivo": m}, "O motivo passa do limite de 150 caracteres. Escreva mais curto.") for m in ("x" * 151, "x" * 150 + " ")]
        for corpo, frase in casos:
            for pin in ("", "0000", "4321"):  # sem PIN ou com PIN errado a recusa é a mesma: ela vem antes
                resposta = self._corrige(pin=pin, **corpo)
                self.assertEqual(resposta.status_code, 400, corpo)
                self.assertEqual(resposta.json()["detail"], frase, corpo)
        self.assertEqual(self.shift.entries.count(), 1)

        self.assertEqual(self._corrige(motivo="x" * 150).status_code, 200)
        self.assertEqual(self.shift.entries.last().reason, f"Correção do fundo: de R$ 1.500,00 para R$ 150,00. {'x' * 150}")
        for antes, valor in ((15000, 0), (0, 150050), (150050, 10_000_000)):
            self.assertEqual(self._corrige(valor, "  Digitei errado  ", previous_q=antes).json().get("float_q"), valor)
            self.assertEqual(self.shift.entries.last().payload["reason"], "  Digitei errado  ")  # como veio, sem aparar
        cash.record("cash_in", shift=self.shift, operator=self.fran, amount_q=100)
        self.assertFalse(cash.close_shift(self.shift, counted_q=0, actor=self.gerente).shift.is_open)  # no teto, o caixa fecha

    def test_sem_gerente_ou_com_o_mesmo_valor_nada_muda(self):
        self.assertIn(b"manager_approval_required", self._corrige(pin="").content)
        self.assertIn(b"manager_approval_invalid", self._corrige(pin="0000").content)
        self.assertEqual(self._corrige(150000).status_code, 400)
        self.assertEqual(self.shift.entries.count(), 1)

    def test_depois_da_primeira_venda_ou_movimento_o_servidor_recusa(self):
        # A venda no Pix não mexe na gaveta (efeito zero) e também fecha a correção.
        for tipo, valor, extra in (
            ("sale", 0, {"order_ref": "PDV-1"}),
            ("sale", 1000, {"order_ref": "PDV-2"}),
            ("cash_in", 500, {}),
            ("cash_out", -500, {"approved_by": self.gerente, "reason": "Cofre"}),
        ):
            with self.subTest(tipo=tipo, valor=valor):
                cash.record(tipo, shift=self.shift, operator=self.fran, amount_q=valor, **extra)
                linhas = self.shift.entries.count()

                resposta = self._corrige()

                self.assertEqual(resposta.status_code, 400, resposta.content)
                self.assertIn("antes da primeira venda", json.dumps(resposta.json(), ensure_ascii=False))
                self.assertEqual(self.shift.entries.count(), linhas)
                cash.close_shift(self.shift, counted_q=0, actor=self.fran)
                self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="1500")

    def test_o_mesmo_toque_duas_vezes_grava_uma_linha(self):
        chave = f"pos-cash:{uuid.uuid4().hex}"

        self.assertEqual([self._corrige(chave=chave).status_code for _ in range(2)], [200, 200])

        self.assertEqual(self.shift.entries.count(), 2)

    def test_corrige_para_mais_de_novo_e_o_caixa_aberto_sem_fundo(self):
        self.assertEqual(self._corrige(0).status_code, 200)
        self.assertEqual(self._corrige(20000, "Entrou mais troco", previous_q=0).status_code, 200)
        self.assertEqual((cash.balance(self.shift), pos_service.recorded_float_q(self.shift)), (20000, 20000))
        cash.close_shift(self.shift, counted_q=20000, actor=self.fran)
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="0")

        self.assertEqual(self._corrige(8000, previous_q=0).status_code, 200)

        self.assertEqual(pos_service.recorded_float_q(self.shift), 8000)

    def test_abrir_a_gaveta_ou_pedir_troco_nao_impede(self):
        cash.record("drawer_open", shift=self.shift, operator=self.fran, reason="Conferência", payload={"purpose": "no_sale"})
        cash.record("change_requested", shift=self.shift, operator=self.fran, payload={"amount_q": 5000})

        self.assertEqual(self._corrige().status_code, 200)

    def _mudou(self, **corpo):
        """O caixa não é o que a tela mostrou: nada se grava, nem a tentativa do PIN errado."""
        linhas = Entry.objects.count()
        resposta = self._corrige(pin="0000", **corpo)
        self.assertEqual((resposta.status_code, resposta.json()["error"]["code"]), (409, "cash_float_changed"), corpo)
        self.assertEqual((Entry.objects.count(), PinCredential.objects.get(user=self.gerente).attempts), (linhas, 0), corpo)

    def test_o_que_a_tela_mostrou_ja_nao_e_o_caixa_de_agora(self):
        for campo, ruim in product(("shift", "previous_q"), (None, "", str(150000), 150000.0, True, [150000])):
            self._mudou(**{campo: ruim})
        self.assertEqual(self._corrige(20000).status_code, 200)
        self._mudou(valor=20000)  # nem para o valor que já está lá
        relido = {"ok": True, "previous_q": 20000, "float_q": 15000, "reason": "Digitei errado"}
        self.assertEqual(self._corrige(previous_q=20000).json(), relido)  # assinado de novo, vale
        cash.record("cash_in", shift=self.shift, operator=self.fran, amount_q=100)
        self._mudou()  # trocado e com movimento: diz que mudou, não que passou da hora
        cash.close_shift(self.shift, counted_q=15100, actor=self.fran)
        self._mudou()  # nenhum caixa aberto
        pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="300")
        self._mudou(previous_q=30000)  # o fundo de agora com o turno de antes também não vale

    def test_troca_durante_a_conferencia_do_pin_e_pega_sob_a_trava(self):
        with patch("shopman.shop.services.pos.validate_manager_override", side_effect=lambda *_, **__: cash.close_shift(self.shift, counted_q=150000, actor=self.fran) and self.gerente):
            self.assertEqual(self._corrige().json()["error"]["code"], "cash_float_changed")

    def test_o_recibo_fala_primeiro_depois_o_caixa_mostrado_e_so_entao_o_pin(self):
        do_pin = {"certo": (200, None), "errado": (422, "manager_approval_invalid"), "travado": (429, "manager_approval_throttled")}
        for pedido, pin, trocou in product(("repetido", "outro conteúdo", "novo"), do_pin, (False, True)):
            self._corrige(150000, previous_q=cash.balance(self.shift))  # cada caso parte dos R$ 1.500,00 da tela
            gravado = self._corrige(chave=(chave := f"pos-cash:{uuid.uuid4().hex}")).json()
            if not trocou:
                self.assertEqual(self._corrige(150000, previous_q=15000).status_code, 200)
            linhas, uso = self.shift.entries.count(), {"count": 5 if pin == "travado" else 0, "limit": 5}
            with patch("shopman.backstage.api.operations._uso_do_pin_errado", return_value=uso):
                resposta = self._corrige(20000 if pedido == "outro conteúdo" else 15000, pin="0000" if pin == "errado" else "4321", chave="" if pedido == "novo" else chave)
            esperado = {"repetido": (200, None), "outro conteúdo": (409, "idempotency_conflict"), "novo": (409, "cash_float_changed") if trocou else do_pin[pin]}[pedido]
            caso, corpo, tentativas = (pedido, pin, trocou), resposta.json(), PinCredential.objects.get(user=self.gerente).attempts
            self.assertEqual((resposta.status_code, corpo.get("error", {}).get("code")), esperado, caso)
            self.assertEqual((tentativas, self.shift.entries.count() - linhas, corpo == gravado), (int(caso == ("novo", "errado", False)), int(caso == ("novo", "certo", False)), esperado[0] == 200), caso)
