"""K2: o apagador de comentário e string que os dois gates de TS/Vue usam (#3918, DEV-2026-1232).

O gate da meia-correção (`scripts/check_silent_swallow.py`) e a régua do `catch` que só devolve um
padrão (`scripts/check_surface_default_return.py`) leem TS/Vue com regex, depois de apagar comentário,
string e regex literal. O apagador é um só, e cada caso abaixo vale para os dois: o sítio mudo de cada
um entra no mesmo lugar do mesmo código.

O buraco que estes testes fecham: o apagador antigo do gate apagava o código dentro de `${...}` e lia
`/*` dentro de um regex literal (`/[/*]/`) como abertura de comentário. Nos dois casos o gate deixava
passar o sítio mudo.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

_SCRIPTS = Path(__file__).resolve().parents[3] / "scripts"


def _carrega(nome: str):
    spec = importlib.util.spec_from_file_location(nome, _SCRIPTS / f"{nome}.py")
    modulo = importlib.util.module_from_spec(spec)
    # Antes do exec: `@dataclass` resolve anotações por `sys.modules[cls.__module__]`.
    sys.modules[nome] = modulo
    spec.loader.exec_module(modulo)
    return modulo


# Nesta ordem: a régua do padrão importa o apagador do gate que acabou de entrar em `sys.modules`.
gate = _carrega("check_silent_swallow")
regra_do_padrao = _carrega("check_surface_default_return")


def _no_gate(fonte: str, *, vue: bool = False) -> list[int]:
    caminho = "surfaces/pos-nuxt/app/Exemplo.vue" if vue else "surfaces/pos-nuxt/app/exemplo.ts"
    return [sinal.line for sinal in gate.scan_surface(caminho, fonte).mute]


def _na_regra_do_padrao(fonte: str, *, vue: bool = False) -> list[int]:
    return [linha for linha, _ in regra_do_padrao.scan_source(fonte, vue=vue)]


#: Cada leitor com o sítio que ele conta: `BLOCO` é um `catch` com bloco, `SETA` um `.catch(() => ...)`.
LEITORES = {
    "gate": (_no_gate, {"BLOCO": "catch {}", "SETA": ".catch(() => null)"}),
    "padrao": (_na_regra_do_padrao, {"BLOCO": "catch { return null }", "SETA": ".catch(() => false)"}),
}


def _fonte(molde: str, sitios: dict[str, str]) -> str:
    for nome, sitio in sitios.items():
        molde = molde.replace(nome, sitio)
    return molde


@pytest.mark.parametrize("leitor", sorted(LEITORES))
@pytest.mark.parametrize(
    ("molde", "linhas"),
    [
        ("try { await load() } BLOCO", [1]),
        # a expressão dentro de `${...}` é código
        ("const v = `${await load()SETA}`", [1]),
        ("const v = `a ${x} b`\ntry { await load() } BLOCO", [2]),
        ("const v = `a ${`b ${c}`} d`\ntry { await load() } BLOCO", [2]),
        ("const v = `${ { a: 1 }.a }`; try { await load() } BLOCO", [1]),
        # string e comentário não são código
        ("const s = 'BLOCO'", []),
        ('const s = "x SETA"', []),
        ("const s = `BLOCO`", []),
        ("// try { a() } BLOCO", []),
        ("/* try { a() } BLOCO */", []),
        # regex literal é texto: não abre comentário nem string, nem conta como catch
        ("const re = /[/*]/; try { await load() } BLOCO", [1]),
        ("const matcher = () => /[/*]/; try { await load() } BLOCO", [1]),
        ("const matcher = () => /* barras */ /[/*]/; try { await load() } BLOCO", [1]),
        ("const re = /[/*]/\nconst x = 1\ntry { await load() } BLOCO", [3]),
        ('const re = /"/; try { a() } BLOCO', [1]),
        ("const pattern = /BLOCO/", []),
        ("const x = a / b; try { a() } BLOCO", [1]),
        ("const y = (a + 1) / b / c; try { a() } BLOCO", [1]),
        # o `)` de `if (...)`, `while (...)` e `for (...)` abre comando: o `/` seguinte é regex
        ("if (ok) /[/*]/.test(x); try { a() } BLOCO", [1]),
        ("while (f(x)) /[/*]/.exec(s); try { a() } BLOCO", [1]),
        ("for (;;) /[/*]/.test(x)\ntry { a() } BLOCO", [2]),
        # `.if(...)` é método, não comando: o `/` seguinte é divisão
        ("const v = obj.if(x) / load()SETA / d", [1]),
        ("const v = obj?.while(x) / load()SETA / d", [1]),
        ("const v = this.#if(x) / load()SETA / d", [1]),
        # aspa solta num texto não apaga o código das linhas seguintes
        ("<p>Copo d'água</p>\n<script>\ntry { a() } BLOCO\n</script>", [3]),
        # a linha do achado é a linha real
        ("// um\n/* dois\n   três */\ntry { a() } BLOCO", [4]),
    ],
)
def test_o_apagador_le_o_mesmo_codigo_nos_dois_gates(leitor, molde, linhas):
    ler, sitios = LEITORES[leitor]
    assert ler(_fonte(molde, sitios)) == linhas


@pytest.mark.parametrize("leitor", sorted(LEITORES))
def test_no_vue_so_o_script_e_codigo(leitor):
    """No `.vue`, texto e atributo do `<template>` não são JavaScript; o `<script>` é."""
    ler, sitios = LEITORES[leitor]
    fonte = _fonte(
        '<template>\n<div title="texto\nBLOCO\n">Copo d\'água</div>\n</template>\n'
        '<script setup lang="ts">\ntry { a() } BLOCO\n</script>\n',
        sitios,
    )
    assert ler(fonte, vue=True) == [7]
    generico = '<script setup lang="ts" generic="T extends Record<string, any>">try { a() } BLOCO</script>'
    assert ler(_fonte(generico, sitios), vue=True) == [1]
    comentado = "<template><!-- <script>try { a() } BLOCO</script> --></template>"
    assert ler(_fonte(comentado, sitios), vue=True) == []


def test_os_dois_gates_usam_o_mesmo_apagador():
    """Fonte única: a régua do padrão importa o apagador do gate, sem cópia."""
    apagador = getattr(gate, "surface_code", None)
    assert apagador is not None, "o gate não expõe o apagador"
    assert getattr(regra_do_padrao, "surface_code", None) is apagador
    proprios = {
        nome
        for nome, valor in vars(regra_do_padrao).items()
        if callable(valor) and getattr(valor, "__module__", None) == regra_do_padrao.__name__
    }
    assert not proprios & {"blank_out", "only_script_blocks", "_abre_regex"}, "cópia do apagador na régua do padrão"
