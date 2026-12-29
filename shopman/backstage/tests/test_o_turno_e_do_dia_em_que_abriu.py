"""O turno de caixa é do dia em que abriu, mesmo contado depois; e todo turno fechado é de um dia só (29/12/2026)."""

import random
from datetime import date, datetime
from functools import partial

import pytest
from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone
from shopman.cashman import services as cash
from shopman.cashman.models import Shift, Terminal

from shopman.backstage.models import DayClosing
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.services import closing as service

from .test_day_closing_reconciliation import closing_user  # noqa: F401
from .test_o_que_se_baixa_e_do_dia_fechado import relogio  # noqa: F401

pytestmark = pytest.mark.django_db
_dia = partial(date, 2026, 12)


@pytest.fixture
def turno(relogio, closing_user):  # noqa: F811
    def abre(dia: int):
        relogio(dia, 8)
        return cash.open_shift(operator=closing_user, terminal=Terminal.default(), float_q=1000)
    def conta(shift, dia: int, hora: int):
        relogio(dia, hora)
        return cash.close_shift(shift, counted_q=1000, actor=closing_user) and shift.pk

    return abre, conta


def _grava(user, dia: int) -> list[int]:
    resumo = service._cash_shift_summary(_dia(dia))
    DayClosing.objects.create(date=_dia(dia), closed_by=user, data={"cash_shift_summary": resumo})
    return [linha["id"] for linha in resumo["closed_shifts"]]


def _fecha(client, dia: int):
    return client.post("/api/v1/backstage/closing/", {"closing_date": f"2026-12-{dia}", "quantities": {}, "nothing_to_count": True}, content_type="application/json")


def _um_caso(sorteio: random.Random, user, caixas) -> list[str]:
    """Três turnos e três dias, contados e fechados numa ordem sorteada; no fim, um quarto dia fecha o que sobrou."""
    turnos = Shift.objects.bulk_create(
        Shift(terminal=caixa, opened_by=user, opened_at=timezone.make_aware(datetime(2026, 12, sorteio.randint(10, 12), 8))) for caixa in caixas)
    passos, guardado = [*turnos, 10, 11, 12], {}
    sorteio.shuffle(passos)
    for passo in [*passos, 13]:
        if isinstance(passo, int):
            guardado[passo] = _grava(user, passo)
        else:
            Shift.objects.filter(pk=passo.pk).update(status="closed", closed_at=timezone.make_aware(datetime(2026, 12, 13, 7)))
    dias = {turno.pk: [dia for dia, ids in guardado.items() if turno.pk in ids] for turno in turnos}
    erros = [f"{turno}: {dias[turno.pk]}" for turno in turnos if len(dias[turno.pk]) != 1 or dias[turno.pk][0] < turno.opened_at.day]
    lido = {dia: [turno.pk for turno in getattr(service, "shifts_of_day", lambda dia: [])(_dia(dia))] for dia in guardado}
    return erros + ([] if lido == guardado else [f"a tela lê {lido}, o registro guardou {guardado}"])


def test_sorteio_cada_turno_contado_entra_em_um_registro_so(closing_user):  # noqa: F811
    caixas, erros = [Terminal.objects.create(ref=f"caixa-{n}", label=f"Caixa {n}") for n in range(3)], []
    for semente in range(500):
        with transaction.atomic():
            erros += [f"semente {semente}: {erro}" for erro in _um_caso(random.Random(semente), closing_user, caixas)]
            transaction.set_rollback(True)
    assert erros == []


