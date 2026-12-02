"""Triagem do Concierge (D32, aprovada pelo dono em 02/10/2026: "aprovo a triagem").

Desde o corte O7 (D-045) o turno é só o motor: a triagem antes do turno saiu. Ficam aqui o que
ainda vale e é usado fora do turno, sem rede:

1. **A taxonomia é a aprovada.** 12 intenções (as de 23/09), 3 urgências, e a
   tabela intenção → destino da proposta, e a regra local que reconhece cada uma.
2. **Ligado e incompleto, a subida avisa.** O system check do Concierge acusa o
   que falta, e desligado não diz nada.
"""

from __future__ import annotations

import io

import pytest
from django.core.management import call_command
from django.core.management.base import CommandError

from shopman.shop.tests.ai_support import configure_ai
from shopman.storefront.checks import concierge_findings
from shopman.storefront.concierge import triage
from shopman.storefront.tests.test_concierge_engine import CONCIERGE_SETTINGS

pytestmark = pytest.mark.django_db


# ── 1. Taxonomia ─────────────────────────────────────────────────────


def test_the_routing_table_is_the_approved_one():
    assert triage.INTENTS == (
        "order", "product_question", "hours_delivery", "order_status", "special_order", "house_info",
        "complaint", "allergy", "human", "job", "partnership", "supplier_offer",
    )
    assert triage.URGENCIES == ("now", "today", "can_wait")
    answers = {ref for ref, (destination, _u) in triage.ROUTES.items() if destination == triage.ANSWER}
    team = {ref for ref, (destination, _u) in triage.ROUTES.items() if destination == triage.TEAM}
    other = {ref for ref, (destination, _u) in triage.ROUTES.items() if destination == triage.OTHER_DESK}
    assert answers == {"hours_delivery", "house_info", "product_question", "order_status", "order"}
    assert team == {"human", "complaint", "allergy", "special_order"}
    assert other == {"job", "partnership", "supplier_offer"}
    assert {ref: triage.ROUTES[ref][1] for ref in team} == {
        "human": "now", "complaint": "now", "allergy": "now", "special_order": "today",
    }
    assert {triage.ROUTES[ref][1] for ref in other} == {"can_wait"}


@pytest.mark.parametrize(("text", "intent"), [
    ("quero falar com alguém da equipe", "human"),
    ("meu pedido veio queimado", "complaint"),
    ("sou celíaca, tem glúten?", "allergy"),
    ("preciso de uma encomenda especial para um casamento", "special_order"),
    ("vocês estão contratando? queria mandar meu currículo", "job"),
    ("sou influenciadora e queria propor uma parceria", "partnership"),
    ("sou representante de uma distribuidora de farinha", "supplier_offer"),
    ("meu pedido já saiu?", "order_status"),
    ("que horas vocês abrem domingo?", "hours_delivery"),
    ("aceitam vale refeição? tem estacionamento?", "house_info"),
    ("quero 2 baguetes para amanhã", "order"),
    ("tem croissant de amêndoa hoje?", "product_question"),
])
def test_rules_recognize_each_of_the_twelve_intents(text, intent):
    assert triage.classify_rules(text) == (intent, "rules")


def test_rules_never_invent_an_intent():
    assert triage.classify_rules("oi") == (triage.FALLBACK_INTENT, "default")


# ── 4. O check do Concierge ──────────────────────────────────────────


def _ready_config():
    return {
        **CONCIERGE_SETTINGS,
        "operation_mode": "assist",
        "connections": {
            "manychat-whatsapp-primary": {
                "active": True,
                "provider": "manychat",
                "account": "acc",
                "channel": "whatsapp",
                "adapter_path": "shopman.storefront.concierge.transport.ManyChatWhatsAppAdapter",
                "options": {
                    "authentication": {"scheme": "api_key", "keys": ["k"]},
                    "allowed_subjects": ["123"],
                    "handoff_field": "concierge_handoff",
                    "response_window": {"timezone": "America/Sao_Paulo"},
                },
            }
        },
    }


