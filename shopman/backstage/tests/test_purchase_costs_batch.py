"""Custos em lote: tornar muitos insumos compráveis sem passar pelo Django Admin.

Um insumo só vira pedido quando tem custo padrão E fornecedor preferencial
(`_queue_supplier_purchase_request` recusa sem isso). Com 54 insumos nesse
estado, o caminho de um-por-vez — dois selects, um valor, um botão, um
round-trip que devolve a projeção inteira — é trabalho de horas. O mesmo
fornecedor costuma cobrir dezenas de insumos, e é essa repetição que o lote
elimina.

O lote é tudo-ou-nada de propósito: custo é dado de dinheiro, e um lote
meio-aplicado deixa o operador sem saber o que entrou. Cada linha inválida volta
com seu índice e seu SKU para ser corrigida.
"""

from __future__ import annotations

import pytest
from django.apps import apps

from shopman.backstage.services import purchase as purchase_service
from shopman.backstage.services.purchase import PurchaseError

ORIGEM = {"kind": "quote", "date": "2026-10-10"}


@pytest.fixture
def supplier(db):
    Supplier = apps.get_model("buyman", "Supplier")
    return Supplier.objects.create(ref="SUP-TAMURA", name="Tamura", document="12.345.678/0001-90")


@pytest.fixture
def outro_supplier(db):
    Supplier = apps.get_model("buyman", "Supplier")
    return Supplier.objects.create(ref="SUP-COFERPAN", name="Coferpan", document="98.765.432/0001-10")


@pytest.fixture
def materials(db):
    Material = apps.get_model("buyman", "Material")
    return [
        Material.objects.create(sku="CAFE-GRAO", name="Cafe em grao", unit="kg"),
        Material.objects.create(sku="FARINHA-BAGATELLE-T45", name="Farinha T45", unit="kg"),
        Material.objects.create(sku="ACUCAR-CRISTAL", name="Acucar refinado", unit="kg"),
    ]


def _costs_for(material_sku: str):
    SupplierMaterialCost = apps.get_model("buyman", "SupplierMaterialCost")
    return SupplierMaterialCost.objects.filter(material__sku=material_sku)


@pytest.mark.django_db
def test_lanca_varios_custos_de_uma_vez(supplier, materials):
    result = purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "makePreferred": True,
            "costs": [
                {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                {"materialSku": "FARINHA-BAGATELLE-T45", "costInput": "3,20"},
                {"materialSku": "ACUCAR-CRISTAL", "costInput": "4,10"},
            ],
        }
    )

    assert result["saved"] == 3
    for sku, cents in (("CAFE-GRAO", 4500), ("FARINHA-BAGATELLE-T45", 320), ("ACUCAR-CRISTAL", 410)):
        cost = _costs_for(sku).get()
        assert cost.cost_q == cents
        assert cost.supplier.ref == "SUP-TAMURA"
        # Sem preferencial o insumo não vira pedido — é o ponto do lote.
        assert cost.is_preferred is True


@pytest.mark.django_db
def test_o_fornecedor_da_linha_vence_o_do_lote(supplier, outro_supplier, materials):
    """Herança de fornecedor: o do lote é o padrão, a linha pode discordar."""
    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "makePreferred": True,
            "costs": [
                {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                {"materialSku": "FARINHA-BAGATELLE-T45", "costInput": "3,20", "supplierRef": "SUP-COFERPAN"},
            ],
        }
    )

    assert _costs_for("CAFE-GRAO").get().supplier.ref == "SUP-TAMURA"
    assert _costs_for("FARINHA-BAGATELLE-T45").get().supplier.ref == "SUP-COFERPAN"


@pytest.mark.django_db
def test_linha_invalida_derruba_o_lote_inteiro(supplier, materials):
    """Tudo-ou-nada: dinheiro meio-aplicado é pior que lote recusado."""
    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "makePreferred": True,
                "costs": [
                    {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                    {"materialSku": "NAO-EXISTE", "costInput": "1,00"},
                ],
            }
        )

    assert excinfo.value.code == "cost_batch_invalid"
    # O erro tem de dizer QUAL linha, senão o operador procura no escuro.
    assert excinfo.value.lines[0]["index"] == 1
    assert excinfo.value.lines[0]["materialSku"] == "NAO-EXISTE"
    # E nada entrou.
    assert not _costs_for("CAFE-GRAO").exists()


@pytest.mark.django_db
def test_valor_zerado_e_recusado_com_a_linha_apontada(supplier, materials):
    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "costs": [
                    {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                    {"materialSku": "FARINHA-BAGATELLE-T45", "costInput": "0,00"},
                ],
            }
        )

    assert excinfo.value.lines[0]["index"] == 1
    assert excinfo.value.lines[0]["field"] == "costInput"
    assert not _costs_for("CAFE-GRAO").exists()


@pytest.mark.django_db
def test_linha_em_branco_e_ignorada(supplier, materials):
    """A tela lista TODOS os insumos; o operador preenche os que sabe."""
    result = purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "costs": [
                {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                {"materialSku": "FARINHA-BAGATELLE-T45", "costInput": ""},
                {"materialSku": "ACUCAR-CRISTAL", "costInput": "   "},
            ],
        }
    )

    assert result["saved"] == 1
    assert not _costs_for("FARINHA-BAGATELLE-T45").exists()


@pytest.mark.django_db
def test_lote_sem_nenhuma_linha_preenchida_e_recusado(supplier, materials):
    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {"supplierRef": "SUP-TAMURA", "costs": [{"materialSku": "CAFE-GRAO", "costInput": ""}]}
        )
    assert excinfo.value.code == "cost_batch_empty"


