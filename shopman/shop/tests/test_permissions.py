"""Granular RBAC permission tests — WP-GAP-13.

Covers:
- Staff without perm → 403 on protected endpoints
- Staff with correct perm → 200
- Superuser passes all endpoints
- Group Caixa: POS+orders OK, KDS 403
- Group Cozinha: KDS OK, production and POS 403
- Group Produção: production OK, KDS and POS 403
- Group Gerente: orders+pos+closing+customers OK, catalog 403
- setup_groups command is idempotent
- All 4 groups created by migration with correct perms
"""

from __future__ import annotations

import re

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase

User = get_user_model()


def _staff(username, password="test", permissions=None):
    u = User.objects.create_user(username=username, password=password, is_staff=True)
    for perm in permissions or []:
        u.user_permissions.add(perm)
    return u


def _get_perm(app_label, model, codename):
    from django.contrib.contenttypes.models import ContentType
    ct = ContentType.objects.get(app_label=app_label, model=model)
    return Permission.objects.get(content_type=ct, codename=codename)


def _create_shop():
    from shopman.shop.models import Shop
    return Shop.objects.create(
        name="Test Shop",
        default_ddd="11",
        currency="BRL",
        timezone="America/Sao_Paulo",
    )


# Operator RBAC is now exercised on the headless API the dedicated apps consume:
#   orders → /api/v1/backstage/orders/   (gate: shop.manage_orders)
#   KDS    → /api/v1/backstage/kds/<ref>/ (gate: backstage.operate_kds)
#   POS    → /api/v1/backstage/pos/       (gate: cashman.operate_pos)
# DRF returns 403 for unauthenticated/forbidden (no login redirect).
ORDERS_URL = "/api/v1/backstage/orders/"
POS_URL = "/api/v1/backstage/pos/"
PRODUCTION_URL = "/api/v1/backstage/production/"


def _kds_board_url():
    """Create a KDS station and return its operate_kds-gated board URL."""
    from shopman.backstage.models import KDSInstance

    inst = KDSInstance.objects.create(ref="perm-kds", name="Preparo", type="prep")
    return f"/api/v1/backstage/kds/{inst.ref}/"



def _ensure_groups():
    """Os grupos vêm do descritor da Instância, aplicado pelo ``setup_groups`` (release).

    Antes vinham de data migrations, e o banco de teste os herdava sem ninguém
    pedir — dependência invisível que o reset de migrações expôs.
    """
    from django.core.management import call_command

    call_command("setup_groups", verbosity=0)


class TestManageOrdersPerm(TestCase):
    def setUp(self):
        self.client = Client()
        self.perm = _get_perm("shop", "shop", "manage_orders")
        _create_shop()

    def test_staff_without_perm_gets_403(self):
        u = _staff("staff_no_perm")
        self.client.force_login(u)
        resp = self.client.get(ORDERS_URL)
        self.assertEqual(resp.status_code, 403)

    def test_staff_with_perm_gets_200(self):
        u = _staff("staff_with_perm", permissions=[self.perm])
        self.client.force_login(u)
        resp = self.client.get(ORDERS_URL)
        self.assertEqual(resp.status_code, 200)

    def test_superuser_passes(self):
        u = User.objects.create_superuser("super", password="test")
        self.client.force_login(u)
        resp = self.client.get(ORDERS_URL)
        self.assertEqual(resp.status_code, 200)

    def test_unauthenticated_is_blocked(self):
        # DRF API gate returns 403 for unauthenticated (no login redirect).
        resp = self.client.get(ORDERS_URL)
        self.assertEqual(resp.status_code, 403)


class TestOperateKdsPerm(TestCase):
    def setUp(self):
        self.client = Client()
        self.perm = _get_perm("backstage", "kdsticket", "operate_kds")
        _create_shop()

    def test_staff_without_perm_gets_403(self):
        url = _kds_board_url()
        u = _staff("kds_no_perm")
        self.client.force_login(u)
        # KDS board is operational like POS: requires operate_kds.
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_staff_with_perm_gets_200(self):
        url = _kds_board_url()
        u = _staff("kds_op", permissions=[self.perm])
        self.client.force_login(u)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_superuser_passes(self):
        url = _kds_board_url()
        u = User.objects.create_superuser("super_kds", password="test")
        self.client.force_login(u)
        self.assertNotEqual(self.client.get(url).status_code, 403)


@pytest.mark.channels("pdv")
class TestOperatePosPerm(TestCase):
    def setUp(self):
        self.client = Client()
        self.perm = _get_perm("cashman", "shift", "operate_pos")
        _create_shop()  # required: OnboardingMiddleware redirects /gestor/ if no Shop

    def test_staff_without_perm_gets_403(self):
        u = _staff("pos_no_perm")
        self.client.force_login(u)
        resp = self.client.get("/api/v1/backstage/pos/")
        self.assertEqual(resp.status_code, 403)

    def test_staff_with_perm_gets_200(self):
        u = _staff("pos_op", permissions=[self.perm])
        self.client.force_login(u)
        resp = self.client.get("/api/v1/backstage/pos/")
        self.assertEqual(resp.status_code, 200)

    def test_superuser_passes(self):
        u = User.objects.create_superuser("super_pos", password="test")
        self.client.force_login(u)
        resp = self.client.get("/api/v1/backstage/pos/")
        self.assertEqual(resp.status_code, 200)


