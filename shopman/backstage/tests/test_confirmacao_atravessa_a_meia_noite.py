"""O gesto recusado às 23h55 e confirmado às 0h05 vale no dia em que começou (DEV-2026-2009, #6385).

A tela da Finalização relê com o dia que está mostrando, e aqui o pedido faz como ela.
"""

import time
from datetime import datetime, timedelta

import pytest
from django.utils import timezone
from shopman.craftsman.models import WorkOrder

from shopman.backstage.tests.test_confirmacao_resiste_a_releitura import PORTAS, Tentativa, _abre_a_recusa, _gravado
from shopman.backstage.tests.test_confirmacao_resiste_a_releitura import casa as casa  # fixture

pytestmark = pytest.mark.django_db


@pytest.fixture
def relogio(monkeypatch):
    """São 23h55 na loja; chamar adianta os segundos."""
    agora, hora = timezone.now, time.time
    hoje = timezone.localtime()
    passou = [(datetime.combine(hoje.date(), datetime.min.time(), hoje.tzinfo) + timedelta(hours=23, minutes=55) - hoje).total_seconds()]
    monkeypatch.setattr(timezone, "now", lambda: agora() + timedelta(seconds=passou[0]))
    monkeypatch.setattr(time, "time", lambda: hora() + passou[0])
    return lambda segundos: passou.__setitem__(0, passou[0] + segundos)


@pytest.fixture
def tela(relogio, casa, monkeypatch):
    """O painel com um gesto aberto: toda releitura leva o dia que veio na primeira."""
    le, dia = casa.get, {}

    def rele(url):
        resposta = le(url, dia)
        dia["date"] = resposta.json()["qc"]["selected_date"]
        return resposta

    monkeypatch.setattr(casa, "get", rele)
    return casa


@pytest.mark.parametrize("porta", [porta for porta in PORTAS if "finish" in PORTAS[porta][0]])
def test_recusado_antes_da_meia_noite_se_confirma_depois_dela(tela, relogio, porta):
    ontem = timezone.localdate()
    tentativa, resposta = _abre_a_recusa(tela, porta)
    relogio(590)
    assert timezone.localdate() == ontem + timedelta(days=1), "o relógio passou da meia-noite"

    passou = tentativa.envia(**resposta)

    assert passou.status_code == 200, f"a meia-noite derrubou a confirmação: {passou.content[:200]}"
    assert WorkOrder.objects.get(ref=passou.json()["wo_ref"]).target_date == ontem, "o lote é do dia em que começou"


def test_passado_o_prazo_o_avulso_de_ontem_diz_o_que_fazer_e_nao_grava(tela, relogio):
    tentativa = Tentativa(tela, "avulso com falta, PIN")
    tentativa.recusa()
    antes = _gravado()
    relogio(26 * 60)

    recusa = tentativa.envia()

    assert recusa.status_code == 400, recusa.content
    painel = tela.get("/api/v1/backstage/production/qc/").json()["qc"]
    avulso = next(item for item in painel["actions"] if item["kind"] == "quick_finish")
    assert not avulso["enabled"] and "Confirme de novo para registrar hoje" in avulso["reason"]
    assert _gravado() == antes
