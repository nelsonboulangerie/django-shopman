#!/usr/bin/env python3
"""Gera as tabelas oficiais de CEST e NCM que o `fiscalman` lê. Nada aqui é digitado à mão.

Fontes: o texto consolidado do Convênio ICMS 142/2018 no CONFAZ (Anexos II a XXVI) e a nomenclatura
pública do Siscomex. Saída em `packages/fiscalman/shopman/fiscalman/data/`: `cest.tsv`, `ncm.tsv` (uma
linha por redação, em ordem de código) e `sources.json` (norma, fonte, ato, data da leitura, digest).

    python3 scripts/fiscal_tables.py --cest cv142_18.html --ncm ncm.json --read-on 2026-12-24

O CONFAZ mostra a redação em vigor, a nota "efeitos a partir de", a redação antiga e a nota "efeitos até".
Quem diz se a linha vale é a NOTA, com o item e a data dela; a cor da célula só confere (o Anexo XVII pinta
de vigente a redação antiga de 17.024.00, 17.011.00, 17.002.01 e 17.002.03). Redação encerrada fica fora;
a que ainda começa entra com a data, e o leitor escolhe pelo dia. Código revogado entra marcado, com o último
texto que teve, para o aviso dizer o que ele era.

Resultado suspeito não grava nada e sai 1: anexo faltando, linha ou nota que não se soube ler, duas redações
valendo no mesmo dia, contagem que despenca. A queda verdadeira (a norma encolheu) passa por
`--confirm-drop "motivo"`, decisão de quem leu a norma.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import namedtuple
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[1] / "packages/fiscalman/shopman/fiscalman/data"
CEST_URL = "https://www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18"
NCM_URL = "https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json"
MAX_DROP = 0.05  # queda aceita sem confirmação, no total e por anexo de 10 linhas ou mais
ANNEXES = tuple(("II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI XXII XXIII XXIV XXV XXVI").split())
#: Erros de digitação da PRÓPRIA fonte: (CEST, como está impresso) -> o NCM que é. Só vale enquanto a página
#: trouxer esse texto; NCM torto que não está aqui para o gerador.
SOURCE_TYPOS = {
    ("17.116.00", "008.13"): "0813",
    ("17.116.00", "009.09"): "0909",
    ("20.040.00", "926.90.90"): "3926.90.90",
}


CestRow = namedtuple("CestRow", "cest annex item ncm valid_from valid_until status description")
NcmRow = namedtuple("NcmRow", "ncm valid_from valid_until description")


class Suspicious(Exception):
    """A fonte mudou de forma ou o resultado não é confiável: nada é gravado."""


# ── CONFAZ ──
class _Page(HTMLParser):
    """A página como sequência de `("p", texto, classes)` fora de tabela e `("tr", [células], classes)`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[tuple] = []
        self._cells: list[str] | None = None
        self._text: list[str] | None = None
        self._classes: set[str] = set()

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._cells, self._classes = [], set()
        elif tag == "td" and self._cells is not None:
            self._text = []
        elif tag == "p" and self._cells is None:
            self._text, self._classes = [], set()
        elif tag == "br" and self._text is not None:
            self._text.append(" ")
        self._classes.update((dict(attrs).get("class") or "").split())

    def handle_endtag(self, tag):
        text = " ".join("".join(self._text or []).split())
        if tag == "td" and self._cells is not None:
            self._cells.append(text)
            self._text = None
        elif tag == "tr" and self._cells is not None:
            self.events.append(("tr", self._cells, self._classes))
            self._cells = None
        elif tag == "p" and self._cells is None and self._text is not None:
            self.events.append(("p", text, self._classes))
            self._text = None
        elif tag == "p" and self._text is not None:
            self._text.append(" ")

    def handle_data(self, data):
        if self._text is not None:
            self._text.append(data)


#: Nota de vigência. `items` são as faixas de item que ela cita, só na da redação em vigor. Data vazia = sem limite; fim "-" = nunca produziu efeitos.
_Note = namedtuple("_Note", "old items valid_from valid_until")


def _iso(raw: str) -> str:
    day, month, year = raw.split(".")
    try:
        return date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day)).isoformat()
    except ValueError as error:
        raise Suspicious(f"data que não existe na nota: {raw!r}") from error


def _item(raw: str) -> str:
    major, _, minor = raw.partition(".")
    return f"{int(major)}.{int(minor or 0)}"


