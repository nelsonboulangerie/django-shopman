"""O alerta de novo acesso, com a cidade, sai aos 180 dias e quando a pessoa exclui a conta (DEV-2026-1995)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command, get_commands
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from shopman.doorman.models import CustomerUser
from shopman.guestman.models import Customer

from shopman.shop.models import NotificationCategory, UserNotification
from shopman.shop.services import customer_sign_in
from shopman.storefront.services import account_privacy

pytestmark = pytest.mark.django_db

COMMAND = "purge_customer_sign_in_alerts"


def _account(suffix):
    customer = Customer.objects.create(
        ref=f"CUS-ALERTA-{suffix}", first_name="Marina", phone=f"+55439999970{suffix}"
    )
    user = get_user_model().objects.create_user(username=f"customer-alerta-{suffix}")
    CustomerUser.objects.create(user=user, customer_id=customer.uuid)
    return customer, user


@pytest.fixture
def user():
    return _account("11")[1]


def _alert(user, *, days_old, source=customer_sign_in.SOURCE_CONDITION, ref="s"):
    created = timezone.now() - timedelta(days=days_old)
    alert = UserNotification.objects.create(
        user=user, category=NotificationCategory.SIGN_IN, title="Novo acesso na sua conta", source_condition=source,
        source_ref=f"{ref}-{days_old}", retention_until=created + timedelta(days=180),
        action_data={"session_ref": f"{ref}-{days_old}", "approximate_city": "Recife"},
    )
    UserNotification.objects.filter(pk=alert.pk).update(created_at=created)
    return alert.pk


def _run(*args):
    assert COMMAND in get_commands()
    out = StringIO()
    call_command(COMMAND, *args, stdout=out)
    return out.getvalue().strip()


def test_so_o_alerta_de_acesso_vencido_sai_e_a_quantidade_fica_registrada(user):
    kept = {_alert(user, days_old=179), _alert(user, days_old=400, source="order_late", ref="pedido")}
    _alert(user, days_old=181)
    _alert(user, days_old=300)

    assert _run("--dry-run").startswith("2 alerta(s)")
    assert UserNotification.objects.count() == 4

    with patch("shopman.shop.services.observability.operational_event") as event:
        assert _run().startswith("2 alerta(s)")
    assert set(UserNotification.objects.values_list("pk", flat=True)) == kept
    event.assert_called_once_with("customer_sign_in.alerts_purged", count=2, retention_days=180)
    assert _run().startswith("0 alerta(s)")


def test_a_limpeza_apaga_em_lotes_pequenos(user):
    for days_old in range(181, 186):
        _alert(user, days_old=days_old)

    with patch.object(customer_sign_in, "DELETE_BATCH", 2, create=True), CaptureQueriesContext(connection) as queries:
        assert _run().startswith("5 alerta(s)")

    table = UserNotification._meta.db_table
    assert sum(q["sql"].startswith(f'DELETE FROM "{table}"') for q in queries) == 3
    assert not UserNotification.objects.exists()


def test_excluir_a_conta_apaga_na_hora_so_os_alertas_de_acesso_dela(user):
    customer, owner = _account("12")
    _alert(owner, days_old=0)
    _alert(owner, days_old=179)
    kept = {_alert(owner, days_old=1, source="order_late", ref="pedido"), _alert(user, days_old=0, ref="outra-conta")}

    def delete():
        return account_privacy.delete_account(
            customer=customer, idempotency_key=str(uuid.uuid4()), authorized_at=timezone.now()
        )

    assert delete().replayed is False
    assert set(UserNotification.objects.values_list("pk", flat=True)) == kept
    assert delete().replayed is True
    assert set(UserNotification.objects.values_list("pk", flat=True)) == kept


def test_a_tela_de_acessos_respeita_o_prazo_antes_mesmo_da_limpeza(user):
    _alert(user, days_old=181)
    _alert(user, days_old=10)
    client = Client()
    client.force_login(user)

    rows = client.get("/api/v1/account/accesses/").json()["accesses"]

    assert [row["id"] for row in rows if row["approximate_city"]] == ["s-10"]


def test_a_limpeza_roda_na_manutencao_que_ja_existe():
    from shopman.shop.management.commands.maintenance_worker import MAINTENANCE_COMMANDS

    assert COMMAND in MAINTENANCE_COMMANDS