@pytest.mark.channels("pdv")
class TestCashierGroup(TestCase):
    """Cashier (Caixa) group: operate_pos + manage_orders + operate_kds."""

    def setUp(self):
        self.client = Client()
        _ensure_groups()
        self.group = Group.objects.get(name="Caixa")
        u = User.objects.create_user("caixa_user", password="test", is_staff=True)
        u.groups.add(self.group)
        self.user = u
        _create_shop()

    def test_cashier_can_access_orders(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(ORDERS_URL).status_code, 200)

    def test_cashier_can_access_pos(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(POS_URL).status_code, 200)

    def test_cashier_can_access_kds(self):
        url = _kds_board_url()
        self.client.force_login(self.user)
        # O balcão abre a Cozinha (decisão do dono, 13/10/2026).
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/backstage/kds/").status_code, 200)

    def test_cashier_cannot_access_production(self):
        self.client.force_login(self.user)
        # Cashier lacks operate_production; the floor app is kitchen/manager-only.
        self.assertEqual(self.client.get(PRODUCTION_URL).status_code, 403)


class TestKitchenGroup(TestCase):
    """Kitchen (Cozinha) group: operate_kds. NOT operate_pos, NOT the production floor.

    Produção (lote, ficha, estoque) e Cozinha (KDS) são grupos distintos (dono,
    21/12/2026, #5579); quem faz os dois fica nos dois.
    """

    def setUp(self):
        self.client = Client()
        _ensure_groups()
        self.group = Group.objects.get(name="Cozinha")
        u = User.objects.create_user("cozinha_user", password="test", is_staff=True)
        u.groups.add(self.group)
        self.user = u
        _create_shop()

    def test_kitchen_can_access_kds(self):
        url = _kds_board_url()
        self.client.force_login(self.user)
        self.assertNotEqual(self.client.get(url).status_code, 403)

    def test_kitchen_cannot_access_pos(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(POS_URL).status_code, 403)

    def test_kitchen_reads_the_board_to_expedite_but_not_the_rest_of_the_gestor(self):
        # UX-G3: a Saída da Cozinha virou a coluna Saída do Gestor, e quem a operava
        # (``operate_kds``) lê o quadro para expedir. O detalhe do pedido continua
        # de quem gerencia (``shop.manage_orders``).
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(ORDERS_URL).status_code, 200)
        self.assertEqual(self.client.get(f"{ORDERS_URL}QUALQUER-1/").status_code, 403)

    def test_kitchen_cannot_access_production(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(PRODUCTION_URL).status_code, 403)


class TestProductionGroup(TestCase):
    """Production (Produção) group: operate_production + manage_production. NOT the KDS, NOT the POS."""

    def setUp(self):
        self.client = Client()
        _ensure_groups()
        u = User.objects.create_user("producao_user", password="test", is_staff=True)
        u.groups.add(Group.objects.get(name="Produção"))
        self.user = u
        _create_shop()

    def test_production_can_access_production(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(PRODUCTION_URL).status_code, 200)

    def test_production_cannot_access_kds(self):
        url = _kds_board_url()
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_production_cannot_access_pos(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(POS_URL).status_code, 403)


@pytest.mark.channels("pdv")
class TestManagerGroup(TestCase):
    """Manager (Gerente) group: manage_orders, operate_pos, operate_kds, perform_closing, view_reports."""

    def setUp(self):
        self.client = Client()
        _ensure_groups()
        self.group = Group.objects.get(name="Gerente")
        u = User.objects.create_user("gerente_user", password="test", is_staff=True)
        u.groups.add(self.group)
        self.user = u
        _create_shop()

    def test_manager_can_access_orders(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(ORDERS_URL).status_code, 200)

    def test_manager_can_access_pos(self):
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(POS_URL).status_code, 200)

    def test_manager_can_access_kds(self):
        url = _kds_board_url()
        self.client.force_login(self.user)
        # A gerente abre qualquer estação da Cozinha (decisão do dono, 13/10/2026).
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.get("/api/v1/backstage/kds/").status_code, 200)

    def test_manager_can_access_production(self):
        # Gerente holds operate_production (oversight of the floor + planning).
        self.client.force_login(self.user)
        self.assertEqual(self.client.get(PRODUCTION_URL).status_code, 200)


