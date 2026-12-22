"""iFood Merchant: o Shopman como fonte única de "loja aberta" no iFood.

Antes deste módulo, o Shopman não chamava o módulo Merchant: o horário e as
pausas do iFood moravam no Portal do Parceiro, e nenhum vigia via o iFood fechar
com a casa aberta (polling caído) ou abrir com ela fechada. Estes testes travam
as três metades — gravação de horário/calendário, pausa do gestor e conferência —
contra um iFood falso. Nenhuma chamada sai para a API real.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.test import override_settings
from django.urls import reverse
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive

from shopman.shop.directives import IFOOD_MERCHANT_SYNC
from shopman.shop.handlers.ifood_merchant import (
    IFoodMerchantSyncHandler,
    on_shop_saved,
)
from shopman.shop.models import IFoodInterruption, IFoodInterruptionState, IFoodStoreStatus, Shop
from shopman.shop.services import ifood_http, ifood_merchant

pytestmark = pytest.mark.django_db

TZ = ZoneInfo("America/Sao_Paulo")
MID = "m-1"
BASE = f"/merchant/v1.0/merchants/{MID}"
ON = {"client_id": "cid", "client_secret": "sec", "merchant_id": MID, "merchant_sync_enabled": True}
OFF = {**ON, "merchant_sync_enabled": False}

WEEK = {
    day: {"open": "09:00", "close": "18:00"}
    for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday")
}
# Terça, 22/12/2026, 10:00 — loja aberta.
TUESDAY_10H = datetime(2026, 12, 22, 10, 0, tzinfo=TZ)


class _Resp:
    def __init__(self, status: int, body=None):
        self.status_code = status
        self._body = body
        self.text = "" if body is None else str(body)
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        if self._body is None:
            raise ValueError("sem corpo")
        return self._body


class FakeIFood:
    """O módulo Merchant de mentira: guarda horário, interrupções e status."""

    def __init__(self):
        self.shifts: list[dict] = []
        self.interruptions: list[dict] = []
        self.status: list[dict] = [{"operation": "DELIVERY", "available": True, "state": "OK", "validations": []}]
        self.calls: list[tuple[str, str, object]] = []
        self.next_id = 1
        self.override: dict[tuple[str, str], _Resp | None] = {}

    def request(self, method, path, *, label, idempotent=False, **kwargs):
        body = kwargs.get("json")
        self.calls.append((method, path, body))
        key = (method, path)
        if key in self.override:
            return self.override[key]
        if (method, path) == ("GET", f"{BASE}/opening-hours"):
            return _Resp(200, [{"shifts": list(self.shifts)}])
        if (method, path) == ("PUT", f"{BASE}/opening-hours"):
            self.shifts = [dict(shift, id=f"s{i}") for i, shift in enumerate(body["shifts"])]
            return _Resp(201, {"storeId": body["storeId"], "shifts": self.shifts})
        if (method, path) == ("GET", f"{BASE}/interruptions"):
            return _Resp(200, list(self.interruptions))
        if (method, path) == ("POST", f"{BASE}/interruptions"):
            created = {"id": f"int-{self.next_id}", **body}
            self.next_id += 1
            self.interruptions.append(created)
            return _Resp(201, created)
        if method == "DELETE" and path.startswith(f"{BASE}/interruptions/"):
            target = path.rsplit("/", 1)[1]
            self.interruptions = [i for i in self.interruptions if i["id"] != target]
            return _Resp(204)
        if (method, path) == ("GET", f"{BASE}/status"):
            return _Resp(200, self.status)
        raise AssertionError(f"chamada inesperada ao iFood: {method} {path}")

    def writes(self):
        return [call for call in self.calls if call[0] != "GET"]


@pytest.fixture
def fake(monkeypatch):
    fake = FakeIFood()
    monkeypatch.setattr(ifood_http, "request", fake.request)
    return fake


def _shop(**extra):
    return Shop.objects.create(name="Nelson", timezone="America/Sao_Paulo", opening_hours=WEEK, **extra)


def _closed(*entries):
    return {"closed_dates": list(entries)}


# ── 1. Horário e calendário → iFood ───────────────────────────────────────────


@override_settings(SHOPMAN_IFOOD=ON)
def test_grade_semanal_vira_turnos_do_ifood_e_domingo_fica_de_fora(fake):
    _shop()

    result = ifood_merchant.sync_store(now=TUESDAY_10H)

    assert result.hours_written is True
    put = [call for call in fake.calls if call[0] == "PUT"]
    assert len(put) == 1
    assert put[0][2]["storeId"] == MID
    shifts = put[0][2]["shifts"]
    assert {s["dayOfWeek"] for s in shifts} == {"MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY"}
    assert all(s["start"] == "09:00:00" and s["duration"] == 540 for s in shifts)


@override_settings(SHOPMAN_IFOOD=ON)
def test_horario_igual_ao_do_ifood_nao_e_regravado(fake):
    _shop()
    ifood_merchant.sync_store(now=TUESDAY_10H)
    fake.calls.clear()

    result = ifood_merchant.sync_store(now=TUESDAY_10H)

    assert result.hours_written is False
    assert fake.writes() == []


@override_settings(SHOPMAN_IFOOD=ON)
def test_feriado_vira_interrupcao_de_meia_noite_a_meia_noite_no_fuso_da_loja(fake):
    _shop(defaults=_closed({"date": "2026-12-25", "label": "Natal"}))

    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert len(fake.interruptions) == 1
    created = fake.interruptions[0]
    assert created["start"] == "2026-12-25T00:00:00"
    assert created["end"] == "2026-12-26T00:00:00"
    assert "Natal" in created["description"]
    record = IFoodInterruption.objects.get()
    assert record.state == IFoodInterruptionState.ACTIVE
    assert record.ifood_id == created["id"]


@override_settings(SHOPMAN_IFOOD=ON)
def test_feriado_ja_gravado_nao_duplica_e_sai_quando_o_calendario_reabre(fake):
    shop = _shop(defaults=_closed({"date": "2026-12-25", "label": "Natal"}))
    ifood_merchant.sync_store(now=TUESDAY_10H)
    ifood_merchant.sync_store(now=TUESDAY_10H)
    assert len(fake.interruptions) == 1

    shop.defaults = {}
    shop.save()
    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert fake.interruptions == []
    assert IFoodInterruption.objects.get().state == IFoodInterruptionState.REMOVED


@override_settings(SHOPMAN_IFOOD=ON)
def test_interrupcao_apagada_no_portal_e_recriada_enquanto_o_calendario_fecha(fake):
    _shop(defaults=_closed({"date": "2026-12-25", "label": "Natal"}))
    ifood_merchant.sync_store(now=TUESDAY_10H)
    fake.interruptions.clear()  # alguém apagou no Portal do Parceiro

    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert len(fake.interruptions) == 1


@override_settings(SHOPMAN_IFOOD=ON)
def test_ferias_longas_viram_blocos_de_ate_sete_dias(fake):
    # A interrupção do iFood dura no máximo 7 dias: 13 dias seguidos viram 7 + 6.
    Shop.objects.create(
        name="Sete dias",
        timezone="America/Sao_Paulo",
        opening_hours={**WEEK, "sunday": {"open": "09:00", "close": "13:00"}},
        defaults=_closed({"from": "2026-12-23", "to": "2027-01-04", "label": "Férias"}),
    )

    ifood_merchant.sync_store(now=TUESDAY_10H)

    spans = sorted((i["start"][:10], i["end"][:10]) for i in fake.interruptions)
    assert spans == [("2026-12-23", "2026-12-30"), ("2026-12-30", "2027-01-05")]


@override_settings(SHOPMAN_IFOOD=ON)
def test_domingo_sem_grade_nao_entra_nas_ferias(fake):
    # 28/12 (seg) a 02/01 (sáb) + 04/01: o domingo 03/01 já está fechado pelo horário.
    _shop(defaults=_closed({"from": "2026-12-28", "to": "2027-01-04", "label": "Férias"}))

    ifood_merchant.sync_store(now=TUESDAY_10H)

    spans = sorted((i["start"][:10], i["end"][:10]) for i in fake.interruptions)
    assert spans == [("2026-12-28", "2027-01-03"), ("2027-01-04", "2027-01-05")]


@override_settings(SHOPMAN_IFOOD=ON)
def test_fechamento_em_dia_sem_grade_nao_vira_interrupcao(fake):
    _shop(defaults=_closed({"date": "2026-12-27", "label": "Domingo qualquer"}))

    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert fake.interruptions == []


@override_settings(SHOPMAN_IFOOD=ON)
def test_loja_sem_grade_semanal_nao_governa_o_ifood(fake):
    Shop.objects.create(name="Sem grade", timezone="America/Sao_Paulo", opening_hours={})

    result = ifood_merchant.sync_store(now=TUESDAY_10H)

    assert result.skipped == "sem grade semanal"
    assert fake.calls == []


@override_settings(SHOPMAN_IFOOD=OFF)
def test_desligado_nada_e_gravado_nem_enfileirado(fake, django_capture_on_commit_callbacks):
    shop = _shop()

    with django_capture_on_commit_callbacks(execute=True):
        on_shop_saved(Shop, shop)
    result = ifood_merchant.sync_store(now=TUESDAY_10H)

    assert result.skipped == "desligado"
    assert fake.calls == []
    assert not Directive.objects.filter(topic=IFOOD_MERCHANT_SYNC).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_salvar_a_loja_enfileira_uma_gravacao_so(django_capture_on_commit_callbacks):
    shop = _shop()

    with django_capture_on_commit_callbacks(execute=True):
        on_shop_saved(Shop, shop)
        on_shop_saved(Shop, shop)

    assert Directive.objects.filter(topic=IFOOD_MERCHANT_SYNC, status="queued").count() == 1


def test_a_chave_nasce_desligada():
    from django.conf import settings

    assert settings.SHOPMAN_IFOOD.get("merchant_sync_enabled") is False


@override_settings(SHOPMAN_IFOOD=ON)
def test_sem_resposta_do_ifood_a_directive_repete(fake):
    _shop()
    fake.override[("GET", f"{BASE}/opening-hours")] = None  # recusa de borda esgotada

    with pytest.raises(DirectiveTransientError):
        IFoodMerchantSyncHandler().handle(message=Directive(topic=IFOOD_MERCHANT_SYNC, payload={}), ctx={})


@override_settings(SHOPMAN_IFOOD=ON)
def test_grade_recusada_pelo_ifood_nao_repete_e_avisa(fake):
    from shopman.backstage.models import OperatorAlert

    _shop()
    fake.override[("PUT", f"{BASE}/opening-hours")] = _Resp(400, {"error": {"message": "overlap"}})

    # Repetir não resolve: a Directive termina (sem exceção) e o Gestor fica sabendo.
    IFoodMerchantSyncHandler().handle(message=Directive(topic=IFOOD_MERCHANT_SYNC, payload={}), ctx={})

    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_SYNC_FAILED)
    assert "horário de funcionamento" in alert.message


@override_settings(SHOPMAN_IFOOD=ON)
def test_horario_recusado_nao_impede_a_pausa_de_chegar_ao_ifood(fake):
    """16/11/2026: o 403 do horário abortava a gravação antes da pausa do Gestor."""
    from shopman.backstage.models import OperatorAlert

    _shop()
    _ifood()
    fake.override[("GET", f"{BASE}/opening-hours")] = _Resp(
        403, {"error": {"code": "Forbidden", "message": "User is forbidden to access this resource"}}
    )

    _switch(False, "1h")
    result = ifood_merchant.sync_store(now=TUESDAY_10H)

    (interruption,) = fake.interruptions
    assert interruption["description"] == ifood_merchant.CHANNEL_OFF_DESCRIPTION
    assert result.created == 1 and result.failed == 1
    # O 403 é o módulo de loja que o iFood ainda não liberou: aviso, sem e-mail.
    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_MODULE_PENDING)
    assert alert.severity == "warning"
    assert "ainda não liberou o módulo de loja" in alert.message and "Portal do Parceiro" in alert.message
    assert not OperatorAlert.objects.filter(type=ifood_merchant.ALERT_SYNC_FAILED).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_pausa_recusada_de_vez_avisa_que_o_ifood_pode_seguir_aberto(fake):
    from shopman.backstage.models import OperatorAlert

    _shop()
    _ifood()
    fake.override[("GET", f"{BASE}/interruptions")] = _Resp(
        403, {"error": {"code": "Forbidden", "message": "User is forbidden to access this resource"}}
    )
    _switch(False, "1h")

    # O relógio fica dentro da hora desligada: o aviso lê o "agora" do sistema, e a data fixa
    # do teste (22/12/2026, 10h) passou a valer contra o relógio de verdade às 11h desse dia.
    with patch("django.utils.timezone.now", return_value=TUESDAY_10H + timedelta(minutes=5)):
        with pytest.raises(DirectiveTerminalError):
            IFoodMerchantSyncHandler().handle(message=Directive(topic=IFOOD_MERCHANT_SYNC, payload={}), ctx={})

        directive = Directive(topic=IFOOD_MERCHANT_SYNC, payload={}, last_error="[terminal] iFood merchant: HTTP 403")
        IFoodMerchantSyncHandler().on_terminal_failure(message=directive)

    # Com o canal desligado aqui, o 403 ainda é aviso (sem e-mail), e diz para pausar pelo Portal.
    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_MODULE_PENDING)
    assert alert.severity == "warning"
    assert "O iFood está desligado aqui: pause também pelo Portal." in alert.message


# ── 2. Toggle do canal → iFood ────────────────────────────────────────────────
#
# A pausa curta do gestor virou o toggle "Ativo" do card do canal, com período.
# Desligar o iFood no Gestor vira interrupção com o início e o fim do período;
# sem prazo, blocos de 7 dias renovados. Ligar nunca abre fora do horário da loja.


def _user(username="gerente", *perms):
    user = get_user_model().objects.create_user(username=username, password="x", is_staff=True)
    for codename in perms:
        user.user_permissions.add(Permission.objects.get(codename=codename))
    return get_user_model().objects.get(pk=user.pk)


def _ifood(**extra):
    from shopman.shop.models import Channel

    return Channel.objects.create(ref="ifood", name="iFood", **extra)


def _switch(is_active, period, *, now=TUESDAY_10H, reason="Loja cheia", **extra):
    from shopman.shop.services import channel_switch

    return channel_switch.request_switch(
        "ifood", is_active, period=period, reason=reason if not is_active else "", actor=None, now=now, **extra
    )


@override_settings(SHOPMAN_IFOOD=ON)
def test_desligar_por_1h_vira_interrupcao_com_o_fim_do_periodo(fake):
    _shop()
    _ifood()

    _switch(False, "1h")
    ifood_merchant.sync_store(now=TUESDAY_10H)

    (interruption,) = fake.interruptions
    assert interruption["start"] == "2026-12-22T10:01:00"  # já começou: próximo minuto
    assert interruption["end"] == "2026-12-22T11:00:00"
    assert interruption["description"] == ifood_merchant.CHANNEL_OFF_DESCRIPTION


@override_settings(SHOPMAN_IFOOD=ON)
def test_sem_prazo_vira_blocos_de_7_dias_renovados_pela_conferencia(fake):
    _shop()
    _ifood()
    _switch(False, "open")

    ifood_merchant.sync_store(now=TUESDAY_10H)
    assert [i["end"] for i in fake.interruptions] == ["2026-12-29T10:00:00"]

    # A menos de um dia do fim, o bloco seguinte é pedido, emendado no fim do atual.
    ifood_merchant.sync_store(now=TUESDAY_10H + timedelta(days=6, hours=12))
    assert [(i["start"], i["end"]) for i in fake.interruptions][-1] == (
        "2026-12-29T10:00:00", "2027-01-05T10:00:00",
    )
    assert len(fake.interruptions) == 2


@override_settings(SHOPMAN_IFOOD=ON)
def test_religar_apaga_a_interrupcao(fake):
    _shop()
    _ifood()
    _switch(False, "open")
    ifood_merchant.sync_store(now=TUESDAY_10H)
    assert fake.interruptions

    later = TUESDAY_10H + timedelta(hours=2)
    _switch(True, "open", now=later)
    ifood_merchant.sync_store(now=later)

    assert fake.interruptions == []
    assert not IFoodInterruption.objects.filter(state=IFoodInterruptionState.ACTIVE).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_feriado_dentro_do_desligamento_nao_sai_sobreposto(fake):
    """O iFood recusa (409) interrupção sobreposta: o feriado coberto pelo
    desligamento não é pedido; o que sobra dele, sim."""
    _shop(defaults=_closed({"date": "2026-12-25", "label": "Natal"}, {"date": "2027-01-01", "label": "Ano-novo"}))
    _ifood()
    _switch(False, "custom", starts_at=TUESDAY_10H, ends_at=datetime(2026, 12, 26, 0, 0, tzinfo=TZ))

    ifood_merchant.sync_store(now=TUESDAY_10H)

    spans = sorted((i["start"], i["end"]) for i in fake.interruptions)
    assert spans == [
        ("2026-12-22T10:01:00", "2026-12-26T00:00:00"),  # o desligamento cobre o Natal
        ("2027-01-01T00:00:00", "2027-01-02T00:00:00"),  # o Ano-novo segue do calendário
    ]


@override_settings(SHOPMAN_IFOOD=ON)
def test_agendamento_vira_interrupcao_com_inicio_futuro(fake):
    _shop()
    _ifood()
    start = datetime(2026, 12, 23, 14, 0, tzinfo=TZ)
    end = datetime(2026, 12, 23, 16, 0, tzinfo=TZ)
    _switch(False, "custom", starts_at=start, ends_at=end, reason="Desfalque na equipe")

    ifood_merchant.sync_store(now=TUESDAY_10H)

    (interruption,) = fake.interruptions
    assert (interruption["start"], interruption["end"]) == ("2026-12-23T14:00:00", "2026-12-23T16:00:00")


@override_settings(SHOPMAN_IFOOD=ON)
def test_ligar_por_hoje_com_o_canal_desligado_volta_a_fechar_no_fechamento(fake):
    """Religar "por hoje" reabre até o fechamento da loja; dali, fechado de novo."""
    _shop()
    _ifood(is_active=False)

    _switch(True, "today")
    ifood_merchant.sync_store(now=TUESDAY_10H)

    (interruption,) = fake.interruptions
    assert interruption["start"] == "2026-12-22T18:00:00"


@override_settings(SHOPMAN_IFOOD=ON)
def test_loja_sem_grade_desligada_no_gestor_fecha_o_ifood_sem_gravar_horario(fake):
    Shop.objects.create(name="Sem grade", timezone="America/Sao_Paulo", opening_hours={})
    _ifood()
    _switch(False, "open")

    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert not [c for c in fake.calls if c[0] == "PUT"]
    assert len(fake.interruptions) == 1


@override_settings(SHOPMAN_IFOOD=ON)
def test_desligar_retira_a_pausa_manual_antiga(fake):
    _shop()
    _ifood()
    fake.interruptions.append({"id": "int-antiga", "start": "2026-12-22T09:30:00", "end": "2026-12-22T11:00:00"})
    IFoodInterruption.objects.create(
        kind="manual", merchant_id=MID, ifood_id="int-antiga", description="Pausa pelo gestor: x", reason="x",
        state=IFoodInterruptionState.ACTIVE, starts_at=datetime(2026, 12, 22, 9, 30, tzinfo=TZ),
        ends_at=datetime(2026, 12, 22, 11, 0, tzinfo=TZ),
    )

    _switch(False, "open")
    ifood_merchant.sync_store(now=TUESDAY_10H)

    assert [i["description"] for i in fake.interruptions] == [ifood_merchant.CHANNEL_OFF_DESCRIPTION]
    assert IFoodInterruption.objects.get(kind="manual").state == IFoodInterruptionState.REMOVED


# ── 3. Conferência ────────────────────────────────────────────────────────────

_CLOSED_NO_POLLING = [{
    "operation": "DELIVERY",
    "available": False,
    "state": "ERROR",
    "validations": [
        # Formato real (17/11/2026): ``id`` estável, ``code`` muda com o estado.
        {"id": "is-connected", "code": "is.not.connected.config", "state": "ERROR", "message": {"title": "Desconectado"}},
        {"code": "opening-hours", "state": "OK", "message": {"title": "Dentro do horário"}},
    ],
}]


@override_settings(SHOPMAN_IFOOD=ON)
def test_ifood_fechado_com_a_casa_aberta_alerta_na_segunda_conferencia(fake):
    from shopman.backstage.models import OperatorAlert

    _shop()
    fake.status = _CLOSED_NO_POLLING

    first = ifood_merchant.check_store(now=TUESDAY_10H)
    assert first.available is False and first.expected_available is True
    assert first.alerted == ""  # um instante de atraso do iFood não é defeito

    second = ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=5))

    assert second.alerted == ifood_merchant.ALERT_CLOSED_WHILE_OPEN
    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_CLOSED_WHILE_OPEN)
    assert "ifood-poll-worker" in alert.message
    assert alert.get_type_display() == "iFood fechado com a loja aberta"


@override_settings(SHOPMAN_IFOOD=ON)
def test_ifood_aberto_com_a_casa_fechada_alerta(fake):
    from shopman.backstage.models import OperatorAlert

    _shop()
    evening = datetime(2026, 12, 22, 20, 0, tzinfo=TZ)

    ifood_merchant.check_store(now=evening)
    result = ifood_merchant.check_store(now=evening + timedelta(minutes=5))

    assert result.alerted == ifood_merchant.ALERT_OPEN_WHILE_CLOSED
    assert OperatorAlert.objects.filter(type=ifood_merchant.ALERT_OPEN_WHILE_CLOSED).count() == 1


@override_settings(SHOPMAN_IFOOD=ON)
def test_canal_desligado_faz_a_casa_esperar_o_ifood_fechado(fake):
    _shop()
    _ifood()
    _switch(False, "1h")
    fake.status = [{"operation": "DELIVERY", "available": False, "state": "WARNING", "validations": [
        {"code": "unavailabilities", "state": "WARNING", "message": {"title": "Pausa"}},
    ]}]

    result = ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=1))

    assert result.expected_available is False
    assert ifood_merchant.expected_available(now=TUESDAY_10H + timedelta(minutes=1))[1] == "iFood desligado no Gestor"
    assert IFoodStoreStatus.objects.get().divergent_since is None
    # Fim do período: a casa volta a esperar o iFood aberto, sem esperar o worker.
    assert ifood_merchant.expected_available(now=TUESDAY_10H + timedelta(minutes=61))[0] is True


@override_settings(SHOPMAN_IFOOD=ON)
def test_concordancia_limpa_a_divergencia_e_conferencia_pede_gravacao(fake):
    _shop()
    fake.status = _CLOSED_NO_POLLING
    ifood_merchant.check_store(now=TUESDAY_10H)
    fake.status = [{"operation": "DELIVERY", "available": True, "state": "OK", "validations": []}]

    ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=5))

    assert IFoodStoreStatus.objects.get().divergent_since is None
    # Nunca gravou (synced_at vazio): a conferência pede a gravação.
    assert Directive.objects.filter(topic=IFOOD_MERCHANT_SYNC).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_status_negado_pelo_ifood_vira_aviso_e_nao_fica_so_no_log(fake):
    """12–16/11/2026: a conferência da loja real deu 403 em silêncio por quatro dias."""
    from shopman.backstage.models import OperatorAlert

    _shop()
    fake.override[("GET", f"{BASE}/status")] = _Resp(
        403, {"error": {"code": "Forbidden", "message": "User is forbidden to access this resource"}}
    )

    assert ifood_merchant.check_store(now=TUESDAY_10H) is None
    ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=5))

    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_MODULE_PENDING)  # um só: dedupe
    assert "a conferência da loja aberta não chega lá" in alert.message
    assert alert.severity == "warning"


@override_settings(SHOPMAN_IFOOD=ON)
def test_sem_o_403_o_erro_volta_a_ser_critico_com_o_canal_desligado(fake):
    """Outro erro do iFood segue no alerta de sempre, crítico com o canal desligado (e-mail)."""
    from shopman.backstage.models import OperatorAlert

    _shop()
    _ifood()
    _switch(False, "1h")
    fake.override[("GET", f"{BASE}/status")] = _Resp(400, {"error": {"code": "BadRequest", "message": "bad"}})

    ifood_merchant.check_store(now=TUESDAY_10H)

    alert = OperatorAlert.objects.get(type=ifood_merchant.ALERT_SYNC_FAILED)
    assert alert.severity == "critical"
    assert not OperatorAlert.objects.filter(type=ifood_merchant.ALERT_MODULE_PENDING).exists()


@override_settings(SHOPMAN_IFOOD=OFF)
def test_conferencia_desligada_nao_chama_o_ifood(fake):
    _shop()

    assert ifood_merchant.check_store(now=TUESDAY_10H) is None
    assert fake.calls == []


# ── API do Gestor ─────────────────────────────────────────────────────────────


@override_settings(SHOPMAN_IFOOD=ON)
def test_api_quem_ve_a_fila_ve_o_status_e_o_canal_desligado(client, fake, monkeypatch):
    from django.utils import timezone

    monkeypatch.setattr(timezone, "now", lambda: TUESDAY_10H)  # loja aberta, sem depender do relógio
    _shop()
    _ifood()
    client.force_login(_user("caixa", "manage_orders"))

    projection = client.get(reverse("api-backstage-ifood-store")).json()
    assert projection["enabled"] is True and projection["channel_off"] is False
    # A pausa com endpoint próprio saiu: ligar/desligar é o toggle do card.
    assert "can_pause" not in projection and "options" not in projection

    _switch(False, "1h")
    assert client.get(reverse("api-backstage-ifood-store")).json()["channel_off"] is True


@override_settings(SHOPMAN_IFOOD=OFF)
def test_api_desligada_diz_so_que_esta_desligada(client):
    _shop()
    client.force_login(_user("gerente", "manage_orders"))

    body = client.get(reverse("api-backstage-ifood-store")).json()

    assert body["enabled"] is False
    assert body["channel_off"] is False


# ── O aviso fecha quando o fato volta a dar certo (#3036) ────────────────────


_FORBIDDEN = {"error": {"code": "Forbidden", "message": "User is forbidden to access this resource"}}


def _open(alert_type):
    from shopman.backstage.models import OperatorAlert

    return OperatorAlert.objects.filter(type=alert_type, resolved_at__isnull=True)


@override_settings(SHOPMAN_IFOOD=ON)
def test_a_leitura_que_volta_fecha_o_aviso_do_modulo_pendente(fake):
    _shop()
    fake.override[("GET", f"{BASE}/status")] = _Resp(403, _FORBIDDEN)
    ifood_merchant.check_store(now=TUESDAY_10H)
    assert _open(ifood_merchant.ALERT_MODULE_PENDING).count() == 1

    del fake.override[("GET", f"{BASE}/status")]
    ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=5))

    assert not _open(ifood_merchant.ALERT_MODULE_PENDING).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_a_leitura_que_volta_fecha_o_aviso_da_conferencia_cega(fake):
    _shop()
    _ifood()
    _switch(False, "1h")
    fake.override[("GET", f"{BASE}/status")] = _Resp(400, {"error": {"code": "BadRequest", "message": "bad"}})
    ifood_merchant.check_store(now=TUESDAY_10H)
    assert _open(ifood_merchant.ALERT_SYNC_FAILED).count() == 1

    del fake.override[("GET", f"{BASE}/status")]
    ifood_merchant.check_store(now=TUESDAY_10H + timedelta(minutes=5))

    assert not _open(ifood_merchant.ALERT_SYNC_FAILED).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_a_gravacao_que_volta_fecha_o_aviso_do_horario(fake):
    _shop()
    _ifood()
    fake.override[("GET", f"{BASE}/opening-hours")] = _Resp(400, {"error": {"code": "BadRequest", "message": "bad"}})
    ifood_merchant.sync_store(now=TUESDAY_10H)
    assert _open(ifood_merchant.ALERT_SYNC_FAILED).count() == 1

    del fake.override[("GET", f"{BASE}/opening-hours")]
    ifood_merchant.sync_store(now=TUESDAY_10H + timedelta(minutes=5))

    assert not _open(ifood_merchant.ALERT_SYNC_FAILED).exists()


@override_settings(SHOPMAN_IFOOD=ON)
def test_a_pausa_que_chega_depois_fecha_so_o_aviso_dela(fake):
    from shopman.shop.models import IFoodInterruption

    _shop()
    _ifood()
    fake.override[("POST", f"{BASE}/interruptions")] = _Resp(400, {"error": {"code": "BadRequest", "message": "bad"}})
    _switch(False, "1h")
    ifood_merchant.sync_store(now=TUESDAY_10H)
    assert _open(ifood_merchant.ALERT_SYNC_FAILED).count() == 1
    record = IFoodInterruption.objects.get()

    del fake.override[("POST", f"{BASE}/interruptions")]
    ifood_merchant._create_remote(record, remote=[], now=TUESDAY_10H + timedelta(minutes=5), tz=TZ)

    assert not _open(ifood_merchant.ALERT_SYNC_FAILED).exists()


def test_o_marcador_da_pausa_fecha_o_numero():
    assert ifood_merchant._pause_marker(12) == "ifood_store_sync_failed:pause:12:"
    assert not ifood_merchant._pause_marker(123).startswith(ifood_merchant._pause_marker(12))
