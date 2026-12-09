"""Fechar o caixa vê a venda guardada em OUTRO dispositivo da gaveta (#3758, DEV-2026-298).

Parte do P2-11 do plano de excelência do PDV. A venda feita sem conexão fica na
fila do dispositivo que cobrou até o servidor devolver o pedido. O fechamento só
travava pela fila do navegador de quem fecha: com a venda guardada no tablet do
salão, a gerente fechava pelo balcão e o servidor não sabia de nada.

Agora cada dispositivo declara a fila dele (``POST pos/offline-queue/``), e o
fechamento nomeia cada venda guardada pelo dispositivo, como a comanda que foi à
cozinha: só fecha depois de a tela ter mostrado o item (``acknowledged_pending``).
Os testes usam dois dispositivos no MESMO caixa: o tablet (Fran) e o balcão (Joyce).
"""

from __future__ import annotations

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient
from shopman.cashman.models import Shift
from shopman.offerman.models import Listing
from shopman.orderman.models import Order

from shopman.backstage.models import DayClosing
from shopman.backstage.services import pos as pos_service
from shopman.backstage.tests.pos_test_runtime import bind_station
from shopman.shop.models import Channel, Shop

User = get_user_model()
QUEUE_URL = "/api/v1/backstage/pos/offline-queue/"
CLOSE_URL = "/api/v1/backstage/pos/cash/close/"
POS_URL = "/api/v1/backstage/pos/"
TABLET = "Tablet do salão"


def _grant(user, model, codename):
    ct = ContentType.objects.get_for_model(model)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))
    return User.objects.get(pk=user.pk)


class FilaDeOutroDispositivoTests(TestCase):
    def setUp(self):
        Shop.objects.create(name="Test", brand_name="Test")
        Channel.objects.create(
            ref="pdv", name="PDV", is_active=True,
            config={"payment": {"method": "cash", "timing": "external"}, "stock": {"check_on_commit": False}},
        )
        Listing.objects.create(ref="pdv", name="PDV", is_active=True)
        self.fran = _grant(User.objects.create_user("fran", password="x", is_staff=True), Shift, "operate_pos")
        self.joyce = _grant(
            _grant(User.objects.create_user("joyce", password="x", is_staff=True), Shift, "operate_pos"),
            DayClosing,
            "perform_closing",
        )
        self.shift = pos_service.open_cash_shift(operator=self.fran, opening_amount_raw="100,00")
        ref = self.shift.terminal.ref

        self.tablet = APIClient()
        self.tablet.force_authenticate(self.fran)
        device = bind_station(self.tablet, ref)
        device.label = TABLET
        device.save(update_fields=["label"])
        self.key = f"offline:{device.pk}:off-1"
        self.revision = 0

        self.balcao = APIClient()
        self.balcao.force_authenticate(self.joyce)
        bind_station(self.balcao, ref)

        self.sale = {
            "id": "off-1",
            "total_q": 1250,
            "captured_at": timezone.now().isoformat(),
            "status": "conflict",
        }

    def _tablet_declara(self, sales, revision=None):
        if revision is None:
            self.revision += 1
            revision = self.revision
        resp = self.tablet.post(QUEUE_URL, {"revision": revision, "sales": sales}, format="json")
        self.assertEqual(resp.status_code, 200, resp.content)
        return resp.json()

    def _fecha(self, request_id, acknowledged=None):
        body = {"closing_amount": "100,00", "client_request_id": request_id}
        if acknowledged is not None:
            body["acknowledged_pending"] = acknowledged
        return self.balcao.post(CLOSE_URL, body, format="json")

    def _turno(self):
        self.shift.refresh_from_db()
        return self.shift.status

    def test_venda_guardada_no_tablet_segura_o_fechamento_do_balcao(self):
        self._tablet_declara([self.sale])

        resp = self._fecha("close-1")

        self.assertEqual(resp.status_code, 409, resp.content)
        error = resp.json()["error"]
        self.assertEqual(error["code"], "cash_close_pending")
        self.assertEqual([item["key"] for item in error["pendencies"]], [self.key])
        self.assertEqual(error["pendencies"][0]["kind"], "offline_sale")
        self.assertEqual(error["pendencies"][0]["label"], f"Venda guardada em {TABLET}")
        self.assertEqual(self._turno(), Shift.Status.OPEN)

    def test_a_leitura_do_balcao_nomeia_a_venda_do_tablet(self):
        self._tablet_declara([{**self.sale, "status": "pending"}])

        resp = self.balcao.get(POS_URL)

        self.assertEqual(resp.status_code, 200, resp.content)
        items = {item["key"]: item for item in resp.json()["pos"]["cash_runtime"]["close_pendencies"]}
        self.assertIn(self.key, items)
        self.assertEqual(items[self.key]["label"], f"Venda guardada em {TABLET}")

    def test_conferida_pelo_nome_o_caixa_fecha(self):
        self._tablet_declara([self.sale])

        resp = self._fecha("close-2", acknowledged=[self.key])

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._turno(), Shift.Status.CLOSED)

    def test_a_venda_que_chegou_sai_da_lista(self):
        self._tablet_declara([self.sale])
        Order.objects.create(
            ref="PED-OFF-1",
            channel_ref=self.shift.terminal.channel_ref,
            status=Order.Status.COMPLETED,
            total_q=1250,
            data={"client_request_id": "off-1"},
        )

        keys = [item["key"] for item in pos_service.close_pendencies(self.shift)]
        self.assertNotIn(self.key, keys)

        resp = self._fecha("close-3")

        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._turno(), Shift.Status.CLOSED)

    def test_a_lista_vazia_do_tablet_tira_a_venda(self):
        self._tablet_declara([self.sale])
        self._tablet_declara([])

        keys = [item["key"] for item in pos_service.close_pendencies(self.shift)]

        self.assertFalse([key for key in keys if key.startswith("offline:")], keys)

    def test_lista_atrasada_nao_apaga_a_venda(self):
        self._tablet_declara([self.sale], revision=2)
        atrasada = self._tablet_declara([], revision=1)

        self.assertIs(atrasada["stale"], True)
        resp = self._fecha("close-5")
        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual([item["key"] for item in resp.json()["error"]["pendencies"]], [self.key])

    def test_dispositivo_sem_estacao_nao_declara_fila(self):
        solto = APIClient()
        solto.force_authenticate(self.fran)

        resp = solto.post(QUEUE_URL, {"revision": 1, "sales": [self.sale]}, format="json")

        self.assertEqual(resp.status_code, 409, resp.content)
        self.assertEqual(resp.json()["error"]["code"], "station_required")
        resp = self._fecha("close-4")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._turno(), Shift.Status.CLOSED)
