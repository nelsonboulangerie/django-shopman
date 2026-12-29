"""
Resolvers de emissão de NFC-e — exemplos prontos para ``SHOPMAN_FISCAL_EMISSION_RESOLVER``.

Um resolver é só ``callable(order) -> bool``: devolve True para emitir a nota, False para
não emitir. O motor (``shopman.shop.services.fiscal.emission_resolver``) chama o resolver
apontado no settings; se AUSENTE ou com erro, cai no fallback padrão (opt-in do operador).

Aponte no ambiente/settings, ex.:
    SHOPMAN_FISCAL_EMISSION_RESOLVER = "shopman.shop.fiscal_resolvers.on_request_or_tax_id"

Vários resolvers de uma vez:
- No env, separe por VÍRGULA → combinados por OR (emite se QUALQUER um disser sim):
    SHOPMAN_FISCAL_EMISSION_RESOLVER = "...on_request_or_tax_id,...card_payment"
- Para AND/NOT ou lógica composta, monte um resolver próprio com os COMBINADORES:
    # meuapp/fiscais.py
    from shopman.shop.fiscal_resolvers import all_of, not_in_debug, on_request_or_tax_id
    resolver = all_of(on_request_or_tax_id, not_in_debug)   # emite E não em DEBUG
    # SHOPMAN_FISCAL_EMISSION_RESOLVER = "meuapp.fiscais.resolver"
"""

from __future__ import annotations

# ── combinadores (AND / OR / NOT) ─────────────────────────────────────────────


def any_of(*resolvers):
    """OR: emite se QUALQUER resolver disser sim. ``any_of(a, b, c)``."""

    def _resolver(order) -> bool:
        return any(bool(r(order)) for r in resolvers)

    return _resolver


def all_of(*resolvers):
    """AND: emite só se TODOS disserem sim. Ideal para combinar razão + guarda,
    ex.: ``all_of(on_request_or_tax_id, not_in_debug)``."""

    def _resolver(order) -> bool:
        return all(bool(r(order)) for r in resolvers)

    return _resolver


def not_(resolver):
    """NOT: inverte um resolver. ``not_(pickup_only)``."""

    def _resolver(order) -> bool:
        return not bool(resolver(order))

    return _resolver


def always(order) -> bool:
    """Emite SEMPRE (toda venda vira NFC-e). Postura mais conservadora/fiscal."""
    return True


def on_request_or_tax_id(order) -> bool:
    """Emite quando houve PEDIDO da nota nesta venda — por qualquer das três portas.

    "CPF na nota?", "Impressa?" e "Por e-mail?" são o MESMO pedido: não existe
    DANFE nem XML sem NFC-e autorizada, então pedir o papel ou o anexo é pedir a
    nota, tanto quanto pedir o CPF nela. O pedido de comprovante mora aqui, e não
    só no ``on_requested_receipt`` avulso, porque este resolver é a base de toda
    configuração: um deployment cuja env esquecesse o resolver de comprovante
    aceitava o CPF e ignorava o papel e o e-mail — a mesma pergunta respondida
    de dois jeitos, conforme a env.

    Lê o pedido desta venda (``fiscal`` e ``receipt.channels``), nunca
    ``customer.tax_id`` (o cadastro): ter CPF no CRM não é pedir CPF na nota —
    sem essa distinção, todo cliente identificado saía com o documento em toda
    nota, compulsório.
    """
    fiscal = (order.data or {}).get("fiscal") or {}
    if fiscal.get("issue_document") or str(fiscal.get("tax_id") or "").strip():
        return True
    return on_requested_receipt(order)


