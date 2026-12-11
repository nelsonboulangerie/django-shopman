"""Aceite do reparo das três lacunas da auditoria #4534 na ficha fechada DEV-2026-266.

A auditoria do PR #4484 mediu três lacunas na ficha que descreveu o sim das caixas de
confirmação da loja (DEV-2026-266):

1. o `confirmDeleteAccount` não invalidava a continuação quando a pessoa tocava "Voltar"
   enquanto o GET de conferência estava pendente: o GET terminava depois do cancelamento e
   ainda abria o passo do código;
2. a prova 1 da ficha só conferia o texto do wrapper, então uma versão do reka-ui que não
   fechasse no toque passaria nas oito provas;
3. a prova 5 só encontrava três linhas isoladas do `UiButton`, então um `autoPending`
   desconectado do clique passaria sem girar nem travar o segundo toque.

O comportamento vivo das lacunas 2 e 3 já foi provado pelos testes da execução da
DEV-2026-266 (PR #4535); a lacuna 1 era um defeito de verdade e ganhou teste próprio e
conserto na página. A ficha fechada não é reescrita (#4991): a decisão mora nesta frente e
neste aceite.

O arquivo falha por `AssertionError` no `main` de antes (a ficha do reparo não existe) e
passa neste PR. Lê `docs/` e `surfaces/`; não toca rede, banco nem browser.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1095.md"
FICHA_AUDITADA = RAIZ / "docs/frentes/DEV-2026-266.md"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1095.json"
SEGURANCA = RAIZ / "surfaces/storefront-nuxt/app/pages/conta/seguranca.vue"
CONTA_SECURITY = RAIZ / "surfaces/storefront-nuxt/tests/pages/accountSecurity.test.ts"
ALERTA_TESTE = RAIZ / "surfaces/storefront-nuxt/tests/components/alertDialogAction.test.ts"
ALERTA_ACTION = RAIZ / "surfaces/storefront-nuxt/app/components/Ui/AlertDialog/Action.vue"
BOTAO = RAIZ / "surfaces/storefront-nuxt/app/components/Ui/Button.vue"
ACEITE = "docs/tests/test_lacunas_4534.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def test_a_ficha_do_reparo_entra_fechada_no_trilho_rapido():
    dado = _cabecalho(_texto(FICHA))
    assert dado["id"] == "DEV-2026-1095"
    assert dado["tipo"] == "reparo"
    assert dado["trilho"] == "rapido"
    assert dado["estado"] == "FECHADA"
    assert dado["aceite"] == [ACEITE]
    assert len(dado["tarefas"]) == 1
    assert dado["tarefas"][0]["papel"] == "execucao"
    for arquivo in dado["aceite"]:
        assert arquivo in dado["tarefas"][0]["pode_tocar"], f"o aceite {arquivo} fora do pode_tocar"
    assert "surfaces/storefront-nuxt/tests/pages/accountSecurity.test.ts" in dado["tarefas"][0]["pode_tocar"]


def test_a_lacuna_1_vira_teste_e_o_voltar_invalida_a_continuacao():
    seguranca = _texto(SEGURANCA)
    teste = _texto(CONTA_SECURITY)

    # O defeito: a conferência roda sem `deleteAccountPending`, então o Voltar pode fechar a
    # caixa antes de o GET terminar. A continuação invalida no fechamento.
    assert "let deleteAccountAttempt = 0" in seguranca
    assert "if (await deletionBlocked()) return false" in seguranca
    assert "if (attempt !== deleteAccountAttempt || !deleteAccountOpen.value) return false" in seguranca
    bloco = seguranca.split("async function confirmDeleteAccount", 1)[1].split("stepUpResumed = false", 1)[0]
    assert "const attempt = deleteAccountAttempt" in bloco
    assert "await deletionBlocked()" in bloco
    assert "if (attempt !== deleteAccountAttempt || !deleteAccountOpen.value) return false" in bloco
    # Reabrir a caixa é outra tentativa: o contador sobe na abertura e no cancelamento.
    assert seguranca.count("deleteAccountAttempt += 1") == 2

    # O teste que descreve o defeito: segura o GET, toca Voltar, solta o GET e cobra que o
    # passo do código não abriu.
    nome = "o Voltar durante a conferência cancela a continuação: a caixa fechada não abre o passo do código (#4534)"
    assert nome in teste
    caso = teste.split(nome, 1)[1].split("it('", 1)[0]
    assert "checkHold = new Promise" in caso
    assert "await buttonBy(body(), 'Voltar')!.trigger('click')" in caso
    assert "release()" in caso
    assert "expect(requestCodeCalls).toBe(0)" in caso
    assert "expect(document.querySelector('[role=\"alertdialog\"]')).toBeNull()" in caso

    # A caixa reaberta é outra tentativa: a conferência antiga não retoma o gesto cancelado.
    reaberta = "a caixa reaberta é outra tentativa: a conferência antiga não retoma o gesto cancelado (#4534)"
    assert reaberta in teste
    caso_reaberta = teste.split(reaberta, 1)[1].split("it('", 1)[0]
    assert "expect(requestCodeCalls).toBe(0)" in caso_reaberta
    assert "expect(caixa?.textContent).toContain('Excluir sua conta?')" in caso_reaberta

    # O GET também é segurável no harness, senão o teste não reproduz a janela.
    assert "let checkHold: Promise<void> | null = null" in teste
    assert "const hold = checkHold" in teste
    assert "checkHold = null" in teste


def test_a_lacuna_2_vira_trava_no_teste_de_comportamento_do_sim():
    teste = _texto(ALERTA_TESTE)
    action = _texto(ALERTA_ACTION)

    # A prova 1 da ficha só lia o import e a tag; o comportamento agora é exercitado: a caixa
    # fica aberta enquanto a promessa corre e só fecha quando ela assenta.
    assert "com promessa: fica aberta, girando e travada, e fecha quando ela assenta" in teste
    assert "expect(open.value).toBe(true)" in teste
    assert "expect(open.value).toBe(false)" in teste
    assert "injectDialogRootContext" in action
    assert "dialog.onOpenChange(false)" in action
    assert "<UiButton" in action


def test_a_lacuna_3_vira_trava_no_segundo_toque_e_no_auto_pending():
    teste = _texto(ALERTA_TESTE)
    botao = _texto(BOTAO)

    # A prova 5 só achava três linhas; agora o teste clica duas vezes e cobra que a segunda
    # não dispara nada, com o `aria-busy` e o `disabled` do autoPending vivos.
    assert "expect(yes().getAttribute('aria-busy')).toBe('true')" in teste
    assert "expect(yes().disabled).toBe(true)" in teste
    assert "yes().click()" in teste
    assert "expect(calls).toBe(1)" in teste
    assert "autoPending.value = true;" in botao
    assert ':aria-busy="busy || undefined"' in botao
    assert "const isDisabled = computed(() => props.disabled || busy.value);" in botao


def test_a_ficha_fechada_nao_e_reescrita():
    dado = _cabecalho(_texto(FICHA_AUDITADA))
    assert dado["estado"] == "FECHADA"
    assert len(dado["provas"]) == 8, "a ficha auditada continua com as 8 provas do cabeçalho"
    assert dado["aceite"] == [
        "surfaces/storefront-nuxt/tests/pages/offerOutcome.test.ts",
        "surfaces/storefront-nuxt/tests/pages/accountSecurity.test.ts",
        "surfaces/storefront-nuxt/tests/pendingActionGuardrails.test.ts",
    ]


def test_a_decisao_e_o_compromisso_ficam_registrados():
    texto = _texto(FICHA)
    assert "## Lacunas da auditoria #4534" in texto
    for numero in ("Lacuna 1", "Lacuna 2", "Lacuna 3"):
        assert numero in texto
    # A lacuna 2/3 já resolvida não abre issue nova: o que resta da prova da ficha é a #4532.
    assert "#4532" in texto
    assert "## Ficou de fora" not in texto or "#4532" in texto

    ledger = json.loads(_texto(LEDGER))
    assert ledger["id"] == "DEV-2026-1095"
    assert ledger["estado"] == "FEITO"
    assert re.search(r"PR #\d+", ledger["prova"]), "o compromisso FEITO precisa citar o PR"
