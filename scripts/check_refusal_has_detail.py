#!/usr/bin/env python3
"""O1 — toda recusa diz o que aconteceu e o que resolve (AST, fail-closed com baseline).

Constituição §0 (Omotenashi-first) / ADR-053 / docs/reference/errors.md: resposta de erro
das APIs fala ``{detail, field, errors}``; ``detail`` existe sempre e é frase em português
para a pessoa, nunca o texto da exceção. A guarda lê ``shopman/`` e ``config/`` e reprova:

1. ``Response(...)``/``JsonResponse(...)`` com status de erro (4xx/5xx: literal inteiro,
   ``status.HTTP_4xx_*``/``HTTP_5xx_*`` ou ``HTTPStatus.<nome>`` de erro) cujo corpo é um
   dict literal SEM a chave ``"detail"``;
2. o mesmo, com ``"detail": str(exc)`` (ou ``f"{exc}"``) dentro de ``except`` de exceção
   GENÉRICA (``Exception``, ``ValueError``, ``KeyError``...): o texto dela é do framework ou
   do terceiro, em inglês ou com detalhe interno, e vai para o log, não para a tela. Recusa de
   domínio (``OrderRefundRefused``, ``PhoneChangeRefused``) carrega a frase desenhada da casa
   e passa.

Corpo que não é literal (variável montada antes) não é julgado: o AST não o enxerga. O
``EXCEPTION_HANDLER`` (``shopman/shop/api_errors.py``) cobre o caminho do serializer DRF.
Webhook que responde a máquina (gateway, marketplace) entra na baseline como ``excecao``.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from guard_baseline import ROOT, Finding, iter_sources, nodes, run, scopes  # noqa: E402

SECTION = "refusal_has_detail"
SCAN_ROOTS = ("shopman", "config")
RESPONSES = {"Response", "JsonResponse"}
HTTPSTATUS_ERRORS = {
    "BAD_REQUEST",
    "UNAUTHORIZED",
    "PAYMENT_REQUIRED",
    "FORBIDDEN",
    "NOT_FOUND",
    "METHOD_NOT_ALLOWED",
    "CONFLICT",
    "GONE",
    "PRECONDITION_FAILED",
    "PAYLOAD_TOO_LARGE",
    "UNSUPPORTED_MEDIA_TYPE",
    "UNPROCESSABLE_ENTITY",
    "LOCKED",
    "TOO_MANY_REQUESTS",
    "INTERNAL_SERVER_ERROR",
    "BAD_GATEWAY",
    "SERVICE_UNAVAILABLE",
    "GATEWAY_TIMEOUT",
}
GENERIC_EXCEPTIONS = {
    "Exception",
    "BaseException",
    "ValueError",
    "TypeError",
    "KeyError",
    "IndexError",
    "AttributeError",
    "RuntimeError",
    "LookupError",
    "OSError",
    "IOError",
    "ConnectionError",
    "TimeoutError",
    "DatabaseError",
    "IntegrityError",
    "ValidationError",
    "HTTPError",
    "RequestException",
}
RULE = (
    "O1 (Omotenashi-first): resposta de erro leva \"detail\", a frase em português do que não\n"
    "aconteceu; recusa com nome leva error.code e, havendo saída, recovery (docs/reference/errors.md).\n"
    "O texto da exceção vai para o log, nunca para detail."
)


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return None


def _is_error_status(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant) and isinstance(node.value, int):
        return node.value >= 400
    if isinstance(node, ast.Attribute):
        name = node.attr
        if name.startswith(("HTTP_4", "HTTP_5")):
            return True
        return name in HTTPSTATUS_ERRORS
    return False


def _status_of(call: ast.Call) -> ast.AST | None:
    for kw in call.keywords:
        if kw.arg == "status":
            return kw.value
    if _call_name(call) == "Response" and len(call.args) >= 2:
        return call.args[1]
    return None


def _generic_names(handler: ast.ExceptHandler) -> bool:
    """O ``except`` pega exceção genérica (ou é ``except:`` nu)?"""
    if handler.type is None:
        return True
    types = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    for node in types:
        name = node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", None)
        if name in GENERIC_EXCEPTIONS:
            return True
    return False


def _is_text_of(node: ast.AST, names: set[str]) -> bool:
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"str", "repr"}:
        return bool(node.args) and isinstance(node.args[0], ast.Name) and node.args[0].id in names
    if isinstance(node, ast.JoinedStr):
        return any(
            isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name) and v.value.id in names
            for v in node.values
        )
    # `str(exc) or "fallback"` e `str(exc) if cond else "fallback"` escondem o
    # mesmo vazamento atrás de uma expressão: o texto ainda é o da exceção.
    if isinstance(node, ast.BoolOp):
        return any(_is_text_of(value, names) for value in node.values)
    if isinstance(node, ast.IfExp):
        return _is_text_of(node.body, names) or _is_text_of(node.orelse, names)
    return False


def _error_responses(root: ast.AST):
    for call in ast.walk(root):
        if not isinstance(call, ast.Call) or _call_name(call) not in RESPONSES or not call.args:
            continue
        status = _status_of(call)
        if status is not None and _is_error_status(status):
            yield call


def _literal_keys(body: ast.AST) -> dict[str, ast.AST] | None:
    """As chaves de um dict literal; None se não é literal ou se abre ``**outro``."""
    if not isinstance(body, ast.Dict) or any(k is None for k in body.keys):
        return None
    return {k.value: v for k, v in zip(body.keys, body.values, strict=False) if isinstance(k, ast.Constant)}


def findings_for(rel: str, tree: ast.Module) -> list[Finding]:
    found = []
    where = scopes(tree)
    leaked: set[int] = set()
    for handler in nodes(tree):
        if not (isinstance(handler, ast.ExceptHandler) and handler.name and _generic_names(handler)):
            continue
        for stmt in handler.body:
            for call in _error_responses(stmt):
                keys = _literal_keys(call.args[0])
                if keys and "detail" in keys and _is_text_of(keys["detail"], {handler.name}):
                    leaked.add(id(call))
    for call in nodes(tree):
        if not isinstance(call, ast.Call):
            continue
        if id(call) in leaked:
            verdict, detail = "exception_text", "\"detail\" é o texto de exceção genérica: vai para o log, não para a pessoa"
        else:
            if call not in set(_error_responses(call)):
                continue
            keys = _literal_keys(call.args[0])
            if keys is None or "detail" in keys:
                continue
            verdict, detail = "missing_detail", "recusa sem \"detail\": a tela não tem frase para mostrar"
        qual = where.get(id(call), "<module>")
        found.append(Finding(f"{rel}::{qual}::{verdict}", f"{rel}:{call.lineno}", detail))
    return found


def collect(root: Path = ROOT) -> list[Finding]:
    return [f for rel, tree, _ in iter_sources(SCAN_ROOTS, root) for f in findings_for(rel, tree)]


def main(argv: list[str] | None = None) -> int:
    return run(SECTION, "Recusa diz o que aconteceu (O1)", collect(), argv, rule=RULE)


if __name__ == "__main__":
    sys.exit(main())
