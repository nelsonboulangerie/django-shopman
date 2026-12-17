"""As probes testadas pelo que afirmam, não pelo relógio do check de processo (#5410).

O ``ProcessCheck`` do Watchman declara 50 ms, e o runner rebaixa a UNKNOWN (público ``skipped``) o check que
passa do prazo. Na fila (``-n auto``), uma pausa do processo de teste passa disso, e o teste do pool reprovava
pelo ``ok`` do ``process``, que ele não testa (runs 49986927121 e 49989053239). Aqui a pausa é simulada de
forma determinística, maior que o prazo, e cada teste de probe que afirma sobre outra coisa (pool, alias, quais
checks rodam) tem de seguir verde. O prazo de produção não muda.
"""

from __future__ import annotations

import inspect
import time

import pytest
from django.test import Client
from django.urls import reverse
from shopman.watchman.checks import ProcessCheck

from shopman.shop import pool_liveness
from shopman.shop.tests import test_health, test_self_healing, test_watchman_integration

PAUSA_SECONDS = ProcessCheck.timeout_seconds + 0.03

ALVOS = [
    test_self_healing.test_live_stays_200_while_the_pool_hands_out_connections,
    test_self_healing.test_stuck_pool_with_database_up_fails_liveness,
    test_watchman_integration.test_pool_failure_is_structured_for_cli_but_redacted_from_public_probe,
    test_watchman_integration.test_unknown_observer_result_does_not_restart_the_process,
    test_watchman_integration.test_storefront_ingress_has_its_own_public_probe_alias,
    test_health.test_live_is_process_only_when_all_dependencies_are_down,
    test_health.test_legacy_health_alias_keeps_the_safe_liveness_contract,
]


@pytest.fixture
def processo_pausado(monkeypatch):
    """O check de processo pausa além do prazo dele, como numa coleta de lixo ou CPU disputada."""
    original = ProcessCheck.run

    def pausado(self, context):
        time.sleep(PAUSA_SECONDS)
        return original(self, context)

    monkeypatch.setattr(ProcessCheck, "run", pausado)
    pool_liveness.reset()
    yield
    pool_liveness.reset()


@pytest.mark.django_db
def test_a_pausa_simulada_estoura_o_prazo_do_check_de_processo(processo_pausado):
    response = Client().get(reverse("health-live"))
    assert response.status_code == 200, "pausa do processo não reinicia o processo"
    assert response.json()["checks"]["process"] == "skipped"


@pytest.mark.django_db
@pytest.mark.parametrize("alvo", ALVOS, ids=lambda alvo: f"{alvo.__module__.rsplit('.', 1)[-1]}::{alvo.__name__}")
def test_probe_segue_verde_com_o_processo_pausado(alvo, processo_pausado, monkeypatch):
    fixtures = {"client": Client(), "monkeypatch": monkeypatch}
    alvo(**{nome: fixtures[nome] for nome in inspect.signature(alvo).parameters})
