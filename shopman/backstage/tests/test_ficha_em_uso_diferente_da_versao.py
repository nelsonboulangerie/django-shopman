"""A ficha em uso mudou fora da tela: a tela avisa, e publicar por cima pergunta (DEV-2026-1639)."""

import json
from decimal import Decimal
from uuid import uuid4

import pytest
from django.contrib.auth.models import Permission, User
from shopman.craftsman.models import Recipe, RecipeItem, RecipeVersion
from shopman.craftsman.services import recipe_book as craftsman
from shopman.offerman.models import Product

from shopman.backstage.projections.recipe_book import build_recipe_entry
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

URL = "/api/v1/backstage/recipes/massa/"


@pytest.fixture
def entry():
    sheet = Recipe.objects.create(
        ref="massa", name="Massa", output_sku="MASSA", batch_size=Decimal("1700"), meta={"output_unit": "g"},
    )
    for order, (sku, grams) in enumerate((("FARINHA", 1000), ("AGUA", 700))):
        RecipeItem.objects.create(recipe=sheet, input_sku=sku, quantity=grams, unit="g", sort_order=order)
    return craftsman.bootstrap_entry_from_recipe(sheet)


@pytest.fixture
def editor(client):
    Shop.objects.get_or_create(name="Loja")
    user = grant_production_operator(User.objects.create_user("gerente", password="pw", is_staff=True))
    user.user_permissions.add(Permission.objects.get(content_type__app_label="craftsman", codename="change_recipe"))
    client.force_login(User.objects.get(pk=user.pk))
    return client


def _notice():
    return getattr(build_recipe_entry("massa"), "sheet_notice", "sem aviso na tela")


def _draft(entry, version=None):
    """O que a tela grava ao salvar: um rascunho copiado de uma versão, por padrão a atual."""
    base = version or entry.current_version
    return craftsman.create_version(
        entry, formula=base.formula, yield_quantity="1700", yield_unit="g", source={"kind": "manual", "copied_from": base.version_ref},
    )


def _change_outside(entry, grams=750):
    """A edição pelo Admin: muda a ficha e não passa pela tela Receitas."""
    RecipeItem.objects.filter(recipe__ref=entry.ref, input_sku="AGUA").update(quantity=grams)


def _publish(client, number, **body):
    return client.post(
        f"{URL}versions/{number}/publish/", json.dumps(body), content_type="application/json", HTTP_IDEMPOTENCY_KEY=str(uuid4()),
    )


def _water(entry):
    return RecipeItem.objects.get(recipe__ref=entry.ref, input_sku="AGUA").quantity


def test_a_tela_avisa_quando_a_ficha_mudou_ou_nao_ha_como_provar(entry):
    assert _notice() == ""

    RecipeVersion.objects.filter(entry=entry).update(meta={})
    assert _notice() == "Não há registro de que a versão 1 é igual à ficha que a produção usa."

    craftsman.publish_version(_draft(entry))
    _change_outside(entry)
    assert _notice() == "A ficha que a produção usa foi alterada fora desta tela. A versão 2 não mostra a alteração."


def test_receita_sem_ficha_em_uso_nao_avisa(entry):
    _change_outside(entry)
    Recipe.objects.filter(ref="massa").update(is_active=False)
    assert _notice() == ""


def test_publicar_por_cima_da_ficha_mudada_pergunta_e_diz_o_que_muda(entry, editor):
    draft = _draft(entry)
    _change_outside(entry)

    asked = _publish(editor, draft.number)

    assert asked.status_code == 409, asked.content
    assert asked.json()["error"]["code"] == "sheet_would_change"
    assert asked.json()["detail"].endswith("Publicar muda a ficha em uso: AGUA passa de 750 g para 700 g.")
    draft.refresh_from_db()
    assert (_water(entry), draft.status) == (750, "draft"), "sem o sim, nada muda"
    assert _publish(editor, draft.number, replace_sheet=True).status_code == 200
    assert _water(entry) == 700
    assert _notice() == ""


