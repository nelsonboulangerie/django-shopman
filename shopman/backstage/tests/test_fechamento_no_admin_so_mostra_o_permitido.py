"""Admin, "Fechamentos do dia": o caixa e a conciliação são só do dono (29/12/2026).

A tela escondia uma chave pelo nome, e a conciliação da noite grava outras duas no mesmo
registro. Agora a tela declara a forma do que se pode mostrar, e o resto não aparece.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import pytest
from django.contrib import admin
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.test import RequestFactory
from django.urls import reverse

from shopman.backstage.admin import closing as tela
from shopman.backstage.models import DayClosing
from shopman.backstage.services import closing as servico
from shopman.shop.models import QualityGrade, Shop

pytestmark = pytest.mark.django_db

DO_DONO = {
    "cash_shift_summary": {"totals": {"expected_amount_q": 51230, "counted_q": 51007, "difference_q": -223}},
    "financial_reconciliation": {"order_gross_q": 987654, "cash_ledger": {"ledger_net_q": 51230}},
    "financial_reconciliation_errors": [{"code": "cash_ledger_mismatch", "context": {"difference_q": -731}}],
    "chave_que_ainda_nao_existe": {"total_q": 424242},
}
SEGREDOS = (*DO_DONO, "51230", "51007", "-223", "987654", "731", "424242", "difference_q")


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
        data={"items": [{"sku": "PAO-FRANCES", "qty_reported": 3}], "production_summary": {"massa-27": {"recipe_ref": "massa-27", "finished": 9}}, **DO_DONO},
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


# Quem lê o quê do caixa de um dia fechado. A tela do Fim do dia e a API que a alimenta são a
# outra metade: test_conferencia_do_caixa_so_do_dono.py e sessionClosing.donoVeConferencia.
CAIXA = {"esperado": "51230", "contado": "51007", "diferença": "-223"}
QUEM_LE = {"Dono": set(CAIXA), "Gerente": set(), "Caixa": set()}


@pytest.mark.parametrize("papel", QUEM_LE)
def test_quem_le_o_caixa_do_dia_fechado_no_admin(client, pessoa, registro, papel):
    pessoa(papel, *(["Gerente"] if papel == "Dono" else []))
    if papel == "Caixa":
        assert client.get(reverse("admin:backstage_dayclosing_change", args=[registro.pk])).status_code == 403
        return
    paginas = _paginas(client, registro)

    assert {nome for nome, valor in CAIXA.items() if valor in paginas["registro"]} == QUEM_LE[papel]
    lidos = {nome: [s for s in SEGREDOS if s in html] for nome, html in paginas.items()}
    assert lidos == {"lista": [], "registro": list(SEGREDOS) if papel == "Dono" else [], "histórico": []}
    assert "PAO-FRANCES" in paginas["registro"] and "massa-27" in paginas["registro"]


def test_o_filtro_pelo_endereco_nao_responde_sobre_o_valor_escondido(client, pessoa, registro):
    """``?data__...__lt=0`` na lista dizia sim ou não sobre a diferença do caixa."""
    sonda = {"data__cash_shift_summary__totals__difference_q__lt": "0"}
    pessoa("Gerente")
    assert client.get(reverse("admin:backstage_dayclosing_changelist"), sonda).status_code == 400


def test_o_registro_nao_tem_exportacao(pessoa):
    from shopman.shop.backup.registry import entries

    request = RequestFactory().get("/admin/")
    request.user = pessoa("Gerente")
    assert admin.site._registry[DayClosing].get_actions(request) == {}
    assert DayClosing not in {entry.resource_class._meta.model for entry in entries()}


PLANTADO = {"plantada_solta": 424242, "plantada_dentro": {"total_q": 424242}, "plantada_lista": [{"total_q": 424242}]}


def _exemplo(forma, caminho: str, folha):
    """Um registro com a forma declarada e uma chave desconhecida em cada nível dela."""
    if forma is tela.VALUE:
        return folha(caminho)
    if isinstance(forma, list):
        return [_exemplo(forma[0], f"{caminho}.0", folha), [424242]]
    return {**{k: _exemplo(f, f"{caminho}.{k}", folha) for k, f in forma.items()}, **PLANTADO}


def _forma() -> dict:
    QualityGrade.objects.get_or_create(ref="grau-a", defaults={"label": "A", "rank": 1})
    forma = getattr(tela, "shared_shape", None)
    assert forma, "a tela declara a forma do que a gerência lê"
    return forma()


def test_chave_desconhecida_nao_aparece_em_nivel_nenhum(client, pessoa, registro):
    forma, valores = _forma(), []
    pessoa("Gerente")
    for folha in (lambda caminho: PLANTADO, lambda caminho: valores.append(caminho) or caminho):
        registro.data = _exemplo(forma, "r", folha)
        registro.save(update_fields=["data"])
        html = _paginas(client, registro)["registro"]
        assert [s for s in ("424242", "plantada", "total_q") if s in html] == []
    assert valores and [v for v in valores if f"{v}&quot;" not in html] == [], "o declarado aparece"


def test_a_contagem_que_o_fechamento_grava_cabe_na_forma():
    """Campo novo da contagem nasce escondido: quem o cria decide se a gerência o lê."""
    forma = _forma()
    linha = servico._snapshot(
        SimpleNamespace(sku="PAO"), qty_reported=3, qty_before=Decimal("3"), qty_unsold=3,
        qty_expired=Decimal("1"), qty_nonconforming=Decimal("0"), reserved=[{"order_ref": "P1", "qty": 1}],
    )
    assert tela.only_declared({"items": [linha]}, forma) == {"items": [linha]}
