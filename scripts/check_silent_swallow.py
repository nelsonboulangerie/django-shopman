#!/usr/bin/env python
"""Gate da meia-correção — o arquivo que sabe gritar e mesmo assim se cala.

O problema que este gate existe para matar não é "feature entra sem teste".
A suíte inteira roda em todo PR, com 21 checks obrigatórios e `enforce_admins`
ligado. O problema é a **distribuição do remédio**: dezenas de sessões
trabalham em paralelo, cada uma conserta o site exato que foi reportado, e o
irmão idêntico no mesmo arquivo sobrevive calado.

As provas que motivaram o gate (medidas em 05/09/2026):

- ``payment_stripe.py`` chama ``record_payment_reconciliation_failure`` no
  estorno e na disputa, mas ``authorize`` e ``capture`` são ``except
  PaymentError: pass``. Dinheiro SAINDO alerta; dinheiro ENTRANDO é silêncio.
- ``payment_efi.py`` alerta no refund e engole o authorize — devolvendo
  ``success=True``.
- ``services/notification.py`` tem, escrito no próprio arquivo, o comentário
  "Isto era logger.debug e engoliu em silêncio o defeito que chegou ao
  cliente" — e dois irmãos ainda em ``logger.debug`` no MESMO arquivo.

Daí a regra: se um arquivo **prova que sabe relatar falha** (alerta ao
operador, ``record_*_failure``, ``logger.error``, ``raise`` de erro de
domínio) e ao mesmo tempo tem um **engolimento mudo** (``except: pass``,
``except → logger.debug``, ``.catch(() => {})``, ``catch {}``), isso é uma
contradição interna. Ou o silêncio é deliberado — e então se declara — ou é a
meia-correção que vai voltar como regressão.

Escopo: **apenas os arquivos que o PR toca**. Repositório inteiro nasceria
reprovando dezenas de arquivos e seria desligado no primeiro dia; a dívida
existente mora em ``docs/reference/silencio-inventario.md``, com placar.

Escape hatch (obrigatório, explícito, com razão):

    except StaleDataError:  # silêncio-deliberado: corrida benigna, o worker relê
        pass

    await refreshCart().catch(() => null)  // silêncio-deliberado: refresh oportunista

Degradação deliberada é legítima. O que não pode é ser acidental.

Uso:

    python scripts/check_silent_swallow.py                # escopo do PR (default)
    python scripts/check_silent_swallow.py --all          # repositório inteiro
    python scripts/check_silent_swallow.py --paths a.py b.ts
    python scripts/check_silent_swallow.py --all --json   # para gerar inventário
"""

from __future__ import annotations

import argparse
import ast
import functools
import hashlib
import json
import re
import sys
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

# check_adr015 já resolve a base do diff nos três contextos em que a CI roda
# (pull_request, merge_group, local). Reimplementar aqui seria uma segunda
# verdade sobre "o que este PR tocou" — e uma delas envelheceria.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_adr015 import _git, resolve_diff_base  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent

