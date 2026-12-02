"""Central — contrato do launcher (GET /api/v1/backstage/hub/).

O endpoint é staff-gated (IsBackstageOperator); os tiles são filtrados por permissão
DENTRO da projection — operador sem apps recebe grade vazia (não 403). Ícone forte por
superfície conforme o design system canônico. Superfície sem URL configurada em
``SHOPMAN_SURFACE_URLS`` não vira tile (nunca link morto); os defaults de dev
(127.0.0.1:PORT) só valem com DEBUG ligado.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.test import override_settings
from django.urls import reverse

from shopman.shop.models import Shop

SURFACE_URLS = {
    "pos": "https://pdv.example.test/",
    "kds": "https://kds.example.test/",
    "gestor": "https://gestor.example.test/",
    "production": "https://prod.example.test/",
    "purchase": "https://compras.example.test/",
    "marketing": "https://mkt.example.test/",
    "bi": "https://bi.example.test/",
    "loja": "https://loja.example.test/",
}


def _manage_orders_perm() -> Permission:
    return Permission.objects.get(
        content_type=ContentType.objects.get_for_model(Shop),
        codename="manage_orders",
    )


@pytest.mark.django_db
def test_hub_requires_staff(client, db):
    customer = User.objects.create_user("hub-cust", password="pw", is_staff=False)
    client.force_login(customer)
    assert client.get(reverse("api-backstage-hub")).status_code == 403

    staff = User.objects.create_user("hub-staff", password="pw", is_staff=True)
    client.force_login(staff)
    assert client.get(reverse("api-backstage-hub")).status_code == 200


@pytest.mark.django_db
def test_hub_empty_for_staff_without_apps(client, db):
    """Staff sem nenhuma permissão de operação → launcher sem tiles (não 403)."""
    staff = User.objects.create_user("hub-plain", password="pw", is_staff=True)
    client.force_login(staff)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]
    assert hub["tiles"] == []
    assert hub["operator_name"] == "hub-plain"


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS=SURFACE_URLS)
def test_hub_superuser_sees_all_tiles(client, db):
    admin = User.objects.create_superuser("hub-admin", "a@b.c", "pw")
    client.force_login(admin)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]

    refs = [tile["ref"] for tile in hub["tiles"]]
    assert refs == ["pos", "kds", "gestor", "production", "purchase", "marketing", "bi", "loja"]

    by_ref = {tile["ref"]: tile for tile in hub["tiles"]}
    # Ícone forte por app (DS §6).
    assert by_ref["pos"]["icon"] == "shopping-basket"
    assert by_ref["kds"]["icon"] == "chef-hat"
    assert by_ref["gestor"]["icon"] == "square-kanban"
    assert by_ref["production"]["icon"] == "tabler:baguette"  # o símbolo da arte, não croissant
    assert by_ref["purchase"]["icon"] == "package"
    assert by_ref["marketing"]["icon"] == "megaphone"
    assert by_ref["bi"]["icon"] == "chart-no-axes-combined"
    assert by_ref["bi"]["label"] == "B.I."
    # Nome público sem jargão interno: a superfície "production" é Produção e a
    # A ref da superfície é "marketing" (a seção), não "campaign" (a entidade dentro dela).
    assert by_ref["production"]["label"] == "Produção"
    assert by_ref["purchase"]["label"] == "Compras"
    assert by_ref["marketing"]["label"] == "Marketing"
    assert by_ref["loja"]["icon"] == "store"
    # Loja abre a loja do cliente (storefront) em nova aba — fora da zona de operador.
    assert by_ref["loja"]["kind"] == "external"
    assert by_ref["loja"]["url"] == "https://loja.example.test/"
    assert by_ref["pos"]["kind"] == "launch"
    # Contrato do tile.
    for tile in hub["tiles"]:
        assert set(tile) == {
            "ref",
            "label",
            "description",
            "icon",
            "url",
            "kind",
            "status_attention",
            "attention_count",
            "status_summary",
            "status_positive",
        }
        assert tile["label"] and tile["url"]


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS=SURFACE_URLS)
def test_hub_filters_by_permission(client, db):
    """Operador só de pedidos vê o Gestor, não o PDV/KDS/Loja."""
    operator = User.objects.create_user("hub-gestor", password="pw", is_staff=True)
    operator.user_permissions.add(_manage_orders_perm())
    client.force_login(operator)
    refs = [tile["ref"] for tile in client.get(reverse("api-backstage-hub")).json()["hub"]["tiles"]]

    assert "gestor" in refs
    assert "pos" not in refs
    assert "kds" not in refs
    assert "loja" not in refs  # loja só p/ superuser


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS=SURFACE_URLS)
def test_catalog_operator_sees_gestor_tile_without_receiving_order_or_customer_grants(client, db):
    operator = User.objects.create_user("hub-catalogo", password="pw", is_staff=True)
    operator.user_permissions.add(_perm("shop", "manage_catalog"))
    client.force_login(User.objects.get(pk=operator.pk))
    refs = [tile["ref"] for tile in client.get(reverse("api-backstage-hub")).json()["hub"]["tiles"]]
    assert refs == ["gestor"]
    assert operator.has_perm("shop.manage_orders") is False
    assert operator.has_perm("shop.manage_customers") is False


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS={k: v for k, v in SURFACE_URLS.items() if k != "marketing"})
def test_hub_hides_surface_without_url(client, db):
    """Superfície sem URL configurada some do launcher — nunca link morto nem
    fallback 127.0.0.1 fora de DEBUG (foi o bug do tile Marketing no staging)."""
    admin = User.objects.create_superuser("hub-nourl", "a@b.c", "pw")
    client.force_login(admin)
    tiles = client.get(reverse("api-backstage-hub")).json()["hub"]["tiles"]

    refs = [tile["ref"] for tile in tiles]
    assert "marketing" not in refs
    assert refs == ["pos", "kds", "gestor", "production", "purchase", "bi", "loja"]
    assert all("127.0.0.1" not in tile["url"] for tile in tiles)


@pytest.mark.django_db
@override_settings(DEBUG=True, SHOPMAN_SURFACE_URLS={})
def test_hub_debug_falls_back_to_dev_urls(client, db):
    """Em DEBUG (dev local sem env), o launcher usa os defaults 127.0.0.1:PORT."""
    admin = User.objects.create_superuser("hub-debug", "a@b.c", "pw")
    client.force_login(admin)
    by_ref = {tile["ref"]: tile for tile in client.get(reverse("api-backstage-hub")).json()["hub"]["tiles"]}
    assert by_ref["marketing"]["url"] == "http://127.0.0.1:3006/"
    assert by_ref["bi"]["url"] == "http://127.0.0.1:3007/"
    assert by_ref["purchase"]["url"] == "http://127.0.0.1:3008/"
    assert by_ref["loja"]["url"] == "http://127.0.0.1:3000/"


# ── O tile que a Central não mostrava ────────────────────────────────────────


def _perm(app_label: str, codename: str) -> Permission:
    return Permission.objects.get(content_type__app_label=app_label, codename=codename)


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS=SURFACE_URLS)
def test_quem_opera_a_producao_ve_o_tile_da_producao(client, db):
    """O tile tem de perguntar a MESMA coisa que o app pergunta na porta.

    O gerente concede `operate_production` a um padeiro novo. Ele abre a Central e
    a grade vinha VAZIA — "nenhum app liberado, fale com o gerente" — enquanto
    `prod.boulangerie.com.br` abria normalmente. O tile perguntava por
    `shop.manage_production` ou por permissão de coluna fina do console Admin, e o
    grant não era nenhuma das duas.
    """
    padeiro = User.objects.create_user("padeiro-novo", password="pw", is_staff=True)
    padeiro.user_permissions.add(_perm("backstage", "operate_production"))
    client.force_login(User.objects.get(pk=padeiro.pk))

    corpo = client.get(reverse("api-backstage-hub")).json()
    refs = {tile["ref"] for tile in corpo["hub"]["tiles"]}

    assert "production" in refs, "quem opera a produção continua vendo a Central vazia"


@pytest.mark.django_db
@override_settings(SHOPMAN_SURFACE_URLS=SURFACE_URLS)
def test_quem_so_LE_o_planejamento_nao_ve_o_tile(client, db):
    """A direção inversa, que também estava errada.

    Quem tem `view_production_planned` e NÃO tem `operate_production` via o tile e
    levava 403 ao clicar — link morto com outro nome.
    """
    leitor = User.objects.create_user("leitor-plano", password="pw", is_staff=True)
    leitor.user_permissions.add(_perm("shop", "view_production_planned"))
    client.force_login(User.objects.get(pk=leitor.pk))

    corpo = client.get(reverse("api-backstage-hub")).json()
    refs = {tile["ref"] for tile in corpo["hub"]["tiles"]}

    assert "production" not in refs, "a Central oferecia um tile que responde 403"


# ── Configurações no pé da barra lateral (dono, 01/12/2026; ADR-052 §7, #3798) ─────────
# Até `/config` chegar, a entrada leva ao Admin, e só aparece para quem tem ficha lá.


@pytest.mark.django_db
@override_settings(SHOPMAN_ADMIN_HOST="admin.example.test")
def test_configuracoes_leva_o_superusuario_ao_admin(client, db):
    boss = User.objects.create_superuser("hub-boss", password="pw")
    client.force_login(boss)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]
    assert hub["settings_url"] == "https://admin.example.test/admin/"


@pytest.mark.django_db
@override_settings(SHOPMAN_ADMIN_HOST="admin.example.test")
def test_configuracoes_some_para_quem_so_opera(client, db):
    """Permissão de operação não põe ficha no Admin: a entrada não aparece."""
    clerk = User.objects.create_user("hub-clerk", password="pw", is_staff=True)
    clerk.user_permissions.add(_manage_orders_perm())
    client.force_login(clerk)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]
    assert hub["settings_url"] == ""


@pytest.mark.django_db
@override_settings(SHOPMAN_ADMIN_HOST="admin.example.test")
def test_configuracoes_aparece_para_quem_tem_ficha_no_admin(client, db):
    manager = User.objects.create_user("hub-manager", password="pw", is_staff=True)
    manager.user_permissions.add(
        Permission.objects.get(content_type=ContentType.objects.get_for_model(Shop), codename="change_shop")
    )
    client.force_login(manager)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]
    assert hub["settings_url"] == "https://admin.example.test/admin/"


# ── A faixa "Hoje" (dono, 01/12/2026, opção B) ────────────────────────────────────────
# O estado da casa de relance, pelo calendário vivo e pela mesma leitura do caixa do PDV.


def _today(client, user) -> dict[str, dict]:
    client.force_login(user)
    hub = client.get(reverse("api-backstage-hub")).json()["hub"]
    return {line["key"]: line for line in hub["today"]}


@pytest.mark.django_db
def test_hoje_diz_a_loja_aberta_ate_a_hora_de_fechar(client, db, monkeypatch):
    from shopman.shop.services import business_calendar

    open_state = business_calendar.BusinessCalendarState(
        is_open=True, opens_at="07:00", closes_at="19:00", message="Aberto até 19h"
    )
    monkeypatch.setattr(business_calendar, "current_business_state", lambda **_: open_state)
    staff = User.objects.create_user("hub-hoje", password="pw", is_staff=True)
    store = _today(client, staff)["store"]
    assert store == {"key": "store", "text": "Loja aberta até 19h", "tone": "positive"}


@pytest.mark.django_db
def test_hoje_diz_a_loja_fechada_com_a_bolinha_apagada(client, db, monkeypatch):
    """Dono, 02/12/2026: "uma bolinha indicando Loja aberta/fechada", como a do caixa."""
    from shopman.shop.services import business_calendar

    closed_state = business_calendar.BusinessCalendarState(is_open=False, opens_at=None, closes_at=None, message="Fechado")
    monkeypatch.setattr(business_calendar, "current_business_state", lambda **_: closed_state)
    monkeypatch.setattr(business_calendar, "format_next_opening", lambda *_a, **_k: "amanhã às 7h")
    staff = User.objects.create_user("hub-hoje-fechada", password="pw", is_staff=True)
    store = _today(client, staff)["store"]
    assert store == {"key": "store", "text": "Loja fechada, abre amanhã às 7h", "tone": "off"}


@pytest.mark.django_db
def test_hoje_mostra_o_caixa_so_para_quem_opera_o_pdv(client, db):
    staff = User.objects.create_user("hub-hoje-sem-pdv", password="pw", is_staff=True)
    assert "cash" not in _today(client, staff)

    boss = User.objects.create_superuser("hub-hoje-chefe", password="pw")
    cash = _today(client, boss)["cash"]
    assert cash["text"] in {"Caixa fechado", "Caixa aberto"} or cash["text"].endswith("caixas abertos")
    assert "R$" not in cash["text"]


@pytest.mark.django_db
def test_hoje_uma_fonte_que_quebra_nao_derruba_a_central(client, db, monkeypatch):
    from shopman.shop.services import business_calendar

    def boom(**_):
        raise RuntimeError("calendário fora")

    monkeypatch.setattr(business_calendar, "current_business_state", boom)
    staff = User.objects.create_user("hub-hoje-falha", password="pw", is_staff=True)
    client.force_login(staff)
    response = client.get(reverse("api-backstage-hub"))
    assert response.status_code == 200
    assert "store" not in {line["key"] for line in response.json()["hub"]["today"]}


def _shop_with_calendar(closed_dates):
    from datetime import timedelta

    from django.utils import timezone

    from shopman.shop.models import Shop

    tomorrow = timezone.localdate() + timedelta(days=1)
    week = {
        day: {"open": "07:00", "close": "19:00"}
        for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    }
    shop = Shop.objects.first() or Shop.objects.create(name="Casa")
    shop.opening_hours = week
    shop.defaults = {"closed_dates": [dict(entry, date=tomorrow.isoformat()) for entry in closed_dates]}
    shop.save()
    return shop


@pytest.mark.django_db
def test_hoje_nao_anuncia_o_dia_comum(client, db):
    _shop_with_calendar([])
    staff = User.objects.create_user("hub-hoje-comum", password="pw", is_staff=True)
    assert "next_day" not in _today(client, staff)


@pytest.mark.django_db
def test_hoje_anuncia_amanha_fechado_pelo_calendario(client, db):
    _shop_with_calendar([{"label": "Feriado municipal"}])
    staff = User.objects.create_user("hub-hoje-feriado", password="pw", is_staff=True)
    assert _today(client, staff)["next_day"]["text"] == "Amanhã, Feriado municipal: fechado"


@pytest.mark.django_db
def test_hoje_anuncia_amanha_com_horario_especial(client, db):
    _shop_with_calendar([{"closed": False, "open": "09:00", "close": "13:00"}])
    staff = User.objects.create_user("hub-hoje-especial", password="pw", is_staff=True)
    assert _today(client, staff)["next_day"]["text"] == "Amanhã, horário especial: das 9h às 13h"
