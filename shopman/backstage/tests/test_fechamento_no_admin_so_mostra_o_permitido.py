"""Admin, "Fechamentos do dia": o caixa e a conciliação são só do dono (29/12/2026).

A tela escondia uma chave pelo nome, e a conciliação da noite grava outras duas no mesmo
registro: a gerência lia os totais do caixa. Agora a lista é a do que se pode mostrar.
"""

from __future__ import annotations

from datetime import date

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import RequestFactory
from django.urls import reverse

from shopman.backstage.models import DayClosing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

DO_DONO = {
    "cash_shift_summary": {"totals": {"expected_amount_q": 51230, "difference_q": -200}},
    "financial_reconciliation": {"order_gross_q": 987654, "cash_ledger": {"ledger_net_q": 51230}},
    "financial_reconciliation_errors": [{"code": "cash_ledger_mismatch", "context": {"difference_q": -731}}],
    "chave_que_ainda_nao_existe": {"total_q": 424242},
}
SEGREDOS = (*DO_DONO, "51230", "987654", "731", "424242", "difference_q")


@pytest.fixture
def pessoa(client):
    Shop.objects.create(name="Loja")
    call_command("setup_groups", verbosity=0)

    def entra(*papeis: str) -> User:
        user = User.objects.create_user(papeis[0].lower(), password="x", is_staff=True)
        user.groups.set(Group.objects.filter(name__in=papeis))
        client.force_login(user)
        return user

    return entra


@pytest.fixture
def registro():
    return DayClosing.objects.create(
        date=date(2026, 12, 28),
        closed_by=User.objects.create_user("joyce"),
        data={"items": [{"sku": "PAO-FRANCES", "qty_reported": 3}], "production_summary": {"massa-27": {}}, **DO_DONO},
    )


def _paginas(client, registro) -> dict[str, str]:
    urls = {
        "lista": reverse("admin:backstage_dayclosing_changelist"),
        "registro": reverse("admin:backstage_dayclosing_change", args=[registro.pk]),
        "histórico": reverse("admin:backstage_dayclosing_history", args=[registro.pk]),
    }
    respostas = {nome: client.get(url) for nome, url in urls.items()}
    assert {nome: r.status_code for nome, r in respostas.items()} == dict.fromkeys(urls, 200)
    return {nome: r.content.decode() for nome, r in respostas.items()}


def test_a_gerente_le_a_contagem_e_a_producao_e_nada_do_dinheiro(client, pessoa, registro):
    pessoa("Gerente")
    paginas = _paginas(client, registro)

    vazou = {nome: [s for s in SEGREDOS if s in html] for nome, html in paginas.items()}
    assert vazou == {"lista": [], "registro": [], "histórico": []}
    assert "PAO-FRANCES" in paginas["registro"] and "massa-27" in paginas["registro"]


def test_o_dono_le_o_registro_inteiro(client, pessoa, registro):
    pessoa("Dono", "Gerente")
    html = _paginas(client, registro)["registro"]

    assert [s for s in SEGREDOS if s not in html] == []


def test_o_filtro_pelo_endereco_nao_responde_sobre_o_valor_escondido(client, pessoa, registro):
    """``?data__...__lt=0`` na lista dizia sim ou não sobre a diferença do caixa."""
    sonda = {"data__cash_shift_summary__totals__difference_q__lt": "0"}
    lista = reverse("admin:backstage_dayclosing_changelist")

    pessoa("Gerente")
    assert client.get(lista, sonda).status_code == 400


def test_o_registro_nao_tem_exportacao(pessoa):
    from shopman.shop.backup.registry import entries

    request = RequestFactory().get("/admin/")
    request.user = pessoa("Gerente")
    assert admin.site._registry[DayClosing].get_actions(request) == {}
    assert DayClosing not in {entry.resource_class._meta.model for entry in entries()}
