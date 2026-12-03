#!/usr/bin/env python3
"""Valida um arquivo de achados do cliente fantasma contra `achados.schema.json`.

Stdlib só: o esquema é pequeno e o validador cobre o subconjunto que ele usa (type, required,
additionalProperties, minItems, minLength, pattern, enum). Reprova com código 1 e uma linha por
problema. Com `--capturas`, exige também que cada `captura` exista (relativa ao arquivo).

    python3 scripts/fantasma/validar_achados.py ~/.shopman-fantasma/achados/AAAA-MM-DD.json --capturas
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

SCHEMA = Path(__file__).with_name("achados.schema.json")


def _check(value, schema: dict, path: str, errors: list[str]) -> None:
    if "enum" in schema:
        if value not in schema["enum"]:
            errors.append(f"{path}: {value!r} fora de {schema['enum']}")
        return
    kind = schema.get("type")
    expected = {"array": list, "object": dict, "string": str}.get(kind)
    if expected and not isinstance(value, expected):
        errors.append(f"{path}: esperado {kind}")
        return
    if kind == "string":
        if len(value) < schema.get("minLength", 0):
            errors.append(f"{path}: vazio")
        pattern = schema.get("pattern")
        if pattern:
            flags = re.I if pattern.startswith("(?i)") else 0
            if not re.search(pattern.removeprefix("(?i)"), value, flags):
                errors.append(f"{path}: {value!r} não casa com {pattern}")
    elif kind == "array":
        if len(value) < schema.get("minItems", 0):
            errors.append(f"{path}: lista curta demais")
        for i, item in enumerate(value):
            _check(item, schema.get("items", {}), f"{path}[{i}]", errors)
    elif kind == "object":
        props = schema.get("properties", {})
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: falta '{key}'")
        if schema.get("additionalProperties") is False:
            for key in value:
                if key not in props:
                    errors.append(f"{path}: campo '{key}' fora do esquema")
        for key, sub in props.items():
            if key in value:
                _check(value[key], sub, f"{path}.{key}", errors)


def validar(dados, base: Path | None = None) -> list[str]:
    """Os problemas do conteúdo; vazio = dentro do esquema. Com `base`, confere que as capturas existem."""
    errors: list[str] = []
    _check(dados, json.loads(SCHEMA.read_text(encoding="utf-8")), "achados", errors)
    if base is not None and not errors:
        for i, achado in enumerate(dados):
            if not (base / achado["captura"]).is_file():
                errors.append(f"achados[{i}].captura: arquivo {achado['captura']} não existe")
    return errors


def main(argv: list[str]) -> int:
    args = [a for a in argv if a != "--capturas"]
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    path = Path(args[0]).expanduser()
    try:
        dados = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"{path}: não abre como JSON ({exc})", file=sys.stderr)
        return 1
    errors = validar(dados, path.parent if "--capturas" in argv else None)
    for line in errors:
        print(line, file=sys.stderr)
    if not errors:
        print(f"{path}: {len(dados)} achado(s), dentro do esquema")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
