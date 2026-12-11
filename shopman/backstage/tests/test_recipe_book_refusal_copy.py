"""A recusa do inventário de receitas fala a língua de quem opera.

O pedido #4555: na Produção, a tela "Nova receita" aberta pelo operador Admin
mostrava a mensagem crua "O inventário de receitas exige
backstage.operate_production." O codename da permissão não diz nada a quem está
no chão e não oferece saída.

A régua é `docs/reference/omotenashi-copy.md` V4 (D7a): chave de permissão com
ponto não é texto de tela. Aqui se prova a porta HTTP, não a constante: é o
`detail` que o front lê e mostra em `httpErrorMessage`.
"""

from __future__ import annotations

import pytest
from django.contrib.auth.models import User

pytestmark = pytest.mark.django_db

LIST_URL = "/api/v1/backstage/recipes/"

RECUSA = (
    "As receitas pedem uma permissão que este operador não tem. "
    "Peça a liberação a quem administra a loja."
)


def test_a_recusa_do_inventario_nao_mostra_codename(client):
    """Quem não abre as receitas lê o que fazer, não o nome técnico da permissão."""
    sem_receitas = User.objects.create_user("sem-receitas", password="pw", is_staff=True)
    client.force_login(sem_receitas)

    response = client.get(LIST_URL)

    assert response.status_code == 403
    detail = response.json()["detail"]
    assert detail == RECUSA
    assert "backstage." not in detail
    assert "craftsman." not in detail
    assert "shop." not in detail
