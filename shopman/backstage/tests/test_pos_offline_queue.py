"""As bordas da fila de vendas guardadas que cada dispositivo declara (DEV-2026-298, #3758)."""

from __future__ import annotations

import json
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import dateparse
from rest_framework.test import APIClient
from shopman.cashman.models import Shift
from shopman.doorman.models import TrustedDevice
from shopman.orderman.models import Order
from shopman.utils.formatting import format_clock

from shopman.backstage.models import Workstation
from shopman.backstage.services import pos as pos_service
from shopman.backstage.services import pos_offline_queue
from shopman.backstage.services.exceptions import POSClosePending
from shopman.backstage.tests import test_pos_fila_de_outro_dispositivo as aceite
from shopman.backstage.tests.pos_test_runtime import bind_station

URL = "/api/v1/backstage/pos/offline-queue/"


class FilaDeclaradaTests(TestCase):
    setUp = aceite.FilaDeOutroDispositivoTests.setUp  # Fran no tablet, Joyce no balcão, o mesmo caixa

    def _post(self, body, client=None):
        return (client or self.tablet).post(URL, data=json.dumps(body), content_type="application/json")

    def _posto(self):
        return Workstation.objects.get(ref=self.shift.terminal.ref)

    def _offline(self):
        return [item for item in pos_service.close_pendencies(self.shift) if item["kind"] == "offline_sale"]

    def _assert_invalid(self, resp, field):
        self.assertEqual(resp.status_code, 400, resp.content)
        body = resp.json()
        self.assertEqual((body["error"]["code"], body["field"]), ("offline_queue_invalid", field))
        self.assertEqual(body["errors"], {field: [body["detail"]]})
        self.assertNotIn("offline_queue", self._posto().metadata)

    def test_corpo_invalido_e_recusado_sem_gravar(self):
        sale = self.sale
        for sales in ("off-1", [dict(sale, id=f"v{n}") for n in range(101)], [sale, sale], [dict(sale, id=" ")],
                      [dict(sale, id=7)], [dict(sale, id="x" * 121)], [dict(sale, total_q=True)],
                      [dict(sale, total_q=-1)], [dict(sale, total_q=12.5)],
                      [dict(sale, captured_at="2026-12-09T14:05:00")], [dict(sale, captured_at="não-é-data")],
                      [dict(sale, status="sent")], ["off-1"]):
            with self.subTest(sales=str(sales)[:40]):
                self._assert_invalid(self._post({"revision": 1, "sales": sales}), "sales")
        for revision in (True, -1, "3", 1.5, None):
            with self.subTest(revision=revision):
                self._assert_invalid(self._post({"revision": revision, "sales": []}), "revision")
        for body in ([sale], None, "off-1"):
            with self.subTest(body=body):
                self._assert_invalid(self._post(body), "sales")
        resp = self.tablet.post(URL, data="não é json", content_type="application/json")
        self.assertEqual((resp.status_code, set(resp.json()["errors"])), (400, {"non_field_errors"}))  # a recusa única do leitor

    def test_grava_so_o_conhecido_sem_apagar_o_resto_e_a_lista_vazia_fica(self):
        Workstation.objects.filter(ref=self.shift.terminal.ref).update(metadata={"gestor_board": {"columns": {}}})
        device = self.key.split(":")[1]
        resp = self._post({"revision": 1, "sales": [dict(self.sale, id=" off-1 ", extra="x")], "outra": 1})

        self.assertEqual(resp.json(), {"ok": True, "count": 1, "stale": False, "revision": 1})
        self.assertEqual(self._posto().metadata["gestor_board"], {"columns": {}})
        self.assertEqual(self._posto().metadata["offline_queue"][device]["sales"], [self.sale])
        self.assertEqual(self._post({"revision": 2, "sales": []}).json()["count"], 0)
        entry = self._posto().metadata["offline_queue"][device]
        self.assertEqual((set(entry), entry["revision"], entry["sales"]), ({"reported_at", "revision", "sales"}, 2, []))

    def test_sem_estacao_diz_o_que_resolve_e_sem_permissao_e_403(self):
        solto, sem_permissao = APIClient(), APIClient()
        solto.force_authenticate(self.fran)
        body = self._post({"revision": 1, "sales": [self.sale]}, client=solto).json()
        self.assertEqual((body["field"], body["errors"], body["error"]["code"]), ("", {}, "station_required"))
        self.assertTrue(body["error"]["recovery"])
        bind_station(solto, Workstation.objects.create(ref="expedicao", label="Expedição", kind="dispatch").ref)
        self.assertEqual(self._post({"revision": "x"}, client=solto).json()["error"]["code"], "station_required")

        sem_permissao.force_authenticate(get_user_model().objects.create_user("maria", password="x", is_staff=True))
        bind_station(sem_permissao, self.shift.terminal.ref)
        self.assertEqual(self._post({"revision": 1, "sales": [self.sale]}, client=sem_permissao).status_code, 403)
        self.assertEqual(self._posto().metadata, {})

    def test_detail_traz_valor_hora_e_o_que_fazer_e_rotulo_vazio(self):
        hora = format_clock(dateparse.parse_datetime(self.sale["captured_at"]))
        self._post({"revision": 1, "sales": [dict(self.sale, status="pending")]})
        pendente = self._offline()[0]["detail"]
        self._post({"revision": 2, "sales": [self.sale]})
        recusada = self._offline()[0]["detail"]
        self.assertIn(f"R$ 12,50, cobrada às {hora}. Ainda não enviada: abra o PDV nesse dispositivo", pendente)
        self.assertIn(f"R$ 12,50, cobrada às {hora}. Recusada ao enviar: resolva nesse dispositivo", recusada)

        TrustedDevice.objects.filter(pk=self.key.split(":")[1]).update(label="")
        self.assertEqual(self._offline()[0]["label"], "Venda guardada em outro dispositivo")

    def test_quem_some_e_quem_fica_na_lista(self):
        balcao_device = bind_station(self.balcao, self.shift.terminal.ref)  # o balcão também declara off-1
        self._post({"revision": 1, "sales": [self.sale]})
        self._post({"revision": 1, "sales": [self.sale]}, client=self.balcao)
        self.assertEqual(len(self._offline()), 2)  # o mesmo id em dois dispositivos: dois itens
        Order.objects.create(ref="WEB-1", channel_ref="web", status=Order.Status.COMPLETED, total_q=1250,
                             data={"client_request_id": "off-1"})
        self.assertEqual(len(self._offline()), 2)  # pedido de OUTRO canal não tira a venda
        balcao_device.revoke()
        self.assertEqual([item["key"] for item in self._offline()], [self.key])  # revogado some

    def test_a_segunda_conferencia_ve_a_venda_declarada_durante_o_fechamento(self):
        real, chamadas, lista = pos_service.close_pendencies, [], {"revision": 1, "sales": [self.sale]}

        def tablet_declara_depois_da_primeira(shift, **kwargs):
            chamadas.append(real(shift, **kwargs))
            if len(chamadas) == 1:
                pos_offline_queue.save(self.shift.terminal.ref, self.key.split(":")[1], lista)
            return chamadas[-1]

        with mock.patch.object(pos_service, "close_pendencies", side_effect=tablet_declara_depois_da_primeira):
            with self.assertRaises(POSClosePending) as ctx:
                pos_service.close_cash_shift(actor_user=self.joyce, closing_amount_raw="100,00")

        self.assertEqual(chamadas[0], [])
        self.assertEqual([item["key"] for item in ctx.exception.pendencies], [self.key])
        self.assertEqual(Shift.objects.get(pk=self.shift.pk).status, Shift.Status.OPEN)

