"""O "R$" dos campos do Admin não cobre os algarismos (DEV-2026-1713).

A medida é do navegador: ``e2e/test_admin_prefixo.py``, no job "Admin CSP". Aqui se garante o que ela não vê: todo
campo com prefixo ou sufixo do Admin está na lista medida, e o CSS chega às telas.
"""

import pytest
from django.contrib import admin
from django.contrib.auth.models import User
from django.contrib.staticfiles import finders
from django.test import Client, RequestFactory
from django.urls import reverse

from shopman.shop.models import Shop

#: Tela do Admin: campos com prefixo ou sufixo que ela mostra, no form ou nas linhas.
SCREENS = {
    "offerman.product": {"base_price_q", "price_q"},
    "offerman.listing": {"price_q"},
    "shop.promotion": {"min_order_q"},
}
CSS = "shop/css/admin.css"


@pytest.fixture
def owner(db):
    Shop.objects.create(name="Loja", brand_name="Loja")
    return User.objects.create_superuser("dono", "dono@example.com", "senha-local")


def test_todo_campo_com_prefixo_ou_sufixo_do_admin_e_medido_no_navegador(owner):
    request = RequestFactory().get("/admin/")
    request.user = owner
    found = {}
    for model, model_admin in admin.site._registry.items():
        forms = [model_admin.get_form(request)]
        forms += [inline.get_formset(request).form for inline in model_admin.get_inline_instances(request)]
        for form in forms:
            for name, field in form.base_fields.items():
                if {"prefix", "suffix"} & set(getattr(field.widget, "attrs", {})):
                    found.setdefault(model._meta.label_lower, set()).add(name)
    assert found == SCREENS


@pytest.mark.parametrize("label", SCREENS)
def test_a_tela_carrega_o_css_que_abre_espaco_para_o_prefixo(owner, label):
    client = Client()
    client.force_login(owner)
    page = client.get(reverse(f"admin:{label.replace('.', '_')}_add")).content.decode()
    assert CSS in page
    assert finders.find(CSS)
