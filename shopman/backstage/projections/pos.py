"""POSProjection — read models for the POS terminal (Fase 5).

Translates product listings, collections, and cash session state into
immutable projections for the POS page. Replaces the inline ``_load_products``
logic from ``shopman.backstage.views.pos``.

Never imports from ``shopman.backstage.views.*``.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from django.conf import settings
from django.utils import timezone
from shopman.offerman.models import Collection, Product
from shopman.orderman.models import Session
from shopman.utils.formatting import format_clock, format_local
from shopman.utils.monetary import format_money, monetary_mult

from shopman.backstage.constants import POS_CHANNEL_REF
from shopman.backstage.presentation.status import payment_method_label
from shopman.backstage.services.integration_readiness import (
    build_provider_readiness,
    focus_nfe_readiness,
    payment_link_readiness,
)
from shopman.shop import product_options
from shopman.shop.projections.catalog_context import choice_group as product_choice_group
from shopman.shop.projections.catalog_context import choice_group_label as product_choice_group_label
from shopman.shop.projections.catalog_context import option_groups as product_option_groups
from shopman.shop.projections.types import (
    Action,
    AddressAutocompleteProjection,
    SavedAddressProjection,
)
from shopman.shop.services import pos_offline_sale, weighed_sale
from shopman.shop.services.channel_policy import resolve_channel_policy
from shopman.shop.services.pos_intent import (
    POS_SALE_INTENT_PAYLOAD_KEYS,
    POS_SALE_INTENT_RECEIPT_CHANNELS,
    POS_SALE_INTENT_VERSION,
)

logger = logging.getLogger(__name__)


# ── Projections ────────────────────────────────────────────────────────


@dataclass(frozen=True)
class POSProductProjection:
    """A single product tile in the POS grid."""

    sku: str
    name: str
    price_q: int
    price_display: str
    collection_ref: str
    # Apresentação da coleção primária (Collection.metadata): cor hex da paleta
    # NB e nome de ícone Lucide — vestem o tile sem foto (fundo tintado + ícone
    # + SKU). Vazio quando a coleção não define a chave.
    collection_color: str = ""
    collection_icon: str = ""
    image_url: str = ""
    # Código de barras da embalagem (``metadata['social']['gtin']``), para o
    # leitor do balcão. O leitor DIGITA no campo de busca: sem o código no
    # índice, bipar um pote de geleia não achava nada. Vazio no que a casa faz
    # — pão não tem código de barras.
    gtin: str = ""
    # Esgotado de verdade no escopo do canal do PDV (stockman, leitura em lote).
    # O tile fica visível porém inerte com o selo "Esgotado" — sumir o produto
    # da grade faria o operador procurar um botão que "sumiu".
    sold_out: bool = False
    # Por que o tile está inerte, quando o motivo não é o genérico "Esgotado":
    # "Sem caixa" = caixa presente cuja caixa física (componente de estoque
    # limitado, ``metadata['kit_packaging']``) acabou. Vazio = "Esgotado".
    sold_out_reason: str = ""
    # Quantas unidades a casa ainda promete HOJE (o teto do Stockman, a mesma régua
    # do "Esgotado"), para o tile dizer "Restam 3" (#2610, WP-E8). ``None`` quando
    # o número não vale como "restam": item sem rastreio de estoque, sem teto, só
    # com fornada futura (nada pronto na prateleira), esgotado, ou vendido por peso.
    units_left: int | None = None
    # O item está ACABANDO (DEV-2026-077): o saldo chegou à porcentagem do SKU
    # (``shop/services/running_low.py``, a mesma régua do "Últimas N un." da
    # Cozinha). É só então que o tile mostra o ``units_left`` à vista; fora disso
    # o número fica para o hover e o foco no PC.
    running_low: bool = False
    # O QUANDO da venda na hora (DEV-2026-1673): há lote de hoje ainda não fechado.
    # ``shelf_left`` é o que está PRONTO na vitrine, e ``batch_ready_at`` o instante
    # (ISO, fuso da casa) em que o lote chega a ela. O tile só diz a hora quando a
    # vitrine não cobre a próxima unidade, e nunca bloqueia por isso. ``None`` sem lote
    # aberto. Com lote e sem hora à frente (atrasado, sem previsão), a hora vem vazia
    # e o tile diz "Esperando o lote" (DEV-2026-1677).
    shelf_left: int | None = None
    batch_ready_at: str = ""
    # Vendido por peso (``Product.unit == "kg"``): ``price_q`` é o preço DO
    # QUILO, e tocar o tile pede o valor da etiqueta (ou o peso) em vez de somar
    # uma unidade. Ver ``shop/services/weighed_sale.py``.
    sold_by_weight: bool = False
    # Cartão de escolha (``Product.metadata["choice_group"]``, escrito no Admin):
    # produtos com o mesmo nome aqui viram UM tile na grade, que abre a escolha
    # entre eles. Cada escolha lança o próprio SKU. Vazio = tile próprio.
    choice_group: str = ""
    # O que se escolhe no cartão ("Sabor"), escrito na aba Escolhas. Vazio = sem rótulo.
    choice_group_label: str = ""
    # Escolhas no produto (sabor obrigatório, adicionais com preço), no formato
    # público de ``catalog_context.option_groups``. Com grupo, tocar o tile abre
    # a escolha antes de lançar. Vazio = lança direto.
    option_groups: tuple[dict, ...] = ()
    # Para que estação da cozinha o produto vai quando a linha é enviada (o
    # roteamento real, ``services/kds.kitchen_routes_for_skus``). A linha nova
    # diz "vai à cozinha" antes do envio (v4). Vazio = não vai à cozinha.
    kitchen_station: str = ""
    # A estação dele tem o envio automático ligado (opcional por estação,
    # desligado por padrão): o PDV envia a linha nova sozinho ao sair da comanda.
    kitchen_auto_fire: bool = False
    # A estação dele é de PREPARO (feito na hora). Na venda de balcão em que o
    # cliente leva a mercadoria, só o de preparo vai à cozinha ao finalizar; o de
    # separação (pão de vitrine) já está na mão dele (beta 05/11, PDV-09).
    kitchen_prep: bool = False
    # Desconto no ar (promoção automática do canal ou Hora da Xepa): ``price_q`` é o
    # preço que o motor cobra AGORA, e a etiqueta cheia vem aqui para o tile
    # mostrá-la riscada. Zero/vazio = sem desconto, ``price_q`` é a etiqueta.
    list_price_q: int = 0
    list_price_display: str = ""
    discount_label: str = ""


@dataclass(frozen=True)
class POSPriceWindowProjection:
    """A janela de desconto por horário do PDV (Hora da Xepa) no instante da leitura.

    ``next_change_at`` é quando ela abre (fechada) ou fecha (aberta): a tela relê
    a projeção nesse instante e o preço da grade troca sem recarregar a página.
    """

    active: bool
    label: str
    discount_percent: int | float
    starts_at: str
    ends_at: str
    next_change_at: str


@dataclass(frozen=True)
class POSCollectionProjection:
    """A collection tab in the POS filter bar."""

    ref: str
    name: str


@dataclass(frozen=True)
class POSPaymentMethodProjection:
    """A payment method option in the POS."""

    ref: str
    label: str
    # Em quais modos do PDV a forma aparece ("counter", "order"). A projeção é
    # do terminal e o modo é da venda, que troca na tela sem nova leitura; então
    # a tela filtra por aqui, e o ``close_sale`` recusa o que vier de fora.
    sales_modes: tuple[str, ...] = ("counter", "order")


@dataclass(frozen=True)
class POSFulfillmentOptionProjection:
    """A fulfillment option the POS is allowed to submit."""

    ref: str
    label: str
    description: str
    requires_address: bool


@dataclass(frozen=True)
class POSPaymentCollectionProjection:
    """Where payment is collected for a POS sale."""

    ref: str
    label: str
    description: str
    fulfillment_types: tuple[str, ...]
    payment_method_refs: tuple[str, ...]


@dataclass(frozen=True)
class POSCheckoutOptionProjection:
    """A stable option value accepted by the POS sale intent."""

    ref: str
    label: str
    description: str = ""


@dataclass(frozen=True)
class POSCheckoutFieldProjection:
    """A payload field a POS surface may collect during checkout."""

    ref: str
    payload_key: str
    section_ref: str
    label: str
    input_type: str
    required: bool = False
    required_when: dict[str, object] = field(default_factory=dict)
    placeholder: str = ""
    help_text: str = ""
    max_length: int = 0
    options: tuple[POSCheckoutOptionProjection, ...] = ()
    capability_ref: str = ""


@dataclass(frozen=True)
class POSCheckoutSectionProjection:
    """Logical checkout section independent from any concrete UI layout."""

    ref: str
    label: str
    description: str
    field_refs: tuple[str, ...]


@dataclass(frozen=True)
class POSCheckoutContractProjection:
    """Canonical headless checkout contract for POS operator surfaces."""

    intent_version: str
    allowed_payload_keys: tuple[str, ...]
    sections: tuple[POSCheckoutSectionProjection, ...]
    fields: tuple[POSCheckoutFieldProjection, ...]
    receipt_channels: tuple[POSCheckoutOptionProjection, ...]
    tender_methods: tuple[POSCheckoutOptionProjection, ...]
    cash_tender_delta_presets_q: tuple[int, ...]
    discount_types: tuple[POSCheckoutOptionProjection, ...]
    discount_reasons: tuple[POSCheckoutOptionProjection, ...]
    customer_memory_actions: tuple[POSCheckoutOptionProjection, ...]
    capabilities: dict[str, object]


@dataclass(frozen=True)
class POSChangeRequestProjection:
    """Um pedido de troco pendente, à espera de alguém trazer.

    Existe para o troco não sair andando: o operador pede, o gerente traz, e a
    troca acontece no balcão à vista de todos, em vez de alguém atravessar a
    loja com dinheiro por um trajeto que a câmera cobre só em parte.

    ⚠️ Não carrega nada de fechamento. Trocar dinheiro é net zero — o total da
    gaveta não muda — e um valor daqui perto do esperado convidaria a próxima
    tela a somar os dois.
    """

    ref: str
    amount_q: int
    amount_display: str
    #: As cédulas/moedas pedidas, em centavos, do maior para o menor. Vazio é um
    #: pedido completo ("me traz R$ 100"): a lista refina, não obriga.
    denominations: tuple[int, ...]
    note: str
    requested_by: str
    requested_at: str


@dataclass(frozen=True)
class POSPendingCashRefundProjection:
    """Um pedido cancelado cujo dinheiro ainda não saiu de nenhuma gaveta.

    Cancelar não é devolver: o gestor cancela às 22h e ninguém abriu gaveta. A
    pendência fica visível na antesala até alguém com turno aberto entregar o
    dinheiro ("Devolver"), e só então o Payman e o livro registram a devolução.
    """

    order_ref: str
    amount_q: int
    amount_display: str
    customer_name: str
    cancelled_at: str  # ISO datetime, "" quando o pedido não guarda
    # "cancelled" (venda cancelada: devolve tudo) · "reduced" (encomenda editada
    # que ficou mais barata: devolve a diferença). A tela diz qual é.
    reason: str = "cancelled"
    reason_label: str = "Venda cancelada"


@dataclass(frozen=True)
class POSOfflineReviewSaleProjection:
    """Um item de venda sem conexão "a conferir": o catálogo não explica o preço cobrado.

    A venda entrou (o dinheiro já estava na gaveta), e o turno só fecha com o
    gerente (``close_cash_shift``). Uma linha por item: SKU, preço do catálogo
    na hora da cobrança, preço cobrado e quem operava.
    """

    order_ref: str
    sku: str
    name: str
    qty_display: str
    catalog_price_display: str  # "R$ 12,00", ou "" quando o catálogo não tinha o item
    charged_price_display: str
    operator: str
    captured_at_display: str = ""  # "14:32"


@dataclass(frozen=True)
class POSPendingCardMachineRefundProjection:
    """Venda paga na maquininha que precisa de estorno NA maquininha.

    Cancelada, devolvida (toda ou em parte) ou encomenda que ficou mais barata.
    O sistema não fala com a maquininha (o cartão do balcão é atestado), então o
    estorno também é: o operador estorna nela e toca "Estornei na maquininha", e
    só então o Payman registra. Até lá a pendência fica no *Precisa de você*.
    """

    order_ref: str
    amount_q: int
    amount_display: str
    customer_name: str
    method_label: str  # "Crédito" · "Débito" · "Cartão"
    #: ``cancelled`` · ``returned`` · ``partial_return`` · ``reduced``.
    reason: str = "reduced"
    reason_label: str = ""  # "Venda cancelada" · "Venda devolvida" · ...
    #: Como achar a transação na maquininha: hora da aprovação, NSU e
    #: autorização quando houver ("Aprovado em 13/10 às 14:32 · NSU 123456").
    lookup_display: str = ""


@dataclass(frozen=True)
class POSClosePendencyProjection:
    """Uma coisa pendurada que quem fecha o caixa precisa ver pelo nome (WP-E11).

    ``kind``: ``kitchen_tab`` (comanda que foi à cozinha e não foi paga),
    ``change_request`` (troco pedido e não atendido) ou ``cash_refund``
    (devolução em dinheiro não feita). A ``key`` volta ao servidor no
    fechamento (``acknowledged_pending``): é a prova de que a tela mostrou.
    """

    key: str
    kind: str
    label: str
    detail: str


@dataclass(frozen=True)
class POSCashRuntimeProjection:
    """Active cash runtime resolved for the current operator surface."""

    has_open_shift: bool
    shift_id: int | None
    terminal_ref: str
    terminal_label: str
    operator_username: str
    opened_at: str
    # Quem ABRIU a gaveta (``Shift.opened_by``). Não é quem opera agora: "turno
    # aberto às 08:45 por joyce" atribuía a abertura do admin a quem estava no
    # balcão (beta 05/11, PDV-19). Vazio sem turno aberto.
    opened_by_username: str = ""
    # Dois valores: "open" e "closed". Houve um terceiro, `terminal_occupied`,
    # com quatro campos de bloqueio ao lado — de quando a custódia era da pessoa
    # e a gaveta podia estar "ocupada por outra". Saíram inteiros: com a custódia
    # na gaveta não há bloqueio a comunicar.
    status: str = "closed"
    # O operador atual pode ver a APURAÇÃO (esperado, contado, diferença)?
    #
    # Quem sabe o esperado não conta às cegas: confere um gabarito. O balcão
    # opera o turno inteiro sem isso, e o gerente também — `setup_groups` não dá
    # `audit_shift` a ele. Sai `false` para quase todo mundo, de propósito.
    can_audit_cash: bool = False
    # Só os PENDENTES, e o nome diz isso: atendido e cancelado ficam na trilha do
    # turno, não na tela. Uma lista chamada `change_requests` que mostrasse tudo
    # faria o balcão procurar troco para pedido já resolvido.
    pending_change_requests: tuple[POSChangeRequestProjection, ...] = ()
    # Devoluções em dinheiro que esperam uma gaveta aberta. Aparecem em todo
    # turno aberto do canal (não são "deste turno": são do caixa), porque quem
    # estiver com a gaveta aberta é quem vai devolver.
    pending_cash_refunds: tuple[POSPendingCashRefundProjection, ...] = ()
    # Estornos a fazer na maquininha (encomenda paga no cartão do balcão que
    # ficou mais barata). Como o dinheiro: do caixa, não deste turno.
    pending_card_machine_refunds: tuple[POSPendingCardMachineRefundProjection, ...] = ()
    # Vendas sem conexão deste turno cobradas por um preço que o catálogo não
    # explica: o fechamento as lista e só fecha com o gerente.
    offline_review_sales: tuple[POSOfflineReviewSaleProjection, ...] = ()
    # O pendurado que o fechamento confere (WP-E11, ``close_pendencies``): o
    # servidor recusa fechar com item que a tela não mostrou.
    close_pendencies: tuple[POSClosePendencyProjection, ...] = ()
    # Contas na casa com saldo em aberto: quem está com a gaveta aberta é quem
    # recebe o acerto (em dinheiro entra no livro dele; pix/cartão é atestado).
    account_balances: tuple[POSAccountBalanceProjection, ...] = ()
    # Sugestão FIXA de fundo de troco para a abertura guiada — config do
    # terminal (`Terminal.metadata["default_float_q"]`), editável no Admin.
    # ⚠️ Regime cego: este número é escolha do gestor, NUNCA leitura da gaveta.
    # Derivá-lo do contado/esperado de fechamentos vazaria o gabarito da
    # contagem cega para quem conta.
    default_float_q: int = 0
    default_float_display: str = ""  # "R$ 200,00"; "" quando não configurado
    # Quantos dispositivos têm confiança válida NESTE balcão (D-007: vários no
    # mesmo terminal, com visibilidade). É informação, não estado: não bloqueia
    # nada e não é o `terminal_occupied` de volta. Com a custódia na gaveta, dois
    # tablets dividem turno e livro, e quem está num deles precisa saber disso.
    station_devices: int = 0
    # A gaveta abriu num dia ANTERIOR e ninguém a fechou: as vendas de hoje estão
    # entrando no caixa daquele dia. Quem fecha é a gerência (``close_cash_shift``),
    # e o balcão não para por isso; o que não pode é misturar os dias em silêncio.
    # A tela avisa operador e gerência com o dia ("14/12") e o que fazer. Falso sem turno aberto.
    opened_before_today: bool = False
    opened_day_display: str = ""  # "14/12": o dia em que a gaveta abriu; "" sem turno aberto
    # O fundo de troco de agora, quem abriu, e por que ele já não se corrige ("" enquanto se corrige).
    float_q: int | None = None
    float_lock: str = ""
    opened_by_name: str = ""


@dataclass(frozen=True)
class POSCustomerMemoryProjection:
    """Consumption memory resolved for an operator-assisted POS customer."""

    total_orders: int
    average_order_display: str
    favorite_product: str
    favorite_item: dict[str, object]
    last_order_items: tuple[dict[str, object], ...]


@dataclass(frozen=True)
class POSCustomerLookupProjection:
    """Customer data a POS surface can prefill without reading Guestman."""

    ref: str
    name: str
    phone: str
    email: str
    #: CPF/CNPJ já conhecido — pré-preenche o "CPF na nota" do checkout. O
    #: operador pode digitar OUTRO na venda (conveniência); o merge no Guestman
    #: é preenche-se-vazio e nunca sobrescreve o cadastro.
    tax_id: str
    #: O cliente JÁ optou antes por CPF na nota / nota por e-mail? Pré-marca o
    #: checkout (editável). Chaves: cpf_na_nota, email_receipt.
    fiscal_prefs: dict
    #: Observações do balcão ("prefere bem assado", "busca às 17h"). Editável no PDV.
    notes: str
    #: Restrições alimentares — dado de SEGURANÇA: chip de alerta no balcão.
    dietary_restrictions: str
    #: Aniversário: "15/05" para exibir; os bools dirigem o chip do mês e o
    #: aviso do DIA. A promoção de aniversariante é do Core (Promotion.birthday_only,
    #: aplicada sozinha no reprice) — aqui é só a consciência do operador.
    birthday_display: str
    is_birthday_today: bool
    is_birthday_month: bool
    #: Nome da promoção de aniversariante ATIVA, se alguma existir configurada.
    #: Vazio = nenhuma — e aí o aviso não promete desconto nenhum.
    birthday_promo_label: str
    #: A faixa de preço do cliente (`PriceTier.ref`). Chamava-se `loyalty_group`, e era o
    #: TERCEIRO nome errado da mesma coisa: fidelidade é o `LoyaltyAccount` (bronze/ouro),
    #: e nada disto tem a ver com ela.
    price_tier: str
    is_staff: bool
    default_address: SavedAddressProjection | None
    saved_addresses: tuple[SavedAddressProjection, ...]
    memory: POSCustomerMemoryProjection
    # Conta na casa (WP-10): o cliente pode comprar "em conta" (só o Admin liga;
    # ``Customer.metadata.house_account``) e quanto deve hoje (derivado do Payman).
    # Sem a flag o PDV nem mostra a opção: dado opcional faz a tela crescer.
    house_account: bool = False
    account_balance_q: int = 0
    #: O desconto automático do GRUPO do cliente neste balcão ("Aliança Francesa ·
    #: 10%"). É a promoção que o Core aplica sozinha no reprice (``customer_segments``
    #: casa a faixa); aqui ela só ganha nome, para o operador saber que vai entrar.
    #: Vazio = o grupo do cliente não tem desconto no PDV, e a tela não promete nada.
    group_discount_label: str = ""


@dataclass(frozen=True)
class POSAccountBalanceProjection:
    """Um cliente com conta na casa e saldo em aberto (Σ dos intents ``account`` autorizados)."""

    customer_ref: str
    customer_name: str
    balance_q: int
    balance_display: str
    intents: int
    oldest_at: str  # ISO; "" quando não há


@dataclass(frozen=True)
class POSCustomerSearchResult:
    """A single match for the POS customer search (any unique key)."""

    ref: str
    name: str
    phone: str
    document: str
    email: str


@dataclass(frozen=True)
class POSShiftSummaryProjection:
    """As CONTAGENS de hoje no canal do PDV. Nenhuma soma em dinheiro.

    Caixa cego (§2.6, D4 do plano de excelência do PDV): quem opera o balcão
    conta a gaveta às cegas, e o faturamento do dia é o gabarito dessa
    contagem. Por isso o total do dia, o valor da última venda e a soma do
    "receber na entrega" NÃO viajam no payload, para ninguém: a tela só usava a
    contagem, e quem audita (``cashman.audit_shift``) lê o dinheiro na leitura
    X (``/session/report``) e no Admin. Contagem é operação; valor é apuração.
    """

    count: int
    pickup_count: int
    delivery_count: int
    last_ref: str
    cod_pending_count: int


@dataclass(frozen=True)
class POSTabProjection:
    """A visible POS tab card."""

    ref: str
    display_ref: str
    session_key: str
    state: str
    status_label: str
    status_class: str
    customer_name: str
    customer_phone: str
    item_count: int
    line_count: int
    total_display: str
    last_touched_display: str
    items_preview: str
    # "Disparado + não-pago" anti-fraud signal: an open comanda whose courses
    # already went to the kitchen is, by nature, still unpaid. Derived from
    # Session.data["fired_lines"] — no extra storage.
    fired: bool = False
    sales_mode: str = "counter"
    # Hora em que a comanda abriu ("aberta 21:48", v4 tablet): é o relógio da
    # mesa, diferente do último toque.
    opened_at_display: str = ""
    # Quem abriu a comanda (o primeiro nome), que não muda quando outra estação a
    # abre depois: o quadro diz de quem é a comanda vazia (PDV-19, #2443).
    opened_by_display: str = ""
    # A mesa do Salão vinculada a esta comanda (opcional), para o quadro e o Salão.
    seating_spot_ref: str = ""
    # A cozinha terminou tudo o que foi disparado (todo ticket vivo no Pronto):
    # o balcão chama o cliente. O quadro mostra "Tudo pronto", sobe a comanda e toca
    # (decisão do dono, 13/10/2026).
    kitchen_ready: bool = False


@dataclass(frozen=True)
class POSProjection:
    """Top-level read model for the POS terminal page."""

    products: tuple[POSProductProjection, ...]
    collections: tuple[POSCollectionProjection, ...]
    payment_methods: tuple[POSPaymentMethodProjection, ...]
    payment_constraints: dict
    fulfillment_options: tuple[POSFulfillmentOptionProjection, ...]
    payment_collections: tuple[POSPaymentCollectionProjection, ...]
    checkout: POSCheckoutContractProjection
    actions: tuple[Action, ...]
    has_open_cash_session: bool
    cash_runtime: POSCashRuntimeProjection
    terminal_ref: str
    terminal_label: str
    terminal_default_fulfillment_type: str
    terminal_health_status: str
    terminal_components: tuple[object, ...]
    favorite_collection_refs: tuple[str, ...]
    delivery_minimum_q: int
    delivery_minimum_display: str
    fiscal_status: str
    fiscal_label: str
    fiscal_message: str
    # A nota aberta na TELA (host do Django) é gated a staff; um link que
    # devolve 404 para o operador não é um link, é uma armadilha. A tela só
    # renderiza a porta quando ela abre para QUEM está logado. É consulta: a via
    # do cliente sai na bobina, e essa não depende deste gate.
    danfe_screen_allowed: bool = False
    # O operador fecha o dia (``backstage.perform_closing``, o Gerente)? O "Fim do
    # dia" da barra de baixo só aparece para ele: para a Caixa era um beco, "Sua
    # conta não tem permissão" (beta 05/11, op:PDV-13).
    can_close_day: bool = False
    # ENTREGA, estado inicial. A review responde pela data ESCOLHIDA, mas ela só
    # existe depois que há endereço — e a tela precisa abrir o formulário já
    # dizendo "hoje" e já mostrando as janelas de hoje. Sem isto o operador
    # encontrava um campo de data vazio e um horário "sem janela" que era só
    # ausência de resposta se passando por fato. Mesma fonte da review
    # (`business_calendar`), dois momentos.
    delivery_today: str = ""
    delivery_slots_today: tuple[dict, ...] = ()
    # A grade de ENCOMENDA (outro dia): os slots canônicos da casa, cada um
    # ``{ref, label, starts_at}``. A tela precisa da lista para resolver um
    # ``slot-09`` gravado num pedido cuja data virou hoje — a grade de hoje é
    # de meias horas e não o conhece.
    delivery_slots_canonical: tuple[dict, ...] = ()
    operators: tuple[dict, ...] = ()
    # Quem pode AUTORIZAR exceção (sangria, desconto acima do teto). Conjunto
    # diferente de `operators`: operar o PDV e assinar uma exceção são duas
    # permissões distintas, e confundir as duas colocaria o balconista na lista
    # de quem autoriza a própria sangria.
    managers: tuple[dict, ...] = ()
    auto_lock_seconds: int = 60
    # As mesas do Salão de hoje, para o vínculo OPCIONAL comanda × mesa: ao dar
    # nome à comanda, elas aparecem para escolher com um toque. Cada uma
    # ``{ref, label, short_label, area, kind}``; vazio = casa sem salão cadastrado.
    seating_spots: tuple[dict, ...] = ()
    # Geometria do rolo declarada pelo terminal (0 = não declarou, e aí o
    # default do CSS do PDV manda). A superfície escreve estes dois valores nas
    # custom properties que o `@page` do recibo lê — ver o print CSS em
    # surfaces/pos-nuxt/app/assets/css/tailwind.css.
    terminal_roll_width_mm: int = 0
    terminal_roll_margin_mm: int = 0
    # Como ESTE balcão abre a gaveta. Vai para a superfície porque quem alcança
    # o agente na loopback é o navegador do balcão, não o servidor.
    cash_drawer: dict = field(default_factory=dict)
    # Como ESTE balcão IMPRIME. Capacidade separada da gaveta, e é preciso que
    # seja: o Admin liga impressora e gaveta de forma independente, e enquanto
    # o PDV pendurava a impressão no flag da gaveta, um balcão com impressora e
    # gaveta de chave recusava recibo, DANFE, ficha e comprovante de caixa.
    device_agent: dict = field(default_factory=dict)
    # O pulso pelo RELAY: o tablet (que não alcança o agente do Balcão) pede, e o
    # agente do terminal abre a gaveta (services/drawer_pulse.relay_capability).
    drawer_relay: dict = field(default_factory=dict)
    # O build do agente que este servidor entrega (o carimbo do `/health`); vazio = não sei.
    agent_build: str = ""
    # Nome fantasia da loja (Shop singleton) — a tela do cliente (segundo
    # monitor do balcão) dá as boas-vindas em nome da LOJA, não do terminal.
    shop_name: str = ""
    # Venda por peso: a loja deixa digitar o PESO além do valor da etiqueta?
    # Desligado = só valor, e a tela nem mostra a opção. Ver
    # ``weighed_sale.weight_entry_enabled`` (``Shop.defaults.pos.weighed_weight_entry``).
    weighed_weight_entry: bool = False
    # Como ler a etiqueta da balança (EAN-13 de prefixo 2): tamanho do código e do
    # valor, e a tabela código da balança → SKU. Ver
    # ``weighed_sale.scale_label_format`` (``Shop.defaults.pos.scale_label``).
    scale_label: dict = field(default_factory=dict)
    # A loja deixa o balcão vender SEM CONEXÃO? (``Shop.pos_offline_sale_enabled``,
    # desligada por padrão até existir NFC-e em contingência.) Desligada, o PDV
    # sem rede não cobra nem guarda venda: avisa e espera a conexão voltar.
    offline_sale_enabled: bool = False
    # A janela de desconto por horário (Hora da Xepa), ou ``None`` sem regra
    # ligada para o PDV. Ver ``POSPriceWindowProjection``.
    price_window: POSPriceWindowProjection | None = None


# ── Constants ──────────────────────────────────────────────────────────

# ── O QUE O BALCÃO OFERECE ─────────────────────────────────────────────
#
# O PDV herdou o `card` indistinto da loja online, onde ele faz sentido: lá o
# gateway sabe se foi crédito ou débito e a diferença não muda nada para quem
# compra. No BALCÃO ela importa — prazo de recebimento e taxa da adquirente são
# outros, e é isso que o fechamento do dia precisa separar. O operador, aliás,
# já tem a informação na mão: ele viu o cliente escolher na maquininha.
#
# `card` SAI da oferta e continua aceito pelo intent: é o vocabulário do
# histórico (e o da loja online), então a venda antiga segue legível e o B.I.
# mostra as duas leituras lado a lado, sem backfill.
#
# `link` é a forma do PEDIDO REMOTO anotado no balcão — encomenda por telefone,
# WhatsApp, o cliente que vai pagar do celular. Ela não é do gesto de balcão:
# não há maquininha, há uma URL, e o dinheiro chega quando o cliente paga.
_POS_PAYMENT_METHOD_REFS = ("cash", "pix", "credit", "debit", "link", "mixed")
_POS_TENDER_METHOD_REFS = ("cash", "pix", "credit", "debit", "link", "external")


def _link_payment_available() -> bool:
    """O balcão pode oferecer LINK DE PAGAMENTO agora?

    Link é a única forma do PDV que depende de uma rede que não é nossa. Sem
    adapter, ou com o gateway pela metade (chave, webhook, domínio de retorno),
    o botão existiria para falhar no Validar — com o cliente do outro lado do
    telefone esperando a URL. Oferecer o que não se pode cumprir é pior do que
    não oferecer.

    Quem responde é ``payment_link_readiness``, que resolve a prontidão PELO
    ADAPTER configurado em ``SHOPMAN_LINK_ADAPTER``. Enquanto esta função
    perguntava ao ``stripe_card_readiness`` cravado, trocar o provedor do link
    não trocava a pergunta — e a tecla L sumia do balcão sempre que o Stripe do
    cartão estivesse fora, mesmo com o provedor do link inteiro de pé.

    ⚠️ O ``domain`` entra na conta (via a prontidão) porque é ele que monta o
    ``success_url``: sem domínio certo, o cliente PAGA e volta para lugar nenhum.
    """
    return payment_link_readiness(mode="runtime").ready


_PAYMENT_COLLECTIONS = (
    POSPaymentCollectionProjection(
        ref="terminal",
        label="Receber no caixa",
        description="Pagamento confirmado no atendimento de balcão.",
        fulfillment_types=("pickup", "delivery"),
        payment_method_refs=_POS_PAYMENT_METHOD_REFS,
    ),
    POSPaymentCollectionProjection(
        ref="on_delivery",
        label="Receber ao entregar o pedido",
        description="Dinheiro ou cartão na maquininha; pagamento pendente até o recebimento ser registrado.",
        fulfillment_types=("pickup", "delivery"),
        payment_method_refs=("cash", "credit", "debit", "mixed"),
    ),
)


# ── Builders ───────────────────────────────────────────────────────────


def build_pos(*, terminal=None, operator=None, terminal_ref: str = "") -> POSProjection:
    """Build the POS terminal projection.

    ``terminal_ref`` vem da ESTAÇÃO da requisição (o cookie de confiança do
    dispositivo já carrega o ref da gaveta). Passá-lo é o que permite a loja de
    duas gavetas funcionar: cada balcão resolve o seu, em vez de os dois
    disputarem o primeiro em ordem alfabética.
    """
    from shopman.shop.modifiers import time_window_offer

    offer = time_window_offer(POS_CHANNEL_REF)
    products = _load_products(offer=offer)

    collections = tuple(
        POSCollectionProjection(ref=c["ref"], name=c["name"])
        for c in Collection.objects.filter(is_active=True, parent__isnull=True)
        .order_by("sort_order", "name")
        .values("ref", "name")
    )

    # A GAVETA primeiro, e o turno vem dela. Antes era o contrário — o turno se
    # resolvia pelo operador e o terminal se deduzia dele —, e era isso que fazia
    # a segunda pessoa do balcão não achar turno nenhum e cair na antessala.
    if terminal is None:
        # ⚠️ O MESMO resolver que as mutações usam. Eram dois — a projection por
        # `Terminal.default()`, as mutações pelo primeiro ativo em ordem alfabética —,
        # e um segundo terminal cadastrado no Admin paralisava o PDV: a tela mostrava
        # caixa aberto e nada mais podia ser lançado nem fechado.
        from shopman.backstage.services.pos import resolve_terminal

        # `strict=False`: aqui o ref vem do cookie de estação, que é contexto
        # ambiente. Estação provisionada com terminal que depois sumiu não pode
        # derrubar a leitura do PDV — ela cai na regra de sempre (uma gaveta ativa
        # resolve; duas sem estação válida pedem a escolha).
        terminal = resolve_terminal(terminal_ref, strict=False)
    cash_shift = _active_cash_shift_for_terminal(terminal)
    from shopman.backstage.projections.pos_agent import agent_source_build
    from shopman.backstage.services.drawer_pulse import relay_capability
    from shopman.backstage.services.pos_hardware import CashDrawerConfig, DeviceAgentConfig
    from shopman.backstage.services.pos_terminal import runtime_profile

    runtime = runtime_profile(terminal)
    policy = resolve_channel_policy(POS_CHANNEL_REF)
    delivery_minimum_q = _delivery_minimum_q()
    fiscal_status, fiscal_label, fiscal_message = _fiscal_runtime()

    return POSProjection(
        products=tuple(products),
        collections=collections,
        payment_methods=_payment_methods(),
        payment_constraints=_payment_constraints(),
        fulfillment_options=_fulfillment_options(policy.fulfillment_types),
        payment_collections=_PAYMENT_COLLECTIONS,
        checkout=_checkout_contract(
            fulfillment_types=policy.fulfillment_types,
            delivery_minimum_q=delivery_minimum_q,
            fiscal_status=fiscal_status,
            fiscal_label=fiscal_label,
            fiscal_message=fiscal_message,
        ),
        actions=_pos_actions(),
        has_open_cash_session=bool(cash_shift) if operator is not None else True,
        cash_runtime=_cash_runtime_projection(
            cash_shift,
            runtime,
            operator,
            terminal=terminal,
        ),
        terminal_ref=runtime.terminal_ref,
        terminal_label=runtime.terminal_label,
        terminal_default_fulfillment_type=runtime.default_fulfillment_type,
        terminal_health_status=runtime.status,
        terminal_components=runtime.components,
        favorite_collection_refs=runtime.favorite_collection_refs,
        delivery_minimum_q=delivery_minimum_q,
        delivery_minimum_display=f"R$ {format_money(delivery_minimum_q)}" if delivery_minimum_q else "",
        fiscal_status=fiscal_status,
        fiscal_label=fiscal_label,
        fiscal_message=fiscal_message,
        danfe_screen_allowed=bool(getattr(operator, "is_staff", False)),
        can_close_day=bool(operator is not None and operator.has_perm("backstage.perform_closing")),
        weighed_weight_entry=weighed_sale.weight_entry_enabled(),
        scale_label=weighed_sale.scale_label_format(),
        offline_sale_enabled=pos_offline_sale.enabled(),
        price_window=_price_window_projection(offer),
        delivery_today=_delivery_today().isoformat(),
        delivery_slots_today=tuple(_delivery_slots_today()),
        delivery_slots_canonical=tuple(_delivery_slots_canonical()),
        operators=_eligible_operator_cards(),
        managers=_manager_cards(operator),
        auto_lock_seconds=int((getattr(terminal, "metadata", None) or {}).get("auto_lock_seconds", 60)),
        terminal_roll_width_mm=runtime.printer.roll_width_mm,
        terminal_roll_margin_mm=runtime.printer.margin_mm,
        cash_drawer=CashDrawerConfig.from_terminal(terminal).surface_payload(),
        device_agent=DeviceAgentConfig.from_terminal(terminal).surface_payload(),
        drawer_relay=relay_capability(terminal),
        agent_build=agent_source_build(),
        shop_name=_shop_name(),
        seating_spots=_seating_spots(),
    )


def _seating_spots() -> tuple[dict, ...]:
    try:
        from shopman.backstage.services import seating as seating_service

        return tuple(
            {"ref": spot.ref, "label": spot.label, "short_label": spot.short_label, "area": spot.area, "kind": spot.kind}
            for spot in seating_service.active_spots()
        )
    except Exception:
        # Sem os lugares, o PDV não oferece mesa nem balcão para a comanda.
        logger.warning("pos_seating_spots_lookup_failed", exc_info=True)
        return ()


def _kitchen_status_by_line(session_key: str) -> dict[str, str]:
    """Em que pé a COZINHA está, por LINHA desta comanda.

    O balcão marcava a linha disparada com um selo fixo, "Na cozinha", e ele
    ficava lá até a venda fechar: o ticket virava "Pronto" ou era cancelado e o
    operador só descobria clicando em "Atualizar" — ou não descobria.

    A chave é o `line_id`: cada ITEM do ticket carrega o da linha que o originou
    (o mesmo que o ledger de disparo usa para deduplicar). Isso já era verdade
    quando o estado era resolvido por SKU — e resolver por SKU passou a mentir no
    dia em que duas linhas do mesmo produto puderam existir lado a lado: o
    segundo chá, ainda por enviar, herdava o "Pronto" do primeiro.

    Quando a MESMA linha aparece em mais de um ticket (estações diferentes, um
    combo que se abre), vence o MENOS avançado — a linha só está pronta quando
    toda a cozinha terminou com ela. Cancelado é exceção e vence tudo: é o único
    estado que pede ação de quem está no caixa.
    """
    if not session_key:
        return {}
    from shopman.backstage.models import KDSTicket

    rank = {"cancelled": 0, "pending": 1, "in_progress": 2, "done": 3}
    out: dict[str, str] = {}
    tickets = KDSTicket.objects.filter(session_key=session_key).only("status", "items")
    for ticket in tickets:
        status = ticket.status
        if status not in rank:
            continue
        for entry in ticket.items or []:
            line_id = str((entry or {}).get("line_id") or "")
            if not line_id:
                continue
            # O comprovante de uma DIFERENÇA que o balcão cancelou (a conta diminuiu,
            # decisão do dono 10/10/2026) não é a linha cancelada: ela segue viva no
            # outro ticket, e quem está no caixa já sabe (foi ele que pediu).
            if status == "cancelled" and (entry or {}).get("partial_cancel"):
                continue
            current = out.get(line_id)
            if current is None or rank[status] < rank[current]:
                out[line_id] = status
    return out


def _kitchen_tickets_by_line(session_key: str) -> dict[str, list[dict]]:
    """Os tickets da cozinha de cada LINHA desta comanda, como o card do PDV os mostra.

    Tocar numa linha que foi para a cozinha abre o card do ticket: estação,
    itens, hora do disparo, estado — e, quando a estação não tem tela (recebe
    a Via Cozinha impressa), o "Pronto" do balcão (decisão do dono,
    26/09/2026). O ticket cancelado fica de fora: o selo da linha já diz
    "Cancelado na cozinha", e não há o que concluir nele.
    """
    if not session_key:
        return {}
    from shopman.backstage.models import KDSTicket
    from shopman.backstage.services import kitchen_ticket_print

    tickets = list(
        KDSTicket.objects.filter(session_key=session_key)
        .exclude(status="cancelled")
        .select_related("kds_instance")
        .order_by("created_at", "pk")
    )
    if not tickets:
        return {}
    papers = kitchen_ticket_print.paper_states(
        [ticket.pk for ticket in tickets if ticket.kds_instance.print_terminal_id and ticket.status != "done"]
    )
    labels = {"pending": "Na fila", "in_progress": "Em preparo", "done": "Pronto"}
    out: dict[str, list[dict]] = {}
    for ticket in tickets:
        prints = bool(ticket.kds_instance.print_terminal_id)
        is_open = ticket.status in ("pending", "in_progress")
        paper = papers.get(ticket.pk)
        payload = {
            "pk": ticket.pk,
            "station_name": str(ticket.kds_instance.name),
            "prints": prints,
            "status": ticket.status,
            "status_label": labels.get(ticket.status, ticket.status),
            "fired_at_display": format_clock(ticket.created_at),
            "paper_label": paper.label if paper else "",
            "paper_failed": bool(paper and paper.failed),
            "paper_uncertain": bool(paper and paper.uncertain),
            "items": [
                {
                    "name": str((entry or {}).get("name") or (entry or {}).get("sku") or ""),
                    "qty": weighed_sale.qty_number((entry or {}).get("qty", 1)),
                    "notes": str((entry or {}).get("notes") or ""),
                }
                for entry in ticket.items or []
            ],
            "can_mark_ready": prints and is_open,
            "can_reprint": prints and is_open,
        }
        for entry in ticket.items or []:
            line_id = str((entry or {}).get("line_id") or "")
            if line_id:
                out.setdefault(line_id, []).append(payload)
    return out


def _delivery_today():
    """Hoje pelo relógio da LOJA. Um tablet com fuso errado agenda para ontem."""
    from django.utils import timezone

    return timezone.localdate()


def _delivery_slots_today() -> list[dict]:
    from shopman.shop.services import business_calendar

    return business_calendar.delivery_slots_for(_delivery_today())


def _delivery_slots_canonical() -> list[dict]:
    """Os slots canônicos da casa, no formato que a tela consome: ``{ref, label, starts_at}``."""
    from shopman.shop.services.fulfillment_window import canonical_slots

    return [
        {
            "ref": str(slot.get("ref") or ""),
            "label": str(slot.get("label") or "").strip() or str(slot.get("ref") or ""),
            "starts_at": str(slot.get("starts_at") or ""),
        }
        for slot in canonical_slots()
    ]


def _eligible_operator_cards() -> tuple[dict, ...]:
    """Operators (staff with operate_pos + a PIN) for the lock-screen picker."""
    from shopman.backstage.services.operator import eligible_operators, operator_card

    return tuple(operator_card(u) for u in eligible_operators())


def _manager_cards(operator=None) -> tuple[dict, ...]:
    """Gerentes que podem autorizar exceção, para o diálogo de PIN oferecer a lista.

    ⚠️ O gerente que está operando ENTRA na lista, em primeiro (decisão do dono,
    28/10/2026). Ele assina a própria exceção digitando o PIN de novo: é uma
    fricção curta, e é a que segura quem estiver usando a sessão dele. Antes ele
    era tirado da lista, e com uma gerente só no turno a lista chegava vazia e
    nenhuma exceção saía.

    Existe porque a tela pedia o nome do gerente DIGITADO, e nome digitado erra: o
    servidor resolve o usuário por ``username`` e valida o PIN contra a credencial
    daquela pessoa — a assinatura que fica em ``Entry.approved_by`` do livro. Com a
    lista, o ``username`` sai daqui já certo em vez de sair de um chute do balcão.

    Sai só nome e ``username``. Nada de id, e-mail ou qualquer coisa da credencial:
    esta lista é lida por qualquer terminal com sessão de balcão, e o que ela
    publica vira superfície de ataque.
    """
    from shopman.backstage.services.operator import ADJUST_SHIFT, eligible_operators

    operator_pk = getattr(operator, "pk", None)
    users = sorted(eligible_operators(perm=ADJUST_SHIFT), key=lambda user: user.pk != operator_pk)
    return tuple(
        {
            "username": user.get_username(),
            "name": user.get_full_name().strip() or user.get_username(),
        }
        for user in users
    )


def build_pos_shift_summary(*, channel_ref: str = POS_CHANNEL_REF) -> POSShiftSummaryProjection:
    """Build today's shift summary for the POS.

    UMA leitura das vendas do dia, só com as colunas que o resumo usa. Eram
    quatro (contagem, soma, a lista inteira com o ``snapshot`` de cada pedido e a
    última venda) sobre ``created_at__date``, que converte cada linha para o fuso
    antes de comparar e por isso não usa o índice de ``created_at``: a tabela
    inteira era varrida a cada leitura da projeção do PDV, e a projeção é relida a
    cada aviso de comanda.
    """
    from datetime import time, timedelta

    from django.utils import timezone
    from shopman.orderman.models import Order

    today = timezone.localdate()
    start = timezone.make_aware(datetime.combine(today, time.min))
    end = timezone.make_aware(datetime.combine(today + timedelta(days=1), time.min))
    rows = list(
        Order.objects.filter(channel_ref=channel_ref, created_at__gte=start, created_at__lt=end)
        .exclude(status="cancelled")
        .order_by("created_at", "pk")
        .values_list("ref", "data")
    )

    pickup_count = 0
    delivery_count = 0
    cod_pending_count = 0
    for _ref, data in rows:
        data = data or {}
        if data.get("fulfillment_type") == "delivery":
            delivery_count += 1
        else:
            pickup_count += 1
        payment = data.get("payment") or {}
        if payment.get("collection") == "on_delivery" and not payment.get("cod_settled_at"):
            cod_pending_count += 1

    return POSShiftSummaryProjection(
        count=len(rows),
        pickup_count=pickup_count,
        delivery_count=delivery_count,
        last_ref=rows[-1][0] if rows else "",
        cod_pending_count=cod_pending_count,
    )


def build_pos_availability() -> list[dict]:
    """Só os selos da grade: esgotado, saldo e o quando do lote, por produto do PDV.

    É a releitura do aviso de estoque (SSE ``stock-update`` no canal do PDV): outro
    balcão vendeu a última unidade, a Produção lançou o lote, e o tile troca o
    selo sem ninguém tocar. A leitura inteira (preço, coleção, escolhas, turno,
    comandas) não muda com o estoque, e custa segundos de CPU a cada aviso.

    Mesma régua do ``_load_products``: os mesmos itens publicados e vendáveis do
    canal, o mesmo ``_sold_out_skus`` e o mesmo "Sem caixa" do kit. O SKU sem
    preço sai da grade inteira e é ignorado por quem recebe.
    """
    try:
        from shopman.offerman.models import ListingItem

        skus = sorted(
            set(
                ListingItem.objects.filter(
                    listing__ref=POS_CHANNEL_REF,
                    is_published=True,
                    is_sellable=True,
                    product__is_published=True,
                    product__is_sellable=True,
                ).values_list("product__sku", flat=True)
            )
        )
    except Exception:
        logger.exception("pos_availability_listing_failed")
        return []
    sold_out, units_left, batches = _grid_stock(skus)
    without_box = _kits_without_box(skus)
    weighed = _weighed_skus(skus)
    shown = {
        sku: None if sku in without_box or sku in weighed else units_left.get(sku)
        for sku in skus
    }
    low = _running_low(shown)
    return [
        {
            "sku": sku,
            "sold_out": sku in sold_out or sku in without_box,
            "sold_out_reason": "Sem caixa" if sku in without_box else "",
            "units_left": shown[sku],
            "running_low": sku in low,
            **_batch_fields(batches.get(sku), weighed=sku in weighed),
        }
        for sku in skus
    ]


def build_pos_tabs(
    *,
    channel_ref: str = POS_CHANNEL_REF,
    query: str = "",
    limit: int = 80,
) -> tuple[POSTabProjection, ...]:
    """Build POS tab cards with empty/in-use state."""
    from shopman.backstage.models import POSTab

    query_norm = _norm(query)
    sessions = {
        str((session.data or {}).get("tab_ref") or session.handle_ref or "").strip(): session
        for session in Session.objects.filter(
            channel_ref=channel_ref,
            state="open",
        ).filter(handle_type="pos_tab").prefetch_related("session_items")
    }
    sessions.update({
        str((session.data or {}).get("tab_ref") or "").strip(): session
        for session in Session.objects.filter(
            channel_ref=channel_ref,
            state="open",
            data__has_key="tab_ref",
        ).prefetch_related("session_items")
    })
    sessions = {ref: session for ref, session in sessions.items() if ref}

    tab_displays = {
        row["ref"]: row["label"] or _display_ref(row["ref"])
        for row in POSTab.objects.filter(is_active=True)
        .order_by("ref")
        .values("ref", "label")
    }
    refs = list(tab_displays)
    for ref in sessions:
        if ref not in refs:
            refs.append(ref)

    from shopman.shop.services.kds import kitchen_done_session_keys

    # A comanda pronta pela mesma conta do pedido que vira READY (``kds``).
    ready_keys = kitchen_done_session_keys(
        [session.session_key for session in sessions.values() if (session.data or {}).get("fired_lines")]
    )
    opener_names = _operator_first_names(
        {str((session.data or {}).get("pos_opened_by") or "") for session in sessions.values()} - {""}
    )
    tabs = []
    for ref in refs:
        session = sessions.get(ref)
        session_display = str(((session.data or {}) if session is not None else {}).get("tab_display") or "").strip()
        tab = _tab_projection(
            ref=ref,
            session=session,
            display_ref=session_display or tab_displays.get(ref, ""),
            kitchen_ready=session is not None and session.session_key in ready_keys,
            opener_names=opener_names,
        )
        if query_norm and query_norm not in _tab_haystack(tab, sessions.get(ref)):
            continue
        tabs.append(tab)

    tabs.sort(key=lambda tab: (tab.state != "in_use", tab.ref))
    return tuple(tabs[:limit])


def _dietary_restrictions(customer) -> str:
    """metadata.preferences vem de cadastro/importação como string ou dict — a
    tela recebe SEMPRE string (dict legado vira "chave: valor" legível)."""
    raw = (getattr(customer, "metadata", None) or {}).get("preferences")
    if isinstance(raw, dict):
        return "; ".join(f"{k}: {v}" for k, v in raw.items() if v)
    return str(raw or "").strip()


def _birthday_projection(customer) -> dict:
    birthday = getattr(customer, "birthday", None)
    if not birthday:
        return {
            "birthday_display": "", "is_birthday_today": False,
            "is_birthday_month": False, "birthday_promo_label": "",
        }
    today = timezone.localdate()
    is_today = (birthday.day, birthday.month) == (today.day, today.month)
    promo_label = ""
    # O desconto de aniversário vale UMA vez no dia (uma vez por ano; dono,
    # 07/11/2026): já celebrado em outro pedido, o aviso fica só no parabéns.
    from shopman.shop.services.promotions import birthday_benefit_available

    if is_today and birthday_benefit_available(customer, today):
        # Só promete o que o reprice vai APLICAR, perguntado a quem decide (A3-2):
        # as promoções que o motor lê (``get_active_promotions``: ativas, no canal
        # do PDV, sem cupom) e, delas, a que o ANIVERSÁRIO destrava pela política
        # (``promotion_matches``: vale para o aniversariante e não vale para quem
        # não faz anos). Filtrar à parte prometia a promoção da loja online e a de
        # cupom, que o balcão não dá. Sem promoção, o aviso é só o parabéns.
        try:
            from shopman.shop.policies.promotion import PromotionContext, Shopper, promotion_matches
            from shopman.shop.services.promotions import get_active_promotions

            aniversariante = PromotionContext(shopper=Shopper(is_birthday=True))
            qualquer_um = PromotionContext()
            birthday_promotions = sorted(
                (
                    promotion
                    for promotion in get_active_promotions(timezone.now(), channel_ref=POS_CHANNEL_REF)
                    if promotion_matches(promotion, aniversariante) and not promotion_matches(promotion, qualquer_um)
                ),
                key=lambda promotion: promotion.name,
            )
            promo_label = birthday_promotions[0].name if birthday_promotions else ""
        # ⚠️ O marcador fica NA LINHA do `except`, e o log logo abaixo dele: o
        # gate da meia-correção procura o marcador na linha/no corpo, e o
        # `test_exception_hygiene` do backstage exige o `logger.` dentro de
        # quatro linhas. Comentário longo no meio do corpo empurra o log para
        # fora da janela e reprova.
        except Exception:  # silêncio-deliberado: sem rótulo, o aviso não promete desconto nenhum
            logger.debug("pos_lookup_birthday_promo_failed", exc_info=True)
    return {
        "birthday_display": birthday.strftime("%d/%m"),
        "is_birthday_today": is_today,
        "is_birthday_month": birthday.month == today.month,
        "birthday_promo_label": promo_label,
    }


def build_pos_customer_lookup(phone: str) -> POSCustomerLookupProjection | None:
    """Resolve POS customer lookup as a headless projection (keyed by phone)."""
    from shopman.shop.services import pos as pos_service

    customer = pos_service.resolve_customer(phone)
    if customer is None:
        return None
    return _customer_lookup_projection(customer, fallback_phone=phone)


def build_pos_customer_lookup_by_ref(ref: str) -> POSCustomerLookupProjection | None:
    """Same lookup projection, keyed by the customer ``ref``.

    Existe porque cliente sem telefone existe (cadastro só com CPF no balcão) e o
    lookup por telefone devolvia ``None`` para ele — o front descartava um cliente
    que o servidor tinha acabado de criar.
    """
    ref = (ref or "").strip()
    if not ref:
        return None
    from shopman.guestman.services import customer as customer_service

    customer = customer_service.get(ref)
    if customer is None:
        return None
    return _customer_lookup_projection(customer)


def _customer_lookup_projection(customer, fallback_phone: str = "") -> POSCustomerLookupProjection:
    """Shape the full POS lookup projection for an already-resolved customer."""
    from shopman.shop.projections import customer_context

    name = getattr(customer, "name", "") or f"{getattr(customer, 'first_name', '')} {getattr(customer, 'last_name', '')}".strip()
    tier_ref = customer.primary_price_tier.ref if getattr(customer, "primary_price_tier_id", None) else ""
    summary = customer_history_summary(customer.ref)
    addresses = customer_context.saved_addresses(customer.ref)
    from shopman.shop.services import house_account

    eligible = house_account.is_eligible(customer.ref)
    default_address = next((addr for addr in addresses if addr.is_default), addresses[0] if addresses else None)
    saved_addresses = tuple(_saved_address_projection(addr) for addr in addresses)

    return POSCustomerLookupProjection(
        ref=getattr(customer, "ref", ""),
        name=name,
        phone=getattr(customer, "phone", "") or fallback_phone,
        email=getattr(customer, "email", "") or "",
        tax_id=getattr(customer, "document", "") or "",
        fiscal_prefs=dict((getattr(customer, "metadata", None) or {}).get("fiscal_prefs") or {}),
        notes=getattr(customer, "notes", "") or "",
        dietary_restrictions=_dietary_restrictions(customer),
        **_birthday_projection(customer),
        price_tier=tier_ref,
        is_staff=tier_ref == "staff",
        default_address=_saved_address_projection(default_address) if default_address else None,
        saved_addresses=saved_addresses,
        memory=POSCustomerMemoryProjection(
            total_orders=int(summary.get("total_orders") or 0),
            average_order_display=format_money(int(summary.get("average_order_q") or 0)) if summary.get("average_order_q") else "",
            favorite_product=str(summary.get("favorite_product") or ""),
            favorite_item=dict(summary.get("favorite_item") or {}),
            last_order_items=tuple(dict(item) for item in (summary.get("last_order_items") or ())),
        ),
        house_account=eligible,
        account_balance_q=house_account.balance_q(customer.ref) if eligible else 0,
        group_discount_label=_group_discount_label(customer),
    )


def _group_discount_label(customer) -> str:
    """O MELHOR desconto entre os grupos do cliente no PDV, ou "" (ver ``group_discount_label``)."""
    refs = [tier.ref for tier in customer.price_tiers.all()]
    if not refs:
        return ""
    from shopman.shop.services import promotions as promotion_service

    try:
        promo = promotion_service.customer_group_promotion(refs, channel_ref=POS_CHANNEL_REF)
    except Exception:  # silêncio-deliberado: sem rótulo, a tela não promete desconto; o motor aplica igual
        logger.debug("pos_lookup_group_discount_failed refs=%s", refs, exc_info=True)
        return ""
    return promotion_service.group_discount_label(promo)


#: Busca por NÚMERO (telefone, CPF) só a partir de 4 dígitos: com 2 ("11"), a
#: lista varria a base de 8 em 8 (beta adversarial do PDV, 07/11/2026; dono: "sim").
CUSTOMER_SEARCH_MIN_DIGITS = 4


def mask_phone(phone: str) -> str:
    """"+5543991111111" → "(43) •••••-1111": o DDD e os 4 últimos bastam para o
    operador distinguir duas Marias sem a lista expor o número inteiro."""
    digits = re.sub(r"\D", "", phone or "")
    if not digits:
        return ""
    if digits.startswith("55") and len(digits) in (12, 13):
        return f"({digits[2:4]}) •••••-{digits[-4:]}"
    return f"••••{digits[-4:]}"


def mask_document(document: str) -> str:
    """CPF "•••.•••.•••-44", CNPJ "••.•••.•••/••••-90": só os dígitos verificadores."""
    digits = re.sub(r"\D", "", document or "")
    if not digits:
        return ""
    if len(digits) == 14:
        return f"••.•••.•••/••••-{digits[-2:]}"
    return f"•••.•••.•••-{digits[-2:]}"


def mask_email(email: str) -> str:
    """"maria.santos@gmail.com" → "m•••@gmail.com"."""
    email = (email or "").strip()
    local, at, domain = email.partition("@")
    if not at or not local:
        return ""
    return f"{local[0]}•••@{domain}"


def build_pos_customer_search(query: str, limit: int = 8) -> tuple[POSCustomerSearchResult, ...]:
    """Search customers by any unique key (name/phone/CPF/email) for the POS
    customer modal. Light projection (identity only) — the full lookup loads
    memory/addresses once a result is chosen.

    A lista é para RECONHECER, não para ler o cadastro: telefone, CPF e e-mail
    saem mascarados, e o dado completo vem no lookup por ``ref`` do escolhido.
    Antes, "11" devolvia telefone, CPF e e-mail inteiros de 8 clientes por vez
    (beta 07/11). Busca só por número pede ``CUSTOMER_SEARCH_MIN_DIGITS``."""
    query = (query or "").strip()
    if len(query) < 2:
        return ()
    if not re.search(r"[^\W\d_]", query) and len(re.sub(r"\D", "", query)) < CUSTOMER_SEARCH_MIN_DIGITS:
        return ()
    from shopman.guestman.services import customer as customer_service

    customers = list(customer_service.search(query, limit=limit))
    # Telefone e CPF são armazenados só com dígitos; a query FORMATADA
    # ("(43) 99999-0000", "111.222.333-44") não encontra nada por icontains.
    # Com ≥4 dígitos na query, busca também pela forma só-dígitos e mescla os
    # resultados sem duplicar.
    digits = re.sub(r"\D", "", query)
    if len(digits) >= 4 and digits != query:
        seen = {customer.pk for customer in customers}
        for extra in customer_service.search(digits, limit=limit):
            if extra.pk not in seen:
                seen.add(extra.pk)
                customers.append(extra)
        customers = customers[:limit]

    results: list[POSCustomerSearchResult] = []
    for customer in customers:
        name = getattr(customer, "name", "") or f"{getattr(customer, 'first_name', '')} {getattr(customer, 'last_name', '')}".strip()
        results.append(POSCustomerSearchResult(
            ref=getattr(customer, "ref", ""),
            name=name,
            phone=mask_phone(getattr(customer, "phone", "") or ""),
            document=mask_document(getattr(customer, "document", "") or ""),
            email=mask_email(getattr(customer, "email", "") or ""),
        ))
    return tuple(results)


# ── Internals ──────────────────────────────────────────────────────────


def _price_window_projection(offer) -> POSPriceWindowProjection | None:
    if offer is None:
        return None
    return POSPriceWindowProjection(
        active=offer.active,
        label=offer.label,
        discount_percent=offer.discount_percent,
        starts_at=offer.start.strftime("%H:%M"),  # hora-ok: contrato HH:MM, lido por código
        ends_at=offer.end.strftime("%H:%M"),  # hora-ok: contrato HH:MM, lido por código
        next_change_at=offer.next_change_at().isoformat(),
    )


def _load_products(*, offer=None) -> list[POSProductProjection]:
    """Load products with prices for the POS grid.

    ``offer`` é a janela de desconto por horário (``modifiers.time_window_offer``):
    aberta, o tile mostra o preço que o motor cobra agora, com a etiqueta riscada.
    """
    entries: list[tuple[Product, int]] = []

    # A coleção primária (ref + metadata cor/ícone do tile) vem prefetchada
    # para a grade inteira — sem isso, `_product_projection` custa uma query
    # de CollectionItem por produto.
    from django.db.models import Prefetch
    from shopman.offerman.models import CollectionItem

    primary_items = CollectionItem.objects.filter(is_primary=True).select_related("collection")

    try:
        from shopman.offerman.models import ListingItem
        from shopman.offerman.service import CatalogService

        items = list(
            ListingItem.objects.filter(
                listing__ref=POS_CHANNEL_REF,
                is_published=True,
                is_sellable=True,
                # Visibilidade e vendabilidade são o AND do produto com o vínculo
                # (system-spec, Offerman). "Ocultar no catálogo" tira o item de
                # TODOS os canais, PDV incluído (decisão do dono, beta 05/11,
                # GES-10): para vender só no balcão, pausam-se os canais remotos.
                product__is_published=True,
                product__is_sellable=True,
            )
            .select_related("listing", "product")
            .prefetch_related(
                Prefetch(
                    "product__collection_items",
                    queryset=primary_items,
                    to_attr="primary_collection_items",
                )
            )
            .order_by("product__name")
        )
        if items and not items[0].listing.is_valid():
            return []
        products_by_sku = {item.product.sku: item.product for item in items}

        products = sorted(products_by_sku.values(), key=lambda product: product.name)
        prices = CatalogService.unit_prices(
            [(product.sku, Decimal("1")) for product in products],
            listings=(POS_CHANNEL_REF,),
            published_only=True,
        )
        entries.extend(
            (product, price_q) for product, price_q in zip(products, prices, strict=True) if price_q is not None
        )
    except Exception:
        logger.exception("pos_load_products_listing_failed")
        return []

    skus = [p.sku for p, _ in entries]
    sold_out, units_left, batches = _grid_stock(skus)
    without_box = _kits_without_box(skus)
    # Vendido por peso: ``_product_projection`` já tira o número e o selo.
    low = _running_low({sku: left for sku, left in units_left.items() if sku not in without_box})
    routes = _kitchen_routes(skus)
    promotion_prices = _promotion_prices(entries)
    return [
        _product_projection(
            p, price_q,
            sold_out=p.sku in sold_out or p.sku in without_box,
            sold_out_reason="Sem caixa" if p.sku in without_box else "",
            units_left=None if p.sku in without_box else units_left.get(p.sku),
            running_low=p.sku in low,
            batch=batches.get(p.sku),
            kitchen_station=(routes.get(p.sku) or {}).get("station", ""),
            kitchen_auto_fire=bool((routes.get(p.sku) or {}).get("auto_fire")),
            kitchen_prep=bool((routes.get(p.sku) or {}).get("prep")),
            offer=offer,
            promotion=promotion_prices.get(p.sku),
        )
        for p, price_q in entries
    ]


def _promotion_prices(entries: list[tuple[Product, int]]) -> dict[str, tuple[int, str]]:
    """``{sku: (preço com a promoção, nome da promoção)}`` para o balcão sem cliente.

    A mesma régua do cartão da loja: ``catalog_context.contextual_price`` com as
    promoções automáticas do canal lidas uma vez. Só entra o que a linha de uma
    venda de balcão sem cliente ganharia: percentual, sem pedido mínimo, e sem
    restrição de recebimento que exclua a retirada. Promoção de grupo, de
    aniversário ou com mínimo aparece quando a venda a conquista, no total.
    Falha fechada: sem leitura, preço cheio.
    """
    from shopman.shop.projections import catalog_context

    try:
        promotions = catalog_context.active_promotions(POS_CHANNEL_REF)
        if not promotions:
            return {}
        collections = catalog_context.collection_refs_by_sku([p.sku for p, _ in entries])
        found: dict[str, tuple[int, str]] = {}
        for product, price_q in entries:
            if price_q <= 0:
                continue
            quote = catalog_context.contextual_price(
                product.sku,
                listing_ref=POS_CHANNEL_REF,
                context={
                    "channel_ref": POS_CHANNEL_REF,
                    "sku_collections": collections.get(product.sku, []),
                    "active_promotions": promotions,
                },
                list_unit_price_q=price_q,
            )
            if 0 < quote.final_unit_price_q < price_q:
                label = quote.adjustments[0].label if quote.adjustments else ""
                found[product.sku] = (quote.final_unit_price_q, label)
        return found
    except Exception:
        logger.warning("pos_promotion_prices_failed", exc_info=True)
        return {}


def _kitchen_routes(skus: list[str]) -> dict[str, dict]:
    """``{sku: {station, auto_fire}}`` pelo roteamento real da cozinha; silencioso se falhar."""
    try:
        from shopman.shop.services.kds import kitchen_routes_for_skus

        return kitchen_routes_for_skus(skus)
    except Exception:
        # Sem as rotas, o item não vai à estação certa da cozinha nem sai sozinho.
        logger.warning("pos_kitchen_stations_lookup_failed", exc_info=True)
        return {}


def _payment_methods() -> tuple[POSPaymentMethodProjection, ...]:
    """As formas que o balcão OFERECE agora — não as que o contrato aceita.

    `link` some quando o gateway não está de pé (ver `_link_payment_available`):
    o intent continua aceitando o ref, para a venda antiga seguir legível, mas o
    operador não vê um botão que vai falhar. E, de pé, ele vale só no modo
    Encomendas (`sales_modes`): no Balcão o cliente está na frente e leva agora.
    """
    from shopman.shop.services.pos_sales_mode import payment_method_sales_modes

    return tuple(
        POSPaymentMethodProjection(
            ref=ref,
            label=payment_method_label(ref),
            sales_modes=payment_method_sales_modes(ref),
        )
        for ref in _POS_PAYMENT_METHOD_REFS
        if ref != "link" or _link_payment_available()
    )


def _payment_constraints() -> dict:
    """Provider-test capabilities resolved from the effective runtime adapter."""
    from shopman.shop.projections.payment_constraints import payment_constraints_payload

    return payment_constraints_payload()


def _fulfillment_options(fulfillment_types: tuple[str, ...]) -> tuple[POSFulfillmentOptionProjection, ...]:
    """Expose POS fulfillment choices resolved from channel policy."""
    options = []
    for ref in fulfillment_types:
        if ref == "delivery":
            options.append(POSFulfillmentOptionProjection(
                ref="delivery",
                label="Entrega",
                # O que acontece com o pedido, em paralelo com a retirada; quem digita
                # o endereço não é assunto do cartão (#2814).
                description="O pedido vai até o endereço do cliente.",
                requires_address=True,
            ))
        elif ref == "pickup":
            options.append(POSFulfillmentOptionProjection(
                ref="pickup",
                label="Retirada",
                description="O cliente retira no balcão.",
                requires_address=False,
            ))
    return tuple(options)


def _pos_actions() -> tuple[Action, ...]:
    """Canonical POS mutations consumed by headless operator surfaces."""
    return (
        Action(
            ref="create_tab",
            kind="mutation",
            label="Cadastrar comanda",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/tabs/",
            payload_schema={"required": ["tab_ref"], "optional": ["label"]},
            idempotency="none",
        ),
        Action(
            ref="open_tab",
            kind="mutation",
            label="Abrir comanda",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/tabs/{tab_ref}/open/",
            payload_schema={"path": {"tab_ref": "string"}},
            idempotency="none",
        ),
        Action(
            ref="open_next_free_tab",
            kind="mutation",
            label="Próxima livre",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/tabs/next-free/",
            payload_schema={"optional": ["client_request_id"]},
            # Cada chamada reserva uma comanda NOVA: sem a chave, a repetição de
            # uma chamada que perdeu a resposta deixaria uma a mais em uso.
            idempotency="client_request_id",
        ),
        Action(ref="read_tab", kind="navigation", label="Atualizar comanda", priority="quiet",
               method="GET", href="/api/v1/backstage/pos/tabs/{tab_ref}/open/",
               payload_schema={"path": {"tab_ref": "string"}}, idempotency="none"),
        Action(
            ref="save_tab",
            kind="mutation",
            label="Salvar comanda",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/tabs/save/",
            payload_schema={
                "required": ["tab_session_key", "expected_revision", "items"],
                "optional": ["customer_name", "customer_phone", "fulfillment_type", "payment_method"],
            },
            idempotency="none",
        ),
        Action(
            ref="review_sale",
            kind="mutation",
            label="Revisar checkout",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/sale/review/",
            payload_schema={
                "required": ["intent_version", "tab_session_key", "items"],
                "optional": POS_SALE_INTENT_PAYLOAD_KEYS,
            },
            idempotency="none",
        ),
        Action(
            ref="close_sale",
            kind="mutation",
            label="Finalizar venda",
            priority="primary",
            method="POST",
            href="/api/v1/backstage/pos/sale/close/",
            payload_schema={
                # ``expected_total_q``: o total que a tela mostrou (D42); diferente
                # do recalculado pelo servidor, a venda é recusada sem fechar.
                "required": ["tab_session_key", "items", "payment_method", "expected_total_q"],
                "optional": [
                    "customer_name",
                    "customer_phone",
                    "customer_tax_id",
                    "fiscal_tax_id",
                    "customer_email",
                    "customer_memory_action",
                    "fulfillment_type",
                    "delivery_address",
                    "delivery_address_structured",
                    "delivery_date",
                    "delivery_time_slot",
                    "delivery_fee_override_q",
                    "order_notes",
                    "payment_collection",
                    "payment_tenders",
                    "tendered_q",
                    "receipt_channels",
                    "receipt_email",
                    "manual_discount",
                    "manager_approval",
                    "client_request_id",
                    # A venda que esperou na fila do PDV sem conexão (só registro).
                    "offline_captured_at",
                    "offline_prices_at",
                ],
            },
            idempotency="required",
        ),
        Action(
            ref="cancel_recent_sale",
            kind="mutation",
            label="Cancelar venda recente",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/sale/recent/cancel/",
            payload_schema={
                "required": ["order_ref", "manager_approval", "client_request_id"],
                "optional": ["reason"],
            },
            confirmation={"style": "destructive"},
            idempotency="client_request_id",
        ),
        Action(
            ref="emit_fiscal",
            kind="mutation",
            label="Solicitar NFC-e",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/orders/{order_ref}/emit-fiscal/",
            payload_schema={"path": {"order_ref": "string"}, "required": ["manager_approval"]},
            idempotency="none",
        ),
        Action(
            ref="open_cash_shift",
            kind="mutation",
            label="Abrir caixa",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/cash/open/",
            payload_schema={"optional": ["opening_amount", "terminal_ref", "client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="correct_cash_float",
            kind="mutation",
            label="Corrigir fundo",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/float-correction/",
            payload_schema={"required": ["amount_q", "reason", "shift", "previous_q", "manager_approval", "client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="close_cash_shift",
            kind="mutation",
            label="Fechar caixa",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/cash/close/",
            payload_schema={
                "required": ["closing_amount"],
                # `terminal_ref` faltava, e o endpoint o lê: é por ele que o fechamento
                # sabe QUAL terminal está sendo fechado quando há mais de um na estação.
                # `noncash_count`: o relatório de cada maquininha e o Pix da venda mista,
                # digitados às cegas ({"card": ["1.230,00"], "pix": "0"}; #5257).
                "optional": ["notes", "terminal_ref", "client_request_id", "noncash_count"],
            },
            confirmation={"style": "destructive"},
            idempotency="client_request_id",
        ),
        Action(
            ref="cash_movement",
            kind="mutation",
            label="Movimento de caixa",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/movement/",
            payload_schema={"required": ["kind", "amount", "reason"], "optional": ["client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="drawer_open",
            kind="mutation",
            label="Abrir gaveta",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-open/",
            payload_schema={"required": ["purpose"], "optional": ["order_ref", "reason", "via"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_unlock_attempt",
            kind="mutation",
            label="Registrar que a tela de PIN da trava foi aberta",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-unlock-attempt/",
            payload_schema={"optional": ["outcome"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_left_open",
            kind="mutation",
            label="Avisar que a gaveta ficou aberta sem venda",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-left-open/",
            payload_schema={"optional": ["minutes"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_block",
            kind="mutation",
            label="Registrar quanto tempo a gaveta ficou aberta",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-block/",
            payload_schema={"optional": ["duration_ms", "outcome", "drawer_raw"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_blind",
            kind="mutation",
            label="Registrar que o sensor da gaveta parou de responder",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-blind/",
            payload_schema={"optional": ["reason"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_lock_off",
            kind="mutation",
            label="Registrar venda com a trava da gaveta desligada",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-lock-off/",
            payload_schema={"optional": ["cause", "reason"]},
            idempotency="none",
        ),
        Action(
            ref="drawer_unlock",
            kind="mutation",
            label="Liberar próxima venda com a gaveta aberta",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/drawer-unlock/",
            payload_schema={"required": ["manager_approval"], "optional": ["drawer_raw", "duration_ms", "outcome"]},
            idempotency="none",
        ),
        Action(
            ref="refund_cash",
            kind="mutation",
            label="Devolver dinheiro de venda cancelada",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/refund/{order_ref}/",
            payload_schema={"path": {"order_ref": "string"}, "required": ["amount_q", "manager_approval"], "optional": ["client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="settle_account",
            kind="mutation",
            label="Receber acerto de conta do cliente",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/accounts/{customer_ref}/settle/",
            payload_schema={"path": {"customer_ref": "string"}, "required": ["amount", "method"], "optional": ["client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="request_change",
            kind="mutation",
            label="Pedir troco",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/change-request/",
            # ⚠️ Declarava `required: ["kind"]`, e `kind` não existe em lugar nenhum —
            # resíduo de um tipo que o próprio docstring conta que foi removido. E
            # `denominations`, que o endpoint lê, não era declarado. Contrato que descreve
            # um endpoint que não existe é pior que contrato nenhum: o cliente confia.
            payload_schema={
                "required": ["amount"],
                "optional": ["denominations", "note", "client_request_id"],
            },
            idempotency="client_request_id",
        ),
        Action(
            ref="serve_change_request",
            kind="mutation",
            label="Atender pedido de troco",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/change-request/{request_ref}/serve/",
            payload_schema={"path": {"request_ref": "string"}, "required": ["manager_approval"], "optional": ["client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="cancel_change_request",
            kind="mutation",
            label="Cancelar pedido de troco",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/cash/change-request/{request_ref}/cancel/",
            payload_schema={"path": {"request_ref": "string"}, "optional": ["client_request_id"]},
            idempotency="client_request_id",
        ),
        Action(
            ref="customer_lookup",
            kind="query",
            label="Buscar cliente",
            priority="quiet",
            # POST com o telefone no CORPO: na query string ele ia para o log de
            # acesso e para o cache (beta test de 05/11/2026, PDV2-07).
            method="POST",
            href="/api/v1/backstage/pos/customer/lookup/",
            payload_schema={"optional": ["phone", "ref"]},
            idempotency="none",
        ),
        Action(
            ref="customer_search",
            kind="query",
            label="Buscar cliente",
            priority="quiet",
            # POST: o termo é nome, telefone, CPF ou e-mail, e na query string
            # ele ficava no log de acesso e no cache, como o do lookup (#2335).
            method="POST",
            href="/api/v1/backstage/pos/customer/search/",
            payload_schema={"required": ["q"]},
            idempotency="none",
        ),
        Action(
            ref="customer_resolve",
            kind="mutation",
            label="Salvar cliente",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/customer/resolve/",
            payload_schema={"optional": [
                # `customer_ref` é o cliente já associado à comanda: sem ele o
                # servidor não tem como saber que o telefone digitado aponta
                # para OUTRA pessoa.
                "customer_ref",
                "customer_name",
                "customer_phone",
                "customer_tax_id",
                "customer_email",
                # Palavra explícita do operador para CORRIGIR o contato.
                "customer_contact_correction",
                # Palavra explícita do botão "Salvar cadastro" para corrigir nome.
                "customer_name_correction",
            ]},
            idempotency="required",
        ),
        Action(
            # A TERCEIRA saída do conflito de contato: os dois cadastros são a
            # MESMA pessoa. `source_ref` desaparece, `target_ref` sobrevive e
            # segue na comanda.
            ref="customer_merge",
            kind="mutation",
            label="Unificar cadastros",
            priority="secondary",
            method="POST",
            href="/api/v1/backstage/pos/customer/merge/",
            payload_schema={"required": ["source_ref", "target_ref"]},
            idempotency="required",
        ),
        Action(
            # A saída quando o dono do contato é um cadastro DESATIVADO — que o
            # merge recusa e a busca não enxerga.
            ref="customer_contact_release",
            kind="mutation",
            label="Liberar contato",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/customer/contact/release/",
            payload_schema={"required": ["field", "value"]},
            idempotency="required",
        ),
        Action(
            ref="reverse_geocode",
            kind="mutation",
            label="Resolver coordenadas",
            priority="quiet",
            method="POST",
            # ⚠️ Sem a barra final. A rota é `geocode/reverse/`, e com `APPEND_SLASH` um
            # POST para a versão sem barra vira 301 — o corpo se perde no caminho. As
            # telas vivas usam a barra; quem seguisse o CONTRATO é que quebraria.
            href="/api/v1/geocode/reverse/",
            payload_schema={
                "required": ["lat", "lng"],
                "returns": {"shape": "delivery_address_structured"},
            },
            idempotency="none",
        ),
        Action(
            ref="clear_tab",
            kind="mutation",
            label="Liberar comanda",
            priority="quiet",
            method="DELETE",
            href="/api/v1/backstage/pos/tabs/{session_key}/clear/",
            payload_schema={"path": {"session_key": "string"}},
            confirmation={"style": "destructive"},
            idempotency="none",
        ),
        Action(
            ref="rename_tab",
            kind="mutation",
            label="Renomear comanda",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/tabs/rename/",
            payload_schema={"required": ["session_key", "new_tab_ref"]},
            idempotency="none",
        ),
        Action(
            ref="move_tab_lines",
            kind="mutation",
            # "Transferir" — o verbo do balcão. O parêntese explicativo era
            # legenda de documentação num botão; ícone e prática ensinam melhor.
            label="Transferir",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/tabs/move-lines/",
            payload_schema={
                "required": ["from_session_key", "line_ids"],
                "optional": ["to_session_key", "to_tab_ref", "close_source_when_empty"],
            },
            idempotency="none",
        ),
        Action(
            ref="fire_tab",
            kind="mutation",
            label="Enviar à cozinha",
            priority="normal",
            method="POST",
            href="/api/v1/backstage/pos/tabs/fire/",
            payload_schema={
                "required": ["session_key"],
                "optional": ["line_ids", "client_request_id"],
            },
            # ⚠️ Prometia `client_request_id`, e essa chave só vai para o LOG. Quem
            # protege é o ledger de tickets da cozinha, por `line_id`: reenviar um
            # tempo é no-op, e um tempo cancelado pode voltar (reimpressão). A
            # diferença importa para quem consome o contrato — a chave do cliente não
            # é o que decide, então uma fila offline não deve confiar nela aqui.
            idempotency="ledger",
        ),
        Action(
            ref="unfire_tab",
            kind="mutation",
            label="Cancelar envio à cozinha",
            priority="quiet",
            method="POST",
            href="/api/v1/backstage/pos/tabs/unfire/",
            payload_schema={"required": ["session_key", "line_ids"]},
            confirmation={"style": "destructive"},
            idempotency="none",
        ),
    )


def _checkout_contract(
    *,
    fulfillment_types: tuple[str, ...],
    delivery_minimum_q: int,
    fiscal_status: str,
    fiscal_label: str,
    fiscal_message: str,
) -> POSCheckoutContractProjection:
    """Expose the mature POS sale intent as a headless checkout contract."""
    # Import local: o módulo de services do PDV importa projections em outros
    # caminhos, e um import de topo aqui fecharia o ciclo.
    from shopman.backstage.services import pos as pos_service
    from shopman.shop.services.pos import RECENT_SALE_MAX_AGE_MINUTES

    # MULTI: imprimir E enviar não competem. "Sem comprovante" não é opção —
    # é nenhum canal marcado.
    receipt_channels = (
        POSCheckoutOptionProjection(ref="print", label="Imprimir"),
        POSCheckoutOptionProjection(ref="email", label="Enviar por e-mail"),
    )
    tender_methods = tuple(
        POSCheckoutOptionProjection(ref=ref, label=payment_method_label(ref))
        for ref in _POS_TENDER_METHOD_REFS
    )
    fields = (
        POSCheckoutFieldProjection(
            ref="customer_phone",
            payload_key="customer_phone",
            section_ref="customer",
            label="WhatsApp",
            input_type="tel",
            placeholder="(43) 99999-0000",
            max_length=80,
        ),
        POSCheckoutFieldProjection(
            ref="customer_name",
            payload_key="customer_name",
            section_ref="customer",
            label="Nome",
            input_type="text",
            placeholder="Nome do cliente",
            max_length=160,
        ),
        POSCheckoutFieldProjection(
            ref="customer_tax_id",
            payload_key="customer_tax_id",
            section_ref="customer",
            label="CPF/CNPJ",
            input_type="tax_id",
            max_length=32,
            capability_ref="fiscal_document",
        ),
        POSCheckoutFieldProjection(
            ref="customer_email",
            payload_key="customer_email",
            section_ref="customer",
            label="E-mail do cliente",
            input_type="email",
            max_length=180,
        ),
        POSCheckoutFieldProjection(
            ref="customer_memory_action",
            payload_key="customer_memory_action",
            section_ref="customer",
            label="Ação de memória",
            input_type="select",
            options=(
                POSCheckoutOptionProjection(ref="favorite_item", label="Adicionar favorito"),
                POSCheckoutOptionProjection(ref="last_order", label="Repetir último pedido"),
            ),
            capability_ref="customer_memory",
        ),
        POSCheckoutFieldProjection(
            ref="fulfillment_type",
            payload_key="fulfillment_type",
            section_ref="fulfillment",
            label="Recebimento",
            input_type="segmented",
            required=True,
            options=tuple(
                POSCheckoutOptionProjection(ref=ref, label="Entrega" if ref == "delivery" else "Retirada")
                for ref in fulfillment_types
            ),
        ),
        POSCheckoutFieldProjection(
            ref="delivery_address",
            payload_key="delivery_address",
            section_ref="fulfillment",
            label="Endereço de entrega",
            input_type="address_autocomplete",
            required_when={"fulfillment_type": "delivery"},
            placeholder="Rua, número, bairro e referência",
            max_length=400,
            capability_ref="delivery_address_autocomplete",
        ),
        POSCheckoutFieldProjection(
            ref="delivery_address_structured",
            payload_key="delivery_address_structured",
            section_ref="fulfillment",
            label="Endereço estruturado",
            input_type="object",
            required_when={"fulfillment_type": "delivery"},
            help_text="Objeto aceito: formatted_address, route, street_number, neighborhood, city, state_code, postal_code, latitude, longitude, place_id, complement, delivery_instructions, reference.",
            capability_ref="delivery_address_autocomplete",
        ),
        POSCheckoutFieldProjection(
            ref="delivery_date",
            payload_key="delivery_date",
            section_ref="fulfillment",
            label="Data combinada",
            input_type="date",
            max_length=32,
        ),
        POSCheckoutFieldProjection(
            ref="delivery_time_slot",
            payload_key="delivery_time_slot",
            section_ref="fulfillment",
            # Deixou de ser texto solto: as janelas de meia hora vêm do
            # expediente do dia, na review (`delivery_slots`). "Ex: 14:00-14:30"
            # como placeholder convidava a inventar um horário que a casa não
            # tinha como cumprir.
            label="Horário combinado",
            input_type="select",
            max_length=80,
        ),
        POSCheckoutFieldProjection(
            ref="delivery_fee_override_q",
            payload_key="delivery_fee_override_q",
            section_ref="fulfillment",
            # A taxa NÃO é mais pedida ao operador: quem a resolve é o motor de
            # entrega (zona/faixa), e a review a devolve pronta. O que fica aqui
            # é a EXCEÇÃO — opcional por definição, nunca `required_when`.
            label="Taxa combinada (exceção)",
            input_type="money_q",
        ),
        POSCheckoutFieldProjection(
            ref="order_notes",
            payload_key="order_notes",
            section_ref="fulfillment",
            label="Observações do pedido",
            input_type="textarea",
            max_length=500,
        ),
        POSCheckoutFieldProjection(
            ref="payment_method",
            payload_key="payment_method",
            section_ref="payment",
            label="Forma principal",
            input_type="segmented",
            required=True,
            options=tuple(
                POSCheckoutOptionProjection(ref=ref, label=payment_method_label(ref))
                for ref in _POS_PAYMENT_METHOD_REFS
            ),
        ),
        POSCheckoutFieldProjection(
            ref="payment_collection",
            payload_key="payment_collection",
            section_ref="payment",
            label="Recebimento",
            input_type="segmented",
            required=True,
            options=tuple(
                POSCheckoutOptionProjection(ref=collection.ref, label=collection.label, description=collection.description)
                for collection in _PAYMENT_COLLECTIONS
            ),
        ),
        POSCheckoutFieldProjection(
            ref="payment_tenders",
            payload_key="payment_tenders",
            section_ref="payment",
            label="Pagamentos divididos",
            input_type="tender_list",
            required_when={"payment_method": "mixed"},
            capability_ref="split_payment",
        ),
        POSCheckoutFieldProjection(
            ref="tendered_q",
            payload_key="tendered_q",
            section_ref="payment",
            label="Valor recebido",
            input_type="money_q",
            required_when={"payment_method": "cash", "payment_collection": "terminal"},
            capability_ref="cash_change",
        ),
        POSCheckoutFieldProjection(
            ref="fiscal_tax_id",
            payload_key="fiscal_tax_id",
            section_ref="receipt",
            # "CPF na nota?" — pergunta do CONSUMIDOR, transmitida pelo operador.
            # Não confundir com `customer_tax_id`, que é identidade de cadastro:
            # o cadastro empresta o valor inicial, a edição aqui vale só na venda.
            label="CPF na nota",
            input_type="text",
            max_length=20,
            capability_ref="fiscal_document",
        ),
        POSCheckoutFieldProjection(
            ref="receipt_channels",
            payload_key="receipt_channels",
            section_ref="receipt",
            label="Comprovante",
            input_type="multi_toggle",
            options=receipt_channels,
        ),
        POSCheckoutFieldProjection(
            ref="receipt_email",
            payload_key="receipt_email",
            section_ref="receipt",
            label="E-mail do comprovante",
            input_type="email",
            required_when={"receipt_channels": "email"},
            max_length=180,
        ),
        POSCheckoutFieldProjection(
            # A ORDEM do operador, e a razão de ela existir: o e-mail e o CPF
            # do comprovante são fatos DA VENDA (a nota pode ir para o contador,
            # no CPF da empresa) e nunca viram cadastro sozinhos. Perguntar é o
            # que torna gravar honesto — e o cadastro do lookup (`email`,
            # `tax_id`) é a régua que diz à tela se há o que perguntar: falta,
            # é igual (nada a dizer) ou diverge (aí a oferta é ATUALIZAR).
            ref="save_receipt_contact",
            payload_key="save_receipt_contact",
            section_ref="receipt",
            label="Salvar o e-mail no cadastro",
            input_type="toggle",
            help_text="Só é perguntado quando há e-mail no comprovante. Sem a ordem, o cadastro fica intacto.",
        ),
        POSCheckoutFieldProjection(
            ref="save_receipt_tax_id",
            payload_key="save_receipt_tax_id",
            section_ref="receipt",
            label="Salvar o CPF no cadastro",
            input_type="toggle",
            help_text="Só é perguntado quando há CPF na nota. Sem a ordem, o cadastro fica intacto.",
            capability_ref="fiscal_document",
        ),
        POSCheckoutFieldProjection(
            ref="manual_discount",
            payload_key="manual_discount",
            section_ref="approval",
            label="Desconto manual",
            input_type="discount",
            capability_ref="manual_discount",
        ),
        POSCheckoutFieldProjection(
            ref="manager_approval",
            payload_key="manager_approval",
            section_ref="approval",
            label="Aprovação gerencial",
            input_type="credentials",
            required_when={"manual_discount.discount_q": {"gt": _discount_approval_threshold_q()}},
            capability_ref="manager_approval",
        ),
    )
    sections = (
        POSCheckoutSectionProjection(
            ref="customer",
            label="Cliente",
            description="Identificação, WhatsApp e memória de atendimento.",
            field_refs=("customer_phone", "customer_name", "customer_tax_id", "customer_email", "customer_memory_action"),
        ),
        POSCheckoutSectionProjection(
            ref="fulfillment",
            label="Entrega ou retirada",
            description="Campos que viram fulfillment e dados de entrega no Orderman.",
            field_refs=(
                "fulfillment_type",
                "delivery_address",
                "delivery_address_structured",
                "delivery_date",
                "delivery_time_slot",
                "delivery_fee_override_q",
                "order_notes",
            ),
        ),
        POSCheckoutSectionProjection(
            ref="payment",
            label="Pagamento",
            description="Recebimento no terminal, na entrega, dinheiro e pagamentos divididos.",
            field_refs=("payment_method", "payment_collection", "payment_tenders", "tendered_q"),
        ),
        POSCheckoutSectionProjection(
            ref="receipt",
            label="Fiscal e comprovante",
            description="Dados opcionais para fiscal e comprovante.",
            field_refs=(
                "fiscal_tax_id",
                "receipt_channels",
                "receipt_email",
                "save_receipt_contact",
                "save_receipt_tax_id",
            ),
        ),
        POSCheckoutSectionProjection(
            ref="approval",
            label="Controle comercial",
            description="Desconto manual e aprovação gerencial quando configurada.",
            field_refs=("manual_discount", "manager_approval"),
        ),
    )
    return POSCheckoutContractProjection(
        intent_version=POS_SALE_INTENT_VERSION,
        allowed_payload_keys=POS_SALE_INTENT_PAYLOAD_KEYS,
        sections=sections,
        fields=fields,
        receipt_channels=tuple(option for option in receipt_channels if option.ref in POS_SALE_INTENT_RECEIPT_CHANNELS),
        tender_methods=tender_methods,
        # As cédulas BR que o cliente entrega no balcão — o trilho de dinheiro do
        # checkout consome daqui (config-driven; a tela só cai no default local
        # quando o contrato não manda nada).
        cash_tender_delta_presets_q=(200, 500, 1000, 2000, 5000, 10000),
        discount_types=(
            POSCheckoutOptionProjection(ref="percent", label="Percentual"),
            POSCheckoutOptionProjection(ref="fixed", label="Valor fixo"),
        ),
        discount_reasons=(
            POSCheckoutOptionProjection(ref="cortesia", label="Cortesia"),
            POSCheckoutOptionProjection(ref="fidelidade", label="Fidelidade"),
            POSCheckoutOptionProjection(ref="ajuste_operacional", label="Ajuste operacional"),
            POSCheckoutOptionProjection(ref="qualidade", label="Qualidade"),
        ),
        customer_memory_actions=(
            POSCheckoutOptionProjection(ref="favorite_item", label="Adicionar favorito"),
            POSCheckoutOptionProjection(ref="last_order", label="Repetir último pedido"),
        ),
        capabilities={
            "prepare_checkout_action_ref": "save_tab",
            "review_action_ref": "review_sale",
            "submit_action_ref": "close_sale",
            "customer_lookup_action_ref": "customer_lookup",
            "supports_split_payment": True,
            "supports_cash_change": True,
            # Nome legado do contrato: hoje ``on_delivery`` significa receber
            # no hand-off, tanto na entrega quanto na retirada de encomenda.
            # Um canal somente-pickup precisa anunciar a capacidade; caso
            # contrário superfícies headless escondem justamente a opção que
            # ``payment_collections`` e o intent aceitam.
            "supports_on_delivery_cash": bool(
                {"pickup", "delivery"}.intersection(fulfillment_types)
            ),
            "supports_customer_lookup": True,
            "supports_customer_memory": True,
            "supports_delivery_address_autocomplete": bool(_address_autocomplete_api_key()),
            "supports_receipt_email": True,
            "supports_manual_discount": True,
            "provider_readiness": tuple(
                item.as_projection()
                for item in build_provider_readiness(mode="runtime")
            ),
            "fiscal_document": fiscal_status,
            "fiscal_label": fiscal_label,
            "fiscal_message": fiscal_message,
            # O toggle 'Nota fiscal' só aparece com adapter configurado E flag da loja on.
            "supports_fiscal_document": _supports_fiscal_document(),
            # "Pedir papel já pede a nota — imprime sozinha assim que autorizar"
            # só é verdade com o resolver de comprovante na env do deployment.
            # A tela pergunta aqui, nunca ao default do código.
            "receipt_requests_emission": _receipt_requests_emission(),
            "delivery_minimum_q": delivery_minimum_q,
            "delivery_minimum_display": f"R$ {format_money(delivery_minimum_q)}" if delivery_minimum_q else "",
            "requires_manager_approval_above_q": _discount_approval_threshold_q(),
            "address_autocomplete": _address_autocomplete_capability(),
            "tab_lifecycle": {
                "create_action_ref": "create_tab",
                "open_action_ref": "open_tab",
                "save_action_ref": "save_tab",
                "clear_action_ref": "clear_tab",
                "tab_ref_format": "free_text",
                "tab_ref_max_length": 64,
                "tab_ref_placeholder": "Mesa, nome ou referência",
                "tab_ref_disallowed_chars": ("/", "\\", "?", "#", "%"),
                "numeric_refs_zero_padded_to": 8,
                "requires_open_tab_for_cart": False,
                "requires_tab_before_save": True,
                "allows_direct_checkout_without_tab": True,
                "allows_operator_tab_creation": True,
                "draft_association_target_states": ("empty",),
                "occupied_tab_selection": "open_existing_not_merge",
            },
            "tab_manipulation": {
                "move_action_ref": "move_tab_lines",
                "rename_action_ref": "rename_tab",
                "allows_transfer": True,
                "allows_split": True,
                "allows_merge": True,
                "freezes_price_on_move": True,
            },
            "kitchen_handoff": {
                "fire_action_ref": "fire_tab",
                "unfire_action_ref": "unfire_tab",
                "progressive": True,
                "per_line_state_key": "fired",
                "fires_whole_tab_when_no_lines": True,
            },
            "cash_management": {
                "open_action_ref": "open_cash_shift",
                "close_action_ref": "close_cash_shift",
                "movement_action_ref": "cash_movement",
                "movement_kinds": ("sangria", "suprimento"),
                # Os motivos que viram botão na tela. SAÍDA pergunta para onde o
                # dinheiro foi; ENTRADA não pergunta nada — "entrada de caixa" já
                # é a resposta inteira, e um campo com uma opção só ensina o
                # balcão a preencher qualquer coisa para passar. Lista vazia na
                # entrada é deliberada, e o servidor cobra o motivo só na saída.
                "movement_reasons": {
                    "sangria": ("Sangria", "Fornecedor"),
                    "suprimento": (),
                },
                # As cédulas e moedas que o balcão pode pedir como troco. Vem do
                # servidor para não existirem duas listas: repetir os números em
                # TypeScript é assinar uma divergência para o dia em que uma
                # moeda sair de circulação.
                "change_denominations": pos_service.CHANGE_DENOMINATIONS,
                "requires_open_shift_for_sale": True,
                "blocks_close_when_offline_queue_pending": True,
            },
            "sale_correction": {
                "cancel_recent_action_ref": "cancel_recent_sale",
                # A MESMA janela que o cancel impõe (shop/services/pos.py):
                # anunciar outro número seria prometer o que o servidor recusa.
                "max_age_minutes": RECENT_SALE_MAX_AGE_MINUTES,
                "supports_reason": True,
                "requires_manager_approval": True,
                # "preparing" incluso: venda de balcão com fire nasce em preparo.
                "allowed_statuses": ("new", "accepted", "preparing"),
            },
            "idempotent_replay": {
                "request_key": "client_request_id",
                "required_for_close": True,
                "close_action_ref": "close_sale",
                "safe_for_offline_queue": True,
            },
            "customer_lookup": {
                "action_ref": "customer_lookup",
                "lookup_key": "phone",
                "returns_default_address": True,
                "returns_saved_addresses": True,
                "returns_memory": True,
            },
            "live_refresh": {
                "product_projection_refresh": "pos",
                "shift_projection_refresh": "pos.shift",
                "tab_projection_refresh": "pos.tabs",
                "supports_push_updates": False,
            },
        },
    )


def _active_cash_shift_for_terminal(terminal):
    if terminal is None:
        return None
    try:
        from shopman.cashman import services as cash

        return cash.open_shift_for_terminal(terminal)
    except Exception:
        # Sem o turno lido, o PDV diz que o caixa está fechado.
        logger.warning("pos_terminal_cash_shift_lookup_failed", exc_info=True)
        return None


def _cash_runtime_projection(cash_shift, runtime, operator, terminal=None) -> POSCashRuntimeProjection:
    """Dois estados só: a gaveta tem turno aberto, ou não tem.

    Existiu um terceiro, ``terminal_occupied`` — "Terminal aberto por marina" —
    de quando a custódia era da pessoa: quem chegava depois não achava turno
    SEU, via a gaveta ocupada por outra, e só passava fechando o caixa dela.
    Com a custódia na gaveta, o turno do terminal É o turno de quem está nele.
    Não há bloqueio a exibir, e o revezamento não pede ritual nenhum.
    """
    from shopman.backstage.permissions import can_audit_cash

    # `can_audit_cash` NÃO é o operador do balcão: esperado e diferença são do
    # Dono (ver setup_groups). Quem conta às cegas não pode conferir o gabarito.
    audita = bool(operator is not None and can_audit_cash(operator))
    default_float_q = _default_float_q(terminal)
    station_devices = _station_devices(runtime.terminal_ref)

    if cash_shift is None:
        return POSCashRuntimeProjection(
            has_open_shift=False,
            shift_id=None,
            terminal_ref=runtime.terminal_ref,
            terminal_label=runtime.terminal_label,
            operator_username=getattr(operator, "username", "") if operator is not None else "",
            opened_at="",
            status="closed",
            can_audit_cash=audita,
            default_float_q=default_float_q,
            default_float_display=f"R$ {format_money(default_float_q)}" if default_float_q else "",
            station_devices=station_devices,
        )
    # Lidos uma vez: a tela os lista, e o pendurado do fechamento (WP-E11) os nomeia.
    from shopman.backstage.services import cash_float
    from shopman.backstage.services.pos import pending_change_requests as _change_requests_of
    from shopman.shop.services import payment as payment_service

    change_requests_raw = _change_requests_of(cash_shift)
    cash_refunds_raw = payment_service.pending_cash_refunds(channel_ref=cash_shift.terminal.channel_ref)
    opened_day = timezone.localdate(cash_shift.opened_at) if cash_shift.opened_at else None
    float_lock = ""
    if cash_float.correctable_q(cash_shift) is None:
        sold = cash_shift.entries.filter(kind="sale").exists()
        float_lock = "Já houve venda" if sold else "Já houve entrada ou saída de dinheiro"
    return POSCashRuntimeProjection(
        has_open_shift=True,
        shift_id=cash_shift.pk,
        terminal_ref=cash_shift.terminal.ref,
        terminal_label=str(cash_shift.terminal),
        # Quem está operando AGORA, não quem abriu a gaveta de manhã. O nome de
        # quem abriu vive em `cash_shift.opened_by` e aparece na auditoria.
        operator_username=getattr(operator, "username", "") if operator is not None else "",
        # Na hora da loja: os dez primeiros caracteres são o dia em que a gaveta abriu, e a tela compara por eles.
        opened_at=timezone.localtime(cash_shift.opened_at).isoformat() if cash_shift.opened_at else "",
        opened_by_username=cash_shift.opened_by.get_username() if cash_shift.opened_by_id else "",
        status="open",
        can_audit_cash=audita,
        pending_change_requests=_pending_change_requests(cash_shift, raw=change_requests_raw),
        pending_cash_refunds=_pending_cash_refunds(cash_shift, raw=cash_refunds_raw),
        pending_card_machine_refunds=_pending_card_machine_refunds(cash_shift),
        offline_review_sales=_offline_review_sales(cash_shift),
        close_pendencies=_close_pendencies(
            cash_shift, change_requests=change_requests_raw, cash_refunds=cash_refunds_raw,
        ),
        account_balances=account_balances(),
        default_float_q=default_float_q,
        default_float_display=f"R$ {format_money(default_float_q)}" if default_float_q else "",
        station_devices=station_devices,
        opened_before_today=bool(opened_day and opened_day < timezone.localdate()),
        opened_day_display=opened_day.strftime("%d/%m") if opened_day else "",
        float_q=cash_float.float_q(cash_shift.entries.filter(kind__in=("float_in", "cash_in", "cash_out"))),
        float_lock=float_lock,
        opened_by_name=(cash_shift.opened_by.get_full_name() or cash_shift.opened_by.get_username()) if cash_shift.opened_by_id else "",
    )


def _station_devices(terminal_ref: str) -> int:
    from shopman.backstage.station_trust import active_station_devices

    try:
        return len(active_station_devices(terminal_ref))
    except Exception:
        # Sem a contagem, o PDV diz que nenhum dispositivo é confiável.
        logger.warning("pos_station_devices_lookup_failed", exc_info=True)
        return 0


def _default_float_q(terminal) -> int:
    """Fundo de troco sugerido na abertura, escolhido pelo gestor no Admin.

    Lê ``Terminal.metadata["default_float_q"]`` (centavos), mesmo idioma do
    ``auto_lock_seconds``. Config ilegível vale 0 — sem sugestão, e a antesala
    segue pedindo o valor digitado. ⚠️ NUNCA calcular a partir do contado ou do
    esperado de turnos: qualquer derivação vazaria o regime de contagem cega.
    """
    try:
        raw = (getattr(terminal, "metadata", None) or {}).get("default_float_q", 0)
        return max(0, int(raw))
    except (TypeError, ValueError):
        # O troco inicial configurado no terminal deixa de valer: o PDV pede o valor digitado.
        logger.warning("pos.default_float_unreadable terminal=%s", getattr(terminal, "ref", ""))
        return 0


def account_balances() -> tuple[POSAccountBalanceProjection, ...]:
    """Clientes com conta na casa e saldo em aberto, a dívida mais antiga primeiro.

    Nunca pelo maior saldo: o topo da lista viraria um ranking de clientes pelo
    dinheiro, e o dono não quer panorama de valores de clientes diferentes a quem
    não audita o caixa (21/11/2026: "O problema seria poder ver valores de vários
    registros agregados, sobretudo de clientes diferentes"). A ordem é a do que
    cobrar primeiro: a conta aberta há mais tempo (``oldest_at``); no empate, o
    nome. O Core devolve por saldo (``PaymentService.account_balances``); quem
    reordena é esta projeção. O saldo de CADA cliente segue na linha.
    """
    from shopman.shop.services import house_account

    rows = sorted(
        house_account.balances(),
        # ``oldest_at`` é ISO do mesmo fuso (ordena como texto); sem data vai ao fim.
        key=lambda row: (not row.oldest_at, row.oldest_at, str(row.customer_name).casefold(), row.customer_ref),
    )
    return tuple(
        POSAccountBalanceProjection(
            customer_ref=row.customer_ref,
            customer_name=row.customer_name,
            balance_q=row.balance_q,
            balance_display=f"R$ {format_money(row.balance_q)}",
            intents=row.intents,
            oldest_at=row.oldest_at,
        )
        for row in rows
    )


def _pending_cash_refunds(cash_shift, raw=None) -> tuple[POSPendingCashRefundProjection, ...]:
    from shopman.shop.services import payment as payment_service

    if raw is None:
        raw = payment_service.pending_cash_refunds(channel_ref=cash_shift.terminal.channel_ref)

    return tuple(
        POSPendingCashRefundProjection(
            order_ref=item.order_ref,
            amount_q=item.amount_q,
            amount_display=f"R$ {format_money(item.amount_q)}",
            customer_name=item.customer_name,
            cancelled_at=item.cancelled_at,
            reason=item.reason,
            reason_label=payment_service.REFUND_REASON_LABELS.get(item.reason, "Venda cancelada"),
        )
        for item in raw
    )


_CARD_MACHINE_METHOD_LABELS = {"credit": "Crédito", "debit": "Débito", "pix": "Pix"}


def _card_machine_lookup_display(item) -> str:
    from django.utils.dateparse import parse_datetime

    parts = []
    paid_at = parse_datetime(item.paid_at) if item.paid_at else None
    if paid_at is not None:
        parts.append(f"Aprovado em {format_local(paid_at, '%d/%m às {clock}')}")
    if item.nsu:
        parts.append(f"NSU {item.nsu}")
    if item.authorization:
        parts.append(f"Autorização {item.authorization}")
    return " · ".join(parts)


def _pending_card_machine_refunds(cash_shift) -> tuple[POSPendingCardMachineRefundProjection, ...]:
    """Todas as pendências da maquininha, de qualquer canal.

    A devolução em dinheiro é da gaveta deste terminal; o estorno na maquininha
    não: a entrega cobrada no cartão do entregador também se estorna no balcão,
    e o pedido cancelado no Gestor de noite aparece aqui de manhã.
    """
    from shopman.shop.services import payment as payment_service

    return tuple(
        POSPendingCardMachineRefundProjection(
            order_ref=item.order_ref,
            amount_q=item.amount_q,
            amount_display=f"R$ {format_money(item.amount_q)}",
            customer_name=item.customer_name,
            method_label=_CARD_MACHINE_METHOD_LABELS.get(item.method, "Cartão"),
            reason=item.reason,
            reason_label=payment_service.REFUND_REASON_LABELS.get(item.reason, ""),
            lookup_display=_card_machine_lookup_display(item),
        )
        for item in payment_service.pending_card_machine_refunds()
    )


def _offline_review_sales(cash_shift) -> tuple[POSOfflineReviewSaleProjection, ...]:
    from django.utils.dateparse import parse_datetime

    from shopman.shop.services import pos_offline_sale
    from shopman.shop.services.weighed_sale import qty_number

    def money(value) -> str:
        return f"R$ {format_money(int(value))}" if value is not None else ""

    rows = []
    for row in pos_offline_sale.review_sales(cash_shift):
        captured = parse_datetime(row.get("captured_at") or "")
        rows.append(POSOfflineReviewSaleProjection(
            order_ref=row["order_ref"],
            sku=row.get("sku") or "",
            name=row.get("name") or row.get("sku") or "",
            qty_display=str(qty_number(row.get("qty"))).replace(".", ","),
            catalog_price_display=money(row.get("catalog_line_total_q")),
            charged_price_display=money(row.get("charged_line_total_q")),
            operator=row.get("operator") or "",
            captured_at_display=format_clock(captured) if captured else "",
        ))
    return tuple(rows)


def _close_pendencies(cash_shift, *, change_requests=None, cash_refunds=None) -> tuple[POSClosePendencyProjection, ...]:
    from shopman.backstage.services.pos import close_pendencies

    try:
        rows = close_pendencies(cash_shift, change_requests=change_requests, cash_refunds=cash_refunds)
        return tuple(POSClosePendencyProjection(**item) for item in rows)
    except Exception:
        # A leitura não derruba o quadro do PDV; o fechamento confere de novo no
        # servidor e recusa o que faltar.
        logger.warning("pos_close_pendencies_failed", exc_info=True)
        return ()


def _pending_change_requests(cash_shift, raw=None) -> tuple[POSChangeRequestProjection, ...]:
    from shopman.backstage.services.pos import pending_change_requests

    if raw is None:
        raw = pending_change_requests(cash_shift)

    # O ``ref`` da tela é o id do lançamento ``change_requested``: é por ele que o
    # balcão atende e cancela (``change-request/<ref>/serve|cancel``).
    return tuple(
        POSChangeRequestProjection(
            ref=str(entry.get("entry_id") or ""),
            amount_q=int(entry.get("amount_q") or 0),
            # Todo pedido tem valor agora, e ele é exato. O guarda do zero fica:
            # linha antiga do livro (o livro é imutável) ainda pode não ter, e
            # "R$ 0,00" na tela pareceria pedido malformado.
            amount_display=(
                f"R$ {format_money(int(entry.get('amount_q') or 0))}"
                if int(entry.get("amount_q") or 0) > 0
                else ""
            ),
            denominations=tuple(int(v) for v in (entry.get("denominations") or [])),
            note=str(entry.get("note") or ""),
            requested_by=str(entry.get("requested_by") or ""),
            requested_at=str(entry.get("requested_at") or ""),
        )
        for entry in raw
    )


def _address_autocomplete_api_key() -> str:
    from shopman.shop.google_maps_credentials import browser_api_key

    return browser_api_key()


def _address_autocomplete_capability() -> AddressAutocompleteProjection:
    api_key = _address_autocomplete_api_key()
    lat, lng = _shop_coordinates()
    return AddressAutocompleteProjection(
        enabled=bool(api_key),
        public_api_key=api_key,
        shop_latitude=lat,
        shop_longitude=lng,
        map_confirmation_enabled=_address_map_confirmation_enabled(),
    )


def _address_map_confirmation_enabled() -> bool:
    """A loja confirma o ponto no mapa? A mesma chave do checkout do site."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.objects.order_by("pk").first()
    except Exception:
        # A confirmação do ponto no mapa que a loja ligou deixa de valer no PDV.
        logger.warning("pos_address_map_flag_lookup_failed", exc_info=True)
        return False
    storefront = (shop.defaults or {}).get("storefront") if shop else None
    return bool(isinstance(storefront, dict) and storefront.get("address_map_confirmation_enabled", False))


def _shop_name() -> str:
    """Nome fantasia da loja para a tela do cliente; "" quando não há Shop."""
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
    except Exception:
        # A tela do cliente sai sem o nome da loja.
        logger.warning("pos_shop_name_lookup_failed", exc_info=True)
        return ""
    return shop.name if shop else ""


def _shop_coordinates() -> tuple[float | None, float | None]:
    try:
        from shopman.shop.models import Shop

        shop = Shop.objects.order_by("pk").first()
    except Exception:
        # Sem as coordenadas da loja, a entrega no PDV não calcula distância.
        logger.warning("pos_shop_coordinates_lookup_failed", exc_info=True)
        return None, None
    if shop is None or shop.latitude is None or shop.longitude is None:
        return None, None
    return float(shop.latitude), float(shop.longitude)


def _saved_address_projection(addr) -> SavedAddressProjection:
    return SavedAddressProjection(
        id=addr.id,
        formatted_address=addr.formatted_address,
        complement=addr.complement,
        label=addr.label,
        is_default=addr.is_default,
        label_key=addr.label_key,
        label_custom=addr.label_custom,
        route=addr.route,
        street_number=addr.street_number,
        neighborhood=addr.neighborhood,
        city=addr.city,
        state_code=addr.state_code,
        postal_code=addr.postal_code,
        latitude=addr.latitude,
        longitude=addr.longitude,
        place_id=addr.place_id,
        delivery_instructions=addr.delivery_instructions,
    )


def _product_projection(
    product: Product, price_q: int, *, sold_out: bool = False, sold_out_reason: str = "",
    units_left: int | None = None,
    running_low: bool = False,
    batch: tuple[Decimal, datetime | None] | None = None,
    kitchen_station: str = "",
    kitchen_auto_fire: bool = False,
    kitchen_prep: bool = False,
    offer=None,
    promotion: tuple[int, str] | None = None,
) -> POSProductProjection:
    prefetched = getattr(product, "primary_collection_items", None)
    if prefetched is None:
        ci = (
            product.collection_items
            .filter(is_primary=True)
            .select_related("collection")
            .first()
        )
    else:
        ci = prefetched[0] if prefetched else None
    collection = ci.collection if ci else None
    meta = collection.metadata if collection and isinstance(collection.metadata, dict) else {}

    sold_by_weight = weighed_sale.is_sold_by_weight(product.unit)
    unit_suffix = "/kg" if sold_by_weight else ""
    # O tile mostra o preço que o fechamento vai cobrar, e a etiqueta riscada: a
    # promoção automática do canal (``DiscountModifier``) e a Hora da Xepa
    # (``TimeWindowDiscountModifier``) competem em "maior desconto ganha", e no
    # empate fica a promoção, que o motor aplica primeiro.
    list_price_q, list_price_display, discount_label = 0, "", ""
    best_q, best_label = price_q, ""
    if promotion is not None and 0 < promotion[0] < best_q:
        best_q, best_label = promotion
    if offer is not None and offer.active and price_q > 0:
        window_q = offer.price_q(price_q)
        if window_q < best_q:
            best_q, best_label = window_q, offer.label
    if best_q < price_q:
        list_price_q, list_price_display = price_q, f"R$ {format_money(price_q)}{unit_suffix}"
        discount_label = best_label
        price_q = best_q
    # Sem preço não vende em canal nenhum: o tile diz isso, não "R$ 0,00".
    if price_q <= 0:
        price_display = "Sem preço"
    else:
        price_display = f"R$ {format_money(price_q)}{unit_suffix}"
    return POSProductProjection(
        sku=product.sku,
        name=product.name,
        price_q=price_q,
        price_display=price_display,
        collection_ref=collection.ref if collection else "",
        collection_color=str(meta.get("color") or ""),
        collection_icon=str(meta.get("icon") or ""),
        image_url=product.image_url or "",
        gtin=_product_gtin(product),
        sold_out=sold_out,
        sold_out_reason=sold_out_reason,
        # O teto de quem vende por peso é em quilo, e "Restam 3" de pão por quilo
        # não diz nada ao balcão: o número fica só no que se conta por unidade.
        units_left=None if sold_out or sold_by_weight else units_left,
        running_low=running_low and not sold_out and not sold_by_weight and bool(units_left),
        **_batch_fields(batch, weighed=sold_by_weight),
        sold_by_weight=sold_by_weight,
        choice_group=product_choice_group(product),
        choice_group_label=product_choice_group_label(product),
        option_groups=tuple(product_option_groups(product)),
        kitchen_station=kitchen_station,
        kitchen_auto_fire=kitchen_auto_fire,
        kitchen_prep=kitchen_prep,
        list_price_q=list_price_q,
        list_price_display=list_price_display,
        discount_label=discount_label,
    )


def _product_gtin(product: Product) -> str:
    metadata = product.metadata if isinstance(product.metadata, dict) else {}
    social = metadata.get("social")
    return str(social.get("gtin") or "") if isinstance(social, dict) else ""


def _kits_without_box(skus: list[str]) -> set[str]:
    """Caixas presente da grade cuja caixa física acabou (dono, 24/09).

    A caixa (componente com ``metadata['kit_packaging']``) é estoque limitado e
    restringe a venda do kit. Sem ela, o tile fica inerte com "Sem caixa" — o
    operador sabe o que falta, e não procura pão que está na vitrine. Só a
    caixa RASTREADA conta (com saldo, mesmo zero); a mesma leitura em lote do
    selo de esgotado. Silencioso quando o stockman não responde.
    """
    if not skus:
        return set()
    try:
        from shopman.offerman.models import ProductComponent

        from shopman.shop.projections.catalog_context import availability_for_skus

        boxes = [
            (pc.parent.sku, pc.component.sku, pc.qty)
            for pc in ProductComponent.objects.filter(parent__sku__in=skus).select_related("parent", "component")
            if isinstance(pc.component.metadata, dict) and pc.component.metadata.get("kit_packaging") is True
        ]
        if not boxes:
            return set()
        avail = availability_for_skus(sorted({box for _, box, _ in boxes}), channel_ref=POS_CHANNEL_REF)
        without: set[str] = set()
        for kit_sku, box_sku, qty in boxes:
            raw = avail.get(box_sku)
            if raw and raw.get("is_tracked") and (raw.get("total_promisable") or 0) < qty:
                without.add(kit_sku)
        return without
    except Exception:
        logger.exception("pos_kit_box_lookup_failed")
        return set()


def _sold_out_skus(skus: list[str], *, target_date=None) -> set[str]:
    """SKUs esgotados no escopo do canal do PDV (o primeiro lado de ``_grid_stock``)."""
    return _grid_stock(skus, target_date=target_date)[0]


def _weighed_skus(skus: list[str]) -> set[str]:
    """Os SKUs vendidos por peso (``Product.unit == "kg"``), numa consulta."""
    if not skus:
        return set()
    return {
        sku for sku, unit in Product.objects.filter(sku__in=skus).values_list("sku", "unit")
        if weighed_sale.is_sold_by_weight(unit)
    }


def _running_low(shown: dict[str, int | None]) -> set[str]:
    """Os SKUs da grade que estão ACABANDO, medidos sobre o número que o tile mostra."""
    from shopman.shop.services.running_low import running_low_skus

    return running_low_skus({sku: left for sku, left in shown.items() if left})


def _batch_fields(batch: tuple[Decimal, datetime | None] | None, *, weighed: bool) -> dict:
    """Os dois campos do tile sobre o lote de hoje ainda não fechado (``POSProductProjection``).

    Vendido por peso não se conta em unidades: qualquer pronto na vitrine já
    atende o próximo cliente, e o lote só aparece com ela vazia.
    """
    if batch is None or (weighed and batch[0] > 0):
        return {"shelf_left": None, "batch_ready_at": ""}
    return {"shelf_left": int(batch[0]), "batch_ready_at": batch[1].isoformat() if batch[1] else ""}


def _grid_stock(
    skus: list[str], *, target_date=None,
) -> tuple[set[str], dict[str, int], dict[str, tuple[Decimal, datetime | None]]]:
    """O estoque da grade numa leitura só: ``(esgotados, unidades que restam, lote de hoje)``.

    SKUs esgotados no escopo do canal do PDV — a MESMA leitura em lote que o
    storefront usa (``catalog_context.availability_for_skus`` → stockman), uma
    query para a grade inteira. Silencioso quando o stockman não responde: a
    grade do balcão nunca quebra por causa de um selo.

    As unidades que restam (#2610) saem da MESMA resposta: o teto do que a casa
    promete, só quando há pronto na prateleira (``available``/``low_stock``). O
    item que só tem a fornada de mais tarde (``planned_ok``) não entra: "Restam 12"
    de um pão que ainda não saiu mentiria ao balcão.

    O lote de hoje ainda não fechado (DEV-2026-1673) sai da mesma leitura: o que
    está pronto é ``available`` e o que está por sair é ``breakdown``. Só para
    esses SKUs a grade pergunta a HORA, e em bloco (``lot_ready_instants``, a
    mesma da ficha da loja): o número de consultas não depende de quantos itens
    há, e sem lote aberto não há consulta nenhuma. ``(pronto na vitrine, instante
    do lote)``; sem hora à frente o instante é ``None``. Vitrine vazia com lote
    aberto não tem "Restam": o teto dela é o do lote, que ainda não saiu.

    ``target_date`` pergunta por OUTRO dia (a encomenda para amanhã): a mesma
    régua por data da reserva que o salvamento usa (``stock_on_dates``).
    """
    if not skus:
        return set(), {}, {}
    try:
        from shopman.shop.projections.catalog_context import (
            availability_for_skus,
            basic_availability,
        )

        avail_map = availability_for_skus(skus, channel_ref=POS_CHANNEL_REF, target_date=target_date)
        sold_out: set[str] = set()
        units_left: dict[str, int] = {}
        shelf: dict[str, Decimal] = {}
        for sku in skus:
            raw = avail_map.get(sku)
            # SKU sem rastreio de estoque não é esgotado: o zero dele é ausência
            # de dado, não vitrine vazia — o selo só afirma o que o stockman mede.
            if not raw or not raw.get("is_tracked"):
                continue
            resolved = basic_availability(
                raw, is_sellable=True, low_stock_threshold=Decimal("0"),
            )
            if resolved.status == "unavailable":
                sold_out.add(sku)
                continue
            breakdown = raw.get("breakdown") or {}
            if target_date is None and (breakdown.get("in_production") or 0) + (breakdown.get("planned") or 0) > 0:
                shelf[sku] = Decimal(str(raw.get("available") or 0))
                if shelf[sku] < 1:
                    continue
            if resolved.status in ("available", "low_stock") and resolved.available_qty is not None:
                units_left[sku] = int(resolved.available_qty)
        return sold_out, units_left, _batch_hours(shelf)
    except Exception:
        logger.exception("pos_sold_out_lookup_failed")
        return set(), {}, {}


def _batch_hours(shelf: dict[str, Decimal]) -> dict[str, tuple[Decimal, datetime | None]]:
    """Junta ao pronto de cada SKU com lote aberto a hora do lote, ou ``None`` sem hora à frente.

    A hora que não se consegue ler também é ``None``: o lote segue por sair, e o tile diz isso.
    """
    if not shelf:
        return {}
    hours: dict[str, datetime] = {}
    try:
        from shopman.shop.projections.ready_promise import lot_ready_instants

        hours = lot_ready_instants(list(shelf))
    except Exception:
        logger.exception("pos_batch_hours_failed")
    return {sku: (ready, hours.get(sku)) for sku, ready in shelf.items()}


def _operator_first_names(usernames: set[str]) -> dict[str, str]:
    """O primeiro nome de cada operador, numa consulta só (o quadro inteiro)."""
    if not usernames:
        return {}
    from django.contrib.auth import get_user_model

    return {
        username: (first_name or "").strip() or username
        for username, first_name in get_user_model().objects.filter(username__in=usernames)
        .values_list("username", "first_name")
    }


def _tab_projection(
    *,
    ref: str,
    session: Session | None,
    display_ref: str = "",
    kitchen_ready: bool = False,
    opener_names: dict[str, str] | None = None,
) -> POSTabProjection:
    from shopman.shop.services.pos_sales_mode import sales_mode

    display_ref = display_ref or _display_ref(ref)
    if session is None:
        return POSTabProjection(
            ref=ref,
            display_ref=display_ref,
            session_key="",
            state="empty",
            status_label="Livre",
            status_class="badge-neutral",
            customer_name="",
            customer_phone="",
            item_count=0,
            line_count=0,
            total_display="R$ 0,00",
            last_touched_display="",
            items_preview="",
        )

    data = session.data or {}
    customer = data.get("customer") or {}
    items = session.items or []
    last_touched = _parse_dt(data.get("last_touched_at"), fallback=session.opened_at)
    # Uma peça pesada é UM item no contador (0,312 kg não é "0 itens"), e o
    # valor dela é peso × preço do quilo sem truncar o peso.
    item_count = sum(_qty_int(item.get("qty", 1)) or 1 for item in items)
    # As linhas gravadas já são o preço do motor: o ``ManualDiscountModifier``
    # rateou o desconto manual de pedido no ``unit_price_q`` de cada uma na
    # gravação. Subtrair ``manual_discount.discount_q`` de novo tirava o
    # desconto duas vezes, e o card prometia menos do que o fechamento cobra
    # (#3245).
    total_q = sum(
        monetary_mult(Decimal(str(weighed_sale.qty_number(item.get("qty", 1)))), int(item.get("unit_price_q", 0)))
        for item in items
    )

    return POSTabProjection(
        ref=ref,
        display_ref=display_ref,
        session_key=session.session_key,
        state="in_use",
        status_label="Em uso",
        status_class="badge-warning",
        customer_name=str(customer.get("name") or ""),
        customer_phone=str(customer.get("phone") or ""),
        item_count=item_count,
        line_count=len(items),
        total_display=f"R$ {format_money(max(0, total_q))}",
        last_touched_display=_format_time(last_touched),
        items_preview=_items_preview(items),
        fired=bool(data.get("fired_lines")),
        sales_mode=sales_mode(data),
        opened_at_display=_format_time(session.opened_at) if session.opened_at else "",
        opened_by_display=_opened_by_display(data, opener_names),
        seating_spot_ref=str(data.get("seating_spot_ref") or ""),
        kitchen_ready=kitchen_ready,
    )


def _opened_by_display(data: dict, opener_names: dict[str, str] | None) -> str:
    username = str(data.get("pos_opened_by") or "").strip()
    if not username:
        return ""
    return (opener_names or {}).get(username) or username


def _parse_dt(value, *, fallback):
    if not value:
        return fallback
    from django.utils.dateparse import parse_datetime

    parsed = parse_datetime(str(value))
    if parsed is None:
        return fallback
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def _format_time(value) -> str:
    return format_clock(value)


def _qty_int(value) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        # silêncio-deliberado: quantidade fracionada ou torta conta 1 no resumo da comanda; o total vem das linhas
        return 1


def _items_preview(items: list[dict]) -> str:
    preview = []
    for item in items[:2]:
        name = str(item.get("name") or item.get("sku") or "").strip()
        if not name:
            continue
        weighed = (item.get("meta") or {}).get("weighed")
        if isinstance(weighed, dict) and weighed.get("weight_g"):
            preview.append(f"{weighed_sale.kg_display(_int_q(weighed['weight_g']))} {name}")
            continue
        preview.append(f"{_qty_int(item.get('qty', 1))}x {name}")
    if len(items) > 2:
        preview.append(f"+{len(items) - 2}")
    return " · ".join(preview)


def _tab_haystack(tab: POSTabProjection, session: Session | None) -> str:
    item_parts = []
    if session is not None:
        for item in session.items or []:
            item_parts.extend([str(item.get("sku") or ""), str(item.get("name") or "")])
    return _norm(
        " ".join([
            tab.ref,
            tab.display_ref,
            tab.customer_name,
            tab.customer_phone,
            tab.items_preview,
            *item_parts,
        ])
    )


def _display_ref(ref: str) -> str:
    value = str(ref or "").strip()
    if value.isdigit():
        return value.lstrip("0") or "0"
    return value


def _norm(value: str) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _delivery_minimum_q() -> int:
    """Resolve the POS-visible delivery minimum from the unified policy source
    (``shop.defaults.rules.delivery_minimum_q``; ``0`` = no minimum)."""
    try:
        from shopman.shop.projections.cart import shop_rule_q

        return shop_rule_q("delivery_minimum_q")
    except Exception:
        # O pedido mínimo da entrega que a loja configurou deixa de valer no PDV.
        logger.warning("pos_delivery_minimum_lookup_failed", exc_info=True)
        return 0


def _discount_approval_threshold_q() -> int:
    """Teto de aprovação do desconto, lido de quem o aplica.

    A projection ANUNCIA a política; quem a aplica é o gate do orquestrador
    (``shop.services.pos.discount_approval_threshold_q``). Ler de lá é o que
    garante que o número mostrado na tela é o mesmo que decide o PIN — quando
    esta função tinha leitura própria, o Admin mudava um e o balcão obedecia o
    outro.
    """
    from shopman.shop.services.pos import discount_approval_threshold_q

    return discount_approval_threshold_q()


def _pos_fiscal_toggle_enabled() -> bool:
    """A loja OFERECE emissão de NFC-e no PDV? Flag de negócio por estabelecimento,
    editável no Admin em ``Shop.defaults['pos']['fiscal_toggle']``.

    Lê de quem é dono da pergunta (``shop.services.pos.fiscal_toggle_enabled``),
    pelo mesmo motivo do teto de desconto logo acima: o deploy check
    ``SHOPMAN_W003`` também pergunta isso, e duas leituras do mesmo dict acabam
    discordando. Combina com o adapter pronto para liberar o toggle 'Nota fiscal'.
    """
    from shopman.shop.services.pos import fiscal_toggle_enabled

    return fiscal_toggle_enabled()


def _receipt_requests_emission() -> bool:
    """Pedir o comprovante (papel/e-mail) emite a NFC-e? Quem responde é o resolver da env."""
    from shopman.shop.services.fiscal import receipt_request_emits

    return receipt_request_emits()


def _supports_fiscal_document() -> bool:
    """O toggle 'Nota fiscal' deve aparecer no PDV? Adapter fiscal configurado E flag da
    loja ligado. Sem adapter OU flag desligado → recurso não aparece."""
    return bool(getattr(settings, "SHOPMAN_FISCAL_ADAPTER", None)) and _pos_fiscal_toggle_enabled()


def _fiscal_runtime() -> tuple[str, str, str]:
    """Return a compact fiscal health tuple for the POS terminal bar."""
    adapter_path = getattr(settings, "SHOPMAN_FISCAL_ADAPTER", None)
    if not adapter_path:
        # A dica chega crua à tela do operador: sem jargão de infraestrutura.
        return ("warning", "Fiscal", "emissão fiscal não configurada")

    if "fiscal_focusnfe.FocusNFeBackend" in str(adapter_path):
        readiness = focus_nfe_readiness(mode="runtime")
        return (readiness.status, readiness.label, readiness.message)

    # Adapter fiscal desconhecido: informar, nunca quebrar a projection do POS.
    return ("warning", "Fiscal", "emissão fiscal sem verificação automática")


# ── Open-comanda read-model ──────────────────────────────────────────────
# The read shape the POS surface renders for an open Session (its lines,
# customer, fulfillment, payment intent, per-line discount). Semantic DATA only
# (_q cents, refs, booleans) — no copy/format/HTML. Sibling of POSTabProjection
# (the grid card): same comanda, the "open/edit" view vs the "card" view. POS
# write-side commands stay CQRS-pure (they return the mutated Session); the
# backstage views compose command + this query.


def _is_delivery_fee_item(item: dict) -> bool:
    return bool((item.get("meta") or {}).get("type") == "delivery_fee")


def _int_q(value) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        # Centavos gravados por nós e tortos: contam zero no desconto e no preço da linha.
        logger.warning("pos.amount_q_unreadable value=%r", value)
        return 0


def _tab_payload_line_discount(item: dict) -> dict | None:
    """O desconto manual da LINHA, para restaurar a comanda salva.

    ⚠️ O ``type`` viaja de volta. Sem ele, uma comanda salva com desconto de
    R$ 2,00 voltava do banco como 2% — o campo estava gravado, e era a projection
    que o deixava para trás.
    """
    manual = (item.get("meta") or {}).get("manual_discount") or {}
    value = manual.get("value")
    if not value:
        return None
    return {
        "value": value,
        "reason": manual.get("reason", "cortesia"),
        "type": str(manual.get("type") or "percent"),
    }


# Descontos AUTOMÁTICOS de pricing que os modifiers carimbam por linha em
# ``meta._disc`` (mecanismo ``_stamp_disc``). Manual fica de fora (já viaja em
# ``discount``); cupom/promoção de pedido é order-level, não selo de linha.
#: Descontos que o KERNEL aplicou sozinho — o operador não os escolheu e precisa
#: saber explicá-los ao cliente. ``promotion`` e ``coupon`` estavam de FORA, e é
#: por isso que o caso que originou este badge nunca o mostrou: o Batard a R$ 11,05
#: vem da promoção "Semana do Pão" (`type="promotion"`), não de desconto de lote.
#: O rótulo sempre esteve no dado (`meta._disc.label`); morria neste filtro.
#: ``manual`` fica fora de propósito: tem badge próprio, com o motivo digitado.
_AUTO_PRICING_DISCOUNT_TYPES = frozenset({
    "lot_discount", "happy_hour", "promotion", "coupon",
})


def _tab_payload_pricing_discount(item: dict) -> dict | None:
    """O desconto automático que venceu a linha (lote, happy hour, grupo).

    O kernel baixa ``unit_price_q`` e carimba tipo, valor por unidade e RÓTULO
    de cliente em ``meta._disc`` — mas o PDV não mostrava nada: o operador via
    R$ 11,05 num produto etiquetado R$ 13,00 sem saber dizer por quê (o caso
    Batard). ``percent`` sai do preço de lista carimbado (``meta._list_q``);
    zero quando o percentual não fecha limpo (a tela cai no valor em R$).
    """
    meta = item.get("meta") or {}
    disc = meta.get("_disc") or {}
    if disc.get("type") not in _AUTO_PRICING_DISCOUNT_TYPES:
        return None
    amount_q = _int_q(disc.get("amount_q"))
    if amount_q <= 0:
        return None
    list_q = _int_q(meta.get("_list_q"))
    percent = 0
    if list_q > 0 and (amount_q * 100) % list_q == 0:
        percent = amount_q * 100 // list_q
    return {
        "type": str(disc.get("type")),
        "label": str(disc.get("label") or "Desconto"),
        "amount_q": amount_q,
        "percent": percent,
    }


def _manual_discount_originals(session: Session) -> dict[str, int]:
    """Map ``line_id -> pre-discount unit price`` for manual per-line discounts.

    Sourced from ``session.pricing["discount"]["items"]``, which the
    DiscountModifier writes precisely because the item-level ``modifiers_applied``
    does NOT survive the session save (extra line fields are stripped on
    ``update_items``).

    A chave é a LINHA, não o SKU: o desconto manual é digitado numa linha (a
    cortesia é "este segundo chá", não "todo chá"), e duas linhas do mesmo
    produto podem ter descontos diferentes — ou uma ter e a outra não. Com o SKU
    por chave, o registro de uma sobrescrevia o da outra e o preço pré-desconto
    de uma linha voltava para a outra.
    """
    records = ((session.pricing or {}).get("discount") or {}).get("items") or []
    return {
        rec["line_id"]: int(rec["original_price_q"])
        for rec in records
        if rec.get("type") == "manual" and rec.get("line_id") and rec.get("original_price_q")
    }


def _tab_line_display_price_q(item: dict, manual_originals: dict[str, int]) -> int:
    """Pre-discount unit price for display AND for restore.

    When a manual per-line discount won, the DiscountModifier baked the discounted
    price into ``unit_price_q``. The cart reloads the PRE-discount price plus the
    discount descriptor, so re-sending applies the discount ONCE — reading back the
    baked price while re-sending the descriptor double-applies it (bug B1-3). The
    original comes from ``session.pricing`` (see ``_manual_discount_originals``),
    never from the item's ``modifiers_applied`` (stripped on save)."""
    manual = (item.get("meta") or {}).get("manual_discount") or {}
    if manual.get("value"):
        original = manual_originals.get(item.get("line_id", ""))
        if original:
            return int(original)
    return int(item.get("unit_price_q", 0))


def _tab_line_list_price_q(item: dict, manual_originals: dict[str, int]) -> int:
    """Preço de ETIQUETA da linha, por unidade, antes de qualquer desconto.

    Não confundir com ``price_q``: aquele é o número de RESTAURAÇÃO (pré-desconto
    manual, para o carrinho reenviar o descritor sem aplicá-lo duas vezes — bug
    B1-3) e, por acidente de história, era também o único número que a tela
    tinha para mostrar. Com desconto manual na linha, ``qty × price_q`` é o que
    o cliente NÃO paga.

    A etiqueta é a que o kernel carimbou (``meta._list_q``); sem carimbo, ela se
    reconstrói somando o desconto automático por unidade ao preço pré-manual —
    que é exatamente o que aquele desconto tirou.
    """
    stamped = _int_q((item.get("meta") or {}).get("_list_q"))
    if stamped > 0:
        return stamped
    pre_manual = _tab_line_display_price_q(item, manual_originals)
    auto = _tab_payload_pricing_discount(item) or {}
    return pre_manual + _int_q(auto.get("amount_q"))


def _tab_line_price_fields(item: dict, manual_originals: dict[str, int]) -> dict:
    """O que a linha COBRA, depois que o kernel decidiu os descontos.

    Vai na comanda aberta e no eco de cada gravação (:func:`tab_line_prices`): o
    desconto manual muda o preço no servidor, e a tela que só relesse estes
    números ao reabrir a comanda mostraria o total velho até um recarregar.
    """
    qty = weighed_sale.qty_number(item.get("qty", 1))
    charged_q = _int_q(item.get("unit_price_q", 0))
    fields = {
        "pricing_discount": _tab_payload_pricing_discount(item),
        "list_price_q": _tab_line_list_price_q(item, manual_originals),
        "charged_price_q": charged_q,
        "manual_discount_discarded": _manual_discount_discarded(item),
    }
    # Só a linha partida pelo rateio tem o total do grupo diferente de
    # ``qty × unitário`` (#3327). Fora dela, os dois campos seriam redundância e
    # mudariam um contrato que já tem consumidores.
    line_total_q = _int_q(item.get("line_total_q")) or monetary_mult(Decimal(str(qty)), charged_q)
    if line_total_q != monetary_mult(Decimal(str(qty)), charged_q):
        fields["line_total_q"] = line_total_q
        fields["priced_qty"] = qty
    return fields


def _manual_discount_discarded(item: dict) -> bool:
    """O desconto que o operador deu nesta linha foi DESCARTADO pelo motor?

    "Maior desconto ganha, um por item": um manual que não bate o automático da
    linha (Semana do Pão −15%, grupo, Xepa) não vale, e o motor deixa na linha o
    carimbo do vencedor (``meta._disc``). Quem diz é o motor, não a tela: a tela
    já fez essa conta por conta própria e errou (R$ 2,50 numa Tabatière com −15%
    ganha, e o operador ouvia que não).
    """
    meta = item.get("meta") or {}
    manual = meta.get("manual_discount") or {}
    if not manual.get("value"):
        return False
    return (meta.get("_disc") or {}).get("type") != "manual"


def tab_line_prices(session: Session) -> dict[str, dict]:
    """``line_id -> preço cobrado`` da comanda recém-gravada, para o eco do salvar.

    Sem consulta: lê só ``session.items`` e ``session.pricing``.
    """
    from shopman.shop.discount_spread import merged_for_display

    manual_originals = _manual_discount_originals(session)
    # O eco do salvar fala a língua da tela: a linha partida volta inteira
    # (#3327), com o total do grupo, e a parte não vira uma segunda linha.
    return {
        item["line_id"]: _tab_line_price_fields(item, manual_originals)
        for item in merged_for_display(session.items or [])
        if item.get("line_id") and not _is_delivery_fee_item(item)
    }


def review_line_prices(priced_lines) -> dict[str, dict]:
    """``line_id -> preço cobrado`` segundo a revisão.

    Mesmo formato do eco do salvar (:func:`tab_line_prices`): as linhas que a
    revisão devolve (``PosSaleReview.priced_lines``) já têm o feitio da linha da
    comanda, e o desconto manual já foi decidido contra o automático ali. Sem
    comanda ou com ela, vêm todas, inclusive ao remover o último desconto.
    """
    return {
        line["line_id"]: _tab_line_price_fields(line, {})
        for line in (priced_lines or ())
        if line.get("line_id")
    }


def _tab_payload_weighed(item: dict) -> dict | None:
    weighed = (item.get("meta") or {}).get("weighed")
    if not isinstance(weighed, dict) or weighed.get("entry") not in ("label", "weight"):
        return None
    payload = {"entry": weighed["entry"], "weight_g": _int_q(weighed.get("weight_g"))}
    if weighed.get("label_q") is not None:
        payload["label_q"] = _int_q(weighed.get("label_q"))
    return payload


def _tab_payload_payment_tenders(payment: dict) -> list[dict]:
    tenders = payment.get("tenders")
    if not isinstance(tenders, list) or not tenders:
        return []
    method = str(payment.get("method") or "").strip().lower()
    if method == "mixed" or len(tenders) > 1:
        return tenders
    return []


def _transferred_from_view(data: dict) -> dict | None:
    origin = data.get("transferred_from") or {}
    display = str(origin.get("tab_display") or origin.get("tab_ref") or "").strip()
    if not display:
        return None
    shown = f"#{display}" if display.isdigit() else display
    return {"tab_display": display, "label": f"Transf. da {shown}", "title": f"Transferida da comanda {shown}"}


def build_open_tab(session: Session) -> dict:
    """Read-model of an open POS comanda, rendered by the POS surface.

    The stored ``tab_ref``/``tab_display`` are already normalized at open time,
    so they are read back verbatim (no re-normalization).
    """
    from shopman.shop.discount_spread import merged_for_display
    from shopman.shop.services.pos_intent import pos_session_revision
    from shopman.shop.services.pos_sales_mode import sales_mode

    data = session.data or {}
    customer = data.get("customer") or {}
    payment = data.get("payment") or {}
    fiscal = data.get("fiscal") or {}
    receipt = data.get("receipt") or {}
    discount = data.get("manual_discount") or {}
    tab_ref = str(data.get("tab_ref") or session.handle_ref or "")
    tab_display = str(data.get("tab_display") or "") or _display_ref(tab_ref)
    # A comanda virtual da edição de encomenda (``pos_edit_session``): a tela
    # entra em modo edição por esta chave, e o nome dela é o do pedido.
    edit_of = str(((data.get("pos_edit") or {}).get("order_ref")) or "")
    if edit_of:
        tab_display = f"Encomenda {edit_of}"
    fired_lines = set(data.get("fired_lines") or [])
    fired_qty = {str(k): weighed_sale.qty_number(v) for k, v in (data.get("fired_qty") or {}).items()}
    kitchen_by_line = _kitchen_status_by_line(session.session_key)
    tickets_by_line = _kitchen_tickets_by_line(session.session_key)
    manual_originals = _manual_discount_originals(session)
    items = [
        {
            "line_id": item.get("line_id", ""),
            "sku": item["sku"],
            "name": item.get("name", item["sku"]),
            "price_q": _tab_line_display_price_q(item, manual_originals),
            "qty": weighed_sale.qty_number(item.get("qty", 1)),
            # A linha pesada volta com o que o operador digitou (etiqueta ou
            # peso): é isso que o PDV reenvia no próximo save, e o servidor
            # recalcula o peso pelo catálogo. Ausente na venda por unidade.
            "weighed": _tab_payload_weighed(item),
            "notes": (item.get("meta") or {}).get("notes", ""),
            # Escolhas no produto da linha (sabor, adicionais), sem o insumo:
            # o PDV guarda e reenvia no próximo save; o servidor só lê group/ref.
            "options": product_options.public_line_options(product_options.line_options(item)),
            "fired": item.get("line_id", "") in fired_lines,
            # QUANTAS unidades desta linha foram para a cozinha. O booleano acima
            # já responde "foi?" (a linha vai inteira, não existe meia-linha), e
            # este número responde a OUTRA pergunta: a linha enviada encolheu
            # depois? Reduzir de 3 para 2 algo que a cozinha já está fazendo é a
            # sobra que o balcão precisa ver antes de fechar a venda.
            "fired_qty": fired_qty.get(item.get("line_id", ""), 0),
            "kitchen_status": kitchen_by_line.get(item.get("line_id", ""), ""),
            # Os tickets desta linha, para o card da cozinha que o toque abre.
            "kitchen_tickets": tickets_by_line.get(item.get("line_id", ""), []),
            "discount": _tab_payload_line_discount(item),
            **_tab_line_price_fields(item, manual_originals),
            # Quem lançou e quem editou (``pos_intent.stamp_line_authorship``).
            "authorship": (item.get("meta") or {}).get("pos_authorship") or None,
        }
        # A linha partida pelo rateio do desconto fixo é uma compra só (#3327):
        # a origem volta com a quantidade e o total do grupo, e a parte não
        # aparece como um segundo Croissant na tela do operador.
        for item in merged_for_display(session.items or [])
        if not _is_delivery_fee_item(item)
    ]

    return {
        "session_key": session.session_key,
        "tab_session_key": session.session_key,
        "revision": pos_session_revision(session),
        "tab_ref": tab_ref,
        "tab_display": tab_display,
        # O número da comanda como o balcão fala ("1007"), para a barra mostrar
        # "Mesa 6" grande e "#1007" pequeno quando a comanda foi renomeada.
        "tab_number": str(data.get("tab_number") or "") or _display_ref(tab_ref),
        "opened_at_display": _format_time(session.opened_at) if session.opened_at else "",
        # A mesa do Salão vinculada (opcional; ``set_pos_tab_seating``).
        "seating_spot_ref": str(data.get("seating_spot_ref") or ""),
        # O RASTRO (dono, T1=1): a comanda que nasceu de uma transferência mostra o selo
        # "Transf. da #13" (o texto inteiro, "Transferida da comanda #13", na dica).
        "transferred_from": _transferred_from_view(data),
        "edit_of": edit_of,
        "items": items,
        "customer_phone": customer.get("phone", ""),
        "customer_name": customer.get("name", ""),
        "customer_ref": customer.get("ref", data.get("customer_ref", "")),
        "price_tier": customer.get("price_tier", ""),
        "customer_tax_id": customer.get("tax_id", ""),
        "customer_email": customer.get("email", ""),
        "sales_mode": sales_mode(data),
        "fulfillment_type": data.get("fulfillment_type") or ("" if (data.get("pos") or {}).get("sales_mode") == "order" else "pickup"),
        "delivery_address": data.get("delivery_address", ""),
        "delivery_address_structured": data.get("delivery_address_structured", {}),
        "delivery_date": data.get("delivery_date", ""),
        "delivery_time_slot": data.get("delivery_time_slot", ""),
        # Retomar a comanda devolve a EXCEÇÃO que o operador tinha combinado
        # (`None` = sem exceção); a taxa em si a review resolve de novo, pelo
        # endereço — e ela pode ter mudado desde que o rascunho foi salvo.
        "delivery_fee_override_q": data.get("delivery_fee_override_q"),
        "order_notes": data.get("order_notes", ""),
        # Comer aqui ou levar, no balcão (#3193). Vazio = a comanda ainda não disse.
        "counter_service": str((data.get("pos") or {}).get("counter_service") or ""),
        "payment_method": payment.get("method", "cash"),
        "payment_collection": payment.get("collection", "terminal"),
        "payment_tenders": _tab_payload_payment_tenders(payment),
        "tendered_q": "",
        "client_request_id": data.get("client_request_id", (data.get("pos") or {}).get("client_request_id", "")),
        # A comanda retomada devolve o CPF PEDIDO, não um toggle: é ele que faz
        # a nota sair identificada.
        "fiscal_tax_id": str(fiscal.get("tax_id") or ""),
        "receipt_channels": list(receipt.get("channels") or []),
        "receipt_email": receipt.get("email", ""),
        "discount_type": discount.get("type", "percent"),
        "discount_value": str(discount.get("value", "")) if discount.get("value") else "",
        "discount_reason": discount.get("reason", "cortesia"),
        "coupon_code": str(data.get("coupon_code") or ""),
    }


def customer_history_summary(customer_ref: str, *, limit: int = 5) -> dict:
    """Return compact consumption memory for POS lookup surfaces."""
    if not customer_ref:
        return {}
    try:
        from shopman.orderman.services import CustomerOrderHistoryService

        stats = CustomerOrderHistoryService.get_customer_stats(customer_ref)
        recent = CustomerOrderHistoryService.list_customer_orders(customer_ref, limit=limit)
    except Exception:
        logger.exception("pos_customer_history_failed customer_ref=%s", customer_ref)
        return {}

    favorite = ""
    favorite_item: dict = {}
    last_order_items: list[dict] = []
    counts: dict[str, tuple[str, float, int]] = {}
    if recent:
        for item in recent[0].items or []:
            sku = str(item.get("sku") or "")
            if not sku or sku == "__DELIVERY_FEE__":
                continue
            try:
                qty = int(item.get("qty") or 1)
            except (TypeError, ValueError):
                qty = 1
            last_order_items.append({
                "sku": sku,
                "name": str(item.get("name") or sku),
                "qty": max(1, qty),
                "unit_price_q": _int_q(item.get("unit_price_q") or item.get("price_q") or item.get("unit_price") or 0),
            })
    for order in recent:
        for item in order.items or []:
            sku = str(item.get("sku") or "")
            if not sku or sku == "__DELIVERY_FEE__":
                continue
            name = str(item.get("name") or sku)
            try:
                qty = float(item.get("qty") or 1)
            except (TypeError, ValueError):
                qty = 1
            unit_price_q = _int_q(item.get("unit_price_q") or item.get("price_q") or item.get("unit_price") or 0)
            prev_name, prev_qty, prev_price_q = counts.get(sku, (name, 0, unit_price_q))
            counts[sku] = (prev_name or name, prev_qty + qty, prev_price_q or unit_price_q)
    if counts:
        fav_sku, fav_row = max(counts.items(), key=lambda row: row[1][1])
        favorite = fav_row[0]
        favorite_item = {
            "sku": fav_sku,
            "name": fav_row[0],
            "qty": 1,
            "unit_price_q": fav_row[2],
        }

    return {
        "total_orders": stats.total_orders,
        "total_spent_q": stats.total_spent_q,
        "average_order_q": stats.average_order_q,
        "last_order_at": stats.last_order_at,
        "favorite_product": favorite,
        "favorite_item": favorite_item,
        "last_order_items": last_order_items[:8],
    }


def _pos_sold_out_on(day) -> tuple[list[str], list[str]]:
    """A grade do PDV numa data de encomenda: ``(sem saldo, sem lote planejado)``.

    Beta test de 05/11/2026 (PDV2-04). A grade só sabia o esgotado de HOJE: na
    encomenda para amanhã, o pão que acabou hoje não entrava, e o que a grade
    deixava entrar o salvamento recusava ("não tem saldo para 07/11"). A grade
    passa a ler a mesma régua por data do salvamento.

    A régua do Stockman responde "zero" por dois motivos que a tela precisa
    separar (WP-E3, P1-1): o lote planejado da data acabou (plano esgotado: o
    item segue bloqueado, e acima do plano só o gerente libera, WP-E2), ou a
    data ainda não tem lote planejado do item (sem plano). Com a data a dez
    dias, o plano do seed já tinha terminado e trinta e cinco pães da casa
    apareciam "Sem saldo". Sem plano a encomenda entra como pedido à Produção
    (dono, D2): o item sai do bloqueio e vem na segunda lista.
    """
    from shopman.offerman.models import ListingItem

    skus = list(
        ListingItem.objects.filter(
            listing__ref=POS_CHANNEL_REF, is_published=True, is_sellable=True,
        ).values_list("product__sku", flat=True).distinct()
    )
    sold_out = _sold_out_skus(skus, target_date=day)
    unplanned = _unplanned_skus(sorted(sold_out), day)
    return sorted(sold_out - unplanned), sorted(unplanned)


def _unplanned_skus(skus: list[str], day) -> set[str]:
    """Dos ``skus`` sem saldo em ``day``, os que viram pedido à Produção.

    A régua é do orquestrador (``stock.unplanned_on``): produzido aqui em lote e
    ainda sem lote planejado PARA a data. Silencioso quando a leitura falha: o item
    fica como estava (sem saldo), e o salvamento confere de qualquer jeito.
    """
    if not skus or day is None:
        return set()
    try:
        from shopman.shop.services import stock as stock_service

        return stock_service.unplanned_on(skus, day)
    except Exception:
        logger.exception("pos_unplanned_lookup_failed")
        return set()


def build_pos_schedule(*, delivery_date: str = "", skus: list[str] | None = None) -> dict:
    """O "quando" do pedido, para a tela poder PERGUNTAR em vez de adivinhar.

    A review responde isso no checkout, mas o agendamento acontece na ABERTURA do
    atendimento — o operador está no telefone com o cliente e ainda nem lançou
    tudo. Ficar sem resposta até a tela de pagamento é o que empurrava a data
    para o fim do fluxo, onde ela nunca deveria ter morado.

    Devolve as datas que a casa realmente opera (pula fechado e feriado, com o
    teto de ``max_preorder_days``) e as janelas do dia escolhido, cada uma já
    anotada com a prontidão DESTE carrinho.
    """
    from datetime import date as _date

    from shopman.shop.services import business_calendar, fulfillment_window

    today = _delivery_today()
    max_preorder_days, _closed = _preorder_days()

    raw = str(delivery_date or "").strip()
    try:
        day = _date.fromisoformat(raw) if raw else today
    except ValueError:
        day = today

    # Com o canal, o horário de hoje não começa antes da promessa do lote aberto (#5417).
    context = fulfillment_window.annotate(day, list(skus or []), channel_ref=POS_CHANNEL_REF)
    sold_out, unplanned = _pos_sold_out_on(day) if day != today else ([], [])
    dates = business_calendar.available_dates(
        max_count=max_preorder_days + 1, horizon_days=max_preorder_days
    )
    return {
        "today": today.isoformat(),
        "date": day.isoformat(),
        "max_preorder_days": max_preorder_days,
        # As datas OPERANTES, não um intervalo cru: um seletor que oferece o
        # domingo em que a casa não abre é uma promessa que o calendário já sabia
        # que era falsa.
        "available_dates": [d.isoformat() for d in dates],
        "windows": list(context["windows"]),
        "earliest_window_ref": context["earliest_ref"],
        # O gargalo por extenso, para a tela dizer o PORQUÊ uma vez só no topo em
        # vez de repetir a mesma frase em dez janelas apagadas.
        "ready_at": context["ready_at"],
        "bottleneck_name": context["bottleneck_name"],
        # Qual grade veio: HOJE fala em janela ("14:00 às 14:30"), encomenda fala
        # em turno ("a partir das 12h"). A tela usa para escolher a palavra.
        "grid": context["grid"],
        "is_today": context["is_today"],
        # Não deu para apurar a prontidão: a tela NÃO pode tratar isso como
        # "sem restrição" — todas as janelas voltam desabilitadas.
        "readiness_unavailable": bool(context.get("readiness_unavailable")),
        # Outro dia: o que a grade NÃO deixa entrar naquela data (a régua da
        # reserva), e o que entra como pedido à Produção porque a data ainda não
        # tem lote planejado dele (WP-E3, D2). Hoje a grade já sabe pelo selo do
        # próprio catálogo.
        "sold_out_skus": sold_out,
        "unplanned_skus": unplanned,
        # Outro dia: o LASTRO de cada SKU do carrinho na data (WP-E2, D-041), a
        # lote planejado e o que dele está sem encomenda. A linha diz "22 planejadas para
        # 17/11", e o pedido acima do que o lote ainda tem sem encomenda pede o
        # gerente. O PDV mostra o que o servidor apura; a sobra de hoje não conta.
        # O SKU do carrinho sem lote planejado na data vem com os dois zeros: a
        # linha diz que vira pedido à Produção (WP-E3), e nada pede o gerente.
        "plan_by_sku": _pos_plan_by_sku(skus, day, unplanned=set(unplanned)) if day != today else {},
    }


def _pos_plan_by_sku(skus: list[str] | None, day, *, unplanned: set[str] | frozenset[str] = frozenset()) -> dict[str, dict]:
    from shopman.shop.services import stock as stock_service

    backing = stock_service.plan_backing_on(list(skus or ()), day, channel_ref=POS_CHANNEL_REF)
    plan = {
        sku: {"planned_qty": _plan_qty(info["planned_qty"]), "unclaimed_qty": _plan_qty(info["unclaimed_qty"])}
        for sku, info in backing.items()
    }
    for sku in dict.fromkeys(skus or ()):
        if sku in unplanned and sku not in plan:
            plan[sku] = {"planned_qty": 0, "unclaimed_qty": 0}
    return plan


def _plan_qty(value) -> int | float:
    number = Decimal(str(value))
    return int(number) if number == number.to_integral_value() else float(number)


def _recent_moment_display(moment) -> str:
    """``14:10`` hoje; ``27/09 14:10`` em outro dia (a lista alcança dias atrás)."""
    local = timezone.localtime(moment)
    if local.date() == timezone.localdate():
        return format_clock(local)
    return format_local(local, "%d/%m {clock}")


def _recent_handoff_display(order) -> str:
    """A saída da encomenda registrada em outro dia: "Retirada hoje às 14:10".

    Só quando a saída caiu em dia diferente do registro — na venda de balcão (ou
    na encomenda do mesmo dia) o horário do registro já diz tudo.
    """
    from shopman.shop.services.order_helpers import get_fulfillment_type

    left_at = order.dispatched_at or order.completed_at
    if not left_at:
        return ""
    local = timezone.localtime(left_at)
    if local.date() == timezone.localtime(order.created_at).date():
        return ""
    day = "hoje" if local.date() == timezone.localdate() else local.strftime("%d/%m")
    verb = "Saiu para entrega" if get_fulfillment_type(order) == "delivery" else "Retirada"
    return f"{verb} {day} às {format_clock(local)}"


def _preorder_days() -> tuple[int, list]:
    from shopman.shop.projections import checkout_context

    return checkout_context.preorder_config()


_RECENT_POSITION_FORMAT = "%Y%m%dT%H%M%S%f"


def _recent_sale_position(order) -> str:
    """O lugar da venda na lista: o último momento e o pk, que se comparam como texto."""
    return f"{order.last_moment.astimezone(UTC):{_RECENT_POSITION_FORMAT}}-{order.pk:012d}"


def parse_recent_sale_position(position: str) -> tuple[datetime, int]:
    """O inverso de ``_recent_sale_position``; ``ValueError`` se não for uma posição da lista."""
    moment, _, pk = position.partition("-")
    return datetime.strptime(moment, _RECENT_POSITION_FORMAT).replace(tzinfo=UTC), int(pk)


def build_pos_recent_sales(*, limit: int = 20, actor_id: int | None = None, before: str = "") -> dict:
    """Últimas vendas do balcão, com o estado FISCAL de cada uma.

    A tela da venda não pode responder "a nota autorizou?" — a emissão é
    assíncrona e a confirmação some quando a próxima venda começa. Esta lista é
    a casa disso: status da NFC-e, reimpressão da DANFE, reenvio por e-mail e
    reprocessamento de falha, para qualquer venda recente, a qualquer hora.
    Reusa a MESMA projeção fiscal do gestor (``order_queue._fiscal_status``) —
    um estado, duas superfícies, zero divergência.

    "Recente" é a venda FISCAL, não só o registro: a encomenda paga há dias e
    retirada hoje é venda de hoje para a nota (``fiscal.fiscal_sale_day``, a
    régua da ``emission_waits_for_handoff``/``late_emission_days``, #1173). Por
    isso entra também o pedido cuja mercadoria SAIU dentro da janela (retirada
    concluída ou entrega despachada), e a lista se ordena pelo último desses
    momentos — senão a emissão avulsa da encomenda retirada hoje não teria onde
    ser pedida.

    A janela vem em páginas: ``has_more`` diz que há venda mais antiga, e ``before``
    (a ``position`` da última recebida) a traz. A posição não depende de quantas vendas
    entraram depois, então a página seguinte não repete nem pula.
    """
    from django.db.models import Q
    from django.db.models.functions import Coalesce, Greatest
    from shopman.orderman.models import Order

    from shopman.backstage.projections.order_queue import _fiscal_status
    from shopman.backstage.projections.pos_payment_delivery import build_pos_payment_delivery
    from shopman.backstage.services.orders import fiscal_revision
    from shopman.shop.services import fiscal as fiscal_service
    from shopman.shop.services import order_composition
    from shopman.shop.services.pos import recent_sale_cancellable

    since = timezone.now() - timezone.timedelta(hours=24)
    # A emissão avulsa pode valer por mais dias que a lista (Admin → PDV e
    # alertas): a lista alcança o prazo, senão a venda sumiria antes de vencer.
    late_days = fiscal_service.late_emission_days()
    if late_days:
        first_day = timezone.localdate() - timezone.timedelta(days=late_days)
        since = min(since, timezone.make_aware(timezone.datetime.combine(first_day, timezone.datetime.min.time())))
    orders = (
        Order.objects.filter(channel_ref=POS_CHANNEL_REF)
        .filter(Q(created_at__gte=since) | Q(dispatched_at__gte=since) | Q(completed_at__gte=since))
        .annotate(last_moment=Greatest(
            "created_at",
            Coalesce("dispatched_at", "created_at"),
            Coalesce("completed_at", "created_at"),
        ))
        .prefetch_related("items")
        .order_by("-last_moment", "-pk")
    )
    if before:
        moment, pk = parse_recent_sale_position(before)
        orders = orders.filter(Q(last_moment__lt=moment) | Q(last_moment=moment, pk__lt=pk))
    size = max(1, min(int(limit), 50))
    orders = list(orders[: size + 1])
    has_more = len(orders) > size
    orders = orders[:size]
    # A nota de cada venda, numa consulta: a pill, o número e as ações a leem.
    fiscal_service.prefetch_notes(orders)

    sales = []
    for order in orders:
        data = order.data or {}
        note = fiscal_service.note(order)
        fiscal_status, fiscal_label, fiscal_state, fiscal_links = _fiscal_status(order)
        payment = data.get("payment") or {}
        methods = [
            str(t.get("method") or "")
            for t in (payment.get("tenders") or [])
            if isinstance(t, dict) and t.get("amount_q")
        ] or [str(payment.get("method") or "")]
        receipt = data.get("receipt") or {}
        sales.append({
            "order_ref": order.ref,
            "position": _recent_sale_position(order),
            "status": str(order.status),
            "created_at_display": _recent_moment_display(order.created_at),
            # A saída da mercadoria da encomenda, quando é ela que traz o pedido
            # para a lista ("Retirada hoje às 14:10"); vazio na venda de balcão.
            "handoff_display": _recent_handoff_display(order),
            # O total que VALE (a encomenda editada tem ajuste), o mesmo da nota.
            "total_display": format_money(order_composition.effective_total_q(order)),
            "payment_label": " + ".join(payment_method_label(m) for m in methods if m),
            "customer_name": str((data.get("customer") or {}).get("name") or ""),
            "fiscal_status": fiscal_status,
            "fiscal_label": fiscal_label,
            # O MESMO vocabulário da resposta do fechamento e da pill do Gestor
            # (``fiscal_service.FISCAL_STATES``).
            "fiscal_state": fiscal_state,
            "fiscal_links": list(fiscal_links),
            "nfce_number": str(getattr(note, "number", "") or ""),
            "email_sent": bool(data.get("nfce_email_sent_at")),
            "receipt_email": str(receipt.get("email") or (data.get("customer") or {}).get("email") or ""),
            # As ações seguem o FATO (a nota), nunca o toggle do operador.
            "can_print_danfe": fiscal_service.has_note(order),
            "can_resend_email": fiscal_service.has_note(order),
            "can_requeue_fiscal": fiscal_status == "failed",
            # O que o reprocessar exige de quem o pede (``_intention_response``): o
            # que esta lista leu da nota e quem a leu. O mesmo par do Gestor.
            "fiscal_requeue": {"base_revision": fiscal_revision(order), "expected_actor_id": actor_id}
            if fiscal_status == "failed" else None,
            # Emissão avulsa: a regra da casa não emitiu, e o gerente pode mandar
            # emitir. O MESMO predicado que o endpoint impõe de novo, na trava.
            "can_emit_fiscal": not fiscal_service.issue_override_refusal(order, state=fiscal_state),
            # A correção sobrevive à saída da tela de resultado: a lista anuncia
            # o desfazer para a venda ainda DENTRO da janela — o mesmo predicado
            # que o cancel impõe (`recent_sale_cancellable`).
            "can_cancel": recent_sale_cancellable(order),
            "payment_delivery": build_pos_payment_delivery(order),
        })
    return {"sales": sales, "has_more": has_more}