def on_requested_receipt(order) -> bool:
    """Emite quando o balcão pediu o DOCUMENTO — em papel ou por e-mail.

    NÃO EXISTE DANFE NEM XML SEM NFC-E AUTORIZADA. O papel é o espelho da nota e
    o anexo do e-mail é o mesmo espelho mais o XML: nenhum dos dois é documento
    próprio. Pedir o documento por qualquer canal É pedir a nota. Sem este
    resolver, ligar "Impressa?" ou "Enviar por e-mail" numa venda que a regra
    recusa (dinheiro sem CPF) não produzia nada e não avisava ninguém — o
    operador prometia a bobina (ou a caixa de entrada) e nada chegava.

    Lê ``receipt.channels`` (o pedido DESTA venda, gravado pelo PDV), irmão do
    ``fiscal`` que ``on_request_or_tax_id`` consulta. Preferência de cadastro não
    entra aqui, pela mesma razão: o que vale é o que se pediu no balcão.
    """
    receipt = (order.data or {}).get("receipt") or {}
    requested = receipt.get("channels") or []
    if not isinstance(requested, (list, tuple, set)):
        return False
    return any(str(channel or "").strip() for channel in requested)


def channels(*refs: str):
    """Fábrica: emite sempre nos canais dados (ex.: só no PDV presencial).

    Uso (resolver por canal exige um wrapper importável):
        emit_pdv = channels("pdv")
        SHOPMAN_FISCAL_EMISSION_RESOLVER = "meuapp.fiscais.emit_pdv"
    """
    allowed = {r.strip().lower() for r in refs if r.strip()}

    def _resolver(order) -> bool:
        return (getattr(order, "channel_ref", "") or "").lower() in allowed

    return _resolver


def above_amount_q(threshold_q: int):
    """Fábrica: emite quando o total é ≥ ``threshold_q`` centavos.

        emit_big = above_amount_q(10000)  # ≥ R$ 100,00
        SHOPMAN_FISCAL_EMISSION_RESOLVER = "meuapp.fiscais.emit_big"
    """

    def _resolver(order) -> bool:
        from shopman.shop.services import order_composition

        return order_composition.effective_total_q(order) >= int(threshold_q)

    return _resolver


# ── forma de pagamento ────────────────────────────────────────────────────────


def _payment_methods_present(order) -> set[str]:
    """Os métodos que de fato compõem o pagamento, lidos das LINHAS (tenders).

    ``payment.method`` é um rótulo agregado — numa venda mista ele colapsa para
    ``"mixed"`` e esconde o cartão que está lá dentro. As linhas dizem a
    verdade; o rótulo é o fallback para pedidos sem tenders (canais remotos).
    """
    payment = (order.data or {}).get("payment") or {}
    tenders = payment.get("tenders") or []
    methods = {
        str(t.get("method") or "").strip().lower()
        for t in tenders
        if isinstance(t, dict) and t.get("amount_q")
    }
    methods.discard("")
    if methods:
        return methods
    method = str(payment.get("method") or "").strip().lower()
    return {method} if method else set()


def card_payment(order) -> bool:
    """Emite quando o pagamento é CARTÃO: da loja online (``card``), da maquininha
    (``credit``/``debit``) ou do link de pagamento (``link``). Pronto p/ apontar direto."""
    return bool(_payment_methods_present(order) & {"card", "credit", "debit", "link"})


def eletronic_payment(order) -> bool:
    """Emite quando QUALQUER parte do pagamento é ELETRÔNICA (Pix, cartão ou link) —
    deixa rastro, então nota. Lê as linhas do pagamento, então a venda mista
    (dinheiro + cartão) emite. Dinheiro puro/externo ficam de fora. Pronto p/
    apontar direto (bom em OR com on_request_or_tax_id)."""
    return bool(_payment_methods_present(order) & {"pix", "card", "credit", "debit", "link"})


