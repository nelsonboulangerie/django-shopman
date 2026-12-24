"""CEST e NCM: as tabelas oficiais completas, e a conferência de um contra o outro.

O CEST (Código Especificador da Substituição Tributária) **identifica a
mercadoria** no catálogo de segmentos do Convênio; ele não define tributação.
Quem define é o perfil fiscal (CSOSN + CFOP). A lei manda informar o CEST de
todo item listado nos Anexos II a XXVI, com ou sem ST (Conv. 142/2018, cl. 20ª,
I; cl. 3ª para o Simples Nacional; RICMS/PR, Anexo X, art. 1º).

Este módulo não tem lista. Ele lê ``data/cest.tsv`` (Anexos II a XXVI do Conv.
ICMS 142/2018, do CONFAZ) e ``data/ncm.tsv`` (nomenclatura do Siscomex). Quem lê
as fontes é ``official_sources``; quem grava é ``scripts/build_fiscal_tables.py``.
A norma, o ato e a data da leitura estão em ``data/sources.json``. Produto novo
não pede mudança aqui.

Tudo é **aviso**, nunca bloqueio: quem classifica é a nota de compra e o
contador. Cada redação traz a vigência, então uma mudança publicada com data
futura só vale no dia dela. A tabela carrega no primeiro uso e fica em memória;
a NCM pode vir de uma leitura mais nova, que entrou sem deploy (``table_versions``).
"""

from __future__ import annotations

import json
import re
from datetime import date
from functools import lru_cache
from importlib.resources import files
from typing import NamedTuple

from django.db import DatabaseError
from django.utils import timezone


class CestEntry(NamedTuple):
    """Uma redação de um CEST no Anexo. As datas são ISO; vazia = sem limite."""

    cest: str
    annex: str
    item: str
    ncm: str  # os prefixos de NCM que o Anexo lista, separados por espaço
    valid_from: str
    valid_until: str
    status: str  # "in_force" ou "revoked"
    description: str


class NcmEntry(NamedTuple):
    """Uma redação de um código da NCM, de capítulo (2 dígitos) a subitem (8)."""

    ncm: str
    valid_from: str
    valid_until: str
    description: str


@lru_cache(maxsize=1)
def table_sources() -> dict[str, dict]:
    """De onde veio cada tabela do pacote (``cest``, ``ncm``): norma, fonte, ato, datas e digest."""
    return json.loads((files("shopman.fiscalman") / "data" / "sources.json").read_text(encoding="utf-8"))


def shipped_table(name: str) -> str:
    """O texto da tabela que veio no pacote."""
    return (files("shopman.fiscalman") / "data" / f"{name}.tsv").read_text(encoding="utf-8")


def _load(text: str, entry: type) -> dict[str, tuple]:
    table: dict[str, tuple] = {}
    for line in text.splitlines()[1:]:
        row = entry(*line.split("\t"))
        table[row[0]] = (*table.get(row[0], ()), row)
    return table


@lru_cache(maxsize=1)
def _cest_table() -> dict[str, tuple[CestEntry, ...]]:
    return _load(shipped_table("cest"), CestEntry)


@lru_cache(maxsize=2)  # a que vale e a do pacote
def _ncm_version(pk: int | None) -> dict[str, tuple[NcmEntry, ...]]:
    from .table_versions import content

    return _load(shipped_table("ncm") if pk is None else content(pk), NcmEntry)


def _ncm_table() -> dict[str, tuple[NcmEntry, ...]]:
    """A NCM que vale agora: a que chegou sem deploy, ou a do pacote."""
    from .table_versions import active_ncm_pk

    try:
        return _ncm_version(active_ncm_pk())
    except DatabaseError:  # aviso de cadastro nunca derruba quem o pede
        return _ncm_version(None)


@lru_cache(maxsize=1)
def table_sources() -> dict[str, dict]:
    """De onde veio cada tabela do pacote (``cest``, ``ncm``): norma, fonte, ato, datas e digest."""
    return json.loads((files("shopman.fiscalman") / "data" / "sources.json").read_text(encoding="utf-8"))


def table_checked_on(name: str) -> date:
    """O último dia em que alguém conferiu a tabela com a fonte, tenha ela mudado ou não."""
    source = table_sources()[name]
    return date.fromisoformat(source.get("checked_on") or source["read_on"])


def _digits(code: str) -> str:
    return "".join(ch for ch in code if ch.isdigit())