def test_check_is_silent_while_the_concierge_is_off(settings):
    settings.SHOPMAN_CONCIERGE = {**_ready_config(), "enabled": False, "operation_mode": "observe"}
    assert concierge_findings() == []
    from shopman.storefront.checks import check_concierge_readiness

    assert check_concierge_readiness(None) == []


def test_check_passes_when_everything_is_there(settings):
    configure_ai("sk")
    settings.MANYCHAT_API_TOKEN = "tok"
    assert concierge_findings(_ready_config()) == []


def test_check_warns_that_observe_mode_does_not_answer(settings):
    configure_ai("sk")
    settings.MANYCHAT_API_TOKEN = "tok"
    findings = concierge_findings({**_ready_config(), "operation_mode": "observe"})
    assert [check_id for check_id, *_ in findings] == ["SHOPMAN_W022"]
    assert "observe" in findings[0][1]


def test_check_names_each_missing_piece(settings):
    configure_ai("")
    settings.MANYCHAT_API_TOKEN = ""
    config = _ready_config()
    options = config["connections"]["manychat-whatsapp-primary"]["options"]
    options.update(
        authentication={"scheme": "api_key", "keys": []},
        allowed_subjects=[],
        handoff_field="",
        response_window={},
    )
    messages = " | ".join(message for _id, message, _hint in concierge_findings(config))
    for piece in ("lista de assinantes vazia", "sem chave de ingresso",
                  "MANYCHAT_API_TOKEN", "campo de atendimento humano", "fuso da janela"):
        assert piece in messages
    # Sem conexão de IA não é pendência (WP-03): é aviso, à parte.
    assert "conexão de IA" not in messages


def test_without_ai_connection_the_check_only_warns(settings):
    """WP-03: sem conexão de IA a Concierge responde sem modelo; o check avisa e o
    ``concierge_check`` não reprova por isso."""
    from shopman.storefront.checks import check_concierge_readiness, concierge_notices

    configure_ai("")
    settings.MANYCHAT_API_TOKEN = "tok"
    settings.SHOPMAN_CONCIERGE = _ready_config()
    assert concierge_findings() == []
    notices = concierge_notices()
    assert notices and all("sem leitura por modelo" in message for _id, message, _hint in notices)
    assert {warning.id for warning in check_concierge_readiness(None)} == {"SHOPMAN_W022"}
    out = io.StringIO()
    call_command("concierge_check", stdout=out)
    assert "sem leitura por modelo" in out.getvalue()


def test_concierge_check_command_when_off(settings):
    settings.SHOPMAN_CONCIERGE = {**_ready_config(), "enabled": False}
    out = io.StringIO()
    call_command("concierge_check", stdout=out)
    assert "Concierge desligado" in out.getvalue()


def test_concierge_check_live_confirms_the_handoff_field(settings, monkeypatch):
    settings.SHOPMAN_CONCIERGE = _ready_config()
    configure_ai("sk")
    settings.MANYCHAT_API_TOKEN = "tok"
    from shopman.storefront.management.commands import concierge_check

    monkeypatch.setattr(
        concierge_check.Command, "_fetch_custom_fields", lambda self: [{"name": "concierge_handoff"}]
    )
    out = io.StringIO()
    call_command("concierge_check", "--live", stdout=out)
    assert "campo concierge_handoff existe" in out.getvalue()

    monkeypatch.setattr(concierge_check.Command, "_fetch_custom_fields", lambda self: [])
    with pytest.raises(CommandError):
        call_command("concierge_check", "--live", stdout=io.StringIO())


def test_concierge_check_ids_do_not_collide_with_the_shop_checks():
    import pathlib
    import re

    shop_checks = (pathlib.Path(__file__).resolve().parents[2] / "shop" / "checks.py").read_text(encoding="utf-8")
    used_in_shop = set(re.findall(r'id="(SHOPMAN_[EW]\d+)"', shop_checks))
    assert used_in_shop and {"SHOPMAN_W022", "SHOPMAN_W023"}.isdisjoint(used_in_shop)
