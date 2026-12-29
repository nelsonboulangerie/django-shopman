"""A cópia permanente de cada versão legal traz a novidade que fez aquela versão nascer."""

from __future__ import annotations

from pathlib import Path

import pytest

from shopman.storefront.presentation.legal import legal_archive_path, order_legal_snapshot

PUBLIC = Path(__file__).resolve().parents[3] / "surfaces/storefront-nuxt/public"

#: (versão, documento, trecho novo). Arquivou versão nova? Acrescente a linha dela.
NEWS = (
    ("2026-11-24", "terms", "retemos até 40% do valor"),
    ("2026-12-28", "privacy", "ViaCEP"),
)


@pytest.mark.parametrize(("version", "kind", "news"), NEWS)
def test_versao_publicada_esta_guardada_com_a_sua_novidade(version, kind, news):
    assert order_legal_snapshot(version)["archived"] is True, version
    page = " ".join((PUBLIC / legal_archive_path(kind, version).lstrip("/")).read_text(encoding="utf-8").split())
    assert news in page
