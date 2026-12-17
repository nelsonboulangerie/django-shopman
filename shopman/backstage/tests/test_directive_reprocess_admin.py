"""Reprocessar no Admin a tarefa de fundo que falhou de vez (DEV-2026-1390).

Antes não havia saída: a tarefa ``failed`` de um tópico sem gesto próprio ficava
parada, e o aviso mandava "avisar a TI". O gesto devolve a tarefa à fila (o worker a
roda pela régua do handler), só com a permissão de mudar a tarefa, só por POST
confirmado com motivo, e grava quem, quando e por quê no histórico dela. Tópico com
gesto próprio, dinheiro ou efeito público fica recusado, com o que fazer.
"""

from __future__ import annotations

import pytest
from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.contrib.messages import get_messages
from shopman.orderman.models import Directive

from shopman.shop.models import Shop

GENERIC_TOPIC = "stock.shelf_recheck"


@pytest.fixture(autouse=True)
def _loja(db):
    return Shop.objects.create(name="Loja")


def _staff(username: str, *perms: str) -> User:
    user = User.objects.create_user(username, password="pw", is_staff=True)
    for perm in perms:
        app_label, codename = perm.split(".")
        user.user_permissions.add(Permission.objects.get(content_type__app_label=app_label, codename=codename))
    return User.objects.get(pk=user.pk)


def _failed(topic: str = GENERIC_TOPIC, **extra) -> Directive:
    return Directive.objects.create(
        topic=topic, status="failed", attempts=5, error_code="terminal", last_error="timeout no serviço", **extra
    )


def _url(directive: Directive) -> str:
    return f"/admin/orderman/directive/{directive.pk}/reprocess/"


def _messages(response) -> str:
    return " ".join(str(m) for m in get_messages(response.wsgi_request))


def _gestor(client) -> User:
    user = _staff("gestor-ti", "orderman.view_directive", "orderman.change_directive")
    client.force_login(user)
    return user


@pytest.mark.django_db
def test_reprocessar_devolve_a_tarefa_a_fila_e_grava_quem_quando_e_por_que(client):
    directive = _failed()
    user = _gestor(client)

    response = client.post(_url(directive), {"_form_submitted": "true", "reason": "o serviço voltou"})

    directive.refresh_from_db()
    assert response.status_code in (200, 302)
    assert directive.status == "queued", "a tarefa que falhou de vez não voltou à fila"
    # A tentativa que falhou conta: o handler que consulta antes de refazer consulta.
    assert directive.attempts == 1
    assert directive.last_error == "" and directive.error_code == ""
    entry = LogEntry.objects.filter(object_id=str(directive.pk), user=user).latest("action_time")
    assert "o serviço voltou" in entry.get_change_message()
    assert "timeout no serviço" in entry.get_change_message()


@pytest.mark.django_db
def test_sem_a_permissao_de_mudar_a_tarefa_a_URL_recusa(client):
    directive = _failed()
    client.force_login(_staff("so-le", "orderman.view_directive"))

    response = client.post(_url(directive), {"_form_submitted": "true", "reason": "quero"})

    directive.refresh_from_db()
    assert response.status_code == 403
    assert directive.status == "failed"


@pytest.mark.django_db
def test_GET_so_desenha_o_dialogo_e_sem_motivo_nao_reprocessa(client):
    directive = _failed()
    _gestor(client)

    response = client.get(_url(directive))
    assert response.status_code == 200
    assert "Reprocessar esta tarefa?" in response.content.decode()

    client.post(_url(directive), {"_form_submitted": "true", "reason": "  "})

    directive.refresh_from_db()
    assert directive.status == "failed"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("topic", "dedupe", "where"),
    [
        ("fiscal.emit_nfce", "", "Reprocessar NFC-e"),
        ("payment.refund", "", "dinheiro"),
        ("courier.dispatch", "", "Chamar de novo"),
        ("announcement.publish", "", "Marketing"),
        ("ifood.status_callback", "aceite", "prazo do iFood"),
    ],
)
def test_topico_com_gesto_proprio_dinheiro_ou_efeito_publico_fica_recusado_com_o_que_fazer(client, topic, dedupe, where):
    from shopman.shop.services.ifood_accept_sync import dedupe_key

    extra = {"payload": {"order_ref": "IF-1"}, "dedupe_key": dedupe_key("IF-1")} if dedupe else {}
    directive = _failed(topic, **extra)
    _gestor(client)

    response = client.post(_url(directive), {"_form_submitted": "true", "reason": "tentar"})

    directive.refresh_from_db()
    assert directive.status == "failed"
    assert where in _messages(response)


@pytest.mark.django_db
def test_com_uma_igual_viva_na_fila_recusa_e_aponta_a_viva(client):
    directive = _failed(dedupe_key="shelf:SKU-1")
    live = Directive.objects.create(topic=GENERIC_TOPIC, status="queued", dedupe_key="shelf:SKU-1")
    _gestor(client)

    response = client.post(_url(directive), {"_form_submitted": "true", "reason": "tentar"})

    directive.refresh_from_db()
    assert directive.status == "failed"
    assert f"#{live.pk}" in _messages(response)


@pytest.mark.django_db
def test_tarefa_que_nao_falhou_nao_se_reprocessa(client):
    directive = Directive.objects.create(topic=GENERIC_TOPIC, status="done")
    _gestor(client)

    response = client.post(_url(directive), {"_form_submitted": "true", "reason": "tentar"})

    directive.refresh_from_db()
    assert directive.status == "done"
    assert "concluída" in _messages(response)