# A nota pode citar o item pelo CEST inteiro (03.085.00).
ITEM, CHAPTER = r"(?:\d{2}\.\d{3}\.\d{2}|\d+(?:\.\d+)?)", r"\d{1,2}"


def _ranges(text: str, number: str) -> list[tuple[tuple[int, int], tuple[int, int]]]:
    """As faixas de uma lista como "1.0, 3.0 e 5.2 a 5.5", com as pontas. Palavra ou ordem que não conhece: para."""
    found = []
    for part in re.split(r"\s*[,;]\s*(?:e\s+)?|\s+e\s+", text.strip(" .,;")):
        match = re.fullmatch(rf"({number})(?:\s+(?:a|ao|até)\s+(?:o\s+)?({number}))?", part.strip(), re.I)
        if not match:
            raise Suspicious(f"lista de números que não sei ler: {text!r}")
        start, end = (_key(raw) for raw in (match[1], match[2] or match[1]))
        if end < start:
            raise Suspicious(f"faixa de trás para a frente: {text!r}")
        found.append((start, end))
    return found


def _key(item: str) -> tuple[int, int]:
    parts = [int(part) for part in item.split(".")]
    major, minor = parts[1:] if len(parts) == 3 else [*parts, 0][:2]
    return major, minor


def _cites(note: _Note, item: str) -> bool:
    return any(start <= _key(item) <= end for start, end in note.items)


def _note(text: str) -> _Note:
    dates = [_iso(d) for d in re.findall(r"\d{2}\.\d{2}\.\d{2,4}", text)]
    if not re.match(r"x?(Nova redação|Redação|Acrescid|Revogad)", text, re.I):
        raise Suspicious(f"nota que não sei ler: {text!r}")
    if len(dates) == 2:
        return _Note(True, [], *dates)
    if re.match(r"x?Redação (original|anterior)", text, re.I):
        if len(dates) == 1 and re.search(r"efeitos até", text, re.I):
            return _Note(True, [], "", dates[0])
        if not dates and re.search(r"sem efeitos", text, re.I):
            return _Note(True, [], "", "-")
    elif len(dates) == 1 and re.search(r"efeitos a partir de", text, re.I):
        scope = re.search(r"\bite(?:m|ns)\s*(\d.*?)\s*[ad]o\s+(?:Anexo|[IVX]+)\b", text, re.I)
        if scope:
            return _Note(False, _ranges(scope.group(1), ITEM), dates[0], "")
    raise Suspicious(f"vigência que não sei ler: {text!r}")


def _ncm_prefixes(cest: str, cell: str) -> str:
    if chapters := re.match(r"Capítulos?\b(.*)", cell, re.I):
        numbers = {n for start, end in _ranges(chapters[1], CHAPTER) for n in range(start[0], end[0] + 1)}
        if not numbers <= set(range(1, 100)):
            raise Suspicious(f"CEST {cest}: capítulo que não existe em {cell!r}")
        return " ".join(f"{n:02d}" for n in sorted(numbers))
    codes = []
    for raw in cell.split():
        code = SOURCE_TYPOS.get((cest, raw), raw.rstrip(",;"))
        code = re.sub(r"^(\d{2})\.(\d{2})$", r"\1\2", code)
        if not re.fullmatch(r"\d{4}(\.\d{1,2}){0,2}", code):
            raise Suspicious(f"CEST {cest}: NCM que não sei ler: {raw!r} em {cell!r}")
        codes.append(code)
    if not codes and not cest.endswith(".999.00"):  # o residual do anexo ("outros não relacionados") vale para todo NCM
        raise Suspicious(f"CEST {cest}: linha sem NCM")
    return " ".join(codes)


