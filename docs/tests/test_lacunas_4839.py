"""Aceite das duas lacunas da auditoria #4839 na ficha DEV-2026-303.

A auditoria do PR #4837 (issue #4839) mediu duas provas que autorizavam mudança de
comportamento sem executar o 4.13: o localizador do toast e o fallback do picker. Este
arquivo falha por `AssertionError` no main de antes (as provas ainda procuram o localizador
antigo e `items.value.find`, e as travas executáveis não existem) e passa com a ficha
corrigida. Lê só `docs/` e os testes; não toca banco, rede nem browser.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(os.environ.get("LACUNAS_4839_RAIZ") or Path(__file__).resolve().parents[2])
FICHA = RAIZ / "docs/frentes/DEV-2026-303.md"
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1064.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1064.json"
PICKER = RAIZ / "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts"
TOAST = RAIZ / "surfaces/operator-kit/tests/toasterRegion.test.ts"
ACEITE = "docs/tests/test_lacunas_4839.py"
SECAO = "## Decisões da auditoria #4839"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova(texto: str, prefixo: str) -> dict:
    provas = _cabecalho(texto)["provas"]
    prova = next((p for p in provas if p["afirma"].startswith(prefixo)), None)
    assert prova is not None, f"a ficha não tem a prova que começa por {prefixo!r}"
    return prova


def test_lacuna_1_a_prova_do_toast_mede_o_nome_exato_e_a_trava_do_locale():
    prova = _prova(_texto(FICHA), "o e2e do Gestor")
    comando = prova["comando"]
    assert 'name: "Notificações (F8)"' in comando, "a prova não mede o nome exato que o e2e usa"
    assert "Este dispositivo não tem impressora" in comando, "a prova não mede o texto do toast"
    assert "toasterRegion.test.ts" in comando, (
        "a prova não aponta o aceite que executa o locale e o viewport"
    )

    trava = _texto(TOAST)
    assert '@nuxt/ui/locale' in trava, "a trava não importa o locale do Nuxt UI 4.13"
    assert "ToastViewport" in trava, "a trava não lê o viewport do reka-ui"
    assert "ptBr.messages.toaster.viewport" in trava, "a trava não lê o nome do locale pt-BR"
    assert 'toBe("Notificações (F8)")' in trava, "a trava não monta o nome que o e2e procura"


def test_lacuna_2_a_prova_do_picker_mede_o_fallback_e_o_teste_que_simula_a_ordem():
    prova = _prova(_texto(FICHA), "o picker da Produção")
    comando = prova["comando"]
    assert "optionFor(value, items.value)" in comando, "a prova não mede a lista viva"
    assert "optionFor(value, lastItems.value)" in comando, "a prova não mede o fallback do conserto"
    assert "IngredientPicker.test.ts" in comando, (
        "a prova não aponta o aceite que simula a ordem do vendor"
    )
    assert "recipeCrud.spec.ts" in comando and "toBeFocused" in comando, (
        "a prova não aponta o e2e que seleciona Levain e cobra o foco"
    )

    trava = _texto(PICKER)
    assert "options.value = []" in trava, "o teste não limpa a lista antes de avisar da escolha"
    assert 'expect(menu.props("items")).toHaveLength(0)' in trava, (
        "o teste não mede a lista vazia no momento da escolha"
    )
    assert 'wrapper.emitted("select")' in trava, "o teste não cobra o evento select"
    assert "LEVAIN" in trava, "o teste não usa a opção completa (unidade, ficha e quantidade)"


def test_a_ficha_registra_as_duas_decisoes_e_o_resultado_do_e2e():
    texto = _texto(FICHA)
    assert SECAO in texto, "a ficha não registra a decisão da auditoria #4839"
    inicio = texto.find(SECAO)
    fim = texto.find("\n## ", inicio + 1)
    secao = " ".join(texto[inicio:fim if fim >= 0 else len(texto)].split())
    assert "Lacuna 1" in secao and "Lacuna 2" in secao, "a seção não separa as duas lacunas"
    assert "Notificações (F8)" in secao, "a seção não registra o nome do toast"
    assert "lastItems.value" in secao, "a seção não registra o fallback do picker"
    assert "roda na CI" in secao, "a seção não diz que o e2e roda na CI, sem replicar o navegador"
    assert "não afirma mais a ordem do vendor como fato provado por grep" in secao, (
        "a seção não corrige a autorização baseada em grep"
    )


def test_os_aceites_executaveis_estao_na_ficha_e_leem_a_decisao():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts" in cabecalho["aceite"]
    assert "surfaces/operator-kit/tests/toasterRegion.test.ts" in cabecalho["aceite"]
    picker = _texto(PICKER)
    toast = _texto(TOAST)
    for trava in (picker, toast):
        assert "## Decisões da auditoria #4839" in trava, (
            "o aceite executável não falha no main de antes pela ficha sem a decisão"
        )


def test_a_frente_e_o_compromisso_estao_fechados():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert cabecalho["id"] == "DEV-2026-1064"
    assert cabecalho["tipo"] == "reparo"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["aceite"] == [
        ACEITE,
        "surfaces/production-nuxt/tests/components/IngredientPicker.test.ts",
        "surfaces/operator-kit/tests/toasterRegion.test.ts",
    ]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        FICHA_DO_REPARO,
        FICHA,
        COMPROMISSO,
        RAIZ / ACEITE,
        PICKER,
        TOAST,
    ):
        assert str(caminho.relative_to(RAIZ)) in tarefa["pode_tocar"], (
            f"{caminho.relative_to(RAIZ)} fora do pode_tocar"
        )
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4839" in compromisso["prova"]
