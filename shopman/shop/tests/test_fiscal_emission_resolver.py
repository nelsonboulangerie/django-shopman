"""Resolver plugável que decide SE a NFC-e é emitida (fiscal.emission_resolver)."""

from __future__ import annotations

from types import SimpleNamespace

from django.test import override_settings

from shopman.shop import fiscal_resolvers
from shopman.shop.services.fiscal import emission_resolver


def _order(
    fiscal=None,
    customer=None,
    total_q=0,
    channel_ref="web",
    payment=None,
    fulfillment_type="pickup",
    receipt=None,
):
    return SimpleNamespace(
        data={
            "fiscal": fiscal or {},
            "customer": customer or {},
            "payment": payment or {},
            "fulfillment_type": fulfillment_type,
            "receipt": receipt or {},
        },
        total_q=total_q,
        channel_ref=channel_ref,
    )


# Resolvers de teste (referenciados por caminho pontilhado).
def resolver_always_true(order):
    return True


def resolver_only_big(order):
    return order.total_q >= 5000


def resolver_boom(order):
    raise RuntimeError("resolver quebrado")


_HERE = "shopman.shop.tests.test_fiscal_emission_resolver"


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="")
def test_fallback_without_resolver_uses_issue_document():
    assert emission_resolver(_order(fiscal={"issue_document": True})) is True
    assert emission_resolver(_order(fiscal={"issue_document": False})) is False
    assert emission_resolver(_order(fiscal={})) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="shopman.shop.fiscal_resolvers.on_request_or_tax_id")
def test_default_resolver_is_on_request_or_tax_id():
    # Padrão do código: emite quando houve PEDIDO — o toggle, ou CPF pedido NA
    # NOTA (fiscal.tax_id). CPF no CADASTRO (customer.tax_id) não é pedido:
    # lê-lo tornava o documento compulsório para cliente identificado.
    assert emission_resolver(_order(fiscal={"issue_document": True})) is True
    assert emission_resolver(_order(fiscal={"tax_id": "12345678909"})) is True
    assert emission_resolver(_order(customer={"tax_id": "12345678909"})) is False
    assert emission_resolver(_order(fiscal={}, customer={})) is False


def test_intermediated_sale_emits_for_the_declared_marketplace_without_document():
    # O iFood paga ``external``, sem tender: nenhum resolver de forma de
    # pagamento o enxerga, e o pedido sem CPF não pedia nota (P0-3, ADR-035).
    ifood = _order(channel_ref="ifood", payment={"method": "external"}, fulfillment_type="delivery")
    assert fiscal_resolvers.eletronic_payment(ifood) is False
    assert fiscal_resolvers.on_request_or_tax_id(ifood) is False
    assert fiscal_resolvers.intermediated_sale(ifood) is True
    # A venda direta não é intermediada.
    assert fiscal_resolvers.intermediated_sale(_order(channel_ref="web", payment={"method": "pix"})) is False
    # Quem é marketplace é o deployment, não o nome do canal.
    with override_settings(SHOPMAN_FISCAL_INTERMEDIARIES={}):
        assert fiscal_resolvers.intermediated_sale(ifood) is False


def test_example_eletronic_payment():
    r = fiscal_resolvers.eletronic_payment
    assert r(_order(payment={"method": "pix"})) is True
    assert r(_order(payment={"method": "credit"})) is True
    assert r(_order(payment={"method": "cash"})) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_always_true")
def test_resolver_true_overrides_optin():
    assert emission_resolver(_order(fiscal={})) is True


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_only_big")
def test_resolver_by_business_rule():
    assert emission_resolver(_order(total_q=6000)) is True
    assert emission_resolver(_order(total_q=1000)) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_boom")
def test_broken_resolver_falls_back():
    assert emission_resolver(_order(fiscal={"issue_document": True})) is True
    assert emission_resolver(_order(fiscal={"issue_document": False})) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.does_not_exist")
def test_missing_resolver_path_falls_back():
    assert emission_resolver(_order(fiscal={"issue_document": True})) is True


# ── resolver quebrado GRITA (fallbacks perigosos, item 16) ──────────────────


def _alert_broken(order, broken):
    from shopman.shop.services.fiscal import _alert_emission_resolver_broken

    _alert_emission_resolver_broken(order, broken)


