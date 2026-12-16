"""O gerente liga o código da balança ao produto pela ficha do produto (#5251).

A balança etiquetadora imprime o código do produto no cadastro DELA, e o PDV só lê a
etiqueta se ``Shop.defaults.pos.scale_label.codes`` ligar esse código ao SKU. Antes,
a tabela só se escrevia por seed ou shell, e toda etiqueta era recusada com "não
está ligado a nenhum produto". Aqui, pela tela de verdade (o POST do Admin):

- o gerente (só ``change_product``, sem editar a loja) liga o código na ficha do
  produto vendido por peso, e o leitor do PDV passa a achá-lo;
- a mudança entra no histórico da loja com o motivo e com quem mudou;
- recusa, dizendo o que fazer: código que não cabe na etiqueta, produto que não é
  vendido por peso, código que já é de outro produto e mudança sem motivo;
- o tamanho dos campos da etiqueta se escolhe na página PDV e alertas, sem largar
  código ligado que não caberia.
"""

from __future__ import annotations

import json

import pytest
from django.contrib.auth.models import Permission, User
from django.test import Client
from shopman.offerman.models import Product

from shopman.shop.models import Shop
from shopman.shop.services import weighed_sale

pytestmark = pytest.mark.django_db


@pytest.fixture
def loja():
    return Shop.objects.create(name="Loja", brand_name="Loja")


def _gerente() -> Client:
    """Como o grupo Gerente do descritor: edita produto, só vê a loja."""
    user = User.objects.create_user("joyce", is_staff=True)
    user.user_permissions.add(
        *Permission.objects.filter(
            content_type__app_label="offerman",
            codename__in=("view_product", "change_product"),
        ),
        *Permission.objects.filter(content_type__app_label="shop", codename__in=("view_shop", "view_shoppos")),
    )
    client = Client()
    client.force_login(user)
    return client


def _dono() -> Client:
    client = Client()
    client.force_login(User.objects.create_superuser("dono", "dono@example.com", "senha-local"))
    return client


def _queijo(unit: str = "kg") -> Product:
    return Product.objects.create(sku="QUEIJO-VT", name="Queijo Vitória", unit=unit, base_price_q=8990)


def _url(product: Product) -> str:
    return f"/admin/offerman/product/{product.pk}/change/"


def _form_data(response) -> dict:
    """O POST que o navegador mandaria: o form do jeito que a tela o mostrou."""
    data: dict = {}
    forms = [response.context["adminform"].form]
    for inline in response.context["inline_admin_formsets"]:
        forms.append(inline.formset.management_form)
        forms.extend(inline.formset.forms)
    for form in forms:
        for name in form.fields:
            value = form[name].value()
            if value is None or value is False:
                continue
            if value is True:
                value = "on"
            if isinstance(value, (list, tuple)) and not value:
                continue  # etiquetas (taggit) vazias: o navegador não manda nada
            if isinstance(value, (dict, list)):
                value = json.dumps(value)
            data[form.add_prefix(name)] = value
    return data


def _post(client: Client, product: Product, **campos):
    tela = client.get(_url(product))
    assert tela.status_code == 200
    data = _form_data(tela)
    data.update(campos)
    return client.post(_url(product), data)


def _salvar(client: Client, product: Product, **campos) -> None:
    resposta = _post(client, product, **campos)
    if resposta.status_code != 302 and resposta.context:
        pytest.fail(f"o Admin recusou: {resposta.context['adminform'].form.errors}")
    assert resposta.status_code == 302


def _recusa(client: Client, product: Product, campo: str = "scale_code", **campos) -> str:
    resposta = _post(client, product, **campos)
    assert resposta.status_code == 200, "o Admin aceitou o que devia recusar"
    erros = resposta.context["adminform"].form.errors
    assert campo in erros, erros
    return " ".join(erros[campo])


def _codigos(loja: Shop, codes: dict, **formato) -> None:
    loja.defaults = {"pos": {"scale_label": {**formato, "codes": codes}}}
    loja.save(update_fields=["defaults"])


