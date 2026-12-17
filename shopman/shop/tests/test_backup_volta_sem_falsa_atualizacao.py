"""Aceite DEV-2026-1404 (#5464): o mesmo arquivo do cofre volta sem "atualizada" falsa.

Medido no ensaio do l73 (17/12/2026, cópia do alpha): ``export_backup`` seguido de
``import_backup`` (dry-run) do MESMO arquivo contava 229 de-paras, 7 promoções e 87
versões de ficha como "atualizada" sem nada ter mudado. A causa é uma só: a data e
hora saía no arquivo sem os microssegundos (``confirmed_at``, ``valid_from``,
``published_at``), e a volta comparava o valor cortado com o do banco. No dia D, a
diferença falsa esconde a verdadeira na prévia do que muda.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path

from django.core.management import call_command
from django.db.models import DateTimeField

from shopman.backstage.models import ProductAlias
from shopman.shop.backup import registry
from shopman.shop.models import Promotion
from shopman.shop.tests import test_backup as cofre

#: As fixtures do cofre: o recorte curado e o livro de receitas com duas versões.
curated = cofre.curated
recipe_book = cofre.recipe_book

#: O instante do banco de verdade: com microssegundos, como o ``timezone.now()`` grava.
INSTANTE = datetime(2026, 12, 17, 13, 26, 4, 217824, tzinfo=UTC)

LINHA = re.compile(
    r"^\s+(?P<aba>\w+): (?P<nova>\d+) nova\(s\), (?P<atualizada>\d+) atualizada\(s\), "
    r"(?P<igual>\d+) sem mudança, (?P<erro>\d+) com erro$",
    re.MULTILINE,
)


def _com_microssegundos() -> None:
    """Toda data e hora gravável de toda aba importável passa a ter microssegundos.

    Um dia a mais por campo, na ordem do modelo: ``valid_from`` antes de ``valid_until``."""
    for entry in registry.entries():
        if entry.read_only:
            continue
        model = entry.resource_class._meta.model
        campos = [
            f.name for f in model._meta.concrete_fields
            if isinstance(f, DateTimeField) and not (f.auto_now or f.auto_now_add)
        ]
        if campos:
            model.objects.update(**{nome: INSTANTE + timedelta(days=n) for n, nome in enumerate(campos)})


def _arquivo(tmp_path: Path) -> Path:
    call_command("export_backup", "--out", str(tmp_path), stdout=StringIO())
    (path,) = tmp_path.glob("backup-*.xlsx")
    return path


def _relatorio(path: Path, *extra: str) -> dict[str, dict[str, int]]:
    out = StringIO()
    call_command("import_backup", str(path), *extra, stdout=out)
    return {m["aba"]: {k: int(v) for k, v in m.groupdict().items() if k != "aba"} for m in LINHA.finditer(out.getvalue())}


def _dados(curated, recipe_book) -> None:
    product = curated["product"]
    ProductAlias.objects.create(
        source="ifood", external_sku="X-PAO", external_name="Pão do iFood", product=product,
        status="confirmed", confirmed_at=INSTANTE,
    )
    Promotion.objects.get(ref="promo-teste").channels.add(curated["channel"])
    _com_microssegundos()


def test_o_mesmo_arquivo_volta_sem_linha_atualizada_em_aba_nenhuma(curated, recipe_book, tmp_path):
    _dados(curated, recipe_book)

    relatorio = _relatorio(_arquivo(tmp_path))

    for aba in ("product_aliases", "promotions", "recipe_versions"):
        linhas = relatorio[aba]["igual"] + relatorio[aba]["atualizada"]
        assert linhas >= 1, f"{aba}: a prova precisa de linha nesta aba ({relatorio[aba]})"
    mudou = {aba: linha for aba, linha in relatorio.items() if linha["atualizada"] or linha["nova"] or linha["erro"]}
    assert mudou == {}, f"o mesmo arquivo de volta não muda nada: {mudou}"


def test_a_data_e_hora_restaurada_e_a_mesma_do_banco(curated, recipe_book, tmp_path):
    _dados(curated, recipe_book)
    path = _arquivo(tmp_path)
    ProductAlias.objects.filter(external_sku="X-PAO").delete()

    _relatorio(path, "--apply")

    assert ProductAlias.objects.get(external_sku="X-PAO").confirmed_at == INSTANTE
