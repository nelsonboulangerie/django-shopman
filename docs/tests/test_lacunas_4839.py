"""Aceite das duas lacunas da auditoria #4839 na ficha DEV-2026-303.

A auditoria do PR #4837 (issue #4839) mediu duas provas que autorizavam mudança de
comportamento sem executar o 4.13: o localizador do toast e o fallback do picker. O
comportamento já está no `main` desde o #4815; esta frente cria as travas executáveis e
registra a decisão na ficha do reparo. A ficha histórica 303 recebe o mesmo texto num PR
só de docs, porque a T2 não permite ficha histórica junto com código.

Este arquivo falha por `AssertionError` no main de antes (a ficha do reparo não existe e
as travas não estão no aceite) e passa com a ficha e os testes. Lê só `docs/` e os testes;
não toca banco, rede nem browser.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(os.environ.get("LACUNAS_4839_RAIZ") or Path(__file__).resolve().parents[2])
FICHA = RAIZ / "docs/frentes/DEV-2026-1064.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1064.json"
PICKER = RAIZ / "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts"
TOAST = RAIZ / "surfaces/operator-kit/tests/toasterRegion.test.ts"
ACEITE = "docs/tests/test_lacunas_4839.py"
SECAO = "## Decisões da auditoria #4839"
PROVAS = "## Provas corrigidas da auditoria #4839"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(texto: str, titulo: str) -> str:
    inicio = texto.find("\n" + titulo)
    if inicio < 0 and texto.startswith(titulo):
        inicio = 0
    assert inicio >= 0, f"a ficha não tem a seção {titulo!r}"
    inicio += 0 if inicio == 0 else 1
    fim = texto.find("\n## ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def test_lacuna_1_a_prova_do_toast_mede_o_nome_exato_e_a_trava_do_locale():
    provas = _secao(_texto(FICHA), PROVAS)
    assert 'name: "Notificações (F8)"' in provas, "a prova não mede o nome exato que o e2e usa"
    assert "Este dispositivo não tem impressora" in provas, "a prova não mede o texto do toast"
    assert "surfaces/operator-kit/tests/toasterRegion.test.ts" in provas, (
        "a prova não aponta o aceite que executa o locale e o viewport"
    )

    trava = _texto(TOAST)
    assert '@nuxt/ui/locale' in trava, "a trava não importa o locale do Nuxt UI 4.13"
    assert "ToastViewport" in trava, "a trava não lê o viewport do reka-ui"
    assert "ptBr.messages.toaster.viewport" in trava, "a trava não lê o nome do locale pt-BR"
    assert 'toBe("Notificações (F8)")' in trava, "a trava não monta o nome que o e2e procura"
    assert 'import { pt_br as ptBr } from "@nuxt/ui/locale"' in trava, (
        "a trava não usa o mesmo locale que o OperatorAppRoot"
    )
    assert ':locale="ptBr"' in trava, "a trava não confere a ligação do locale no OperatorAppRoot"


def test_lacuna_2_a_prova_do_picker_mede_o_fallback_e_o_teste_que_simula_a_ordem():
    provas = _secao(_texto(FICHA), PROVAS)
    assert "optionFor(value, items.value)" in provas, "a prova não mede a lista viva"
    assert "optionFor(value, lastItems.value)" in provas, "a prova não mede o fallback do conserto"
    assert "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts" in provas, (
        "a prova não aponta o aceite que simula a ordem do vendor"
    )
    assert "recipeCrud.spec.ts" in provas and "toBeFocused" in provas, (
        "a prova não aponta o e2e que seleciona Levain e cobra o foco"
    )

    trava = _texto(PICKER)
    assert "options.value = []" in trava, "o teste não limpa a lista antes de avisar da escolha"
    assert 'expect(menu.props("items")).toHaveLength(0)' in trava, (
        "o teste não mede a lista vazia no momento da escolha"
    )
    assert 'wrapper.emitted("select")' in trava, "o teste não cobra o evento select"
    assert "LEVAIN" in trava, "o teste não usa a opção completa (unidade, ficha e quantidade)"


def test_a_ficha_registra_as_duas_decisoes():
    texto = _texto(FICHA)
    secao = _secao(texto, SECAO)
    assert "Lacuna 1" in secao and "Lacuna 2" in secao, "a seção não separa as duas lacunas"
    assert "Notificações (F8)" in secao, "a seção não registra o nome do toast"
    assert "lastItems.value" in secao, "a seção não registra o fallback do picker"
    assert "na CI" in secao and "navegador" in secao, "a seção não diz que o e2e roda na CI, sem replicar o navegador"


def test_a_trava_do_picker_roda_na_superficie_e_o_aceite_do_toast_falha_no_main():
    cabecalho = _cabecalho(_texto(FICHA))
    assert "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts" in cabecalho["tarefas"][0]["pode_tocar"]
    assert "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts" not in cabecalho["aceite"]
    assert "surfaces/operator-kit/tests/toasterRegion.test.ts" in cabecalho["aceite"]
    for trava in (_texto(PICKER), _texto(TOAST)):
        assert SECAO in trava, "a trava não lê a decisão que a ficha registra"


def test_a_frente_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["id"] == "DEV-2026-1064"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == [
        ACEITE,
        "surfaces/operator-kit/tests/toasterRegion.test.ts",
    ]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (FICHA, COMPROMISSO, RAIZ / ACEITE, PICKER, TOAST):
        assert str(caminho.relative_to(RAIZ)) in tarefa["pode_tocar"], (
            f"{caminho.relative_to(RAIZ)} fora do pode_tocar"
        )
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4839" in compromisso["prova"]
