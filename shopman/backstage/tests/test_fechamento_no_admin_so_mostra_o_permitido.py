"""Admin, "Fechamentos do dia": a gerência lê só o que tem campo, e linha estragada não derruba a página (29/12/2026)."""

from datetime import date
from functools import reduce
from operator import getitem

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.urls import reverse

from shopman.backstage.models import DayClosing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

MARCA = 424242
PLANTADO = {"solta": MARCA, "total_q": {"finished": MARCA}, "*": [{"sku": MARCA}], "finished_q": str(MARCA), "quality": {"a": MARCA}}
DO_DONO = {"cash_shift_summary": {"totals": {"expected_q": 51230, "difference_q": -223}}, "financial_reconciliation_errors": [{"difference_q": -731}]}
SEGREDOS = (*DO_DONO, "51230", "-223", "731", "difference_q", str(MARCA))
LINHAS = {
    "items": "total_q: contado 3, perda 1", "expired_materials": "Mel: Baixou 700 g. Ficou no estoque 300 g, com 100 g em reserva.",
    "production_summary": "* (SKU-*): planejado 10, feito 8,5, perda 1,5", "reconciliation_errors": "BRIOCHE: vendido 12, disponível 10, déficit 2",
}


def _dados(mais: dict) -> dict:
    """O que o fechamento grava, com ``mais`` em cada linha; a última linha de cada lista é a de ``LINHAS``."""
    baixa = {"unit": "kg", "qty_expired": 0.7, "qty_remaining": 0.3, **mais}
    feito = {**mais, "planned": 10, "finished": 8.5, "loss": 1.5}
    return {
        "items": [{"sku": sku, "qty_reported": 3, "qty_expired": 1, **mais} for sku in ("PAO", "total_q")],
        "expired_materials": [{"sku": nome, "name": nome, "reserved": [{"qty": 0.1, **mais}], **baixa} for nome in ("Creme", "Mel")],
        "production_summary": {ref: {"recipe_ref": ref, "output_sku": f"SKU-{ref}", **feito} for ref in ("massa", "*")},
        "reconciliation_errors": [{"sku": sku, "sold": 12, "available": 10, "deficit": 2, **mais} for sku in ("BAGUETE", "BRIOCHE")],
    }


@pytest.fixture
def abre(client):
    Shop.objects.create(name="Loja")
    call_command("setup_groups", verbosity=0)
    registro = DayClosing.objects.create(date=date(2026, 12, 28), closed_by=User.objects.create_user("joyce"))

    def pagina(dados, *papeis: str, nome: str = "change", status: int = 200, **query) -> str:
        DayClosing.objects.update(data=dados)
        user, _novo = User.objects.get_or_create(username="pessoa", is_staff=True)
        user.groups.set(Group.objects.filter(name__in=papeis))
        client.force_login(user)
        response = client.get(reverse(f"admin:backstage_dayclosing_{nome}", args=() if nome == "changelist" else (registro.pk,)), query)
        assert response.status_code == status
        return response.content.decode().replace("\xa0", " ")

    return pagina


@pytest.mark.parametrize(("papeis", "le"), [(("Dono", "Gerente"), list(SEGREDOS)), (("Gerente",), [])])
def test_quem_le_o_caixa_do_dia_fechado_no_admin(abre, papeis, le):
    paginas = [abre(_dados(PLANTADO) | DO_DONO | PLANTADO, *papeis, nome=nome) for nome in ("changelist", "change", "history")]
    assert [[s for s in SEGREDOS if s in html] for html in paginas] == [[], le, []]
    assert le or [linha for linha in LINHAS.values() if linha not in paginas[1]] == []


def _pontos(no, caminho=()):
    """Cada lista, linha e campo do registro, menos a última linha de cada lista, que fica inteira."""
    if caminho:
        yield caminho
    for chave, filho in no.items() if isinstance(no, dict) else enumerate(no[:1]) if isinstance(no, list) else ():
        if chave != "*":
            yield from _pontos(filho, (*caminho, chave))


def test_varredura_lixo_em_um_ponto_tira_so_a_linha_dele(abre):
    for caminho in _pontos(_dados({})):
        texto = isinstance(reduce(getitem, caminho, _dados({})), str)
        for lixo in ({"nova": MARCA}, [MARCA], True, None, *((MARCA,) if texto else ("NaN", "1e999999", f"x{MARCA}"))):
            dados = _dados({})
            reduce(getitem, caminho[:-1], dados)[caminho[-1]] = lixo
            html = abre(dados, "Gerente")
            assert str(MARCA) not in html + (abre(dados, "Gerente", nome="changelist") if len(caminho) == 1 else ""), (caminho, lixo)
            assert "1 linha deste registro não pôde ser lida." in html, (caminho, lixo)
            assert [k for k, linha in LINHAS.items() if linha not in html] == ([caminho[0]] if len(caminho) == 1 else []), (caminho, lixo)


@pytest.mark.parametrize(("dados", "diz"), [
    ([{"sku": "ANTIGO", "qty_reported": 3, "qty_loss": 2, **PLANTADO}], "ANTIGO: contado 3, perda 2"), (PLANTADO, "Nada contado"),
    (_dados({}) | {"items": [{"sku": "X"}, {}]}, "2 linhas deste registro"), (str(MARCA), "1 linha deste registro"), ([], "Nada contado"),
])
def test_o_dia_antigo_ou_torto_abre_com_o_que_da_para_ler(abre, dados, diz):
    html = abre(dados, "Gerente")
    assert diz in html and str(MARCA) not in html


@pytest.mark.parametrize(("papel", "status"), [("Gerente", 400), ("Caixa", 403)])
def test_o_filtro_pelo_endereco_nao_responde_sobre_o_valor_escondido(abre, papel, status):
    abre({}, papel, nome="changelist", status=status, data__cash_shift_summary__totals__difference_q__lt="0")
