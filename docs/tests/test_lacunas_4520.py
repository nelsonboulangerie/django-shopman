"""Aceite do reparo das duas lacunas da auditoria #4520 na ficha fechada DEV-2026-269.

A auditoria do PR #4507 mediu duas lacunas na ficha que descreveu a Finalização e o lote curto:

1. o `## Pronto é` manda a tela vazia dizer "Nenhum lote em produção..." sem lote nenhum, mas o
   `## Contrato` manda o mesmo `data-close-empty` dizer "Nenhum lote aguardando finalização." para
   "sem lote nenhum, ou com todos já finalizados";
2. o `## Contrato` nomeia "o filtro é da projeção" e manda o "teste do lote que não entra" para
   `ClosePage.test.ts`, onde ele não vive: o planejado sai em `build_qc_kiosk` e é provado em
   `test_qc_kiosk.py`.

O comportamento do `main` já está correto e coberto; as lacunas são de prosa da ficha fechada. A
ficha fechada não é reescrita (#4991): a decisão mora na ficha do reparo e neste aceite, que roda os
dois testes da issue como retrato histórico e trava o comportamento vivo.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e passa
neste PR. Lê `docs/`, `shopman/` e `surfaces/`; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1093.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-269.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1093.json"
CLOSE = RAIZ / "surfaces/production-nuxt/app/pages/close.vue"
CLOSE_TEST = RAIZ / "surfaces/production-nuxt/tests/components/ClosePage.test.ts"
KIOSK = RAIZ / "shopman/backstage/projections/production.py"
KIOSK_TEST = RAIZ / "shopman/backstage/tests/test_qc_kiosk.py"
ACEITE = "docs/tests/test_lacunas_4520.py"

# Os dois comandos da issue #4520, copiados como ela os publicou. Eles medem a ficha fechada, que
# continua com as duas frases históricas; o aceite os roda e espera 1, como o #4475.
TESTE_LACUNA_1 = r"! (tr -s ' \n' ' ' < docs/frentes/DEV-2026-269.md | grep -qF 'Nenhum lote em produção. O lote aparece aqui depois do Confirmar, na Produção.' && tr -s ' \n' ' ' < docs/frentes/DEV-2026-269.md | grep -qF 'sem lote nenhum, ou com todos já finalizados')"
TESTE_LACUNA_2 = r"! (tr -s ' \n' ' ' < docs/frentes/DEV-2026-269.md | grep -qF 'o filtro é da projeção' && tr -s ' \n' ' ' < docs/frentes/DEV-2026-269.md | grep -qF 'vira o teste do lote que não entra')"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    texto = _texto(FICHA)
    inicio = texto.find("## Lacunas da auditoria #4520")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4520"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return " ".join(secao[inicio:fim if fim >= 0 else len(secao)].split())


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=60)


def test_lacuna_1_as_duas_telas_vazias_sao_distintas_e_testadas():
    close = _texto(CLOSE)
    assert "Nenhum lote em produção. O lote aparece aqui depois do Confirmar, na Produção." in close, (
        "a tela vazia sem lote nenhum não diz onde o lote nasce"
    )
    assert "Nenhum lote aguardando finalização." in close, (
        "a tela vazia com todos finalizados não diz o caso"
    )
    assert close.count("data-close-empty") >= 2, "as duas telas vazias não têm marcador próprio"
    assert "kiosk && !kiosk.orders.length" in close, "o caso sem lote nenhum perdeu a condição"
    assert "kiosk && !openOrders.length" in close, "o caso com todos finalizados perdeu a condição"

    teste = _texto(CLOSE_TEST)
    assert "sem lote em produção, a tela diz onde o lote nasce e leva à Produção do mesmo dia (#3654)" in teste, (
        "o teste do caso sem lote nenhum não existe em ClosePage.test.ts"
    )
    assert "com todos os lotes já finalizados, a tela diz isso e também leva à Produção (#3654)" in teste, (
        "o teste do caso com todos finalizados não existe em ClosePage.test.ts"
    )
    assert "busca sem resultado não manda para a Produção: há lote no dia (#3654)" in teste, (
        "o teste da busca ativa sem resultado não existe em ClosePage.test.ts"
    )

    decisao = _decisao(1)
    assert "duas telas vazias" in decisao
    assert "casos distintos" in decisao
    assert "retrato histórico" in decisao
    assert "#4991" in decisao


def test_lacuna_2_o_planejado_sai_na_projecao_e_a_tela_nao_filtra_status():
    kiosk = _texto(KIOSK)
    trecho = kiosk.split("def build_qc_kiosk(", 1)[1].split("\ndef ", 1)[0]
    assert "target_date=selected_date" in trecho, "a projeção do quiosque perdeu a data do lote"
    assert "status__in=(WorkOrder.Status.STARTED, WorkOrder.Status.FINISHED)" in trecho, (
        "a projeção do quiosque voltou a listar o lote planejado"
    )

    close = _texto(CLOSE)
    open_orders = close.split("const openOrders = computed(() =>", 1)[1].split(");", 1)[0]
    assert "!o.closed && matches(o)" in open_orders, "a tela deixou de descartar o lote fechado"
    assert "status" not in open_orders, "a tela voltou a decidir status em vez de confiar na projeção"

    kiosk_test = _texto(KIOSK_TEST)
    assert "def test_kiosk_nao_lista_o_lote_que_ainda_nao_foi_confirmado(recipe):" in kiosk_test, (
        "a prova do planejado fora não está na projeção do quiosque"
    )
    assert "assert [card.pk for card in kiosk.orders] == [started.pk]" in kiosk_test, (
        "a prova do planejado fora não afirma a lista do quiosque"
    )

    teste = _texto(CLOSE_TEST)
    assert 'status: "planned"' not in teste, "a tela é montada com lote planejado, o que a faria decidir status"
    assert 'status: "PLANNED"' not in teste, "a tela é montada com lote planejado, o que a faria decidir status"

    decisao = _decisao(2)
    assert "o filtro é da projeção" in decisao
    assert "test_kiosk_nao_lista_o_lote_que_ainda_nao_foi_confirmado" in decisao
    assert "retrato histórico" in decisao
    assert "#4991" in decisao


def test_os_dois_testes_da_issue_ficam_como_retrato_historico():
    """A ficha fechada mantém as frases que a issue mediu; o aceite não as corrige (#4991)."""
    for numero, comando in ((1, TESTE_LACUNA_1), (2, TESTE_LACUNA_2)):
        proc = _rodar(comando)
        assert proc.returncode == 1, (
            numero,
            "o teste histórico da issue deveria sair 1 com a ficha fechada intacta",
            proc.returncode,
            proc.stdout[-800:],
        )
        assert proc.stderr.strip() == "", (numero, "o teste histórico falhou por exceção", proc.stderr[-800:])


def test_a_ficha_do_reparo_entra_fechada_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["id"] == "DEV-2026-1093"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1093"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_ficha_fechada_nao_e_reescrita():
    bruto = _texto(FICHA_AUDITADA)
    ficha = _cabecalho(bruto)
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 12, "a ficha fechada perdeu ou ganhou provas no reparo"
    texto = " ".join(bruto.split())
    assert "Nenhum lote em produção. O lote aparece aqui depois do Confirmar, na Produção." in texto, (
        "o ## Pronto é da ficha fechada foi reescrito"
    )
    assert "sem lote nenhum, ou com todos já finalizados" in texto, (
        "o ## Contrato da ficha fechada foi reescrito"
    )
    assert "vira o teste do lote que não entra" in texto, (
        "a atribuição histórica do teste do lote que não entra foi reescrita"
    )
