"""Aceite do reparo das lacunas da auditoria #4799 na ficha DEV-2026-303.

A auditoria do PR #4793 mediu quatro lacunas na ficha que documenta a frente do operator-kit
(#3629, #3708):

1. A T1 mandava importar `menuSelectsWithoutPending` de `./support/menuPending`, um arquivo que
   não estava no `pode_tocar` de tarefa nenhuma, e a ficha se contradizia sobre onde a varredura
   morava.
2. O "Pronto é" e a Constituição deixavam passar um item com `loading` sozinho, sem `disabled` e
   sem `preventDefault`, enquanto a T2 exigia os três sinais.
3. O mecanismo da dívida aparecia como `KNOWN_MENU_INERT`, como `menuPendingBaseline.json`
   comparado por igualdade e como o mesmo JSON guardando fixtures, sem uma regra única.
4. A varredura só reconhecia `async function` declarada no mesmo arquivo. O caso que motivou a
   frente, `history.vue`, tira o `refresh` de `useCampaignHistory()` e não tem a palavra `async`;
   o KDS e `seating.vue` caem no mesmo buraco.

No main de antes este aceite falha por ``AssertionError``: o módulo `tests/support/menuPending.ts`
não existe, a ficha ainda não registra a correção e o baseline não tem os três casos. No PR, ele lê
a ficha real, o módulo, o guardrail e o baseline; o aceite de comportamento roda no vitest
(`vitest run tests/guardrails.pendingAction.menuSelect.composable.test.ts`) e a CI o prova. Nada
toca banco, rede ou browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1052.md"
HISTORICA = RAIZ / "docs/frentes/DEV-2026-303.md"
MODULO = RAIZ / "surfaces/operator-kit/tests/support/menuPending.ts"
GUARDRAIL = RAIZ / "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.test.ts"
BASELINE = RAIZ / "surfaces/operator-kit/tests/support/menuPendingBaseline.json"
ACEITE = "docs/tests/test_lacunas_4799.py"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _prosa(caminho: Path) -> str:
    return " ".join(_texto(caminho).split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _frente() -> dict:
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["id"] == "DEV-2026-1052"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert ACEITE in cabecalho["aceite"]
    assert "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.composable.test.ts" in cabecalho["aceite"]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-1052.md",
        "docs/tests/test_lacunas_4799.py",
        "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.composable.test.ts",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    return cabecalho


def test_lacuna_1_a_varredura_mora_num_lugar_so_e_esta_no_escopo():
    _frente()
    prosa = _prosa(HISTORICA)
    assert "./support/menuPending`" not in prosa, "a T1 ainda manda importar um módulo que não pode criar"
    assert "Lacuna 1" in _prosa(FICHA), "a ficha nova não registra a lacuna 1"
    assert "tests/support/menuPending.ts" in _prosa(FICHA), "a ficha nova não diz onde a varredura mora"
    assert "surfaces/operator-kit/tests/support/menuPending.ts" in _frente()["tarefas"][0]["pode_tocar"]


def test_lacuna_2_os_tres_sinais_sao_um_resultado_so():
    _frente()
    prosa = _prosa(HISTORICA)
    assert "sem `loading` no MESMO" not in prosa, "o 'Pronto é' ainda aceita loading sozinho"
    assert "sem os três sinais no MESMO objeto" in prosa, "a ficha não exige os três sinais no mesmo objeto"
    for sinal in ("`loading`", "`disabled`", "`event.preventDefault()`"):
        assert sinal in prosa, f"a ficha não nomeia {sinal}"


def test_lacuna_3_o_mecanismo_da_divida_e_um_so():
    _frente()
    prosa = _prosa(HISTORICA)
    assert "KNOWN_MENU_INERT" not in prosa, "o mecanismo antigo ainda aparece"
    assert "`tests/support/menuPendingBaseline.json`: o mapa medido" in prosa, (
        "a ficha não descreve o baseline como o mapa medido"
    )
    assert "Só encolhe" in prosa, "a ficha histórica não registra a regra de só encolher"
    assert "36 arquivos e 51 handlers" in _prosa(FICHA), "a ficha nova não registra a remediação"
    guardrail = _texto(GUARDRAIL)
    assert 'from "./support/menuPending"' in guardrail, "o guardrail não chama a varredura do módulo"
    assert "menuPendingBaseline.json" in guardrail, "o guardrail não compara com o baseline"


def test_lacuna_4_a_varredura_enxerga_composable_e_import_local():
    _frente()
    assert MODULO.is_file(), "falta surfaces/operator-kit/tests/support/menuPending.ts"
    vitest = RAIZ / "surfaces/operator-kit/tests/guardrails.pendingAction.menuSelect.composable.test.ts"
    assert vitest.is_file(), "falta o aceite de comportamento no vitest"
    assert 'from "./guardrails.pendingAction.menuSelect.test"' in _texto(vitest), (
        "o aceite de comportamento não importa a varredura do guardrail"
    )
    modulo = _texto(MODULO)
    assert "export function contextFor" in modulo, "a varredura não resolve o contexto do consumidor"
    assert "useFetch" in modulo and "useAsyncData" in modulo, "a varredura não conhece o refresh do useFetch"
    assert "importedAsyncNames" in modulo, "a varredura não resolve imports locais"

    guardrail = _texto(GUARDRAIL)
    assert "contextFor" in guardrail, "o guardrail não usa o resolvedor de composables"
    assert "resolve o caso que motivou a frente" in guardrail, "o guardrail não nomeia o caso de history.vue"

    baseline = json.loads(_texto(BASELINE))
    assert baseline["marketing-nuxt/app/pages/history.vue"] == ["refresh"], (
        "history.vue não entrou no baseline"
    )
    assert "refresh" in baseline["kds-nuxt/app/pages/[ref].vue"], "o refresh do KDS não entrou no baseline"
    assert "save" in baseline["pos-nuxt/app/pages/settings/seating.vue"], (
        "o seating.save() não entrou no baseline"
    )
    assert "async" not in _texto(RAIZ / "surfaces/marketing-nuxt/app/pages/history.vue"), (
        "history.vue passou a ter async; o caso deixou de exercitar o composable"
    )

    prosa = _prosa(FICHA)
    assert "#4799" in prosa and "36 arquivos e 51 handlers" in prosa, (
        "a ficha nova não registra a correção da auditoria e a remediação"
    )
    assert "pacote externo" in prosa and "referência" in prosa, "a ficha não declara o limite que sobra"
    assert "Promise sem" in prosa and "$fetch" in prosa, "a ficha não decide o retorno de Promise sem async"
    assert "PR só de docs" in prosa, "a ficha não registra o PR de docs da ficha histórica"
    assert "contextFor(imported" in guardrail, "o guardrail não exercita o import local pelo contextFor"


def test_a_frente_e_o_aceite_estao_registrados():
    _frente()
    compromisso = json.loads(_texto(RAIZ / "docs/coordination/commitments/DEV-2026-1052.json"))
    assert compromisso["estado"] == "FEITO"
    assert "#4799" in compromisso["prova"]
