"""Aceite do #5663: a suíte dos parâmetros legais não depende da data em que roda.

O prazo de verdade continua cobrado, mas pela operação: o `maintenance_worker` roda `conferir_parametros_legais
--alertar`, o aviso crítico nasce 14 dias antes do vencimento (DEV-2026-1141) e a ponte de incidentes o leva a uma
issue, agora da Engenharia, que é quem lê a norma e renova o `conferido_em`. Na fila, o lembrete pelo relógio real
reprovava PRs de outros assuntos (5 vezes em 08/12) e voltaria a reprovar a partir de 09/03/2027.
"""

from __future__ import annotations

import inspect
from datetime import UTC, date, datetime, time
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from shopman.backstage.tests import test_conferir_parametros_legais as comando
from shopman.backstage.tests import test_parametros_legais_aviso_antecedido as antecedido
from shopman.shop.tests import test_legal_parameters as parametros

BRASILIA = ZoneInfo("America/Sao_Paulo")


@pytest.mark.parametrize("dia", [date(2027, 3, 9), date(2030, 1, 1)])
def test_os_testes_da_fila_passam_em_qualquer_data(dia):
    testes = [t for nome, t in vars(parametros).items() if nome.startswith("test_") and callable(t)]
    testes.append(comando.test_sem_vencidos_o_comando_diz_isso_e_para)
    assert all(not inspect.signature(t).parameters for t in testes)
    with patch("django.utils.timezone.now", return_value=datetime.combine(dia, time(12), tzinfo=BRASILIA)):
        for teste in testes:
            teste()


@pytest.mark.django_db
def test_o_aviso_antecedido_vale_quando_o_dia_utc_ja_virou(monkeypatch):
    # 01:00 UTC é 22:00 da véspera em Brasília: na CI, `date.today()` (UTC) fica um dia à frente da loja.
    with patch("django.utils.timezone.now", return_value=datetime.combine(date.today(), time(1), tzinfo=UTC)):
        antecedido.test_o_aviso_chega_14_dias_antes_do_vencimento(monkeypatch)
        antecedido.test_o_mesmo_alerta_e_atualizado_quando_vence(monkeypatch)
        comando.test_vencido_aparece_marcado(monkeypatch)


def test_o_aviso_chega_a_quem_renova_o_parametro():
    from shopman.backstage.incidents.owners import owner_for
    from shopman.backstage.models import OperatorAlert

    audiencia = OperatorAlert.audience_for_type("legal_parameter_stale")
    assert owner_for("legal_parameter_stale", audience=audiencia) == "Engenharia"
