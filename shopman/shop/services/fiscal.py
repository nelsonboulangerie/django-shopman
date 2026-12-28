"""
Fiscal (NFC-e) service.

ASYNC — creates Directives for later processing.
Smart no-op when fiscal_pool is empty (no backend configured).
"""

from __future__ import annotations

import logging
import re
from datetime import timedelta

from django.conf import settings
from django.utils import timezone
from shopman.utils.monetary import format_money

from shopman.shop import directives, fiscal_intermediary
from shopman.shop.directives import FISCAL_CANCEL_NFCE, FISCAL_EMIT_NFCE
from shopman.shop.fiscal import fiscal_pool
from shopman.shop.services import order_composition
from shopman.shop.services.order_helpers import is_test_order

logger = logging.getLogger(__name__)


def _default_emission_decision(order) -> bool:
    """Fallback quando não há resolver configurado (ou um quebrou): emite quando
    a venda PEDIU a nota — CPF na nota, papel ou e-mail (``on_request_or_tax_id``).
    Um resolver quebrado não pode ser a razão de a promessa do balcão morrer."""
    from shopman.shop.fiscal_resolvers import on_request_or_tax_id

    return bool(on_request_or_tax_id(order))


def _fiscal_backend_is_homologation() -> bool:
    """O backend fiscal declara que emite em homologação (nota sem valor fiscal)?

    Backend que não declara é tratado como PRODUÇÃO: falha fechado. Errar para
    "é produção" custa uma nota de teste que não sai; errar para o outro lado
    custa uma NFC-e de verdade sobre dinheiro que não existe.
    """
    backend = fiscal_pool.get_backend()
    return getattr(backend, "is_homologation", False) is True


def simulated_payment_blocks_emission(order) -> bool:
    """A venda foi paga por simulação e a nota seria de PRODUÇÃO?

    A marca é a mesma régua que tira o pagamento simulado da receita
    (``payment_provenance``): simulador local, Efí homologação, Stripe em chave
    de teste. Em homologação a nota sai — não tem valor fiscal, e é assim que o
    alpha exercita a emissão do Pix simulado. Em produção, nunca.
    """
    from shopman.shop.services.payment_provenance import is_simulated_order_payment

    return is_simulated_order_payment(order) and not _fiscal_backend_is_homologation()


def emission_resolver(order, *, on_broken=None) -> bool:
    """Decide SE a NFC-e deve ser emitida para este pedido.

    Delega a resolver(es) Python plugáveis (``settings.SHOPMAN_FISCAL_EMISSION_RESOLVER``,
    caminho pontilhado para ``callable(order) -> bool``). Centraliza a regra de negócio
    (acima de X, certos canais, com CPF na nota, forma de pagamento, ambiente…) sem tocar
    no fluxo. AUSENTE → fallback padrão (opt-in do operador). Resolver com ERRO →
    os outros votam, o pedido explícito de nota vale, e o erro grita: log de erro
    sempre, e ``on_broken(order, caminhos)`` para quem está no lado de ESCRITA
    (o ``emit`` passa o alerta crítico; as projeções, que só leem, não passam
    nada). O ``SHOPMAN_E028`` reprova o caminho que não importa já no boot.

    **Vários resolvers**: separe por vírgula → combinados por OR (emite se QUALQUER um
    disser sim), ex.: ``"...on_request_or_tax_id,...card_payment"``. Para AND/NOT ou
    lógica composta, use os combinadores (``any_of``/``all_of``/``not_``) num resolver
    próprio. Exemplos prontos em ``shopman.shop.fiscal_resolvers``.
    """
    from django.conf import settings

    # Pagamento SIMULADO nunca vira nota de verdade — nem com a emissão avulsa do
    # gerente. Vem antes do override de propósito: nota de produção é documento
    # da Receita sobre uma venda que recebeu dinheiro, e aqui nenhum entrou.
    if simulated_payment_blocks_emission(order):
        return False

    # A emissão avulsa autorizada pelo gerente (Últimas vendas do PDV) passa POR
    # CIMA da regra — é exatamente para isso que ela existe. Só um escritor grava
    # a chave (``backstage.services.orders.emit_fiscal_on_demand``), depois do
    # desafio gerencial; nenhuma outra porta a toca.
    if issue_override(order):
        return True

    raw = getattr(settings, "SHOPMAN_FISCAL_EMISSION_RESOLVER", "") or ""
    paths = [p.strip() for p in str(raw).split(",") if p.strip()]
    if not paths:
        return _default_emission_decision(order)

    from django.utils.module_loading import import_string

    # Cada resolver vota sozinho (múltiplos = OR). Um caminho quebrado não pode
    # calar os outros: com o quinto resolver (``intermediated_sale``) acrescentado
    # no Dia D a um deploy que ainda não o tem, os quatro da casa continuam valendo.
    # E o quebrado GRITA (erro no log + ``on_broken``): até 19/10 ele era um
    # ``warning`` e a NFC-e parava de sair, venda após venda, sem nada em tela.
    emits = False
    broken: list[str] = []
    for path in paths:
        try:
            if bool(import_string(path)(order)):
                emits = True
        except Exception:
            broken.append(path)
            logger.error(
                "fiscal.emission_resolver: %s falhou no pedido %s; a política fiscal está quebrada",
                path,
                getattr(order, "ref", "?"),
                exc_info=True,
            )
    if broken:
        if on_broken is not None:
            on_broken(order, broken)
        # Resolver quebrado NÃO trava o pedido: o que funciona vota, e o pedido
        # explícito de nota (CPF, papel, e-mail) segue valendo.
        return emits or _default_emission_decision(order)
    return emits


def _alert_emission_resolver_broken(order, broken: list[str]) -> None:
    """A política de QUANDO emitir NFC-e quebrou: alerta crítico para a TI.

    Um alerta por caminho quebrado (dedupe pelo caminho, não pelo pedido): o
    defeito é de configuração e vale para toda venda até alguém corrigir.
    """
    from shopman.shop.services.observability import create_operator_alert

    for path in broken:
        create_operator_alert(
            type="integration_config_drift",
            severity="critical",
            message=(
                f"A regra de emissão de NFC-e '{path}' falhou (pedido "
                f"{getattr(order, 'ref', '?')}). Enquanto ela estiver quebrada, a nota "
                "só sai pelas outras regras ou quando o cliente pede. Corrija "
                "SHOPMAN_FISCAL_EMISSION_RESOLVER e confira as vendas sem nota."
            ),
            dedupe_key=f"fiscal_emission_resolver_broken:{path}",
        )


def _alert_unknown_payment_method(order) -> None:
    """A nota não saiu e a forma de pagamento não existe no vocabulário do Payman: avise.

    Sem isto, a regra dizia "não" para uma forma que ninguém classificou, com a
    mesma cara do dinheiro sem CPF. Um aviso por forma, como na regra quebrada: o
    defeito é do sistema e vale para toda venda paga assim. ``mixed`` é rótulo da
    venda com várias formas, não uma forma.
    """
    from shopman.payman.models import PaymentIntent

    from shopman.shop.fiscal_resolvers import _payment_methods_present
    from shopman.shop.services.observability import create_operator_alert

    for method in sorted(_payment_methods_present(order) - {*PaymentIntent.Method.values, "mixed"}):
        create_operator_alert(
            type="integration_config_drift",
            severity="critical",
            message=(
                f"O pedido {order.ref} ficou sem NFC-e porque a regra de emissão não conhece a "
                f"forma de pagamento '{method}'. Toda venda paga assim fica sem nota até a forma "
                "entrar na regra. Confira as vendas do dia com essa forma e avise o suporte."
            ),
            dedupe_key=f"fiscal_unknown_payment_method:{method}",
        )


# ── Emissão avulsa (a regra da casa disse não; o gerente disse sim) ──────
#
# A regra padrão emite só quando pedem (nota, CPF ou comprovante). O cliente que
# volta ao balcão meia hora depois pedindo a nota não tinha como ser atendido:
# a regra já tinha decidido. A emissão avulsa é a exceção auditada — sempre com
# o desafio gerencial, e com quem autorizou gravado no pedido.

#: Chave em ``Order.data["fiscal"]``. Ver docs/reference/data-schemas.md.
ISSUE_OVERRIDE_KEY = "issue_override"

#: Chave em ``Shop.defaults["pos"]``: quantos dias DEPOIS do dia da venda a
#: emissão avulsa ainda vale. ``0`` (e ausente) = só no MESMO dia de operação.
#: Editada no Admin (Configurações da loja → PDV e alertas).
LATE_EMISSION_DAYS_KEY = "late_fiscal_emission_days"


def late_emission_days() -> int:
    """Dias além do dia da venda em que a emissão avulsa ainda vale (``0`` = mesmo dia).

    A nota sai com a data e a hora da EMISSÃO (``data_emissao`` do adapter é o
    agora), não da venda — quanto mais longe da venda, mais a nota descola dela.
    Por isso o padrão é o mesmo dia, e esticar é decisão da loja, no Admin.
    Valor ilegível cai no padrão seguro (mesmo dia), nunca em "sem limite".
    """
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        pos_cfg = (shop.defaults.get("pos") or {}) if shop and isinstance(shop.defaults, dict) else {}
        raw = pos_cfg.get(LATE_EMISSION_DAYS_KEY)
        return max(0, int(raw)) if raw is not None else 0
    except (TypeError, ValueError):
        logger.warning("fiscal.late_emission_days: valor ilegível em Shop.defaults; usando o mesmo dia")
        return 0


def late_emission_rule_text(days: int) -> str:
    """A regra por extenso, para a recusa dizer o que vale — não só que não vale."""
    if days <= 0:
        return "Só dá para emitir nota de venda do mesmo dia."
    return f"Só dá para emitir nota de venda de até {days} dia{'s' if days > 1 else ''} atrás."


#: Enquanto o pedido está num destes, a mercadoria ainda está NA CASA.
#:
#: É a segunda condição do art. 35 do Subanexo I do Anexo III do RICMS/PR —
#: cancelar exige "que não tenha havido a saída da mercadoria" — e é também a
#: pergunta que o estoque faz antes de creditar de volta (se o pão saiu com o
#: entregador, devolvê-lo ao saldo inventaria o que não está na prateleira).
#: Duas perguntas diferentes sobre o MESMO fato físico, por isso um conjunto só.
GOODS_NOT_DISPATCHED = frozenset({"new", "accepted", "preparing", "ready"})

#: O que dá para fazer com uma NFC-e autorizada que precisa ser desfeita.
CANCEL_AND_REISSUE = "cancel_and_reissue"
RETURN_NOTE = "return_note"
CANCELLATION_PATH_UNKNOWN = "unknown"


def cancellation_window_minutes() -> int:
    """Quantos minutos após a Autorização de Uso a NFC-e ainda pode ser cancelada.

    O número e a norma que o sustenta moram em
    ``settings.SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES`` — é lei da UF, não
    regra desta lógica. Valor ilegível cai em zero, que é o lado seguro: manda
    para o estorno, que sempre vale, em vez de mandar cancelar uma nota fora do
    prazo (e receber a recusa do autorizador com a mercadoria já na rua).
    """
    try:
        return max(0, int(getattr(settings, "SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES", 30)))
    except (TypeError, ValueError):
        logger.warning("fiscal.cancellation_window_minutes: valor ilegível em settings; usando 0")
        return 0