def _capture_alerts(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "shopman.shop.services.observability.create_operator_alert",
        lambda **kw: calls.append(kw),
    )
    return calls


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.does_not_exist")
def test_missing_resolver_path_logs_error_and_raises_critical_alert(monkeypatch):
    from shopman.shop.services import fiscal

    alerts = _capture_alerts(monkeypatch)
    errors, warnings = [], []
    monkeypatch.setattr(fiscal.logger, "error", lambda *a, **kw: errors.append(a))
    monkeypatch.setattr(fiscal.logger, "warning", lambda *a, **kw: warnings.append(a))
    assert emission_resolver(_order(fiscal={}), on_broken=_alert_broken) is False
    assert len(errors) == 1 and warnings == []
    assert len(alerts) == 1
    assert alerts[0]["type"] == "integration_config_drift"
    assert alerts[0]["severity"] == "critical"
    assert alerts[0]["dedupe_key"] == f"fiscal_emission_resolver_broken:{_HERE}.does_not_exist"


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_boom")
def test_resolver_that_raises_also_screams(monkeypatch):
    alerts = _capture_alerts(monkeypatch)
    emission_resolver(_order(fiscal={}), on_broken=_alert_broken)
    assert [a["severity"] for a in alerts] == ["critical"]


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_only_big,{_HERE}.does_not_exist")
def test_broken_path_does_not_silence_the_working_resolvers(monkeypatch):
    # O delta do Dia D acrescenta ``intermediated_sale`` no fim da lista. Num
    # build sem ele, os quatro da casa tinham de continuar votando: antes, um
    # caminho quebrado jogava a lista INTEIRA no fallback (só emite se pediu).
    alerts = _capture_alerts(monkeypatch)
    assert emission_resolver(_order(total_q=9000, fiscal={}), on_broken=_alert_broken) is True
    assert emission_resolver(_order(total_q=10, fiscal={}), on_broken=_alert_broken) is False
    assert emission_resolver(_order(total_q=10, fiscal={"issue_document": True}), on_broken=_alert_broken) is True
    assert {a["dedupe_key"] for a in alerts} == {f"fiscal_emission_resolver_broken:{_HERE}.does_not_exist"}


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_only_big")
def test_healthy_resolver_raises_no_alert(monkeypatch):
    alerts = _capture_alerts(monkeypatch)
    emission_resolver(_order(total_q=10), on_broken=_alert_broken)
    assert alerts == []


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.does_not_exist")
def test_read_side_call_logs_but_never_writes_an_alert(monkeypatch):
    # As projeções (fila de pedidos, últimas vendas) perguntam a mesma coisa e
    # só LEEM: sem ``on_broken`` não há escrita, só o log de erro.
    alerts = _capture_alerts(monkeypatch)
    assert emission_resolver(_order(fiscal={})) is False
    assert alerts == []


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.does_not_exist")
def test_emit_is_the_write_side_that_raises_the_alert(monkeypatch):
    from shopman.shop.services import fiscal

    alerts = _capture_alerts(monkeypatch)
    monkeypatch.setattr(fiscal.fiscal_pool, "get_backend", lambda *a, **k: object())
    monkeypatch.setattr(fiscal, "is_test_order", lambda order: False)
    monkeypatch.setattr(fiscal, "has_note", lambda order: False)
    order = _order(fiscal={})
    order.ref = "P-ALERTA"
    fiscal.emit(order)
    assert [a["dedupe_key"] for a in alerts] == [f"fiscal_emission_resolver_broken:{_HERE}.does_not_exist"]


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_only_big,{_HERE}.resolver_always_true")
def test_multiple_resolvers_are_or():
    # Vírgula = OR: o always_true faz emitir mesmo com total baixo.
    assert emission_resolver(_order(total_q=10)) is True


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER=f"{_HERE}.resolver_only_big , {_HERE}.resolver_only_big")
def test_multiple_resolvers_or_all_false():
    assert emission_resolver(_order(total_q=100)) is False
    assert emission_resolver(_order(total_q=9000)) is True


# ── combinadores ──────────────────────────────────────────────────────────────


def test_combinator_any_of():
    r = fiscal_resolvers.any_of(fiscal_resolvers.card_payment, fiscal_resolvers.on_request_or_tax_id)
    assert r(_order(payment={"method": "pix"}, fiscal={"issue_document": True})) is True
    assert r(_order(payment={"method": "card"})) is True
    assert r(_order(payment={"method": "cash"})) is False


