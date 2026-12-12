"""Aceite do reparo do lote "Lacunas da auditoria #4929".

A auditoria do PR #4928 mediu duas lacunas no aceite da ficha fechada DEV-2026-280: o teste não
exercia o retorno 0 do vigia com um ``directive_worker_stale`` já aberto antes da volta, e não
armava as portas que a sonda não pode tocar (``record_webhook_delivery`` e o batimento do
``worker_heartbeat``). O comportamento de produção já estava correto; faltava o teste que o trava.

A ficha fechada não é reescrita (#4991). Este arquivo falha por ``AssertionError`` no ``main`` de
antes (a ficha do reparo e os testes novos não existem) e passa neste PR. Lê ``docs/`` e
``shopman/``; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1111.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-280.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1111.json"
TESTE = RAIZ / "shopman/backstage/tests/test_fantasma_alpha.py"
ACEITE = "docs/tests/test_lacunas_4929.py"
NOME_L1 = "test_aviso_aberto_do_worker_antes_da_volta_vale_como_percepcao_sem_duplicar"
NOME_L2 = "test_a_volta_nao_grava_batimento_nem_entrega_de_webhook"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _corpo(texto: str, nome: str) -> str:
    inicio = texto.find(f"def {nome}(")
    assert inicio >= 0, f"o teste {nome} não existe"
    seguinte = texto.find("\ndef ", inicio + 1)
    return texto[inicio:seguinte if seguinte >= 0 else len(texto)]


def test_o_aviso_aberto_do_worker_antes_da_volta_tem_teste_de_percepcao_sem_duplicar():
    corpo = _corpo(_texto(TESTE), NOME_L1)
    assert "OperatorAlert.objects.create(" in corpo, "o teste não abre o aviso real antes da volta"
    assert "type=flow_watch.WORKER_ALERT" in corpo, "o aviso não é o directive_worker_stale"
    assert "flow_watch.WORKER_MARKER" in corpo, "o aviso não tem o marcador que o vigia lê"
    assert 'assert parado["ok"] is True' in corpo, "o retorno 0 continua sendo tratado como falha"
    assert 'assert parado["detail"]["alert_pk"] == aviso.pk' in corpo, (
        "o teste não prova que a percepção veio do aviso já aberto"
    )
    assert "assert depois == 1" in corpo, "a volta pode duplicar o aviso que já estava aberto"
    assert "assert aviso.resolved_at is None" in corpo, "a volta pode fechar o aviso real"
    assert "UserNotification.objects.filter(user=alpha, source_ref=flow_watch.WORKER_FLOW).exists()" in corpo, (
        "o teste não exige o sino do aviso já aberto"
    )


def test_a_volta_nao_grava_batimento_nem_entrega_de_webhook_tem_teste():
    corpo = _corpo(_texto(TESTE), NOME_L2)
    assert "worker_heartbeat.beat" in corpo, "o teste não arma a porta do batimento"
    assert "flow_watch.record_webhook_delivery" in corpo, "o teste não arma a porta da entrega do webhook"
    assert "assert chamadas == []" in corpo, "uma porta chamada pela sonda não reprova"
    assert "assert worker_heartbeat.last_beat(flow_watch.WORKER) == batimento_antes" in corpo, (
        "o teste não prova que o batimento não foi renovado"
    )
    assert 'assert cache.get("flow_watch:recorded:fantasma-alpha") is None' in corpo, (
        "o teste não prova que o cache da entrega do webhook não foi poluído"
    )


def test_as_duas_medidas_da_issue_4929_cobrem_o_arquivo():
    teste = _texto(TESTE)
    assert "OperatorAlert.objects.create(" in teste or "OperatorAlert.objects.get_or_create(" in teste, (
        "a medida da lacuna 1 não encontra o aviso decorado no teste"
    )
    assert teste.count("record_webhook_delivery") > 0, "a medida da lacuna 2 não encontra a porta da entrega"
    assert teste.count("worker_heartbeat.beat") > 1, "a medida da lacuna 2 não encontra o batimento armado"


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1111"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert "shopman/backstage/tests/test_fantasma_alpha.py" in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1111"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_ficha_fechada_nao_e_reescrita():
    ficha = _cabecalho(_texto(FICHA_AUDITADA))
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 11, "a ficha fechada perdeu ou ganhou provas no reparo"
