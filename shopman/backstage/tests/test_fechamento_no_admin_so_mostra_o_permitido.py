"""Admin, "Fechamentos do dia": o caixa e a conciliação são só do dono (29/12/2026).

A gerência não lê o registro bruto: o que a projeção não tem como campo não existe na página.
"""

from datetime import date

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.urls import reverse

from shopman.backstage.models import DayClosing
from shopman.shop.models import QualityGrade, Shop

pytestmark = pytest.mark.django_db

MARCA = 424242
PLANTADO = {"solta": MARCA, "total_q": {"finished": MARCA}, "*": [{"sku": MARCA, "total_q": MARCA}], "finished_q": str(MARCA)}
DO_DONO = {
    "cash_shift_summary": {"totals": {"expected_amount_q": 51230, "counted_q": 51007, "difference_q": -223}},
    "financial_reconciliation": {"order_gross_q": 987654, "cash_ledger": {"ledger_net_q": 51230}},
    "financial_reconciliation_errors": [{"code": "cash_ledger_mismatch", "context": {"difference_q": -731}}],
}
SEGREDOS = (*DO_DONO, "51230", "51007", "-223", "987654", "731", "difference_q", str(MARCA))


def _dados() -> dict:
    """O que o fechamento grava, com a marca numa chave desconhecida em cada nível."""
    reserva = [{"order_ref": "P1", "qty": 1, **PLANTADO}]
    return {
        "items": [
            {"sku": sku, "qty_reported": 3, "qty_expired": 1, "qty_nonconforming": 0, "reserved": reserva, **PLANTADO}
            for sku in ("PAO-FRANCES", "*", "total_q")
        ],
        "expired_materials": [{
            "sku": "CREME", "name": "Creme", "unit": "kg", "qty_expired": 0.7, "qty_remaining": 0.3, "reserved": reserva, **PLANTADO,
        }],
        "production_summary": PLANTADO | {
            ref: {**PLANTADO, "recipe_ref": ref, "output_sku": f"SKU-{ref}", "planned": 10, "finished": 8.5, "loss": 1.5,
                  "quality": {"grau-a": MARCA, **PLANTADO}}
            for ref in ("massa-27", "*", "finished")
        },
        "reconciliation_errors": [{"sku": "BRIOCHE", "sold": 12, "available": 10, "deficit": 2, **PLANTADO}],
        **DO_DONO, **PLANTADO,
    }


@pytest.fixture
def pessoa(client):
    Shop.objects.create(name="Loja")
    call_command("setup_groups", verbosity=0)

    def entra(*papeis: str) -> None:
        user = User.objects.create_user(papeis[0].lower(), password="x", is_staff=True)
        user.groups.set(Group.objects.filter(name__in=papeis))
        client.force_login(user)

    return entra


@pytest.fixture
def registro():
    QualityGrade.objects.create(ref="*", label="Especial", rank=300)
    return DayClosing.objects.create(date=date(2026, 12, 28), closed_by=User.objects.create_user("joyce"), data=_dados())


def _pagina(client, nome: str, *args) -> str:
    response = client.get(reverse(f"admin:backstage_dayclosing_{nome}", args=args))
    assert response.status_code == 200
    return response.content.decode()


# A tela do Fim do dia e a API são a outra metade: test_conferencia_do_caixa_so_do_dono.
@pytest.mark.parametrize(("papeis", "le"), [(("Dono", "Gerente"), list(SEGREDOS)), (("Gerente",), [])])
def test_quem_le_o_caixa_do_dia_fechado_no_admin(client, pessoa, registro, papeis, le):
    pessoa(*papeis)
    paginas = [_pagina(client, "changelist"), _pagina(client, "change", registro.pk), _pagina(client, "history", registro.pk)]
    assert [[s for s in SEGREDOS if s in html] for html in paginas] == [[], le, []]


def test_a_gerente_le_a_contagem_e_a_producao(client, pessoa, registro):
    pessoa("Gerente")
    html = _pagina(client, "change", registro.pk)
    for linha in (
        "PAO-FRANCES: contado 3, perda 1", "*: contado 3, perda 1", "total_q: contado 3, perda 1",
        "Creme: Baixou 700", "massa-27 (SKU-massa-27): planejado 10, feito 8,5, perda 1,5",
        "* (SKU-*): planejado 10", "finished (SKU-finished): planejado 10", "BRIOCHE: vendido 12, disponível 10, déficit 2",
    ):
        assert linha in html, linha


@pytest.mark.parametrize("dados", [[{"sku": "PAO-ANTIGO", "qty_reported": 3, "qty_loss": 2, **PLANTADO}], PLANTADO, {}, []])
def test_o_dia_antigo_mostra_so_o_que_tem_campo(client, pessoa, registro, dados):
    registro.data = dados
    registro.save(update_fields=["data"])
    pessoa("Gerente")
    html = _pagina(client, "change", registro.pk)
    assert str(MARCA) not in html
    assert ("PAO-ANTIGO: contado 3, perda 2" if dados and isinstance(dados, list) else "Nada contado nem produzido.") in html


@pytest.mark.parametrize(("papel", "status"), [("Gerente", 400), ("Caixa", 403)])
def test_o_filtro_pelo_endereco_nao_responde_sobre_o_valor_escondido(client, pessoa, registro, papel, status):
    pessoa(papel)
    sonda = {"data__cash_shift_summary__totals__difference_q__lt": "0"}
    assert client.get(reverse("admin:backstage_dayclosing_changelist"), sonda).status_code == status