def test_combinator_all_of_and_not():
    r = fiscal_resolvers.all_of(fiscal_resolvers.on_request_or_tax_id, fiscal_resolvers.not_in_debug)
    with override_settings(DEBUG=False):
        assert r(_order(fiscal={"issue_document": True})) is True
    with override_settings(DEBUG=True):
        assert r(_order(fiscal={"issue_document": True})) is False
    assert fiscal_resolvers.not_(fiscal_resolvers.card_payment)(_order(payment={"method": "cash"})) is True


# ── exemplos novos ────────────────────────────────────────────────────────────


def test_card_payment_and_methods():
    assert fiscal_resolvers.card_payment(_order(payment={"method": "credit"})) is True
    assert fiscal_resolvers.card_payment(_order(payment={"method": "cash"})) is False
    eletronico = fiscal_resolvers.payment_methods("pix", "card")
    assert eletronico(_order(payment={"method": "pix"})) is True
    assert eletronico(_order(payment={"method": "cash"})) is False


def test_only_in_environments():
    guard = fiscal_resolvers.only_in_environments("production", "staging")
    with override_settings(SHOPMAN_ENVIRONMENT="staging"):
        assert guard(_order()) is True
    with override_settings(SHOPMAN_ENVIRONMENT="development"):
        assert guard(_order()) is False


def test_fulfillment_types():
    so_entrega = fiscal_resolvers.fulfillment_types("delivery")
    assert so_entrega(_order(fulfillment_type="delivery")) is True
    assert so_entrega(_order(fulfillment_type="pickup")) is False


# ── exemplos prontos (shopman.shop.fiscal_resolvers) ──────────────────────────


def test_example_always():
    assert fiscal_resolvers.always(_order()) is True


def test_example_on_request_or_tax_id():
    r = fiscal_resolvers.on_request_or_tax_id
    assert r(_order(fiscal={"issue_document": True})) is True
    assert r(_order(fiscal={"tax_id": "12345678909"})) is True
    assert r(_order(customer={"tax_id": "12345678909"})) is False  # cadastro ≠ pedido
    assert r(_order(fiscal={}, customer={})) is False


def test_on_request_or_tax_id_treats_paper_and_email_like_the_cpf():
    """"Impressa?" e "Por e-mail?" pedem a nota como "CPF na nota?" pede.

    O pedido de comprovante vivia só no ``on_requested_receipt`` avulso: numa
    env que carregasse a base (``on_request_or_tax_id``) sem ele, o CPF emitia
    e o papel e o e-mail não — a mesma pergunta respondida de dois jeitos. Agora
    a base lê as três portas.
    """
    r = fiscal_resolvers.on_request_or_tax_id
    assert r(_order(receipt={"channels": ["print"]})) is True
    assert r(_order(receipt={"channels": ["email"]})) is True
    assert r(_order(receipt={"channels": ["print", "email"]})) is True
    assert r(_order(receipt={"channels": []})) is False
    # Endereço gravado sem canal pedido não é pedido de nada.
    assert r(_order(receipt={"email": "cliente@example.org"})) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="shopman.shop.fiscal_resolvers.on_request_or_tax_id")
def test_base_resolver_alone_emits_for_paper_and_email():
    assert emission_resolver(_order(receipt={"channels": ["print"]})) is True
    assert emission_resolver(_order(receipt={"channels": ["email"]})) is True
    assert emission_resolver(_order(fiscal={"tax_id": "12345678909"})) is True
    assert emission_resolver(_order()) is False


@override_settings(SHOPMAN_FISCAL_EMISSION_RESOLVER="")
def test_fallback_without_resolver_honors_every_request_of_the_counter():
    assert emission_resolver(_order(receipt={"channels": ["print"]})) is True
    assert emission_resolver(_order(receipt={"channels": ["email"]})) is True
    assert emission_resolver(_order(fiscal={"tax_id": "12345678909"})) is True
    assert emission_resolver(_order()) is False


