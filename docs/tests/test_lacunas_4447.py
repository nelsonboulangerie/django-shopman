"""Aceite do reparo das quatro lacunas da auditoria #4447 na ficha DEV-2026-262.

A auditoria do PR #4440, na árvore d513ed80e079, mediu quatro lacunas na ficha FECHADA
DEV-2026-262, que documentou o reparo da página do produto (#3580, #3590 e #3607). O código e os
aceites desse reparo já estão no `origin/main`; o que falta é medir cada lacuna no lugar certo.

O reparo não reescreve a ficha fechada (#4991): cada lacuna vira uma decisão na ficha
DEV-2026-1087 e um caso que lê o arquivo real que a trava, sem só repetir a redação da ficha. As
medições de origem ficam em `docs/tests/fixtures/lacunas_4447_issue_*.json`, copiadas das issues
#3580 e #3590. No main de antes este arquivo falha por `AssertionError` porque a ficha do reparo
ainda não existe; no PR, passa.

Não toca Django, banco, rede nem browser: lê as fichas, os testes e as fixtures citadas, como os
outros testes de `docs/`.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HISTORICA = RAIZ / "docs/frentes/DEV-2026-262.md"
FICHA = RAIZ / "docs/frentes/DEV-2026-1087.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1087.json"
ACTION_DOCK = RAIZ / "surfaces/storefront-nuxt/app/presentation/actionDock.ts"
USE_ACTION_DOCK = RAIZ / "surfaces/storefront-nuxt/app/composables/useActionDockFit.ts"
PRODUTO = RAIZ / "surfaces/storefront-nuxt/app/pages/produto/[sku].vue"
SPEC_CARTAO = RAIZ / "surfaces/storefront-nuxt/tests/medida/x11-cartao-dobrado.spec.ts"
SPEC_ENCOBERTO = RAIZ / "surfaces/storefront-nuxt/tests/medida/x11-medida-encoberto.spec.ts"
AUDITORIA = RAIZ / "surfaces/storefront-nuxt/tests/journeys/support/typographyAudit.mjs"
COMPARE = RAIZ / "surfaces/storefront-nuxt/scripts/experience-compare.mjs"
GALERIA = RAIZ / "surfaces/storefront-nuxt/tests/pages/productGallery.test.ts"
CONTRATOS = RAIZ / "surfaces/contracts.json"
PACOTE = RAIZ / "surfaces/storefront-nuxt/package.json"
ISSUE_3590 = RAIZ / "docs/tests/fixtures/lacunas_4447_issue_3590.json"
ISSUE_3580 = RAIZ / "docs/tests/fixtures/lacunas_4447_issue_3580.json"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _json(caminho: Path) -> dict:
    return json.loads(_texto(caminho))


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _decisao(numero: int) -> str:
    """O trecho da decisão da lacuna ``numero``, até a próxima lacuna."""
    texto = _texto(FICHA)
    marcador = f"- Lacuna {numero} ("
    inicio = texto.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero}"
    fim = texto.find("\n- Lacuna ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def test_lacuna_1_a_conta_de_282_px_vem_da_3590_e_a_regra_mede_ao_vivo():
    ficha = _decisao(1)
    assert "#3590" in ficha
    assert "282 px" in ficha
    assert "offsetHeight" in ficha
    assert "x11-cartao-dobrado.spec.ts" in ficha
    assert "não é a trava" in ficha

    # A regra viva, não a redação da ficha.
    composable = _texto(USE_ACTION_DOCK)
    assert "const dockHeight = dock.offsetHeight" in composable
    regra = _texto(ACTION_DOCK)
    assert "export const MIN_CONTENT_SHARE = 0.45" in regra
    assert "export function actionDockFits" in regra

    issue = _json(ISSUE_3590)
    assert issue["number"] == 3590
    assert "cartão de 282 px" in issue["body"]
    assert "442 px do pé da tela" in issue["body"]

    spec = _texto(SPEC_CARTAO)
    assert "expect(dobrado.altura, 'a medida segue lendo a altura').toBeGreaterThan(0)" in spec
    assert "expect(dobrado.reserva).toBe('96px')" in spec
    contratos = _json(CONTRATOS)
    assert contratos["surfaces"]["storefront"]["capabilities"]["browser"] == "test:medida"
    pacote = _json(PACOTE)
    assert pacote["scripts"]["test:medida"] == "playwright test --config=playwright.medida.config.ts"


def test_lacuna_2_o_falso_positivo_do_3607_tem_aceite_chromium_versionado():
    ficha = _decisao(2)
    assert "#3607" in ficha
    assert "x11-medida-encoberto.spec.ts" in ficha
    assert "caminho temporário" in ficha

    spec = _texto(SPEC_ENCOBERTO)
    for rotulo in ("Foto anterior", "Próxima foto", "Coberto ligado", "Coberto desligado"):
        assert rotulo in spec, f"o aceite não monta {rotulo!r}"
    assert "toEqual(before)" in spec

    medida = _texto(AUDITORIA)
    assert "el.style.setProperty('pointer-events', 'auto', 'important')" in medida
    assert "if (inlineValue) el.style.setProperty('pointer-events', inlineValue, inlinePriority)" in medida
    assert "else el.style.removeProperty('pointer-events')" in medida


def test_lacuna_3_as_tarefas_que_dividem_arquivo_declaram_a_dependencia():
    # A asserção da issue #4447, rodada contra a ficha real: passa no main atual e fica como trava.
    dado = _cabecalho(HISTORICA)
    a, b = dado["tarefas"][0], dado["tarefas"][2]
    overlap = set(a["pode_tocar"]) & set(b["pode_tocar"])
    deps = {x["tarefa"] for x in b.get("depende_de", [])}
    assert "surfaces/storefront-nuxt/scripts/experience-compare.mjs" in overlap
    assert not overlap or a["n"] in deps, f"tarefas independentes sobrepõem {sorted(overlap)}"

    ficha = _decisao(3)
    assert "943d5ae1e" in ficha
    assert "depende_de" in ficha


def test_lacuna_4_o_axe_tem_linha_de_base_na_3580_e_trava_no_codigo():
    ficha = _decisao(4)
    assert "#3580" in ficha
    assert "axe-core 4.14" in ficha
    assert "make experience-compare" in ficha
    assert "#5014" in ficha

    issue = _json(ISSUE_3580)
    assert issue["number"] == 3580
    for fragmento in ("axe-core 4.14", "scrollable-region-focusable", "target-size",
                      "02-produto", "04-produto-alergenos"):
        assert fragmento in issue["body"], f"a linha de base não cita {fragmento!r}"

    compare = _texto(COMPARE)
    assert "issue: 3580" not in compare
    assert "issue: 3607" not in compare
    galeria = _texto(GALERIA)
    assert "expect(knownIssueOf('axe', '02-produto', { rule: 'scrollable-region-focusable' })).toBeNull()" in galeria
    assert "expect(knownIssueOf('axe', '02-produto', { rule: 'target-size' })).toBeNull()" in galeria
    pagina = _texto(PRODUTO)
    assert "data-pdp-gallery" in pagina
    assert 'tabindex="0"' in pagina
    assert 'role="group"' in pagina
    assert "size-6 min-w-0 rounded-full p-0" in pagina
    assert "data-pdp-gallery-dot" in pagina


def test_a_ficha_fechada_nao_e_reescrita_para_registrar_decisao():
    historica = _texto(HISTORICA)
    assert '"estado": "FECHADA"' in historica
    assert "Decisões da auditoria #4447" not in historica


def test_a_ficha_do_reparo_e_de_trilho_rapido_e_esta_fechada():
    dado = _cabecalho(FICHA)
    assert dado["tipo"] == "reparo"
    assert dado["estado"] == "FECHADA"
    assert dado["trilho"] == "rapido"
    assert dado["aceite"] == ["docs/tests/test_lacunas_4447.py"]
    tarefas = dado["tarefas"]
    assert len(tarefas) == 1 and tarefas[0]["papel"] == "execucao"
    assert set(dado["aceite"]) <= set(tarefas[0]["pode_tocar"])
    compromisso = _json(COMPROMISSO)
    assert compromisso["id"] == "DEV-2026-1087"
    assert compromisso["estado"] == "FEITO"
    assert "DEV-2026-1087" in compromisso["prova"]
    assert "4447" in compromisso["prova"]


def test_a_ficha_do_reparo_nao_usa_travessao():
    assert "\u2014" not in _texto(FICHA)
    assert "\u2013" not in _texto(FICHA)
