"""O "quando" perguntado na ABERTURA do atendimento, não no pagamento.

O agendamento acontece com o operador no telefone: ele ainda nem lançou tudo, e
já precisa dizer ao cliente "quinta às 10h, pode ser?". A review só responde no
checkout — ficar sem resposta até lá é o que empurrava a data para o fim do
fluxo, onde ela nunca deveria ter morado.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.utils import timezone
from shopman.cashman.models import Shift
from shopman.craftsman.models import Recipe, WorkOrder
from shopman.offerman.models import Product

from shopman.shop.models import Channel, Shop

URL = "/api/v1/backstage/pos/schedule/"

ABERTO_TODO_DIA = {
    day: {"open": "08:00", "close": "18:00"}
    for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
}


class POSScheduleTests(TestCase):
    def setUp(self) -> None:
        super().setUp()
        Shop.objects.create(
            name="Nelson",
            brand_name="Nelson",
            opening_hours=ABERTO_TODO_DIA,
            defaults={
                "pickup_slots": [
                    {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                    {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                    {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
                ]
            },
        )
        Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={})
        Product.objects.create(sku="CR", name="Croissant", base_price_q=900)
        Product.objects.create(
            sku="BF",
            name="Baguette de Tradition",
            base_price_q=1600,
            metadata={"ready_from": "12:00"},
        )
        user = get_user_model().objects.create_user("op", password="x", is_staff=True)
        ct = ContentType.objects.get_for_model(Shift)
        user.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))
        self.client.force_login(user)
        self.amanha = (timezone.localdate() + timedelta(days=1)).isoformat()

    def test_exige_permissao_de_balcao(self) -> None:
        self.client.logout()
        outro = get_user_model().objects.create_user("visita", password="x", is_staff=True)
        self.client.force_login(outro)

        self.assertEqual(self.client.get(URL).status_code, 403)

    def test_oferece_as_datas_operantes(self) -> None:
        payload = self.client.get(URL).json()

        self.assertTrue(payload["ok"])
        self.assertEqual(payload["today"], timezone.localdate().isoformat())
        self.assertIn(self.amanha, payload["available_dates"])

    def test_data_em_branco_e_hoje(self) -> None:
        self.assertEqual(self.client.get(URL).json()["date"], timezone.localdate().isoformat())

    def test_data_ilegivel_cai_em_hoje_em_vez_de_estourar(self) -> None:
        """A tela nunca fica sem resposta por causa de um parâmetro torto."""
        resposta = self.client.get(URL, {"date": "amanhã"})

        self.assertEqual(resposta.status_code, 200)
        self.assertEqual(resposta.json()["date"], timezone.localdate().isoformat())

    def test_a_ENCOMENDA_sai_nos_slots_canonicos(self) -> None:
        """Data futura = turno, ou "Sem horário marcado" (pedido grande). HOJE é a meia hora."""
        payload = self.client.get(URL, {"date": self.amanha}).json()

        self.assertEqual(
            [w["ref"] for w in payload["windows"]], ["slot-09", "slot-12", "slot-15", "no-set-time"]
        )
        self.assertEqual(payload["grid"], "canonical")
        self.assertTrue(all(w["enabled"] for w in payload["windows"]))

    def test_HOJE_sai_na_meia_hora_do_expediente(self) -> None:
        payload = self.client.get(URL).json()

        self.assertEqual(payload["grid"], "half_hour")

    def test_a_baguete_desabilita_a_manha_e_diz_por_que(self) -> None:
        """O carrinho entra na pergunta: a janela oferecível DEPENDE do que tem
        dentro. É a falha que o dono chamou de gravíssima."""
        payload = self.client.get(URL, {"date": self.amanha, "skus": "BF,CR"}).json()

        por_ref = {w["ref"]: w for w in payload["windows"]}
        self.assertFalse(por_ref["slot-09"]["enabled"])
        self.assertEqual(
            por_ref["slot-09"]["reason"],
            "Baguette de Tradition disponível a partir das 12h.",
        )
        self.assertTrue(por_ref["slot-12"]["enabled"])
        self.assertEqual(payload["earliest_window_ref"], "slot-12")
        self.assertEqual(payload["ready_at"], "12:00")
        self.assertEqual(payload["bottleneck_name"], "Baguette de Tradition")

    def test_a_hora_vem_da_fornada_de_hoje_e_a_frase_e_da_loja(self) -> None:
        """A fornada que já saiu hoje vence a declaração fixa e a mediana.

        A declaração (12h) e a mediana dos últimos dias (8h) são estimativas; o
        lote que terminou às 15h é o fato vivo. A frase do PRODUTO é a da loja,
        "disponível a partir das", nunca a de forno ("sai às").
        """
        today = timezone.localdate()
        tz = timezone.get_current_timezone()
        recipe = Recipe.objects.create(
            ref="baguete-tradicao",
            name="Baguette de Tradition",
            output_sku="BF",
            batch_size=Decimal("10"),
        )
        for days_ago in range(1, 4):
            day = today - timedelta(days=days_ago)
            WorkOrder.objects.create(
                recipe=recipe,
                output_sku="BF",
                quantity=Decimal("10"),
                finished=Decimal("10"),
                status=WorkOrder.Status.FINISHED,
                target_date=day,
                started_at=datetime.combine(day, time(5, 0), tzinfo=tz),
                finished_at=datetime.combine(day, time(8, 0), tzinfo=tz),
            )
        # Duas fornadas fechadas hoje: a segunda é a que manda. A candidata mais
        # tarde vence, então prometer 12h (a declaração) com o lote das 10h e o
        # das 15h já fechados seria prometer antes de o último existir.
        for hour in (10, 15):
            WorkOrder.objects.create(
                recipe=recipe,
                output_sku="BF",
                quantity=Decimal("10"),
                finished=Decimal("10"),
                status=WorkOrder.Status.FINISHED,
                target_date=today,
                started_at=datetime.combine(today, time(hour - 1, 0), tzinfo=tz),
                finished_at=datetime.combine(today, time(hour, 0), tzinfo=tz),
            )

        # O grid de HOJE corta as janelas que o relógio já passou; às 06h a
        # grade ainda tem as nove, e o corte é só o da prontidão.
        cedo = datetime.combine(today, time(6, 0), tzinfo=tz)
        with patch("django.utils.timezone.now", return_value=cedo):
            payload = self.client.get(URL, {"skus": "BF"}).json()

        por_ref = {w["ref"]: w for w in payload["windows"]}
        self.assertEqual(payload["ready_at"], "15:00")
        self.assertFalse(por_ref["09:00-09:30"]["enabled"])
        self.assertEqual(
            por_ref["09:00-09:30"]["reason"],
            "Baguette de Tradition disponível a partir das 15h.",
        )
        self.assertTrue(por_ref["15:00-15:30"]["enabled"])

    def test_carrinho_sem_prontidao_nao_restringe(self) -> None:
        payload = self.client.get(URL, {"date": self.amanha, "skus": "CR"}).json()

        self.assertTrue(all(w["enabled"] for w in payload["windows"]))
        self.assertEqual(payload["ready_at"], "")

    def test_skus_em_branco_na_lista_sao_ignorados(self) -> None:
        payload = self.client.get(URL, {"date": self.amanha, "skus": "BF,,  ,CR"}).json()

        self.assertEqual(payload["bottleneck_name"], "Baguette de Tradition")
