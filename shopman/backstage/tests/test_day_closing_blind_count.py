from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.test import TestCase
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.offerman.models import Product
from shopman.stockman import Position, Quant
from shopman.stockman.models import Batch, Move
from shopman.stockman.services.movements import StockMovements

from shopman.backstage.models import DayClosing


def _make_shop():
    from shopman.shop.models import Shop

    return Shop.objects.get_or_create(name="Test Shop", defaults={"brand_name": "Test"})[0]


def _grant_closing_perm(user):
    ct = ContentType.objects.get_for_model(DayClosing)
    perm = Permission.objects.get(content_type=ct, codename="perform_closing")
    user.user_permissions.add(perm)


class DayClosingBlindCountTests(TestCase):
    """Contagem cega via a API headless do fechamento (antesala do PDV).

    A tela Admin/Unfold foi removida (ADMIN-ROLE-PLAN WP-ADM-3); a superfície é
    `pos-nuxt /session/closing` sobre `GET/POST /api/v1/backstage/closing/`. A
    cegueira visual (não exibir o disponível ao operador) é contrato da PÁGINA
    (vitest do pos-nuxt); aqui garantimos a semântica do registro: reported vs
    applied sem clamp silencioso, o destino da sobra decidido pelo LOTE (C4 —
    write-off, nunca mudança de posição) e o gate por permissão.
    """

    def setUp(self) -> None:
        _make_shop()
        User = get_user_model()
        self.staff = User.objects.create_user(username="closing", password="x", is_staff=True)
        _grant_closing_perm(self.staff)
        self.client.force_login(self.staff)

        self.today = timezone.localdate()
        self.loja = Position.objects.create(ref="loja", name="Loja", is_saleable=True)
        # Pão que aguenta o dia seguinte: shelf_life 1, lote vencendo AMANHÃ.
        self.keeper = Product.objects.create(
            sku="PAO-FICA",
            name="Pão que fica",
            shelf_life_days=1,
        )
        Batch.objects.create(
            sku=self.keeper.sku,
            ref="FICA-LOTE",
            expiry_date=self.today + timedelta(days=1),
        )
        StockMovements.receive(
            quantity=3,
            sku=self.keeper.sku,
            position=self.loja,
            batch="FICA-LOTE",
            reason="fornada de hoje",
        )
        # Pão do dia SEM lote: a validade implícita é o próprio dia.
        self.day_bread = Product.objects.create(
            sku="PAO-DO-DIA",
            name="Pão do dia",
            shelf_life_days=0,
        )
        StockMovements.receive(
            quantity=2,
            sku=self.day_bread.sku,
            position=self.loja,
            reason="fornada de hoje",
        )
        # Os dois pães são PRODUZIDOS NA CASA: ficha ativa é o que os põe na
        # contagem do fechamento.
        for product in (self.keeper, self.day_bread):
            Recipe.objects.create(ref=f"ficha-{product.sku}", name=product.name, output_sku=product.sku, batch_size=10)
        # Revenda: vende no balcão, tem estoque, e NÃO se conta todo dia.
        self.resale = Product.objects.create(sku="GELEIA-POTE", name="Geleia em pote", shelf_life_days=180)
        StockMovements.receive(quantity=6, sku=self.resale.sku, position=self.loja, reason="recebimento")

    def test_closing_projection_classifies_by_lot(self) -> None:
        from shopman.backstage.projections.closing import build_day_closing

        resp = self.client.get("/api/v1/backstage/closing/")

        self.assertEqual(resp.status_code, 200)
        closing = resp.json()["closing"]
        self.assertFalse(closing["already_closed"])
        by_sku = {it["sku"]: it for it in closing["items"]}
        self.assertEqual(by_sku[self.keeper.sku]["classification"], "keep")
        self.assertEqual(by_sku[self.day_bread.sku]["classification"], "expired")

        # As quantidades por lote existem na projection (o registro precisa
        # delas), mas não saem na API antes da contagem.
        items = {it.sku: it for it in build_day_closing().items}
        self.assertEqual(items[self.keeper.sku].qty_expiring, 0)
        self.assertEqual(items[self.day_bread.sku].qty_expiring, 2)

    def test_gerente_get_before_count_carries_no_answer_key_and_no_money(self) -> None:
        """Fechamento às cegas: o gerente (perform_closing) não recebe, nem no
        JSON cru, o esperado por SKU nem dinheiro do caixa.

        A tela já não mostrava; o servidor mandava — e a aba de rede é tela.
        Dinheiro (esperado, diferença, mix de meios) é do relatório do Dono
        (``cashman.audit_shift``), nunca do fechamento.
        """
        from shopman.cashman import services as cash
        from shopman.cashman.models import Terminal

        shift = cash.open_shift(operator=self.staff, terminal=Terminal.default(), float_q=10_000)
        cash.close_shift(shift, counted_q=9_000, actor=self.staff)

        resp = self.client.get("/api/v1/backstage/closing/")

        self.assertEqual(resp.status_code, 200)
        raw = resp.content.decode()
        for leaked in (
            "qty_available",
            "total_available",
            "qty_expiring",
            "qty_nonconforming",
            "production_summary",
            "cash_shift_summary",
            "expected_amount_q",
            "difference_q",
            "blind_closing_amount_q",
            "payment_method_totals",
            "total_q",
            "total_display",
        ):
            self.assertNotIn(leaked, raw)
        closing = resp.json()["closing"]
        self.assertEqual(
            {it["sku"] for it in closing["items"]}, {self.keeper.sku, self.day_bread.sku},
        )

    def test_after_the_count_quantities_return_but_money_never_does(self) -> None:
        self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "3", self.day_bread.sku: "2"}},
            content_type="application/json",
        )

        raw = self.client.get("/api/v1/backstage/closing/").content.decode()

        self.assertIn("production_summary", raw)
        for leaked in ("cash_shift_summary", "expected_amount_q", "difference_q", "payment_method_totals"):
            self.assertNotIn(leaked, raw)

    def test_closing_counts_only_what_the_house_produces(self) -> None:
        """Revenda não entra na contagem do dia; o estoque dela fica intacto."""
        closing = self.client.get("/api/v1/backstage/closing/").json()["closing"]

        skus = {it["sku"] for it in closing["items"]}
        self.assertEqual(skus, {self.keeper.sku, self.day_bread.sku})

        resp = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "3", self.day_bread.sku: "2"}},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)
        rows = {row["sku"] for row in DayClosing.objects.get().data["items"]}
        self.assertNotIn(self.resale.sku, rows)
        self.assertEqual(Quant.objects.get(sku=self.resale.sku, position=self.loja).quantity, 6)

    def test_closing_api_requires_perform_closing_permission(self) -> None:
        User = get_user_model()
        other = User.objects.create_user(username="no-perm", password="x", is_staff=True)
        self.client.force_login(other)

        resp = self.client.get("/api/v1/backstage/closing/")

        self.assertEqual(resp.status_code, 403)

    def test_closing_writes_off_by_lot_and_never_moves_the_rest(self) -> None:
        """C4: vencido vira WASTE carimbado; o que tem validade FICA no lugar."""
        resp = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "3", self.day_bread.sku: "5"}},
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["ok"])
        closing = DayClosing.objects.get()
        rows = {row["sku"]: row for row in closing.data["items"]}

        # O pão com validade fica: nada baixado, nada movido.
        keeper_row = rows[self.keeper.sku]
        self.assertEqual(keeper_row["qty_kept"], 3)
        self.assertEqual(keeper_row["qty_expired"], 0)
        keeper_quant = Quant.objects.get(sku=self.keeper.sku, position=self.loja)
        self.assertEqual(keeper_quant.quantity, 3)

        # O pão do dia vence hoje: write-off SEM clamp silencioso no reporte.
        day_row = rows[self.day_bread.sku]
        self.assertEqual(day_row["qty_reported"], 5)
        self.assertEqual(day_row["qty_applied"], 2)
        self.assertEqual(day_row["qty_discrepancy"], 3)
        self.assertEqual(day_row["qty_expired"], 2)
        day_quant = Quant.objects.get(sku=self.day_bread.sku, position=self.loja)
        self.assertEqual(day_quant.quantity, 0)
        self.assertTrue(
            Move.objects.filter(
                quant=day_quant,
                reason=f"perda_vencido:{self.today}",
            ).exists()
        )

    def test_nonconforming_leftover_is_written_off_with_its_own_reason(self) -> None:
        """Lote marcado não vai para o dia seguinte — mesmo com validade."""
        Batch.objects.create(
            sku=self.keeper.sku,
            ref="MARCADO-LOTE",
            expiry_date=self.today + timedelta(days=1),
            nonconformity_reason="Assou demais",
            nonconformity_percent=20,
        )
        StockMovements.receive(
            quantity=2,
            sku=self.keeper.sku,
            position=self.loja,
            batch="MARCADO-LOTE",
            reason="sublote com desconto",
        )

        resp = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "5", self.day_bread.sku: "2"}},
            content_type="application/json",
        )

        self.assertEqual(resp.status_code, 200)
        closing = DayClosing.objects.get()
        row = next(r for r in closing.data["items"] if r["sku"] == self.keeper.sku)
        self.assertEqual(row["qty_nonconforming"], 2)
        self.assertEqual(row["qty_kept"], 3)
        marked_quant = Quant.objects.get(sku=self.keeper.sku, batch="MARCADO-LOTE")
        self.assertEqual(marked_quant.quantity, 0)
        self.assertTrue(
            Move.objects.filter(
                quant=marked_quant,
                reason=f"perda_nao_conformidade:{self.today}",
            ).exists()
        )

    def test_reason_without_markdown_is_not_written_off(self) -> None:
        Batch.objects.create(
            sku=self.keeper.sku,
            ref="OK-COM-OBSERVACAO",
            expiry_date=self.today + timedelta(days=1),
            quality_grade_ref="excellent",
            nonconformity_reason="Casca irregular",
            nonconformity_percent=0,
        )
        StockMovements.receive(
            quantity=2,
            sku=self.keeper.sku,
            position=self.loja,
            batch="OK-COM-OBSERVACAO",
            reason="qualidade OK com observação",
        )

        response = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "5", self.day_bread.sku: "2"}},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        observed_quant = Quant.objects.get(
            sku=self.keeper.sku,
            batch="OK-COM-OBSERVACAO",
        )
        self.assertEqual(observed_quant.quantity, 2)
        row = next(item for item in DayClosing.objects.get().data["items"] if item["sku"] == self.keeper.sku)
        self.assertEqual(row["qty_nonconforming"], 0)

    def test_writeoffs_land_as_waste_not_adjust(self) -> None:
        """Perda de fim de dia entra no ledger como WASTE.

        Sem isso o write-off cai no ADJUST default do ``issue()`` e some de
        qualquer leitura de perda agrupada por tipo de movimento — que é
        exatamente a leitura que o write-off por motivo existe para alimentar.
        """
        Batch.objects.create(
            sku=self.keeper.sku,
            ref="MARCADO-KIND",
            expiry_date=self.today + timedelta(days=1),
            nonconformity_reason="Assou demais",
            nonconformity_percent=20,
        )
        StockMovements.receive(
            quantity=2,
            sku=self.keeper.sku,
            position=self.loja,
            batch="MARCADO-KIND",
            reason="sublote com desconto",
        )

        resp = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "5", self.day_bread.sku: "2"}},
            content_type="application/json",
        )
        self.assertEqual(resp.status_code, 200)

        writeoffs = Move.objects.filter(reason__startswith="perda_")
        self.assertTrue(writeoffs.exists(), "o fechamento não gerou write-off")
        for move in writeoffs:
            self.assertEqual(
                move.kind,
                Move.Kind.WASTE,
                f"write-off {move.reason!r} entrou como {move.kind!r}",
            )
        # E as duas famílias de motivo continuam distinguíveis no ledger.
        self.assertTrue(writeoffs.filter(reason=f"perda_nao_conformidade:{self.today}").exists())
        self.assertTrue(writeoffs.filter(reason=f"perda_vencido:{self.today}").exists())

    def test_closing_twice_returns_conflict(self) -> None:
        first = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "0", self.day_bread.sku: "0"}},
            content_type="application/json",
        )
        self.assertEqual(first.status_code, 200)

        second = self.client.post(
            "/api/v1/backstage/closing/",
            {"closing_date": timezone.localdate().isoformat(), "quantities": {self.keeper.sku: "0", self.day_bread.sku: "0"}},
            content_type="application/json",
        )

        self.assertEqual(second.status_code, 409)
        self.assertEqual(DayClosing.objects.count(), 1)

    def test_admin_day_closing_route_is_gone(self) -> None:
        with self.assertRaises(NoReverseMatch):
            reverse("admin_console_day_closing")