#: O marcador canônico é com acento. A forma sem acento também vale: teclado
#: sem cedilha é realidade, e um gate que reprova por acento ensina a errada.
DELIBERATE_MARKER_RE = re.compile(
    r"(?:sil[êe]ncio-deliberado)\s*:\s*(?P<reason>\S.*)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Escopo: o que é código de produção
# ---------------------------------------------------------------------------

PYTHON_ROOTS = ("shopman/", "packages/", "config/", "tools/")
SURFACE_ROOTS = ("surfaces/",)

#: Raízes da régua do K2 (#3918, DEV-2026-1209). Aqui conta todo silêncio sem
#: marcador, com ou sem vizinho que grita, inclusive o ``except`` que só faz
#: ``logger.debug`` (ou nada) e devolve um padrão. A dívida que já existia mora
#: em ``K2_BASE``, contada por arquivo, e só encolhe: sítio novo reprova, e o
#: sítio consertado tem de sair da base no mesmo PR.
K2_ROOTS = ("shopman/shop/", "shopman/storefront/", "shopman/backstage/")
K2_BASE = "scripts/silent_swallow_base.json"
LOCAL_COMMAND = "make test-silent-swallow"

#: ``except`` que só faz ``logger.debug`` (ou nada) e devolve um padrão. Fora
#: das raízes do K2 ele não pesa na contradição: a régua dele é a base.
FALLBACK = "except_fallback"

#: Diretórios onde um ``except: pass`` não é promessa quebrada com ninguém:
#: teste exercita o caminho de erro de propósito, migração roda uma vez,
#: artefato de build não é fonte.
EXCLUDED_SEGMENTS = (
    "/tests/",
    "/test_",
    "/migrations/",
    "/node_modules/",
    "/build/lib/",
    "/.nuxt/",
    "/.output/",
    "/dist/",
    "/e2e/",
    "/__pycache__/",
)


def is_production_python(path: str) -> bool:
    posix = "/" + path.replace("\\", "/")
    if not posix.endswith(".py"):
        return False
    if any(segment in posix for segment in EXCLUDED_SEGMENTS):
        return False
    if posix.rsplit("/", 1)[-1].startswith("test_"):
        return False
    if posix.rsplit("/", 1)[-1].startswith("conftest"):
        return False
    return any(posix.startswith("/" + root) for root in PYTHON_ROOTS)


def is_production_surface(path: str) -> bool:
    posix = "/" + path.replace("\\", "/")
    if not (posix.endswith(".ts") or posix.endswith(".vue")):
        return False
    if any(segment in posix for segment in EXCLUDED_SEGMENTS):
        return False
    if posix.endswith(".spec.ts") or posix.endswith(".test.ts"):
        return False
    return any(posix.startswith("/" + root) for root in SURFACE_ROOTS)


def in_scope(path: str) -> bool:
    return is_production_python(path) or is_production_surface(path)


# ---------------------------------------------------------------------------
# Vocabulário do relato ALTO — "este arquivo sabe gritar"
# ---------------------------------------------------------------------------

#: Funções cujo nome já diz que a falha vira evento visível para alguém.
LOUD_FUNCTION_RE = re.compile(
    r"^(create_operator_alert|record_[a-z0-9_]*(failure|failures|error)"
    r"|capture_exception|capture_message|report_[a-z0-9_]*(failure|error))$"
)

#: Métodos de logging que alcançam produção com DJANGO_LOG_LEVEL=INFO.
LOUD_LOG_METHODS = frozenset({"error", "exception", "critical", "warning"})

#: ``raise`` só conta como relato alto quando a exceção tem cara de erro de
#: domínio. ``raise ValueError`` de validação de argumento não é o mesmo que
#: ``raise PaymentError`` — mas separar por nome próprio de exceção seria uma
#: lista que envelhece. O sufixo é a heurística estável.
DOMAIN_ERROR_SUFFIX_RE = re.compile(
    r"(Error|Exception|Denied|Failed|Failure|Invalid|Unavailable|NotFound|Conflict)$"
)

#: Builtins de encanamento da linguagem. ``raise ValueError`` conferindo
#: argumento não é o mesmo gesto que ``raise PaymentError`` — o primeiro
#: defende a função de quem a chamou, o segundo relata que o negócio falhou.
#: Contar o primeiro como "este arquivo sabe gritar" faria quase todo arquivo
#: parecer alto, e o gate viraria ruído no primeiro dia.
GENERIC_BUILTIN_ERRORS = frozenset(
    {
        "ValueError",
        "TypeError",
        "KeyError",
        "AttributeError",
        "IndexError",
        "NotImplementedError",
        "StopIteration",
        "AssertionError",
        "RuntimeError",
    }
)

LOUD_SURFACE_RE = re.compile(
    r"\bconsole\.(error|warn)\s*\(|\bthrow\s+new\s+[A-Z]|\bthrow\s+createError\s*\("
    r"|\breportError\s*\(|\bcaptureError\s*\(|\bbuildClientErrorReport\s*\("
)


@dataclass(frozen=True)
class Signal:
    """Um site — alto ou mudo — com onde ele mora e como se parece."""

    path: str
    line: int
    kind: str
    snippet: str
    #: Função (ou classe) onde o site mora, ``<módulo>`` no topo; o lugar do
    #: ``except`` na árvore dela (``body2.handlers0``); e a impressão do texto
    #: dela. Com o ``snippet``, são a chave do sítio na base do K2: não andam
    #: com a linha do arquivo, mas mudam quando a função muda. Mexeu na função
    #: que tem dívida, limpa a dívida dela: a base nunca ganha chave.
    scope: str = ""
    position: str = ""
    digest: str = ""

    @property
    def key(self) -> str:
        return f"{self.scope} @ {self.position} | {self.snippet} | {self.digest}"


@dataclass(frozen=True)
class FileVerdict:
    path: str
    loud: list[Signal]
    mute: list[Signal]

    @property
    def contradictory(self) -> bool:
        return bool(self.loud) and bool(self.contradicting)

    @property
    def contradicting(self) -> list[Signal]:
        """Os mudos que pesam na contradição; o retorno padrão é régua da base do K2."""
        return [signal for signal in self.mute if signal.kind != FALLBACK]


# ---------------------------------------------------------------------------
# Python — via AST, porque comentário e string não podem contar
# ---------------------------------------------------------------------------


def _logger_target(node: ast.expr) -> str:
    """Nome textual de um alvo de chamada, para reconhecer `logger.error`."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return f"{_logger_target(node.value)}.{node.attr}"
    if isinstance(node, ast.Call):
        return _logger_target(node.func)
    return ""


def _is_logging_call(node: ast.AST, methods: frozenset[str] | set[str]) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr not in methods:
        return False
    target = _logger_target(node.func.value).lower()
    return "log" in target


def _is_mute_body(body: list[ast.stmt]) -> str | None:
    """Classifica o corpo de um ``except``. Devolve o tipo de mudez, ou None.

    Três formas de mudez, e só três:

    - ``pass`` / ``...`` — nada acontece, nem uma linha em lugar nenhum.
    - só ``logger.debug(...)`` — com ``DJANGO_LOG_LEVEL`` no default ``INFO``,
      isso não emite nada em produção. É ``pass`` com aparência de cuidado,
      que é pior: parece tratado na revisão de código.
    - ``logger.debug`` (ou nada) e depois ``return``/``continue`` de um padrão
      (``FALLBACK``): o chamador segue com o padrão e a falha não aparece em
      lugar nenhum. Sem o ``debug``, só conta o padrão literal (``None``, uma
      constante, um nome, um contêiner deles); ``return Response(...)`` sinaliza.

    Um ``raise``, um ``return`` que sinaliza, um ``logger.error``, uma
    chamada a serviço — qualquer coisa que não seja essas três — não é mudez.
    """
    statements = [
        stmt for stmt in body if not (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str))
    ]
    if not statements:
        return "except_pass"
    if all(
        isinstance(stmt, ast.Pass)
        or (isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis)
        for stmt in statements
    ):
        return "except_pass"
    if all(
        isinstance(stmt, ast.Pass)
        or (isinstance(stmt, ast.Expr) and _is_logging_call(stmt.value, {"debug"}))
        for stmt in statements
    ):
        return "except_debug"
    *before, last = statements
    if isinstance(last, (ast.Return, ast.Continue)) and all(
        isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr) and _is_logging_call(stmt.value, {"debug"}))
        for stmt in before
    ):
        logged = any(not isinstance(stmt, ast.Pass) for stmt in before)
        if logged or isinstance(last, ast.Continue) or _is_plain_value(last.value):
            return FALLBACK
    return None


def _is_plain_value(node: ast.expr | None) -> bool:
    """O padrão literal: nada, constante, nome, atributo ou contêiner só deles."""
    if node is None or isinstance(node, (ast.Constant, ast.Name)):
        return True
    if isinstance(node, ast.Attribute):
        return _is_plain_value(node.value)
    if isinstance(node, ast.UnaryOp):
        return isinstance(node.op, (ast.USub, ast.UAdd)) and isinstance(node.operand, ast.Constant)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return all(_is_plain_value(element) for element in node.elts)
    if isinstance(node, ast.Dict):
        return all(key is not None and _is_plain_value(key) for key in node.keys) and all(
            _is_plain_value(value) for value in node.values
        )
    return False


def _handler_span(handler: ast.ExceptHandler) -> tuple[int, int]:
    end = handler.end_lineno or handler.lineno
    return handler.lineno, end


def _has_marker(lines: list[str], start: int, end: int) -> bool:
    """O marcador vale na linha do ``except``, dentro do corpo, ou logo acima.

    "Logo acima" existe porque a razão costuma ser longa demais para caber
    depois de dois-pontos sem estourar a linha.
    """
    first = max(1, start - 1)
    for number in range(first, end + 1):
        if number - 1 < len(lines) and DELIBERATE_MARKER_RE.search(lines[number - 1]):
            return True
    return False


def scan_python(path: str, source: str) -> FileVerdict:
    lines = source.splitlines()
    loud: list[Signal] = []
    mute: list[Signal] = []

    try:
        tree = ast.parse(source)
    except SyntaxError:
        # Arquivo que não parseia reprova em outro gate; aqui vira no-op em
        # vez de exceção, para o gate nunca ser o motivo de um PR travar.
        return FileVerdict(path=path, loud=[], mute=[])

    def snippet(line: int) -> str:
        return lines[line - 1].strip() if 0 < line <= len(lines) else ""

    scopes = _scopes(tree)
    positions = _positions(tree)

    def digest(handler: ast.AST) -> str:
        """A impressão da função dona do ``except``, decoradores inclusos."""
        owner = scopes.get(id(handler), ("<módulo>", None))[1]
        if owner is None:
            text = snippet(handler.lineno)
        else:
            first = min([owner.lineno, *(decorator.lineno for decorator in owner.decorator_list)])
            text = "\n".join(lines[first - 1 : owner.end_lineno])
        return hashlib.sha1(text.encode("utf-8")).hexdigest()[:10]

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if LOUD_FUNCTION_RE.match(name or ""):
                loud.append(Signal(path, node.lineno, f"call:{name}", snippet(node.lineno)))
            elif _is_logging_call(node, LOUD_LOG_METHODS):
                method = node.func.attr  # type: ignore[union-attr]
                loud.append(Signal(path, node.lineno, f"logger.{method}", snippet(node.lineno)))
        elif isinstance(node, ast.Raise) and node.exc is not None:
            raised = node.exc.func if isinstance(node.exc, ast.Call) else node.exc
            name = raised.attr if isinstance(raised, ast.Attribute) else getattr(raised, "id", "")
            if name and name not in GENERIC_BUILTIN_ERRORS and DOMAIN_ERROR_SUFFIX_RE.search(name):
                loud.append(Signal(path, node.lineno, f"raise:{name}", snippet(node.lineno)))
        elif isinstance(node, ast.ExceptHandler):
            kind = _is_mute_body(node.body)
            if kind is None:
                continue
            start, end = _handler_span(node)
            if _has_marker(lines, start, end):
                continue
            mute.append(
                Signal(
                    path,
                    start,
                    kind,
                    snippet(start),
                    scopes.get(id(node), ("<módulo>", None))[0],
                    positions.get(id(node), ""),
                    digest(node),
                )
            )

    return FileVerdict(path=path, loud=loud, mute=mute)


def _positions(tree: ast.AST) -> dict[int, str]:
    """``id(except) → lugar`` dele na função (ou no módulo), campo e índice por nível."""
    found: dict[int, str] = {}

    def visit(node: ast.AST, trail: tuple[str, ...]) -> None:
        for field, value in ast.iter_fields(node):
            children = value if isinstance(value, list) else [value]
            for index, child in enumerate(children):
                if not isinstance(child, ast.AST):
                    continue
                step = (*trail, f"{field}{index}") if isinstance(value, list) else trail
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    visit(child, ())
                    continue
                if isinstance(child, ast.ExceptHandler):
                    found[id(child)] = ".".join(step)
                visit(child, step)

    visit(tree, ())
    return found


def _scopes(tree: ast.AST) -> dict[int, tuple[str, ast.AST | None]]:
    """``id(nó) → (nome qualificado, nó)`` da função ou classe que o contém."""
    found: dict[int, tuple[str, ast.AST | None]] = {}

    def visit(node: ast.AST, scope: str, owner: ast.AST | None) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                visit(child, f"{scope}.{child.name}" if scope else child.name, child)
            else:
                found[id(child)] = (scope or "<módulo>", owner)
                visit(child, scope, owner)

    visit(tree, "", None)
    return found


# ---------------------------------------------------------------------------
# TS / Vue — sem parser, então comentário e string saem antes do regex
# ---------------------------------------------------------------------------

MUTE_CATCH_ARROW_RE = re.compile(
    r"\.catch\(\s*(?:\(\s*[A-Za-z_$][\w$]*?\s*\)|\(\s*\)|[A-Za-z_$][\w$]*)\s*=>\s*"
    r"(?:\{\s*\}|null|undefined|void\s+0)\s*\)"
)
MUTE_CATCH_BLOCK_RE = re.compile(r"\bcatch\s*(?:\(\s*[^)]*\))?\s*\{\s*\}")


# O apagador é um só para os dois gates de TS/Vue: este e `check_surface_default_return.py`,
# que o importa daqui (#3918). Os testes dele valem para os dois
# (`shopman/shop/tests/test_silent_swallow_apagador.py`).

#: Depois destes, `/` abre regex literal; depois de nome, número, `]` ou `)` de expressão, é divisão.
#: `<` e `>` ficam fora (no `<template>` do Vue, `</div>` não é regex), menos a seta `=>`.
_REGEX_PRECEDERS = set("(,=:[!&|?{};+-*%~^")
_REGEX_PRECEDING_WORDS = frozenset(
    {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else",
     "yield", "await"}
)
_COMMAND_HEADS = frozenset({"if", "while", "for", "with"})


def _opens_regex(text: str, done: list[str], i: int) -> bool:
    """`/` em `i` abre regex? Olha para trás em `done` (comentário anterior já virou espaço)."""
    if i + 1 < len(text) and text[i + 1] in "/*":
        return False
    j = i - 1
    while j >= 0 and done[j] in " \t\r\n":
        j -= 1
    if j < 0 or done[j] in _REGEX_PRECEDERS or (j > 0 and done[j - 1] + done[j] == "=>"):
        return True
    if done[j] == ")":
        # `)` de `if (...)`, `while (...)`, `for (...)` ou `with (...)` abre comando: `/` é regex.
        # Qualquer outro `)` fecha expressão: `/` é divisão.
        depth = 0
        while j >= 0:
            depth += {")": 1, "(": -1}.get(done[j], 0)
            if depth == 0:
                break
            j -= 1
        j -= 1
        while j >= 0 and done[j] in " \t\r\n":
            j -= 1
        k = j
        while k >= 0 and (done[k].isalnum() or done[k] in "_$"):
            k -= 1
        head = "".join(done[k + 1 : j + 1])
        while k >= 0 and done[k] in " \t\r\n":
            k -= 1
        # `obj.if(x) / y` e `this.#if(x) / y` são chamada de método: depois de `.` ou `#`, o nome
        # não é a palavra-chave.
        return head in _COMMAND_HEADS and (k < 0 or done[k] not in ".#")
    k = j
    while k >= 0 and (done[k].isalnum() or done[k] in "_$"):
        k -= 1
    return "".join(done[k + 1 : j + 1]) in _REGEX_PRECEDING_WORDS


def blank_out(text: str) -> str:
    """Comentário e texto de string viram espaço, preservando offsets e quebras de linha.

    Preservar o offset importa: a linha do achado é calculada contando ``\\n``
    até a posição do match, e um buffer encurtado apontaria para a linha errada.

    A expressão dentro de `${...}` de um template literal continua código:
    `${await load().catch(() => null)}` engole a falha tanto quanto fora dele.
    Regex literal é texto: `/[/*]/` não abre comentário. As aspas e as barras
    ficam, para o padrão `''` ainda ser reconhecido.
    """
    out = list(text)
    n = len(text)

    def blank(i: int) -> None:
        if text[i] != "\n":
            out[i] = " "

    def string(i: int, quote: str) -> int:
        # String de aspas não atravessa linha: a aspa solta (o "d'água" de um texto no
        # `<template>`) acaba na quebra, em vez de apagar o código das linhas seguintes.
        i += 1
        while i < n and text[i] != quote and text[i] != "\n":
            if text[i] == "\\" and i + 1 < n:
                blank(i)
                i += 1
            blank(i)
            i += 1
        return i + 1

    def template(i: int) -> int:
        i += 1
        while i < n and text[i] != "`":
            if text[i] == "\\" and i + 1 < n:
                blank(i)
                blank(i + 1)
                i += 2
            elif text[i] == "$" and i + 1 < n and text[i + 1] == "{":
                i = code(i + 2, in_template=True) + 1
            else:
                blank(i)
                i += 1
        return i + 1

    def regex(i: int) -> int | None:
        """Fim do regex literal que abre em `i`, com o conteúdo apagado; None se não fecha na linha."""
        j, in_class = i + 1, False
        while j < n and text[j] != "\n":
            c = text[j]
            if c == "\\":
                j += 2
                continue
            if c == "[":
                in_class = True
            elif c == "]":
                in_class = False
            elif c == "/" and not in_class:
                for k in range(i + 1, j):
                    blank(k)
                j += 1
                while j < n and (text[j].isalnum() or text[j] == "_"):
                    j += 1
                return j
            j += 1
        return None

    def code(i: int, in_template: bool = False) -> int:
        depth = 0
        while i < n:
            c, nxt = text[i], text[i + 1] if i + 1 < n else ""
            if c == "/" and nxt == "/":
                while i < n and text[i] != "\n":
                    blank(i)
                    i += 1
            elif c == "/" and nxt == "*":
                end = text.find("*/", i + 2)
                end = n if end < 0 else end + 2
                for j in range(i, end):
                    blank(j)
                i = end
            elif c == "/" and _opens_regex(text, out, i) and (end := regex(i)) is not None:
                i = end
            elif c in "\"'":
                i = string(i, c)
            elif c == "`":
                i = template(i)
            elif c == "{":
                depth += 1
                i += 1
            elif c == "}":
                if in_template and depth == 0:
                    return i
                depth -= 1
                i += 1
            else:
                i += 1
        return i

    code(0)
    return "".join(out)


#: A abertura do `<script>` aceita `>` dentro de atributo entre aspas (`generic="T extends A<B>"`).
_VUE_SCRIPT_RE = re.compile(r"""(<script\b(?:[^>"']|"[^"]*"|'[^']*')*>)(.*?)(</script\b[^>]*>)""", re.S | re.I)
_HTML_COMMENT_RE = re.compile(r"<!--.*?--!?>", re.S)


def only_script_blocks(source: str) -> str:
    """No `.vue`, fora dos blocos `<script>` tudo vira espaço (quebras de linha ficam).

    O `<template>` é HTML: aspa de texto, atributo em várias linhas e `</div>` não são
    JavaScript. Medido em 15/12: nenhum `catch` fora de `<script>` nos 782 `.vue` de `surfaces/`.
    """
    out = [c if c == "\n" else " " for c in source]
    # Comentário HTML sai antes: um `<script>` de exemplo dentro dele não é código.
    without_comments = _HTML_COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), source)
    for match in _VUE_SCRIPT_RE.finditer(without_comments):
        out[match.start(2) : match.end(2)] = source[match.start(2) : match.end(2)]
    return "".join(out)


def surface_code(source: str, *, vue: bool) -> str:
    """O código de um `.ts` ou `.vue`, com comentário, string, regex e `<template>` em branco."""
    return blank_out(only_script_blocks(source) if vue else source)


def scan_surface(path: str, source: str) -> FileVerdict:
    lines = source.splitlines()
    stripped = surface_code(source, vue=path.endswith(".vue"))
    loud: list[Signal] = []
    mute: list[Signal] = []

    def line_of(offset: int) -> int:
        return stripped.count("\n", 0, offset) + 1

    def snippet(line: int) -> str:
        return lines[line - 1].strip() if 0 < line <= len(lines) else ""

    for match in LOUD_SURFACE_RE.finditer(stripped):
        line = line_of(match.start())
        loud.append(Signal(path, line, "surface_loud", snippet(line)))

    for regex, kind in ((MUTE_CATCH_ARROW_RE, "catch_arrow"), (MUTE_CATCH_BLOCK_RE, "catch_block")):
        for match in regex.finditer(stripped):
            start = line_of(match.start())
            end = line_of(match.end())
            if _has_marker(lines, start, end):
                continue
            mute.append(Signal(path, start, kind, snippet(start)))

    return FileVerdict(path=path, loud=loud, mute=mute)


# ---------------------------------------------------------------------------
# Varredura
# ---------------------------------------------------------------------------


def scan_file(repo_root: Path, path: str) -> FileVerdict | None:
    full = repo_root / path
    if not full.is_file():
        return None
    try:
        source = full.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return _scan_source(path, source)


@functools.cache
def _scan_source(path: str, source: str) -> FileVerdict | None:
    """O veredito é função do caminho e do texto: o mesmo par no mesmo processo
    não se analisa de novo (#5798). As travas da suíte varrem as mesmas raízes em
    recortes diferentes; o texto é a chave, então arquivo mudado nunca reusa o velho.
    """
    if is_production_python(path):
        return scan_python(path, source)
    if is_production_surface(path):
        return scan_surface(path, source)
    return None


class BaseUnresolved(RuntimeError):
    """O gate não conseguiu descobrir o que o PR mudou.

    Existe para o gate FALHAR FECHADO. Antes, base irresolvível devolvia lista
    vazia e o relatório saía "arquivos analisados: 0 — [OK]": verde por não ter
    olhado nada. Num checkout raso (o default do `actions/checkout`) isso
    aconteceria em TODO PR, e o gate seria uma decoração em formato de gate —
    exatamente a falha silenciosa que ele existe para caçar, dentro dele mesmo.
    """


def changed_paths(repo_root: Path) -> tuple[list[str], str]:
    paths, description, _base = _changed(repo_root)
    return paths, description


def _changed(repo_root: Path) -> tuple[list[str], str, str]:
    base, description = resolve_diff_base(repo_root)
    if base is None:
        raise BaseUnresolved(description)
    # D e --no-renames: o arquivo apagado (ou renomeado) também é do PR, e a
    # entrada dele na base do K2 tem de sair junto.
    diff = _git(["diff", "--name-only", "--no-renames", "--diff-filter=ACMRD", base, "HEAD"], cwd=repo_root)
    if diff.returncode != 0:
        raise BaseUnresolved(f"{description} — git diff falhou: {diff.stderr.strip()}")
    return [line for line in diff.stdout.splitlines() if line.strip()], description, base


def all_paths(repo_root: Path) -> list[str]:
    listed = _git(["ls-files"], cwd=repo_root)
    return [line for line in listed.stdout.splitlines() if line.strip()]


HOWTO = (
    "Como resolver — uma das duas, nunca nenhuma:\n"
    "  1. Faça o irmão gritar como o vizinho já grita neste arquivo\n"
    "     (create_operator_alert / record_*_failure / logger.error / raise).\n"
    "  2. Declare que o silêncio é de propósito, com a razão:\n"
    "         except FooError:  # silêncio-deliberado: corrida benigna, o worker relê\n"
    "             pass\n"
    "         await refresh().catch(() => null)  // silêncio-deliberado: refresh oportunista\n"
    "\n"
    "Por que este gate existe: a suíte pega o que ela cobre; ela não pega o\n"
    "IRMÃO que ficou para trás. Ver docs/reference/silencio-inventario.md."
)


def report(verdicts: list[FileVerdict], *, scope: str, stream=None) -> int:
    stream = stream or sys.stdout  # na hora da chamada: quem captura a saída troca o sys.stdout
    offenders = [v for v in verdicts if v.contradictory]
    print(f"Gate da meia-correção — escopo: {scope}", file=stream)
    print(f"  arquivos analisados: {len(verdicts)}", file=stream)
    if not offenders:
        print("- [OK] silent_swallow: nenhum arquivo grita e se cala ao mesmo tempo.", file=stream)
        return 0

    print(
        f"- [FAIL] silent_swallow: {len(offenders)} arquivo(s) com contradição interna.",
        file=stream,
    )
    for verdict in offenders:
        loudest = verdict.loud[0]
        print(f"\n  {verdict.path}", file=stream)
        print(
            f"    alguém já soube gritar na linha {loudest.line} ({loudest.kind}): {loudest.snippet}",
            file=stream,
        )
        for signal in verdict.contradicting:
            print(
                f"    o irmão está calado na linha {signal.line} ({signal.kind}): {signal.snippet}",
                file=stream,
            )
    print("", file=stream)
    print(HOWTO, file=stream)
    return 1


# ---------------------------------------------------------------------------
# Base do K2: a dívida que já existia, por arquivo, só encolhe
# ---------------------------------------------------------------------------


def parse_base(text: str) -> dict[str, list[str]]:
    """``{raiz: {arquivo: [sítio]}}`` achatado em ``{arquivo: [sítio]}``; chave com ``_`` é nota.

    O sítio é ``Signal.key`` (função e linha do ``except``), não a contagem: um
    PR que conserta um sítio e cria outro no mesmo arquivo não empata.
    """
    data = json.loads(text)
    return {
        path: list(keys)
        for root, files in data.items()
        if not root.startswith("_")
        for path, keys in files.items()
    }


def load_base(repo_root: Path, ref: str | None = None) -> dict[str, list[str]] | None:
    """A base no checkout (``ref=None``) ou num commit; ``None`` se ela não existe ali."""
    if ref is None:
        full = repo_root / K2_BASE
        return parse_base(full.read_text(encoding="utf-8")) if full.is_file() else None
    shown = _git(["show", f"{ref}:{K2_BASE}"], cwd=repo_root)
    return parse_base(shown.stdout) if shown.returncode == 0 else None


def base_problems(
    verdicts: list[FileVerdict],
    base: dict[str, list[str]],
    *,
    paths: set[str] | None,
    previous: dict[str, list[str]] | None = None,
) -> list[str]:
    """O que a base do K2 reprova: sítio novo, sítio que saiu do código e não da base, base que cresceu.

    ``paths`` é o que esta rodada olhou (``None``: a árvore inteira); a entrada da
    base de um arquivo olhado que sumiu também tem de sair.
    """
    problems: list[str] = []
    seen: set[str] = set()
    for verdict in verdicts:
        if not verdict.path.startswith(K2_ROOTS):
            continue
        seen.add(verdict.path)
        found, allowed = Counter(s.key for s in verdict.mute), Counter(base.get(verdict.path, ()))
        extra = found - allowed
        gone = sorted((allowed - found).elements())
        changed = {_scope_of(key) for key in gone}
        for signal in verdict.mute:
            if extra[signal.key] > 0:
                extra[signal.key] -= 1
                problems.append(_new_site_message(verdict.path, signal, changed=signal.scope in changed))
        problems.extend(
            f"{verdict.path}: a linha da base `{key}` não existe mais no código; tire-a de {K2_BASE}"
            for key in gone
        )
    for path in sorted(set(base) - seen):
        if paths is None or path in paths:
            problems.append(f"{path}: o arquivo não tem mais silêncio na régua; tire as linhas dele de {K2_BASE}")
    if previous is not None:
        for path, keys in sorted(base.items()):
            grew = Counter(keys) - Counter(previous.get(path, ()))
            problems.extend(
                f"{path}: a base ganhou a linha `{key}`, e ela só encolhe; tire-a de {K2_BASE}"
                for key in sorted(grew.elements())
            )
    return problems


def _scope_of(key: str) -> str:
    return key.split(" @ ", 1)[0]


def _new_site_message(path: str, signal: Signal, *, changed: bool) -> str:
    """O que fazer, nesta ordem: onde, por que reprovou, como resolver, como conferir."""
    why = (
        f"A função `{signal.scope}` mudou neste PR, e o silêncio dela saiu da base do K2."
        if changed
        else "Este silêncio é novo: não está na base do K2."
    )
    return "\n".join(
        (
            f"{path}:{signal.line} ({signal.kind}): {signal.snippet}",
            f"    {why}",
            "    Conserte (logger.warning com evento nomeado, ou logger.error), ou ponha o",
            "    marcador com o motivo, na linha do except:",
            "        except Exception:  # silêncio-deliberado: sem config, vale o padrão da casa",
            f"    Confira localmente: {LOCAL_COMMAND}",
        )
    )


def report_base(problems: list[str], *, stream=None) -> int:
    stream = stream or sys.stdout
    if not problems:
        print("- [OK] silent_swallow_base: nenhum silêncio fora da base do K2.", file=stream)
        return 0
    print("- [FAIL] silent_swallow_base: a base do K2 não bate.", file=stream)
    for problem in problems:
        print(f"\n  {problem}", file=stream)
    print(f"\nConfira localmente: {LOCAL_COMMAND}", file=stream)
    return 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Gate da meia-correção")
    parser.add_argument("--all", action="store_true", help="varre o repositório inteiro (inventário)")
    parser.add_argument("--paths", nargs="*", default=None, help="varre caminhos explícitos")
    parser.add_argument("--json", action="store_true", help="saída legível por máquina")
    args = parser.parse_args(argv)

    repo_root = REPO_ROOT
    diff_base: str | None = None
    if args.paths is not None:
        paths, scope = args.paths, "caminhos explícitos"
    elif args.all:
        paths, scope = all_paths(repo_root), "repositório inteiro"
    else:
        try:
            paths, scope, diff_base = _changed(repo_root)
        except BaseUnresolved as exc:
            print("- [FAIL] silent_swallow: não deu para saber o que este PR mudou.")
            print(f"    {exc}")
            print(
                "    O gate falha FECHADO aqui de propósito: sem a base, ele\n"
                "    analisaria zero arquivo e sairia verde por não ter olhado nada.\n"
                "    Na CI, confira `fetch-depth: 0` no passo de checkout."
            )
            return 1
        scope = f"diff do PR ({scope})"

    verdicts = []
    for path in sorted(set(paths)):
        if not in_scope(path):
            continue
        verdict = scan_file(repo_root, path)
        if verdict is not None:
            verdicts.append(verdict)

    if args.json:
        payload = [
            {"path": v.path, "loud": [asdict(s) for s in v.loud], "mute": [asdict(s) for s in v.contradicting]}
            for v in verdicts
            if v.contradictory
        ]
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1 if payload else 0

    contradiction = report(verdicts, scope=scope)
    previous = load_base(repo_root, diff_base) if diff_base else None
    problems = base_problems(
        verdicts, load_base(repo_root) or {}, paths=None if args.all else set(paths), previous=previous
    )
    return max(contradiction, report_base(problems))


if __name__ == "__main__":
    raise SystemExit(main())
