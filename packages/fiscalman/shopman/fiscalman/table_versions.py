"""A tabela oficial que vale agora: a do pacote, ou uma leitura mais nova que chegou sem deploy.

Quem baixa é o orquestrador; aqui entra o texto baixado. :func:`ingest_ncm` e :func:`ingest_cest` leem cada uma a sua
fonte; a comparação com a que vale e a decisão são uma só:

- igual: nada muda;
- diferença do tamanho que a norma costuma ter: a versão entra e passa a valer;
- diferença grande demais: a versão fica retida, a vigente continua, e quem chamou avisa alguém.

A NCM medida em 24/12/2026: depois da republicação de abril de 2022, a maior mudança num dia foi de 61 das 15.157
linhas (0,4%). O limite é 1%, ou 60 códigos que somem; a revisão do Sistema Harmonizado, que muda milhares, para e
espera uma pessoa, e entra pelo pacote. No CEST, a maior foi de 36 dos 1.054 códigos (3,4%): o limite é 4%, e nenhum
código some sem uma pessoa, porque o CONFAZ revoga sem apagar a linha.

Código que uma pessoa pôs em uso (:func:`reactivate`) não é trocado pela mesma leitura que ela recusou.
"""

from __future__ import annotations

import hashlib
import logging
import time
from dataclasses import dataclass, field
from datetime import date

from django.db import DatabaseError, transaction
from django.utils import timezone

from .models import FiscalTableVersion
from .official_sources import CEST_URL, NCM_URL, read_ncm, read_published_cest, to_tsv

logger = logging.getLogger(__name__)

NCM, CEST = FiscalTableVersion.Table.NCM, FiscalTableVersion.Table.CEST
Status = FiscalTableVersion.Status

#: Quanto pode mudar sem uma pessoa: a fração das linhas, e quantos códigos podem sumir.
LIMITS = {NCM: (0.01, 60), CEST: (0.04, 0)}
#: De quanto em quanto tempo cada processo pergunta ao banco qual versão vale: é o prazo da troca sem reiniciar.
REFRESH_SECONDS = 60


@dataclass(frozen=True)
class Ingested:
    """O que a leitura virou: ``same``, ``applied``, ``suspect``, ``refused`` (uma pessoa já voltou atrás dela) ou
    ``older`` (é anterior à que vale, e por isso não concorre). ``read_on`` é o dia em que a fonte foi lida."""

    outcome: str
    read_on: date
    version: FiscalTableVersion | None = None
    changes: dict[str, list[str]] = field(default_factory=dict)


@dataclass
class _Active:
    """Qual versão vale, lembrada por processo."""

    pk: int | None = None
    asked_at: float | None = None


_active: dict[str, _Active] = {}


def forget() -> None:
    """Faz a próxima leitura perguntar de novo ao banco."""
    for remembered in _active.values():
        remembered.asked_at = None


def _shipped_on(table: str) -> date:
    from .cest_table import table_sources

    return date.fromisoformat(table_sources()[table]["read_on"])


def current_version(table: str) -> FiscalTableVersion | None:
    """A versão que vale no lugar da do pacote; ``None`` = vale a do pacote (não há outra, ou ele é mais novo).

    É a única regra: a leitura do aviso, a ingestão, a reativação e as telas perguntam aqui. ``status`` sozinho não
    responde, porque a linha em uso pode ter perdido para um pacote mais novo."""
    version = FiscalTableVersion.objects.defer("content").filter(table=table, status=Status.CURRENT).first()
    return version if version and version.activated_on >= _shipped_on(table) else None


def in_use_since(table: str) -> date:
    """O dia da tabela que vale: o da leitura, o da escolha da pessoa ou o da leitura do pacote."""
    version = current_version(table)
    return version.activated_on if version else _shipped_on(table)


def last_read_on(table: str) -> date:
    """O dia em que a tabela que vale foi lida ou conferida na fonte."""
    from .cest_table import table_checked_on

    version = current_version(table)
    return version.read_on if version else table_checked_on(table)


def active_pk(table: str) -> int | None:
    """O ``pk`` da versão que vale; ``None`` = a do pacote. Pergunta ao banco no máximo uma vez por minuto."""
    now, known = time.monotonic(), _active.setdefault(table, _Active())
    if known.asked_at is None or now - known.asked_at >= REFRESH_SECONDS:
        known.asked_at = now
        try:
            version = current_version(table)
        except DatabaseError:  # aviso de cadastro nunca derruba quem o pede: segue a última que se soube
            logger.warning("fiscalman.table_versions.current_unreadable", exc_info=True)
        else:
            known.pk = version.pk if version else None
    return known.pk


