"""
Channel configuration — 8 aspectos + cascata + validação.

Configuração completa de um canal de venda. Cada aspecto responde a UMA pergunta.
Cascata: canal → loja → defaults.
"""

from __future__ import annotations

import copy
import logging
from dataclasses import asdict, dataclass, field
from functools import lru_cache

logger = logging.getLogger(__name__)

QUALITY_OK_GRADE_REFS = ("excellent", "standard")


class InstanceConfigurationError(RuntimeError):
    """Runtime configuration was not materialized in the database."""

#: Meta de tempo de cada etapa do pedido no Gestor, em minutos (decisão do dono,
#: 04/10/2026). O canal pode mudar qualquer uma em
#: ``fulfillment.stage_goal_minutes`` (``Channel.config`` ou ``Shop.defaults``); a
#: chave ausente herda daqui. O prazo do pedido NOVO não mora aqui: é o da
#: confirmação do canal (``confirmation``).
#:
#: - ``start``: iniciar o preparo, contado do aceite;
#: - ``station``: a estação terminar, contado do início do preparo;
#: - ``handoff``: o pronto esperar no balcão, contado do pronto;
#: - ``dispatch``: a entrega sair, contado da CHEGADA do pedido;
#: - ``courier_back``: o entregador voltar, contado da saída;
#: - ``settle``: acertar o dinheiro da entrega, contado da entrega.
STAGE_GOAL_DEFAULTS = {
    "start": 5,
    "station": 15,
    "handoff": 10,
    "dispatch": 30,
    "courier_back": 45,
    "settle": 15,
}


def quality_grade_refs_for_channel(
    channel_ref: str,
    *,
    sells_nonconforming: bool,
) -> tuple[str, ...] | None:
    """Resolve the non-relaxable remote quality boundary.

    ``sells_nonconforming`` is intentionally useful only at the local counter.
    Remote channels always fail closed to Ótimo/Normal, even if an inherited or
    stale JSON override tries to enable markdown stock. Deployments may rename
    their counter through ``SHOPMAN_POS_CHANNEL_REF``.
    """
    from django.conf import settings

    if sells_nonconforming and channel_ref == str(settings.SHOPMAN_POS_CHANNEL_REF):
        return None
    return QUALITY_OK_GRADE_REFS


