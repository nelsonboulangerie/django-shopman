"""Quem escreve a ficha técnica, medido nas personas da Nelson (beta 05/11/2026, PROD-09).

Decisão do dono: quem opera a Produção NÃO cria, edita, confere nem publica ficha. Isso
é da gestão da produção (Gerente e Dono). Quem produz tem ``shop.manage_production`` para
operar lotes, e antes essa permissão abria o editor de receita por tabela.
"""

from __future__ import annotations

from io import StringIO
from pathlib import Path

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command

from shopman.backstage.projections.recipe_book import resolve_recipe_book_access

NELSON = Path(__file__).resolve().parents[3] / "config/instances/nelson.json"

#: O grupo de quem opera a Produção, pelo nome que o descritor ainda lhe dá (trocá-lo é
#: decisão do dono, DEV-2026-1464).
PRODUCTION_GROUP = "Cozinha"

pytestmark = pytest.mark.django_db


def _member_of(name: str, username: str) -> User:
    user = User.objects.create_user(username, password="pw", is_staff=True)
    user.groups.add(Group.objects.get(name=name))
    return User.objects.get(pk=user.pk)


def test_quem_produz_le_a_ficha_e_so_a_gerencia_escreve(settings):
    settings.SHOPMAN_INSTANCE_DESCRIPTOR = str(NELSON)
    call_command("setup_groups", stdout=StringIO())

    producao = _member_of(PRODUCTION_GROUP, "diofer")
    gerente = _member_of("Gerente", "joyce")

    assert producao.has_perm("shop.manage_production"), "quem produz segue operando lotes"
    production_access = resolve_recipe_book_access(producao)
    assert (production_access.can_view, production_access.can_edit) == (True, False)

    manager_access = resolve_recipe_book_access(gerente)
    assert (manager_access.can_view, manager_access.can_edit) == (True, True)
