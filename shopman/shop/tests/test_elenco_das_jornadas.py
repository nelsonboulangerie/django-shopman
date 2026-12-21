"""O elenco das jornadas ao vivo é o do ``setup_operators``, com a permissão de cada tela.

As jornadas (``surfaces/operator-kit/tests/support/operatorGestures.ts``, ``cast``) tocam no
nome da pessoa em "Quem está operando?". Quando o elenco mudou (dono, 21/12/2026:
"Diofer=Produção", "Ana=KDS"), as jornadas seguiram tocando no Diofer no KDS e no Gestor, onde
ele já não aparece, e pararam por tempo esgotado. Esta trava diz isso antes da pilha subir.
"""

import re
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command

GESTURES = Path(__file__).resolve().parents[3] / "surfaces/operator-kit/tests/support/operatorGestures.ts"

# O papel da jornada e a permissão da tela onde ela toca no nome (a trava de cada app).
TELA = {
    "manager": "cashman.manage_operators",
    "cashier": "cashman.operate_pos",
    "kitchen": "backstage.operate_kds",
    "production": "backstage.operate_production",
}


def _cast() -> dict[str, str]:
    bloco = GESTURES.read_text().split("export const cast = {", 1)[1].split("} as const;", 1)[0]
    return dict(re.findall(r'^\s*(\w+): \{[^}]*name: "([^"]+)"', bloco, re.M))


@pytest.mark.django_db
def test_cada_pessoa_das_jornadas_aparece_na_tela_do_seu_papel():
    from shopman.shop.models import Shop

    Shop.objects.create(name="Nelson")
    call_command("setup_operators", "--yes", verbosity=0)
    elenco = _cast()

    for papel, nome in elenco.items():
        pessoa = get_user_model().objects.get(first_name=nome)
        assert pessoa.has_perm(TELA[papel]), f"{nome} ({papel}) não aparece na tela de {TELA[papel]}"
    assert set(elenco) == set(TELA), elenco
