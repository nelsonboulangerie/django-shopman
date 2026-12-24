#!/usr/bin/env python3
"""Gera as tabelas oficiais de CEST e NCM que vêm no pacote `fiscalman`. Nada aqui é digitado à mão.

Quem lê as fontes é `shopman.fiscalman.official_sources`; este script só grava o que ele devolve em
`packages/fiscalman/shopman/fiscalman/data/`: `cest.tsv`, `ncm.tsv` (uma linha por redação, em ordem de
código) e `sources.json` (norma, fonte, ato, data da leitura, digest).

    python3 scripts/build_fiscal_tables.py --cest cv142_18.html --ncm ncm.json --read-on 2026-12-24

Resultado suspeito não grava nada e sai 1. A queda verdadeira (a norma encolheu) passa por
`--confirm-drop "motivo"`, decisão de quem leu a norma.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "packages/fiscalman"
sys.path.insert(0, str(PACKAGE))

from shopman.fiscalman.official_sources import (  # noqa: E402
    ANNEXES,
    CEST_URL,
    NCM_URL,
    Suspicious,
    check_drop,
    read_cest,
    read_ncm,
    to_tsv,
)

DATA_DIR = PACKAGE / "shopman/fiscalman/data"


def generate(cest_html: str, ncm_json: str | None, read_on: date, target: Path = DATA_DIR, *,
             confirm_drop: str = "") -> dict[str, bool]:
    """Grava as tabelas que mudaram e diz quais. Sem mudança de linha, nem a data da leitura muda.

    ``ncm_json=None``: só o CEST (a conferência semanal, `scripts/conferir_cest.py`); a NCM fica como está."""
    today = read_on.isoformat()
    cest, titles, last_change, odd = read_cest(cest_html, today)
    tables = {"cest": to_tsv(cest)}
    details = {"cest": {"norm": "Convênio ICMS 142/2018, Anexos II a XXVI", "url": CEST_URL, "act": last_change,
                        "annexes": titles}}
    if ncm_json is not None:
        ncm, act = read_ncm(ncm_json, today)
        tables["ncm"] = to_tsv(ncm)
        details["ncm"] = {"norm": "Nomenclatura Comum do Mercosul", "url": NCM_URL, "act": act}
    manifest = target / "sources.json"
    sources = json.loads(manifest.read_text(encoding="utf-8")) if manifest.exists() else {}
    changed = {}
    for name, tsv in tables.items():
        path = target / f"{name}.tsv"
        before = path.read_text(encoding="utf-8") if path.exists() else ""
        changed[name] = before != tsv or name not in sources
        if before and not confirm_drop:
            check_drop(name.upper(), before, tsv, ANNEXES if name == "cest" else ())
    target.mkdir(parents=True, exist_ok=True)
    for name, tsv in tables.items():
        if changed[name]:
            (target / f"{name}.tsv").write_text(tsv, encoding="utf-8")
            # A leitura que mudou a tabela também é conferência: `checked_on` segue, e nunca fica antes de `read_on`.
            last = sources.get(name, {}).get("checked_on")
            sources[name] = {**details[name], "read_on": today, "rows": tsv.count("\n") - 1,
                             "sha256": hashlib.sha256(tsv.encode()).hexdigest(),
                             **({"checked_on": max(last, today)} if last else {})}
    if any(changed.values()):
        manifest.write_text(json.dumps(sources, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    in_force = sum(row.status == "in_force" for row in cest)
    print(f"CEST: {in_force} em vigor, {len(cest) - in_force} revogados. Última alteração: {last_change}.")
    if odd:
        print(f"A página erra a cor ou o número do item da nota em: {', '.join(odd)}. Valeu a vigência da nota.")
    if ncm_json is not None:
        print(f"NCM: {len(ncm)} linhas, {sum(len(row.ncm) == 8 for row in ncm)} de 8 dígitos. {act}.")
    print("Mudou: " + (", ".join(name.upper() for name, value in changed.items() if value) or "nada") + ".")
    return changed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--cest", type=Path, required=True, help="HTML do Conv. ICMS 142/2018 baixado do CONFAZ")
    parser.add_argument("--ncm", type=Path, required=True, help="JSON da nomenclatura baixado do Siscomex")
    parser.add_argument("--read-on", type=date.fromisoformat, required=True, help="dia da leitura, AAAA-MM-DD")
    parser.add_argument("--confirm-drop", default="", metavar="MOTIVO", help="aceita a tabela menor: diga por quê")
    args = parser.parse_args(argv)
    try:
        generate(args.cest.read_text(encoding="utf-8"), args.ncm.read_text(encoding="utf-8"), args.read_on,
                 confirm_drop=args.confirm_drop)
    except (Suspicious, OSError, UnicodeDecodeError) as error:
        print(f"ERRO: {error}\nNada foi gravado.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
