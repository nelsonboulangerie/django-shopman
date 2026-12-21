"""O grupo "Cozinha" virou dois: "Produção" e "Cozinha" (decisão do dono, 21/12/2026, #5579).

    "B: dividir em dois"

"Produção" é o lote, a ficha e o estoque (quem faz os pães). "Cozinha" é o KDS
(preparo, lanches, cafés). Quem estava no grupo antigo não perde acesso nenhum: a
migração o põe nos dois, e o ajuste fino é depois, no Admin. Ninguém ganha acesso
que não tinha.

O aceite executa a ordem do release: a migração (``migrate``) e depois o
``setup_groups`` com o descritor da Nelson.
"""

from __future__ import annotations

import importlib
import importlib.util
from io import StringIO
from pathlib import Path

import pytest
from django.apps import apps
from django.contrib.auth.models import Group, User
from django.core.management import call_command

from config.instance_descriptors import sync_personas

NELSON = Path(__file__).resolve().parents[3] / "config/instances/nelson.json"
MIGRATION = "shopman.shop.migrations.0156_cozinha_dividida_em_dois_grupos"

#: O grupo "Cozinha" como o descritor da Nelson o declarava antes da divisão (main 8da19b11e).
OLD_COZINHA = (
    "backstage.operate_kds",
    "backstage.operate_production",
    "backstage.perform_operation_task",
    "buyman.view_material",
    "buyman.view_materialconversion",
    "buyman.view_supplier",
    "buyman.view_suppliercontact",
    "buyman.view_suppliermaterialcost",
    "craftsman.view_recipe",
    "craftsman.view_recipeentry",
    "craftsman.view_recipeitem",
    "craftsman.view_recipeversion",
    "craftsman.view_refsequence",
    "craftsman.view_workorder",
    "craftsman.view_workorderevent",
    "craftsman.view_workorderitem",
    "shop.create_support_ticket",
    "shop.edit_production_finished",
    "shop.edit_production_planned",
    "shop.edit_production_started",
    "shop.manage_production",
    "shop.view_production_finished",
    "shop.view_production_planned",
    "shop.view_production_started",
    "stockman.view_batch",
    "stockman.view_hold",
    "stockman.view_move",
    "stockman.view_position",
    "stockman.view_quant",
    "stockman.view_stockalert",
)

pytestmark = pytest.mark.django_db


def _granted(name: str) -> set[str]:
    group = Group.objects.filter(name=name).first()
    if group is None:
        return set()
    return {f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all()}


def _release(settings) -> None:
    settings.SHOPMAN_INSTANCE_DESCRIPTOR = str(NELSON)
    call_command("setup_groups", stdout=StringIO())


def _migrate() -> None:
    spec = importlib.util.find_spec(MIGRATION)
    assert spec is not None, "falta a migração que põe quem está na Cozinha antiga também na Produção"
    importlib.import_module(MIGRATION).forwards(apps, None)


def _fresh(user: User) -> User:
    return User.objects.get(pk=user.pk)


def test_producao_e_lote_e_cozinha_e_kds(settings):
    _release(settings)
    producao, cozinha = _granted("Produção"), _granted("Cozinha")

    assert "backstage.operate_production" in producao
    assert "shop.manage_production" in producao
    assert "backstage.operate_kds" not in producao, "a Produção não abre o KDS"
    assert "backstage.operate_kds" in cozinha
    assert "backstage.operate_production" not in cozinha, "a Cozinha não opera o lote"
    assert "shop.manage_production" not in cozinha
    assert producao | cozinha == set(OLD_COZINHA), "os dois juntos dão o que o grupo antigo dava, nem mais nem menos"


def test_quem_estava_na_cozinha_antiga_nao_perde_nada(settings):
    sync_personas([{"ref": "cozinha", "name": "Cozinha", "permissions": list(OLD_COZINHA)}])
    diofer = User.objects.create_user("diofer", password="pw", is_staff=True)
    diofer.groups.add(Group.objects.get(name="Cozinha"))
    fora = User.objects.create_user("fora", password="pw", is_staff=True)
    antes = _fresh(diofer).get_all_permissions()

    _migrate()
    _migrate()  # idempotente
    _release(settings)

    diofer = _fresh(diofer)
    assert set(diofer.groups.values_list("name", flat=True)) == {"Produção", "Cozinha"}
    assert diofer.has_perm("backstage.operate_production") and diofer.has_perm("backstage.operate_kds")
    assert diofer.get_all_permissions() == antes, "nem perde nem ganha"
    assert not _fresh(fora).groups.exists(), "quem não estava no grupo antigo não entra em nada"


def test_depois_do_release_a_migracao_nao_da_producao_a_quem_so_tem_o_kds(settings):
    _release(settings)
    so_kds = User.objects.create_user("so-kds", password="pw", is_staff=True)
    so_kds.groups.add(Group.objects.get(name="Cozinha"))

    _migrate()

    so_kds = _fresh(so_kds)
    assert list(so_kds.groups.values_list("name", flat=True)) == ["Cozinha"]
    assert not so_kds.has_perm("backstage.operate_production")


def test_banco_novo_sem_grupo_passa_sem_mudanca():
    _migrate()

    assert not Group.objects.filter(name__in=("Produção", "Cozinha")).exists()
