"""Trocar o código do insumo não troca a compra de dono nem perde a ligação da nota (DEV-2026-1702)."""

from __future__ import annotations

from io import StringIO

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from shopman.buyman.models import Material, MaterialConversion, Supplier, SupplierMaterialCost
from shopman.craftsman.models import Recipe

from config.management.commands.apply_material_skus import DIVISOES
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

ANACONDA, NOVARA = "FARINHA-ANACONDA-PREMIUM", "FARINHA-NOVARA-T55"


def _rodar(**opcoes) -> tuple[str, str]:
    """O relatório e a recusa do comando; recusa vazia quando ele passa."""
    saida = StringIO()
    extra = [f"--confirmar={sku}" for sku in opcoes.pop("confirmar", ())]
    try:
        call_command("apply_material_skus", *extra, stdout=saida, stderr=saida, **opcoes)
    except (CommandError, TypeError) as recusa:
        return saida.getvalue(), str(recusa)
    return saida.getvalue(), ""


def _ligacoes(ref="embramex") -> dict:
    mapa = Supplier.objects.get(ref=ref).metadata["purchase"]["invoice_product_map"]
    return {codigo: ligacao["materialSku"] for codigo, ligacao in mapa.items()}


@pytest.fixture
def farinhas(db):
    """As duas farinhas que trocaram o apelido T55; só a FARINHA-T55 tem compra."""
    mapa = {
        "NOVAR25KG": {"materialSku": "FARINHA-T55", "conversionLabel": "saco 25 kg"},
        "OUTRO": {"materialSku": "SAL-GROSSO", "conversionLabel": ""},
    }
    fornecedor = Supplier.objects.create(
        ref="embramex", name="Embramex", metadata={"purchase": {"invoice_product_map": mapa}}
    )
    t55 = Material.objects.create(sku="FARINHA-T55", name="Farinha T55", unit="g")
    Material.objects.create(sku="FARINHA-T65", name="Farinha T65", unit="g")
    saco = MaterialConversion.objects.create(material=t55, label="saco 25 kg", to_base_factor=25000)
    SupplierMaterialCost.objects.create(
        material=t55, supplier=fornecedor, conversion=saco, cost_q=25000, is_preferred=True
    )


@pytest.mark.parametrize("apply", [False, True], ids=["ensaio", "gravação"])
def test_a_troca_com_compra_presa_para_e_diz_o_que_iria_junto(farinhas, apply):
    relatorio, _recusa = _rodar(apply=apply)

    presos = "".join(linha for linha in relatorio.splitlines() if linha.startswith("  FARINHA-T55: "))
    for preso in ("250,00 / saco 25 kg de embramex", "nota NOVAR25KG de embramex", "embalagem saco 25 kg"):
        assert preso in presos
    assert "--confirmar FARINHA-T55" in relatorio
    assert Material.objects.filter(sku="FARINHA-T55").exists(), "sem a confirmação, a compra não muda de insumo"
    assert Material.objects.filter(sku=NOVARA).exists() is apply, "a farinha sem compra segue sem perguntar"


def test_confirmada_a_troca_leva_o_preco_e_a_ligacao_da_nota(farinhas):
    _relatorio, recusa = _rodar(apply=True, sku="FARINHA-T55")
    assert "Essa compra é mesmo de" in recusa

    _rodar(apply=True, sku="FARINHA-T55", confirmar=["FARINHA-T55"])

    assert SupplierMaterialCost.objects.get().material.sku == ANACONDA
    assert _ligacoes() == {"NOVAR25KG": ANACONDA, "OUTRO": "SAL-GROSSO"}


def test_a_divisao_tambem_espera_a_confirmacao(farinhas):
    cafe = Material.objects.create(sku="CAFE-GRAO", name="Café", unit="g")
    SupplierMaterialCost.objects.create(material=cafe, supplier=Supplier.objects.get(), cost_q=6000)
    for ficha in DIVISOES[0]["fichas_que_mudam"]:
        Recipe.objects.create(ref=ficha, name=ficha, output_sku=f"P-{ficha}", batch_size=1)

    _rodar(apply=True, sku="CAFE-GRAO")
    assert set(Material.objects.filter(sku__startswith="CAFE-").values_list("sku", flat=True)) == {"CAFE-GRAO"}

    _rodar(apply=True, sku="CAFE-GRAO", confirmar=["CAFE-GRAO"])
    assert SupplierMaterialCost.objects.get(cost_q=6000).material.sku == DIVISOES[0]["herda"]


def test_o_que_a_embalagem_vira_quando_aberta_segue_o_codigo_novo():
    Material.objects.create(sku="MANTEIGA-FR", name="Manteiga", unit="kg")
    Material.objects.create(sku="TABLETE", name="Tablete", unit="un", metadata={"opens_into": {"sku": "MANTEIGA-FR"}})
    _rodar(apply=True, sku="MANTEIGA-FR")
    assert Material.objects.get(sku="TABLETE").metadata["opens_into"]["sku"] == "MANTEIGA-PRESIDENT-SEM-SAL"


def test_no_admin_o_codigo_so_se_escolhe_ao_criar(client, farinhas):
    Shop.objects.create(name="Loja")
    client.force_login(get_user_model().objects.create_superuser("chefe", password="x"))
    insumo = Material.objects.get(sku="FARINHA-T65")
    url = reverse("admin:buyman_material_change", args=[insumo.pk])

    tela = client.get(url)
    campo = tela.context["adminform"].form.fields["sku"]
    assert campo.disabled, "o código do insumo ainda se edita à mão"
    assert "não muda depois de criado" in tela.content.decode() and "suporte" in str(campo.help_text)
    assert not client.get(reverse("admin:buyman_material_add")).context["adminform"].form.fields["sku"].disabled

    formulario = tela.context["adminform"].form
    client.post(url, {"sku": "OUTRO-CODIGO", "name": "Farinha Novara", "unit": "g", "is_active": "on",
                      "metadata": "{}", **{f"{grupo}-{campo}": 0 for grupo in ("conversions", "supplier_costs", "costs")
                                           for campo in ("TOTAL_FORMS", "INITIAL_FORMS")}})
    insumo.refresh_from_db()
    assert (insumo.sku, insumo.name) == ("FARINHA-T65", "Farinha Novara"), formulario.errors
