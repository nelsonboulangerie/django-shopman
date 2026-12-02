"""Porta de comércio, leitura: catálogo, promessa, cotação, pedido, cliente, política.

Garantias (v2 5.4): fato com fonte e validade; autorização por objeto; consulta
não é reserva; "pode prometer" não é "há unidade separada" (K27). A promessa
devolve quatro leituras, nunca "reservado".
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from conversational_commerce.contracts import Money, Quantity, TermsDocument
from conversational_commerce.contracts.common import (
    CONTRACT_DATACLASS,
    DecimalText,
    Fact,
    Identifier,
    Prediction,
    Text,
    Unknown,
    Value,
)

from .common import Capabilities, TrustedContext

OPERATIONS = (
    "search_catalog",
    "read_item",
    "promise",
    "quote",
    "requirements",
    "read_order",
    "subject_orders",
    "read_customer",
    "read_policy",
    "knowledge",
    "safety",
    "scarcity",
    "resolve_reference",
    "substitutes",
    "quote_change",
    "cart_elsewhere",
)


@dataclass(**CONTRACT_DATACLASS)
class ItemSummary(Value):
    ref: Identifier
    name: Text
    unit: Identifier
    price: Money


@dataclass(**CONTRACT_DATACLASS)
class PromiseReading(Value):
    """Decisão de promessa: o que existe, o que é esperado, o planejado e o que se pode prometer.

    ``promisable`` é ``Known(True|False)``: cabe a quantidade pedida na data, ou não. O porquê fica no sistema de
    registro; ao cliente, indisponível não tem motivo.

    ``available_from`` separa o que há em mãos do que é esperado, quando ``promisable`` é ``Known(True)``:
    ``Known(None)`` é "já está aqui", e ``Known("HH:MM")`` é a hora local, no mesmo dia, a partir da qual a casa
    entrega o item (a fornada das 15h). "Disponível hoje" sem hora sugeriria "agora". Quem não sabe a hora deixa
    ``Unknown(not_supported)``; aí o motor só diz "disponível" com o pronto em mãos (``factual``), nunca pelo
    esperado.
    """

    ref: Identifier
    quantity: Quantity
    factual: Fact
    expected: Fact
    planned: Fact
    promisable: Fact
    available_from: Fact = Unknown(reason="not_supported")


@dataclass(**CONTRACT_DATACLASS)
class CartLine(Value):
    ref: Identifier
    quantity: DecimalText


@dataclass(**CONTRACT_DATACLASS)
class ReferenceReading(Value):
    """O que o trecho dito ("baguete") pode ser no catálogo, e a sacola em volta (O2 da reconstrução).

    É fato, não decisão: qual item o cliente quis, o motor decide (``engine.reference``), com a conversa e o
    padrão da casa. A língua fica aqui, na borda: plural, acento e grafia são da porta, nunca do núcleo.

    - ``mention``/``key``: o trecho, e ele na forma em que a casa guarda o padrão dela (linha
      ``reference.house_defaults``). Sem trecho (só a sacola), os dois são ``None``.
    - ``candidates``: os itens que o trecho nomeia, na ordem do catálogo. A porta já tirou o que o trecho
      contradiz e, se o trecho diz um nome por inteiro, deixa só ele. Vazio: nada do catálogo é o que foi dito.
    - ``cart``: a sacola do sujeito (só a dele, autorização por objeto); sem sacola, vazia.
    - ``suggestion``/``suggestion_kind``: sem candidato, o item que a porta sugere no lugar, e por quê:
      ``spelling`` (o trecho é quase o nome dele: "champagne" e "campagne") ou ``alternative`` (a casa não tem o
      que foi dito, e este é da mesma espécie: "folhado de banana" e o folhado da casa). Sugestão é fato da
      língua, da borda; o motor só a oferece como pergunta, nunca a troca sozinho.
    """

    mention: Text | None = None
    key: Text | None = None
    candidates: tuple[Identifier, ...] = ()
    cart: tuple[CartLine, ...] = ()
    suggestion: Identifier | None = None
    suggestion_kind: Text | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangeQuote:
    """A mudança num pedido já feito, cotada pelo sistema de registro (v2 4.7: termos antes da confirmação).

    ``action`` é o movimento que a executa (``cancel_order``, ``amend_order``, ``grant_discount``); ``target``, o
    pedido (ou, no desconto, a sacola) que o domínio escolheu para o sujeito (o cliente não diz o número); ``terms``, o documento selado do pedido como a mudança o
    deixa (o pedido como está, para cancelar; com o acréscimo, para acrescentar), e é ao hash dele que o "sim" se
    prende (``confirmation_bound_to_target``); ``balance``, o que falta pagar depois da mudança, quando o
    domínio sabe; ``added``, as linhas que a mudança acrescenta (vazio no cancelamento).
    """

    action: Identifier
    target: Identifier
    terms: TermsDocument
    balance: Money | None = None
    added: tuple[CartLine, ...] = ()
    #: O total antes da mudança, quando ela muda o total sem mudar as linhas (o desconto na sacola).
    previous_total: Money | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ChangeRefusal:
    """A recusa da mudança com o motivo que o domínio dá ao cliente ("esse pedido tem um Pix esperando...").

    ``reason`` é a frase do sistema de registro, como a resposta publicada de uma pergunta frequente: o motor a
    diz no lugar da limitação genérica, e oferece a equipe. Quem não tem frase devolve ``Unknown(forbidden)``.
    """

    action: Identifier
    reason: str


@runtime_checkable
class CommerceReadPort(Protocol):
    def capabilities(self) -> Capabilities: ...

    def search_catalog(self, ctx: TrustedContext, query: str) -> tuple[ItemSummary, ...]: ...

    def read_item(self, ctx: TrustedContext, ref: str) -> Fact: ...

    def promise(self, ctx: TrustedContext, ref: str, quantity: Quantity, when: str) -> PromiseReading: ...

    def quote(self, ctx: TrustedContext, cart_ref: str) -> TermsDocument: ...

    def requirements(self, ctx: TrustedContext, cart_ref: str) -> Fact:
        """O que os termos do carrinho ainda exigem, e as opções de cada condição.

        ``Known(value={"missing": [código, ...], <código>: [opção, ...]})``: o código é a condição
        obrigatória ausente (``payment_method``, ``delivery_address``), e as opções saem do canal,
        nunca do texto. Sem nada faltando, ``missing`` é vazio.
        """
        ...

    def read_order(self, ctx: TrustedContext, ref: str) -> Fact: ...

    def subject_orders(self, ctx: TrustedContext) -> tuple[Identifier, ...]:
        """Os pedidos do sujeito do contexto confiável, o mais novo primeiro, quantos a casa mostra.

        Titularidade é da porta (a mesma regra com que ``read_order`` autoriza): nunca pedido de outro sujeito.
        Sem sujeito que a porta resolva, vazio. Fonte que falha levanta ``PortError``. O degrau de identidade com
        que se diz o pedido ao cliente é do perfil (``inform.personal.order``), nunca da porta.
        """
        ...

    def read_customer(self, ctx: TrustedContext, ref: str) -> Fact: ...

    def read_policy(self, ctx: TrustedContext, policy_id: str) -> Fact: ...

    def knowledge(self, ctx: TrustedContext, query: str) -> tuple[Fact, ...]: ...

    def substitutes(self, ctx: TrustedContext, ref: str) -> tuple[ItemSummary, ...]:
        """O que a casa oferece no lugar de ``ref`` indisponível: da mesma função, à venda agora, o melhor
        primeiro (D-043). A relevância é da casa (pão por pão, nunca bebida por pão); sem alternativa relevante,
        vazio: oferecer algo irrelevante é pior que não oferecer. Opcional: quem não sabe não declara a
        operação, e o motor diz só "indisponível"."""
        ...

    def safety(self, ctx: TrustedContext, ref: str | None, concern: str | None) -> Fact:
        """Opcional. O que a casa declara sobre uma preocupação de saúde (alergia, intolerância), do item ``ref`` ou
        da casa toda (``ref`` ``None``), e se isso cobre a ``concern`` dita (como o cliente a disse: a língua é da porta).

        ``Known(value={"notice": texto, "covered": bool, "item_name": nome | None, "item_allergens": texto | None})``:
        ``notice`` é o aviso da casa, inteiro, para citar; ``covered`` diz se o aviso ou a lista do item nomeiam a
        preocupação (sem preocupação dita, ``True``); ``item_allergens`` ``None`` é item sem lista cadastrada, que
        nunca quer dizer "sem alérgeno". Casa sem aviso: ``Known`` com ``notice`` vazio. Fonte que falha:
        ``Unknown(source_failed)``. Nada aqui afirma ausência: quem responde cita o aviso, e o que ele não cobre vai
        à equipe.
        """
    def cart_elsewhere(self, ctx: TrustedContext, cart_ref: str | None) -> Fact:
        """A sacola aberta, com itens, que o sujeito tem em OUTRO canal da casa (o site), lida de lá (OC-18).

        ``Known(None)``: não há. ``Known({...})`` com ``ref`` (a sacola de lá), ``channel`` (o canal dela),
        ``count`` (``{"items": n | None, "lines": m}``: unidades, ou ``None`` com item de peso, e linhas),
        ``subtotal`` (dinheiro), ``can_bring`` (a casa deixa trazê-la para cá agora: a passagem ligada e o sujeito
        com a prova que a passagem pede) e ``moved_from_here`` (é a sacola que ESTA conversa mandou para lá e que lá
        foi aceita). Titularidade é da porta (a sacola de outro sujeito nunca se lê). Fonte que falha levanta
        ``PortError``. Opcional: quem não declara a operação não tem passagem entre canais."""
        ...

    def scarcity(self, ctx: TrustedContext, ref: str) -> Prediction:
        """Opcional; quem não sabe devolve ``Unavailable``."""
        ...

    def quote_change(self, ctx: TrustedContext, action: str, subject_ref: str,
                     parameters: dict) -> ChangeQuote | ChangeRefusal | Unknown:
        """A mudança que o sujeito pede num pedido já feito, cotada: o pedido que o domínio escolhe e os termos
        selados dele depois da mudança. A recusa do domínio é ``Unknown``: ``not_found`` (nenhum pedido do sujeito
        aceita a mudança) ou ``forbidden`` (há o pedido, e a regra da casa não deixa: fora da janela de
        autoatendimento, ou a alteração não é só acréscimo). A recusa com a frase do domínio ao cliente é
        ``ChangeRefusal``: o motor a diz no lugar da limitação genérica. Consulta não é reserva: no efeito, o domínio confere
        de novo. Opcional: quem não declara a operação deixa o motor dizer a limitação."""
        ...

    def resolve_reference(self, ctx: TrustedContext, mention: str, cart_ref: str | None) -> ReferenceReading:
        """O que o trecho dito pode ser no catálogo, e a sacola ``cart_ref`` (só a do sujeito).

        ``mention`` vazio lê só a sacola ("mais um", sem nome). Fonte que falha levanta ``PortError``: o motor
        não resolve, e a necessidade fica sem item (pergunta, nunca chute).
        """
        ...
