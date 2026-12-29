"""Legacy flow variables and the shared campaign vocabulary.

Este arquivo existe por causa de um defeito silencioso. Quando o evento tem flow
configurado, o envio vai por `sendFlow`: o texto vive **dentro do ManyChat**, e as
variáveis dele saem dos campos personalizados do assinante — **não** do `flow_token` que
mandávamos. Resultado: um template aprovado que diga "O {{product_name}} que você pediu
chegou" saía com o nome do produto em branco, nos dois caminhos que usam flow (alerta de
estoque e anúncio de campanha). Nada falhava; a mensagem só chegava incompleta.

The low-level sequence remains covered for transactional templates. Marketing flows
pass through the WhatsApp mode (``blocked``/``canary``/``open``) and every flow send
reserves the subscriber first; those contracts live in
``test_manychat_marketing_safety.py`` and ``test_manychat_flow_isolation.py``.
"""

from __future__ import annotations

import pytest

from shopman.shop.adapters import notification_manychat as mc

pytestmark = pytest.mark.django_db


@pytest.fixture
def calls(monkeypatch):
    """Registra cada chamada à API, na ordem, sem tocar a rede."""
    seen: list[tuple[str, dict]] = []

    def _fake(endpoint, payload, config):
        seen.append((endpoint, payload))
        return {"success": True}

    monkeypatch.setattr(mc, "_api_call", _fake)
    monkeypatch.setattr(mc, "_get_config", lambda: {"api_token": "tok", "flow_map": {}})
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *a, **k: "sub-1")
    return seen


@pytest.fixture
def with_flow(db):
    from shopman.shop.models import NotificationTemplate

    NotificationTemplate.objects.create(
        event="order_accepted", subject="x", body="y",
        whatsapp_flow_ns="content20260101120000_1",
    )


@pytest.fixture
def with_stock_flow(db):
    from shopman.shop.models import NotificationTemplate

    NotificationTemplate.objects.create(
        event="stock_arrived", subject="x", body="y",
        whatsapp_flow_ns="content20260101120000_stock",
    )


def _stock_probe(context: dict) -> dict:
    from shopman.shop.services import manychat_marketing_safety as safety

    # Só atravessa o gate de rollout; campos e flow continuam resolvidos pelo
    # mesmo contrato produtivo do adapter.
    return safety.sandbox_probe_context(context)


def _endpoints(calls) -> list[str]:
    return [endpoint for endpoint, _payload in calls]


def _field_payloads(calls) -> dict[str, str]:
    return {
        payload["field_name"]: payload["field_value"]
        for endpoint, payload in calls
        if endpoint.endswith("setCustomFieldByName")
    }


def test_the_fields_go_before_the_flow(calls, with_flow, monkeypatch):
    """⚠️ Ordem importa: gravar depois do envio preencheria a mensagem SEGUINTE."""
    mc.send("+5543981234567", "order_accepted", {"product_name": "Croissant"})

    endpoints = _endpoints(calls)
    assert endpoints[-1].endswith("sendFlow")
    assert any(e.endswith("setCustomFieldByName") for e in endpoints[:-1])


def test_the_product_name_reaches_the_template(calls, with_stock_flow):
    """O caso concreto: sem isto, "O ___ que você pediu chegou"."""
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe(
            {"product_name": "Croissant", "cta": "Garanta o seu:", "action_url": "/p/cro"}
        ),
    )

    fields = _field_payloads(calls)
    assert fields["product_name"] == "Croissant"
    assert fields["action_url"] == "/p/cro"


def test_internal_state_never_becomes_a_customer_field(calls, with_stock_flow):
    """⚠️ Contexto inteiro no perfil do cliente vazaria estado interno para o marketing."""
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe(
            {"product_name": "Croissant", "session_key": "abc123", "sku": "CRO-001"}
        ),
    )

    fields = _field_payloads(calls)
    assert "session_key" not in fields
    assert "sku" not in fields
    assert "product_name" in fields


