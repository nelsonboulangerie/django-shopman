"""Aceite do reparo das quatro lacunas da auditoria #4447 na ficha DEV-2026-262.

A auditoria do PR #4440, na árvore d513ed80e079, mediu quatro lacunas na ficha FECHADA
DEV-2026-262, que documentou o reparo da página do produto (#3580, #3590 e #3607). O código e os
aceites desse reparo já estão no `origin/main`; o que falta é medir cada lacuna no lugar certo.

O reparo não reescreve a ficha fechada (#4991): cada lacuna vira uma decisão na ficha
DEV-2026-1087, com o teste-trava que já existe no main. No main de antes este arquivo falha por
`AssertionError` porque a ficha do reparo ainda não existe; no PR, passa.

Não toca Django, banco, rede nem browser: lê as fichas e os testes citados, como os outros testes
de `docs/`.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
HISTORICA = RAIZ / "docs/frentes/DEV-2026-262.md"
FICHA = RAIZ / "docs/frentes/DEV-2026-1087.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1087.json"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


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
    trecho = _decisao(1)
    assert "#3590" in trecho
    assert "282 px" in trecho
    assert "offsetHeight" in trecho
    assert "MIN_CONTENT_SHARE" in trecho
    assert "x11-cartao-dobrado.spec.ts" in trecho
    assert "browser: test:medida" in trecho
    assert "não é a trava" in trecho


def test_lacuna_2_o_falso_positivo_do_3607_tem_aceite_chromium_versionado():
    trecho = _decisao(2)
    assert "#3607" in trecho
    assert "x11-medida-encoberto.spec.ts" in trecho
    assert "caminho temporário" in trecho
    assert "pointer-events: auto" in trecho
    assert "style.cssText" in trecho


def test_lacuna_3_as_tarefas_que_dividem_arquivo_declaram_a_dependencia():
    # A asserção da issue #4447, rodada contra a ficha real: passa no main atual e fica como trava.
    dado = _cabecalho(HISTORICA)
    a, b = dado["tarefas"][0], dado["tarefas"][2]
    overlap = set(a["pode_tocar"]) & set(b["pode_tocar"])
    deps = {x["tarefa"] for x in b.get("depende_de", [])}
    assert "surfaces/storefront-nuxt/scripts/experience-compare.mjs" in overlap
    assert not overlap or a["n"] in deps, f"tarefas independentes sobrepõem {sorted(overlap)}"

    trecho = _decisao(3)
    assert "943d5ae1e" in trecho
    assert "depende_de" in trecho


def test_lacuna_4_o_axe_tem_linha_de_base_na_3580_e_trava_no_codigo():
    trecho = _decisao(4)
    assert "#3580" in trecho
    assert "axe-core 4.14" in trecho
    assert "productGallery.test.ts" in trecho
    assert "knownIssueOf" in trecho
    assert "null" in trecho
    assert "make experience-compare" in trecho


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
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["id"] == "DEV-2026-1087"
    assert compromisso["estado"] == "FEITO"
    assert "DEV-2026-1087" in compromisso["prova"]
    assert "4447" in compromisso["prova"]


def test_a_ficha_do_reparo_nao_usa_travessao():
    assert "—" not in _texto(FICHA)
    assert "–" not in _texto(FICHA)