# ── A nota do pedido ──────────────────────────────────────────────────────
#
# A autoridade da nota é o ``fiscalman.FiscalDocument`` (D-037, #3428). Todo
# leitor do shop e do backstage pergunta por aqui, nunca ao ``Order.data``.

_NOTE_ATTR = "_fiscal_note"


def note(order):
    """O documento NFC-e do pedido, ou ``None``.

    Lido do banco a cada chamada, menos quando ``prefetch_notes`` já o pôs no
    objeto (as listas): o pedido vive além de uma leitura, e um cache no objeto
    mentiria depois de a nota mudar.
    """
    primed = getattr(order, "__dict__", {})
    if _NOTE_ATTR in primed:
        return primed[_NOTE_ATTR]
    from shopman.fiscalman import services as fiscal_documents

    return fiscal_documents.document_for(order.ref)


def prefetch_notes(orders) -> None:
    """Uma consulta para a lista: põe a nota (ou ``None``) em cada pedido que ainda não a tem."""
    from shopman.fiscalman.models import FiscalDocument

    orders = [order for order in orders if _NOTE_ATTR not in getattr(order, "__dict__", {})]
    if not orders:
        return
    by_ref = {
        doc.reference: doc
        for doc in FiscalDocument.objects.filter(
            kind=FiscalDocument.Kind.NFCE, reference__in=[o.ref for o in orders],
        )
    }
    for order in orders:
        setattr(order, _NOTE_ATTR, by_ref.get(order.ref))


def has_note(order) -> bool:
    """A nota foi autorizada (tem chave), cancelada depois ou não."""
    document = note(order)
    return bool(document and document.access_key)


def note_valid(order) -> bool:
    """A nota autorizada e não cancelada."""
    document = note(order)
    return bool(document and document.access_key and document.status != document.Status.CANCELLED)


def nfce_authorized_at(order):
    """Quando a Autorização de Uso saiu, ou ``None`` se a nota não disse.

    É o instante que o art. 35 manda contar, e vem da SEFAZ (``data_autorizacao``
    da Focus) — não do nosso relógio, nem da hora em que gravamos.
    """
    document = note(order)
    return document.authorized_at if document is not None else None


def goods_left_the_house(order) -> bool:
    """A mercadoria desta venda saiu da casa? (a segunda condição do art. 35)

    Pedido vivo responde pelo status (:data:`GOODS_NOT_DISPATCHED`). Os dois
    finais de desfazer respondem pelo que significam, não pelo nome:

    - ``returned`` é a mercadoria que SAIU e voltou: houve saída, e a nota de
      venda entregue não se cancela.
    - ``cancelled`` é a venda que não aconteceu, e o cancelamento devolve a
      mercadoria ao saldo (``stock.release``/``stock.revert_fulfilled``). Depois
      que o entregador saiu, o fato é devolução (``returned``), não
      cancelamento: o canal não deixa ``dispatched``/``delivered`` virar
      ``cancelled``. O que sobra é o desfazer do balcão, com o cliente na frente
      do caixa, e esse decide pelo relógio.
    """
    status = str(getattr(order, "status", ""))
    if status == "returned":
        return True
    if status == "cancelled":
        return False
    return status not in GOODS_NOT_DISPATCHED


def cancellation_path(order) -> dict:
    """Como desfazer a NFC-e já autorizada deste pedido.

    ``{"path", "deadline", "minutes_left", "reason"}``. São dois caminhos de
    verdade, e a diferença entre eles é prazo, não preferência:

    - :data:`CANCEL_AND_REISSUE` — dentro da janela do art. 35 **e** com a
      mercadoria ainda na casa. Cancela e emite de novo.
    - :data:`RETURN_NOTE` — fora da janela, ou mercadoria já despachada. No
      Paraná **não existe cancelamento extemporâneo**: o caminho é documento
      fiscal de estorno (RICMS/2017, art. 298, VII), limpo dentro do mesmo
      período de apuração e, depois dele, com os acréscimos legais do § 2º.
    - :data:`CANCELLATION_PATH_UNKNOWN` — a nota não trouxe a hora da
      autorização, então o prazo não pode ser medido. Não vira "provavelmente
      dá tempo": vira pergunta explícita, porque errar para o lado do
      cancelamento é tentar cancelar fora do prazo e ficar sem documento nenhum.

    ``reason`` diz QUAL das duas condições fechou a porta — ``window_closed``
    ou ``goods_dispatched``. Não é detalhe: o aviso que diz "o prazo passou"
    para um pedido já entregue, com a nota de dois minutos atrás, está mentindo
    — e manda o operador procurar o erro no relógio.
    """
    window = cancellation_window_minutes()
    authorized_at = nfce_authorized_at(order)
    dispatched = goods_left_the_house(order)
    if authorized_at is None:
        if dispatched:
            # A saída fecha a porta sozinha: não precisa do relógio para saber.
            return {
                "path": RETURN_NOTE, "deadline": None,
                "minutes_left": None, "reason": "goods_dispatched",
            }
        return {
            "path": CANCELLATION_PATH_UNKNOWN, "deadline": None,
            "minutes_left": None, "reason": "",
        }

    deadline = authorized_at + timedelta(minutes=window)
    minutes_left = (deadline - timezone.now()).total_seconds() / 60
    if minutes_left <= 0 or dispatched:
        return {
            "path": RETURN_NOTE, "deadline": deadline, "minutes_left": minutes_left,
            # Quando as duas fecharam, a saída da mercadoria é a que se diz: é a
            # irreversível, e é a que o operador consegue conferir com os olhos.
            "reason": "goods_dispatched" if dispatched else "window_closed",
        }
    return {
        "path": CANCEL_AND_REISSUE, "deadline": deadline,
        "minutes_left": minutes_left, "reason": "",
    }


def issue_override(order) -> dict:
    """A autorização gravada da emissão avulsa, ou ``{}``."""
    value = ((order.data or {}).get("fiscal") or {}).get(ISSUE_OVERRIDE_KEY)
    return value if isinstance(value, dict) and value.get("approved_by") else {}


def issue_override_refusal(order, *, state: str | None = None) -> str:
    """Por que a emissão avulsa NÃO pode sair para este pedido — ``""`` quando pode.

    Uma função só para a lista (que decide se mostra o botão) e para o serviço
    (que decide de novo, dentro da trava): botão que aparece e endpoint que
    recusa é rótulo que mente.

    Só serve para a nota que a regra NÃO emitiu (``not_expected``). Falha tem o
    seu caminho (reprocessar); nota na fila ou esperando o pagamento já vai sair.
    """
    from django.utils import timezone

    from shopman.shop.services.payment_gate import payment_is_captured, requires_captured_payment

    if has_note(order):
        return "A NFC-e desta venda já foi autorizada."
    if str(order.status) in ("cancelled", "returned"):
        return "Venda cancelada ou devolvida não emite NFC-e."
    if is_test_order(order):
        return "Pedido de teste não emite NFC-e."
    if simulated_payment_blocks_emission(order):
        return "Pagamento simulado não emite NFC-e: nenhum dinheiro entrou."
    if is_zero_value_sale(order):
        return ZERO_VALUE_SALE_TEXT
    if not fiscal_pool.get_backend():
        return "A emissão de NFC-e não está configurada nesta loja."
    # Dia de OPERAÇÃO, pelo relógio da loja (TIME_ZONE), não UTC nem 24 h
    # corridas: a venda das 23h e a nota das 0h10 são dias diferentes. E o dia
    # é o da SAÍDA da mercadoria (:func:`fiscal_sale_day`): a encomenda paga
    # na segunda e retirada na quarta é venda fiscal de quarta.
    days = late_emission_days()
    if (timezone.localdate() - fiscal_sale_day(order)).days > days:
        return late_emission_rule_text(days)
    if emission_waits_for_handoff(order):
        # A regra da casa emite na SAÍDA; a exceção do gerente também. Antes
        # dela, a nota avulsa seria justamente a nota do pagamento que a casa
        # decidiu não emitir (26/09/2026).
        return f"A nota desta encomenda sai {_handoff_phrase(order)}. A emissão avulsa fica para esse momento."
    if state is None:
        state = fiscal_state(order)
    if state != FISCAL_STATE_NOT_EXPECTED:
        return "Esta venda já tem NFC-e em andamento."
    if requires_captured_payment(order) and not payment_is_captured(order):
        return "O pagamento desta venda ainda não confirmou. A nota só sai depois."
    return ""


def emit(order) -> None:
    """
    Schedule NFC-e emission for the order.

    Smart no-op if no fiscal backend is configured.
    Creates a Directive with topic FISCAL_EMIT_NFCE.

    ASYNC — retry-safe.
    """
    # Pedido de teste de marketplace: nota fiscal é documento da Receita sobre
    # uma venda que não existiu. Hoje a emissão não dispara por acidente
    # (``method="external"`` derruba os resolvers), mas o payload de teste traz
    # CPF e o operador tem o botão "enviar nota" — o gate fica aqui, no único
    # caminho por onde a emissão nasce, e não na sorte da configuração.
    if is_test_order(order):
        logger.info("fiscal.emit: pedido de teste order=%s — emissão suprimida", order.ref)
        return

    # Carga de dados não é venda: no processo do ``seed`` (``_external.suppress``) o
    # pedido do cenário não pede NFC-e, nem fica na fila para o worker emitir depois,
    # fora do seed, no emissor de verdade (DEV-2026-1374).
    from shopman.shop.adapters._external import suppressed_reason

    if suppressed_reason() is not None:
        logger.info("fiscal.emit: processo suprimido (%s) order=%s; nota não se pede", suppressed_reason(), order.ref)
        return

    # Pedido desfeito não teve saída de mercadoria. O caso que mais pesa é a
    # encomenda paga e não retirada: o valor retido é multa, com recibo e sem
    # NFC-e (contador, #2695). O handler também recusa pedido desfeito, mas a
    # emissão não deve nem entrar na fila.
    status = str(getattr(order, "status", "") or "")
    if status in ("cancelled", "returned"):
        logger.info("fiscal.emit: pedido %s order=%s — sem saída, sem NFC-e", status, order.ref)
        return

    if not fiscal_pool.get_backend():
        return

    data = order.data or {}
    if has_note(order):
        return

    emits = emission_resolver(order, on_broken=_alert_emission_resolver_broken)
    if is_zero_value_sale(order):
        # Qualquer que seja a regra: na fila, a cortesia só colhia recusa terminal.
        logger.info("fiscal.emit: venda sem valor order=%s; NFC-e não se emite", order.ref)
        _alert_zero_value_receipt_promised(order, data)
        return
    if not emits:
        _alert_unknown_payment_method(order)
        _alert_receipt_promised_without_emission(order, data)
        return

    payment = _fiscal_payment(order, data)

    if _payment_below_total(payment, order):
        _alert_payment_mismatch(order, payment)
        return

    payload = build_emission_payload(order)
    created = directives.create_deduped(
        FISCAL_EMIT_NFCE,
        payload=payload,
        dedupe_key=f"nfce:{order.ref}",
    )
    if created is not None:
        logger.info("fiscal.emit: queued for order %s", order.ref)
        _resolve_payment_mismatch(order)


