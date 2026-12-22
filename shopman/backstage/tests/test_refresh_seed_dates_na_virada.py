"""Aceite do #5664: o cenário do rejuvenescimento não lê o relógio da máquina, então passa em qualquer hora.

No run 47974566979 (08/12) `test_rejuvenesce_um_banco_envelhecido_e_e_idempotente` atravessou a meia-noite
(23:58:57 a 00:00:00) entre o `--apply` e a segunda passada: a segunda passada viu um dia novo, replantou a vitrine
e não disse "Nada a fazer". Aqui o relógio da máquina está às 23:59 de 08/12 e vira para 00:00:30 de 09/12 logo
antes da segunda passada. O que se mede é o TESTE: toda passada do comando vê o mesmo instante, o que o teste fixou,
e a virada lá fora não o derruba. Um dia novo pedir vitrine nova é o comando certo, e não é o que se mede aqui.

O cenário roda só aqui (lá ele tem `__test__ = False`): o seed completo custa perto de um minuto na fila, e
`scripts/check_test_cost.py` conta cada um.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from shopman.backstage.tests import test_refresh_seed_dates as cenario

BRASILIA = ZoneInfo("America/Sao_Paulo")


@pytest.mark.django_db
def test_o_cenario_ve_um_instante_so_com_a_meia_noite_no_meio(monkeypatch):
    noite = datetime(2026, 12, 8, 23, 59, tzinfo=BRASILIA)
    relogio = {"agora": noite}
    chamadas, vistos = [], []
    call_command = cenario.call_command

    def chamada_que_vira_o_dia(nome, *args, **kwargs):
        chamadas.append(nome)
        if chamadas.count("refresh_seed_dates") == 3:  # a segunda passada do --apply
            relogio["agora"] = noite + timedelta(minutes=1, seconds=30)
        if nome == "refresh_seed_dates":
            vistos.append(timezone.now())  # o instante que o comando vai ler
        return call_command(nome, *args, **kwargs)

    monkeypatch.setattr(cenario, "call_command", chamada_que_vira_o_dia)
    with patch("django.utils.timezone.now", side_effect=lambda: relogio["agora"]):
        cenario.test_rejuvenesce_um_banco_envelhecido_e_e_idempotente(monkeypatch)

    assert relogio["agora"].date().isoformat() == "2026-12-09", "a meia-noite da máquina passou com o teste rodando"
    assert len(vistos) == 3 and len(set(vistos)) == 1, f"as passadas viram instantes diferentes: {vistos}"
