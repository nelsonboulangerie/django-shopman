"""O perfil de implantação da Nice no framework de comércio conversacional (N3).

Monta o ``DeploymentProfile`` do ``conversational_commerce`` com as 21 linhas do plano do
adaptador (seção 2) e a P22 (a validade da concessão, #3380), a partir dos valores que já existem:

- o teto do desconto (P09) do ``ChannelConfig`` do canal da Concierge, pelo mesmo
  acessor que o desconto usa (``discount.max_percent``), nunca de constante;
- o canal, a identidade e o modo do app vivo (P02, P03, P21) do ``service.config()``;
- as regras da casa (P06) de ``house_rules.RULES``, por referência, sem copiar;
- o dono, a data e o estado de cada linha de ``profile_lines``.

Nada aqui lê ``settings`` direto (ADR-042): o perfil passa pelos acessores que a
Concierge já usa. O perfil governa a Nice inteira (O7, D-045: o turno é só o do motor). Linha
sem decisão fica ausente, com motivo, e a ação que depende dela fica inelegível com o código da
linha (K39); ``inform_limitation``, ``verify_with_staff`` e ``handoff`` seguem possíveis. As chaves
de classe da loja (``Shop.conversational_live_*``) dizem quais movimentos entram no perfil: classe
desligada, movimento ausente, e o motor se abstém pelo caminho nobre.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from conversational_commerce.catalog.preconditions import PERSONAL_INFORM_RULE, personal_rule_id
from conversational_commerce.contracts import DeploymentProfile, Producer
from conversational_commerce.engine.state import CART_FACT_KIND, ORDER_FACT_KIND

from . import profile_lines
from .profile_lines import LINES, LineState

PRODUCER = Producer(name="shopman-concierge", version="profile-1")
PROFILE_VERSION = "1"
CATALOG_VERSION = "1"
POLICY_VERSION = "1"
CHANNEL = "whatsapp"
#: Uma leitura pela IA do perfil por turno (P04, D-040): o portão do Jev e a cortesia não contam,
#: e o gasto passa pelo freio da casa (``ai_governor``). Estouro cai para a regra local.
MODEL_CALLS_PER_TURN = 1
#: Os turnos recentes que vão ao leitor com a fala (ADR-051): a pergunta no ar e o que veio antes dela.
READING_CONTEXT_TURNS = 3
#: A verificação da leitura no conflito (ADR-051): a leitura que não responde à pergunta no ar nem muda de assunto,
#: ou o portão e a IA discordando. É a segunda chamada do turno, e só nesses turnos.
ADJUDICATIONS_PER_TURN = 1

# P07: o que a Nice faz. ``verify_with_staff`` é o "vou verificar" com a equipe (WP-05). ``wait`` é o aviso do prazo
# vencido de um compromisso com a equipe (K22, ``Engine.tick``): sem ele, o aviso nunca saía (#3417).
ENABLED_MOVES = ("acknowledge", "inform", "cover_readings", "inform_limitation", "ask_clarification", "handoff",
                 "wait", "recommend", "verify_with_staff")
# P27: uma iniciativa comercial não pedida por conversa (D-043, v2 4.1): a alternativa ao item indisponível.
UNSOLICITED_PER_EPISODE = 1
# P08: o pedido na conversa, em validação até o WP-14 da Concierge.
ORDER_MOVES = ("present_terms", "change_cart", "set_fulfillment", "set_delivery_address", "set_payment",
               "commit_order", "repay_order", "repeat_order")
# A passagem entre a conversa e o site (OC-18). O link pedido sai sempre (sem a ponte, só o endereço público,
# sem acesso nem sacola); trazer a sacola do site, só com a ponte da casa ligada (``service.transfer_bridge_channel``,
# a decisão do OC-18), a mesma chave que a loja consulta (X1).
PASSAGE_MOVES = ("send_link", "bring_cart")
# Movimento → a linha de que depende (P08 a P13).
LINE_OF_MOVE = {
    **dict.fromkeys(ORDER_MOVES, "commerce.order_in_conversation"),
    "grant_discount": "commerce.discount_cap_percent",
    "cancel_order": "commerce.cancel_order",
    "amend_order": "commerce.amend_order",
    "recommend": "commerce.recommend",
}
LEVEL_OF_MOVE = {"acknowledge": "A0", "inform": "A0", "cover_readings": "A0", "inform_limitation": "A0",
                 "ask_clarification": "A0", "handoff": "A0", "present_terms": "A1", "change_cart": "A2",
                 "set_fulfillment": "A2", "set_delivery_address": "A2", "set_payment": "A2",
                 "commit_order": "A3", "repay_order": "A2", "repeat_order": "A2", "cancel_order": "A3",
                 "amend_order": "A3", "grant_discount": "A4", "send_link": "A1", "bring_cart": "A2",
                 "recommend": "A0", "wait": "A0", "verify_with_staff": "A0",
                 # A mudança num pedido já feito, cotada e perguntada antes (O7 (a)); quem executa é a linha dela.
                 "present_change": "A1"}
#: Classe de ação → movimentos: o que cada chave da loja liga (``Shop.conversational_live_*``). Todo movimento do
#: perfil tem classe; o de classe desligada não entra no perfil.
ACTION_CLASSES = {
    "inform": ("acknowledge", "inform", "cover_readings", "inform_limitation", "ask_clarification", "recommend"),
    # A equipe: encaminhar, verificar o fato que falta e o aviso de prazo vencido do compromisso com ela.
    "handoff": ("handoff", "verify_with_staff", "wait"),
    # O pedido e o que mexe em pedido feito ou em dinheiro.
    "order": (*ORDER_MOVES, "repay_order", "repeat_order", "present_change", "cancel_order", "amend_order",
              "grant_discount", "send_link", "bring_cart"),
}
SWITCH_FIELD = {"inform": "conversational_live_inform", "handoff": "conversational_live_handoff",
                "order": "conversational_live_order"}
CLASS_OF_MOVE = {move: name for name, moves in ACTION_CLASSES.items() for move in moves}


def live_classes() -> frozenset[str]:
    """As classes de ação ligadas na loja. Sem loja, nenhuma."""
    from shopman.shop.models import Shop

    shop = Shop.load()
    if shop is None:
        return frozenset()
    return frozenset(name for name, field in SWITCH_FIELD.items() if getattr(shop, field, False))


def _live(moves, classes: frozenset[str] | None) -> tuple[str, ...]:
    """Os movimentos das classes ligadas; ``None`` liga todas (a bateria e os cartões)."""
    return tuple(move for move in moves if classes is None or CLASS_OF_MOVE.get(move) in classes)
# P03: o telefone do WhatsApp é identidade transportada. É com ela que a Nice atende,
# cancela e acrescenta hoje (o cliente é o dono do número); o vínculo verificado
# (``weak_verified``) é o que o fato pessoal pede, e está desligado no alpha.
TRANSPORTED = "transported"


def _concierge_config() -> Mapping[str, Any]:
    from . import service

    return service.config()


def channel_ref() -> str:
    """O canal de venda da Concierge (``Channel.ref``), de onde sai o teto do desconto."""
    return str(_concierge_config().get("channel_ref") or CHANNEL)


def _connection(config: Mapping[str, Any]) -> Mapping[str, Any]:
    for connection in (config.get("connections") or {}).values():
        if isinstance(connection, Mapping) and connection.get("channel") == CHANNEL:
            return connection
    return {}


def _tenant() -> str:
    from django.utils.text import slugify

    from shopman.shop.models import Shop

    shop = Shop.load()
    return slugify(shop.name) if shop is not None and shop.name else "shop"


def discount_cap_percent(ref: str | None = None) -> str:
    """O teto do desconto (P09), em %, como texto decimal: o contrato não aceita float."""
    from .discount import max_percent

    value = max_percent(ref or channel_ref())
    return format(value.normalize(), "f")


def house_defaults() -> dict[str, str]:
    """O padrão da casa para o nome curto (P29), pela porta do Shopman: a Nice não lê o catálogo."""
    from shopman.shop.conversational.reference import house_defaults as from_catalog

    return from_catalog()


def house_rule_ids() -> tuple[str, ...]:
    from .house_rules import RULES

    return tuple(rule.id for rule in RULES)


def values(config: Mapping[str, Any] | None = None, *, environment: str = "shadow",
           classes: frozenset[str] | None = None) -> dict[str, Any]:
    """O valor de cada linha ``set``, lido de onde já vive. Uma chamada, uma fotografia."""
    from .handler import MAX_LOOPS

    config = config if config is not None else _concierge_config()
    options = _connection(config).get("options") or {}
    observation = options.get("observation") if isinstance(options.get("observation"), Mapping) else {}
    return {
        "deployment.tenant_environment": {"tenant": _tenant(), "environment": environment},
        "channel.capabilities": {
            "channel": CHANNEL, "provider": str(_connection(config).get("provider") or ""),
            "window_hours": 24, "supports_handoff": True,
            "stable_event_identity_verified": options.get("stable_event_identity_verified") is True,
            "delivery_receipts": options.get("delivery_receipts") is True,
        },
        "identity.by_channel": {CHANNEL: TRANSPORTED,
                                "identity_link_enabled": options.get("identity_link_enabled") is True},
        "model.reader": {"first": "local_rules", "gate": "jev", "extraction": "deepseek",
                         "data_class": "redacted", "connection": "customer_text_approved"},
        "model.spend": {"governor": "shopman.shop.ai_governor"},
        "house_rules": list(house_rule_ids()),
        "moves.enabled": list(_live(ENABLED_MOVES, classes)),
        "commerce.order_in_conversation": list(_live(ORDER_MOVES, classes)),
        "commerce.discount_cap_percent": discount_cap_percent(str(config.get("channel_ref") or CHANNEL)),
        "commerce.cancel_order": "self_service_window",
        "commerce.amend_order": "addition_only",
        # D-043: a alternativa ao indisponível, pelo motor de substitutos da loja (regra suggestion.substitute).
        "commerce.recommend": "substitute_when_unavailable",
        "commerce.unsolicited_initiatives_per_episode": UNSOLICITED_PER_EPISODE,
        "facts.sources": {"price": "offerman", "promise": "stockman", "order": "orderman",
                          "hours": "shop", "allergens": "shop"},
        "staff.queue": {"queue": "operator_alert", "nominal_acceptance": True,
                        "accept_within_seconds": profile_lines.STAFF_ACCEPT_WITHIN_SECONDS,
                        "respond_within_seconds": profile_lines.STAFF_RESPOND_WITHIN_SECONDS},
        "turn.limits": {"max_loops": MAX_LOOPS, "claim_seconds": 120},
        "grant.validity_seconds": profile_lines.GRANT_VALIDITY_SECONDS,
        "episode.inactivity_window_seconds": profile_lines.EPISODE_INACTIVITY_SECONDS,
        "effect.reconciliation_deadline_seconds": profile_lines.RECONCILIATION_DEADLINE_SECONDS,
        "reference.house_defaults": house_defaults(),
        "privacy": {"text": "redacted", "sensitive_leaves": False,
                    "observation_retention_days": str(observation.get("retention_days") or "")},
        "live.mode": {"operation_mode": str(config.get("operation_mode") or "assist"),
                      "read_only": config.get("read_only") is True,
                      "transfer_enabled": config.get("transfer_enabled") is True,
                      "human_return_enabled": config.get("human_return_enabled") is True},
    }


def _line(state: LineState, value: Any) -> dict[str, Any]:
    if state.state == "absent":
        return {"id": state.line_id, "setting": {"status": "absent", "reason": state.absent_reason},
                "owner": state.owner, "decided_at": None, "state": "proposed"}
    return {"id": state.line_id, "setting": {"status": "set", "value": value}, "owner": state.owner,
            "decided_at": state.decided_at, "state": state.state}


def _action(move: str) -> dict[str, Any]:
    level = LEVEL_OF_MOVE[move]
    rule: dict[str, Any] = {"authority": level, "min_identity": {CHANNEL: TRANSPORTED},
                            "confirmation": level in ("A3", "A4")}
    if move in LINE_OF_MOVE:
        rule["line_ref"] = LINE_OF_MOVE[move]
    if move == "grant_discount":
        rule["caps"] = ("commerce.discount_cap_percent",)
    return rule


def build_profile(*, environment: str = "shadow", config: Mapping[str, Any] | None = None,
                  occurred_at: str | None = None, classes: frozenset[str] | None = None) -> DeploymentProfile:
    """O perfil da Nice, validado pelo contrato estrito do framework.

    ``classes``: as classes de ação ligadas (``live_classes``); ``None`` liga todas.
    """
    from django.utils import timezone

    measured = values(config, environment=environment, classes=classes)
    from .service import transfer_bridge_channel

    passage = PASSAGE_MOVES if transfer_bridge_channel() else ("send_link",)
    moves = _live((*ENABLED_MOVES, *ORDER_MOVES, "grant_discount", "present_change", "cancel_order", "amend_order",
                   *passage), classes)
    actions = {move: _action(move) for move in moves}
    # O fato do próprio cliente (pedido, endereço) pede o vínculo verificado, desligado no alpha.
    actions[PERSONAL_INFORM_RULE] = {"authority": "A1", "min_identity": {CHANNEL: "weak_verified"},
                                     "confirmation": False}
    # A situação do pedido ("saiu?", "falta pagar?") no MESMO degrau do caminho de hoje (``order_status``): o telefone
    # que o canal transporta, com a titularidade do Shopman (pedido com dono só pelo cliente; pelo telefone, só o de
    # convidado). Explícito e só para o pedido: endereço e o resto seguem no degrau verificado acima (DEV-2026-137).
    actions[personal_rule_id(ORDER_FACT_KIND)] = {"authority": "A1", "min_identity": {CHANNEL: "transported"},
                                                  "confirmation": False}
    # A sacola que a própria conversa montou ("o que pedi?"): legível no MESMO degrau em que se monta
    # (``change_cart``), nunca acima dele. Quem a montou pelo número lê de volta pelo número.
    actions[personal_rule_id(CART_FACT_KIND)] = {"authority": "A1",
                                                 "min_identity": dict(_action("change_cart")["min_identity"]),
                                                 "confirmation": False}
    at = occurred_at or timezone.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    tenant = measured["deployment.tenant_environment"]["tenant"]
    return DeploymentProfile(
        id=f"profile-nice-{environment}", tenant=tenant, environment=environment,
        trace_id=f"trace-profile-nice-{environment}", occurred_at=at, producer=PRODUCER,
        version=PROFILE_VERSION,
        adapters={"commerce": ("search", "read_item", "promise", "quote", "substitutes", "quote_change"),
                  "channel": ("normalize", "send", "delivery_status", "request_handoff"),
                  # A porta de equipe da Nice (``staff_port.NiceStaff``): perguntar e encaminhar (``ask``), o
                  # compromisso (``open_or_update``) e a devolução (``return_conversation``). Sem elas, o motor não
                  # prometia prazo, e "quero falar com uma pessoa" caía na limitação (#3419).
                  "staff": ("ask", "open_or_update", "return_conversation")},
        catalog_version=CATALOG_VERSION, policy_version=POLICY_VERSION,
        house_rules_ref="shopman.storefront.concierge.house_rules.RULES",
        actions=actions,
        lines=tuple(_line(state, measured.get(state.line_id)) for state in LINES),
        fact_sources={"price": {"source": "offerman", "validity_rule": "per_turn"},
                      "promise": {"source": "stockman", "validity_rule": "per_turn"},
                      "order": {"source": "orderman", "validity_rule": "per_turn"},
                      "hours": {"source": "shop", "validity_rule": "per_turn"},
                      "allergens": {"source": "shop", "validity_rule": "per_turn"}},
        staff_queue={"role": "operator_on_duty", "nominal_acceptance": True,
                     "accept_within_seconds": profile_lines.STAFF_ACCEPT_WITHIN_SECONDS,
                     "respond_within_seconds": profile_lines.STAFF_RESPOND_WITHIN_SECONDS,
                     "after_hours_contingency": "inform_when_team_returns"},
        limits={"max_steps": _max_steps(), "max_seconds": 120, "max_queries": 10, "max_model_calls": MODEL_CALLS_PER_TURN + ADJUDICATIONS_PER_TURN,
                "max_spend": {"amount_minor": 0, "currency": "BRL"}, "reading_context_turns": READING_CONTEXT_TURNS,
                "max_adjudications_per_turn": ADJUDICATIONS_PER_TURN},
        privacy={"purposes": ("service",), "retention_days": _retention(measured), "fields_by_recipient": {}},
    )


def _retention(measured: Mapping[str, Any]) -> dict[str, int]:
    """A retenção da observação, se válida. Inválida, fica fora: a observação não liga
    (``service.observation_policy`` recusa), e desconhecido não vira zero."""
    try:
        days = int(measured["privacy"]["observation_retention_days"])
    except (TypeError, ValueError):
        return {}
    return {"observation": days} if 1 <= days <= 30 else {}


#: O teto de LEITURAS do turno do motor (P16, Engenharia). Não é o ``MAX_LOOPS`` do handler, que conta voltas da
#: IA com ferramentas (e nenhuma leitura de ferramenta): o motor conta cada leitura do sistema de registro. Um
#: fechamento lê a cotação, o que falta e o nome de cada item; cada efeito do turno (a sacola, o recebimento,
#: o endereço, o pagamento) cota de novo e relê o que falta. Com o teto 5 de antes, "pra amanhã, pode fechar"
#: já estourava (calibragem de 23/11, #3482), e uma sacola de 3 produtos estourava com um efeito só: o que falta
#: ficava sem leitura, os termos não se apresentavam e a Nice dizia que não conseguia. 2 (cotação e o que
#: falta) + 8 nomes + 4 efeitos × 2 + 2 de folga (catálogo, item consultado).
MAX_READS_PER_TURN = 20


def _max_steps() -> int:
    """O teto de passos do turno do framework: as leituras do motor (P16)."""
    return MAX_READS_PER_TURN