def test_stock_management_capability_is_persisted_only_in_purpose_scoped_note(
    calls, with_stock_flow
):
    capability = "https://shop.example/gerenciar-aviso#opaque-capability"
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe({
            "management_url": capability,
            "management_note": f"Gerenciar este aviso: {capability}",
        }),
    )

    fields = _field_payloads(calls)
    assert "management_url" not in fields
    assert fields["management_note"] == f"Gerenciar este aviso: {capability}"


def test_empty_values_are_written_to_clear_persistent_profile_state(
    calls, with_stock_flow
):
    """Ausente precisa limpar o valor anterior no perfil persistente do ManyChat."""
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe(
            {"product_name": "Croissant", "deadline_note": "", "reserve_note": "   "}
        ),
    )

    fields = _field_payloads(calls)
    assert fields["deadline_note"] == ""
    assert fields["reserve_note"] == ""


def test_a_field_failure_blocks_the_flow_before_it_can_reuse_stale_state(
    with_flow, monkeypatch
):
    seen: list[str] = []

    def _fake(endpoint, payload, config):
        seen.append(endpoint)
        if endpoint.endswith("setCustomFieldByName"):
            return {"success": False, "error": "field not found"}
        return {"success": True}

    monkeypatch.setattr(mc, "_api_call", _fake)
    monkeypatch.setattr(mc, "_get_config", lambda: {"api_token": "tok", "flow_map": {}})
    monkeypatch.setattr(mc, "_resolve_subscriber", lambda *a, **k: "sub-1")

    assert mc.send("+5543981234567", "order_accepted", {"order_ref": "A47"}) is False
    assert not any(e.endswith("sendFlow") for e in seen)


def test_without_a_flow_nothing_is_pushed(calls, db):
    """Sem template aprovado o texto é nosso (`sendContent`): campo não tem função."""
    mc.send("+5543981234567", "order_accepted", {"product_name": "Croissant"})

    endpoints = _endpoints(calls)
    assert endpoints == ["/sending/sendContent"]


# ── A quantidade que a mensagem promete ──────────────────────────────


def test_the_quantity_is_the_real_one(calls, with_stock_flow):
    """⚠️ FOMO com número só vale se o número for verdade.

    A quantidade sai da MESMA checagem de disponibilidade que libera o alerta, então o
    "ainda tenho X unidades" é o que a loja pode honrar naquele instante.
    """
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe({"product_name": "Baguete", "available_qty": "12"}),
    )

    assert _field_payloads(calls)["available_qty"] == "12"


def test_an_unknown_quantity_says_nothing(calls, with_stock_flow):
    """Canal que não sabe contar não inventa nem conserva o número anterior."""
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe({"product_name": "Baguete", "available_qty": ""}),
    )

    assert _field_payloads(calls)["available_qty"] == ""


# ── Um template, dois caminhos ───────────────────────────────────────


#: O que a mensagem de "produto disponível" precisa saber, venha de onde vier. São os
#: campos que o gestor cria no ManyChat — se um caminho parar de mandar um deles, o
#: template renderiza vazio para metade das pessoas.
SHARED_FIELDS = {
    "customer_name", "product_name", "product_sku", "available_qty",
    "availability_phrase", "product_image_url",
}


def test_both_paths_speak_the_same_vocabulary():
    """⚠️ O gatilho é UM (fornada excelente) e o público é misto: quem favoritou e quem
    pediu para avisar recebem o MESMO anúncio.

    Por isso o template é genérico — e um template genérico só funciona se os dois
    caminhos que o alimentam falarem igual. Já falaram diferente: campanha mandava
    `nome`/`stock`/`sku`, alerta mandava `customer_name`/`available_qty`/`product_sku`.
    """
    from shopman.shop.services.campaign import available_variables

    campaign_vocabulary = set(available_variables())
    assert SHARED_FIELDS <= campaign_vocabulary, SHARED_FIELDS - campaign_vocabulary


