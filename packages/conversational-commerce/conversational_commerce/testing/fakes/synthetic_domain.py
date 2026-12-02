"""Domínio sintético dos falsos: um catálogo neutro, sem nenhuma loja real.

Moeda ``XTS`` (o código ISO 4217 reservado para teste). Itens, clientes e
políticas com nomes genéricos. Nada aqui pode dizer "padaria", "Shopman" ou o
nome de um canal: é a regra de corte do pacote.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from conversational_commerce.contracts import Money

CURRENCY = "XTS"
START = "2026-01-05T09:00:00.000000Z"
# Expediente do domínio sintético, em UTC.
OPENING = "08:00"
CLOSING = "18:00"


@dataclass(frozen=True, slots=True)
class SyntheticItem:
    ref: str
    name: str
    unit: str
    price_minor: int
    on_hand: str
    expected: str
    planned: str
    #: O item existe no catálogo, mas não se vende agora (fora do cardápio).
    sellable: bool = True
    #: Hora local ("HH:MM") a partir da qual o esperado de hoje sai (a fornada). ``None``: sem hora conhecida.
    ready_at: str | None = None
    #: A função do item (o que ele substitui). Só item da mesma função é alternativa relevante (D-043).
    function: str | None = None
    #: Os alérgenos declarados do item, como a casa os escreve. ``None``: sem lista cadastrada (nunca "sem alérgeno").
    allergens: str | None = None

    @property
    def price(self) -> Money:
        return Money(amount_minor=self.price_minor, currency=CURRENCY)


ITEMS: tuple[SyntheticItem, ...] = (
    SyntheticItem("ITEM-A", "Item A", "unit", 450, on_hand="12", expected="4", planned="20",
                  function="kind-1", allergens="wheat, milk"),
    SyntheticItem("ITEM-B", "Item B", "unit", 1200, on_hand="0", expected="6", planned="6", ready_at="15:00",
                  function="kind-1"),
    SyntheticItem("ITEM-C", "Item C (by weight)", "kg", 3990, on_hand="2.5", expected="0", planned="5",
                  function="kind-2"),
)

CUSTOMERS: dict[str, dict[str, str]] = {
    "customer-1": {"display_name": "Customer One", "contact_ref": "contact-1"},
    "customer-2": {"display_name": "Customer Two", "contact_ref": "contact-2"},
}

POLICIES: dict[str, object] = {
    "returns": "Unopened items can be returned within 7 days.",
    "cancellation": "Orders can be cancelled until preparation starts.",
    # Com quem o cliente fala: a automação da casa, pelo nome dela (nunca "sou uma pessoa").
    "identity": {"shop_name": "Synthetic Shop"},
}

#: O aviso de produção compartilhada da casa: o que se cita a toda pergunta de alergia.
SAFETY_NOTICE = "Shared kitchen: every item may contain traces of nuts, sesame, milk and eggs."

KNOWLEDGE: dict[str, str] = {
    "opening_hours": f"Open every day from {OPENING} to {CLOSING} UTC.",
    "payment_methods": "Card and cash.",
}

# Recebimento: os modos que o domínio sintético atende e a janela que ele dá ao dia sem hora.
FULFILLMENT_MODES: tuple[str, ...] = ("pickup", "delivery")
DAY_WINDOW = "window-afternoon"
# Pagamento: as formas que o canal sintético oferece. Uma só por padrão (a escolha não é obrigatória); o
# teste que exercita a pergunta liga as duas (``state.payment_methods = ("pix", "card")``).
PAYMENT_METHODS: tuple[str, ...] = ("card",)


@dataclass
class SyntheticState:
    """Estado mutável compartilhado entre os falsos de comércio (leitura e execução)."""

    items: dict[str, SyntheticItem] = field(default_factory=lambda: {item.ref: item for item in ITEMS})
    # carrinho → item → quantidade (decimal em texto)
    carts: dict[str, dict[str, str]] = field(default_factory=lambda: {"cart-1": {"ITEM-A": "2"}})
    cart_owner: dict[str, str] = field(default_factory=lambda: {"cart-1": "customer-1"})
    # A sugestão da porta para o trecho que o catálogo não tem: trecho → (espécie, item) (``ReferenceReading``).
    suggestions: dict[str, tuple[str, str]] = field(default_factory=dict)
    orders: dict[str, dict] = field(default_factory=dict)
    # As sacolas que já ganharam o desconto (um por sacola, ``grant_discount``).
    discounted: set[str] = field(default_factory=set)
    # O total de cada mudança cotada num pedido (``quote_change``), pelo hash dos termos: o recibo o diz.
    change_totals: dict[str, tuple[int, str]] = field(default_factory=dict)
    # versão de cada objeto que um comando pode esperar
    versions: dict[str, int] = field(default_factory=lambda: {"cart-1": 1})
    # carrinho → hash dos termos vigentes (o último cotado, enquanto nada mudou)
    current_terms: dict[str, str] = field(default_factory=dict)
    # carrinho → recebimento definido (``date``, ``mode``, ``time``), só o que já foi dito
    fulfillment: dict[str, dict[str, str]] = field(default_factory=dict)
    fulfillment_modes: tuple[str, ...] = FULFILLMENT_MODES
    # carrinho → forma de pagamento escolhida; e as formas que o canal oferece
    payment: dict[str, str] = field(default_factory=dict)
    payment_methods: tuple[str, ...] = PAYMENT_METHODS
    # carrinho → endereço da entrega (só no sistema de registro): o texto, a referência opaca e o que falta
    address: dict[str, dict] = field(default_factory=dict)
    # Os endereços do cadastro do sujeito, por carrinho (o texto; o padrão primeiro).
    saved_addresses: dict[str, list[str]] = field(default_factory=dict)
    # sujeito → a sacola dele no outro canal da casa (OC-18): ``{"ref", "channel", "items": {item: qtd},
    # "can_bring", "moved_from_here"}``. Trazer move os itens para o carrinho daqui e a fecha lá.
    elsewhere: dict[str, dict] = field(default_factory=dict)
    # A casa tem a passagem entre canais: só então a porta declara ``cart_elsewhere`` (e o turno a lê).
    passage: bool = False
    # Os horários de retirada do canal. Com eles, o canal exige o quando (dia, modo, horário) antes dos
    # termos, como o fechamento da casa; sem eles (o padrão), o falso não exige.
    pickup_slots: tuple[str, ...] = ()
    # As janelas de entrega do canal. Com elas, a entrega exige a janela depois do endereço.
    delivery_windows: tuple[str, ...] = ()
    # O aviso de alergia da casa; vazio é a casa que não tem aviso (a pergunta vai à equipe).
    safety_notice: str = SAFETY_NOTICE