def test_o_gerente_liga_o_codigo_na_ficha_e_o_pdv_passa_a_ler_a_etiqueta(loja):
    queijo = _queijo()
    gerente = _gerente()

    tela = gerente.get(_url(queijo))
    assert "Código na balança" in tela.content.decode()

    _salvar(gerente, queijo, scale_code="0012", scale_code_reason="Balança nova no balcão")

    assert weighed_sale.scale_label_format()["codes"] == {"12": "QUEIJO-VT"}
    ultimo = Shop.history.order_by("-history_id").first()
    assert ultimo.history_change_reason == "Balança nova no balcão"
    assert ultimo.history_user.username == "joyce"
    # A ficha relê o código ligado.
    assert gerente.get(_url(queijo)).context["adminform"].form["scale_code"].value() == "12"


def test_trocar_o_codigo_tira_o_antigo_e_apagar_desliga(loja):
    queijo = _queijo()
    Product.objects.create(sku="BRIE", name="Brie", unit="kg", base_price_q=12990)
    _codigos(loja, {"12": "QUEIJO-VT", "13": "BRIE"})
    dono = _dono()

    _salvar(dono, queijo, scale_code="14", scale_code_reason="Recadastro da balança")
    assert weighed_sale.scale_label_format()["codes"] == {"13": "BRIE", "14": "QUEIJO-VT"}

    _salvar(dono, queijo, scale_code="", scale_code_reason="Queijo saiu da balança")
    assert weighed_sale.scale_label_format()["codes"] == {"13": "BRIE"}


def test_codigo_que_nao_cabe_na_etiqueta_e_recusado_e_diz_o_que_fazer(loja):
    queijo = _queijo()

    erro = _recusa(_dono(), queijo, scale_code="12345", scale_code_reason="Balança nova")

    assert "tem lugar para 4" in erro
    assert "aumente o tamanho do código" in erro
    assert weighed_sale.scale_label_format()["codes"] == {}


def test_produto_que_nao_e_vendido_por_peso_e_recusado(loja):
    pao = Product.objects.create(sku="PAO", name="Pão francês", unit="un", base_price_q=100)

    erro = _recusa(_dono(), pao, scale_code="12", scale_code_reason="Balança nova")

    assert "Só produto vendido por peso" in erro
    assert "Ponha a unidade em kg" in erro
    assert weighed_sale.scale_label_format()["codes"] == {}


def test_codigo_de_outro_produto_e_recusado_e_aponta_o_dono_do_codigo(loja):
    queijo = _queijo()
    Product.objects.create(sku="BRIE", name="Brie", unit="kg", base_price_q=12990)
    _codigos(loja, {"12": "BRIE"})

    erro = _recusa(_dono(), queijo, scale_code="012", scale_code_reason="Balança nova")

    assert "já é de Brie (BRIE)" in erro
    assert "Cada código liga um produto só" in erro
    assert weighed_sale.scale_label_format()["codes"] == {"12": "BRIE"}


def test_mudar_o_codigo_sem_motivo_e_recusado(loja):
    queijo = _queijo()

    erro = _recusa(_dono(), queijo, campo="scale_code_reason", scale_code="12", scale_code_reason="")

    assert "histórico" in erro
    assert weighed_sale.scale_label_format()["codes"] == {}


def test_salvar_a_ficha_sem_mexer_no_codigo_nao_pede_motivo_nem_mexe_na_tabela(loja):
    queijo = _queijo()
    _codigos(loja, {"12": "QUEIJO-VT"})
    antes = Shop.history.count()

    _salvar(_dono(), queijo, name="Queijo Vitória curado")

    assert weighed_sale.scale_label_format()["codes"] == {"12": "QUEIJO-VT"}
    assert Shop.history.count() == antes


def _pdv(client: Client, loja: Shop, **campos):
    url = f"/admin/shop/shoppos/{loja.pk}/change/"
    tela = client.get(url)
    assert tela.status_code == 200
    data = _form_data(tela)
    data.update(campos, history_change_reason="Balança etiquetadora nova")
    return client.post(url, data)


