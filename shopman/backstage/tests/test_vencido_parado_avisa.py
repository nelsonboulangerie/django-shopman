"""O insumo da casa vencido e parado avisa, uma vez, quem pode dar baixa nele (#5904)."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from django.contrib.auth.models import Group, User
from django.core.management import call_command
from django.utils import timezone
from shopman.craftsman.models import Recipe
from shopman.stockman import stock
from shopman.stockman.models import Batch, Position

from shopman.backstage.models import OperatorAlert

from .test_massa_que_vence_vira_perda import _conta, _envelhecer, _vencer, pessoa  # noqa: F401
from .test_massa_vai_para_o_estoque import MASSA, _fazer, casa  # noqa: F401
from .test_vencido_da_casa_no_fechamento import FECHAMENTO, _fechar, gerente  # noqa: F401

pytestmark = pytest.mark.django_db

AVISOS = "/api/v1/backstage/alerts/"
TIPO = "in_house_stock_expired"


def _varrer(*args):
    call_command("sweep_unrealized_production", *args)


def _abertos():
    return list(OperatorAlert.objects.filter(type=TIPO, resolved_at__isnull=True))


def _visto():
    OperatorAlert.objects.filter(type=TIPO).update(acknowledged=True)


def _lote(ref: str, dias: int, quantia: str, onde: str = "deposito") -> None:
    Batch.objects.get_or_create(ref=ref, defaults={"sku": MASSA, "expiry_date": timezone.localdate() - timedelta(days=dias)})
    stock.receive(quantity=Decimal(quantia), sku=MASSA, position=Position.objects.get(ref=onde), batch=ref, reason="teste")


def _creme_sem_lote(numero: int) -> None:
    """Um creme de 2 dias, 50 g sem lote no depósito há 9 dias."""
    sku = f"CREME-{numero:02d}"
    Recipe.objects.create(
        ref=sku.lower(), name=f"Creme {numero:02d}", output_sku=sku, batch_size=Decimal("1"),
        meta={"output_unit": "g", "shelf_life_days": 2},
    )
    deposito = Position.objects.get(ref="deposito")
    _envelhecer(stock.receive(quantity=Decimal("50"), sku=sku, position=deposito, reason="seed"), 9)


def test_um_aviso_so_com_todos_e_sem_repetir_a_cada_varredura(casa):  # noqa: F811
    for numero in range(15):
        _creme_sem_lote(numero)
    _varrer("--dry-run")
    assert not _abertos(), "a prévia não grava"
    _varrer()
    assert len(_abertos()) == 1, "o vencido parado aparece para alguém, num aviso só"
    [aviso] = _abertos()
    assert "Creme 00, 50 g" in aviso.message and "e mais 10" in aviso.message
    _visto()
    for _ in range(3):
        _varrer()
    [mesmo] = _abertos()
    assert (mesmo.pk, mesmo.rev, mesmo.acknowledged) == (aviso.pk, aviso.rev, True)
    _creme_sem_lote(15)
    _varrer()
    [volta] = _abertos()
    assert volta.pk == aviso.pk and not volta.acknowledged and "e mais 11" in volta.message


def test_cada_grupo_sozinho_recebe_se_e_so_se_abre_a_tela_do_botao(client, casa):  # noqa: F811
    call_command("setup_groups")
    _lote("L1", 1, "1000")
    _varrer()
    recebem = set()
    for grupo in Group.objects.all():
        user = User.objects.create_user(f"do-grupo-{grupo.pk}", password="pw", is_staff=True)
        user.groups.add(grupo)
        client.force_login(user)
        resposta = client.get(AVISOS)
        avisos = [a for a in resposta.json().get("alerts", []) if a["type"] == TIPO] if resposta.status_code == 200 else []
        assert bool(avisos) == (client.get(FECHAMENTO).status_code == 200), grupo.name
        if avisos:
            recebem.add(grupo.name)
            [botao] = [acao for acao in avisos[0]["actions"] if acao["label"] == "Abrir o fechamento do dia"]
            assert botao["href"].endswith("/session/closing"), botao
    assert recebem == {"Gerente"}


def test_a_identidade_do_aviso_e_o_lote(casa):  # noqa: F811
    outra = Position.objects.create(ref="camara", name="Câmara", is_saleable=False)
    _lote("L1", 1, "1000")
    _varrer()
    _visto()
    _lote("L1", 1, "500", onde=outra.ref)
    _varrer()
    assert [aviso.acknowledged for aviso in _abertos()] == [True], "o mesmo lote em outro lugar não volta"
    assert "Massa Campagne, 1.500 g" in _abertos()[0].message
    _lote("L2", 1, "500")
    _varrer()
    assert [aviso.acknowledged for aviso in _abertos()] == [False], "outro lote do mesmo dia volta"
    _lote("L3", 2, "2000")
    _varrer()
    [aviso] = _abertos()
    for dias, quantia in ((2, "2.000 g"), (1, "2.000 g")):
        assert f"Massa Campagne, {quantia}, valia até {timezone.localdate() - timedelta(days=dias):%d/%m/%Y}" in aviso.message


def test_o_que_vence_hoje_ou_esta_na_vitrine_nao_avisa(casa):  # noqa: F811
    _lote("HOJE", 0, "1000")
    _varrer()
    assert not _abertos()


def test_o_fechamento_que_tira_o_vencido_fecha_o_aviso(client, gerente, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    _vencer()
    _varrer()
    assert len(_abertos()) == 1
    _fechar(client, **{MASSA: "1000"})
    assert not _abertos()


def test_a_contagem_que_tira_o_vencido_fecha_o_aviso(client, pessoa, casa):  # noqa: F811
    _fazer(casa, MASSA, 1000)
    _vencer()
    _varrer()
    assert len(_abertos()) == 1
    assert _conta(client, "0").status_code == 200
    assert not _abertos()
