"""#3102: o aviso de pico de tarefas que falharam segue o fato do PRÓPRIO pico.

No ``main`` de antes, o aviso só fechava quando nenhuma tarefa falhada tinha mudado
desde a abertura dele: uma falha de outro pico, esquecida, o prendia aberto para
sempre; e a chave fixa (``directive_failed_spike``) calava todo pico novo enquanto
ele estivesse aberto. Aqui cada pico tem o seu aviso, com a sua chave, e fecha
quando as tarefas DELE deixam de estar falhadas.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert

pytestmark = pytest.mark.django_db

SPIKE = "directive_failed_spike"


@pytest.fixture(autouse=True)
def _clean_cache():
    cache.clear()
    yield
    cache.clear()


def _run():
    call_command("check_directive_health", stdout=StringIO())


def _failed(n, *, minutes_ago):
    pks = []
    for _ in range(n):
        directive = Directive.objects.create(topic="notification.send", status="failed", payload={}, last_error="boom")
        Directive.objects.filter(pk=directive.pk).update(updated_at=timezone.now() - timedelta(minutes=minutes_ago))
        pks.append(directive.pk)
    return pks


def _first_spike(*, minutes_ago=40):
    """Um pico avisado há ``minutes_ago`` min, com as cinco falhas dele um pouco antes."""
    pks = _failed(5, minutes_ago=minutes_ago + 5)
    _run()
    alert = OperatorAlert.objects.get(type=SPIKE)
    OperatorAlert.objects.filter(pk=alert.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))
    return alert, pks


def test_falha_esquecida_de_outro_pico_nao_prende_o_aviso():
    alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks).update(status="done")  # o pico foi reprocessado
    _failed(1, minutes_ago=10)  # uma falha solta, depois do aviso, abaixo do limite

    _run()

    alert.refresh_from_db()
    assert alert.resolved_at is not None
    assert alert.resolved_by == "sistema: as tarefas que falharam foram reprocessadas"
    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1, "a falha solta não é pico"


def test_pico_novo_avisa_com_o_anterior_ainda_aberto():
    first, _ = _first_spike()
    _failed(5, minutes_ago=10)

    _run()

    open_spikes = OperatorAlert.objects.filter(type=SPIKE, resolved_at__isnull=True).order_by("created_at")
    assert open_spikes.count() == 2, "o pico novo avisa mesmo com o velho aberto"
    assert open_spikes.first().pk == first.pk
    assert "5 tarefas de fundo" in open_spikes.last().message


def test_cada_pico_fecha_pelas_tarefas_dele():
    first, first_pks = _first_spike()
    second_pks = _failed(5, minutes_ago=10)
    _run()
    others = list(OperatorAlert.objects.filter(type=SPIKE).exclude(pk=first.pk))
    assert len(others) == 1, "o segundo pico tem o aviso dele"
    second = others[0]

    Directive.objects.filter(pk__in=second_pks).update(status="done")
    _run()

    first.refresh_from_db()
    second.refresh_from_db()
    assert second.resolved_at is not None, "o segundo pico foi reprocessado"
    assert first.resolved_at is None, "as falhas do primeiro seguem sem tratamento"


def test_o_mesmo_pico_nao_avisa_duas_vezes_nem_depois_de_fechado():
    alert, _ = _first_spike(minutes_ago=5)
    _run()
    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1

    OperatorAlert.objects.filter(pk=alert.pk).update(resolved_at=timezone.now(), resolved_by="gerente")
    _run()
    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1, "quem fechou à mão já tratou estas falhas"


def test_tarefa_do_pico_que_falhou_de_novo_segura_o_aviso():
    """Achado do revisor (rodada 1): reprocessada e falhada outra vez depois do aviso, ela
    segue sendo do pico. O aviso só fecha quando nenhuma das tarefas dele está falhada."""
    alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks[1:]).update(status="done")
    Directive.objects.filter(pk=pks[0]).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())

    _run()

    alert.refresh_from_db()
    assert alert.resolved_at is None


def test_pico_reprocessado_que_falhou_de_novo_nao_avisa_duas_vezes():
    """Achado do revisor (rodada 2): as mesmas tarefas, de novo falhadas com o aviso delas
    aberto, seguem sendo daquele aviso; não viram um segundo pico."""
    _alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())

    _run()

    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1