def test_a_pagina_pdv_escolhe_o_tamanho_dos_campos_sem_perder_os_codigos(loja):
    _queijo()
    _codigos(loja, {"12": "QUEIJO-VT"})
    dono = _dono()

    tela = dono.get(f"/admin/shop/shoppos/{loja.pk}/change/").content.decode()
    assert "12: Queijo Vitória (QUEIJO-VT)" in tela

    resposta = _pdv(dono, loja, defaults_pos_scale_code_digits="5", defaults_pos_scale_value_digits="6")

    assert resposta.status_code == 302
    assert weighed_sale.scale_label_format() == {
        "code_digits": 5,
        "value_digits": 6,
        "codes": {"12": "QUEIJO-VT"},
    }


def test_a_pagina_pdv_recusa_tamanho_que_largaria_um_codigo_ligado(loja):
    _queijo()
    _codigos(loja, {"12345": "QUEIJO-VT"}, code_digits=5)

    resposta = _pdv(_dono(), loja, defaults_pos_scale_code_digits="4", defaults_pos_scale_value_digits="6")

    assert resposta.status_code == 200, "o Admin aceitou o que devia recusar"
    erro = " ".join(resposta.context["adminform"].form.errors["defaults_pos_scale_code_digits"])
    assert "12345 de Queijo Vitória (QUEIJO-VT)" in erro
    assert "Mude o código na ficha de cada produto" in erro
    assert weighed_sale.scale_label_format()["code_digits"] == 5


def test_a_pagina_pdv_recusa_campos_que_nao_cabem_na_etiqueta(loja):
    resposta = _pdv(_dono(), loja, defaults_pos_scale_code_digits="6", defaults_pos_scale_value_digits="6")

    assert resposta.status_code == 200, "o Admin aceitou o que devia recusar"
    erro = " ".join(resposta.context["adminform"].form.errors["defaults_pos_scale_value_digits"])
    assert "somam no máximo 11" in erro
    assert "Diminua um dos dois" in erro


def test_trocar_o_sku_leva_o_codigo_junto_e_apagar_na_troca_desliga(loja):
    queijo = _queijo()
    _codigos(loja, {"12": "QUEIJO-VT"})
    dono = _dono()

    _salvar(dono, queijo, sku="QUEIJO-VITORIA")
    assert weighed_sale.scale_label_format()["codes"] == {"12": "QUEIJO-VITORIA"}
    assert Shop.history.order_by("-history_id").first().history_change_reason == (
        "O SKU QUEIJO-VT passou a ser QUEIJO-VITORIA."
    )

    queijo.refresh_from_db()
    _salvar(dono, queijo, sku="QUEIJO-NOVO", scale_code="", scale_code_reason="Corrigi o SKU")
    assert weighed_sale.scale_label_format()["codes"] == {}


def test_codigo_ligado_por_outro_no_meio_da_gravacao_vira_recusa_sem_salvar_nada(loja, monkeypatch):
    """Dois gerentes, o mesmo código: o segundo passou pela conferência antes do primeiro gravar.

    A conferência é trocada por uma que não vê o outro (o retrato da corrida); a gravação,
    que confere de novo com a loja travada, acha o código tomado.
    """
    from django.contrib.messages import get_messages

    Product.objects.create(sku="BRIE", name="Brie", unit="kg", base_price_q=12990)
    queijo = _queijo()
    _codigos(loja, {"12": "BRIE"})
    dono = _dono()
    data = _form_data(dono.get(_url(queijo)))
    data.update(name="Queijo renomeado", scale_code="12", scale_code_reason="Balança nova")
    monkeypatch.setattr(weighed_sale, "check_scale_code", lambda sku, raw, **kw: str(int(raw)) if raw else "", raising=False)

    resposta = dono.post(_url(queijo), data)

    assert resposta.status_code == 302
    assert resposta["Location"] == _url(queijo)
    assert weighed_sale.scale_label_format()["codes"] == {"12": "BRIE"}
    assert Product.objects.get(pk=queijo.pk).name == "Queijo Vitória"
    textos = [str(m) for m in get_messages(resposta.wsgi_request)]
    assert any("Nada foi salvo" in t and "Brie (BRIE)" in t for t in textos), textos
    assert not any("sucesso" in t for t in textos), textos
