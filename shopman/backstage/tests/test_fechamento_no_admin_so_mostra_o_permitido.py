"""Admin, "Fechamentos do dia": quem não confere o caixa não recebe nada dos dados do registro (29/12/2026)."""

from datetime import date

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.urls import reverse

from shopman.backstage.models import DayClosing
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

MARCA = "424242"
LINHA = {"sku": MARCA, f"k{MARCA}": int(MARCA), "nivel": {f"k{MARCA}": [int(MARCA), {"fundo": MARCA}]}}
LISTAS = ("items", "expired_materials", "reconciliation_errors", "financial_reconciliation_errors", MARCA)
DICIONARIOS = ("production_summary", "cash_shift_summary", "financial_reconciliation", f"nova_{MARCA}")
CHEIO = {chave: [LINHA] for chave in LISTAS} | {chave: {MARCA: LINHA} for chave in DICIONARIOS}
FRASE = "Os dados deste fechamento ficam com quem confere o caixa."


@pytest.fixture
def abre(client):
    Shop.objects.create(name="Loja")
    call_command("setup_groups", verbosity=0)
    registro = DayClosing.objects.create(date=date(2026, 12, 28), closed_by=User.objects.create_user("joyce"))
    client.raise_request_exception = False

    def pagina(dados, *papeis: str, nome: str = "change", status: int = 200, **query) -> str:
        DayClosing.objects.update(data=dados)
        user, _novo = User.objects.get_or_create(username="pessoa", is_staff=True)
        user.groups.set(Group.objects.filter(name__in=papeis))
        client.force_login(user)
        response = client.get(reverse(f"admin:backstage_dayclosing_{nome}", args=() if nome == "changelist" else (registro.pk,)), query)
        assert response.status_code == status
        return response.content.decode()

    return pagina


@pytest.mark.parametrize("dados", [CHEIO, [LINHA], MARCA, int(MARCA), {"items": LINHA, "reconciliation_errors": int(MARCA)}])
def test_nada_do_registro_chega_a_gerencia_e_o_dono_le_tudo(abre, settings, dados):
    settings.SHOPMAN_PRODUCTION_BASE_URL = "https://producao.exemplo"
    paginas = {nome: abre(dados, "Gerente", nome=nome) for nome in ("changelist", "change", "history")}
    assert [nome for nome, html in paginas.items() if MARCA in html] == []
    assert f"{FRASE} A produção do dia está em" in paginas["change"]
    assert "https://producao.exemplo/reports?date_from=2026-12-28" in paginas["change"]
    assert abre(dados, "Dono", "Gerente").count(MARCA) >= str(dados).count(MARCA)


def test_sem_o_endereco_da_producao_a_frase_nao_promete_o_relatorio(abre):
    html = abre(CHEIO, "Gerente")
    assert FRASE in html and "A produção do dia está em" not in html


@pytest.mark.parametrize(("papel", "status"), [("Gerente", 400), ("Caixa", 403)])
@pytest.mark.parametrize("filtro", ["data__cash_shift_summary__totals__difference_q__lt", "data__items__0__sku", "data"])
def test_o_filtro_pelo_endereco_nao_responde_sobre_o_registro(abre, papel, status, filtro):
    abre(CHEIO, papel, nome="changelist", status=status, **{filtro: "0"})