@dataclass
class ChannelConfig:
    """
    Configuração completa de um canal de venda.

    confirmation  — como o pedido é aceito?
    payment       — como e quando o cliente paga?
    fulfillment   — quando criar fulfillment?
    stock         — comportamento de reserva de estoque
    notifications — por onde avisamos?
    pricing       — como o preço é definido? (internal/external)
    editing       — itens podem ser editados? (open/locked)
    rules         — quais validators/modifiers ativar?
    display       — como um canal `display` exibe, e de quem anuncia o preço

    Lead time de encomenda: ``stock.default_lead_time_hours`` é a antecedência
    mínima (em horas) exigida para REGISTRAR DEMANDA (encomenda para data sem
    fornada planejada) quando o produto não declara o próprio lead time em
    ``Product.metadata["lead_time_hours"]``. 0 (default) = sem exigência.
    Encomenda para data COM Quant planejado não passa por esse gate (a fornada
    já está planejada — o compromisso existe), e venda imediata de estoque
    físico de hoje nunca é bloqueada por lead time.

    Superfície é canal, e a ``commerce_policy`` diz até onde a interação comercial
    vai nela: ``order`` transaciona, ``display`` apenas exibe (menuboard, catálogo
    do Google, catálogo da Meta). Canal ``display`` não tem preço próprio — ele
    anuncia o preço do canal apontado por ``display.prices_from`` (ADR-018).
    """

    # ── 1. Confirmação ──

    @dataclass
    class Confirmation:
        mode: str = "immediate"
        # "immediate"    — auto-confirma na criação
        # "auto_confirm" — auto-confirma após timeout se operador não cancela
        # "auto_cancel"  — auto-CANCELA após timeout se operador não confirma
        # "manual"       — aguarda aprovação explícita, sem timeout
        timeout_minutes: int = 5  # para mode=auto_confirm ou auto_cancel
        preorder_timeout_minutes: int | None = None
        # Prazo da ENCOMENDA (data combinada posterior a hoje), em minutos de loja
        # aberta, para mode=auto_confirm ou auto_cancel. Quem pede para outro dia
        # não espera a resposta na tela, e a casa tem mais tempo para olhar a
        # produção (dono, 09/11/2026: 5 min no dia, 60 na encomenda). Sem chave,
        # a encomenda segue o ``timeout_minutes``.
        stale_new_alert_minutes: int = 0
        # Opt-in para mode=manual: após X minutos em NEW sem decisão do operador,
        # dispara OperatorAlert("stale_new_order"). 0 (default) desabilita.
        # Usado em canais marketplace (iFood) para escalar pedidos esquecidos.
        # Não vale no auto_cancel: lá o aviso sai a 1/3 do prazo do próprio pedido
        # (``lifecycle._schedule_stale_alert_before_deadline``), e o validate recusa.
        external_sla_minutes: int = 0
        # Prazo que o MARKETPLACE impõe para confirmar, contado da criação do pedido
        # lá. Não é timer nosso: vencido, quem cancela é o marketplace, e o pedido
        # some da fila sem a gente fazer nada. O card conta esse prazo para ele ficar
        # visível, em vez de ser conta de cabeça do operador. 0 = o canal não tem SLA
        # externo (todo canal da casa). iFood documenta 8 minutos para DELIVERY e
        # TAKEOUT; medido em 19/09/2026, cancelou seis pedidos a 8min10s da criação.
        concierge_verify_nudge_minutes: int = 10
        concierge_verify_handoff_minutes: int = 30
        # "Vou verificar" da Concierge (WP-05; dono, 16/11/2026: "Sim. Configurável via
        # admin."): a parte sem fato vira uma pergunta à equipe no sino do Gestor. Os
        # dois prazos contam só tempo de loja aberta (``business_calendar``). No
        # primeiro, a Concierge promete a resposta ao cliente e o cartão sobe a
        # urgente; no segundo, sem resposta, a conversa vai para a equipe. Vale o do
        # canal da Concierge (``whatsapp``) ou o de ``Shop.defaults``.
        concierge_handoff_escalate_minutes: int = 10
        concierge_handoff_return_minutes: int = 120
        # Conversa da Concierge com a equipe (handoff), em minutos de loja aberta (dono,
        # 24/11/2026: "X 10 min · Y 2 h (no horário da loja)", #3583). O primeiro: o
        # cliente escreveu e ninguém da equipe pegou o cartão no sino; o aviso vai também
        # ao bolso do dono (Web Push). O segundo: sem nenhuma atividade da equipe, a
        # conversa volta sozinha à Concierge, com nota no histórico. Atividade da equipe é
        # o cartão reconhecido ou resolvido: o Live Chat do provedor não chega aqui (D6).

        def acceptance_timeout_minutes(self, *, long_deadline: bool) -> int:
            """O prazo de aceite do pedido: o longo quando ninguém espera a resposta na hora.

            Prazo longo é o da encomenda para outro dia e o do pedido que chega com a
            casa fechada; o curto, o do pedido do dia feito com a casa aberta.
            """
            if long_deadline and self.preorder_timeout_minutes:
                return self.preorder_timeout_minutes
            return self.timeout_minutes

    # ── 2. Pagamento ──

    @dataclass
    class Payment:
        method: str | list[str] = "cash"
        # str or list[str]:
        # "cash"     — dinheiro no ato
        # "pix"      — PIX com QR code
        # "card"     — cartão via Stripe
        # "link"     — link de pagamento (pedido remoto anotado no balcão)
        # "credit"   — crédito na maquininha
        # "debit"    — débito na maquininha
        # "account"  — conta na casa (cliente com conta aberta)
        # "external" — já pago (marketplace)
        # ["pix", "card"] — múltiplos métodos (cliente escolhe)
        timing: str = "post_commit"
        # "post_commit" — initiate payment after order confirmed (default for remote)
        # "at_commit"   — initiate payment at commit time
        # "external"    — no digital payment (local counter / marketplace)
        # Janela para pagar a cobrança online (Pix e cartão da loja online), em
        # minutos. Vencida sem pagamento, o `payment.timeout` cancela o pedido e
        # devolve o estoque. O cartão respeita o piso de 30 min do Stripe.
        timeout_minutes: int = 10
        # Janela do LINK de pagamento (pedido remoto anotado no balcão), em
        # minutos, contada da venda. É o teto: o link vence em
        # ``min(agora + janela, corte do atendimento)`` — o corte é o início da
        # janela combinada de retirada/entrega ou o fechamento da loja no dia do
        # compromisso (``services/payment_deadline``). Duas horas porque o pão é
        # para hoje ou para amanhã e a encomenda remota só é liberada contra o
        # pagamento: um link de 24 h segurava estoque por um dia inteiro.
        link_timeout_minutes: int = 120

        @property
        def declared_methods(self) -> list[str]:
            """As formas escritas na configuração do canal, sempre em lista."""
            if isinstance(self.method, list):
                return self.method
            return [self.method]

        @property
        def available_methods(self) -> list[str]:
            """As formas que o canal oferece agora: as declaradas, menos a que o deploy desligou."""
            from shopman.shop.adapters import payment_method_disabled

            return [method for method in self.declared_methods if not payment_method_disabled(method)]

    # ── 3. Fulfillment ──

    @dataclass
    class Fulfillment:
        timing: str = "post_commit"
        # "at_commit"   — create fulfillment at commit time
        # "post_commit" — create fulfillment when order is ready (default)
        # "external"    — handled externally (marketplace)
        auto_sync: bool = True
        prep_start: str = "auto"
        # QUANDO o pedido entra em "preparando". Os tickets do KDS nascem no
        # aceite (pago) em todo canal; o knob decide o status do pedido:
        # "auto"     — vai a "preparando" junto com os tickets. Bom para
        #              iFood/PDV/balcão (operador presente ou marketplace).
        # "operator" — fica em "Aceito" com os tickets esperando "Iniciar
        #              preparo" na Cozinha (a verdade); o do Gestor é atalho do
        #              mesmo ato. Honesto com o cliente remoto (web): "Em
        #              preparo" só quando alguém encosta.
        auto_ready: bool = True
        # A Cozinha concluiu TODAS as estações do pedido (inclusive a estação sem
        # tela, que conclui pelo papel na Saída): o pedido vai a "pronto"
        # sozinho (SUITE-UX §5.1, decisão do dono). False = o pedido fica em
        # preparo até alguém dar "Marcar pronto" no Gestor.
        ready_undo_seconds: int = 30
        # Janela do desfazer do "pronto" automático. O aviso de "pronto" ao
        # cliente (e o pronto para o iFood) só sai quando ela vence. 0 = sem
        # janela: avisa na hora e não oferece desfazer.
        handoff_undo_seconds: int = 5
        # Desfazer de Entregar/Despachar (Gestor e Saída da Cozinha). A
        # transição só é gravada quando a janela vence; até lá o operador pode
        # desfazer e nada sai da casa. 0 = grava na hora, sem desfazer.
        courier: str = "none"
        # "none" — sem despacho automático de entregador (marketplace tem
        #          logística própria; retirada não entrega)
        # "auto" — pedido delivery marcado "pronto" abre corrida no adapter
        #          courier (SHOPMAN_COURIER_ADAPTER diz QUEM; isto diz SE)
        equipment: list[str] = field(default_factory=list)
        # Equipamento que sai com o entregador no despacho (refs
        # curtas, ex. ["card_machine"] — hoje, a maquininha). Vazio = o despacho
        # não pergunta. A custódia é do equipamento, não de dinheiro: mora em
        # Order.data.dispatch.equipment,
        # e "onde está a maquininha" é derivado (saiu e não voltou).
        courier_ticket: str = "identified"
        # QUAL via do entregador este canal imprime
        # (``backstage.services.receipt_escpos.courier_ticket``):
        # "identified" — Via do entregador — Identificada. Endereço completo
        #                (com complemento e referência), telefone, nome e, quando
        #                há cobrança na porta, valor e troco. É o papel de quem
        #                entrega PELA CASA: a transportadora contratada por ela
        #                (Taon Delivery/Taxi Machine) não tem app nenhum, e o
        #                endereço só existe para ela se estiver aqui.
        # "anonymous"  — Via do entregador — Anônima. Só o que identifica o
        #                pedido e o que confere a sacola. Sem endereço, sem
        #                telefone, sem nome, sem CPF. É o papel de marketplace:
        #                o iFood determina que documento destinado a parceiro de
        #                entrega não traga CPF nem endereço, e o entregador dele
        #                já tem tudo na tela do app.
        # ⚠️ Canal novo escolhe AQUI, sem tocar em código. O que a configuração
        # NÃO pode fazer é liberar dado do cliente para logística de terceiro:
        # ``order_helpers.courier_ticket_variant`` derruba "identified" para
        # "anonymous" quando o pedido diz que quem entrega é o marketplace.
        stage_goal_minutes: dict = field(default_factory=lambda: dict(STAGE_GOAL_DEFAULTS))
        # Meta de tempo de cada etapa no Gestor (o relógio do cartão e a Fila
        # "Precisa de você"), em minutos inteiros > 0. Chaves em
        # ``STAGE_GOAL_DEFAULTS``; o canal declara só as que mudam, ex.
        # ``{"dispatch": 40}`` (a cascata é por chave).

    # ── 4. Estoque ──

    @dataclass
    class Stock:
        hold_ttl_minutes: int | None = None  # None = default seguro (30 min)
        safety_margin: int = 0
        planned_hold_ttl_hours: int = 48  # TTL applied to planned holds after materialization
        allowed_positions: list[str] | None = None  # None = all saleable positions
        excluded_positions: list[str] = field(default_factory=list)
        # Denylist aplicada depois de ``allowed_positions``. Uso típico: canais
        # remotos declaram ``excluded_positions`` para manter posições internas
        # (staff-only) fora do escopo de check/reserve do cliente.
        check_on_commit: bool = False  # validate per-item availability at commit
        preorder: bool = True  # canal aceita encomenda p/ data futura sem plano
        # (commit registra DEMANDA — hold quant=None — em vez de recusar; a
        # janela continua sendo orders.max_preorder_days no checkout).
        # ⚠️ O PDV fica no default True, e isso é deliberado: encomenda de
        # padaria NASCE no balcão ("me separa seis pães para sábado"), e o
        # funil existe (sales_mode="order", com cliente e data obrigatórios).
        # Marketplace é que declara False — lá a data quem manda é o parceiro.
        allow_untracked: bool = True
        # SKU fora do CATÁLOGO pode entrar em pedido sem reserva (seam de
        # integração/smoke)? Canais de CLIENTE devem declarar False — typo de
        # SKU não pode virar pedido sem reserva. Não afeta produto que EXISTE
        # no catálogo mas não é rastreado pelo Stockman (esse segue passando).
        default_lead_time_hours: int = 0
        # Antecedência mínima (horas) para registrar DEMANDA (encomenda sem
        # fornada planejada) quando o produto não declara
        # Product.metadata["lead_time_hours"]. 0 = sem exigência.
        sells_nonconforming: bool = False
        # Política binária de qualidade do canal. False = somente qualidade
        # integral (excellent/standard, Ótimo/Normal); True = também permite
        # graus com markdown. Motivo/defeito é ortogonal e nunca decide
        # elegibilidade sozinho. Default falha para o lado seguro; somente o
        # canal local de PDV pode declarar True — no balcão a etiqueta explica.
        # Canais remotos continuam presos a Ótimo/Normal mesmo diante de um
        # override herdado ou equivocado com True.
        # (D1-RETIREMENT C2: substituiu a antiga cerca por POSIÇÃO;
        # a posição diz ONDE, o lote diz O QUE.)
        expiry_margin_days: int = 0
        # Não oferecer lote a menos de N dias do vencimento (near-expiry).
        # 0 = só exclui o já vencido (comportamento de sempre). O queijo de
        # 20 dias sai da vitrine remota com antecedência; o pão de 1 dia
        # não é afetado. Esta é a margem da venda de HOJE: para data futura
        # ela ganha um dia em todo canal, porque a sobra de hoje não lastreia
        # encomenda (``policies/promise_expiry_margin``, #2693).

    # ── 4b. Fila de espera (WP-P2E) ──
    @dataclass
    class Waitlist:
        """Fila de espera: quanto da fornada AINDA NÃO ASSADA o canal promete.

        A promessa é do canal, não do estoque: o Stockman sempre soube somar
        quant planejado (``total_promisable = expected + planned``), mas quem
        lê sempre perguntou "e para HOJE?" — e fornada de amanhã, por
        construção, não conta para hoje. ``horizon_days`` é a pergunta certa:
        até que dia de fornada planejada este canal aceita entrar na fila.
        """

        enabled: bool = False
        # Fila desligada = comportamento de sempre (só o que existe/sai hoje).
        horizon_days: int = 0
        # Quantos dias de fornada PLANEJADA além de hoje entram na promessa.
        # 0 com enabled=True é contradição — validate() recusa.
        confirmation_minutes: int = 15
        # Prazo do cliente para confirmar quando a fornada sai.
        release_policy: str = "serve_next"
        # "serve_next" (fila tem preferência) | "store" (vaga volta à gôndola).
        charge_at: str = "confirmation"
        # Onde a cobrança acontece. "confirmation" = nada é cobrado na reserva.
        price_frozen: bool = True
        # O preço da reserva é o preço da confirmação.

    # ── 5. Notificações ──
    @dataclass
    class Notifications:
        backend: str = "manychat"
        # "manychat" | "email" | "console" | "sms" | "none"
        # Prioridade phone-first (Brasil): manychat (WhatsApp) > sms > email > console
        fallback_chain: list[str] = field(default_factory=lambda: ["sms", "email"])
        routing: dict[str, str] | None = None
        customer_phone: str = "direct"
        # De quem é o telefone que chega no pedido por este canal?
        # "direct" — do próprio cliente; serve para WhatsApp, SMS e aviso automático.
        # "relay"  — da PLATAFORMA. O marketplace não entrega o número do cliente:
        #            o iFood devolve um 0800 da central dele mais um localizador,
        #            e quem liga digita o localizador para cair na pessoa. É canal
        #            de VOZ, para o operador usar à mão — não é contato do cliente,
        #            não é nosso para usar em aviso automático, e o pedido conta
        #            como "sem contato do cliente" mesmo com o campo preenchido.
        # Por pedido, o sinal é o `phone_localizer` ao lado do número (o próprio
        # iFood diz que aquilo é relé); a declaração aqui é o que sustenta o
        # pedido em que a plataforma omitiu o localizador — o número continua
        # sendo dela. Uma lista de números não serve: o iFood tem mais de um e
        # eles mudam.

    # ── 6. Pricing ──

    @dataclass
    class Pricing:
        policy: str = "internal"
        # "internal" — preço resolvido pelo backend (padrão para canais próprios)
        # "external" — preço definido externamente (marketplace)
        concierge_discount_max_percent: float = 2.5
        # Teto do desconto que a Concierge concede sozinha quando o cliente pede,
        # em % do subtotal da sacola (dono, 03/10/2026: "algo como arredondar um
        # valor até 2%"; padrão 2,5%, decidido por ele no mesmo dia). Aceita decimal;
        # 0 desliga. O desconto entra como cupom de uso único,
        # pelo mesmo caminho do cupom do site (``storefront/concierge/discount.py``).
        listing_from: str = ""
        # Ref do canal cuja VITRINE este canal espelha: mesmos itens, mesmo preço,
        # mesmas flags, sempre (``services/listing_mirror.py``). Vazio = vitrine
        # própria. Lido CRU do ``Channel.config`` (sem a cascata da loja): é
        # decisão de um canal, nunca default da casa. O WhatsApp aponta para a
        # loja online (P1-14).

    # ── 7. Editing ──

    @dataclass
    class Editing:
        policy: str = "open"
        # "open"   — itens podem ser editados após adição (padrão)
        # "locked" — itens não podem ser editados (marketplace)

    # ── 9. Exibição ──

    @dataclass
    class Display:
        """Como um canal ``display`` exibe — e de quem ele anuncia o preço.

        Só faz sentido em canal com ``commerce_policy=display``. É *comportamento*
        de exibição, não natureza do canal: por isso mora em config e não em
        coluna (a natureza é a ``commerce_policy``, que precisa ser indexada e
        não pode ser herdada pela cascata).

        ``format`` seleciona a **plataforma**, e por isso ``menuboard`` não é um
        valor dele: menuboard é *rota* (``/menuboard/<ref>/`` renderiza HTML com
        SSE). ``google_merchant`` é escrito só pela Merchant API, sem XML;
        ``meta_catalog`` tem também o XML público em ``/feed/<ref>.xml``.

        ``prices_from`` é a ref do canal transacional cujo preço este canal
        anuncia. Um feed manda o cliente para a loja, então o preço correto não é
        um preço dele: é o preço de onde a pessoa vai transacionar. Com o ponteiro,
        divergência entre feed e landing page deixa de ser possível, em vez de
        virar dever de curadoria. Vazio cai em ``Product.base_price_q``, que é o
        comportamento antigo — e por isso o system check reclama.
        """

        format: str = ""
        # ""                — sem dialeto de XML (ex.: menuboard, servido por rota própria)
        # "google_merchant" — XML na especificação do Google Merchant
        # "meta_catalog"    — XML na especificação do catálogo da Meta
        collections: list[str] = field(default_factory=list)
        # Refs de Collection que compõem a curadoria. Ordem de exibição =
        # ``Collection.sort_order``. Vazio = nada a mostrar.
        prices_from: str = ""
        # Ref do canal transacional cujo preço é anunciado.
        paused_skus: list[str] = field(default_factory=list)
        # Pausa por SKU: segue à mostra neste canal, como indisponível.
        hidden_skus: list[str] = field(default_factory=list)
        # Ocultação por SKU: some deste canal sem sair da coleção. Vence a pausa.
        pause_audit: dict[str, str] = field(default_factory=dict)
        # Quem pausou cada SKU e quando ("Pausado por <quem> em <data>"), escrito
        # pela pausa em lote do Catálogo (``backstage/services/catalog.py``).
        rotate_seconds: int = 0
        # Menuboard: segundos entre a troca de páginas. 0 = sem rotação (tudo
        # numa tela, comportamento clássico). Quando > 0, mínimo de 5s — abaixo
        # disso a TV vira estroboscópio, não cardápio.
        items_per_page: int = 0
        # Menuboard: teto de itens por página. 0 = tudo numa página. Seções
        # inteiras se agrupam até o teto; seção maior que o teto quebra em
        # partes com o mesmo título e sufixo de continuação.
        board: dict = field(default_factory=dict)
        # Menuboard: a ARTE do quadro, que é da casa e não do código (tenant =
        # config + dados + marca). Chaves em ``docs/reference/data-schemas.md``
        # §8: ``title``, ``lead``, ``seal``, ``seal_icon``, ``footer``,
        # ``texture``, ``sections`` (subtítulo e ícone por coleção) e ``photos``
        # (os SKUs que ganham polaroid; a foto é ``Product.image_url``). Lida
        # por ``projections/menuboard.py``, que descarta o que vier torto.

    # ── 8. Regras ──

    @dataclass
    class Rules:
        """Validators, modifiers e checks ativos neste canal.

        Tri-state (alinhado com ModifyService):
        - None  = rodar TODOS (default — canal não restringe)
        - []    = desativar todos
        - ["x"] = rodar apenas os listados

        Herança via cascata (deep_merge no nível de dict):
        - Chave ausente = herda do nível anterior
        - Lista explícita = sobreescreve
        """

        validators: list[str] | None = None
        modifiers: list[str] | None = None
        checks: list[str] = field(default_factory=list)

    # ── Campos ──

    confirmation: Confirmation = field(default_factory=Confirmation)
    payment: Payment = field(default_factory=Payment)
    fulfillment: Fulfillment = field(default_factory=Fulfillment)
    stock: Stock = field(default_factory=Stock)
    waitlist: Waitlist = field(default_factory=Waitlist)
    notifications: Notifications = field(default_factory=Notifications)
    pricing: Pricing = field(default_factory=Pricing)
    editing: Editing = field(default_factory=Editing)
    rules: Rules = field(default_factory=Rules)
    display: Display = field(default_factory=Display)

    # ── Lifecycle ──

    lifecycle: dict = field(default_factory=dict)
    # Status transition map and terminal statuses baked into Order.snapshot at commit.
    # Keys: transitions (dict status→list[status]), terminal_statuses (list[str]).
    # Empty dict = use Order.DEFAULT_TRANSITIONS / Order.TERMINAL_STATUSES.

    # ── UX ──

    handle_label: str = "Identificador"
    # Label exibido na UI para o campo handle_ref da sessão/pedido.
    # Ex: "Comanda" (restaurante), "Mesa" (self-service), "CPF" (e-commerce).
    handle_placeholder: str = ""
    # Placeholder sugerido para o campo handle_ref.
    # Ex: "Ex: 42", "Ex: mesa 3".
    short_name: str = ""
    # Rótulo CURTO do canal para cabeçalhos estreitos (coluna da matriz do Catálogo).
    # Vazio = usa o `name` do canal. Ex: "Loja online" → "Site". O nome completo
    # segue valendo em toda lista/tooltip onde há espaço.

    # ── Identidade do pedido ──

    order_ref_prefix: str = ""
    # Prefixo do ref gerado no commit. Vazio = o próprio `channel_ref` em maiúsculas
    # (`WEB-260901-M63`), que é o comportamento de sempre. A loja online da Nelson
    # usa "NB" — o ref que o cliente lê carrega a MARCA, não o meio por onde entrou.
    # Quem consome: `CommitService._do_commit` via config resolvida.

    # ── Serialização ──

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict, *, strict: bool = True) -> ChannelConfig:
        """``strict=False`` só na leitura em execução: ver :func:`_section`."""
        return cls(
            confirmation=_section(cls.Confirmation, data.get("confirmation", {}), "confirmation", strict=strict),
            payment=_section(cls.Payment, data.get("payment", {}), "payment", strict=strict),
            fulfillment=_section(cls.Fulfillment, data.get("fulfillment", {}), "fulfillment", strict=strict),
            stock=_section(cls.Stock, data.get("stock", {}), "stock", strict=strict),
            waitlist=_section(cls.Waitlist, data.get("waitlist", {}), "waitlist", strict=strict),
            notifications=_section(
                cls.Notifications, data.get("notifications", {}), "notifications", strict=strict
            ),
            pricing=_section(cls.Pricing, data.get("pricing", {}), "pricing", strict=strict),
            editing=_section(cls.Editing, data.get("editing", {}), "editing", strict=strict),
            rules=_section(
                cls.Rules, data.get("rules", {}), "rules", foreign=SHOP_RULE_POLICY_KEYS, strict=strict
            ),
            display=_section(cls.Display, data.get("display", {}), "display", strict=strict),
            lifecycle=data.get("lifecycle", {}),
            handle_label=data.get("handle_label", cls.handle_label),
            handle_placeholder=data.get("handle_placeholder", cls.handle_placeholder),
            short_name=data.get("short_name", cls.short_name),
            order_ref_prefix=data.get("order_ref_prefix", cls.order_ref_prefix),
        )

    @classmethod
    def defaults(cls) -> dict:
        return cls().to_dict()

    # ── Cascata ──

    @classmethod
    def for_channel(cls, channel_or_ref) -> ChannelConfig:
        """
        Config resolvido para este canal: canal ← loja ← defaults.

        Aceita um objeto Channel (shopman.Channel) ou uma string channel_ref.

        Cascata completa:
          1. Defaults hardcoded (ChannelConfig())
          2. Shop.defaults (nível loja, Admin-configurável)
          3. Channel.config (nível canal, Admin-configurável)
        """
        from shopman.shop.models import Channel, Shop
        from shopman.shop.request_memo import channel_by_ref

        base = cls.defaults()

        # Nível loja
        # A instância da loja é a mesma no request inteiro (``Shop.load`` passa
        # pelo memo): a cópia impede que o config montado aqui compartilhe listas
        # com ela e que uma mutação vaze para a próxima cascata.
        shop = Shop.load()
        if shop and shop.defaults:
            base = deep_merge(base, copy.deepcopy(shop.defaults))

        # Nível canal — a linha é lida uma vez por request (``request_memo``);
        # a cópia impede que o config montado aqui compartilhe listas com ela.
        if isinstance(channel_or_ref, str):
            channel = channel_by_ref(channel_or_ref)
        else:
            channel = channel_or_ref

        if channel is None:
            raise InstanceConfigurationError(
                f"channel {channel_or_ref!r} is not materialized in the database; "
                "apply the Instance descriptor before serving runtime traffic"
            )
        if not isinstance(channel, Channel):
            raise TypeError("channel_or_ref must be a Channel or channel ref")

        if channel.config:
            base = deep_merge(base, copy.deepcopy(channel.config))
        _drop_inherited_keys_of_another_mode(base, channel.config or {})

        # Em execução, chave que esta versão não conhece fica de fora, com aviso no
        # log: na janela de deploy a versão velha lê o que a nova gravou. A gravação
        # (Admin, ``clean``) e o check de deploy (E030) leem estrito (#5331).
        config = cls.from_dict(base, strict=False)
        config.validate()
        return config

    # ── Validação ──

    def validate(self):
        valid_modes = ("immediate", "auto_confirm", "auto_cancel", "manual")
        if self.confirmation.mode not in valid_modes:
            raise ValueError(f"confirmation.mode inválido: {self.confirmation.mode}")
        if self.confirmation.mode in ("auto_confirm", "auto_cancel") and self.confirmation.timeout_minutes <= 0:
            raise ValueError(
                f"timeout_minutes deve ser > 0 para mode={self.confirmation.mode}",
            )
        preorder_timeout = self.confirmation.preorder_timeout_minutes
        if preorder_timeout is not None:
            if self.confirmation.mode not in ("auto_confirm", "auto_cancel"):
                raise ValueError(
                    "confirmation.preorder_timeout_minutes só vale para mode=auto_confirm ou auto_cancel",
                )
            if isinstance(preorder_timeout, bool) or not isinstance(preorder_timeout, int) or preorder_timeout <= 0:
                raise ValueError("confirmation.preorder_timeout_minutes deve ser um inteiro > 0")
        if self.confirmation.mode == "auto_cancel" and self.confirmation.stale_new_alert_minutes:
            raise ValueError(
                "confirmation.stale_new_alert_minutes não vale para mode=auto_cancel: "
                "o aviso sai a 1/3 do prazo de aceite do próprio pedido",
            )
        # Os métodos que o PDV e os adapters conhecem (``services/pos.py``,
        # ``payment_gate``). ``mixed`` fica de fora: é o resultado de uma venda
        # com mais de uma forma, não algo que um canal declara.
        valid_methods = {"cash", "pix", "card", "link", "credit", "debit", "account", "external"}
        if not self.payment.declared_methods:
            raise ValueError("payment.method deve declarar pelo menos um método")
        for m in self.payment.declared_methods:
            if m not in valid_methods:
                raise ValueError(f"payment.method inválido: {m}")
        if {"pix", "card"} & set(self.payment.declared_methods) and self.payment.timeout_minutes <= 0:
            raise ValueError("timeout_minutes deve ser > 0 para method=pix ou card")
        if self.payment.link_timeout_minutes <= 0:
            raise ValueError("payment.link_timeout_minutes deve ser > 0")
        valid_timings = {"at_commit", "post_commit", "external"}
        if self.payment.timing not in valid_timings:
            raise ValueError(f"payment.timing inválido: {self.payment.timing}")
        if self.fulfillment.timing not in valid_timings:
            raise ValueError(f"fulfillment.timing inválido: {self.fulfillment.timing}")
        if self.fulfillment.courier not in ("none", "auto"):
            raise ValueError(f"fulfillment.courier inválido: {self.fulfillment.courier}")
        if self.fulfillment.prep_start not in ("auto", "operator"):
            raise ValueError(f"fulfillment.prep_start inválido: {self.fulfillment.prep_start}")
        if self.fulfillment.courier_ticket not in ("identified", "anonymous"):
            raise ValueError(f"fulfillment.courier_ticket inválido: {self.fulfillment.courier_ticket}")
        if not isinstance(self.fulfillment.auto_ready, bool):
            raise ValueError("fulfillment.auto_ready deve ser true/false")
        for name in ("ready_undo_seconds", "handoff_undo_seconds"):
            value = getattr(self.fulfillment, name)
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 300:
                raise ValueError(f"fulfillment.{name} deve ser um inteiro entre 0 e 300")
        goals = self.fulfillment.stage_goal_minutes
        if not isinstance(goals, dict):
            raise ValueError("fulfillment.stage_goal_minutes deve ser um objeto {etapa: minutos}")
        for stage, minutes in goals.items():
            if stage not in STAGE_GOAL_DEFAULTS:
                raise ValueError(
                    f"fulfillment.stage_goal_minutes: etapa desconhecida {stage!r} "
                    f"(use {', '.join(STAGE_GOAL_DEFAULTS)})"
                )
            if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
                raise ValueError(f"fulfillment.stage_goal_minutes.{stage} deve ser um inteiro > 0")
        if self.stock.hold_ttl_minutes is not None and self.stock.hold_ttl_minutes <= 0:
            raise ValueError("stock.hold_ttl_minutes deve ser > 0 ou null")
        if self.stock.safety_margin < 0:
            raise ValueError("stock.safety_margin deve ser >= 0")
        if self.stock.planned_hold_ttl_hours <= 0:
            raise ValueError("stock.planned_hold_ttl_hours deve ser > 0")
        if not isinstance(self.stock.allow_untracked, bool):
            raise ValueError("stock.allow_untracked deve ser true/false")
        if (
            isinstance(self.stock.default_lead_time_hours, bool)
            or not isinstance(self.stock.default_lead_time_hours, int)
            or self.stock.default_lead_time_hours < 0
        ):
            raise ValueError("stock.default_lead_time_hours deve ser um inteiro >= 0")
        if self.stock.allowed_positions is not None and not isinstance(self.stock.allowed_positions, list):
            raise ValueError("stock.allowed_positions deve ser uma lista ou null")
        if not isinstance(self.stock.excluded_positions, list):
            raise ValueError("stock.excluded_positions deve ser uma lista")
        if not isinstance(self.stock.sells_nonconforming, bool):
            raise ValueError("stock.sells_nonconforming deve ser true/false")
        if (
            isinstance(self.stock.expiry_margin_days, bool)
            or not isinstance(self.stock.expiry_margin_days, int)
            or self.stock.expiry_margin_days < 0
        ):
            raise ValueError("stock.expiry_margin_days deve ser um inteiro >= 0")
        # O mapa de transições vai para o snapshot do pedido, e o Core o lê como
        # objeto {status: [status, ...]} com os status do pedido. Ausente, null ou
        # ``{}`` é o padrão do Core, em que o pedido novo e o aceito se cancelam.
        from shopman.orderman.models import Order

        if not isinstance(self.lifecycle, dict):
            raise ValueError("lifecycle deve ser um objeto")
        transitions = self.lifecycle.get("transitions")
        transitions = {} if transitions is None else transitions
        statuses = set(Order.Status.values)
        if not isinstance(transitions, dict) or not all(
            status in statuses and isinstance(targets, list)
            and all(isinstance(target, str) and target in statuses for target in targets)
            for status, targets in transitions.items()
        ):
            raise ValueError(
                "lifecycle.transitions deve ser um objeto {status: [status, ...]} com os status do pedido: "
                + ", ".join(Order.Status.values)
            )
        # O sistema cancela sozinho o pedido novo (falta no commit, prazo de aceite,
        # cobrança vencida) e o aceito (cobrança vencida, também a do link do PDV).
        # Sem ``cancelled`` ali, o ``cancel`` recusa e o pedido segue ativo, sem
        # motivo e sem o fato do cancelamento.
        if transitions:
            # ``accepted`` conta quando aparece no mapa: todo caminho até ele passa por um alvo.
            seen = "accepted" in transitions or any("accepted" in targets for targets in transitions.values())
            for status in ("new", "accepted") if seen else ("new",):
                if "cancelled" not in transitions.get(status, []):
                    raise ValueError(
                        f'lifecycle.transitions.{status} precisa de "cancelled": o sistema cancela sozinho '
                        "o pedido novo e o aceito (falta no commit, prazo de aceite, cobrança vencida)"
                    )
        # Só backends REGISTRADOS no registry — "webhook"/"push" validavam mas
        # nunca existiram, quebrando em runtime com "Backend not found".
        if self.notifications.backend not in {"manychat", "email", "console", "sms", "none"}:
            raise ValueError(f"notifications.backend inválido: {self.notifications.backend}")
        if not isinstance(self.notifications.fallback_chain, list):
            raise ValueError("notifications.fallback_chain deve ser uma lista")
        if self.notifications.customer_phone not in ("direct", "relay"):
            raise ValueError(
                f"notifications.customer_phone inválido: {self.notifications.customer_phone}",
            )
        if self.pricing.policy not in ("internal", "external"):
            raise ValueError(f"pricing.policy inválido: {self.pricing.policy}")
        nudge = self.confirmation.concierge_verify_nudge_minutes
        handoff = self.confirmation.concierge_verify_handoff_minutes
        for label, value in (("nudge", nudge), ("handoff", handoff)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"confirmation.concierge_verify_{label}_minutes deve ser um inteiro maior que zero")
        if nudge >= handoff:
            raise ValueError(
                "confirmation.concierge_verify_nudge_minutes deve ser menor que concierge_verify_handoff_minutes"
            )
        escalate = self.confirmation.concierge_handoff_escalate_minutes
        give_back = self.confirmation.concierge_handoff_return_minutes
        for label, value in (("escalate", escalate), ("return", give_back)):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"confirmation.concierge_handoff_{label}_minutes deve ser um inteiro maior que zero")
        if escalate >= give_back:
            raise ValueError(
                "confirmation.concierge_handoff_escalate_minutes deve ser menor que concierge_handoff_return_minutes"
            )
        cap = self.pricing.concierge_discount_max_percent
        if isinstance(cap, bool) or not isinstance(cap, (int, float)) or not 0 <= cap <= 100:
            raise ValueError("pricing.concierge_discount_max_percent deve ser um número entre 0 e 100")
        if self.editing.policy not in ("open", "locked"):
            raise ValueError(f"editing.policy inválido: {self.editing.policy}")
        if self.rules.validators is not None and not isinstance(self.rules.validators, list):
            raise ValueError("rules.validators deve ser uma lista ou null")
        if self.rules.modifiers is not None and not isinstance(self.rules.modifiers, list):
            raise ValueError("rules.modifiers deve ser uma lista ou null")
        if not isinstance(self.rules.checks, list):
            raise ValueError("rules.checks deve ser uma lista")
        if not isinstance(self.waitlist.enabled, bool):
            raise ValueError("waitlist.enabled deve ser true/false")
        if (
            isinstance(self.waitlist.horizon_days, bool)
            or not isinstance(self.waitlist.horizon_days, int)
            or self.waitlist.horizon_days < 0
        ):
            raise ValueError("waitlist.horizon_days deve ser um inteiro >= 0")
        # Fila ligada com horizonte 0 é promessa vazia: a fila existiria e não
        # alcançaria nenhuma fornada. Recusa em vez de aceitar calada.
        if self.waitlist.enabled and self.waitlist.horizon_days <= 0:
            raise ValueError("waitlist.horizon_days deve ser > 0 quando waitlist.enabled")
        if self.waitlist.confirmation_minutes <= 0:
            raise ValueError("waitlist.confirmation_minutes deve ser > 0")
        if self.waitlist.release_policy not in ("serve_next", "store"):
            raise ValueError(f"waitlist.release_policy inválido: {self.waitlist.release_policy}")
        if self.waitlist.charge_at not in ("confirmation",):
            raise ValueError(f"waitlist.charge_at inválido: {self.waitlist.charge_at}")
        if not isinstance(self.waitlist.price_frozen, bool):
            raise ValueError("waitlist.price_frozen deve ser true/false")
        if (
            isinstance(self.display.rotate_seconds, bool)
            or not isinstance(self.display.rotate_seconds, int)
            or self.display.rotate_seconds < 0
        ):
            raise ValueError("display.rotate_seconds deve ser um inteiro >= 0")
        # Rotação ligada abaixo de 5s é strobe, não cardápio: ninguém lê a página.
        if 0 < self.display.rotate_seconds < 5:
            raise ValueError("display.rotate_seconds deve ser >= 5 quando > 0")
        if (
            isinstance(self.display.items_per_page, bool)
            or not isinstance(self.display.items_per_page, int)
            or self.display.items_per_page < 0
        ):
            raise ValueError("display.items_per_page deve ser um inteiro >= 0")
        # Um sem o outro é promessa vazia: rotação sem teto não tem página para
        # trocar, e teto sem rotação esconderia tudo além da primeira tela.
        audit = self.display.pause_audit
        if not isinstance(audit, dict) or not all(
            isinstance(sku, str) and isinstance(text, str) for sku, text in audit.items()
        ):
            raise ValueError("display.pause_audit deve ser um objeto de SKU para texto")
        if (self.display.rotate_seconds > 0) != (self.display.items_per_page > 0):
            raise ValueError(
                "display.rotate_seconds e display.items_per_page andam juntos: "
                "defina ambos > 0 (rotação ligada) ou ambos 0 (desligada)"
            )


