"""K2 (#3918): as partes do backstage já zeradas não engolem falha em silêncio.

A base do K2 (`scripts/silent_swallow_base.json`) guarda a dívida que já existia e
só encolhe. Cada onda do backstage zera um pedaço (a falha que muda o que alguém vê
grita com evento nomeado; o silêncio certo ganha o marcador com o motivo) e o
pedaço entra aqui: daí em diante, nele, nenhum silêncio sem marcador, nem na base.

O gate mora fora da árvore do pacote, então o módulo é carregado por caminho, como
em `shopman/shop/tests/test_silent_swallow_gate.py`.
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_RAIZ = Path(__file__).resolve().parents[3]
_SCRIPT = _RAIZ / "scripts" / "check_silent_swallow.py"
_BASE = _RAIZ / "scripts" / "silent_swallow_base.json"

if "check_silent_swallow" in sys.modules:
    check_silent_swallow = sys.modules["check_silent_swallow"]
else:
    _spec = importlib.util.spec_from_file_location("check_silent_swallow", _SCRIPT)
    check_silent_swallow = importlib.util.module_from_spec(_spec)
    # Registro antes do exec: `@dataclass` resolve as anotações por `sys.modules`.
    sys.modules["check_silent_swallow"] = check_silent_swallow
    _spec.loader.exec_module(check_silent_swallow)

#: Pedaços do backstage já zerados na régua do K2. Entra o pedaço cuja onda zerou.
K2_BACKSTAGE_ZERADOS = (
    "shopman/backstage/services/",  # DEV-2026-1217
    "shopman/backstage/models/",  # DEV-2026-1217
    "shopman/backstage/permissions.py",  # DEV-2026-1217
)


def _zerado(caminho: str) -> bool:
    return caminho.startswith(K2_BACKSTAGE_ZERADOS)


def test_backstage_zerado_sem_silencio_sem_marcador():
    """Nos pedaços zerados, toda falha engolida grita ou diz por que se cala."""
    mudos = []
    for arquivo in sorted((_RAIZ / "shopman/backstage").rglob("*.py")):
        caminho = arquivo.relative_to(_RAIZ).as_posix()
        if not _zerado(caminho) or not check_silent_swallow.is_production_python(caminho):
            continue
        veredito = check_silent_swallow.scan_file(_RAIZ, caminho)
        if veredito is not None:
            mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` num pedaço zerado\n" + "\n".join(mudos)


def test_base_do_k2_sem_divida_dos_pedacos_zerados():
    """A base do K2 não guarda mais nenhum sítio dos pedaços zerados."""
    base = json.loads(_BASE.read_text(encoding="utf-8")).get("shopman/backstage", {})
    restos = sorted(caminho for caminho in base if _zerado(caminho))
    assert restos == [], "a base do K2 ainda guarda dívida de pedaço zerado\n" + "\n".join(restos)
