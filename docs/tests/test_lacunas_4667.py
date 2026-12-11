"""Aceite do reparo das lacunas da auditoria #4667 na ficha DEV-2026-287.

A auditoria do PR #4648 (árvore 27dffc3afc83) mediu três lacunas na ficha que documenta a frente da
identidade do titular do número:

1. A prévia do dono em 375 px e desktop que a #3451 pede ficou "decisão a confirmar" na seção Fora
   desta frente, sem tarefa nem aceite, e a tarefa 3 fechou a #3451 mesmo assim. Exige navegador e a
   palavra do dono, então fica na issue #4938 e a ficha passa a apontar para ela.
2. O contrato da tarefa 3 tratava qualquer sucesso do ``POST /api/v1/account/not-me/`` como
   desligamento, sem ler o ``released`` que a API devolve. O #4762 já corrigiu a tela; o contrato
   passa a registrar o caso.
3. A prova 6 só grepa a rota, a chamada do serviço e o nome do teste; passa a executar o teste do
   servidor.

No main de antes este aceite falha por ``AssertionError``: o contrato não cita ``released``, a prova 6
não roda pytest e a ficha não aponta para a #4938. No PR, ele lê a ficha real e os testes; não toca
banco, rede nem browser.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-287.md"
NOVA = RAIZ / "docs/frentes/DEV-2026-1038.md"
ACEITE = "docs/tests/test_lacunas_4667.py"
SERVIDOR = RAIZ / "shopman/storefront/tests/security/test_number_changes_owner.py"
TELA = RAIZ / "surfaces/storefront-nuxt/tests/pages/accountNotMeNotReleased.test.ts"
TESTE_SERVIDOR = "test_nao_sou_eu_desliga_o_numero_da_conta_e_encerra_a_sessao"
RUNNER = re.compile(r"(?:python3?|\.venv/bin/python|\$PY\"?)\s+-m\s+pytest|\bpytest\b")
AVISO_NAO_DESLIGADO = "Você saiu da conta. Este número já não estava ligado a ela."


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _tarefa_3() -> str:
    texto = _texto(FICHA)
    assert "### Tarefa 3:" in texto, "a ficha não tem a seção da tarefa 3"
    return texto.split("### Tarefa 3:")[1].split("## Constituição")[0]


def _fora_desta_frente() -> str:
    texto = _texto(FICHA)
    assert "## Fora desta frente" in texto, "a ficha não tem a seção Fora desta frente"
    return texto.split("## Fora desta frente", 1)[1].split("## Notas por tarefa", 1)[0]


def _corpo_do_teste(nome: str = TESTE_SERVIDOR) -> str:
    texto = _texto(SERVIDOR)
    assert f"def {nome}(" in texto, f"o teste {nome} não existe no servidor"
    return texto.split(f"def {nome}(")[1].split("\ndef ")[0]


def test_lacuna_1_a_previa_do_dono_fica_na_issue_4938():
    secao = _fora_desta_frente()
    assert "a prévia vai no relatório" not in secao, "a ficha ainda promete a prévia no relatório"
    bullet = next((item for item in secao.split("\n- ") if "A prévia do dono" in item), "")
    assert bullet, "a seção Fora desta frente não lista a prévia do dono"
    assert "não foi produzida nem aprovada" in bullet, "a prévia não está registrada como não produzida"
    assert "#4938" in bullet, "o item da prévia não aponta para a issue"


def test_lacuna_2_o_contrato_le_o_released():
    contrato = _tarefa_3()
    assert "released" in contrato, "o contrato da tarefa 3 não lê o released"
    assert AVISO_NAO_DESLIGADO in contrato, "o contrato não diz o aviso de quando nada foi desligado"
    assert "#4762" in contrato, "o contrato não cita o PR que consertou a tela"
    assert "Com `released === true`" in contrato, "o contrato não separa o caso released true"
    assert "Com `released`\n  falso, ausente ou em texto" in contrato, (
        "o contrato não separa o caso released falso, ausente ou em texto"
    )
    assert 'a tela nunca diz "Pronto" sem o' in contrato, "o contrato deixa o Pronto sem o released true"
    tela = _texto(TELA)
    assert "released" in tela and AVISO_NAO_DESLIGADO in tela, "o aceite da tela não trava o released falso"
    assert "it.each([" in tela, "o aceite da tela não tabela os casos"
    assert "['false', false]," in tela, "o aceite da tela não cobre released false"
    assert "['ausente', undefined]," in tela, "o aceite da tela não cobre released ausente"
    assert "[\"'true' em texto\", 'true']" in tela, "o aceite da tela não cobre released em texto"
    assert "expect(sonnerMock).toHaveBeenCalledWith(NOT_RELEASED)" in tela, (
        "o aceite da tela não cobra o aviso de quando nada foi desligado"
    )


def test_lacuna_3_a_prova_6_executa_o_teste_do_servidor():
    provas = _cabecalho(_texto(FICHA))["provas"]
    assert len(provas) > 5, "a ficha não tem a prova 6"
    comando = provas[5]["comando"]
    assert RUNNER.search(comando), "a prova 6 não roda o teste por pytest"
    assert TESTE_SERVIDOR in comando, "a prova 6 não executa o teste do não sou eu"
    assert "test_nao_sou_eu_sem_numero_ligado_encerra_a_sessao" in comando, (
        "a prova 6 não executa o caso de released false"
    )
    corpo = _corpo_do_teste()
    assert 'response.json()["released"] is True' in corpo, "o teste não afirma released true"
    assert 'client.get("/api/v1/account/addresses/").status_code == 401' in corpo, (
        "o teste não afirma a sessão encerrada"
    )
    corpo_false = _corpo_do_teste("test_nao_sou_eu_sem_numero_ligado_encerra_a_sessao")
    assert 'response.json()["released"] is False' in corpo_false, "o teste não afirma released false"
    assert 'client.get("/api/v1/account/addresses/").status_code == 401' in corpo_false, (
        "o caso de released false não afirma a sessão encerrada"
    )


def test_a_frente_e_o_aceite_estao_registrados():
    cabecalho = _cabecalho(_texto(NOVA))
    assert cabecalho["id"] == "DEV-2026-1038"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    ficha = _texto(NOVA)
    for numero in (1, 2, 3):
        assert f"Lacuna {numero}:" in ficha
