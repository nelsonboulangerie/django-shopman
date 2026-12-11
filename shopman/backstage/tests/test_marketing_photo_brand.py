"""Sem foto, a revisão mostra a marca da loja e o erro de imagem oferece Tirar foto (#2444, MKT-09).

A decisão do dono em #2444 (a) é de apresentação: o cartão da revisão deixa de mostrar só
"Sem foto" e passa a ocupar o lugar com o nome curto da casa; na revisão, o erro de imagem
oferece o gesto que resolve ali. O teste lê as duas superfícies; no main de antes os
marcadores e o gesto não existem.
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CARD = "surfaces/marketing-nuxt/app/components/AnnouncementCard.vue"
PREVIEW = "surfaces/marketing-nuxt/app/components/AnnouncementPreview.vue"


def _source(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def test_review_shows_the_shop_brand_where_the_photo_is_missing():
    source = _source(CARD)

    assert "data-review-brand" in source
    assert "Sem foto do produto" in source
    assert "brandName" in source
    assert "Tirar foto" in source
    page = _source("surfaces/marketing-nuxt/app/pages/announcements/[id].vue")
    board = _source("surfaces/marketing-nuxt/app/components/MarketingBoard.vue")
    assert "const { prefix: shopBrand } = useOperatorAppName();" in page
    assert "const { prefix: shopBrand } = useOperatorAppName();" in board
    assert ':brand-name="shopBrand"' in page
    assert ':brand-name="shopBrand"' in board


def test_preview_shows_the_brand_inside_the_post_and_retake_wins():
    source = _source(PREVIEW)

    assert "data-preview-brand" in source
    assert 'emit("retake")' in source
    # O erro de imagem se resolve na revisão: tirar foto vem antes de repetir.
    assert source.index("props.retakeable") < source.index("current?.retryable")
    assert "retakeable" in _source(CARD)
    assert '@retake="camera.open()"' in _source(CARD)
