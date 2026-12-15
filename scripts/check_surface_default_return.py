#!/usr/bin/env python
"""K2 nas superfícies: o `catch` que só devolve um padrão também é silêncio.

O gate da meia-correção (`check_silent_swallow.py`) conta como mudo o `catch {}` vazio e o
`.catch(() => null)`. O irmão que escapa é o `catch` que só faz `return null` (ou `false`,
`[]`, `{}`) e o `.catch(() => false | [] | ({}))`: a falha some do mesmo jeito, só que a tela
recebe um padrão e segue como se nada tivesse acontecido. É o equivalente, nas telas, do
`except` que só faz `debug` e devolve um padrão no Python.

Os sítios que já existiam quando a regra nasceu (14/12/2026) moram na linha de base
`scripts/surface-default-return-baseline.json`, por app e por arquivo, e ela só encolhe:

- sítio novo (arquivo fora da base, ou mais sítios que a base diz) reprova;
- sítio da base que sumiu (consertado ou declarado) reprova até sair da base
  (`--atualizar` regrava a base, e só deixa encolher).

Regex literal (`/[/*]/`, `/catch { return null }/`) é texto, como string e comentário. O
silêncio deliberado se declara como no gate, com o marcador na linha, dentro ou logo acima:

    } catch { return null } // silêncio-deliberado: storage negado, nasce vazio

As chaves da base são os apps cobertos: os mesmos de `K2_SUPERFICIES_ZERADAS`
(`shopman/shop/tests/test_silent_swallow_gate.py`), com `{}` quando o app está em zero.

Uso:

    python scripts/check_surface_default_return.py              # confere contra a base
    python scripts/check_surface_default_return.py --atualizar  # regrava a base (só encolhe)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_silent_swallow import _has_marker, is_production_surface  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
BASELINE = REPO_ROOT / "scripts" / "surface-default-return-baseline.json"

#: Pastas de dependência e de build: não são fonte.
PASTAS_FORA = frozenset({"node_modules", ".nuxt", ".output", "dist", ".cache", "coverage"})

#: O padrão devolvido: literal vazio ou neutro. String chega aqui já em branco (as aspas ficam).
_NUMERO = (
    r"-?(?:0[xXoObB][0-9a-fA-F_]+|(?:\d[\d_]*(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)n?(?![\w$])"
)
_PADRAO = r"(?:null|undefined|false|true|" + _NUMERO + r"|\[\s*\]|\{\s*\}|([\"'`])\s*\1)"

#: `catch { return <padrão> }`, com ou sem `(e)`, com ou sem `;`, ou só `return`.
CATCH_RETURN_RE = re.compile(
    r"\bcatch\s*(?:\(\s*[^)]*\))?\s*\{\s*return(?:\s+" + _PADRAO + r")?\s*;?\s*\}"
)

#: `.catch(() => false | [] | ({}) | true | 0 | '')`. `null`, `undefined` e `{}` já são do gate.
CATCH_ARROW_DEFAULT_RE = re.compile(
    r"\.catch\(\s*(?:\(\s*[A-Za-z_$][\w$]*?\s*\)|\(\s*\)|[A-Za-z_$][\w$]*)\s*=>\s*"
    r"(?:false|true|\[\s*\]|\(\s*\{\s*\}\s*\)|" + _NUMERO + r"|([\"'`])\s*\1)\s*\)"
)


#: Depois destes, `/` abre regex literal; depois de nome, número, `)` ou `]`, é divisão.
#: `<` e `>` ficam fora (no `<template>` do Vue, `</div>` não é regex), menos a seta `=>`.
_ANTES_DE_REGEX = set("(,=:[!&|?{};+-*%~^")
_PALAVRAS_ANTES_DE_REGEX = frozenset(
    {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else",
     "yield", "await"}
)


def _abre_regex(text: str, feito: list[str], i: int) -> bool:
    """`/` em `i` abre regex? Olha para trás em `feito` (comentário anterior já virou espaço)."""
    if i + 1 < len(text) and text[i + 1] in "/*":
        return False
    j = i - 1
    while j >= 0 and feito[j] in " \t\r\n":
        j -= 1
    if j < 0 or feito[j] in _ANTES_DE_REGEX or (j > 0 and feito[j - 1] + feito[j] == "=>"):
        return True
    k = j
    while k >= 0 and (feito[k].isalnum() or feito[k] in "_$"):
        k -= 1
    return "".join(feito[k + 1 : j + 1]) in _PALAVRAS_ANTES_DE_REGEX


def blank_out(text: str) -> str:
    """Comentário e texto de string viram espaço, preservando offsets e quebras de linha.

    Diferente do gate, a expressão dentro de `${...}` de um template literal continua
    código: `${await load().catch(() => false)}` engole a falha tanto quanto fora dele.
    Regex literal também é texto: `/[/*]/` não abre comentário. As aspas e as barras ficam,
    para o padrão `''` ainda ser reconhecido.
    """
    out = list(text)
    n = len(text)

    def apaga(i: int) -> None:
        if text[i] != "\n":
            out[i] = " "

    def string(i: int, aspa: str) -> int:
        # String de aspas não atravessa linha: a aspa solta (o "d'água" de um texto no
        # `<template>`) acaba na quebra, em vez de apagar o código das linhas seguintes.
        i += 1
        while i < n and text[i] != aspa and text[i] != "\n":
            if text[i] == "\\" and i + 1 < n:
                apaga(i)
                i += 1
            apaga(i)
            i += 1
        return i + 1

    def template(i: int) -> int:
        i += 1
        while i < n and text[i] != "`":
            if text[i] == "\\" and i + 1 < n:
                apaga(i)
                apaga(i + 1)
                i += 2
            elif text[i] == "$" and i + 1 < n and text[i + 1] == "{":
                i = codigo(i + 2, dentro_de_template=True) + 1
            else:
                apaga(i)
                i += 1
        return i + 1

    def regex(i: int) -> int | None:
        """Fim do regex literal que abre em `i`, com o conteúdo apagado; None se não fecha na linha."""
        j, classe = i + 1, False
        while j < n and text[j] != "\n":
            c = text[j]
            if c == "\\":
                j += 2
                continue
            if c == "[":
                classe = True
            elif c == "]":
                classe = False
            elif c == "/" and not classe:
                for k in range(i + 1, j):
                    apaga(k)
                j += 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    j += 1
                return j
            j += 1
        return None

    def codigo(i: int, dentro_de_template: bool = False) -> int:
        chaves = 0
        while i < n:
            c, prox = text[i], text[i + 1] if i + 1 < n else ""
            if c == "/" and prox == "/":
                while i < n and text[i] != "\n":
                    apaga(i)
                    i += 1
            elif c == "/" and prox == "*":
                fim = text.find("*/", i + 2)
                fim = n if fim < 0 else fim + 2
                for j in range(i, fim):
                    apaga(j)
                i = fim
            elif c == "/" and _abre_regex(text, out, i) and (fim := regex(i)) is not None:
                i = fim
            elif c in "\"'":
                i = string(i, c)
            elif c == "`":
                i = template(i)
            elif c == "{":
                chaves += 1
                i += 1
            elif c == "}":
                if dentro_de_template and chaves == 0:
                    return i
                chaves -= 1
                i += 1
            else:
                i += 1
        return i

    codigo(0)
    return "".join(out)


#: A abertura do `<script>` aceita `>` dentro de atributo entre aspas (`generic="T extends A<B>"`).
_SCRIPT_VUE_RE = re.compile(r"""(<script\b(?:[^>"']|"[^"]*"|'[^']*')*>)(.*?)(</script\b[^>]*>)""", re.S | re.I)
_COMENTARIO_HTML_RE = re.compile(r"<!--.*?--!?>", re.S)


def only_script_blocks(source: str) -> str:
    """No `.vue`, fora dos blocos `<script>` tudo vira espaço (quebras de linha ficam).

    O `<template>` é HTML: aspa de texto, atributo em várias linhas e `</div>` não são
    JavaScript. Medido em 15/12: nenhum `catch` fora de `<script>` nos 782 `.vue` de `surfaces/`.
    """
    out = [c if c == "\n" else " " for c in source]
    # Comentário HTML sai antes: um `<script>` de exemplo dentro dele não é código.
    sem_comentario = _COMENTARIO_HTML_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)
    for match in _SCRIPT_VUE_RE.finditer(sem_comentario):
        out[match.start(2) : match.end(2)] = source[match.start(2) : match.end(2)]
    return "".join(out)


def scan_source(source: str, *, vue: bool = False) -> list[tuple[int, str]]:
    """Os sítios sem marcador do arquivo: (linha, trecho)."""
    lines = source.splitlines()
    stripped = blank_out(only_script_blocks(source) if vue else source)
    found: list[tuple[int, str]] = []
    for regex in (CATCH_RETURN_RE, CATCH_ARROW_DEFAULT_RE):
        for match in regex.finditer(stripped):
            start = stripped.count("\n", 0, match.start()) + 1
            end = stripped.count("\n", 0, match.end()) + 1
            if _has_marker(lines, start, end):
                continue
            found.append((start, lines[start - 1].strip() if start <= len(lines) else ""))
    return sorted(found)


def sources(root: Path, app_dir: str):
    for atual, subpastas, arquivos in os.walk(root / app_dir):
        subpastas[:] = sorted(p for p in subpastas if p not in PASTAS_FORA)
        for nome in sorted(arquivos):
            caminho = (Path(atual) / nome).relative_to(root).as_posix()
            if is_production_surface(caminho):
                yield caminho


def measure(root: Path, apps: list[str]) -> dict[str, dict[str, int]]:
    """Por app, quantos sítios sem marcador cada arquivo tem (só arquivo com sítio)."""
    medida: dict[str, dict[str, int]] = {}
    for app in apps:
        por_arquivo: Counter[str] = Counter()
        for caminho in sources(root, app):
            sitios = scan_source((root / caminho).read_text(encoding="utf-8"), vue=caminho.endswith(".vue"))
            if sitios:
                por_arquivo[caminho] = len(sitios)
        medida[app] = dict(sorted(por_arquivo.items()))
    return medida


def load_baseline(path: Path = BASELINE) -> dict[str, dict[str, int]]:
    return json.loads(path.read_text(encoding="utf-8"))


def compare(medida: dict[str, dict[str, int]], base: dict[str, dict[str, int]]) -> list[str]:
    """As diferenças que reprovam: sítio novo, e sítio da base que sumiu e não saiu dela."""
    erros: list[str] = []
    for app in sorted(set(medida) | set(base)):
        agora, antes = medida.get(app, {}), base.get(app, {})
        for caminho in sorted(set(agora) | set(antes)):
            n, b = agora.get(caminho, 0), antes.get(caminho, 0)
            if n > b:
                erros.append(f"novo: {caminho} tem {n} sítio(s), a base aceita {b}")
            elif n < b:
                erros.append(f"encolheu: {caminho} tem {n} sítio(s), a base ainda diz {b}; rode --atualizar")
    return erros


def detail(root: Path, caminho: str) -> list[str]:
    return [f"    {caminho}:{linha}  {trecho}"
            for linha, trecho in scan_source((root / caminho).read_text(encoding="utf-8"),
                                             vue=caminho.endswith(".vue"))]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="K2: catch que só devolve um padrão nas superfícies")
    parser.add_argument("--atualizar", action="store_true", help="regrava a base; só deixa encolher")
    args = parser.parse_args(argv)

    base = load_baseline()
    medida = measure(REPO_ROOT, list(base))
    erros = compare(medida, base)
    novos = [e for e in erros if e.startswith("novo:")]
    total = sum(sum(v.values()) for v in medida.values())
    if args.atualizar:
        if novos:
            print("A base só encolhe. Sítio novo se conserta ou se declara com `silêncio-deliberado:`:")
            print("\n".join(novos))
            return 1
        BASELINE.write_text(json.dumps(medida, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"base regravada: {total} sítio(s)")
        return 0
    if not erros:
        print(f"- [OK] surface_default_return: {total} sítio(s), todos na base.")
        return 0
    print("- [FAIL] surface_default_return:")
    for erro in erros:
        print(f"  {erro}")
        if erro.startswith("novo:"):
            print("\n".join(detail(REPO_ROOT, erro.split()[1])))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