@pytest.mark.parametrize("com_a_gaveta_aberta", [(), (28,), (28, 29)])
def test_a_gaveta_do_28_contada_no_29(client, turno, closing_user, relogio, com_a_gaveta_aberta):  # noqa: F811
    (abre, conta), dono = turno, User.objects.create_superuser("dono", password="x")
    client.force_login(closing_user)

    def le(quem) -> list:
        return [(linha.shift_id, getattr(linha, "late_display", "")) for linha in build_day_closing(operator=quem, day=_dia(entra)).cash_review]
    gaveta = abre(28)
    for dia in com_a_gaveta_aberta:
        relogio(dia, 19)
        assert _fecha(client, dia).status_code == 200
    pk, entra = conta(gaveta, 29, 20), 28 + len(com_a_gaveta_aberta)
    aviso = "Aberto em 28/12, contado em 29/12 às 20h." if com_a_gaveta_aberta else ""
    relogio(max(entra, 29), 21)
    assert (le(dono), le(closing_user)) == ([(pk, aviso)], [(pk, "")])
    assert (_fecha(client, entra).status_code, le(dono)) == (200, [(pk, aviso)])


def test_a_contagem_que_chega_no_meio_da_gravacao_entra_no_dia_seguinte(turno, closing_user, monkeypatch):  # noqa: F811
    conta, gaveta, resumo = turno[1], turno[0](28), service._cash_shift_summary
    monkeypatch.setattr(service, "_cash_shift_summary", lambda dia: (resumo(dia), dia.day == 28 and conta(gaveta, 29, 7))[0])
    assert (_grava(closing_user, 28), _grava(closing_user, 29)) == ([], [gaveta.pk])


def test_o_turno_do_28_que_o_29_ja_guardou_nao_volta_no_28(turno, closing_user, relogio):  # noqa: F811
    DayClosing.objects.create(date=_dia(29), closed_by=closing_user, data={"cash_shift_summary": {"closed_shifts": [{"id": turno[1](turno[0](28), 29, 7)}]}})
    linha = build_day_closing(operator=User.objects.create_superuser("dono"), day=_dia(29)).cash_review[0]
    assert (_grava(closing_user, 28), getattr(linha, "late_display", "")) == ([], "Aberto em 28/12, contado em 29/12 às 7h.")


def test_varredura_o_registro_do_28_da_so_um_de_tres_resultados(client, turno, closing_user, relogio, monkeypatch):  # noqa: F811
    pk, erros, dono = turno[1](turno[0](28), 28, 19), [], User.objects.create_superuser("dono")
    bom, sumiu, recusa = {"id": pk}, {"id": 10**6}, "Não consegui ler o Fim do dia de 28/12/2026, e nenhum dia fecha antes de ele ser corrigido. Chame o suporte."
    lixo = ([bom, "x"], ["x", bom], [sumiu], [bom, sumiu], [{}], [None], [{"id": str(pk)}], [{"id": True}], [{"id": [pk]}], "x", 7, {}, None)
    casos = [({"cash_shift_summary": {"closed_shifts": [bom]}}, "ready"), *((data, "empty") for data in ({}, {"cash_shift_summary": {}}, {
        "cash_shift_summary": {"closed_shifts": []}})), *((data, "unreadable") for data in ("x", [bom], *({"cash_shift_summary": resumo} for resumo in (
            None, "x", [bom], *({"closed_shifts": linhas} for linhas in lixo)))))]
    monkeypatch.setattr(service.logger, "error", lambda texto, *args: erros.append(texto % args))
    client.force_login(closing_user)
    relogio(29, 19)
    for data, le in casos:
        erros.clear()
        DayClosing.objects.update_or_create(date=_dia(28), defaults={"closed_by": closing_user, "data": data})
        assert build_day_closing(operator=dono, day=_dia(28)).cash_review_state == le, data
        with transaction.atomic():
            resposta = _fecha(client, 29)
            entrou = [linha["id"] for dia in DayClosing.objects.filter(date=_dia(29)) for linha in dia.data["cash_shift_summary"]["closed_shifts"]]
            assert (resposta.status_code, resposta.json().get("detail"), entrou, {*erros}) == {"ready": (200, None, [], set()), "empty": (
                200, None, [pk], set()), "unreadable": (409, recusa, [], {"closing.unreadable_record day=2026-12-28"})}[le], data
            transaction.set_rollback(True)
