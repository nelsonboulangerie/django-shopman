"""A etiqueta da balança no PDV (#2401): o formato é da LOJA, não do código.

O PDV lê o EAN-13 de prefixo 2 na tela (``presentation/scaleLabel.ts``) com o
formato que a projection entrega. Aqui: o padrão sem configuração, a loja mudando
o tamanho dos campos, a tabela código da balança → SKU, e a chave errada que não
pode fazer o PDV ler o valor no lugar do código.
"""

from __future__ import annotations

import pytest

from shopman.shop.models import Shop
from shopman.shop.services import weighed_sale

pytestmark = pytest.mark.django_db


def _loja(scale_label) -> None:
    shop = Shop.objects.first() or Shop.objects.create(name="Test Shop", brand_name="Test")
    shop.defaults = {**(shop.defaults or {}), "pos": {"scale_label": scale_label}}
    shop.save(update_fields=["defaults"])


def test_sem_configuracao_vale_o_formato_mais_comum():
    _loja(None)
    assert weighed_sale.scale_label_format() == {"code_digits": 4, "value_digits": 6, "codes": {}}


def test_a_loja_escolhe_o_tamanho_dos_campos_e_liga_o_codigo_ao_produto():
    _loja({"code_digits": 6, "value_digits": 5, "codes": {"0012": "QUEIJO-VT", 13: "BRIE"}})
    assert weighed_sale.scale_label_format() == {
        "code_digits": 6,
        "value_digits": 5,
        # "0012" e 12 são o mesmo código da balança; a chave sai sem zeros à esquerda.
        "codes": {"12": "QUEIJO-VT", "13": "BRIE"},
    }


@pytest.mark.parametrize(
    "bad",
    [
        {"code_digits": 3},
        {"code_digits": "4"},
        {"value_digits": 7},
        # 6 + 6 não cabem nos 11 dígitos entre o 2 e o verificador.
        {"code_digits": 6, "value_digits": 6},
    ],
)
def test_tamanho_fora_da_faixa_cai_no_padrao(bad):
    _loja({**bad, "codes": {"12": "QUEIJO-VT"}})
    fmt = weighed_sale.scale_label_format()
    assert (fmt["code_digits"], fmt["value_digits"]) == (4, 6)
    assert fmt["codes"] == {"12": "QUEIJO-VT"}


def test_codigo_que_nao_e_numero_ou_sku_vazio_fica_de_fora():
    _loja({"codes": {"ABC": "QUEIJO-VT", "²": "QUEIJO-VT", "14": "", "15": None, "16": " BRIE "}})
    assert weighed_sale.scale_label_format()["codes"] == {"16": "BRIE"}
