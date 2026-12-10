"""Os ids DEV-AAAA-NNN aceitam quatro dígitos no sufixo (DEV-2026-1000), sem perder o formato de três."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import check_commitments as cc  # noqa: E402
import check_frentes as cf  # noqa: E402
import placar  # noqa: E402

EXERCISES = ("scripts/check_commitments.py", "scripts/check_frentes.py", "scripts/placar.py", "scripts/brief.py")


def test_ids_de_tres_e_quatro_digitos_casam():
    for ident in ("DEV-2026-999", "DEV-2026-1000"):
        assert cc.ID_RE.match(ident)
        assert cf.ID_RE.match(ident)
        assert cc.REF_RE.findall(f"Compromisso: {ident}") == [ident]
        assert cc.COMMITMENT_LINE_RE.search(f"Compromisso: {ident}")
        assert cf.FICHA_REAL_RE.search(f"docs/frentes/{ident}.md")
        assert placar.FRENTE_RE.search(f"docs/frentes/{ident}.md")
        assert cc._FILE_ID_RE.search(f"{ident}.json")
        assert cc._ROW_ID_RE.search(f"| {ident} | x")
    assert not cc.ID_RE.match("DEV-2026-99")


def test_next_id_passa_de_999_por_numero():
    class E:
        def __init__(self, id):
            self.id = id

    assert cc.next_id([E("DEV-2026-999")], 2026) == "DEV-2026-1000"
    assert cc.next_id([E("DEV-2026-999"), E("DEV-2026-1000")], 2026) == "DEV-2026-1010"


def test_brief_aceita_frente_de_quatro_digitos():
    fonte = (Path(__file__).resolve().parents[1] / "brief.py").read_text(encoding="utf-8")
    assert "DEV-[0-9]{4}-[0-9]{3,}" in fonte
