"""O 500 que não voltou depois de uma versão nova se resolve sozinho, e o que volta avisa de novo (#5330).

Antes, nenhum código resolvia um ``unhandled_exception``: os dez avisos de #3086 (24/09 a 23/11) tinham as
causas mortas no ``main`` e seguiam abertos, e a issue ``alerta`` ficava aberta para sempre, escondendo um
500 novo. O fato que encerra o aviso é a versão no ar: o Release ID (``AAAAMMDD-HHMM-<sha>``) diz a hora
do commit, e código commitado depois do último disparo só entrou no ar depois dele. Se o mesmo dedupe não
voltou desde então (com a folga da janela do dedupe, que cala a repetição), o aviso fecha com o motivo.

Os testes passam pela porta de verdade: a request que explode cria o aviso, e o ``sweep_stuck_orders``
(o ciclo da manutenção) é quem resolve.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.test import Client, override_settings
from django.urls import path
from django.utils import timezone

from shopman.backstage.models import OperatorAlert
from shopman.shop.services import unhandled_errors

pytestmark = pytest.mark.django_db

SHA = "34695ad902c1fe6868e8dca9ccd18273409956fe"


def boom(request):
    raise ValueError("hold_id fora do formato canônico")


urlpatterns = [path("api/v1/boom/", boom, name="test-boom")]


@pytest.fixture(autouse=True)
def _reset_gate():
    unhandled_errors.reset_local_gate()
    yield
    unhandled_errors.reset_local_gate()


@pytest.fixture
def quiet_client():
    return Client(raise_request_exception=False)


def _release(monkeypatch, committed_at) -> str:
    release_id = f"{committed_at:%Y%m%d-%H%M}-{SHA[:7]}"
    monkeypatch.setenv("SHOPMAN_BUILD_SHA", SHA)
    monkeypatch.setenv("SHOPMAN_RELEASE_ID", release_id)
    return release_id


def _fire(client, *, ago=None) -> OperatorAlert:
    """Dispara o 500 pela porta e, com ``ago``, recua o nascimento do aviso."""
    unhandled_errors.reset_local_gate()
    assert client.get("/api/v1/boom/").status_code == 500
    alert = OperatorAlert.objects.filter(type="unhandled_exception").order_by("-pk").first()
    assert alert is not None
    if ago is not None:
        OperatorAlert.objects.filter(pk=alert.pk).update(created_at=timezone.now() - ago)
        alert.refresh_from_db()
    return alert


def _sweep() -> None:
    call_command("sweep_stuck_orders", "--verbosity", "0")


@override_settings(ROOT_URLCONF=__name__)
def test_o_500_que_nao_voltou_depois_da_versao_nova_se_resolve_e_o_que_volta_avisa_de_novo(
    quiet_client, monkeypatch
):
    antigo = _fire(quiet_client, ago=timedelta(days=3))
    release_id = _release(monkeypatch, timezone.now() - timedelta(days=1))

    _sweep()

    antigo.refresh_from_db()
    assert antigo.resolved_at is not None, "o 500 que não voltou depois da versão nova segue aberto"
    assert antigo.resolved_by.startswith("sistema:")
    assert release_id in antigo.resolved_by, "o motivo não diz qual versão encerrou o aviso"

    # O mesmo erro volta: o aviso resolvido não cala o novo.
    novo = _fire(quiet_client)
    assert novo.pk != antigo.pk
    assert novo.resolved_at is None
    assert novo.technical_detail.splitlines()[-1] == antigo.technical_detail.splitlines()[-1]

    # E o novo, nascido depois do commit da versão no ar, não se resolve por ela.
    _sweep()
    novo.refresh_from_db()
    assert novo.resolved_at is None


@override_settings(ROOT_URLCONF=__name__)
def test_o_erro_que_voltou_depois_do_commit_da_versao_mantem_o_aviso_antigo_aberto(quiet_client, monkeypatch):
    antigo = _fire(quiet_client, ago=timedelta(days=3))
    # O mesmo dedupe disparou de novo DEPOIS do commit da versão no ar: o código atual ainda erra.
    _fire(quiet_client, ago=timedelta(hours=2))
    _release(monkeypatch, timezone.now() - timedelta(days=1))

    _sweep()

    assert OperatorAlert.objects.filter(type="unhandled_exception", resolved_at__isnull=True).count() == 2
    antigo.refresh_from_db()
    assert antigo.resolved_at is None


@override_settings(ROOT_URLCONF=__name__)
def test_versao_commitada_dentro_da_janela_do_dedupe_nao_encerra(quiet_client, monkeypatch):
    # Repetição dentro da janela não vira linha (o dedupe cala): a versão tem de ser posterior à janela.
    alerta = _fire(quiet_client, ago=timedelta(minutes=90))
    _release(monkeypatch, timezone.now() - timedelta(minutes=60))

    _sweep()

    alerta.refresh_from_db()
    assert alerta.resolved_at is None


@override_settings(ROOT_URLCONF=__name__)
def test_sem_identidade_de_versao_nada_se_resolve(quiet_client, monkeypatch):
    alerta = _fire(quiet_client, ago=timedelta(days=3))
    monkeypatch.delenv("SHOPMAN_RELEASE_ID", raising=False)
    monkeypatch.setenv("SHOPMAN_BUILD_SHA", SHA)

    _sweep()

    alerta.refresh_from_db()
    assert alerta.resolved_at is None


@override_settings(ROOT_URLCONF=__name__)
def test_ocorrencia_recente_ja_resolvida_tambem_mantem_o_aviso_antigo_aberto(quiet_client, monkeypatch):
    antigo = _fire(quiet_client, ago=timedelta(days=3))
    recente = _fire(quiet_client, ago=timedelta(hours=2))
    OperatorAlert.objects.filter(pk=recente.pk).update(resolved_at=timezone.now(), resolved_by="ana")
    _release(monkeypatch, timezone.now() - timedelta(days=1))

    _sweep()

    antigo.refresh_from_db()
    assert antigo.resolved_at is None, "o erro voltou depois da versão, mesmo que alguém tenha fechado a volta"


def test_aviso_sem_marcador_de_dedupe_fica_para_gente(monkeypatch):
    alerta = OperatorAlert.objects.create(
        type="unhandled_exception",
        severity="error",
        message=unhandled_errors.PUBLIC_MESSAGE,
        technical_detail="Erro não tratado em GET /api/v1/boom/: ValueError",
    )
    OperatorAlert.objects.filter(pk=alerta.pk).update(created_at=timezone.now() - timedelta(days=3))
    _release(monkeypatch, timezone.now() - timedelta(days=1))

    _sweep()

    alerta.refresh_from_db()
    assert alerta.resolved_at is None