class TestDefaultGroupsExist(TestCase):
    """Os 5 grupos do deployment, como ``setup_groups`` os constrói.

    Exercita o COMANDO, que é o dono único dos grupos e roda no release job. Antes
    estes testes dependiam de data migrations terem rodado no banco de teste — o que
    passaria a falhar (silenciosamente certo, por motivo errado) num reset de migrações.
    """

    @classmethod
    def setUpTestData(cls):
        _ensure_groups()

    def _has_perm(self, group, codename, app_label=None):
        qs = group.permissions.filter(codename=codename)
        if app_label:
            qs = qs.filter(content_type__app_label=app_label)
        return qs.exists()

    def test_cashier_group_exists_with_perms(self):
        g = Group.objects.get(name="Caixa")
        # O caixa é do cashman (ADR-022): a permissão é a do content type do pacote.
        self.assertTrue(self._has_perm(g, "operate_pos", "cashman"))
        self.assertFalse(self._has_perm(g, "operate_pos", "backstage"))
        self.assertTrue(self._has_perm(g, "manage_orders"))
        self.assertTrue(self._has_perm(g, "operate_kds"))

    def test_kitchen_group_exists_with_perms(self):
        g = Group.objects.get(name="Cozinha")
        self.assertTrue(self._has_perm(g, "operate_kds"))
        self.assertFalse(self._has_perm(g, "operate_production"))
        self.assertFalse(self._has_perm(g, "manage_production"))

    def test_production_group_exists_with_perms(self):
        g = Group.objects.get(name="Produção")
        self.assertTrue(self._has_perm(g, "operate_production"))
        self.assertTrue(self._has_perm(g, "manage_production"))
        self.assertFalse(self._has_perm(g, "operate_kds"))

    def test_manager_group_exists_with_perms(self):
        g = Group.objects.get(name="Gerente")
        self.assertTrue(self._has_perm(g, "manage_orders"))
        self.assertTrue(self._has_perm(g, "operate_pos", "cashman"))
        self.assertTrue(self._has_perm(g, "adjust_shift", "cashman"))
        self.assertTrue(self._has_perm(g, "manage_operators", "cashman"))
        self.assertTrue(self._has_perm(g, "perform_closing"))
        self.assertTrue(self._has_perm(g, "operate_production"))
        self.assertTrue(self._has_perm(g, "operate_purchase"))
        self.assertTrue(self._has_perm(g, "view_reports"))
        self.assertTrue(self._has_perm(g, "manage_customers"))
        self.assertTrue(self._has_perm(g, "operate_kds"))
        self.assertTrue(self._has_perm(g, "change_recipe", "craftsman"))

    def test_catalog_admin_group_exists_with_perms(self):
        g = Group.objects.get(name="Admin de Catálogo")
        self.assertTrue(self._has_perm(g, "manage_catalog"))
        self.assertTrue(self._has_perm(g, "manage_rules"))

    def test_rules_managers_group_exists(self):
        g = Group.objects.get(name="Rules Managers")
        self.assertTrue(self._has_perm(g, "manage_rules"))


class TestSetupGroupsIdempotent(TestCase):
    """setup_groups command can run multiple times without duplicating perms."""

    def test_idempotent(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("setup_groups", stdout=out)
        call_command("setup_groups", stdout=out)

        g = Group.objects.get(name="Caixa")
        self.assertEqual(g.permissions.filter(codename="operate_pos").count(), 1)
        self.assertEqual(g.permissions.filter(codename="manage_orders").count(), 1)


class TestSetupGroupsIsSourceOfTruth(TestCase):
    """O comando é o dono do grupo: o que ele diz bate com o banco, e o que saiu
    da lista sai do banco.

    Os dois defeitos que estes testes fixam foram vistos no deploy 95492b89
    (22/08/2026): o log dizia "Gerente: 157 permissões" enquanto o banco tinha
    148 (a contagem vinha da lista pretendida, que repete entradas), e o loop
    usava ``add`` — permissão retirada do código seguia concedida para sempre,
    acumulando a cada deploy porque o release job roda este comando toda vez.
    """

    def _run(self):
        from io import StringIO

        from django.core.management import call_command

        out = StringIO()
        call_command("setup_groups", stdout=out)
        return out.getvalue()

    def test_reported_count_matches_the_database(self):
        saida = self._run()

        linhas = re.findall(r"^  (.+?): \w+ \((\d+) permissões\)", saida, re.MULTILINE)
        self.assertTrue(linhas, f"nenhuma linha de grupo no output:\n{saida}")

        for nome, relatado in linhas:
            real = Group.objects.get(name=nome).permissions.count()
            self.assertEqual(
                int(relatado),
                real,
                f"{nome}: o comando relatou {relatado} permissões e o banco tem "
                f"{real} — a contagem voltou a sair da lista pretendida, que "
                "repete entradas.",
            )

    def test_permission_outside_the_list_is_revoked_and_reported(self):
        self._run()
        caixa = Group.objects.get(name="Caixa")
        intruso = Permission.objects.get(
            content_type__app_label="shop", codename="manage_catalog"
        )
        caixa.permissions.add(intruso)

        saida = self._run()

        self.assertNotIn(
            intruso,
            list(caixa.permissions.all()),
            "permissão fora da lista sobreviveu ao comando — o loop voltou a só somar.",
        )
        self.assertIn("revogadas: shop.manage_catalog", saida)

    def test_nothing_is_revoked_on_a_clean_rerun(self):
        self._run()
        self.assertNotIn("revogadas", self._run())
