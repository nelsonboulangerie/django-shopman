"""A peça que entra na vitrine enquanto o dia é contado não fecha contada em zero."""

from __future__ import annotations

import pytest

from shopman.backstage.models import DayClosing

from .test_dia_sem_nada_a_contar_fecha import _fecha, _pao_na_vitrine
from .test_massa_vai_para_o_estoque import PAO, _fazer, casa  # noqa: F401
from .test_vencido_da_casa_no_fechamento import FECHAMENTO, _tela, gerente  # noqa: F401

pytestmark = pytest.mark.django_db


def _outro_pao(casa) -> str:  # noqa: F811
    """Outro pão da casa, com ficha, que a Produção finaliza depois que a tela abriu."""
    from shopman.craftsman.models import Recipe
    from shopman.offerman.models import Product
    from shopman.stockman import Position, stock

    produto = Product.objects.create(sku="BAGUETE-TARDE", name="Baguete da tarde", shelf_life_days=1)
    Recipe.objects.create(ref="baguete-tarde", name=produto.name, output_sku=produto.sku, batch_size=10, is_active=True)
    vitrine = Position.objects.filter(is_saleable=True).first()
    stock.receive(quantity=10, sku=produto.sku, position=vitrine, reason="fornada da tarde")
    return produto.sku


def test_a_peca_que_entrou_depois_da_tela_pede_a_contagem(client, gerente, casa):  # noqa: F811
    _pao_na_vitrine(casa)
    contado = {item["sku"]: "3" for item in _tela(client)["items"]}
    novo = _outro_pao(casa)

    resposta = _fecha(client, {"quantities": contado})

    assert resposta.status_code == 400, "o dia fechou com a peça nova contada em zero"
    assert "Baguete da tarde" in resposta.json()["detail"], "a recusa diz qual item falta"
    assert not DayClosing.objects.exists()

    assert _fecha(client, {"quantities": {**contado, novo: "10"}}).status_code == 200
    registrado = {row["sku"]: row["qty_reported"] for row in DayClosing.objects.get().data["items"]}
    assert registrado == {PAO: 3, novo: 10}


def test_vitrine_vazia_se_responde_com_zero(client, gerente, casa):  # noqa: F811
    _pao_na_vitrine(casa)
    assert _fecha(client, {"quantities": {PAO: "0"}}).status_code == 200
    assert DayClosing.objects.get().data["items"][0]["qty_reported"] == 0
