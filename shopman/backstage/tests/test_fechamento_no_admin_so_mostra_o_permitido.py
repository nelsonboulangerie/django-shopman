"""Admin, "Fechamentos do dia": quem não confere o caixa não recebe nada dos dados do registro (29/12/2026)."""

import re
from datetime import date

import pytest
from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.core.management import call_command
from django.urls import reverse

from shopman.backstage.models import DayClosing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

MARCA = "424242"
LINHA = {"sku": MARCA, f"k{MARCA}": int(MARCA), "nivel": {f"k{MARCA}": [int(MARCA), {"fundo": MARCA}]}}
CHEIO = dict.fromkeys(("items", "expired_materials", "reconciliation_errors", "financial_reconciliation_errors", MARCA), [LINHA]) | dict.fromkeys(
    ("production_summary", "cash_shift_summary", "financial_reconciliation", f"nova_{MARCA}"), {MARCA: LINHA})
FRASE = "Os dados deste fechamento ficam com quem confere o caixa."


@pytest.fixture
def abre(client):
    Shop.objects.create(name="Loja")
    call_command("setup_groups", verbosity=0)
    registro = DayClosing.objects.create(date=date(2026, 12, 28), closed_by=User.objects.create_user("joyce"))
    client.raise_request_exception = False

    def pagina(dados, *papeis: str, nome: str = "change", status: int = 200, post: bool = False, **query) -> str:
        DayClosing.objects.update(data=dados)
        user, _novo = User.objects.get_or_create(username="pessoa", is_staff=True)
        user.groups.set(Group.objects.filter(name__in=papeis))
        client.force_login(user)
        cache.clear()  # a busca global guarda a resposta de antes
        url = reverse("admin:search") if nome == "busca" else reverse(f"admin:backstage_dayclosing_{nome}", args=() if nome == "changelist" else (registro.pk,))
        response = client.post(url, query | {"_selected_action": registro.pk}) if post else client.get(url, query)
        assert response.status_code == status, (nome, query)
        return re.sub(r"\b[A-Za-z0-9]{64}\b|\b\d+[.,]\d\d (?=se[cg])", "", response.content.decode())  # o token e o tempo da busca mudam sempre

    return pagina


@pytest.mark.parametrize("dados", [CHEIO, [LINHA], MARCA, int(MARCA), {"items": LINHA, "reconciliation_errors": int(MARCA)}])
def test_a_gerencia_le_a_frase_e_o_dono_le_tudo(abre, settings, dados):
    html = abre(dados, "Gerente")
    assert FRASE in html and "A produção do dia está em" not in html  # sem o endereço, não promete o Relatório
    settings.SHOPMAN_PRODUCTION_BASE_URL = "https://producao.exemplo"
    html = abre(dados, "Gerente")
    assert f"{FRASE} A produção do dia está em" in html and "https://producao.exemplo/reports?date_from=2026-12-28" in html
    assert abre(dados, "Dono", "Gerente").count(MARCA) >= str(dados).count(MARCA)


#: Toda porta do Admin por onde algo tirado de ``data`` chegaria: (página, status, consulta).
PORTAS = [
    ("changelist", 200, {}), ("change", 200, {}), ("history", 200, {}), ("delete", 403, {}),
    *((nome, 200, {chave: termo}) for nome, chave in (("busca", "s"), ("changelist", "q")) for termo in (MARCA, "joyce")),
    *(("changelist", 200, query) for query in ({"o": "4"}, {"o": "-4"}, {"o": "5"}, {"o": "-5"}, {"_facets": "True"},
      {"post": True, "action": "delete_selected"}, {"post": True, "action": "export"})),
    *(("changelist", 400, {filtro: MARCA}) for filtro in ("data", "data__items__0__sku", "data__cash_shift_summary__totals__difference_q__lt")),
    ("changelist", 400, {"_popup": "1", "_to_field": "data"}), ("change", 400, {"_to_field": "data"}),
]


@pytest.mark.parametrize(("nome", "status", "query"), PORTAS, ids=str)
def test_dois_fechamentos_que_so_diferem_nos_dados_dao_a_mesma_pagina_a_gerencia(abre, nome, status, query):
    registros = (CHEIO, {"items": [LINHA], "reconciliation_errors": []}, {"items": [LINHA] * 7, "reconciliation_errors": [LINHA] * 3}, MARCA, [])
    assert len({abre(dados, "Gerente", nome=nome, status=status, **query) for dados in ({}, *registros)}) == 1


def test_a_contagem_so_aparece_ao_dono_e_so_se_toda_linha_e_registro(abre):
    def contagens(*papeis, **dados):
        html = abre(dados, *papeis, nome="changelist")
        return [re.sub(r"<[^>]+>|\s", "", celula) for celula in re.findall(r'<td[^>]*field-(?:items|errors)_count_display.*?</td>', html, re.S)]

    assert contagens("Dono", "Gerente", items=[LINHA] * 7, reconciliation_errors=[]) == ["7", "0"]
    assert contagens("Dono", "Gerente", items=[LINHA, MARCA], reconciliation_errors=[None]) == ["-", "-"]
    assert contagens("Gerente", items=[LINHA], reconciliation_errors=[LINHA]) == []