def _annex_rows(annex: str, events: list, read_on: str) -> tuple[list[CestRow], list[str], str]:
    """As redações que valem hoje ou ainda vão valer, os CEST em que a página se contradiz e a última alteração citada."""
    note: _Note | None = None
    raw: list[tuple[str, str, str, str, _Note]] = []  # item, cest, ncm, descrição, vigência
    odd, latest, fresh, seen, always = [], "", False, set(), _Note(False, [], "", "")
    for kind, content, classes in events:
        if kind == "p":
            if content:
                raise Suspicious(f"Anexo {annex}: texto solto no meio da tabela: {content[:120]!r}")
            continue
        cells = list(content)
        while cells and not cells[-1]:
            cells.pop()
        if not cells or cells == ["ITEM", "CEST", "NCM/SH", "DESCRIÇÃO"]:
            continue
        if len(cells) == 1:
            note, fresh = _note(cells[0]), True
            by_cest = not note.old and re.search(r"\bite(?:m|ns)\s.*?\d\.\d+\.\d+ .*?Anexo", cells[0], re.I)
            act = re.search(r"Conv\S*\s*ICMS\s*(\d+/\d+)", cells[0])
            if act and not note.old:
                latest = max(latest, f"{note.valid_from} Convênio ICMS {act.group(1)}")
            continue
        revoked = cells[1:] == ["REVOGADO"]
        if not re.fullmatch(r"\d+(\.\d+)?\.?", cells[0]) or not (
                revoked or len(cells) == 4 and re.fullmatch(r"\d{2}\.\d{3}\.\d{2}", cells[1])):
            raise Suspicious(f"Anexo {annex}: linha que não sei ler: {cells}")
        item = _item(cells[0].rstrip("."))
        # A nota abre sempre a linha seguinte, mesmo quando erra o número do item (01.085.00). Daí em diante, a
        # da redação em vigor vale para os itens que cita; a da antiga, para item que já apareceu neste anexo.
        if note and not note.old and fresh and not _cites(note, item):
            note = note._replace(items=[(_key(item), _key(item))])
            odd.append(cells[1])
        elif fresh and by_cest:
            odd.append(cells[1])
        validity = note if note and (fresh or (item in seen if note.old else _cites(note, item))) else always
        fresh = False
        seen.add(item)
        if any(name.startswith("A9") for name in classes) and not validity.old:
            raise Suspicious(f"Anexo {annex}: a página pinta de antiga uma linha sem nota de redação antiga: {cells}")
        if not revoked and _item(cells[1][3:]) != item:
            raise Suspicious(f"Anexo {annex}: o item {item} não bate com o CEST {cells[1]}")
        if validity.old and any(name.startswith("A7") for name in classes):
            odd.append(cells[1])
        raw.append((item, *(("", "", "REVOGADO") if revoked else cells[1:]), validity))

    rows: list[CestRow] = []
    for item in dict.fromkeys(entry[0] for entry in raw):
        versions = [entry for entry in raw if entry[0] == item]
        texts = [v for v in versions if v[3] != "REVOGADO" and v[4].valid_until != "-"]
        if not texts:
            raise Suspicious(f"Anexo {annex}: item {item} sem nenhuma redação que tenha valido")
        cest = texts[0][1]
        for _, _, ncm, description, validity in versions:
            if validity.valid_until == "-" or (validity.valid_until and validity.valid_until < read_on):
                continue
            status = "in_force"
            if description == "REVOGADO":
                status = "revoked"
                _, _, ncm, description, _ = max(texts, key=lambda v: v[4].valid_until or "9999")
            rows.append(CestRow(cest.replace(".", ""), annex, item, _ncm_prefixes(cest, ncm), validity.valid_from,
                                validity.valid_until, status, description))
    return rows, odd, latest


def read_cest(html: str, read_on: str) -> tuple[list[CestRow], dict[str, str], str, list[str]]:
    """`(linhas, título de cada anexo, última alteração, CEST em que a página se contradiz)`."""
    page = _Page()
    page.feed(html)
    sections: dict[str, list] = {}
    current = ""
    for event in page.events:
        heading = re.fullmatch(r"ANEXO ([IVXL]+)", event[1]) if event[0] == "p" else None
        if heading:
            current = heading.group(1)
            if current in sections:
                raise Suspicious(f"Anexo {current} aparece duas vezes")
            sections[current] = []
        elif current:
            sections[current].append(event)
    missing = [annex for annex in ANNEXES if annex not in sections]
    if missing:
        raise Suspicious(f"anexo faltando na página do CONFAZ: {', '.join(missing)}")
    rows, titles, latest, odd = [], {}, "", []
    for annex in ANNEXES:
        events = sections[annex]
        table = next((i for i, event in enumerate(events) if event[0] == "tr"), None)
        if table is None:
            raise Suspicious(f"Anexo {annex} sem tabela")
        titles[annex] = " ".join(event[1] for event in events[:table] if event[1])
        found, wrong, last = _annex_rows(annex, events[table:], read_on)
        if not any(row.status == "in_force" for row in found):
            raise Suspicious(f"Anexo {annex} sem nenhuma linha em vigor")
        rows, odd, latest = rows + found, odd + wrong, max(latest, last)
    rows.sort(key=lambda row: (row.cest, row.valid_from, row))  # o NCM também muda: a ordem é a da vigência
    _no_overlap(rows, "CEST")
    when, _, act = latest.partition(" ")
    return rows, titles, f"{act}, efeitos a partir de {when}" if latest else "sem alteração anotada na página", odd