# ── Quando a nota nasce: uma regra, um dono ─────────────────────────────
#
# Decisão do dono (26/09/2026): "Via Recibo primeiro, Nota depois". A NFC-e
# acompanha a SAÍDA da mercadoria, não o pagamento:
#
# - venda de balcão (leva agora) → no fechamento da venda, como sempre;
# - retirada → quando o pedido é entregue ao cliente (``COMPLETED``);
# - entrega → quando a sacola fica pronta (``READY``), com o despacho como rede
#   (``DISPATCHED``): a DANFE vai dentro da sacola, e a nota precisa estar
#   autorizada quando o entregador sai (``order_danfe`` imprime no despacho).
#
# Encomenda paga antes recebe no pagamento só a Via Recibo (não fiscal). O
# porquê é o prazo: no PR a NFC-e só cancela em 30 min e com a mercadoria na
# casa (:func:`cancellation_path`); emitida no pagamento de uma encomenda de
# outro dia, "cancelar e refazer" virava quase sempre nota de estorno.
#
# Os pontos de PAGAMENTO (fechamento do PDV, captura do Pix/link) perguntam a
# :func:`emit_on_payment`; os pontos de SAÍDA emitem direto (``fiscal.emit`` é
# idempotente pelo dedupe ``nfce:{ref}``).


def _is_ifood(order) -> bool:
    from shopman.shop.services.ifood_ingest import IFOOD_CHANNEL_REF

    return (getattr(order, "channel_ref", "") or "") == IFOOD_CHANNEL_REF


def emission_waits_for_handoff(order) -> bool:
    """A NFC-e deste pedido espera a saída da mercadoria?

    Sim quando o pedido tem recebimento pela frente (retirada ou entrega, não a
    venda de balcão — ``order_helpers.is_counter_takeaway``) e a mercadoria
    ainda está na casa (:data:`GOODS_NOT_DISPATCHED`). O iFood fica de fora: tem
    as regras próprias de nota (``lifecycle._on_dispatched``/``_on_completed``)
    e nada aqui as muda.

    TODO(2027-01-01): revisar com o contador. Com a Reforma Tributária, o
    pagamento antecipado passa a ser fato gerador de IBS/CBS e pede documento
    (nota de débito de antecipação) — LC 214/2025, art. 10, § 4º; NT RTC
    2025.002. Hoje (Simples Nacional, 2026) só a saída emite.
    """
    from shopman.shop.services.order_helpers import is_counter_takeaway

    if _is_ifood(order):
        return False
    if str(getattr(order, "status", "")) not in GOODS_NOT_DISPATCHED:
        return False
    return not is_counter_takeaway(order)


def emit_on_payment(order) -> None:
    """O pagamento assentou: emite agora, ou deixa a nota para a saída.

    Porta única dos pontos de pagamento (``pos._resume_committed_sale``,
    ``lifecycle._on_paid``). Venda de balcão emite; pedido com recebimento pela
    frente espera a saída (:func:`emission_waits_for_handoff`).
    """
    if emission_waits_for_handoff(order):
        logger.info("fiscal.emit_on_payment: order=%s — nota adiada para a saída da mercadoria", order.ref)
        return
    emit(order)


def emit_for_delivery_handoff(order) -> None:
    """Entrega da casa: a nota nasce antes de a sacola sair.

    Chamada quando a sacola fica pronta (``_on_ready``) e, como rede, no
    despacho (``_on_dispatched``). Emitir no ``READY`` dá tempo de a SEFAZ
    autorizar antes do despacho, e ``order_danfe`` imprime a DANFE no instante
    do despacho. Se a nota ainda não autorizou quando o entregador sai, a
    expedição só AVISA (``fiscal_handoff_without_nfce``), nunca segura a
    sacola, e a DANFE sai assim que autorizar.

    iFood fica de fora (regra própria); cobrança digital antecipada ainda não
    capturada também — o portão do pagamento segura a sacola, e a nota nasce
    no próximo degrau.
    """
    from shopman.shop.services.order_helpers import get_fulfillment_type
    from shopman.shop.services.payment_gate import payment_is_captured, requires_captured_payment

    if get_fulfillment_type(order) != "delivery" or _is_ifood(order):
        return
    if requires_captured_payment(order) and not payment_is_captured(order):
        return
    emit(order)


def handoff_fiscal_state(order) -> str:
    """``awaiting_delivery`` na entrega, ``awaiting_pickup`` na retirada."""
    from shopman.shop.services.order_helpers import get_fulfillment_type

    if get_fulfillment_type(order) == "delivery":
        return FISCAL_STATE_AWAITING_DELIVERY
    return FISCAL_STATE_AWAITING_PICKUP


def _handoff_phrase(order) -> str:
    return "na entrega" if handoff_fiscal_state(order) == FISCAL_STATE_AWAITING_DELIVERY else "na retirada"


def fiscal_sale_day(order):
    """O dia da venda FISCAL: o dia em que a mercadoria saiu.

    Na venda de balcão é o dia do fechamento (a saída é o próprio ato). Na
    encomenda paga dias antes, a nota nasce na saída, e é dela que a régua da
    emissão tardia (:func:`late_emission_days`) conta. Mercadoria ainda na casa
    = a venda fiscal ainda não aconteceu, e o dia é hoje.
    """
    from django.utils import timezone

    left_at = getattr(order, "dispatched_at", None) or getattr(order, "completed_at", None)
    if left_at:
        return timezone.localtime(left_at).date()
    if str(getattr(order, "status", "")) in GOODS_NOT_DISPATCHED:
        return timezone.localdate()
    created_at = getattr(order, "created_at", None)
    return timezone.localtime(created_at).date() if created_at else timezone.localdate()


def build_emission_payload(order) -> dict:
    """Snapshot canônico tanto da primeira emissão quanto do reprocessamento."""
    data = order.data or {}
    payment = _fiscal_payment(order, data)
    if _payment_below_total(payment, order):
        raise ValueError("Pagamento fiscal abaixo da base da nota. Corrija antes de reprocessar.")
    payment = _payment_net_of_change(payment, note_base_q(order))
    customer = _fiscal_customer(data)
    # Entrega sem documento sai presencial, sem destinatário nem frete, em
    # TODO canal — ver delivery_issues_as_presential.
    presential = delivery_issues_as_presential(
        order, requested_tax_id=customer.get("tax_id") or "",
    )
    delivery = None
    if data.get("fulfillment_type") == "delivery" and not presential:
        delivery = {
            "address": dict(data.get("delivery_address_structured") or {}),
            # Quem transportou decide a modalidade do frete (X02) e se a padaria
            # se declara transportadora. Venda direta é sempre da casa.
            "by_house": fiscal_intermediary.house_delivered(order),
        }
    if delivery is None:
        from shopman.shop.services.customer import person_name

        # O apelido do cadastro ("Cliente 4477") não é nome: a nota fala pelo CPF.
        # A de entrega a domicílio segue como está: não há prova de que a SEFAZ
        # autoriza destinatário sem nome ali, e a DANFE dela o exige
        # (``danfe_xml``). Nota feia vale mais que nota recusada.
        if customer.get("name") and not person_name(customer["name"]):
            del customer["name"]
    payload = {"order_ref": order.ref}
    if order.channel_ref:
        payload["channel_ref"] = order.channel_ref
    items = _build_fiscal_items(order)
    if presential:
        # A taxa da casa que veio como linha do carrinho (canal próprio) sai
        # da nota presencial como outras despesas, igual à do intermediador.
        items = [
            _intermediary_freight_item(int(item.get("total_q") or 0), as_other_expense=True)
            if _is_delivery_fee_line(item) else item
            for item in items
        ]
    amounts = fiscal_intermediary.seller_amounts(order)
    if amounts is not None and amounts["freight_q"] > 0:
        items.append(_intermediary_freight_item(amounts["freight_q"], as_other_expense=presential))
    payload.update(items=items, payment=payment, customer=customer, delivery=delivery)
    intermediary = fiscal_intermediary.intermediary_for(order)
    if intermediary is not None:
        payload["intermediary"] = intermediary
    else:
        _alert_intermediary_not_declared(order)
    _alert_intermediary_base_unknown(order)
    _alert_intermediary_benefit_unattributed(order)
    return payload


def delivery_issues_as_presential(order, *, requested_tax_id: str) -> bool:
    """Esta entrega sai como NFC-e PRESENCIAL, sem destinatário?

    Decisão do dono (13/10/2026, substitui a de 24/09): a praxe do delivery
    (ERPs de restaurante fazem assim) vale para TODOS os canais, da casa e
    intermediados. A confirmação do contador fica registrada como pendência
    dele (``docs/plans/completed/LEVA-CONTADOR-ADVOGADO.md``, item 2.1).

    A nota de entrega a domicílio (``indPres=4``) exige destinatário
    identificado (E01-20 → 787) e endereço (E05-20 → 788), as duas vivas. O
    transportador NÃO é mais exigido: a X03-20 (rejeição 786) foi desabilitada
    pela NT 2023.004, seção 2.3.2, em produção desde 01/07/2024. Sem o CPF/CNPJ
    do destinatário, a venda é declarada como **presencial** (``indPres=1``),
    consumidor não identificado, sem endereço, sem frete e sem transportador.
    A taxa de entrega que foi da casa não some da nota: vira **outras
    despesas** (``vOutro``), para o total bater com o que o cliente pagou à
    casa. Com documento, segue a nota de entrega completa (``indPres=4``).

    ``requested_tax_id`` é o documento PEDIDO para esta nota (``fiscal.tax_id``),
    nunca o do cadastro. Documento informado e inválido **não** entra aqui: é
    pedido de nota com dado errado, e a recusa ruidosa do adapter continua
    sendo a resposta certa.
    """
    if (order.data or {}).get("fulfillment_type") != "delivery":
        return False
    return not re.sub(r"\D", "", str(requested_tax_id or ""))


def _is_delivery_fee_line(item: dict) -> bool:
    meta = item.get("meta") or {}
    return item.get("sku") == "__DELIVERY_FEE__" or meta.get("type") == "delivery_fee"


def _fiscal_payment(order, data: dict) -> dict:
    """O pagamento **da nota** — que não é sempre o total do pedido.

    Numa venda direta os dois são a mesma coisa, e o ``amount_q`` gravado pelo
    canal é quem manda. Numa venda por intermediador o total do pedido carrega
    dinheiro que não é da casa (receita da plataforma, e o frete de quem não
    entregou), e a nota declara só a parte da casa — ver
    :mod:`shopman.shop.fiscal_intermediary`.

    A base calculada **sobrescreve**, e não é ``setdefault``: o ingest do
    marketplace grava ``payment`` sem valor nenhum (método ``external``), e um
    default teria deixado passar justamente o número errado.
    """
    payment = dict(data.get("payment") or {})
    amounts = fiscal_intermediary.seller_amounts(order)
    if amounts is not None:
        payment["amount_q"] = int(amounts["base_q"])
    else:
        payment.setdefault("amount_q", order_composition.effective_total_q(order))
    return _with_the_intermediary_part(order, payment)


def _with_the_intermediary_part(order, payment: dict) -> dict:
    """O pagamento da nota com a parte que chega pela plataforma, quando há.

    ``payment.tenders`` do pedido de marketplace guarda só o que a CASA recebe (na
    porta ou no balcão). Pago em parte no aplicativo, a soma ficava abaixo da base e
    a nota era retida por um pagamento que nenhum gesto da loja registra (#6125).

    O que falta até a base entra como ``external``, a mesma forma que a nota da
    venda toda paga no aplicativo já declara. Só com prova: as linhas da casa somam
    o que a plataforma diz que a casa recebe (``payment.house_receivable_q``). Sem
    ela falta pagamento de verdade, e a guarda (:func:`_payment_below_total`) retém.
    """
    from shopman.shop.services import payment as payment_service

    tenders = payment.get("tenders") or []
    house_q = _declared_payment_q({"tenders": tenders})
    platform_q = note_base_q(order) - house_q
    if house_q <= 0 or platform_q <= 0 or house_q != payment_service.house_receivable_q(order):
        return payment
    return {**payment, "tenders": [*tenders, {"method": "external", "amount_q": platform_q}]}