def test_versao_que_nao_partiu_da_atual_tambem_pergunta(entry, editor):
    first = entry.current_version
    older, newer = _draft(entry), _draft(entry)
    newer.formula = json.loads(json.dumps(newer.formula).replace('"700"', '"800"'))
    newer.save()
    assert _publish(editor, newer.number).status_code == 200, "partiu da ficha em uso: não pergunta"
    assert _water(entry) == 800
    entry.refresh_from_db()

    from_scratch = craftsman.create_version(entry, formula=first.formula, yield_quantity="1700", yield_unit="g")
    for draft in (older, _draft(entry, first), from_scratch):
        assert "AGUA passa de 800 g para 700 g" in _publish(editor, draft.number).json().get("detail", "")
    assert _water(entry) == 800


@pytest.mark.parametrize(("sheet", "line", "says"), [
    ({}, {"is_optional": True}, "AGUA deixa de ser opcional"),
    ({}, {"unit": "ml"}, "AGUA passa de 700 ml para 700 g"),
    ({"output_sku": "OUTRA"}, {}, "a ficha deixa de produzir OUTRA e passa a produzir MASSA"),
    ({"batch_size": 1600}, {}, "o rendimento passa de 1600 g para 1700 g"),
    ({"steps": [{"name": "Misturar"}]}, {}, "o modo de preparo muda"),
])
def test_cada_campo_que_manda_na_producao_entra_na_pergunta(entry, editor, sheet, line, says):
    Product.objects.create(sku="MASSA", name="Massa", unit="g")
    draft = _draft(entry)
    Recipe.objects.filter(ref="massa").update(**{"ref": "massa", **sheet})
    RecipeItem.objects.filter(input_sku="AGUA").update(**{"input_sku": "AGUA", **line})

    assert _publish(editor, draft.number).json().get("detail", "").endswith(f"Publicar muda a ficha em uso: {says}.")


def test_receita_sem_versao_publicada_avisa_e_diz_o_que_falta_para_trazer(entry, editor):
    draft = _draft(entry)
    type(entry).objects.update(current_version=None)
    assert _notice() == "A produção usa uma ficha, e esta receita não tem versão publicada que a mostre."

    _change_outside(entry)
    assert _publish(editor, draft.number).status_code == 409
    Recipe.objects.update(meta={})
    assert editor.post(f"{URL}sheet-in-use/").status_code == 400


def test_o_que_nao_muda_a_ficha_publica_sem_pergunta(entry, editor):
    RecipeVersion.objects.filter(entry=entry).update(meta={})
    RecipeItem.objects.filter(input_sku="AGUA").update(quantity=Decimal("0.7"), unit="kg")

    # A unidade do rendimento vem do Catálogo quando a ficha não a escreve.
    Product.objects.create(sku="MASSA", name="Massa", unit="g")
    Recipe.objects.update(meta={})

    assert _publish(editor, _draft(entry).number).status_code == 200


def test_trazer_a_ficha_em_uso_fecha_o_aviso_sem_mudar_a_ficha(entry, editor):
    _change_outside(entry)

    for _ in range(2):
        response = editor.post(f"{URL}sheet-in-use/")
        assert response.status_code == 200, response.content

    body = response.json()["entry"]
    assert (body["sheet_notice"], body["current_version_number"], len(body["versions"])) == ("", 2, 2)
    assert body["versions"][0]["notes"] == "Trazida da ficha em uso na produção por gerente."
    assert _water(entry) == 750


def test_ficha_sem_unidade_diz_o_que_falta(entry, editor):
    _change_outside(entry)
    Recipe.objects.filter(ref="massa").update(meta={})

    response = editor.post(f"{URL}sheet-in-use/")
    assert response.status_code == 400
    assert response.json()["detail"] == "A ficha em uso não diz em que unidade rende. Informe a unidade na ficha, no Admin."


def test_so_quem_edita_traz_a_ficha(entry, client):
    client.force_login(grant_production_operator(User.objects.create_user("padeiro", password="pw", is_staff=True)))
    assert client.post(f"{URL}sheet-in-use/").status_code == 403