def test_example_on_requested_receipt():
    # Pedir o documento É pedir a nota, em QUALQUER canal: não existe DANFE nem
    # XML sem NFC-e autorizada.
    #
    # ⚠️ A expectativa do e-mail MUDOU (antes: `["email"]` → False). A versão
    # anterior deste resolver só reconhecia "print" e congelava aqui o bug que o
    # dono viveu no balcão: marcar "Enviar por e-mail" não emitia nota nenhuma,
    # e sem nota o Focus não tem DANFE nem XML para anexar — o cliente esperava
    # um e-mail que nunca podia chegar. O comprovante por e-mail do PDV É a nota
    # por e-mail; não existe um segundo documento por trás dele.
    r = fiscal_resolvers.on_requested_receipt
    assert r(_order(receipt={"channels": ["print"]})) is True
    assert r(_order(receipt={"channels": ["email"]})) is True
    assert r(_order(receipt={"channels": ["print", "email"]})) is True
    assert r(_order(receipt={"channels": []})) is False
    assert r(_order()) is False
    # Endereço gravado sem canal pedido não é pedido de nada.
    assert r(_order(receipt={"email": "cliente@example.org"})) is False


def test_on_requested_receipt_survives_a_broken_channels_value():
    # ``receipt.channels`` é JSONField: um dado torto não pode derrubar o
    # fechamento da venda.
    assert fiscal_resolvers.on_requested_receipt(_order(receipt={"channels": "print"})) is False
    assert fiscal_resolvers.on_requested_receipt(_order(receipt={"channels": [None, " PRINT "]})) is True
    assert fiscal_resolvers.on_requested_receipt(_order(receipt={"channels": [None, "  "]})) is False


@override_settings(
    SHOPMAN_FISCAL_EMISSION_RESOLVER=(
        "shopman.shop.fiscal_resolvers.on_request_or_tax_id,"
        "shopman.shop.fiscal_resolvers.on_requested_receipt"
    )
)
def test_default_pair_lets_the_receipt_toggles_rule_like_the_cpf_one():
    # O padrão do deployment: os pedidos do balcão, combinados por OR. Os
    # toggles de documento passam a imperar sobre a regra, como o do CPF impera.
    assert emission_resolver(_order(receipt={"channels": ["print"]})) is True
    assert emission_resolver(_order(receipt={"channels": ["email"]})) is True
    assert emission_resolver(_order(fiscal={"tax_id": "12345678909"})) is True
    assert emission_resolver(_order()) is False


def test_example_channels_factory():
    only_pdv = fiscal_resolvers.channels("pdv")
    assert only_pdv(_order(channel_ref="pdv")) is True
    assert only_pdv(_order(channel_ref="web")) is False


def test_example_above_amount_factory():
    big = fiscal_resolvers.above_amount_q(10000)
    assert big(_order(total_q=10000)) is True
    assert big(_order(total_q=9999)) is False


# ── deferred_settlement: a mercadoria sai antes do dinheiro ──────────────────


def test_deferred_settlement_pickup_or_delivery_pending_tender():
    payment = {
        "method": "cash", "collection": "on_delivery",
        "tenders": [{"method": "cash", "amount_q": 5000, "status": "pending"}],
    }
    assert fiscal_resolvers.deferred_settlement(_order(payment=payment, fulfillment_type="pickup")) is True
    assert fiscal_resolvers.deferred_settlement(_order(payment=payment, fulfillment_type="delivery")) is True


def test_deferred_settlement_house_account_tender():
    o = _order(payment={
        "method": "account",
        "tenders": [{"method": "account", "amount_q": 3000, "status": "received"}],
    })
    assert fiscal_resolvers.deferred_settlement(o) is True


def test_deferred_settlement_counter_cash_is_not_deferred():
    o = _order(payment={
        "method": "cash", "collection": "terminal",
        "tenders": [{"method": "cash", "amount_q": 1000, "status": "received"}],
    })
    assert fiscal_resolvers.deferred_settlement(o) is False


def test_eletronic_payment_sees_the_card_inside_a_mixed_sale():
    o = _order(payment={
        "method": "mixed",
        "tenders": [
            {"method": "cash", "amount_q": 500, "status": "received"},
            {"method": "card", "amount_q": 800, "status": "received"},
        ],
    })
    assert fiscal_resolvers.eletronic_payment(o) is True


def test_eletronic_payment_falls_back_to_method_without_tenders():
    assert fiscal_resolvers.eletronic_payment(_order(payment={"method": "pix"})) is True
    assert fiscal_resolvers.eletronic_payment(_order(payment={"method": "cash"})) is False
