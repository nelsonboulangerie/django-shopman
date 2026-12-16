"""#3102: cada pico de tarefas falhadas tem o seu aviso, com a sua chave, e fecha pelas tarefas DELE.

No ``main`` de antes, uma falha esquecida de outro pico prendia o aviso aberto para sempre,
e a chave fixa calava todo pico novo enquanto ele estivesse aberto.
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
    """Revisor, rodada 1: a tarefa do pico que falhou de novo depois do aviso segue sendo dele."""
    alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks[1:]).update(status="done")
    Directive.objects.filter(pk=pks[0]).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())

    _run()

    alert.refresh_from_db()
    assert alert.resolved_at is None


def test_pico_reprocessado_que_falhou_de_novo_nao_avisa_duas_vezes():
    """Revisor, rodada 2: falhadas de novo com o aviso delas aberto, não viram outro pico."""
    _alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())

    _run()

    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1


def test_falha_de_novo_antes_de_fechar_a_mao_e_do_mesmo_pico():
    """Revisor, rodada 3: a falha de antes do fechamento à mão é tratada por ele."""
    alert, pks = _first_spike()
    Directive.objects.filter(pk__in=pks).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())
    OperatorAlert.objects.filter(pk=alert.pk).update(resolved_at=timezone.now(), resolved_by="gerente")

    _run()

    assert OperatorAlert.objects.filter(type=SPIKE).count() == 1


def test_falha_de_novo_depois_do_aviso_fechado_e_falha_nova():
    """O outro lado da régua: depois de o aviso fechar, falhar de novo é falha nova."""
    alert, pks = _first_spike()
    OperatorAlert.objects.filter(pk=alert.pk).update(
        resolved_at=timezone.now() - timedelta(minutes=20), resolved_by="gerente"
    )
    Directive.objects.filter(pk__in=pks).update(attempts=2, last_error="falhou outra vez", updated_at=timezone.now())

    _run()

    assert OperatorAlert.objects.filter(type=SPIKE, resolved_at__isnull=True).count() == 1
