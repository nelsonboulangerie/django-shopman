"""Aceite da DEV-2026-1500: a porta do teste do fantasma não sobra no produto depois dele.

O run 50928353263 (fila do #5641) perdeu o aviso "Promessa em risco" de três testes do
lote curto: no mesmo worker, o teste da porta do fantasma trocava
``observability.create_operator_alert`` por nome, a volta da sonda importava o
``production_promise`` pela primeira vez, e o módulo guardava a troca depois do teste. O
lote curto seguinte chamava a porta, estourava, e o aviso não nascia.

O aceite força o mesmo caminho: tira o ``production_promise`` do cache de módulos, roda o
teste da porta e confere que o módulo que nasceu durante a volta chama o
``create_operator_alert`` de verdade.
"""

from __future__ import annotations

import sys

import pytest

from shopman.backstage.tests import test_fantasma_alpha as fantasma
from shopman.backstage.tests.test_fantasma_alpha import alpha, sem_rede  # noqa: F401 (fixtures autouse)

pytestmark = pytest.mark.django_db

MODULO = "shopman.shop.services.production_promise"


def test_o_modulo_importado_na_volta_fica_com_o_aviso_de_verdade(monkeypatch):
    from shopman.shop import services
    from shopman.shop.services import observability

    monkeypatch.delitem(sys.modules, MODULO, raising=False)
    monkeypatch.delattr(services, "production_promise", raising=False)

    with pytest.MonkeyPatch.context() as volta:
        fantasma.test_porta_chamada_na_volta_fica_anotada_e_nao_sai(volta, fantasma.PORTAS[1])

    assert MODULO in sys.modules, "a volta da sonda importa o production_promise"
    assert sys.modules[MODULO].create_operator_alert is observability.create_operator_alert, (
        "a porta do teste ficou no production_promise: o próximo lote curto perde o aviso"
    )
