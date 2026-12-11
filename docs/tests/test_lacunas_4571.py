"""Aceite do reparo das três lacunas da auditoria #4571 na ficha fechada DEV-2026-274.

A auditoria do PR #4565, na árvore `ffbf5d81`, mediu três lacunas na ficha que descreveu a corrida
agrupada da TaOn:

1. o dedupe do aviso de corrida sem pedido com `alert_adapter.exists` impediria o aviso de voltar
   depois de o operador fechar no X, e a causa continuaria;
2. o aceite da leitura da agrupadora prometia só envelopes com uma entrada, então uma implementação
   que olhasse apenas `errors[0]` passaria e perderia o `grouped_into` depois de um erro 67;
3. a gravação de `grouped_orders` não definia o bloqueio da linha da agrupadora, então duas batidas
   simultâneas poderiam perder uma relação.

O comportamento do `main` já está correto nas três. A lacuna 1 era premissa errada: o X do sino é o
Visto (acknowledge), não a resolução, e o aviso reconhecido continua ativo e no sino. A ficha fechada
não é reescrita (#4991): a decisão mora na ficha do reparo e neste aceite, que roda os três testes
da issue como retrato histórico e trava o comportamento vivo.

Este arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e passa
neste PR. Lê `docs/`, `shopman/`, `surfaces/` e `scripts/`; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1098.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-274.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1098.json"
COURIER = RAIZ / "shopman/shop/services/courier.py"
ALERT_ADAPTER = RAIZ / "shopman/shop/adapters/alert.py"
USE_ALERTS = RAIZ / "surfaces/orders-nuxt/app/composables/useAlerts.ts"
WEBHOOK_TEST = RAIZ / "shopman/shop/tests/test_machine_webhook.py"
ALERTS_SURFACE_TEST = RAIZ / "shopman/backstage/tests/test_api_alerts_surface.py"
MACHINE = RAIZ / "shopman/shop/adapters/courier_machine.py"
MACHINE_TEST = RAIZ / "shopman/shop/tests/test_courier_machine_adapter.py"
CONCURRENCY = RAIZ / "shopman/shop/tests/test_courier_grouped_concurrency.py"
RUNTIME = RAIZ / "scripts/run_runtime_tests.py"
ACEITE = "docs/tests/test_lacunas_4571.py"

# Os três comandos da issue #4571, copiados como ela os publicou. Eles medem a ficha fechada, que
# continua com as frases históricas; o aceite os roda e espera 1, como o #4475.
TESTE_LACUNA_1 = "! grep -qF 'alert_adapter.exists(tipo, message_contains=marcador)' docs/frentes/DEV-2026-274.md"
TESTE_LACUNA_2 = "grep -qF 'um erro sem agrupadora antes de outro erro 97 com agrupadora' docs/frentes/DEV-2026-274.md"
TESTE_LACUNA_3 = "grep -qiE 'concorr|simultâne|duas batidas.*mesma agrupadora' docs/frentes/DEV-2026-274.md"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _plano(texto: str) -> str:
    return " ".join(texto.split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    texto = _texto(FICHA)
    inicio = texto.find("## Lacunas da auditoria #4571")
    assert inicio >= 0, "a ficha do reparo não registra as lacunas da #4571"
    secao = texto[inicio:]
    marcador = f"- Lacuna {numero} ("
    inicio = secao.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = secao.find("\n- Lacuna ", inicio + 1)
    return _plano(secao[inicio:fim if fim >= 0 else len(secao)])


def _rodar(comando: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", "-c", comando], cwd=RAIZ, capture_output=True, text=True, timeout=60)


def test_lacuna_1_o_visto_nao_fecha_e_o_aviso_vive_ate_a_causa():
    use_alerts = _plano(_texto(USE_ALERTS))
    assert '"Visto": registra que alguém leu. O alerta continua no sino até a causa' in use_alerts, (
        "o X do sino deixou de ser o Visto que mantém o alerta ativo"
    )
    assert "acabar, porque é o sistema que confirma que ela acabou." in use_alerts, (
        "o aviso reconhecido deixou de viver até a causa acabar"
    )

    alert_adapter = _plano(_texto(ALERT_ADAPTER))
    assert 'Return whether the immutable alert fact was ever recorded.' in alert_adapter, (
        "o exists deixou de consultar o fato imutável"
    )

    webhook = _texto(WEBHOOK_TEST)
    assert "def test_a_ride_without_order_becomes_an_alert_once(shop, code, label):" in webhook, (
        "o teste de um aviso por corrida não existe"
    )
    assert "Uma vez por corrida, mesmo depois de o operador fechar o aviso." in _plano(_texto(COURIER)), (
        "o aviso de corrida sem pedido deixou de ser uma vez por corrida"
    )

    alerts_surface = _texto(ALERTS_SURFACE_TEST)
    assert "def test_list_keeps_acknowledged_alert_until_the_cause_is_resolved(client, operator, alert):" in alerts_surface, (
        "o teste do reconhecido que continua ativo não existe"
    )

    decisao = _decisao(1)
    assert "o X do sino é o Visto" in decisao
    assert "continua ativo e no sino" in decisao
    assert "#4991" in decisao


def test_lacuna_2_o_agrupador_vem_da_entrada_97_depois_de_outra():
    machine = _plano(_texto(MACHINE))
    assert "for error in errors or []:" in machine, "o _grouped_into deixou de percorrer todas as entradas"
    assert 'str(error.get("code")).strip() != str(GROUPED_ERROR_CODE)' in machine, (
        "o _grouped_into deixou de filtrar pelo código 97"
    )
    assert 'value = str(error.get("solicitacao_agrupadora_id") or "").strip()' in machine, (
        "o _grouped_into deixou de ler o id da agrupadora"
    )

    machine_test = _plano(_texto(MACHINE_TEST))
    assert "def test_the_grouper_comes_from_any_97_entry_code_as_text_or_number(errors):" in machine_test, (
        "o teste da entrada 97 depois de outra não existe"
    )
    assert '{"code": 67, "message": "Não pode"}, {"code": 97, "message": "Solicitação foi agrupada", "solicitacao_agrupadora_id": 802562401}' in machine_test, (
        "o caso do erro 67 antes do 97 não está no teste"
    )
    assert '"solicitacao_agrupadora_id": "802562401"' in machine_test, (
        "o caso do código 97 como texto não está no teste"
    )

    decisao = _decisao(2)
    assert "já resolvido no main" in decisao
    assert "test_the_grouper_comes_from_any_97_entry_code_as_text_or_number" in decisao
    assert "#4991" in decisao


def test_lacuna_3_a_agrupadora_e_travada_antes_de_reler_o_grouped_orders():
    courier = _texto(COURIER)
    trecho = courier.split("def _set_grouped_member(", 1)[1].split("\ndef ", 1)[0]
    lock = trecho.index("Order.objects.select_for_update().get(pk=host.pk)")
    refresh = trecho.index("host.refresh_from_db()")
    read = trecho.index('members = [str(ref) for ref in block.get("grouped_orders") or []]')
    assert lock < refresh < read, "a agrupadora é relida sem a trava da linha antes"
    assert "with transaction.atomic():" in trecho, "a trava e a releitura não estão na mesma transação"

    concurrency = _texto(CONCURRENCY)
    assert "requires_postgres = pytest.mark.skipif" in concurrency, "o teste de concorrência não exige PostgreSQL"
    assert "threading.Barrier(2)" in concurrency, "o teste de concorrência não dispara as duas batidas juntas"
    assert "courier.record_grouped(order, grouper_ref)" in concurrency, (
        "o teste de concorrência não chama a gravação da agrupadora"
    )
    assert "sorted(members) == sorted([first.ref, second.ref])" in concurrency, (
        "o teste de concorrência não afirma as duas relações"
    )
    assert "shopman/shop/tests/test_courier_grouped_concurrency.py" in _texto(RUNTIME), (
        "o teste de concorrência ficou fora do gate de runtime"
    )

    decisao = _decisao(3)
    assert "select_for_update" in decisao
    assert "refresh_from_db" in decisao
    assert "test_courier_grouped_concurrency.py" in decisao
    assert "#4991" in decisao


def test_os_tres_testes_da_issue_ficam_como_retrato_historico():
    """A ficha fechada mantém as frases que a issue mediu; o aceite não as corrige (#4991)."""
    for numero, comando in ((1, TESTE_LACUNA_1), (2, TESTE_LACUNA_2), (3, TESTE_LACUNA_3)):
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
    assert ficha["id"] == "DEV-2026-1098"
    assert ficha["tipo"] == "reparo"
    assert ficha["estado"] == "FECHADA"
    assert ficha["trilho"] == "rapido"
    assert ficha["aceite"] == [ACEITE]
    assert len(ficha["tarefas"]) == 1
    tarefa = ficha["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1098"
    assert ledger["estado"] == "FEITO"
    assert ledger["prova"].startswith("PR #"), "o compromisso FEITO cita o PR da prova"


def test_a_ficha_fechada_nao_e_reescrita():
    bruto = _texto(FICHA_AUDITADA)
    ficha = _cabecalho(bruto)
    assert ficha["estado"] == "FECHADA"
    assert len(ficha["provas"]) == 14, "a ficha fechada perdeu ou ganhou provas no reparo"
    texto = _plano(bruto)
    assert "alert_adapter.exists(tipo, message_contains=marcador)" in texto, (
        "o dedupe histórico do aviso foi reescrito"
    )
    assert "um aviso ao operador, um por corrida." in texto, (
        "o um aviso por corrida da ficha fechada foi reescrito"
    )
    assert "um erro sem agrupadora antes de outro erro 97 com agrupadora" not in texto, (
        "a lacuna 2 foi escrita na ficha fechada"
    )
    assert "concorrência" not in texto.lower(), "a lacuna 3 foi escrita na ficha fechada"
