"""O cofre leva as coleções de ida e volta.

Medido na cópia do alpha em 17/12/2026 (DEV-2026-1401): ``export_backup`` seguido
de ``import_backup`` do MESMO arquivo recusava as 9 coleções, e com elas o
arquivo inteiro. A exportação ordena pais antes de filhos; a ordenação morava no
``get_queryset`` e devolvia lista, e o import procura cada linha nesse mesmo
``get_queryset``.
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path

from django.core.management import call_command
from shopman.offerman.models import Collection


def _export_xlsx(tmp_path: Path) -> Path:
    call_command("export_backup", "--out", str(tmp_path), "--only", "collections", stdout=StringIO())
    (path,) = tmp_path.glob("backup-*.xlsx")
    return path


def _import(path: Path, *extra: str) -> str:
    out = StringIO()
    try:
        call_command("import_backup", str(path), "--only", "collections", *extra, stdout=out)
    except Exception as exc:  # o relatório por aba já saiu no stdout; o erro só fecha o arquivo
        out.write(f"\nRECUSOU: {exc}")
    return out.getvalue()


def test_o_arquivo_exportado_volta_sem_recusar_colecao(db, tmp_path):
    paes = Collection.objects.create(ref="paes", name="Pães")
    Collection.objects.create(ref="rusticos", name="Rústicos", parent=paes)
    path = _export_xlsx(tmp_path)

    relatorio = _import(path)

    assert "RECUSOU" not in relatorio
    assert "collections: 0 nova(s), 0 atualizada(s), 2 sem mudança, 0 com erro" in relatorio


def test_colecao_apagada_volta_com_o_pai(db, tmp_path):
    paes = Collection.objects.create(ref="paes", name="Pães")
    Collection.objects.create(ref="rusticos", name="Rústicos", parent=paes)
    path = _export_xlsx(tmp_path)
    Collection.objects.filter(ref="rusticos").delete()

    relatorio = _import(path, "--apply")

    assert "RECUSOU" not in relatorio
    assert Collection.objects.filter(ref="rusticos", parent__ref="paes").exists()
