"""Aviso criado num processo sem a chave VAPID fica para o worker que a tem (DEV-2026-1360).

No alpha, de 14 a 16/12/2026, os 9 ``notification.push`` criados pela fornada
diária do ``maintenance-worker`` morreram em 40 ms como falha terminal "sem
configuração VAPID completa", e nenhum chegou ao celular: o despacho inline do
Core roda o handler no processo que criou o aviso, logo depois do commit, e só o
``directive-worker`` tem a chave. É o mesmo caminho do aviso de pedido iFood novo,
criado no ``ifood-poll-worker`` (DEV-2026-1153).
"""

from __future__ import annotations

from io import StringIO
from unittest.mock import patch

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone
from shopman.orderman.exceptions import DirectiveTerminalError
from shopman.orderman.models import Directive

from shopman.shop.handlers.notification_push import NotificationPushHandler
from shopman.shop.models import PushSubscription, UserNotification
from shopman.shop.services.user_notifications import push_user_notification

pytestmark = pytest.mark.django_db

WITH_KEY = override_settings(
    VAPID_PRIVATE_KEY="private-key-long-enough-for-tests-123456",
    VAPID_PUBLIC_KEY="public-key-long-enough-for-tests-1234567",
    VAPID_CLAIMS_EMAIL="ops@example.com",
)
WITHOUT_KEY = override_settings(VAPID_PRIVATE_KEY="", VAPID_PUBLIC_KEY="", VAPID_CLAIMS_EMAIL="")


@pytest.fixture
def notification():
    owner = get_user_model().objects.create_user(username="push-fora-do-worker", password="x", is_staff=True)
    PushSubscription.objects.create(
        user=owner,
        endpoint="https://fcm.googleapis.com/fcm/send/device",
        p256dh="device-public-key",
        auth="device-auth",
        surface_ref="hub",
        device_label="iPhone",
        categories=["production"],
    )
    return UserNotification.objects.create(
        user=owner,
        category="production",
        severity="action_required",
        title="Revise a fornada",
        message="A fornada fechou com falta de insumo.",
    )


def test_aviso_criado_sem_a_chave_chega_pelo_worker_que_a_tem(notification, django_capture_on_commit_callbacks):
    with WITHOUT_KEY, patch("django_eventstream.send_event"):
        with django_capture_on_commit_callbacks(execute=True):
            push_user_notification(notification)

    directive = Directive.objects.get(topic="notification.push")
    assert directive.status == "queued", directive.last_error
    assert directive.error_code == ""

    Directive.objects.filter(pk=directive.pk).update(available_at=timezone.now())
    with WITH_KEY, patch("shopman.shop.handlers.notification_push.webpush") as webpush:
        call_command("process_directives", topic=["notification.push"], stdout=StringIO())

    directive.refresh_from_db()
    assert directive.status == "done"
    webpush.assert_called_once()


def test_worker_sem_a_chave_ainda_recusa_alto(notification):
    directive = Directive.objects.create(topic="notification.push", payload={"notification_id": notification.pk})
    with WITHOUT_KEY, pytest.raises(DirectiveTerminalError, match="VAPID"):
        NotificationPushHandler().handle(message=directive, ctx={"actor": "process_directives"})
