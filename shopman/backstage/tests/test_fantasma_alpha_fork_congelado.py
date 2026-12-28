"""A volta não duplica a memória do worker (DEV-2026-1584, DEV-2026-1958).

A primeira resposta foi congelar o heap do pai no fork; o contêiner seguiu caindo (25, 26 e 28/12/2026). Agora a volta
não abre processo nenhum: roda no worker, que se troca por um novo quando o ciclo acaba.
"""

from __future__ import annotations

import os

import pytest
from django.core.management import call_command

from shopman.backstage.models import FantasmaAlphaRun
from shopman.backstage.tests.test_fantasma_alpha import alpha, sem_rede  # noqa: F401  (fixtures autouse)

pytestmark = pytest.mark.django_db


def test_a_volta_nao_abre_outro_processo_para_rodar(monkeypatch):
    def fork():
        raise AssertionError("a volta abriu um fork do worker")

    monkeypatch.setattr(os, "fork", fork)
    call_command("fantasma_alpha", "--force")
    assert FantasmaAlphaRun.objects.get().ok is True
