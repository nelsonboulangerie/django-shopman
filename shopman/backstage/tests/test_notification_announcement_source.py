"""O anúncio que a notificação aponta se decide num lugar só (C5, DEV-2026-208).

A condição de revisão (``source_condition`` + ``source_ref``) é a identidade do
alerta: é por ela que ele nasce, se atualiza e se fecha. O ``action_data`` é o
payload da v1 e pode faltar ou divergir. A lista e o aviso de decisão movida
respondem o mesmo que o despachante único das Actions: o aviso só leva a um
anúncio que existe, de um alerta que ainda está aberto.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission

from shopman.backstage.projections.marketing_actions import resolve_actions
from shopman.shop.models import (
    Announcement,
    AnnouncementStatus,
    AnnouncementTemplate,
    Campaign,
    NotificationLifecycle,
    NotificationSeverity,
    UserNotification,
)
from shopman.shop.services.user_notifications import ANNOUNCEMENT_REVIEW

pytestmark = pytest.mark.django_db

LIST_URL = "/api/v1/backstage/notifications/"


def _announcement(name: str) -> Announcement:
    template = AnnouncementTemplate.objects.create(name=name, body="{{product_name}}")
    rule = Campaign.objects.create(
        name=name, trigger="production_finished", template=template, platforms=["instagram"],
    )
    return Announcement.objects.create(
        rule=rule, template=template, status=AnnouncementStatus.PENDING_REVIEW,
        content={"body": "Disponível a partir das 10h"}, platforms=["instagram"],
    )


@pytest.fixture
def gestor():
    user = get_user_model().objects.create_user(username="gestor", password="x", is_staff=True)
    user.user_permissions.add(*Permission.objects.filter(codename="view_marketing"))
    return user


@pytest.fixture(params=["sem_id", "outro_id"])
def alert(request, gestor):
    """A condição aponta um anúncio; o ``action_data`` não tem o id, ou tem o de outro."""

    reviewed = _announcement("Fornada")
    other = _announcement("Outra")
    notification = UserNotification.objects.create(
        user=gestor,
        category="campaign",
        title="Anúncio pronto para revisão",
        action_data={} if request.param == "sem_id" else {"announcement_id": other.pk},
        is_actionable=True,
        severity=NotificationSeverity.ACTION_REQUIRED,
        source_condition=ANNOUNCEMENT_REVIEW,
        source_ref=f"announcement:{reviewed.pk}",
        source_version=reviewed.version,
        owner_role="product",
    )
    return notification, f"/announcements/{reviewed.pk}#review"


@pytest.mark.parametrize("url", [LIST_URL, f"{LIST_URL}v2/"])
def test_list_opens_the_announcement_of_the_condition(client, gestor, alert, url):
    notification, href = alert
    client.force_login(gestor)

    item = next(
        row for row in client.get(url).json()["notifications"] if row["pk"] == notification.pk
    )

    dispatched = [
        action.href
        for action in resolve_actions(notification, actor=gestor)
        if action.kind == "open_announcement"
    ]
    assert dispatched == [href]
    assert [
        action["href"] for action in item["actions"] if action["kind"] == "open_announcement"
    ] == dispatched


def test_moved_decision_points_to_the_announcement_of_the_condition(client, gestor, alert):
    notification, href = alert
    client.force_login(gestor)

    response = client.post(f"{LIST_URL}{notification.pk}/action/", {"action": "approve"})

    assert response.status_code == 410
    assert response.json()["action"] == {"kind": "open_announcement", "href": href}


def _legacy(user, *, announcement_id: int) -> UserNotification:
    """Notificação sem condição: o id só pode vir do ``action_data``."""

    return UserNotification.objects.create(
        user=user,
        category="campaign",
        title="Anúncio pronto para revisão",
        action_data={"announcement_id": announcement_id},
        is_actionable=True,
        severity=NotificationSeverity.ACTION_REQUIRED,
    )


@pytest.mark.parametrize("url", [LIST_URL, f"{LIST_URL}v2/"])
def test_list_never_opens_an_announcement_that_does_not_exist(client, gestor, url):
    missing = _announcement("Some").pk + 1000
    notification = _legacy(gestor, announcement_id=missing)
    client.force_login(gestor)

    item = next(
        row for row in client.get(url).json()["notifications"] if row["pk"] == notification.pk
    )

    assert [action.kind for action in resolve_actions(notification, actor=gestor)].count(
        "open_announcement"
    ) == 0
    assert [action["kind"] for action in item["actions"]].count("open_announcement") == 0


def test_moved_decision_never_points_to_an_announcement_that_does_not_exist(client, gestor):
    missing = _announcement("Some").pk + 1000
    notification = _legacy(gestor, announcement_id=missing)
    client.force_login(gestor)

    response = client.post(f"{LIST_URL}{notification.pk}/action/", {"action": "approve"})

    assert response.status_code == 400


@pytest.mark.parametrize(
    "lifecycle", [NotificationLifecycle.RESOLVED, NotificationLifecycle.EXPIRED]
)
def test_moved_decision_of_a_closed_alert_points_nowhere(client, gestor, lifecycle):
    reviewed = _announcement("Fechada")
    notification = UserNotification.objects.create(
        user=gestor,
        category="campaign",
        title="Anúncio pronto para revisão",
        action_data={"announcement_id": reviewed.pk},
        is_actionable=True,
        severity=NotificationSeverity.ACTION_REQUIRED,
        lifecycle=lifecycle,
        source_condition=ANNOUNCEMENT_REVIEW,
        source_ref=f"announcement:{reviewed.pk}",
        source_version=reviewed.version,
        owner_role="product",
    )
    client.force_login(gestor)

    response = client.post(f"{LIST_URL}{notification.pk}/action/", {"action": "approve"})

    assert response.status_code == 400


def test_without_view_marketing_the_way_out_still_points_to_the_announcement(client):
    """Sem ``view_marketing`` o botão vem desabilitado, e o 410 segue apontando o anúncio:
    quem responde a permissão é a tela do anúncio, como hoje."""

    operador = get_user_model().objects.create_user(username="sem-mkt", password="x", is_staff=True)
    reviewed = _announcement("Sem permissão")
    notification = UserNotification.objects.create(
        user=operador,
        category="campaign",
        title="Anúncio pronto para revisão",
        action_data={"announcement_id": reviewed.pk},
        is_actionable=True,
        severity=NotificationSeverity.ACTION_REQUIRED,
        source_condition=ANNOUNCEMENT_REVIEW,
        source_ref=f"announcement:{reviewed.pk}",
        source_version=reviewed.version,
        owner_role="product",
    )
    href = f"/announcements/{reviewed.pk}#review"
    client.force_login(operador)

    item = next(
        row
        for row in client.get(f"{LIST_URL}v2/").json()["notifications"]
        if row["pk"] == notification.pk
    )
    opened = [action for action in item["actions"] if action["kind"] == "open_announcement"]
    assert [(action["href"], action["enabled"], action["reason"]) for action in opened] == [
        (href, False, "missing_capability")
    ]

    response = client.post(f"{LIST_URL}{notification.pk}/action/", {"action": "approve"})

    assert response.status_code == 410
    assert response.json()["action"] == {"kind": "open_announcement", "href": href}
