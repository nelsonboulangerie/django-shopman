"""A lista fechada de atos, o leitor por regra local e o que cada ato pede.

O leitor (modelo ou regra) só devolve atos desta lista; ato fora dela vira
``unknown`` e a queda é registrada (K05). A regra local de risco SOMA atos, e o
modelo nunca os tira (v2 5.3, passo 3). As palavras das regras são dado da casa
(``LocalRules``); as do pacote são um vocabulário de teste neutro.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

ACTS: tuple[str, ...] = (
    "greet",
    "thank",
    "ask_hours",
    "ask_price",
    "ask_item",
    "ask_info",
    "ask_identity",
    "ask_allergen",
    "business_inquiry",
    "change_quantity",
    "choose_fulfillment",
    "choose_payment",
    "give_address",
    "place_order",
    "cancel_order",
    "pay_again",
    "repeat_order",
    "add_to_order",
    "ask_discount",
    "complain",
    "request_human",
    "ask_recommendation",
    "decline_offers",
    "accept_offers",
    "affirm",
    "deny",
    "ask_options",
    "ask_order",
    "ask_other_channel",
    "ask_this_channel",
    "decline_other_channel",
    "unknown",
)
COURTESY_ACTS = frozenset({"greet", "thank"})
# ``ask_options`` responde à pergunta da condição pedindo as opções ("outro", "quais?"): nem sim, nem não.
ANSWER_ACTS = frozenset({"affirm", "deny", "ask_options"})
# O cliente declara o que quer da casa: vira memória declarada (F10), e a resposta é cortesia.
DECLARATION_ACTS = frozenset({"decline_offers", "accept_offers"})
# ``ask_info`` é a pergunta frequente ("tem estacionamento?", "aceitam pet?"): o leitor devolve o trecho
# (``topic``), e a porta de conhecimento diz se a casa tem resposta aprovada para ele (``commerce_read.knowledge``).
# ``ask_order`` é a situação do pedido do próprio cliente ("saiu?", "falta pagar?", "cadê meu pedido?"); o campo
# ``order`` (opcional) é o código dito. O fato é pessoal: o degrau de identidade é o da regra do perfil
# ``inform.personal.order`` (``catalog.preconditions``).
# ``ask_identity`` é "com quem eu falo?": a resposta é a política de identidade da casa (``read_policy("identity")``),
# nunca "sou uma pessoa". ``ask_allergen`` é a pergunta de saúde sobre o item ou a casa ("o croissant tem castanha?"):
# o leitor devolve o trecho do item (``mention``) e a preocupação como dita (``concern``), e a porta diz o aviso da
# casa e se ele cobre a preocupação (``commerce_read.safety``). Nada disso afirma ausência de alérgeno.
QUERY_ACTS = frozenset({"ask_hours", "ask_price", "ask_item", "ask_info", "ask_order", "ask_identity",
                        "ask_allergen"})
# ``business_inquiry`` é o assunto de outra mesa da casa (vaga, parceria, fornecedor, encomenda especial): o leitor
# diz qual (``desk``, identificador do perfil), e quem responde é a equipe (``handoff``), não a automação.
INQUIRY_ACTS = frozenset({"business_inquiry"})
CHANGE_ACTS = frozenset({"change_quantity", "choose_fulfillment", "choose_payment", "give_address", "place_order",
                         "cancel_order", "pay_again", "repeat_order", "add_to_order", "ask_discount"})
# ``pay_again``: pagar de novo o pedido já feito, ou de outra forma (``{"method"}`` opcional, a forma pedida); quem
# decide qual pedido e o que dá para fazer é o domínio. ``repeat_order``: remontar no carrinho o pedido que venceu sem
# pagamento, com o preço de agora.
# As mudanças num pedido já feito: cotadas pela porta (``commerce_read.quote_change``) e apresentadas antes da
# confirmação (``present_change``), como a sacola antes de fechar. O "sim" executa (``cancel_order``, ``amend_order``).
# O desconto se cota igual, mas não se pergunta: se aplica e se anuncia no mesmo turno (``grant_discount``).
ORDER_CHANGE_ACTS = {"cancel_order": "cancel_order", "add_to_order": "amend_order", "ask_discount": "grant_discount"}
# A passagem entre os canais da casa (OC-18): o cliente pede para ver ou seguir no outro canal da casa (o site), pede
# para seguir aqui, trazendo para cá a sacola que tem lá (``cart``: a fala nomeia a sacola, "traz a sacola"), ou só
# recusa o outro canal ("não quero o site"). Recusar não traz nada: diz onde a sacola está. Pedido de produto com
# "pra cá" ("traz 2 pães pra cá") é ``change_quantity``, nunca passagem.
CHANNEL_ACTS = frozenset({"ask_other_channel", "ask_this_channel", "decline_other_channel"})
# ``give_address`` não tem campo: quem lê marca só que a fala traz o endereço. O endereço se lê do texto
# original, pela referência protegida do evento, dentro do efeito (P17: o texto pessoal nunca vai a contrato).
#: O campo sem o qual o ato não se cumpre: lido sem ele, o motor pergunta (``ask_clarification``), nunca
#: diz a limitação ("vou pagar" sem a forma é pergunta, não pedido impossível).
REQUIRED_FIELDS = {"choose_payment": "method"}
# Os campos de leitura de ``choose_fulfillment``: quando (dia, hora) e como (retirada ou entrega).
# A janela do dia não é dita: é a casa que a dá, no recibo.
FULFILLMENT_FIELDS: tuple[str, ...] = ("date", "mode", "time")
FULFILLMENT_MODES: tuple[str, ...] = ("pickup", "delivery")


@dataclass(frozen=True, slots=True)
class LocalRules:
    """Regras locais por palavra, sem modelo: o portão do passo 2 e a queda do passo 3.

    ``acts``: ato → padrões (regex, sem diferenciar maiúsculas).
    ``risk``: padrões que SOMAM um ato de risco (``complain``), qualquer que seja o leitor.
    """

    acts: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    risk: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for act in (*self.acts, *self.risk):
            if act not in ACTS:
                raise ValueError(f"regra local para ato fora da lista: {act!r}")

    def read(self, text: str) -> tuple[str, ...]:
        return tuple(act for act, patterns in self.acts.items()
                     if any(re.search(p, text, re.IGNORECASE) for p in patterns))

    def risk_acts(self, text: str) -> tuple[str, ...]:
        return tuple(act for act, patterns in self.risk.items()
                     if any(re.search(p, text, re.IGNORECASE) for p in patterns))


# Vocabulário neutro de teste. A casa troca pelo dela, na língua dela.
TEST_RULES = LocalRules(
    acts={
        "greet": (r"\bhello\b", r"\bhi\b"),
        "thank": (r"\bthanks?\b", r"\bthank you\b"),
        "ask_hours": (r"\bhours?\b", r"\bopen\b"),
        "ask_price": (r"\bprice\b", r"\bhow much\b", r"\bcost\b"),
        "change_quantity": (r"\bmake it\b", r"\bchange\b"),
        "choose_fulfillment": (r"\bpick ?up\b", r"\bdeliver(y)?\b"),
        "choose_payment": (r"\bpay (by|with)\b",),
        "give_address": (r"\b(deliver to|my address is)\b",),
        "place_order": (r"\bplace (the |my )?order\b", r"\bcheck ?out\b"),
        "cancel_order": (r"\bcancel\b",),
        "pay_again": (r"\bpay again\b", r"\bnew payment link\b"),
        "repeat_order": (r"\b(repeat|redo) (the |my )?order\b",),
        "affirm": (r"^\s*(yes|yeah|ok)\b",),
        "deny": (r"^\s*no\b",),
        "ask_options": (r"^\s*(another( one)?|which ones)\s*\??\s*$",),
        "request_human": (r"\b(talk|speak) to (a |an )?(person|human|someone)\b",),
        "ask_recommendation": (r"\bcan you (suggest|recommend)\b", r"\bwhat do you recommend\b"),
        "decline_offers": (r"\bno (more )?suggestions\b", r"\bstop suggesting\b"),
        "accept_offers": (r"\byou can suggest\b",),
        "ask_other_channel": (r"\b(send|open|see)\b.*\bwebsite\b",),
        "ask_this_channel": (r"\bbring (my|the) cart here\b", r"\brather order here\b"),
        "decline_other_channel": (r"\bno website\b",),
    },
    risk={"complain": (r"\bcomplain", r"\bwrong order\b", r"\brefund\b")},
)


def only_courtesy(acts: Iterable[str]) -> bool:
    acts = set(acts)
    return bool(acts) and acts <= COURTESY_ACTS


def validate(acts: Iterable[str]) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(atos válidos, atos recusados por estarem fora da lista)."""
    good, refused = [], []
    for act in acts:
        (good if act in ACTS else refused).append(act)
    return tuple(dict.fromkeys(good)), tuple(refused)