def test_the_campaign_path_sends_the_shared_fields(db, monkeypatch):
    """O handler de campanha manda os campos com os nomes compartilhados."""
    from shopman.shop.handlers import campaign as handler

    seen: list[dict] = []
    monkeypatch.setattr(handler, "_whatsapp_backend", lambda: "manychat")
    monkeypatch.setattr(
        "shopman.shop.notifications.notify",
        lambda **kw: seen.append(kw.get("context") or {}) or type("R", (), {"success": True})(),
    )

    recipient = type("R", (), {"phone": "+5543981234567", "first_name": "Pablo"})()
    content = {
        "body": "Disponível a partir das 10h",
        "variables": {
            "product_name": "Baguete", "product_sku": "BAGUETE", "available_qty": "12",
            "availability_phrase": "No momento temos 12 un. disponíveis.",
            "product_image_url": "https://cdn.example/baguete.jpg",
        },
    }
    announcement = type(
        "A", (), {"pk": 1, "body": "Disponível a partir das 10h", "content": content, "platform_results": {}}
    )()

    handler._send_to([recipient], announcement=announcement)

    assert seen, "nada foi enviado"
    assert SHARED_FIELDS <= set(seen[0]), SHARED_FIELDS - set(seen[0])
    assert seen[0]["customer_name"] == "Pablo"
    assert seen[0]["available_qty"] == "12"
    assert seen[0]["availability_phrase"] == "No momento temos 12 un. disponíveis."


def test_the_photo_url_must_be_absolute(db, settings):
    """⚠️ O cabeçalho de mídia é buscado pelos servidores da META, não pelo navegador.

    Caminho relativo não carrega lá, e o template chega sem imagem — pior, chega quebrado
    depois de aprovado. Então relativo é resolvido contra a base da loja.
    """
    from shopman.offerman.models import Product

    from shopman.shop.services.campaign import product_image_url

    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://loja.example"
    Product.objects.create(
        sku="REL-1", name="Relativo", base_price_q=100,
        image_url="/media/products/x.jpg", is_published=True, is_sellable=True,
    )

    url = product_image_url("REL-1")

    assert url.startswith("http"), url
    assert url.endswith("/media/products/x.jpg")


def test_an_absolute_photo_is_left_alone(db):
    from shopman.offerman.models import Product

    from shopman.shop.services.campaign import product_image_url

    Product.objects.create(
        sku="ABS-1", name="Absoluto", base_price_q=100,
        image_url="https://cdn.example/x.jpg", is_published=True, is_sellable=True,
    )

    assert product_image_url("ABS-1") == "https://cdn.example/x.jpg"


def test_a_product_without_a_photo_sends_nothing(db):
    """Vazio é melhor que foto quebrada: o template renderiza sem o cabeçalho."""
    from shopman.offerman.models import Product

    from shopman.shop.services.campaign import product_image_url

    Product.objects.create(
        sku="NOPIC-1", name="Sem foto", base_price_q=100,
        is_published=True, is_sellable=True,
    )

    assert product_image_url("NOPIC-1") == ""


def test_without_a_store_base_a_relative_photo_is_dropped(db, settings):
    """⚠️ Sem base não há como absolutizar — e meia URL na Meta é imagem quebrada."""
    from shopman.offerman.models import Product

    from shopman.shop.services.campaign import product_image_url

    settings.SHOPMAN_STOREFRONT_BASE_URL = ""
    Product.objects.create(
        sku="REL-2", name="Relativo", base_price_q=100,
        image_url="/media/products/y.jpg", is_published=True, is_sellable=True,
    )

    assert product_image_url("REL-2") == ""


def test_no_two_variables_carry_the_same_value(db):
    """⚠️ Havia `sku` E `product_sku`, mesmo valor, as duas anunciadas ao gestor.

    O vocabulário existe para ser pequeno: duas formas de escrever a mesma coisa garantem
    que metade dos modelos use uma e metade a outra, e que um dia alguém "conserte" só uma.
    """
    from shopman.offerman.models import Product

    from shopman.shop.services.campaign import available_variables, resolve_variables

    Product.objects.create(
        sku="DUP-1", name="Pão", base_price_q=500, is_published=True, is_sellable=True
    )
    resolved = resolve_variables({"sku": "DUP-1"})

    by_value: dict[str, list[str]] = {}
    for name in available_variables():
        value = str(resolved.get(name) or "")
        if value:
            by_value.setdefault(value, []).append(name)

    repeated = {value: names for value, names in by_value.items() if len(names) > 1}
    assert not repeated, f"variáveis diferentes com o mesmo valor: {repeated}"


