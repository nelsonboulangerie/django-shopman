"""Aceite do #5664: o rejuvenescimento do seed passa mesmo com a meia-noite de Brasília no meio do teste.

No run 47974566979 (08/12) `test_rejuvenesce_um_banco_envelhecido_e_e_idempotente` atravessou a meia-noite
(23:58:57 a 00:00:00) entre o `--apply` e a segunda passada: a segunda passada viu um dia novo, replantou a vitrine
e não disse "Nada a fazer". Aqui o relógio está às 23:59 e vira para 00:00:30 do dia seguinte logo antes da segunda
passada, na noite daquele run (o relógio da máquina, que o teste não controla). O invariante é do TESTE: ele para
o relógio por dentro e não vê a virada, então passa em qualquer hora. Um dia novo pedir vitrine nova é o comando
certo, e não é o que este aceite mede.

O cenário roda só aqui (lá ele tem `__test__ = False`): o seed completo custa perto de um minuto na fila, e
`scripts/check_test_cost.py` conta cada um.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shopman.backstage.tests import test_refresh_seed_dates as cenario

BRASILIA = ZoneInfo("America/Sao_Paulo")


@pytest.mark.django_db
def test_o_rejuvenescimento_aguenta_a_meia_noite_no_meio(monkeypatch):
    noite = datetime(2026, 12, 8, 23, 59, tzinfo=BRASILIA)
    relogio = {"agora": noite}
    chamadas = []
    call_command = cenario.call_command

    def chamada_que_vira_o_dia(nome, *args, **kwargs):
        chamadas.append(nome)
        if chamadas.count("refresh_seed_dates") == 3:  # a segunda passada do --apply
            relogio["agora"] = noite + timedelta(minutes=1, seconds=30)
        return call_command(nome, *args, **kwargs)

    monkeypatch.setattr(cenario, "call_command", chamada_que_vira_o_dia)
    with patch("django.utils.timezone.now", side_effect=lambda: relogio["agora"]):
        cenario.test_rejuvenesce_um_banco_envelhecido_e_e_idempotente(monkeypatch)

    assert chamadas.count("refresh_seed_dates") == 3, chamadas
    assert relogio["agora"].date().isoformat() == "2026-12-09", "a meia-noite passou com o teste rodando"
