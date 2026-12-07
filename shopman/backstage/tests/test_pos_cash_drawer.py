"""O caminho que abre a gaveta: config por terminal, health honesto, trilha.

O chute físico é do navegador — o agente vive na loopback do balcão e o servidor
nunca o alcança. O que se prova aqui é o lado que o servidor tem: que a config
chega inteira à superfície, que o health não inventa o que não sabe, e que
abertura sem venda deixa rastro.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal

from shopman.backstage.services.drawer_pulse import PURPOSE_NO_SALE, VIA_LOCAL, open_drawer
from shopman.backstage.services.exceptions import POSError
from shopman.backstage.services.pos_hardware import CashDrawerConfig, DeviceAgentConfig
from shopman.backstage.services.pos_terminal import runtime_profile

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]

AGENT_CONFIG = {
    "adapter": "agent",
    "agent_url": "http://127.0.0.1:47811",
    "token": "token-do-agente-com-tamanho",
}


def _terminal(drawer=None, ref="pdv-teste") -> Terminal:
    metadata = {"hardware": {"cash_drawer": drawer}} if drawer else {}
    return Terminal.objects.create(ref=ref, label="Balcão", metadata=metadata)


def _drawer(terminal):
    return next(c for c in runtime_profile(terminal).components if c.key == "cash_drawer")


# ── Config ────────────────────────────────────────────────────────────────


def test_terminal_sem_gaveta_declarada_nao_chuta():
    config = CashDrawerConfig.from_terminal(_terminal())
    assert config.declared is False
    assert config.kicks_by_software is False
    assert config.surface_payload()["can_kick"] is False


def test_gaveta_de_chave_nao_chuta_por_software():
    config = CashDrawerConfig.from_terminal(_terminal({"adapter": "manual"}))
    assert config.declared is True
    assert config.kicks_by_software is False


def test_agente_do_dispositivo_independe_da_gaveta_e_preserva_legacy():
    terminal = Terminal.objects.create(
        ref="prep-sem-gaveta",
        label="Preparação",
        metadata={
            "hardware": {
                "device_agent": {
                    "enabled": True,
                    "agent_url": "http://127.0.0.1:47811",
                    "token": "token-da-impressora-com-tamanho",
                },
                "cash_drawer": {"adapter": "manual"},
            }
        },
    )
    device = DeviceAgentConfig.from_terminal(terminal)
    drawer = CashDrawerConfig.from_terminal(terminal)

    assert device.available is True
    assert drawer.kicks_by_software is False
    assert DeviceAgentConfig.from_terminal(_terminal(AGENT_CONFIG)).available is True


def test_adapter_desconhecido_cai_para_manual():
    """Um typo no adapter não pode virar 'chuta a gaveta de um jeito qualquer'."""
    config = CashDrawerConfig.from_dict({"adapter": "webusb"})
    assert config.adapter == "manual"
    assert config.kicks_by_software is False


def test_o_pulso_default_e_o_da_tm_t20():
    """50/500ms — os `25/250` do manual são UNIDADES de 2ms, não milissegundos."""
    config = CashDrawerConfig.from_dict(AGENT_CONFIG)
    assert config.pulse_on_ms == 50
    assert config.pulse_off_ms == 500
    assert config.surface_payload()["pulse"] == {"pin": 0, "on_ms": 50, "off_ms": 500}


def test_pulso_ilegivel_cai_no_default_em_vez_de_explodir():
    config = CashDrawerConfig.from_dict({**AGENT_CONFIG, "pulse_on_ms": "muito", "pulse_off_ms": 0})
    assert config.pulse_on_ms == 50
    assert config.pulse_off_ms == 500


def test_agente_sem_token_e_defeito_dito_com_todas_as_letras():
    config = CashDrawerConfig.from_dict({"adapter": "agent", "token": ""})
    assert "token" in config.misconfigured_reason
    assert config.surface_payload()["can_kick"] is False


def test_gaveta_desligada_nao_chuta():
    config = CashDrawerConfig.from_dict({**AGENT_CONFIG, "enabled": False})
    assert config.kicks_by_software is False


# ── Health ────────────────────────────────────────────────────────────────


def test_gaveta_com_agente_nao_finge_saber_o_que_so_a_estacao_sabe():
    """`ready` daqui seria mentira: o servidor não alcança a loopback do balcão."""
    health = _drawer(_terminal(AGENT_CONFIG))
    assert health.status == "deferred"
    assert health.message == "verificado na estação"


def test_gaveta_com_agente_incompleto_e_atencao_agora_nao_na_fila():
    health = _drawer(_terminal({"adapter": "agent"}))
    assert health.status == "warning"
    assert "token" in health.message


def test_gaveta_de_chave_e_configuracao_completa_nao_pendencia():
    health = _drawer(_terminal({"adapter": "manual"}))
    assert health.status == "ready"
    assert health.message == "abre com a chave"


def test_gaveta_nao_declarada_continua_ausente():
    assert _drawer(_terminal()).status == "absent"


def test_deferred_nao_acende_o_badge_geral_do_terminal():
    """Um periférico que só a estação sonda não é defeito do terminal."""
    assert runtime_profile(_terminal(AGENT_CONFIG)).status == "ready"


# ── Projection ────────────────────────────────────────────────────────────


def test_a_config_chega_inteira_na_superficie():
    """Quem chama o agente é o navegador — sem isto, ele não tem como."""
    from shopman.backstage.projections.pos import build_pos

    terminal = _terminal({**AGENT_CONFIG, "open_on_cash_sale": False})
    payload = build_pos(terminal=terminal).cash_drawer

    assert payload["can_kick"] is True
    assert payload["agent_url"] == "http://127.0.0.1:47811"
    assert payload["token"] == "token-do-agente-com-tamanho"
    assert payload["open_on_cash_sale"] is False


def test_terminal_sem_gaveta_nao_vaza_token_para_a_superficie():
    from shopman.backstage.projections.pos import build_pos

    payload = build_pos(terminal=_terminal({"adapter": "manual", "token": "segredo"})).cash_drawer
    assert "token" not in payload


def _terminal_com_impressora(ref="pdv-com-bobina", drawer=None) -> Terminal:
    """Balcão como o dono configurou: impressora ligada, gaveta de chave.

    É EXATAMENTE a combinação que o Admin produz quando se liga a impressora e
    não se escolhe adapter de gaveta — e era a que deixava o PDV mudo.
    """
    hardware = {
        "device_agent": {
            "enabled": True,
            "agent_url": "http://127.0.0.1:47811",
            "token": "token-da-impressora-com-tamanho",
        },
        "printer": {"enabled": True, "adapter": "relay", "role": "preparation"},
    }
    if drawer:
        hardware["cash_drawer"] = drawer
    return Terminal.objects.create(ref=ref, label="Balcão", metadata={"hardware": hardware})


def test_impressora_ligada_e_gaveta_ausente_ainda_imprime():
    """A regressão, em uma linha: papel não pode depender do flag da gaveta.

    O dono ligou a impressora pelo Admin e o PDV recusou TODO caminho de
    impressão, porque a superfície lia `can_kick`. A projection agora entrega
    as duas capacidades separadas, e a de impressão não some com a gaveta.
    """
    from shopman.backstage.projections.pos import build_pos

    projection = build_pos(terminal=_terminal_com_impressora())

    assert projection.cash_drawer["can_kick"] is False
    assert projection.device_agent["can_print"] is True
    assert projection.device_agent["agent_url"] == "http://127.0.0.1:47811"
    assert projection.device_agent["token"] == "token-da-impressora-com-tamanho"


def test_impressora_ligada_com_gaveta_de_chave_tambem_imprime():
    """Gaveta DECLARADA como manual é o mesmo caso: a bobina não é da gaveta."""
    from shopman.backstage.projections.pos import build_pos

    projection = build_pos(
        terminal=_terminal_com_impressora(ref="pdv-chave", drawer={"adapter": "manual"}),
    )

    assert projection.cash_drawer["can_kick"] is False
    assert projection.device_agent["can_print"] is True


def test_terminal_sem_agente_nenhum_nao_imprime_e_diz_de_impressora():
    """A frase é DE IMPRESSORA. Ler frase de gaveta mandava procurar o defeito
    no periférico errado — foi assim que a busca começou pelo lado errado."""
    payload = DeviceAgentConfig.from_terminal(_terminal()).surface_payload()

    assert payload["can_print"] is False
    assert "Impressora" in payload["reason"]
    assert "Gaveta" not in payload["reason"]
    assert "token" not in payload


def test_agente_sem_token_nao_imprime_e_o_defeito_e_dito():
    terminal = Terminal.objects.create(
        ref="pdv-sem-token",
        label="Balcão",
        metadata={"hardware": {"device_agent": {"enabled": True, "agent_url": "http://127.0.0.1:47811"}}},
    )
    config = DeviceAgentConfig.from_terminal(terminal)
    payload = config.surface_payload()

    assert payload["can_print"] is False
    # Beta 05/11 (PDV-11/23): o balcão lê o que fazer, sem nota de engenheiro; o
    # motivo técnico fica para quem configura (Ajustes e Admin).
    assert "token" not in payload["reason"]
    assert "Admin" not in payload["reason"]
    assert payload["reason"].endswith("Chame o gerente.")
    assert "token" in config.misconfigured_reason


def test_gaveta_por_agente_tambem_declara_impressao():
    """Um agente só por dispositivo: quem chuta a gaveta também alcança a fila.

    Sem isto, o balcão instalado pelo caminho antigo (só `cash_drawer`) perderia
    a impressão no mesmo dia em que a superfície passou a ler `device_agent`.
    """
    from shopman.backstage.projections.pos import build_pos

    projection = build_pos(terminal=_terminal(AGENT_CONFIG))

    assert projection.cash_drawer["can_kick"] is True
    assert projection.device_agent["can_print"] is True
    assert projection.device_agent["token"] == "token-do-agente-com-tamanho"


# ── Abrir sem venda ───────────────────────────────────────────────────────


@pytest.fixture
def operator():
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    cash.open_shift(operator=user, terminal=Terminal.default(), float_q=10000)
    return user


def _grant_pos_perm(user) -> None:
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType

    ct = ContentType.objects.get_for_model(Shift)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename="operate_pos"))


def _openings(operator) -> list[Entry]:
    return list(Entry.objects.filter(shift=cash.open_shift_for_terminal(Terminal.default()), kind=Entry.Kind.DRAWER_OPEN))


def test_abrir_sem_venda_deixa_rastro_de_quem_quando_e_por_que(operator):
    """É o único dos quatro momentos que não tem venda nem movimento contando a história."""
    entry, _job = open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="Troco para cliente", via=VIA_LOCAL)

    openings = _openings(operator)
    assert len(openings) == 1
    assert openings[0].pk == entry.pk
    assert openings[0].operator.get_username() == "marina"
    assert openings[0].reason == "Troco para cliente"
    assert openings[0].at
    # Efeito zero: abrir a gaveta não é dinheiro.
    assert openings[0].amount_q == 0


def test_abrir_sem_motivo_e_recusado(operator):
    """Trilha com motivo em branco não é trilha, é ruído."""
    with pytest.raises(POSError, match="motivo"):
        open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="   ", via=VIA_LOCAL)


def test_abrir_sem_caixa_aberto_e_recusado():
    user = get_user_model().objects.create_user(username="sem-turno", password="x")
    with pytest.raises(POSError, match="Caixa não aberto"):
        open_drawer(operator=user, purpose=PURPOSE_NO_SALE, reason="curiosidade", via=VIA_LOCAL)


def test_aberturas_acumulam_sem_apagar_a_anterior(operator):
    open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="primeira", via=VIA_LOCAL)
    open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="segunda", via=VIA_LOCAL)

    assert [o.reason for o in _openings(operator)] == ["primeira", "segunda"]


def test_abrir_sem_venda_nao_mexe_no_dinheiro_esperado(operator):
    """Abrir a gaveta não é movimento: o fechamento cego não pode sentir isso."""
    open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="conferência", via=VIA_LOCAL)

    shift = cash.open_shift_for_terminal(Terminal.default())
    assert not Entry.objects.filter(shift=shift, kind__in=[Entry.Kind.CASH_OUT, Entry.Kind.CASH_IN]).exists()
    assert cash.balance(shift) == 10000


# ── Endpoint ──────────────────────────────────────────────────────────────


def test_endpoint_exige_permissao_de_operar_pdv(client):
    user = get_user_model().objects.create_user(username="curioso", password="x")
    client.force_login(user)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)

    response = client.post(
        reverse("api-backstage-pos-cash-drawer-open"),
        data={"client_request_id": "test-cash_drawer-218", "reason": "quero ver"},
        content_type="application/json",
    )
    assert response.status_code in (401, 403)


def test_endpoint_registra_e_devolve_ok(client, operator):
    _grant_pos_perm(operator)
    client.force_login(operator)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)


    response = client.post(
        reverse("api-backstage-pos-cash-drawer-open"),
        data={"client_request_id": "test-cash_drawer-234", "reason": "Troco"},
        content_type="application/json",
    )

    assert response.status_code == 200
    assert response.json()["ok"] is True
    assert _openings(operator)[0].reason == "Troco"


# ── A tela DIZ por que não dá, em vez de sumir ────────────────────────────


def test_terminal_sem_gaveta_manda_o_motivo_para_a_tela():
    """Card sumindo calado fez o dono procurar um botão que nunca ia aparecer."""
    payload = CashDrawerConfig.from_terminal(_terminal()).surface_payload()
    assert payload["can_kick"] is False
    assert "não configurada" in payload["reason"]


def test_gaveta_de_chave_diz_que_abre_com_a_chave():
    payload = CashDrawerConfig.from_terminal(_terminal({"adapter": "manual"})).surface_payload()
    assert "chave" in payload["reason"]


def test_gaveta_desligada_diz_que_esta_desligada():
    payload = CashDrawerConfig.from_dict({**AGENT_CONFIG, "enabled": False}).surface_payload()
    assert "desligada" in payload["reason"]


def test_agente_sem_token_leva_o_motivo_ate_a_tela():
    # Beta 05/11 (PDV-11/23): a tela é do balcão. Ela diz o que fazer ("chame o
    # gerente"); o "falta o token" é de quem configura e fica no motivo técnico.
    config = CashDrawerConfig.from_dict({"adapter": "agent", "token": ""})
    payload = config.surface_payload()
    assert payload["reason"] == "Gaveta não configurada neste balcão. Chame o gerente."
    assert "token" in config.misconfigured_reason
    assert config.misconfigured_reason.endswith("para gerar o token")


def test_todo_terminal_que_nao_chuta_TEM_um_motivo():
    """Nenhum caminho pode devolver motivo vazio — vazio vira card mudo."""
    for raw in (None, {"adapter": "manual"}, {"adapter": "agent"}, {**AGENT_CONFIG, "enabled": False}):
        payload = CashDrawerConfig.from_dict(raw).surface_payload()
        if not payload["can_kick"]:
            assert payload["reason"].strip(), raw


def test_o_seed_declara_a_gaveta_do_balcao_sem_inventar_token():
    """Reseed apagava a gaveta em silêncio — o terminal é recriado do zero.

    Declarada sem token, o estado vira "tem gaveta, falta instalar", que aponta
    para a próxima ação. Token no seed seria um par que não existe do outro lado.
    """
    from pathlib import Path

    seed = Path(__file__).resolve().parents[3] / "config" / "management" / "commands" / "seed.py"
    fonte = seed.read_text(encoding="utf-8")

    assert '"cash_drawer"' in fonte, "o seed precisa declarar a gaveta, senão o reseed a apaga"
    trecho = fonte[fonte.index('"cash_drawer"'):][:400]
    assert '"adapter": "agent"' in trecho
    assert '"token": ""' in trecho, "o seed não pode inventar token"
