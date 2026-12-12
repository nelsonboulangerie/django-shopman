"""Aceite da lacuna #4990 na ficha DEV-2026-1063 (DEV-2026-1120).

A auditoria do PR #4981 (issue #4990) apontou que a ficha dava dois resultados ao
`import { refresh } from "~/composables/x"`: o "Pronto é" mandava a função importada
para fora e o "O que a base já resolve" dizia que imports locais nomeados entram.

O teste literal da issue passa no main porque a ficha cita "pacote externo", não
"outro arquivo". A lacuna viva é a sobreposição: a importação nomeada de um módulo
local entra e a função que devolve Promise sem `async`/`await` fica fora. Para uma
função local importada que devolve Promise sem `async`, as duas regras se aplicam e
o executor não sabe se ela é detectada ou vai para a revisão humana.

Este aceite prende o domínio fechado: a importação nomeada local entra só quando a
função é declarada `async`; a que devolve Promise sem `async`/`await` fica fora
mesmo importada de módulo local. Lê só `docs/`; não toca Django, banco, rede nem
browser. O teste 1 é o literal da issue e vira trava; os testes 2 e 3 reprovam o
texto do main de antes por `AssertionError`.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA_DO_REPARO = RAIZ / "docs/frentes/DEV-2026-1063.md"
FICHA_HISTORICA = RAIZ / "docs/frentes/DEV-2026-303.md"
FICHA_DA_FRENTE = RAIZ / "docs/frentes/DEV-2026-1120.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1120.json"
ACEITE_4833 = RAIZ / "docs/tests/test_lacunas_4833.py"


def _caminho_da_prova(nome: str, padrao: Path) -> Path:
    """O texto da ficha que a prova lê; o `provar` aponta para o retrato do main de antes."""
    valor = os.environ.get(nome)
    return Path(valor).resolve() if valor else padrao


TEXTO_DO_REPARO = _caminho_da_prova("LACUNAS_4990_FICHA_1063", FICHA_DO_REPARO)
TEXTO_HISTORICO = _caminho_da_prova("LACUNAS_4990_FICHA_303", FICHA_HISTORICA)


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


def _secao(texto: str, titulo: str) -> str:
    inicio = texto.find(titulo)
    assert inicio >= 0, f"a ficha não tem a seção {titulo!r}"
    fim = texto.find("\n## ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def test_lacuna_1_o_teste_literal_da_issue_vira_trava():
    texto = " ".join(TEXTO_DO_REPARO.read_text(encoding="utf-8").split())
    assert not (
        "função importada de outro arquivo" in texto
        and "imports locais nomeados" in texto
    ), "contrato dá dois resultados à importação local nomeada"


def test_lacuna_2_o_reparo_fecha_o_import_local_que_devolve_promise():
    pronto = " ".join(_secao(_texto(TEXTO_DO_REPARO), "## Pronto é").split())
    assert any(
        frase in pronto
        for frase in (
            "importação nomeada de um módulo local entra só quando a função é declarada `async`",
            "importação nomeada de um módulo local só entra quando a função é declarada `async`",
        )
    ), "o Pronto é não diz quando a importação nomeada local entra"
    assert "mesmo importada de módulo local" in pronto, (
        "o Pronto é não diz que a Promise sem async fica fora mesmo vindo de módulo local"
    )
    assert "função importada de pacote externo" in pronto, (
        "o Pronto é perdeu o limite da função importada de pacote externo"
    )


def test_lacuna_3_a_ficha_historica_concorda_com_o_reparo():
    texto = _prosa(TEXTO_HISTORICO)
    assert any(
        frase in texto
        for frase in (
            "importação nomeada de um módulo local entra quando a função é declarada `async`",
            "importação nomeada de um módulo local só entra quando a função é declarada `async`",
        )
    ), "a ficha histórica não diz quando a importação nomeada local entra"
    assert "mesmo importada de módulo local" in texto, (
        "a ficha histórica não diz que a Promise sem async fica fora mesmo vindo de módulo local"
    )
    assert not (
        "reexportação também ficam fora; a varredura cobre a importação nomeada." in texto
        and "mesmo importada de módulo local" in texto
    ), "a ficha histórica ainda dá dois resultados ao import local sem async"


def test_lacuna_4_o_aceite_da_auditoria_4833_continua_ligado():
    cabecalho = _cabecalho(_texto(FICHA_DO_REPARO))
    assert "docs/tests/test_lacunas_4833.py" in cabecalho["aceite"], (
        "a ficha 1063 perdeu o aceite que prende a auditoria #4833"
    )
    assert ACEITE_4833.is_file(), "falta docs/tests/test_lacunas_4833.py"


def test_lacuna_5_a_frente_entra_fechada_e_o_compromisso_feito():
    cabecalho = _cabecalho(_texto(FICHA_DA_FRENTE))
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["estado"] == "FECHADA"
    compromisso = json.loads(_texto(COMPROMISSO))
    assert compromisso["estado"] == "FEITO"
    assert "#4990" in compromisso["prova"], "o compromisso não cita a issue que fecha"
