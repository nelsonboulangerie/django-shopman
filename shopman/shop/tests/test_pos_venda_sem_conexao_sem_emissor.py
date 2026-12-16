"""A chave "Venda sem conexão" não liga sem emissor de contingência (L11 do PDV, DEV-2026-1271).

Ligar ``Shop.pos_offline_sale_enabled`` deixa o PDV cobrar sem rede e mandar a venda
depois. Nenhum emissor de NFC-e em contingência offline existe na loja (o servidor está
do outro lado da internet caída e o agente do balcão não assina): a nota sairia só no
envio, com a hora do envio, o que a lei não permite (desenho do PDV sem internet, opção
c). A chave se recusa a ligar no modelo e no Admin, e a recusa diz por quê.
"""

from __future__ import annotations

import json

import pytest
from django import forms
from django.core.exceptions import ValidationError

from shopman.shop.admin.shop import ShopAdmin, ShopPosAdmin
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

MOTIVO = "não tem emissor de NFC-e em contingência offline"


@pytest.fixture
def shop():
    return Shop.objects.create(name="Loja", brand_name="Loja", short_name="LJ", default_ddd="43")


def _refusal(shop) -> list[str]:
    try:
        shop.full_clean()
    except ValidationError as exc:
        return exc.message_dict.get("pos_offline_sale_enabled", [])
    return []


def _page_data(form_class, shop) -> dict:
    """O POST da página como o Admin o monta: os campos dela com o valor atual."""
    initial = form_class(instance=shop)
    data = {}
    for name, field in initial.fields.items():
        value = initial.initial.get(name, field.initial)
        if value is None:
            value = getattr(shop, name, None)
        if isinstance(field, forms.BooleanField):
            if value:
                data[name] = "on"
        elif isinstance(field, forms.MultipleChoiceField):
            data[name] = list(value or [])
        elif isinstance(value, (dict, list)):
            data[name] = json.dumps(value)
        else:
            data[name] = "" if value is None else str(value)
    return data


def test_o_modelo_recusa_ligar_a_venda_sem_conexao_e_diz_por_que(shop):
    shop.pos_offline_sale_enabled = True

    refusal = _refusal(shop)

    assert refusal, "a chave ligou sem emissor de contingência: o PDV venderia sem nota"
    assert MOTIVO in refusal[0]
    assert "Deixe desligada" in refusal[0]


def test_desligada_segue_valendo(shop):
    assert _refusal(shop) == []


def test_a_pagina_do_pdv_no_admin_recusa_ligar(shop):
    form_class = ShopPosAdmin.form
    data = _page_data(form_class, shop)
    data["pos_offline_sale_enabled"] = "on"

    form = form_class(data=data, instance=shop)

    assert not form.is_valid()
    errors = form.errors.get("pos_offline_sale_enabled") or []
    assert errors and MOTIVO in errors[0], form.errors


def test_chave_ja_ligada_a_pagina_do_pdv_pede_para_desligar_e_as_outras_paginas_salvam(shop):
    Shop.objects.filter(pk=shop.pk).update(pos_offline_sale_enabled=True)
    shop.refresh_from_db()

    pos_form = ShopPosAdmin.form(data=_page_data(ShopPosAdmin.form, shop), instance=shop)
    assert not pos_form.is_valid()
    assert MOTIVO in (pos_form.errors.get("pos_offline_sale_enabled") or [""])[0]

    off = _page_data(ShopPosAdmin.form, shop)
    off.pop("pos_offline_sale_enabled", None)
    assert ShopPosAdmin.form(data=off, instance=shop).is_valid()

    identity = ShopAdmin.form(data=_page_data(ShopAdmin.form, shop), instance=shop)
    assert identity.is_valid(), identity.errors
