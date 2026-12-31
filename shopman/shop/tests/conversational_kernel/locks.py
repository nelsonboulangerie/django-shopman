"""As travas de forma do núcleo, lidas do código-fonte: o que ele importa, o que diz e quanto mede.

Cada trava recebe o texto do arquivo e devolve a lista do que achou; lista vazia é trava fechada.
"""
from __future__ import annotations

import ast
import functools
import hashlib
import sys

from .bakery import Bakery
from .hardware import Hardware
from .world import World

MAX_LINES = 500
KERNEL = "shopman.shop.conversational.kernel"
FORBIDDEN = {"re": "expressão regular", "time": "relógio do sistema", "socket": "rede", "ssl": "rede", "http": "rede",
             "urllib": "rede", "ftplib": "rede", "smtplib": "rede", "asyncio": "rede", "subprocess": "processo",
             "importlib": "import escondido", "django": "Django"}
CLOCK_CALLS = {"now", "utcnow", "today", "monotonic", "perf_counter", "time"}
CLOCK_OWNERS = {"datetime", "date", "time"}
CONTRACT_KEYWORDS = ("store", "model", "shelf", "profile", "clock", "checks", "readers")
CONTRACTS_AST = "99635a6c"        # resumo da árvore de `contracts.py` do núcleo bd083e4c04 (com `Table.asked`: os pedidos do turno, só para quem escreve); ver `contracts_digest`


def contracts_digest(source: str) -> str:
    return hashlib.sha256(ast.dump(ast.parse(source)).encode()).hexdigest()[:8]


def imports(source: str) -> list[str]:
    """Só biblioteca padrão e os contratos; nada de `re`, Django, rede ou relógio do sistema."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [] if node.level else [node.module or ""]
        elif isinstance(node, ast.Name) and node.id == "__import__":
            names = ["importlib"]
        else:
            continue
        for name in names:
            top = name.split(".")[0]
            if top in FORBIDDEN:
                found.append(f"importa `{name}` ({FORBIDDEN[top]})")
            elif name != KERNEL and not name.startswith(KERNEL + ".") and top not in sys.stdlib_module_names:
                found.append(f"importa `{name}`, que não é da biblioteca padrão")
    return found


def system_clock(source: str) -> list[str]:
    """O tempo entra por `now` e pelo relógio injetado; o núcleo não pergunta a hora ao sistema."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in CLOCK_CALLS:
            owner = node.func.value
            name = owner.id if isinstance(owner, ast.Name) else owner.attr if isinstance(owner, ast.Attribute) else ""
            if name in CLOCK_OWNERS:
                found.append(f"pergunta a hora ao sistema: `{name}.{node.func.attr}()`")
    return found


def words(text: str) -> set[str]:
    out, word = set(), ""
    for ch in text.lower() + " ":
        if ch.isalnum() or ch == "_":
            word += ch
        else:
            out.update({word, *word.split("_")} if word else ())
            word = ""
    return out


@functools.cache
def store_vocabulary() -> tuple[frozenset[str], frozenset[str]]:
    """(refs das duas lojas falsas, palavras de balcão delas), tirados das próprias lojas."""
    refs, shop_words = set(), set()
    for store_cls in (Bakery, Hardware):
        store = World(None, store_cls).store.inner      # a vista como a loja a escreve, com os fatos à parte
        shop_words.update(store_cls.WORDS)
        views = [store.peek()] + [store.view(o.ref, {}) for o in store.peek().offers if o.kind == "look"]
        for offer in store.peek().offers:
            refs.update({offer.ref, *offer.ref.split(":")})
        for view in views:
            refs.update(view.facts)
    return frozenset(ref for ref in refs if len(ref) > 2), frozenset(shop_words)


def vocabulary(source: str) -> list[str]:
    """Nenhum `ref` das lojas no código, e nenhuma palavra de padaria ou de ferragens em lugar nenhum."""
    refs, shop_words = store_vocabulary()
    tree = ast.parse(source)
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body
                  and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    code: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            code |= words(node.value) | {node.value}
        elif isinstance(node, ast.Name) and not node.id.isupper():      # constante do núcleo (`NOTE`) é nome dele, não ref de loja
            code.add(node.id.lower())
        elif isinstance(node, ast.Attribute) and not node.attr.isupper():
            code.add(node.attr.lower())
        elif isinstance(node, ast.arg):
            code.add(node.arg.lower())
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            code.add(node.name.lower())
    found = [f"`{ref}` é ref de loja e está no código" for ref in sorted(refs & code)]
    found += [f"`{word}` é palavra de loja e está no arquivo" for word in sorted(shop_words & words(source))]
    return found


def size(source: str) -> list[str]:
    lines = len(source.splitlines())
    return [f"{lines} linhas; o teto é {MAX_LINES}"] if lines > MAX_LINES else []


def surface(source: str) -> list[str]:
    """Uma função pública, `turn`, com a assinatura do contrato; o que vier a mais tem padrão."""
    functions = [node for node in ast.parse(source).body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    public = [node.name for node in functions if not node.name.startswith("_")]
    if public != ["turn"]:
        return [f"funções públicas: {public}; o contrato dá uma, `turn`"]
    args = next(node for node in functions if node.name == "turn").args
    found = []
    if [a.arg for a in args.posonlyargs + args.args] != ["key"] or args.vararg or args.kwarg:
        found.append("`turn` recebe `key` e o resto só por nome")
    keywords = {a.arg: default for a, default in zip(args.kwonlyargs, args.kw_defaults, strict=True)}
    for name in CONTRACT_KEYWORDS:
        if name not in keywords:
            found.append(f"`turn` não recebe `{name}`")
    for name, default in keywords.items():
        if name not in CONTRACT_KEYWORDS and default is None:
            found.append(f"`turn` exige `{name}`, que não é do contrato")
    return found


LOCKS = (imports, system_clock, vocabulary, size, surface)


def problems(source: str) -> list[str]:
    return [problem for lock in LOCKS for problem in lock(source)]