def _day(on: date | None) -> str:
    return (on or timezone.localdate()).isoformat()


def _on(versions: tuple, day: str):
    """A redação que vale no dia; ``None`` se nenhuma vale."""
    return next((v for v in versions if v.valid_from <= day and (not v.valid_until or day <= v.valid_until)), None)


def _br(iso: str) -> str:
    return "/".join(reversed(iso.split("-")))


def _out_of_force(versions: tuple, day: str) -> str:
    """Por que um código que está na tabela não vale no dia."""
    upcoming = next((v for v in versions if v.valid_from > day), None)
    if upcoming:
        return f"só vale a partir de {_br(upcoming.valid_from)}"
    return f"deixou de valer em {_br(versions[-1].valid_until)}"


def cest_entry(cest: str, on: date | None = None) -> CestEntry | None:
    """A redação do CEST no dia, inclusive a marca de revogado. ``None`` = não existe."""
    return _on(_cest_table().get(_digits(cest), ()), _day(on))


def cest_options(ncm: str, on: date | None = None) -> list[CestEntry]:
    """Os CEST em vigor que o Anexo lista para este NCM, com o texto oficial.

    Fica fora o residual sem NCM ("outros não relacionados neste anexo"), que
    caberia em qualquer produto. O Anexo XXVI (28.xxx) só serve a quem vende
    porta a porta: quem mostra a lista decide pelo ``annex``.
    """
    digits, day = _digits(ncm), _day(on)
    current = (_on(versions, day) for versions in _cest_table().values())
    return [entry for entry in current if entry and entry.status == "in_force" and _lists(entry, digits)]


def _lists(entry: CestEntry, ncm_digits: str) -> bool:
    for prefix in map(_digits, entry.ncm.split()):
        # O Anexo ainda cita NCM que a nomenclatura já dividiu (0210.99.00): vale para a subposição inteira.
        if prefix.endswith("00") and len(prefix) == 8 and prefix not in _ncm_table():
            prefix = prefix[:6]
        if ncm_digits.startswith(prefix):
            return True
    return False


def cest_ncm_warnings(ncm: str, cest: str, on: date | None = None) -> list[str]:
    """Avisos (nunca erros) de CEST que não vale ou não é deste NCM. Lista vazia = ok."""
    if not cest:
        return []
    versions = _cest_table().get(_digits(cest))
    if not versions:
        return [f"CEST {cest} não está nos Anexos II a XXVI do Conv. ICMS 142/2018: confira no Anexo."]
    entry = _on(versions, _day(on))
    if entry is None:
        return [f"CEST {cest} {_out_of_force(versions, _day(on))}: confira no Anexo do Conv. ICMS 142/2018."]
    if entry.status == "revoked":
        return [
            f"CEST {cest} foi revogado em {_br(entry.valid_from)} (era: {entry.description}). "
            f"Escolha outro no Anexo {entry.annex} do Conv. ICMS 142/2018."
        ]
    ncm_digits = _digits(ncm)
    if ncm_digits and entry.ncm and not _lists(entry, ncm_digits):
        listed = ", ".join(entry.ncm.split())
        return [f"CEST {cest} ({entry.description}) é do NCM {listed}; o produto está no NCM {ncm}."]
    return []


def ncm_description(ncm: str, on: date | None = None) -> str:
    """O texto oficial do NCM, do capítulo ao subitem. Vazio = o NCM não existe no dia."""
    digits, day = _digits(ncm), _day(on)
    if not _on(_ncm_table().get(digits, ()), day):
        return ""
    levels = (_on(_ncm_table().get(digits[:size], ()), day) for size in range(2, len(digits) + 1))
    texts = (re.sub(r"^[-\s]+|[\s:.]+$", "", level.description) for level in levels if level)
    return " › ".join(texts)


def ncm_warnings(ncm: str, on: date | None = None) -> list[str]:
    """Aviso (nunca erro) de NCM fora da nomenclatura em vigor. O formato é outra conferência."""
    if not re.fullmatch(r"\d{8}", ncm or ""):
        return []
    versions = _ncm_table().get(ncm)
    if not versions:
        return [f"NCM {ncm} não está na nomenclatura em vigor do Siscomex: confira na nota de compra."]
    if _on(versions, _day(on)) is None:
        return [f"NCM {ncm} {_out_of_force(versions, _day(on))}: confira na nota de compra."]
    return []