def _intermediary_freight_item(freight_q: int, *, as_other_expense: bool = False) -> dict:
    """A taxa de entrega que É DA CASA vira a linha de frete da nota.

    Pedido de marketplace não tem a linha ``__DELIVERY_FEE__`` que o carrinho
    da casa monta: a plataforma manda a taxa no detalhamento financeiro, não
    como item. O adapter fiscal separa frete de mercadoria por esta marca e
    nunca mapeia a linha como produto — por isso ela não precisa (nem deve ter)
    classificação fiscal.

    ``as_other_expense``: a nota sai presencial, sem frete
    (``delivery_issues_as_presential``), e a mesma taxa entra como
    **outras despesas** (``vOutro``). A linha ganha outra marca, e o adapter a
    declara em ``valor_outras_despesas``, nunca como frete nem como mercadoria.
    """
    if as_other_expense:
        return {
            "sku": "__OTHER_EXPENSE__",
            "name": "Taxa de entrega",
            "qty": "1",
            "unit": "UN",
            "unit_price_q": int(freight_q),
            "total_q": int(freight_q),
            "meta": {"type": "other_expense"},
            "fiscal": {},
        }
    return {
        "sku": "__DELIVERY_FEE__",
        "name": "Taxa de entrega",
        "qty": "1",
        "unit": "UN",
        "unit_price_q": int(freight_q),
        "total_q": int(freight_q),
        "meta": {"type": "delivery_fee"},
        "fiscal": {},
    }