def content(pk: int) -> str:
    return FiscalTableVersion.objects.values_list("content", flat=True).get(pk=pk)


def _by_code(tsv: str) -> dict[str, list[str]]:
    table: dict[str, list[str]] = {}
    for line in tsv.splitlines()[1:]:
        table.setdefault(line.split("\t", 1)[0], []).append(line)
    return table


def compare(before: str, after: str) -> dict[str, list[str]]:
    """Os códigos novos (``added``), os que sumiram (``gone``) e os que mudaram de texto ou de vigência (``changed``)."""
    old, new = _by_code(before), _by_code(after)
    return {
        "added": sorted(new.keys() - old.keys()),
        "gone": sorted(old.keys() - new.keys()),
        "changed": sorted(code for code in old.keys() & new.keys() if old[code] != new[code]),
    }


def _too_big(table: str, changes: dict[str, list[str]], size: int) -> bool:
    share, gone = LIMITS[table]
    return len(changes["gone"]) > gone or sum(map(len, changes.values())) > size * share


def ingest_ncm(raw: str, today: date) -> Ingested:
    """Lê o JSON do Siscomex e decide se ele passa a valer. O que não se lê levanta ``official_sources.Suspicious``."""
    rows, act = read_ncm(raw, today.isoformat())
    return _ingest(NCM, rows, act, NCM_URL, today)


def ingest_cest(raw: str, today: date) -> Ingested:
    """O mesmo com o CEST. O dia da leitura é o em que a máquina no Brasil leu o CONFAZ, e não o de hoje."""
    rows, act, checked_on = read_published_cest(raw, today.isoformat())
    return _ingest(CEST, rows, act, CEST_URL, date.fromisoformat(checked_on))


def _ingest(table: str, rows: list, act: str, url: str, read_on: date) -> Ingested:
    from .cest_table import shipped_table

    after = to_tsv(rows)
    digest = hashlib.sha256(after.encode()).hexdigest()
    with transaction.atomic():
        # A trava é na linha em uso; sem linha, a restrição de uma só em uso por tabela decide.
        list(FiscalTableVersion.objects.select_for_update().filter(table=table, status=Status.CURRENT).values_list("pk"))
        now = current_version(table)
        if read_on < in_use_since(table):
            return Ingested("older", read_on, now)
        before = content(now.pk) if now else shipped_table(table)
        changes = compare(before, after)
        if not any(changes.values()):
            return Ingested("same", read_on, now)
        known = FiscalTableVersion.objects.defer("content").filter(table=table, sha256=digest).first()
        if known and known.status == Status.SUSPECT:
            return Ingested("suspect", read_on, known, changes)
        if known and now and now.activated_by:
            return Ingested("refused", read_on, known, changes)
        suspect = _too_big(table, changes, len(rows))
        # A versão já conhecida guarda a primeira leitura e a diferença de então: o que foi escrito não se reescreve.
        version = known or FiscalTableVersion(
            table=table, act=act[:200], source_url=url, sha256=digest, content=after, read_on=read_on, changes=changes)
        if suspect:
            version.status = Status.SUSPECT
            version.save()
            return Ingested("suspect", read_on, version, changes)
        _put_in_use(version, by="", on=read_on)
    return Ingested("applied", read_on, version, changes)


def reactivate(version: FiscalTableVersion, *, by: str) -> FiscalTableVersion:
    """Uma pessoa põe em uso outra versão, inclusive a retida. Fica dito quem foi; a que valia fica guardada."""
    if not by:
        raise ValueError("reativar pede quem reativou")
    with transaction.atomic():
        version = FiscalTableVersion.objects.select_for_update().get(pk=version.pk)
        if version != current_version(version.table):  # a marcada em uso pode ter perdido para um pacote mais novo
            _put_in_use(version, by=by, on=max(timezone.localdate(), _shipped_on(version.table)))
    return version


def _put_in_use(version: FiscalTableVersion, *, by: str, on: date) -> None:
    """``on``: o dia da leitura, ou o da escolha da pessoa. É ele que se compara com a data do pacote."""
    FiscalTableVersion.objects.filter(table=version.table, status=Status.CURRENT).update(status=Status.REPLACED)
    version.status, version.activated_on, version.activated_by = Status.CURRENT, on, by
    version.save()
    logger.info("fiscalman.table_versions.in_use", extra={"table": version.table, "sha256": version.sha256, "by": by})
    transaction.on_commit(forget)