def test_the_personal_access_link_is_never_written_into_the_profile(
    calls, with_stock_flow
):
    """⚠️ O link pessoal é a CHAVE DE LOGIN do cliente, com validade de horas.

    Como campo personalizado, ele passava a viver em texto claro dentro do perfil dele
    numa ferramenta SaaS de marketing — legível por qualquer pessoa com acesso à conta,
    e utilizável enquanto o cliente não clicasse. Quem chama informa o link COMUM, e é
    ele que sai: a CTA continua resolvendo, sem a chave junto.
    """
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe({
            "action_url": "https://loja.example.com/a?t=segredo-de-login",
            "action_url_public": "/p/cro",
        }),
    )

    fields = _field_payloads(calls)
    assert fields["action_url"] == "/p/cro"
    assert "segredo-de-login" not in str(calls)


def test_a_caller_that_forgets_the_common_link_still_does_not_leak(
    calls, with_stock_flow
):
    """A recusa é estrutural: token na query não sai, com ou sem link comum informado.

    Botão em branco é o lado seguro de "gravar a chave de login do cliente num SaaS".
    """
    mc.send(
        "+5543981234567",
        "stock_arrived",
        _stock_probe({"action_url": "https://loja.example.com/a?t=segredo-de-login"}),
    )

    assert _field_payloads(calls)["action_url"] == ""
    assert "segredo-de-login" not in str(calls)


@pytest.fixture
def with_order_flow(db):
    """Flows dos três links pessoais, cada um com seu contrato mínimo."""
    from shopman.shop.models import NotificationTemplate

    for event in ("order_accepted", "payment_requested", "waitlist_released"):
        NotificationTemplate.objects.create(
            event=event, subject="x", body="y",
            whatsapp_flow_ns=f"content20260101120000_{event}",
        )


def test_order_buttons_use_the_safe_raw_ref_never_personal_access_links(
    calls, with_order_flow
):
    """Botão aprovado usa prefixo fixo + `order_ref`, nunca um link de sessão."""
    assert mc.send(
        "+5543981234567",
        "order_accepted",
        {
            "order_ref": "NB-1042",
            "tracking_url": "https://menu.example.com/a?t=segredo-de-login",
            "tracking_url_public": "https://menu.example.com/pedido/NB-1042",
        },
    )["success"] is True
    fields = _field_payloads(calls)
    assert fields["order_ref"] == "NB-1042"
    assert "tracking_url" not in fields

    from django.core.cache import cache

    cache.clear()
    calls.clear()
    assert mc.send(
        "+5543981234567",
        "payment_requested",
        {
            "order_ref": "NB-1042",
            "customer_name": "Cliente",
            "payment_url": "https://menu.example.com/a?t=outro-segredo",
            "payment_url_public": "https://menu.example.com/pedido/NB-1042",
        },
    )["success"] is True
    fields = _field_payloads(calls)
    assert fields["order_ref"] == "NB-1042"
    assert "payment_url" not in fields

    cache.clear()
    calls.clear()
    assert mc.send(
        "+5543981234567",
        "waitlist_released",
        {
            "order_ref": "NB-1042",
            "customer_name": "Cliente",
            "reorder_url": "https://menu.example.com/a?t=terceiro-segredo",
            "reorder_url_public": "https://menu.example.com/conta/pedidos",
        },
    )["success"] is True
    fields = _field_payloads(calls)
    assert fields["order_ref_short"] == "1042"
    assert "reorder_url" not in fields
    assert "segredo" not in str(calls)


def test_the_public_twin_never_travels_on_its_own(calls, with_order_flow):
    """A gêmea é insumo do filtro, não variável de template.

    Se ela viajasse, o gestor veria dois campos com o mesmo link no perfil do cliente e
    um dia mapearia o errado no ManyChat.
    """
    mc.send(
        "+5543981234567",
        "order_accepted",
        {
            "order_ref": "NB-1042",
            "tracking_url": "https://menu.example.com/a?t=segredo-de-login",
            "tracking_url_public": "https://menu.example.com/pedido/NB-1042",
        },
    )

    assert "tracking_url_public" not in _field_payloads(calls)