def deferred_settlement(order) -> bool:
    """Emite quando a MERCADORIA sai antes de o dinheiro se liquidar.

    Um conceito só, para os dois jeitos de fiado do balcão:
    - pagamento na entrega (COD): o tender nasce ``status="pending"`` e o
      entregador sai com a sacola — a nota tem que ir junto;
    - conta na casa: método ``account``, o acerto vem depois (dias, semanas).

    Lido dos próprios tenders — dado durável do pedido, não do rótulo do canal.
    Fallback sem tenders: ``payment.collection == "on_delivery"`` ou método
    agregado ``account``.
    """
    payment = (order.data or {}).get("payment") or {}
    tenders = payment.get("tenders") or []
    for t in tenders:
        if not isinstance(t, dict) or not t.get("amount_q"):
            continue
        if str(t.get("status") or "").strip().lower() == "pending":
            return True
        if str(t.get("method") or "").strip().lower() == "account":
            return True
    if str(payment.get("collection") or "").strip().lower() == "on_delivery":
        return True
    return str(payment.get("method") or "").strip().lower() == "account"


def intermediated_sale(order) -> bool:
    """Emite quando a venda veio por INTERMEDIADOR (marketplace: iFood).

    A plataforma cobra o cliente e repassa à casa: o pagamento chega aqui como
    ``external``, sem tender nenhum, e por isso nenhum resolver de forma de
    pagamento o enxerga (``eletronic_payment`` lê Pix/cartão; ``external`` fica
    de fora). Sem este resolver, o pedido do iFood só emitia quando o cliente
    informava o CPF, e o iFood pago online sem CPF saía sem nota, contra a
    decisão de 24/09/2026 e o ADR-035: a venda intermediada sem documento sai
    como NFC-e PRESENCIAL, consumidor não identificado (praxe do mercado). O
    COMO (presencial, base da casa, grupo do intermediador) é do
    ``build_emission_payload``; aqui só se decide o SE.

    Quem é intermediador é a configuração do deployment
    (``SHOPMAN_FISCAL_INTERMEDIARIES``, lida por
    ``fiscal_intermediary.is_intermediated``), não um ``if channel == "ifood"``:
    um segundo marketplace declarado ali emite pelo mesmo resolver. O pedido
    de teste do marketplace continua sem nota (``fiscal.emit`` barra antes).
    """
    from shopman.shop import fiscal_intermediary

    return fiscal_intermediary.is_intermediated(order)


def payment_methods(*methods: str):
    """Fábrica: emite quando a forma de pagamento está no conjunto.

        emit_eletronico = payment_methods("pix", "card", "credit", "debit")  # dinheiro fica de fora
    """
    allowed = {m.strip().lower() for m in methods if m.strip()}

    def _resolver(order) -> bool:
        method = str(((order.data or {}).get("payment") or {}).get("method") or "").lower()
        return method in allowed

    return _resolver


# ── guardas de ambiente (combine com all_of) ──────────────────────────────────


def not_in_debug(order) -> bool:
    """GUARDA: só emite fora de DEBUG (evita bater na SEFAZ em dev). Combine com all_of,
    ex.: ``all_of(on_request_or_tax_id, not_in_debug)``."""
    from django.conf import settings

    return not bool(getattr(settings, "DEBUG", False))


def only_in_environments(*envs: str):
    """Fábrica-GUARDA: só emite nos ambientes dados (settings.SHOPMAN_ENVIRONMENT).

        prod_ou_staging = only_in_environments("production", "staging")  # nunca em development
    """
    allowed = {e.strip().lower() for e in envs if e.strip()}

    def _resolver(order) -> bool:
        from django.conf import settings

        return str(getattr(settings, "SHOPMAN_ENVIRONMENT", "")).strip().lower() in allowed

    return _resolver


# ── fulfillment ───────────────────────────────────────────────────────────────


def fulfillment_types(*types: str):
    """Fábrica: emite conforme o tipo de entrega/retirada.

        so_entrega = fulfillment_types("delivery")   # emite na entrega, não no balcão
    """
    allowed = {t.strip().lower() for t in types if t.strip()}

    def _resolver(order) -> bool:
        ft = str((order.data or {}).get("fulfillment_type") or "").lower()
        return ft in allowed

    return _resolver