# Políticas da LOJA que moram em ``Shop.defaults["rules"]``, ao lado das regras
# do canal, e têm leitor próprio (``projections.cart.shop_rule_q``). São chaves
# declaradas: a seção ``rules`` do ChannelConfig as reconhece e não as carrega.
SHOP_RULE_POLICY_KEYS = frozenset({
    "minimum_order_q",
    "delivery_minimum_q",
    "free_delivery_above_q",
    "default_delivery_fee_q",
})


def _section(cls, data, section: str, *, foreign: frozenset[str] = frozenset(), strict: bool = True):
    """Instancia a seção do ``ChannelConfig`` e GRITA com chave desconhecida.

    Chave que a seção não declara é erro de digitação ou resto de um nome
    antigo: ``safty_margin: 9`` era descartada em silêncio e a seção seguia
    com o default, e o operador via o canal ignorar o que ele escreveu. Por
    isso a gravação (Admin, ``clean``, check de deploy) é estrita.

    ``strict=False`` é a leitura em execução. Na janela de deploy, a versão
    velha ainda serve depois que a migração da nova gravou a chave nova: o
    ``ValueError`` virava 500 na loja (#5331). A chave que esta versão não
    conhece fica de fora e o log diz qual.
    """
    import dataclasses

    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ValueError(f"{section} deve ser um objeto")
    valid_fields = {f.name for f in dataclasses.fields(cls)}
    unknown = sorted(set(data) - valid_fields - foreign)
    if unknown:
        if strict:
            raise ValueError(
                f"{section}: chave desconhecida {', '.join(unknown)} "
                f"(válidas: {', '.join(sorted(valid_fields))})"
            )
        report_unknown_keys(section, tuple(unknown))
    return cls(**{key: value for key, value in data.items() if key in valid_fields})