def _alert_intermediary_not_declared(order) -> None:
    """Venda intermediada indo para a nota SEM o grupo do intermediador: grite.

    Emitir assim produz uma NFC-e válida e fora do Ajuste SINIEF 22/20 — o pior
    tipo de defeito fiscal, porque nada reclama. Só fala quando o canal está
    declarado como intermediado e a configuração não fecha; venda direta não
    passa por aqui.
    """
    missing = fiscal_intermediary.missing_configuration(order)
    if not missing:
        return

    from shopman.shop.services.observability import create_operator_alert

    logger.error(
        "fiscal.intermediary_not_declared order=%s channel=%s missing=%s",
        order.ref, order.channel_ref, missing,
    )
    create_operator_alert(
        type="fiscal_intermediary_not_declared",
        severity="critical",
        message=(
            f"A NFC-e do pedido {order.ref} vai sair SEM identificar o "
            f"intermediador da venda, o que o Ajuste SINIEF 22/20 exige. "
            f"Falta configurar: {missing}."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_intermediary_not_declared:{order.ref}",
    )


def _declared_payment_q(payment: dict) -> int:
    """Total declarado no pagamento, do jeito que o adapter fiscal soma.

    Espelha ``fiscal_focusnfe._payment_total_q``: numa venda mista, quem manda é
    a soma dos ``tenders`` (o documento diz a verdade sobre o mix); fora dela, o
    ``amount_q``.
    """
    tenders = payment.get("tenders") or []
    if tenders:
        return sum(
            max(0, int(t.get("amount_q") or 0)) for t in tenders if isinstance(t, dict)
        )
    return max(0, int(payment.get("amount_q") or 0))


def _payment_net_of_change(payment: dict, total_q: int) -> dict:
    """O pagamento que a NOTA declara: o dinheiro entra líquido do troco.

    Numa venda mista com troco (crédito 10,00 + dinheiro 5,00 numa venda de
    13,00), os ``tenders`` gravados no commit são o que veio na mão. O PDV só
    acerta o troco no ``settle`` (``pos._reconcile_order_payment_to_total``),
    DEPOIS dos ``on_commit`` do commit — e a venda de balcão chega a COMPLETED
    ali mesmo, com o ``on_completed`` pedindo a nota antes do acerto. O pedido
    de nota que vem depois, já com o valor certo, cai no dedupe ``nfce:{ref}``.
    Declarar 15,00 contra 13,00 de produtos, sem ``valor_troco``, a SEFAZ recusa.

    Por isso a nota não depende da ordem: o excedente sobre o total sai das
    linhas de DINHEIRO (a única forma que gera troco; a maquininha capturou o
    valor inteiro), da última para a primeira — a mesma regra do acerto do PDV.
    Excedente que o dinheiro não cobre não é troco: fica como está, e a recusa
    continua ruidosa. Pagamento já acertado passa intocado.
    """
    tenders = [dict(t) for t in payment.get("tenders") or [] if isinstance(t, dict)]
    excess_q = _declared_payment_q(payment) - total_q
    if not tenders or excess_q <= 0:
        return payment
    cash = [t for t in reversed(tenders) if str(t.get("method") or "").lower() == "cash"]
    if sum(max(0, int(t.get("amount_q") or 0)) for t in cash) < excess_q:
        return payment
    for tender in cash:
        take_q = min(excess_q, max(0, int(tender.get("amount_q") or 0)))
        tender["amount_q"] = int(tender.get("amount_q") or 0) - take_q
        excess_q -= take_q
        if not excess_q:
            break
    net = dict(payment)
    net["tenders"] = tenders
    net["amount_q"] = total_q
    return net


def note_base_q(order) -> int:
    """Quanto esta venda deve declarar na nota, em centavos.

    Venda direta: o total do pedido. Venda por intermediador: a parte da casa
    — o total do pedido menos a receita da plataforma e menos o frete que não
    foi a casa que prestou.
    """
    amounts = fiscal_intermediary.seller_amounts(order)
    if amounts is not None:
        return int(amounts["base_q"])
    # Pedido + ajustes: a nota é do pedido que VALE. Um pedido cujo cliente
    # tirou um item e cuja NFC-e ainda não saiu declara a lista de agora — a que
    # já saiu é decisão fiscal e nem chega aqui
    # (``ifood_events._patch_block_reason`` para em ``fiscal_authorized``).
    return order_composition.effective_total_q(order)


def _payment_below_total(payment: dict, order) -> bool:
    """O pagamento gravado ficou ABAIXO da base da nota?

    **Invariante de canal: quem escreve ``order.data['payment']`` escreve o valor
    FINAL.** O adapter deriva ``valor_desconto = produtos + frete − pagamento``,
    então um ``payment`` defasado (edição pós-pagamento que escape do
    ``_reconcile_order_payment_to_total`` do PDV) não vira erro: vira um
    **desconto que não houve** dentro de um XML válido, subdeclarando a venda.

    A régua é a base DA NOTA (:func:`note_base_q`), não ``Order.total_q``: numa
    venda por marketplace o total do pedido inclui dinheiro que nunca foi da
    casa, e comparar com ele recusaria para sempre justamente a nota corrigida.

    Só o lado de baixo é guardado aqui. Pagamento ACIMA da base por troco em
    dinheiro é acertado na montagem (``_payment_net_of_change``); o excedente
    que não é troco gera ``valor_total > valor_produtos`` sem desconto, e a
    própria SEFAZ recusa — falha ruidosa não precisa de guarda nossa.
    """
    return 0 < _declared_payment_q(payment) < note_base_q(order)


def _requested_receipt_channels(data: dict) -> list[str]:
    """Os canais de documento que o balcão pediu NESTA venda."""
    receipt = data.get("receipt") or {}
    channels = receipt.get("channels") or []
    if not isinstance(channels, (list, tuple, set)):
        return []
    return [c for c in (str(ch or "").strip() for ch in channels) if c]


def _alert_receipt_promised_without_emission(order, data: dict) -> None:
    """Prometeu-se o documento no balcão e a regra recusou a nota → grite.

    ``receipt.channels`` só é escrito quando o operador marcou "Impressa?" ou
    "Enviar por e-mail" — ou seja, alguém prometeu papel/anexo ao cliente. Nem
    DANFE nem XML existem sem NFC-e autorizada, então a recusa aqui significa que
    a promessa não vai ser cumprida. Morrer num ``return`` mudo é exatamente como
    o bug chegou até o balcão: o operador só descobre pela reclamação do cliente.

    Sem canal pedido não há promessa — a não-emissão é a regra funcionando, e
    alertar seria ruído em toda venda que não emite.
    """
    channels = _requested_receipt_channels(data)
    if not channels:
        return

    from shopman.shop.services.observability import create_operator_alert

    labels = {"print": "impressa", "email": "por e-mail"}
    pedido = ", ".join(labels.get(c.lower(), c) for c in channels)
    logger.error(
        "fiscal.emit: documento pedido (%s) em %s e a regra recusou — nada será emitido",
        pedido, order.ref,
    )
    create_operator_alert(
        type="fiscal_receipt_promised",
        severity="critical",
        message=(
            f"O pedido {order.ref} pediu a nota {pedido} e a regra de emissão "
            "RECUSOU: nenhuma NFC-e foi emitida, então não haverá DANFE nem XML "
            "para entregar. Emita a nota manualmente ou avise o cliente."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_receipt_promised:{order.ref}",
    )


#: Por que a venda sem valor não tem NFC-e, na frase que o balcão lê.
ZERO_VALUE_SALE_TEXT = "Venda sem valor (desconto de 100%) não emite NFC-e: a nota exige pagamento."


def is_zero_value_sale(order) -> bool:
    """A venda não tem valor a declarar (a cortesia, desconto de 100%)?

    A NFC-e exige pagamento com valor: o adapter recusa ``amount_q`` zero, e a
    SEFAZ recusa o "sem pagamento" (tPag 90) na NFC-e (rejeição 899).
    """
    return note_base_q(order) <= 0


def _alert_zero_value_receipt_promised(order, data: dict) -> None:
    """A venda sem valor e o balcão prometeu a nota ao cliente: diga por que não vem."""
    channels = _requested_receipt_channels(data)
    if not channels:
        return

    from shopman.shop.services.observability import create_operator_alert

    labels = {"print": "impressa", "email": "por e-mail"}
    pedido = ", ".join(labels.get(c.lower(), c) for c in channels)
    create_operator_alert(
        type="fiscal_receipt_promised",
        severity="warning",
        message=(
            f"O pedido {order.ref} pediu a nota {pedido}, mas a venda saiu sem valor "
            "(desconto de 100%) e NFC-e não sai sem pagamento: não haverá DANFE nem XML. "
            "Avise o cliente. Se a casa precisar documentar a saída, fale com o contador."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_receipt_promised:{order.ref}",
    )


def _alert_intermediary_base_unknown(order) -> None:
    """Venda intermediada cuja BASE não pôde ser corrigida: grite igual.

    Irmão de :func:`_alert_intermediary_not_declared`, e existe porque as duas
    omissões da mesma família falhavam em sentidos opostos: faltar a
    configuração do grupo gritava, faltar o detalhamento financeiro saía calado
    pelo total cheio — com a receita da plataforma dentro da base, que é o
    defeito de origem.

    Silêncio legítimo (venda direta, e pedido do iFood sem ``totals``, cujo
    total já vem da soma dos itens) é decidido em
    ``fiscal_intermediary.unreadable_breakdown``, não aqui.
    """
    missing = fiscal_intermediary.unreadable_breakdown(order)
    if not missing:
        return

    from shopman.shop.services.observability import create_operator_alert

    logger.error(
        "fiscal.intermediary_base_unknown order=%s channel=%s motivo=%s",
        order.ref, order.channel_ref, missing,
    )
    create_operator_alert(
        type="fiscal_intermediary_base_unknown",
        severity="critical",
        message=(
            f"A NFC-e do pedido {order.ref} vai declarar o total CHEIO do pedido: "
            f"{missing}."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_intermediary_base_unknown:{order.ref}",
    )


def _alert_intermediary_benefit_unattributed(order) -> None:
    """Cupom de venda intermediada sem patrocinador legível: grite.

    Terceiro irmão de :func:`_alert_intermediary_not_declared` e
    :func:`_alert_intermediary_base_unknown`. Cupom patrocinado pela LOJA é
    desconto e derruba a base; cupom patrocinado pelo iFood, por parceiro
    externo ou pela rede é repasse e COMPÕE a base. Sem saber qual é, a conta
    escolhe o lado que declara a mais — nunca a menos —, e essa escolha não
    pode ficar só no código.
    """
    missing = fiscal_intermediary.unattributable_benefits(order)
    if not missing:
        return

    from shopman.shop.services.observability import create_operator_alert

    logger.error(
        "fiscal.intermediary_benefit_unattributed order=%s channel=%s motivo=%s",
        order.ref, order.channel_ref, missing,
    )
    create_operator_alert(
        type="fiscal_intermediary_benefit_unattributed",
        severity="critical",
        message=(
            f"A NFC-e do pedido {order.ref} vai declarar o cupom como repasse da "
            f"plataforma (base cheia), porque não deu para saber quem o patrocinou: "
            f"{missing}. Se o cupom era da loja, a nota está declarando a MAIS. "
            "Confira no portal do iFood antes de fechar o mês."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_intermediary_benefit_unattributed:{order.ref}",
    )


def payment_mismatch_reason(order) -> str:
    """Por que a nota deste pedido está retida pelo pagamento, ou ``""`` se não está."""
    payment = _fiscal_payment(order, order.data or {})
    if not _payment_below_total(payment, order):
        return ""
    return (
        f"O pagamento registrado (R$ {format_money(_declared_payment_q(payment))}) está abaixo do valor "
        f"da nota (R$ {format_money(note_base_q(order))})."
    )


def _resolve_payment_mismatch(order) -> None:
    """A nota entrou na fila: o pagamento que a barrava está certo, e o aviso acaba."""
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve(PAYMENT_MISMATCH_ALERT_TYPE, order_ref=order.ref, actor="fiscal.emit")


def _alert_payment_mismatch(order, payment: dict) -> None:
    from shopman.shop.services.observability import create_operator_alert

    declared_q = _declared_payment_q(payment)
    base_q = note_base_q(order)
    logger.error(
        "fiscal.emit: pagamento (%s) abaixo da base da nota (%s) em %s — NFC-e não emitida",
        declared_q, base_q, order.ref,
    )
    create_operator_alert(
        type=PAYMENT_MISMATCH_ALERT_TYPE,
        severity="critical",
        message=(
            f"A NFC-e do pedido {order.ref} não foi emitida: o pagamento registrado "
            f"(R$ {format_money(declared_q)}) está abaixo do valor que a nota deve "
            f"declarar (R$ {format_money(base_q)}). Emitir assim colocaria na "
            "nota um desconto que não houve. Confira o que falta receber, registre e "
            "toque em Reprocessar NFC-e no pedido. Se o cliente já pagou tudo, avise o suporte."
        ),
        order_ref=order.ref,
        dedupe_key=f"fiscal_payment_mismatch:{order.ref}",
    )


def cancel(order) -> None:
    """
    Schedule NFC-e cancellation for the order.

    Smart no-op if no fiscal backend is configured or NFC-e was never emitted.
    Creates a Directive with topic FISCAL_CANCEL_NFCE.

    ASYNC — retry-safe.
    """
    if not fiscal_pool.get_backend():
        return

    document = note(order)
    if document is None or not document.access_key:
        _verify_failed_emission(order)
        return

    if document.status == document.Status.CANCELLED:
        return

    # Fora da janela do art. 35, ou com a mercadoria já fora, cancelar não é
    # caminho: a SEFAZ recusa e a nota continua valendo. O caminho é a nota de
    # estorno, que o sistema ainda não emite: abre a pendência para alguém
    # levá-la ao contador (P1-12). Sem a hora da autorização o prazo não se
    # mede, e a tentativa segue como antes: a recusa, se vier, também avisa.
    if cancellation_path(order)["path"] == RETURN_NOTE:
        open_return_note(order)
        return

    # Um cancelamento vivo por pedido: o lifecycle e o handler de emissão (a
    # nota que autorizou com a venda já desfeita, ou o retry depois de um
    # crash) chamam aqui, e dois na fila disputariam a mesma nota no provedor.
    payload = {"order_ref": order.ref}
    if order.channel_ref:
        payload["channel_ref"] = order.channel_ref
    payload["reason"] = cancellation_justification(order)
    if directives.create_deduped(
        FISCAL_CANCEL_NFCE, payload=payload, dedupe_key=f"{FISCAL_CANCEL_NFCE}:{order.ref}",
    ) is None:
        return

    logger.info("fiscal.cancel: queued for order %s", order.ref)


def cancellation_justification(order) -> str:
    """O motivo do cancelamento que vai à SEFAZ (``xJust``), em português.

    ``cancellation_reason`` guarda código de máquina (``pix_timeout``,
    ``payment_timeout``), e o default era ``"cancelled"``: a nota saía cancelada
    com "Cancelamento solicitado pelo operador: cancelled". O motivo legível é
    o rótulo da lista única (``services/cancel_reasons``), o mesmo que o
    operador escolheu; a observação interna do operador não vai ao Fisco. O
    leiaute (15 a 255 caracteres) é do adapter.
    """
    from shopman.shop.services import cancel_reasons

    reason = cancel_reasons.cancel_reason(cancel_reasons.reason_key_of(order.data))
    if reason is None or reason.key == cancel_reasons.OTHER:
        return "Venda cancelada pela loja."
    return f"Venda cancelada pela loja. Motivo: {reason.label}."


#: A pendência "nota de estorno": a NFC-e autorizada que não pode mais ser
#: cancelada e precisa de documento de estorno, que o sistema ainda não emite.
RETURN_NOTE_ALERT_TYPE = "fiscal_return_note_due"

#: A chave em ``Order.data`` (``docs/reference/data-schemas.md``): uma entrada
#: por pendência aberta, para não abrir a mesma duas vezes.
RETURN_NOTES_KEY = "nfce_return_notes"

#: O que houve, na primeira frase do aviso.
_RETURN_NOTE_FACTS = {
    "window_closed": "Passou o prazo de cancelar a NFC-e.",
    "goods_dispatched": "A mercadoria já saiu, e a NFC-e não pode mais ser cancelada.",
    "partial_return": "Devolução de parte da venda: a NFC-e não pode ser cancelada.",
}

_MONTH_NAMES = (
    "janeiro", "fevereiro", "março", "abril", "maio", "junho",
    "julho", "agosto", "setembro", "outubro", "novembro", "dezembro",
)


def _return_note_deadline(order) -> str:
    """Até quando: o fim do mês da venda, por extenso; passado ele, já.

    O mês é o da venda FISCAL (:func:`fiscal_sale_day`): a encomenda pedida em
    dezembro e retirada em janeiro tem nota de janeiro. Desfeita sem ter saído,
    vale a hora em que a nota foi autorizada.
    """
    if order.dispatched_at or order.completed_at:
        sale = fiscal_sale_day(order)
    else:
        moment = nfce_authorized_at(order) or order.created_at
        if not moment:
            return "Envie ao contador:"
        sale = timezone.localtime(moment).date()
    today = timezone.localdate()
    month = _MONTH_NAMES[sale.month - 1]
    if (today.year, today.month) > (sale.year, sale.month):
        return f"Envie ao contador agora (a venda é de {month}):"
    return f"Envie ao contador até o fim de {month}:"


def _qty_text(value) -> str:
    """``2``, ``0,35``: a quantidade como se lê, sem zeros à direita."""
    from decimal import Decimal, InvalidOperation

    try:
        qty = Decimal(str(value)).normalize()
    except (InvalidOperation, ValueError):
        return str(value)
    return f"{qty:f}".replace(".", ",")


def _return_note_lines(order, record: dict | None) -> tuple[list[str], int]:
    """Os itens devolvidos, por extenso, e o valor: o que a nota de estorno desfaz."""
    names = {item.line_id: item.name for item in order_composition.effective_items(order)}
    if record is not None:
        lines = []
        for item in record.get("items") or []:
            name = names.get(item.get("line_id")) or item.get("sku") or ""
            lines.append(f"{_qty_text(item.get('qty'))} × {name}, R$ {format_money(int(item.get('refund_q') or 0))}")
        return lines, int(record.get("refund_total_q") or 0)
    lines = [
        f"{_qty_text(item.qty)} × {item.name}, R$ {format_money(item.line_total_q)}"
        for item in order_composition.effective_items(order)
    ]
    return lines, note_base_q(order)


def _return_note_reason_text(order, record: dict | None) -> str:
    """O motivo, como o operador escreveu ou escolheu; nunca o código de máquina."""
    data = order.data or {}
    if record is not None and str(record.get("reason") or "").strip():
        return str(record["reason"]).strip()
    returns = [r for r in data.get("returns") or [] if isinstance(r, dict)]
    if str(order.status) == "returned" and returns and str(returns[-1].get("reason") or "").strip():
        return str(returns[-1]["reason"]).strip()
    if str(order.status) == "cancelled":
        from shopman.shop.services import cancel_reasons

        reason = cancel_reasons.cancel_reason(cancel_reasons.reason_key_of(data))
        if reason is not None and reason.key != cancel_reasons.OTHER:
            return reason.label
        note = str(data.get("cancellation_internal_note") or "").strip()
        return note or "não informado"
    return "não informado"


def open_return_note(order, *, return_index: int | None = None) -> bool:
    """Abre a pendência "nota de estorno" no Gestor. Idempotente por origem.

    ``return_index`` é a devolução PARCIAL (``order.data["returns"][i]``): a
    venda continua de pé em parte, então a nota inteira nunca se cancela. Sem
    ele, é a venda inteira desfeita fora da janela do art. 35.

    Não emite documento nenhum: grava a pendência em
    :data:`RETURN_NOTES_KEY` e avisa quem gere os pedidos com o roteiro do que
    juntar para o contador. Devolve ``True`` quando abriu agora.
    """
    from django.db import transaction
    from shopman.orderman.models import Order

    from shopman.shop.services.observability import create_operator_alert

    returns = [r for r in (order.data or {}).get("returns") or [] if isinstance(r, dict)]
    if return_index is None and any(r.get("type") == "partial" for r in returns):
        # Venda desfeita em pedaços: cada devolução tem a sua nota. A nota inteira
        # por cima das parciais declararia duas vezes o que voltou antes.
        opened = [open_return_note(order, return_index=i) for i in range(len(returns))]
        return any(opened)

    source = "order" if return_index is None else f"return:{return_index}"
    with transaction.atomic():
        locked = Order.objects.select_for_update().get(pk=order.pk)
        data = dict(locked.data or {})
        if not note_valid(locked):
            return False
        access_key = note(locked).access_key
        notes = [n for n in data.get(RETURN_NOTES_KEY) or [] if isinstance(n, dict)]
        if any(n.get("source") == source for n in notes):
            return False
        record = None
        if return_index is not None:
            returns = data.get("returns") or []
            if not 0 <= return_index < len(returns):
                return False
            record = returns[return_index]
            reason = "partial_return"
        else:
            reason = cancellation_path(locked)["reason"] or "window_closed"
        notes.append({"source": source, "reason": reason, "opened_at": timezone.now().isoformat()})
        data[RETURN_NOTES_KEY] = notes
        locked.data = data
        locked.save(update_fields=["data", "updated_at"])

    order.data = data
    lines, amount_q = _return_note_lines(locked, record)
    logger.warning("fiscal.return_note_due order=%s source=%s reason=%s", locked.ref, source, reason)
    # Uma frase com o fato e o gesto; depois os dados, um por linha. O pedido
    # não se repete: o aviso já o mostra no rodapé.
    create_operator_alert(
        type=RETURN_NOTE_ALERT_TYPE,
        severity="warning",
        message="\n".join((
            f"{_RETURN_NOTE_FACTS.get(reason, _RETURN_NOTE_FACTS['window_closed'])} "
            f"{_return_note_deadline(locked)}",
            "Chave:",
            access_key,
            f"Devolvido: {' · '.join(lines) or 'todos os itens do pedido'}",
            f"Total: R$ {format_money(amount_q)}",
            f"Motivo: {_return_note_reason_text(locked, record)}",
        )),
        order_ref=locked.ref,
        dedupe_key=f"{RETURN_NOTE_ALERT_TYPE}:{locked.ref}:{source}",
    )
    return True


def _verify_failed_emission(order) -> None:
    """Venda desfeita sem chave, mas com emissão que já tentou: a nota pode existir.

    Uma emissão que parou em ``failed`` depois de um POST (timeout pós-emissão,
    janela de retry esgotada) pode ter deixado a nota AUTORIZADA na SEFAZ sem
    que a resposta chegasse. Sem chave, não há o que cancelar — e ninguém mais
    olharia. A directive volta para a fila com ``attempts=1``: o handler vê o
    pedido desfeito, só CONSULTA o Focus pela referência (nunca POSTa) e, se a
    nota existir, grava a chave e enfileira o cancelamento.

    Directive viva (``queued``/``running``) não precisa disto: o próprio
    handler faz a mesma consulta quando o pedido chega desfeito.
    """
    from django.utils import timezone
    from shopman.orderman.models import Directive

    directive = (
        Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order.ref)
        .order_by("-created_at", "-pk")
        .first()
    )
    if directive is None or directive.status != "failed" or int(directive.attempts or 0) < 1:
        return
    directive.status = "queued"
    directive.attempts = 1
    directive.available_at = timezone.now()
    directive.save(update_fields=["status", "attempts", "available_at", "updated_at"])
    logger.info("fiscal.cancel: emissão falha de %s reaberta para consulta", order.ref)


def _fiscal_customer(data: dict) -> dict:
    """O consumidor DA NOTA: identidade do cadastro, documento do PEDIDO.

    O adapter identifica o consumidor por ``tax_id``/``cpf``/``cnpj`` do dict —
    e esses campos só podem carregar o que foi PEDIDO nesta venda
    (``fiscal.tax_id``), nunca o documento do CRM. Sem esta separação, cliente
    identificado com CPF no cadastro saía identificado em toda nota.
    """
    customer = dict(data.get("customer") or {})
    requested = str((data.get("fiscal") or {}).get("tax_id") or "").strip()
    for key in ("tax_id", "cpf", "cnpj"):
        customer.pop(key, None)
    if requested:
        customer["tax_id"] = requested
    return customer


def emission_expected(order) -> bool:
    """Esta venda vai ter NFC-e?

    O balcão precisa oferecer a DANFE, e não pode perguntar isso ao toggle do
    operador: o ``emission_resolver`` também emite por forma de pagamento, e
    nota que ninguém pediu continua sendo nota que o cliente pode exigir
    impressa.

    Nem pode perguntar à Directive: no instante da tela de confirmação a nota
    ainda não existe (ela é assíncrona, e na encomenda só nasce na saída da
    mercadoria). O que existe já no fechamento é a *regra* e os dados
    que ela lê (forma de pagamento, CPF, pedido do operador) — então a pergunta
    honesta é "vai haver nota?", respondida pelo mesmo resolver que decide, sem
    cópia da regra no front.
    """
    if not fiscal_pool.get_backend() or is_zero_value_sale(order):
        return False
    return emission_resolver(order)


# ── Estado da NFC-e de um pedido ─────────────────────────────────────────
#
# A nota nasce no pagamento da venda de balcão (fechamento do PDV ou captura
# do Pix — :func:`emit_on_payment`) e na SAÍDA da mercadoria de quem tem
# recebimento pela frente (sacola pronta/despacho na entrega, conclusão na
# retirada; a conclusão é também a rede de todos). Nenhuma tela pode adivinhar
# qual ponto vale: o estado sai daqui, com um vocabulário só, para o PDV, as
# últimas vendas e a pill do Gestor.

FISCAL_STATE_NOT_EXPECTED = "not_expected"
FISCAL_STATE_QUEUED = "queued"
FISCAL_STATE_AWAITING_PAYMENT = "awaiting_payment"
FISCAL_STATE_AWAITING_PICKUP = "awaiting_pickup"
FISCAL_STATE_AWAITING_DELIVERY = "awaiting_delivery"
FISCAL_STATE_AUTHORIZED = "authorized"
FISCAL_STATE_FAILED = "failed"
FISCAL_STATES = (
    FISCAL_STATE_NOT_EXPECTED,
    FISCAL_STATE_QUEUED,
    FISCAL_STATE_AWAITING_PAYMENT,
    FISCAL_STATE_AWAITING_PICKUP,
    FISCAL_STATE_AWAITING_DELIVERY,
    FISCAL_STATE_AUTHORIZED,
    FISCAL_STATE_FAILED,
    # Cancelado sem tentativa de emissão (#3130). Valor e não constante: a política
    # congelada fora de ``shop/policies`` não ganha símbolo novo (policy-namespace).
    "not_issued",
)

#: Directive viva ou concluída: houve tentativa de emissão, e a configuração de
#: hoje não apaga esse fato (o backend pode ter saído da env depois).
_DIRECTIVE_ATTEMPTED = frozenset({"queued", "running", "done"})

EMIT_FAILED_ALERT_TYPE = "fiscal_emit_failed"
PAYMENT_MISMATCH_ALERT_TYPE = "fiscal_payment_mismatch"

#: Os avisos que dizem "a nota não saiu e não está na fila". O segundo nasce sem
#: Directive nenhuma: sem ele aqui, a tela dizia "em emissão" para uma nota que
#: ninguém ia emitir, e escondia o Reprocessar que o próprio aviso manda tocar.
UNISSUED_ALERT_TYPES = (EMIT_FAILED_ALERT_TYPE, PAYMENT_MISMATCH_ALERT_TYPE)


def latest_emit_directive_status(order_ref: str) -> str:
    """Status da Directive ``FISCAL_EMIT_NFCE`` mais recente deste pedido, ou ``""``."""
    from shopman.orderman.models import Directive

    directive = (
        Directive.objects.filter(topic=FISCAL_EMIT_NFCE, payload__order_ref=order_ref)
        .order_by("-created_at", "-pk")
        .values_list("status", flat=True)
        .first()
    )
    return str(directive or "")


def emit_failed_alert_open(order_ref: str) -> bool:
    """Há aviso ABERTO de que a nota deste pedido não saiu (:data:`UNISSUED_ALERT_TYPES`)?

    Cobre a falha terminal do worker e a retenção pelo pagamento, que não chega a
    virar Directive. Os dois gravam ``Dedupe: <tipo>:{ref}`` no corpo.
    """
    from django.utils import timezone

    from shopman.shop.adapters import alert as alert_adapter

    return any(
        alert_adapter.recent_exists(
            alert_type,
            timezone.now(),
            message_contains=f"{alert_type}:{order_ref}",
            order_ref=order_ref,
        )
        for alert_type in UNISSUED_ALERT_TYPES
    )


def fiscal_state(order, *, directive_status: str | None = None, emit_failed_alert: bool | None = None) -> str:
    """Em que pé está a NFC-e deste pedido — um de :data:`FISCAL_STATES`.

    - ``authorized``: a nota do pedido (:func:`note`) tem chave. É FATO, e vale
      antes de qualquer regra.
    - ``failed``: a Directive de emissão mais recente morreu (``failed``) ou há
      aviso aberto de nota que não saiu (:data:`UNISSUED_ALERT_TYPES`).
    - ``queued``: há Directive viva/concluída sem chave ainda — ou a emissão é
      esperada, o dinheiro não segura, e a nota só está esperando a vez.
    - ``not_expected``: :func:`emission_expected` disse não.
    - ``awaiting_pickup`` / ``awaiting_delivery``: esperada, e o pedido tem
      recebimento pela frente com a mercadoria ainda na casa — a nota nasce na
      saída (:func:`emission_waits_for_handoff`), não no pagamento.
    - ``awaiting_payment``: venda de balcão esperada, sem chave, e a cobrança é
      digital antecipada ainda não capturada — a nota nasce na captura
      (``lifecycle._on_paid``).
    - ``not_issued``: o pedido foi CANCELADO sem nenhuma tentativa de emissão.
      Nenhuma nota vai sair; sem este estado, a regra caía em ``queued`` ou
      ``awaiting_payment`` e a tela prometia uma nota (#3127, #3130).

    A evidência de tentativa (Directive/alerta) vem ANTES da regra: mudar o
    resolver ou tirar o backend da env não apaga uma nota que já tentou sair.

    ``directive_status``/``emit_failed_alert`` existem para o painel do Gestor
    ler em lote (uma query por quadro, não uma por card); sozinho, o serviço
    pergunta ao banco.
    """
    from shopman.shop.services.payment_gate import payment_is_captured, requires_captured_payment

    if has_note(order):
        return FISCAL_STATE_AUTHORIZED

    if directive_status is None:
        directive_status = latest_emit_directive_status(order.ref)
    if directive_status == "failed":
        return FISCAL_STATE_FAILED
    if emit_failed_alert is None:
        emit_failed_alert = emit_failed_alert_open(order.ref)
    if emit_failed_alert and (directive_status or str(order.status) != "cancelled"):
        return FISCAL_STATE_FAILED
    if directive_status in _DIRECTIVE_ATTEMPTED:
        return FISCAL_STATE_QUEUED

    # Cancelado e nenhuma tentativa: a regra abaixo diria quando a nota SAI, e
    # ela não sai mais. A Directive viva ficou acima: essa é emissão de verdade.
    if str(order.status) == "cancelled":
        return "not_issued"

    if not emission_expected(order):
        return FISCAL_STATE_NOT_EXPECTED
    if emission_waits_for_handoff(order):
        # Vem antes do pagamento: mesmo capturado, a nota da encomenda espera a
        # saída — e o portão do pagamento já segura a saída sem dinheiro.
        return handoff_fiscal_state(order)
    if requires_captured_payment(order) and not payment_is_captured(order):
        return FISCAL_STATE_AWAITING_PAYMENT
    return FISCAL_STATE_QUEUED


#: Resolvers com os quais "pedir papel já pede a nota" é verdade.
_RECEIPT_REQUEST_RESOLVERS = frozenset({
    "shopman.shop.fiscal_resolvers.on_request_or_tax_id",
    "shopman.shop.fiscal_resolvers.on_requested_receipt",
    "shopman.shop.fiscal_resolvers.always",
})


def receipt_request_emits() -> bool:
    """Pedir o comprovante (papel ou e-mail) faz a NFC-e sair?

    É verdade quando ``SHOPMAN_FISCAL_EMISSION_RESOLVER`` carrega um resolver
    que lê o pedido de comprovante (``on_request_or_tax_id``, que é a base de
    toda configuração, ``on_requested_receipt`` ou ``always``) — e também sem
    resolver nenhum, porque o fallback é o mesmo ``on_request_or_tax_id``. A env
    do deployment sobrescreve o default do código, então a frase do balcão
    ("imprime sozinha assim que autorizar") tem que perguntar aqui, nunca ao
    default.
    """
    from django.conf import settings

    raw = getattr(settings, "SHOPMAN_FISCAL_EMISSION_RESOLVER", "") or ""
    paths = {p.strip() for p in str(raw).split(",") if p.strip()}
    if not paths:
        return True
    return bool(paths & _RECEIPT_REQUEST_RESOLVERS)


HANDOFF_WITHOUT_NFCE_ALERT_TYPE = "fiscal_handoff_without_nfce"

#: Transições em que a mercadoria SAI da casa: a sacola com o entregador ou a
#: mão do cliente no balcão. ``PREPARING`` fica de fora — nada sai ali.
_HANDOFF_STATUSES = frozenset({"dispatched", "completed"})


def alert_handoff_without_nfce(order, *, target_status: str) -> None:
    """A mercadoria vai sair sem NFC-e autorizada: GRITA, não barra.

    Nenhum portão de expedição conferia ``nfce_access_key`` — um pedido podia
    ser despachado ou concluído com a nota na fila ou com a emissão morta, e
    ninguém ficava sabendo. Barrar a saída é decisão do dono (expedição sem
    NFC-e só avisa); avisar não é. Um alerta por pedido.

    A retirada cuja nota espera a saída (``awaiting_pickup``) não grita: a
    própria conclusão emite, e a falha dessa emissão tem alerta próprio
    (``fiscal_emit_failed``). A entrega que sai ainda sem nota
    (``awaiting_delivery`` — a emissão da sacola pronta não aconteceu) grita
    como a nota na fila: a saída emite, e a DANFE vai atrás do entregador.

    Nunca levanta: a transição já é a operação de verdade, e o aviso dela não
    pode derrubá-la.
    """
    target = str(target_status or "").strip().lower()
    if target not in _HANDOFF_STATUSES:
        return
    try:
        state = fiscal_state(order)
    except Exception:
        logger.warning("fiscal.handoff_state_failed order=%s", getattr(order, "ref", "?"), exc_info=True)
        return
    if state == FISCAL_STATE_AWAITING_DELIVERY:
        state = FISCAL_STATE_QUEUED
    if state not in {FISCAL_STATE_QUEUED, FISCAL_STATE_FAILED}:
        return

    from shopman.shop.services.observability import create_operator_alert

    verbo = "despachado" if target == "dispatched" else "concluído"
    logger.warning(
        "fiscal.handoff_without_nfce order=%s target=%s fiscal_state=%s", order.ref, target, state,
    )
    create_operator_alert(
        type=HANDOFF_WITHOUT_NFCE_ALERT_TYPE,
        severity="warning",
        message=(
            f"O pedido {order.ref} foi {verbo} sem NFC-e autorizada. "
            + (
                "A nota ainda está sendo emitida; este aviso fecha sozinho quando ela autorizar."
                if state == FISCAL_STATE_QUEUED
                else "A emissão falhou: abra o pedido e toque em Reprocessar NFC-e."
            )
        ),
        order_ref=order.ref,
        dedupe_key=f"{HANDOFF_WITHOUT_NFCE_ALERT_TYPE}:{order.ref}",
        fiscal_state=state,
        target_status=target,
    )


def _build_fiscal_items(order) -> list[dict]:
    """Build item list for fiscal emission from order items.

    Fiscal codes are resolved by Fiscalman from each product's classification
    (``Product.metadata['fiscal']`` → profile + NCM/CEST → CFOP/CSOSN/origem/
    PIS/COFINS). NFC-e is intrastate, so ``interstate=False``. A per-line
    override in ``item.meta['fiscal']`` still wins (rare).

    **Kit sai aberto na nota** (decisão do dono, 24/09/2026). Linha cujo produto
    tem componentes (``offerman.ProductComponent``) vira uma linha fiscal POR
    COMPONENTE, cada uma com a tributação do próprio componente (NCM, CEST,
    perfil, origem, GTIN): a caixa presente com pão, geleia e vinho não pode sair
    com o NCM de pão para o vinho. O rateio do preço está em
    :func:`_kit_lines`. Os pacotes de N unidades do mesmo pão (``BRBB2`` =
    2 × ``BRBB``) seguem a mesma regra, de propósito: sai "2 × Brioche Burger
    Bun" pelo preço do pacote, com o fiscal do pão — é o mesmo pão, e a nota
    diz o que foi entregue. Caixa presente com preço próprio: os itens saem
    pelo preço avulso e o ágio sai na linha da embalagem (ver
    :func:`_kit_lines`). Kit sem mercadoria (só a caixa, ou nada) não chega
    aqui vendido: fica ``is_sellable=False`` (``apply_grocery_catalog``).
    """
    # Pedido + ajustes: a nota é do pedido que VALE, não do que nasceu. Um
    # pedido cujo cliente tirou um item e cuja NFC-e ainda não saiu declara a
    # lista de agora; o que já saiu é decisão fiscal e nem chega aqui
    # (``ifood_events._patch_block_reason`` para em ``fiscal_authorized``).
    order_items = list(order_composition.effective_items(order))
    skus = [item.sku for item in order_items]
    products_by_sku = _products_by_sku(skus)
    components_by_sku = _kit_components_by_sku(skus)

    items = []
    for item in order_items:
        override = (item.meta or {}).get("fiscal")
        components = components_by_sku.get(item.sku)
        if components:
            items.extend(_kit_lines(item, components, override))
            continue
        items.append(_fiscal_line(
            products_by_sku.get(item.sku),
            sku=item.sku,
            name=item.name,
            qty=item.qty,
            unit_price_q=item.unit_price_q,
            total_q=item.line_total_q,
            meta=dict(item.meta or {}),
            override=override,
        ))
    return items


def _fiscal_line(product, *, sku, name, qty, unit_price_q, total_q, meta, override) -> dict:
    """Uma linha do payload fiscal, com a tributação resolvida do ``product``."""
    from shopman.fiscalman.classification import from_metadata, resolve_fiscal_item

    from shopman.shop.services.weighed_sale import is_sold_by_weight

    metadata = dict(getattr(product, "metadata", None) or {})
    fiscal = resolve_fiscal_item(from_metadata(metadata))
    if override:
        fiscal = {**fiscal, **dict(override)}
    # Vendido por peso, a quantidade da linha É quilo (0,312) e o valor
    # unitário é o preço do quilo: a unidade comercial não pode ser a "UN"
    # que a classificação fiscal traz por padrão — a nota diria 0,312
    # unidade. Não é segunda opinião fiscal: é a unidade da quantidade.
    if is_sold_by_weight(getattr(product, "unit", "")):
        fiscal = {**fiscal, "unit": "KG", "unidade_comercial": "KG"}
    return {
        "sku": sku,
        "name": name,
        "qty": str(qty.normalize()) if hasattr(qty, "normalize") else float(qty),
        "unit": getattr(product, "unit", "") or fiscal.get("unit") or "UN",
        "unit_price_q": unit_price_q,
        "total_q": total_q,
        "meta": meta,
        "fiscal": fiscal,
        "gtin": _trusted_gtin(metadata),
    }


def _kit_lines(item, components: list, override) -> list[dict]:
    """Abre a linha do kit em uma linha fiscal por componente.

    **Quantidade**: ``qty da linha × qty do componente`` (2 caixas com 3 pães
    = 6 pães).

    **Valor — primeiro o preço cheio do kit** (``meta['_list_q']``, o preço de
    lista carimbado antes de qualquer desconto; sem ele, ``unit_price_q``) ×
    qty da linha, repartido assim:

    - **Kit com ágio** (preço do kit > soma dos componentes avulsos, e o kit
      declara a embalagem — componente com ``metadata['kit_packaging']``):
      cada componente sai pelo **preço avulso** (``base_price_q × qty``) e a
      **diferença** sai na linha da embalagem (a caixa física entregue ao
      cliente, NCM de embalagem, perfil sem ST, sem GTIN). O serviço de
      montagem vai embutido no valor da mercadoria: no Simples a caixa
      presente é VENDA DE MERCADORIA, e NFC-e não tem ISS — não existe linha
      de serviço a separar.
    - **Kit com desconto** (soma avulsa ≥ preço do kit), ou kit sem embalagem
      declarada: **sem linha de embalagem**. O preço do kit é rateado entre os
      componentes proporcional ao preço avulso (todos zerados → rateio igual).
      A embalagem não entra com valor simbólico: ela simplesmente não aparece.

    **Depois o desconto da venda** (o que o ``line_total_q`` cobrado ficou
    abaixo do preço cheio): aplicado ao total do kit e rateado entre TODAS as
    linhas acima, embalagem inclusa, proporcional ao valor de cada uma. Na
    prática as duas etapas são um rateio só do ``line_total_q`` pelos pesos
    acima — sem desconto, cada linha recebe exatamente o seu peso.

    Cada fatia é arredondada para baixo e o resto de centavos vai na ÚLTIMA
    linha: a soma fecha o total cobrado da linha original centavo a centavo,
    que é o que a SEFAZ confere contra o pagamento. O desconto do PEDIDO o
    adapter rateia depois, sobre estas linhas, como sobre qualquer outra.

    **Valor unitário**: ``total ÷ qty`` arredondado; quando não fecha, o
    adapter deriva ``vUnCom`` de ``vProd/qCom`` (até 10 casas).
    **Fiscal**: do produto componente. Um ``meta['fiscal']`` na linha do kit
    (override manual, raro) vale para todas as linhas abertas.
    ``meta['kit']`` guarda de qual linha a linha veio (``sku``, ``name``,
    ``qty``), para quem reconciliar a nota com o pedido.
    """
    from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

    line_qty = Decimal(str(item.qty))
    charged_q = int(item.line_total_q)
    list_unit_q = (item.meta or {}).get("_list_q")
    if list_unit_q is None:
        list_unit_q = item.unit_price_q
    full_q = int((Decimal(int(list_unit_q or 0)) * line_qty).to_integral_value(rounding=ROUND_HALF_UP))

    packaging = [pc for pc in components if _is_kit_packaging(pc.component)]
    goods = [pc for pc in components if not _is_kit_packaging(pc.component)]
    goods_weights = [
        Decimal(int(pc.component.base_price_q or 0)) * Decimal(str(pc.qty)) * line_qty for pc in goods
    ]
    goods_sum = sum(goods_weights, Decimal(0))

    if packaging and Decimal(full_q) > goods_sum:
        # Ágio: avulsos pelo preço de lista, a diferença na caixa.
        lines_to_emit = [*goods, packaging[0]]
        weights = [*goods_weights, Decimal(full_q) - goods_sum]
    else:
        # Desconto (ou kit sem embalagem declarada): sem linha de caixa.
        lines_to_emit = goods or components  # kit só com a caixa: ela leva tudo
        weights = goods_weights if goods else [Decimal(0)] * len(components)
        if sum(weights, Decimal(0)) <= 0:
            weights = [Decimal(1)] * len(lines_to_emit)
    weight_sum = sum(weights, Decimal(0))

    lines = []
    allocated = 0
    kit_meta = {"sku": item.sku, "name": item.name, "qty": str(line_qty.normalize())}
    for idx, (pc, weight) in enumerate(zip(lines_to_emit, weights, strict=True)):
        if idx == len(lines_to_emit) - 1:
            share_q = charged_q - allocated
        else:
            share_q = int((Decimal(charged_q) * weight / weight_sum).to_integral_value(rounding=ROUND_DOWN))
        allocated += share_q
        qty = line_qty * Decimal(str(pc.qty))
        unit_price_q = int((Decimal(share_q) / qty).to_integral_value(rounding=ROUND_HALF_UP)) if qty else 0
        lines.append(_fiscal_line(
            pc.component,
            sku=pc.component.sku,
            name=pc.component.name,
            qty=qty,
            unit_price_q=unit_price_q,
            total_q=share_q,
            meta={"kit": kit_meta},
            override=override,
        ))
    return lines


def _is_kit_packaging(product) -> bool:
    """A caixa física do kit (``metadata['kit_packaging']``): recebe o ágio."""
    metadata = getattr(product, "metadata", None)
    return isinstance(metadata, dict) and metadata.get("kit_packaging") is True


def _kit_components_by_sku(skus: list[str]) -> dict[str, list]:
    """Componentes (``ProductComponent``) por SKU do kit, em ordem estável.

    A ordem decide quem recebe o resto de centavos do rateio (a última linha),
    então é a de cadastro (``pk``), nunca a do banco. Falha de leitura SOBE,
    pelo mesmo motivo de :func:`_products_by_sku`.
    """
    if not skus:
        return {}
    from shopman.offerman.models import ProductComponent

    by_sku: dict[str, list] = {}
    rows = (
        ProductComponent.objects.filter(parent__sku__in=set(skus))
        .select_related("parent", "component")
        .order_by("parent_id", "pk")
    )
    for pc in rows:
        by_sku.setdefault(pc.parent.sku, []).append(pc)
    return by_sku


def _trusted_gtin(metadata: dict) -> str:
    """GTIN que pode ir para a NFC-e (cEAN/cEANTrib), ou ``""`` quando não há.

    A SEFAZ confere o GTIN contra o Cadastro Centralizado de GTIN (rejeições
    890/894 da NT 2021.003): um código errado não é dado a mais, é nota
    recusada no balcão. Por isso a nota só leva GTIN de fonte que decide:

    - dígito verificador GS1 válido (``gtin_is_valid``), E
    - ``metadata['gtin_source']`` que não comece com ``"web"``. Ausente = o
      GTIN veio da NF-e de compra (declaração fiscal do fornecedor);
      ``"embalagem, dono, <data>"`` = lido no produto. ``"web, a confirmar na
      embalagem"`` é palpite de fontes públicas — fica fora da nota até alguém
      ler o código na embalagem.

    - produto SEM a marca ``metadata['gtin_nf_rejected']``: a SEFAZ já
      recusou o GTIN dele numa nota (``mark_gtin_rejected``). Daí em diante o
      produto sai ``"SEM GTIN"`` até alguém conferir a embalagem e limpar a
      marca — a venda nunca espera pelo GTIN.

    Produto da casa não tem GTIN. Nos casos sem GTIN confiável o adapter
    escreve o literal ``"SEM GTIN"``, que é o que o leiaute 4.0 exige.
    """
    from shopman.offerman import get_social_attributes, gtin_is_valid

    if metadata.get(GTIN_NF_REJECTED_KEY):
        return ""
    gtin = get_social_attributes(metadata).gtin.strip()
    if not gtin or not gtin_is_valid(gtin):
        return ""
    source = str(metadata.get("gtin_source") or "").strip().lower()
    if source.startswith("web"):
        return ""
    return gtin


# Rejeições da SEFAZ que dizem "o GTIN deste item está errado" e que a nota
# CURA saindo com "SEM GTIN" nas duas tags (cEAN e cEANTrib). Textos do Manual
# de Orientação do Contribuinte e da NT 2021.003 (Cadastro Centralizado de GTIN,
# CCG), conferidos em 24/09/2026 em:
#   - https://focusnfe.com.br/blog/nota-tecnica-2021-003/ (NT 2021.003: 883,
#     888, 890, 891, 892, 894, 897)
#   - https://cstat.vinco.com.br/help/cstat-800-899 (tabela cStat 882–896)
#   - https://oobj.com.br/bc/rejeicao-611-como-resolver/ (611)
#   - https://oobj.com.br/bc/rejeicao-882-como-resolver/ (882)
#   - https://ajuda.omie.com.br/pt-BR/articles/6173400 (889)
#
#   611 GTIN (cEAN) inválido — dígito verificador GS1
#   612 GTIN da unidade tributável (cEANTrib) inválido
#   882 GTIN (cEAN) com prefixo inválido
#   884 GTIN da unidade tributável (cEANTrib) com prefixo inválido
#   885 GTIN informado, mas não informado o GTIN da unidade tributável
#   886 GTIN da unidade tributável informado, mas não informado o GTIN
#   887 GTIN-14 de agrupamento no cEANTrib / item de serviço com GTIN (o texto
#       varia entre as fontes; nos dois casos a cura é "SEM GTIN")
#   890 GTIN inexistente no Cadastro Centralizado de GTIN (CCG)
#   891 GTIN incompatível com a NCM
#   892 GTIN incompatível com o CEST
#   893 GTIN da unidade tributável diverge do GTIN de nível inferior no CCG
#   894 GTIN da unidade tributável inexistente no CCG
#   895 GTIN da unidade tributável incompatível com a NCM
#   896 GTIN da unidade tributável incompatível com o CEST
#   897 Item de serviço com GTIN diferente de "SEM GTIN"
#
# FORA de propósito, porque "SEM GTIN" não cura (ou é a própria causa):
#   883 GTIN (cEAN) sem informação · 888 cEANTrib sem informação — tag vazia;
#       o adapter nunca manda vazio (``fiscal_focusnfe.NO_GTIN``).
#   889 Obrigatória a informação do GTIN para o produto — a SEFAZ QUER o GTIN;
#       reenviar "SEM GTIN" repetiria a rejeição. Segue terminal, para gente.
SEFAZ_GTIN_REJECTION_CODES = frozenset({
    "611", "612", "882", "884", "885", "886", "887",
    "890", "891", "892", "893", "894", "895", "896", "897",
})
# Prefixo do ``error_code`` que o adapter devolve para rejeição da SEFAZ
# (``fiscal_focusnfe._document_result``: ``sefaz_<cStat>``).
SEFAZ_REJECTION_PREFIX = "sefaz_"
GTIN_NF_REJECTED_KEY = "gtin_nf_rejected"
# Um alerta por produto recusado: cada produto tem o seu gesto no Catálogo
# ("Conferir o GTIN"), e o alerta fecha quando AQUELE produto se resolve. O SKU
# fica no fim do marcador de dedupe, que é a identidade da causa.
GTIN_REJECTED_ALERT_TYPE = "fiscal_gtin_rejected"
_GTIN_ALERT_SKU = re.compile(r"Dedupe: fiscal_gtin_rejected:[^\n]*:sku=(\S+)\s*$")


def gtin_rejected_alert_dedupe_key(order_ref: str, sku: str) -> str:
    """Marcador do alerta de GTIN recusado; termina em ``:sku=<SKU>``."""
    return f"{GTIN_REJECTED_ALERT_TYPE}:{order_ref}:sku={sku}"


def gtin_rejected_alert_suffix(sku: str) -> str:
    """O fim exato da mensagem do alerta daquele produto (para achá-lo e fechá-lo)."""
    return f":sku={sku}"


def gtin_rejected_alert_sku(message: str) -> str:
    """O SKU de um alerta de GTIN recusado, lido do marcador; ``""`` sem marcador."""
    match = _GTIN_ALERT_SKU.search(str(message or ""))
    return match.group(1) if match else ""


def sefaz_gtin_rejection_code(error_code: str | None) -> str:
    """cStat da rejeição quando ela é de GTIN curável com "SEM GTIN"; senão ``""``."""
    code = str(error_code or "")
    if not code.startswith(SEFAZ_REJECTION_PREFIX):
        return ""
    cstat = code[len(SEFAZ_REJECTION_PREFIX):]
    return cstat if cstat in SEFAZ_GTIN_REJECTION_CODES else ""


def mark_gtin_rejected(sku: str, *, gtin: str, code: str, reason: str, order_ref: str) -> bool:
    """Grava ``metadata['gtin_nf_rejected']`` no produto; ``True`` quando gravou.

    Relê a linha sob lock: ``Product.metadata`` tem muitos donos (fiscal,
    social, enriquecimento) e gravar o dicionário lido antes seria
    last-write-wins sobre eles. A marca só sai à mão, depois de alguém conferir
    o código na embalagem — é o que devolve o GTIN à nota.
    """
    from django.db import transaction
    from django.utils import timezone
    from shopman.offerman.models import Product

    with transaction.atomic():
        product = Product.objects.select_for_update().filter(sku=sku).first()
        if product is None:
            return False
        metadata = dict(product.metadata or {})
        metadata[GTIN_NF_REJECTED_KEY] = {
            "at": timezone.now().isoformat(),
            "code": code,
            "reason": str(reason or "")[:500],
            "gtin": gtin,
            "order_ref": order_ref,
        }
        product.metadata = metadata
        product.save(update_fields=["metadata", "updated_at"])
    return True


def _products_by_sku(skus: list[str]) -> dict[str, object]:
    """Produtos por SKU para montar o payload fiscal. A falha de leitura SOBE.

    Engolir a exceção aqui (``except Exception`` → ``{}``) compunha três decisões
    razoáveis num modo de falha péssimo: um soluço de banco fazia TODOS os itens
    perderem o metadado fiscal; o adapter, correto, recusava item sem NCM; e o
    handler classificava essa recusa como **terminal** — nota morta na fila,
    sem retry, com um diagnóstico ("produto sem NCM") que mentia sobre a causa
    ("o SELECT falhou").

    São dois fatos diferentes e cada um vai para o seu lado: **NCM ausente no
    produto** é verdade terminal (o adapter recusa em
    ``fiscal_focusnfe._map_item``, e o pedido precisa de gente); **catálogo
    ilegível** é transiente, e quem re-tenta transiente é quem chamou, não este
    módulo. Como o payload é montado no fechamento do pedido (``fiscal.emit``
    dentro do ``on_commit`` do lifecycle), deixar subir também garante que
    nenhuma directive nasça com um retrato falso do catálogo.
    """
    if not skus:
        return {}
    from shopman.offerman.models import Product

    return {
        product.sku: product
        for product in Product.objects.filter(sku__in=set(skus)).only("sku", "unit", "metadata")
    }
