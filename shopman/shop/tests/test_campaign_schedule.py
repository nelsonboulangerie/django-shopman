"""Janela de publicação — a hora certa de falar com o cliente (F12).

O teste mais importante deste arquivo é o da config torta: janela quebrada
devolve ``None`` (publica agora). Marketing não pode virar gargalo da operação,
então na dúvida o announcement sai — nunca fica preso esperando uma janela que não
existe.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.utils import timezone

from shopman.shop.services import campaign_schedule


def _at(*, hour: int, minute: int = 0, weekday: int | None = None) -> datetime:
    """Um instante local determinístico, opcionalmente num dia da semana dado."""
    now = timezone.localtime().replace(hour=hour, minute=minute, second=0, microsecond=0)
    if weekday is not None:
        now += timedelta(days=(weekday - now.weekday()) % 7)
    return now


MANHA = {"type": "preferred_hours", "windows": [["07:00", "11:00"]]}
DOIS_TURNOS = {
    "type": "preferred_hours",
    "windows": [["07:00", "11:00"], ["15:00", "18:00"]],
}


# ── Publica agora ────────────────────────────────────────────────────


class TestPublicaAgora:
    """``None`` é a resposta "pode sair na hora"."""

    @pytest.mark.parametrize(
        "schedule",
        [
            None,
            {},
            {"type": "immediate"},
            "nao-e-dict",
            {"type": "preferred_hours"},  # sem windows
            {"type": "preferred_hours", "windows": []},
        ],
        ids=["none", "vazio", "immediate", "nao-dict", "sem-windows", "windows-vazio"],
    )
    def test_config_ausente_ou_neutra_publica_agora(self, schedule):
        assert campaign_schedule.next_publish_at(schedule, now=_at(hour=5)) is None

    def test_dentro_da_janela_publica_agora(self):
        assert campaign_schedule.next_publish_at(MANHA, now=_at(hour=9)) is None

    def test_inicio_da_janela_esta_dentro(self):
        """Início é inclusivo: às 7h em ponto a janela já está aberta."""
        assert campaign_schedule.next_publish_at(MANHA, now=_at(hour=7)) is None

    def test_fim_da_janela_esta_fora(self):
        """Fim é exclusivo: às 11h em ponto a janela já fechou."""
        assert campaign_schedule.next_publish_at(MANHA, now=_at(hour=11)) is not None


# ── Agenda para a próxima abertura ───────────────────────────────────


class TestProximaAbertura:
    def test_antes_da_janela_espera_a_abertura_de_hoje(self):
        """Fornada das 5h30 não vira announcement às 5h30: espera as 7h."""
        agendado = campaign_schedule.next_publish_at(MANHA, now=_at(hour=5, minute=30))
        assert (agendado.hour, agendado.minute) == (7, 0)
        assert agendado.date() == _at(hour=5).date()

    def test_entre_dois_turnos_pega_o_turno_seguinte(self):
        agendado = campaign_schedule.next_publish_at(DOIS_TURNOS, now=_at(hour=12))
        assert (agendado.hour, agendado.minute) == (15, 0)

    def test_depois_do_ultimo_turno_vai_para_amanha(self):
        now = _at(hour=20)
        agendado = campaign_schedule.next_publish_at(DOIS_TURNOS, now=now)
        assert (agendado.hour, agendado.minute) == (7, 0)
        assert agendado.date() == (now + timedelta(days=1)).date()

    def test_o_agendamento_e_timezone_aware(self):
        agendado = campaign_schedule.next_publish_at(MANHA, now=_at(hour=5))
        assert timezone.is_aware(agendado)

    def test_janelas_fora_de_ordem_sao_normalizadas(self):
        """A config pode vir em qualquer ordem; a próxima abertura é a mais cedo."""
        embaralhado = {
            "type": "preferred_hours",
            "windows": [["15:00", "18:00"], ["07:00", "11:00"]],
        }
        agendado = campaign_schedule.next_publish_at(embaralhado, now=_at(hour=5))
        assert agendado.hour == 7


# ── Dias da semana ───────────────────────────────────────────────────


class TestDiasDaSemana:
    def test_dia_nao_permitido_pula_para_o_proximo_liberado(self):
        """Domingo (6) fechado: um evento de domingo espera a segunda."""
        schedule = {**MANHA, "weekdays": [0]}  # só segunda
        domingo = _at(hour=9, weekday=6)

        agendado = campaign_schedule.next_publish_at(schedule, now=domingo)

        assert agendado.weekday() == 0
        assert agendado.hour == 7

    def test_dia_permitido_e_dentro_da_janela_publica_agora(self):
        schedule = {**MANHA, "weekdays": [2]}  # quarta
        assert campaign_schedule.next_publish_at(schedule, now=_at(hour=9, weekday=2)) is None

    @pytest.mark.parametrize(
        "weekdays", [None, [], ["nao-numero"], [99]], ids=["none", "vazio", "texto", "fora-range"]
    )
    def test_weekdays_invalido_libera_a_semana_toda(self, weekdays):
        """Config torta não pode prender o announcement: cai na semana inteira."""
        schedule = {**MANHA, "weekdays": weekdays}
        assert campaign_schedule.next_publish_at(schedule, now=_at(hour=9)) is None


# ── Parsing tolerante ────────────────────────────────────────────────


class TestParsingTolerante:
    @pytest.mark.parametrize(
        "windows",
        [
            [["11:00", "07:00"]],  # fim antes do início
            [["07:00", "07:00"]],  # janela de duração zero
            [["07:00"]],  # par incompleto
            ["07:00-11:00"],  # não é par
            [["hora-errada", "11:00"]],
            [[None, None]],
        ],
        ids=["invertida", "vazia", "incompleta", "nao-par", "texto", "none"],
    )
    def test_janela_torta_e_ignorada_e_publica_agora(self, windows):
        schedule = {"type": "preferred_hours", "windows": windows}
        assert campaign_schedule.next_publish_at(schedule, now=_at(hour=5)) is None

    def test_janela_boa_sobrevive_ao_lado_de_uma_torta(self):
        schedule = {
            "type": "preferred_hours",
            "windows": [["11:00", "07:00"], ["15:00", "18:00"]],
        }
        agendado = campaign_schedule.next_publish_at(schedule, now=_at(hour=12))
        assert agendado.hour == 15

    def test_hora_sem_minutos_vale(self):
        schedule = {"type": "preferred_hours", "windows": [["7", "11"]]}
        assert campaign_schedule.next_publish_at(schedule, now=_at(hour=9)) is None


# ── Descrição legível ────────────────────────────────────────────────


class TestDescribe:
    @pytest.mark.parametrize(
        "schedule",
        [None, {"type": "immediate"}, {"type": "preferred_hours", "windows": []}],
        ids=["none", "immediate", "sem-janela"],
    )
    def test_sem_janela_util_diz_publica_na_hora(self, schedule):
        assert campaign_schedule.describe(schedule) == "Publica na hora"

    def test_janela_unica(self):
        assert campaign_schedule.describe(MANHA) == "Publica entre 7h às 11h"

    def test_duas_janelas(self):
        assert campaign_schedule.describe(DOIS_TURNOS) == (
            "Publica entre 7h às 11h, 15h às 18h"
        )

    def test_semana_toda_nao_lista_os_dias(self):
        """Sem restrição de dia, listar "seg, ter, qua…" só polui o card."""
        schedule = {**MANHA, "weekdays": [0, 1, 2, 3, 4, 5, 6]}
        assert campaign_schedule.describe(schedule) == "Publica entre 7h às 11h"

    def test_dias_restritos_aparecem(self):
        schedule = {**MANHA, "weekdays": [0, 5]}
        assert campaign_schedule.describe(schedule) == "Publica entre 7h às 11h (seg, sáb)"


class TestDescribeOccurrence:
    """O resumo abre a linha do card do gestor sozinho: sentence case sempre."""

    def test_uma_vez(self):
        schedule = {"type": "once", "at": _at(hour=17, minute=30).isoformat()}
        text = campaign_schedule.describe_occurrence(schedule)
        assert text.startswith("Uma vez, em ")
        assert text.endswith(" às 17h30")

    def test_todo_dia(self):
        schedule = {"type": "recurring", "windows": [["17:30", "18:30"]]}
        assert campaign_schedule.describe_occurrence(schedule) == "Todo dia, às 17h30"

    def test_dias_restritos_abrem_com_maiuscula(self):
        """"seg" é minúsculo dentro de "(seg, sáb)"; abrindo a linha, sobe."""
        schedule = {"type": "recurring", "windows": [["07:00", "08:00"]], "weekdays": [0, 5]}
        assert campaign_schedule.describe_occurrence(schedule) == "Seg, sáb, às 7h"

    def test_ate_quando(self):
        schedule = {
            "type": "recurring",
            "windows": [["07:00", "08:00"]],
            "ends_on": "2026-12-24",
        }
        assert campaign_schedule.describe_occurrence(schedule) == "Todo dia, às 7h (até 24/12)"

    @pytest.mark.parametrize(
        ("schedule", "expected"),
        [
            ({"type": "once", "at": "ontem"}, "Data inválida"),
            ({"type": "recurring", "windows": []}, "Horário inválido"),
            ({"type": "preferred_hours"}, ""),
            (None, ""),
        ],
        ids=["data-torta", "sem-horario", "nao-dispara-sozinho", "nada"],
    )
    def test_config_torta_e_dita_e_o_resto_e_silencio(self, schedule, expected):
        assert campaign_schedule.describe_occurrence(schedule) == expected


class TestDescribeNextOccurrence:
    """A próxima ocasião que ainda vai sair, na frase da lista de campanhas."""

    def test_diz_quando_sai(self):
        future = _at(hour=17, minute=30) + timedelta(days=1)
        schedule = {"type": "once", "at": future.isoformat()}
        # A frase da próxima ocasião anda junto do resumo que a lista já usa.
        assert campaign_schedule.describe_occurrence(schedule).startswith("Uma vez, em ")
        text = campaign_schedule.describe_next_occurrence(schedule)
        assert text.startswith("Sai em ")
        assert text.endswith(" às 17h30")

    @pytest.mark.parametrize(
        "schedule",
        [
            None,
            {"type": "once", "at": "ontem"},
            {"type": "preferred_hours"},
        ],
        ids=["nada", "data-passada", "nao-dispara-sozinho"],
    )
    def test_sem_proxima_ocasiao_e_silencio(self, schedule):
        assert campaign_schedule.describe_next_occurrence(schedule) == ""


class TestTimezoneAndDst:
    def test_once_with_named_timezone_keeps_the_exact_offset(self):
        schedule = {
            "type": "once",
            "at": "2026-11-01T01:30:00-05:00",
            "timezone": "America/New_York",
        }

        result = campaign_schedule.next_occurrence(
            schedule,
            now=datetime.fromisoformat("2026-10-31T12:00:00-04:00"),
        )

        assert result.isoformat() == "2026-11-01T01:30:00-05:00"

    def test_once_rejects_ambiguous_naive_wall_time(self):
        schedule = {
            "type": "once",
            "at": "2026-11-01T01:30:00",
            "timezone": "America/New_York",
        }

        assert campaign_schedule.next_occurrence(
            schedule,
            now=datetime.fromisoformat("2026-10-31T12:00:00-04:00"),
        ) is None

    def test_recurring_gap_is_skipped_instead_of_shifted(self):
        schedule = {
            "type": "recurring",
            "windows": [["02:30", "03:30"]],
            "weekdays": [6],
            "timezone": "America/New_York",
        }

        result = campaign_schedule.next_occurrence(
            schedule,
            now=datetime.fromisoformat("2026-03-07T12:00:00-05:00"),
        )

        assert result.isoformat() == "2026-03-15T02:30:00-04:00"

    def test_recurring_fold_fires_only_the_earlier_occurrence(self):
        schedule = {
            "type": "recurring",
            "windows": [["01:30", "02:30"]],
            "weekdays": [6],
            "timezone": "America/New_York",
        }
        before = datetime.fromisoformat("2026-10-31T12:00:00-04:00")
        first = campaign_schedule.next_occurrence(schedule, now=before)

        assert first.isoformat() == "2026-11-01T01:30:00-04:00"
        following = campaign_schedule.next_occurrence(
            schedule,
            now=before,
            after=first,
        )
        assert following.isoformat() == "2026-11-08T01:30:00-05:00"


class TestConfigTortaQueDisparaGrita:
    """Config torta que ainda deixa a campanha recorrente disparar deixa rastro (DEV-2026-1229)."""

    RECORRENTE = {"type": "recurring", "windows": [["17:30", "18:30"]]}

    def test_dia_da_semana_ilegivel_grita(self):
        from unittest.mock import patch

        schedule = {**self.RECORRENTE, "weekdays": ["dia-invalido"]}
        with patch.object(campaign_schedule, "logger", create=True) as log:
            campaign_schedule.next_occurrence(schedule, now=_at(hour=12))
        eventos = [c.args[0] for c in log.warning.call_args_list]
        assert any(e.startswith("campaign_schedule.weekday_unreadable") for e in eventos), eventos

    def test_fim_do_periodo_ilegivel_grita(self):
        from unittest.mock import patch

        schedule = {**self.RECORRENTE, "ends_on": "2026-99-99"}
        with patch.object(campaign_schedule, "logger", create=True) as log:
            campaign_schedule.next_occurrence(schedule, now=_at(hour=12))
        eventos = [c.args[0] for c in log.warning.call_args_list]
        assert any(e.startswith("campaign_schedule.period_date_unreadable") for e in eventos), eventos

    def test_dia_fora_da_semana_e_data_que_nao_e_data_gritam(self):
        from unittest.mock import patch

        schedule = {**self.RECORRENTE, "weekdays": [9], "ends_on": "ontem"}
        with patch.object(campaign_schedule, "logger", create=True) as log:
            campaign_schedule.next_occurrence(schedule, now=_at(hour=12))
        eventos = [c.args[0] for c in log.warning.call_args_list]
        assert any(e.startswith("campaign_schedule.weekday_unreadable") for e in eventos), eventos
        assert any(e.startswith("campaign_schedule.period_date_unreadable") for e in eventos), eventos

    def test_dia_valido_e_sem_periodo_nao_gritam(self):
        from unittest.mock import patch

        schedule = {**self.RECORRENTE, "weekdays": [0, 1, 2, 3, 4, 5, 6]}
        with patch.object(campaign_schedule, "logger", create=True) as log:
            campaign_schedule.next_occurrence(schedule, now=_at(hour=12))
        assert log.warning.call_args_list == []