@lru_cache(maxsize=128)
def report_unknown_keys(section: str, keys: tuple[str, ...]) -> None:
    """Diz no log, uma vez por processo, a chave de config que esta versão não conhece."""
    logger.warning(
        "config.unknown_keys_ignored section=%s keys=%s: gravada por versão mais nova ou fora do Admin",
        section,
        ",".join(keys),
    )


def deep_merge(base: dict, override: dict) -> dict:
    """
    Merge profundo: override sobreescreve base.

    - Chave ausente no override = herda de base
    - Chave presente (mesmo None) = sobreescreve
    - dict + dict = merge recursivo
    - list sobreescreve (não concatena)
    """
    result = base.copy()
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = value
    return result


#: Chaves de ``confirmation`` que só fazem sentido em alguns modos de aceite.
_CONFIRMATION_KEYS_BY_MODE = {
    "stale_new_alert_minutes": ("immediate", "auto_confirm", "manual"),
    "preorder_timeout_minutes": ("auto_confirm", "auto_cancel"),
}


def _drop_inherited_keys_of_another_mode(base: dict, channel_config: dict) -> None:
    """Padrão da LOJA que não vale no modo de aceite deste canal não desce para ele.

    ``Shop.defaults`` é escrito pensando no modo padrão; um canal troca o modo e
    herdaria uma chave que o ``validate`` recusa nele (o ``stale_new_alert_minutes``
    da loja derrubava todo ``for_channel`` do canal ``auto_cancel``, onde o aviso
    sai a 1/3 do prazo do pedido). A chave que o PRÓPRIO canal declara fica, e o
    ``validate`` continua recusando: ali é erro de quem configurou o canal.
    """
    confirmation = base.get("confirmation")
    if not isinstance(confirmation, dict):
        return
    own = channel_config.get("confirmation")
    own = own if isinstance(own, dict) else {}
    mode = confirmation.get("mode")
    for key, modes in _CONFIRMATION_KEYS_BY_MODE.items():
        if key in confirmation and key not in own and mode not in modes:
            del confirmation[key]