@pytest.mark.django_db
def test_o_mesmo_insumo_duas_vezes_no_lote_e_recusado(supplier, materials):
    """Duas linhas para o mesmo par (insumo, fornecedor) escondem qual venceu."""
    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "costs": [
                    {"materialSku": "CAFE-GRAO", "costInput": "45,00"},
                    {"materialSku": "CAFE-GRAO", "costInput": "47,00"},
                ],
            }
        )
    assert excinfo.value.code == "cost_batch_invalid"
    assert excinfo.value.lines[0]["index"] == 1


@pytest.mark.django_db
def test_fornecedor_inativo_e_recusado_na_validacao_com_a_linha(supplier, materials):
    """O `full_clean` recusaria isso no MEIO da escrita, sem número de linha."""
    supplier.is_active = False
    supplier.save()

    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "makePreferred": True,
                "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
            }
        )

    assert excinfo.value.code == "cost_batch_invalid"
    assert excinfo.value.lines[0]["field"] == "supplierRef"
    assert excinfo.value.lines[0]["index"] == 0


@pytest.mark.django_db
def test_insumo_inativo_e_recusado_na_validacao_com_a_linha(supplier, materials):
    materials[0].is_active = False
    materials[0].save()

    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "makePreferred": True,
                "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
            }
        )

    assert excinfo.value.lines[0]["field"] == "materialSku"


@pytest.mark.django_db
def test_lote_sem_make_preferred_nao_rouba_o_preferencial_existente(supplier, outro_supplier, materials):
    """A tabela de preços atualiza valor; ela não repõe o custo canônico.

    `is_preferred` alimenta o custeio de receita. Trocá-lo em silêncio, por
    dezenas de insumos, ao atualizar a tabela de um fornecedor seria uma decisão
    grande tomada por um gesto pequeno.
    """
    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
        }
    )
    assert _costs_for("CAFE-GRAO").get(supplier__ref="SUP-TAMURA").is_preferred is True

    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-COFERPAN",
            "origin": ORIGEM,
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "40,00"}],
        }
    )
    assert _costs_for("CAFE-GRAO").get(supplier__ref="SUP-TAMURA").is_preferred is True
    assert _costs_for("CAFE-GRAO").get(supplier__ref="SUP-COFERPAN").is_preferred is False


@pytest.mark.django_db
def test_a_string_false_nao_e_um_sim(supplier, outro_supplier, materials):
    """`bool("false")` é `True`, e essa flag decide o custo padrão do insumo."""
    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "makePreferred": "false",
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
        }
    )
    # Continua preferencial porque é o PRIMEIRO custo do insumo
    # (`prefer_if_missing`), não porque "false" foi lido como sim.
    cost = _costs_for("CAFE-GRAO").get()
    assert cost.is_preferred is True

    # Num insumo que já tem preferencial de outro fornecedor, "false" não rouba.
    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-COFERPAN",
            "origin": ORIGEM,
            "makePreferred": "false",
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "40,00"}],
        }
    )
    assert _costs_for("CAFE-GRAO").get(supplier__ref="SUP-TAMURA").is_preferred is True
    assert _costs_for("CAFE-GRAO").get(supplier__ref="SUP-COFERPAN").is_preferred is False


@pytest.mark.django_db
def test_flag_sem_sentido_e_recusada(supplier, materials):
    with pytest.raises(PurchaseError) as excinfo:
        purchase_service.upsert_costs(
            {
                "supplierRef": "SUP-TAMURA",
                "origin": ORIGEM,
                "makePreferred": "talvez",
                "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
            }
        )
    assert excinfo.value.code == "flag_invalid"


@pytest.mark.django_db
def test_devolve_a_projecao_para_a_tela_nao_precisar_de_outro_round_trip(supplier, materials):
    result = purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "makePreferred": True,
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
        }
    )
    assert "purchase" in result
    skus = {material.sku for material in result["purchase"].materials}
    assert "CAFE-GRAO" in skus


def _make_default(supplier_ref: str, cost: str) -> str:
    try:
        purchase_service.upsert_cost(
            {
                "materialSku": "CAFE-GRAO",
                "supplierRef": supplier_ref,
                "origin": ORIGEM,
                "costInput": cost,
                "makePreferred": True,
            }
        )
    except PurchaseError as exc:
        return str(exc)
    return ""


@pytest.mark.django_db
def test_usar_como_padrao_troca_o_fornecedor_padrao(supplier, outro_supplier, materials):
    assert _make_default("SUP-TAMURA", "69,00") == ""
    assert _make_default("SUP-COFERPAN", "60,30") == ""

    assert _costs_for("CAFE-GRAO").get(is_preferred=True).supplier.ref == "SUP-COFERPAN"


@pytest.mark.django_db
def test_recusa_de_custo_sai_em_frase_e_nao_em_dicionario(supplier, materials):
    supplier.is_active = False
    supplier.save()

    message = _make_default("SUP-TAMURA", "69,00")

    assert message.startswith("O fornecedor")
    assert "{" not in message


@pytest.mark.django_db
def test_lote_diz_quais_insumos_ficaram_com_o_padrao_antigo(supplier, outro_supplier, materials):
    purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-TAMURA",
            "origin": ORIGEM,
            "costs": [{"materialSku": "CAFE-GRAO", "costInput": "45,00"}],
        }
    )

    result = purchase_service.upsert_costs(
        {
            "supplierRef": "SUP-COFERPAN",
            "origin": ORIGEM,
            "costs": [
                {"materialSku": "CAFE-GRAO", "costInput": "40,00"},
                {"materialSku": "ACUCAR-CRISTAL", "costInput": "4,00"},
            ],
        }
    )

    assert result.get("keptDefault") == [{"materialSku": "CAFE-GRAO", "supplierRef": "SUP-TAMURA"}]