# ── Siscomex ──
def read_ncm(raw: str, read_on: str) -> tuple[list[NcmRow], str]:
    try:
        payload = json.loads(raw)
        act, items = payload["Ato"], payload["Nomenclaturas"]
        rows = []
        for entry in items:
            start, end = (date(*map(int, reversed(entry[key].split("/")))) for key in ("Data_Inicio", "Data_Fim"))
            code = entry["Codigo"].replace(".", "")
            description = " ".join(re.sub(r"<[^>]+>", "", entry["Descricao"]).split())
            if not re.fullmatch(r"\d{2}|\d{4,8}", code) or not description:
                raise ValueError(entry)
            if end.isoformat() >= read_on:
                rows.append(NcmRow(code, start.isoformat(), "" if end.year == 9999 else end.isoformat(), description))
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise Suspicious(f"nomenclatura do Siscomex em formato que não sei ler: {error!r}") from error
    if not act or not any(len(row.ncm) == 8 for row in rows):
        raise Suspicious("nomenclatura do Siscomex sem ato ou sem NCM de 8 dígitos")
    rows.sort()
    _no_overlap(rows, "NCM")
    return rows, act


# ── conferência e gravação ──
def _no_overlap(rows: list, name: str) -> None:
    """Um código tem uma redação por dia. Repetido na fonte sem data que separe as duas é erro, não escolha."""
    for before, after in zip(rows, rows[1:], strict=False):
        if before[0] == after[0] and (not before.valid_until or before.valid_until >= after.valid_from):
            raise Suspicious(f"{name} {before[0]}: duas redações valendo no mesmo dia: {before} / {after}")


def to_tsv(rows: list) -> str:
    lines = ["\t".join(rows[0]._fields), *("\t".join(row) for row in rows)]
    if any(line.count("\t") != len(rows[0]) - 1 for line in lines):
        raise Suspicious("texto com tabulação dentro")
    return "\n".join(lines) + "\n"


def check_drop(name: str, before: str, after: str, annexes: tuple[str, ...] = ()) -> None:
    """Para se o total, ou um anexo, encolheu mais que `MAX_DROP`. No CEST só conta linha em vigor."""
    old, new = ([row for line in tsv.splitlines()[1:] if "revoked" not in (row := line.split("\t"))]
                for tsv in (before, after))
    counts = {"total": (len(old), len(new))}
    counts |= {f"Anexo {a}": (sum(r[1] == a for r in old), sum(r[1] == a for r in new)) for a in annexes}
    drops = [f"{key}: caiu de {was} para {now} linhas" for key, (was, now) in counts.items()
             if now < was * (1 - MAX_DROP)]
    if drops:
        raise Suspicious(f"{name}, {'; '.join(drops)}. Leia a norma antes de aceitar: pode ser página cortada")


def generate(cest_html: str, ncm_json: str, read_on: date, target: Path = DATA_DIR, *,
             confirm_drop: str = "") -> dict[str, bool]:
    """Grava as tabelas que mudaram e diz quais. Sem mudança de linha, nem a data da leitura muda."""
    today = read_on.isoformat()
    cest, titles, last_change, odd = read_cest(cest_html, today)
    ncm, act = read_ncm(ncm_json, today)
    tables = {"cest": to_tsv(cest), "ncm": to_tsv(ncm)}
    details = {
        "cest": {"norm": "Convênio ICMS 142/2018, Anexos II a XXVI", "url": CEST_URL, "act": last_change,
                 "annexes": titles},
        "ncm": {"norm": "Nomenclatura Comum do Mercosul", "url": NCM_URL, "act": act},
    }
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
            sources[name] = {**details[name], "read_on": today, "rows": tsv.count("\n") - 1,
                             "sha256": hashlib.sha256(tsv.encode()).hexdigest()}
    if any(changed.values()):
        manifest.write_text(json.dumps(sources, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    in_force = sum(row.status == "in_force" for row in cest)
    print(f"CEST: {in_force} em vigor, {len(cest) - in_force} revogados. Última alteração: {last_change}.")
    if odd:
        print(f"A página erra a cor ou o número do item da nota em: {', '.join(odd)}. Valeu a vigência da nota.")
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
