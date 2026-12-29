"""Últimas vendas do PDV: as 24 horas inteiras, em páginas, sem repetir nem pular."""

from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order

from shopman.shop.models import Channel, Shop


class POSRecentSalesPagesTests(TestCase):
    def setUp(self) -> None:
        super().setUp()
        Shop.objects.create(name="Test Shop", brand_name="Test")
        Channel.objects.create(ref="pdv", name="PDV", is_active=True, config={})
        user = get_user_model().objects.create_user("op", password="x", is_staff=True)
        user.user_permissions.add(
            Permission.objects.get(content_type__app_label="cashman", codename="operate_pos")
        )
        self.client.force_login(user)
        self.now = timezone.now()

    def _sale(self, ref: str, *, minutes_ago: int, **fields) -> None:
        order = Order.objects.create(
            ref=ref, channel_ref="pdv", session_key=f"s-{ref}", status=Order.Status.COMPLETED, total_q=1500, data={}
        )
        # O ``save`` carimba a saída com o relógio de agora: a venda é toda daquele minuto.
        moment = self.now - timedelta(minutes=minutes_ago)
        Order.objects.filter(pk=order.pk).update(
            **{"created_at": moment, "dispatched_at": None, "completed_at": moment, **fields}
        )

    def _page(self, before: str = "", *, status: int = 200) -> dict:
        response = self.client.get(
            reverse("api-backstage-pos-recent-sales"), {"before": before} if before else {}
        )
        self.assertEqual(response.status_code, status, response.content)
        return response.json()

    def _walk(self, page: dict) -> list[str]:
        refs = [sale["order_ref"] for sale in page["sales"]]
        for _ in range(10):
            if not page.get("has_more"):
                break
            page = self._page(page["sales"][-1]["position"])
            refs += [sale["order_ref"] for sale in page["sales"]]
        return refs

    def test_the_whole_window_comes_newest_first_in_pages(self) -> None:
        # Três vendas por minuto: o mesmo instante cai dos dois lados do corte da página.
        for index in range(45):
            self._sale(f"V-{index:02d}", minutes_ago=100 - index // 3)
        self._sale("V-ONTEM", minutes_ago=25 * 60)

        first = self._page()

        self.assertEqual(len(first["sales"]), 20)
        self.assertEqual(self._walk(first), [f"V-{index:02d}" for index in reversed(range(45))])

    def test_a_sale_between_two_pages_neither_repeats_nor_skips(self) -> None:
        for index in range(30):
            self._sale(f"V-{index:02d}", minutes_ago=100 - index)
        first = self._page()
        # Uma venda nova, e a encomenda antiga que sai agora sobe para o topo.
        self._sale("V-NOVA", minutes_ago=0)
        Order.objects.filter(ref="V-05").update(completed_at=self.now)

        refs = self._walk(first)

        self.assertEqual(refs, [f"V-{index:02d}" for index in reversed(range(30)) if index != 5])
        self.assertEqual({sale["order_ref"] for sale in self._page()["sales"][:2]}, {"V-NOVA", "V-05"})

    def test_a_position_that_is_not_of_the_list_is_refused(self) -> None:
        body = self._page("ontem", status=400)
        self.assertEqual(body["field"], "before")
        self.assertEqual(body["errors"]["before"], [body["detail"]])
