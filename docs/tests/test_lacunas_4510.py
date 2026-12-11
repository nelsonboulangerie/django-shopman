"""Aceite do reparo das lacunas da auditoria #4510 na ficha DEV-2026-268.

A auditoria do PR #4505 mediu duas lacunas no aceite da Preparação: o caso do
desdobrar que muda sem a leitura acompanhar e o atalho do vazio conferido só no
dia de hoje. O código do main já faz o certo nos dois; o que faltava era a trava.

No main de antes este aceite falha por ``AssertionError``: a ficha desta frente e
o caso novo do vitest não existem lá. No PR, ele lê a ficha real e os arquivos de
aceite e confere que cada lacuna virou teste exercitado. Não toca em banco, rede
nem browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1092.md"
ACEITE = "docs/tests/test_lacunas_4510.py"
LEDGER = RAIZ / "docs/coordination/commitments/DEV-2026-1092.json"
MISE = RAIZ / "surfaces/production-nuxt/app/composables/useMiseEnPlace.ts"
MISE_TEST = RAIZ / "surfaces/production-nuxt/tests/composables/useMiseEnPlace.test.ts"
PAGE = RAIZ / "surfaces/production-nuxt/app/pages/mise-en-place.vue"
PAGE_TEST = RAIZ / "surfaces/production-nuxt/tests/components/MiseEnPlacePage.test.ts"


def _texto(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _bloco(texto: str, titulo: str) -> str:
    """O corpo do `it("<titulo>")`, até o próximo `it(` da suíte."""
    inicio = texto.index(f'it("{titulo}"')
    fim = texto.find("\n  it(", inicio + 1)
    return texto[inicio:fim if fim != -1 else len(texto)]


def _frente_registrada() -> None:
    assert FICHA.is_file(), "a ficha DEV-2026-1092 registra o reparo das lacunas da #4510"
    cabecalho = _cabecalho(FICHA)
    assert cabecalho["id"] == "DEV-2026-1092"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    assert LEDGER.is_file(), "o compromisso DEV-2026-1092 entra no mesmo PR"
    assert json.loads(_texto(LEDGER))["estado"] == "FEITO"
    ficha = _texto(FICHA)
    assert "Lacuna 1" in ficha
    assert "Lacuna 2" in ficha


def test_lacuna_1_o_desdobrar_atrasado_nao_e_exibido_nem_vira_guarda():
    _frente_registrada()
    assert "outro desdobrar" in _texto(FICHA)
    codigo = _texto(MISE)
    assert "current.selected_date === selectedDate.value" in codigo
    assert "!!current.expanded === expand.value" in codigo
    caso = _bloco(
        _texto(MISE_TEST),
        "a resposta atrasada de outro desdobrar, da mesma data, não é exibida nem entra na guarda",
    )
    assert "expand.value = true;" in caso
    assert 'fetched().value = payload("2026-07-06", false);' in caso
    assert caso.count("expect(lines.value).toEqual([]);") == 2
    assert "fetched().value = null;" in caso
    assert (
        "expect(lines.value).toEqual([]);\n"
        "    fetched().value = null;\n"
        "    await nextTick();\n"
        "    expect(lines.value).toEqual([]);"
    ) in caso


def test_lacuna_2_o_vazio_leva_a_data_da_tela_fora_de_hoje():
    _frente_registrada()
    assert "fora de hoje" in _texto(FICHA)
    pagina = _texto(PAGE)
    assert pagina.count("query: { date: selectedDate }") == 2
    assert "query: { date: todayISO }" not in pagina
    assert "from: '2026-09-09'" in _texto(PAGE_TEST)
    caso = _bloco(
        _texto(PAGE_TEST),
        "os dois vazios levam ao Planejamento com a data escolhida fora de hoje",
    )
    assert 'await wrapper.get("[data-period-picker]").trigger("click");' in caso
    assert 'expect(shownDate.value).toBe("2026-09-09");' in caso
    assert 'const expected = JSON.stringify({ path: "/plan", query: { date: "2026-09-09" } });' in caso
    assert caso.count('expect(wrapper.get("a[data-to]").attributes("data-to")).toBe(expected);') == 2
    assert 'expect(wrapper.text()).toContain("Nenhum preparo para pesar nesta data.");' in caso
    assert 'expect(wrapper.text()).toContain("Nada para separar nesta data.");' in caso
    assert (
        "await openInsumos(wrapper);\n"
        '    expect(wrapper.text()).toContain("Nada para separar nesta data.");\n'
        '    expect(wrapper.get("a[data-to]").attributes("data-to")).toBe(expected);'
    ) in caso
