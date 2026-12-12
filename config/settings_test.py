"""Settings da SUÍTE DE TESTES — herméticos ao ambiente do desenvolvedor.

``config/settings.py`` lê ``os.environ`` (e o ``.env`` local, via ``load_dotenv``)
no import. Isso é correto para runtime, mas contaminava os testes: um ``.env``
com credenciais reais (Comtele/EFI/iFood) tirava adapters do modo inerte, e por
aí vai — o resultado da suíte dependia da máquina.

Este módulo (apontado por ``DJANGO_SETTINGS_MODULE`` no ``pyproject.toml``)
importa o settings base e RE-PINA todo valor env-sensível que muda comportamento
testado para o baseline canônico do CI (``.github/workflows/runtime-gate.yml``:
``DJANGO_DEBUG=true`` e nenhuma outra env de comportamento). Assim ``make test``
produz o mesmo resultado em qualquer máquina, com qualquer ``.env``.

O que fica DELIBERADAMENTE sem pino (eixos legítimos de execução, não
contaminação):

* ``DATABASES``/``REDIS_URL`` — o gate de runtime roda a MESMA suíte contra
  PostgreSQL + Redis via ``DATABASE_URL``/``REDIS_URL`` (ver ``make test-runtime``).
* ``SECRET_KEY``/``ALLOWED_HOSTS`` — inertes em teste (o test client usa
  ``testserver``, adicionado por ``setup_test_environment``).
* ``MAILERS`` — o ``setup_test_environment()`` do Django reescreve TODO alias
  para ``{"BACKEND": locmem}``. ⚠️ Ele apaga as ``OPTIONS`` junto: dentro da
  suíte o mailer ``default`` não tem host, porta nem timeout, e um teste que
  precise deles declara o ``MAILERS`` do próprio cenário.
* ``LOGGING`` — só formatação; ``caplog`` captura records, não formato.

Os ``@override_settings`` por teste continuam funcionando normalmente: eles
empilham por cima deste baseline e restauram para ele.
"""

from __future__ import annotations

import os

# ── Baseline ANTES do import do settings base ────────────────────────────────
# O settings base decide coisas NO IMPORT a partir destas envs (asserts de
# produção, blocos `if DEBUG:`, init do Sentry). `load_dotenv(override=False)`
# não sobrescreve chaves já presentes em os.environ, então forçar aqui vence
# tanto o shell quanto o `.env` local.
os.environ["DJANGO_DEBUG"] = "true"  # como no runtime-gate.yml
os.environ["SENTRY_DSN"] = ""  # a suíte nunca inicializa o Sentry
os.environ["SHOPMAN_MEDIA_STORAGE"] = "local"  # a suíte nunca escreve no R2 (config/media_storage.py)

from config.settings import *  # noqa: E402,F403 — base primeiro, pinos depois

# ── Flags de comportamento (runtime) ─────────────────────────────────────────
SHOPMAN_ENVIRONMENT = "development"
# A suíte nasce sem chave antiga: um `.env` de desenvolvedor não pode mudar o que
# um código de comprovante aceita. A rotação é provada com `override_settings`.
SECRET_KEY_FALLBACKS = []
SHOPMAN_MARKETING_OUTBOX_CONSUMER_ENABLED = False
SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED = False
SHOPMAN_MARKETING_PUBLICATION_CANARY_ENABLED = False
SHOPMAN_MARKETING_SIMULATION_ENABLED = False
SHOPMAN_MARKETING_DELIVERY_ADAPTERS = {}
SHOPMAN_MARKETING_WHATSAPP_MODE = "blocked"
SHOPMAN_MARKETING_WHATSAPP_CANARY_CUSTOMER_REFS = ()
SHOPMAN_MANYCHAT_FLOW_SETTLE_SECONDS = 120
SHOPMAN_MARKETING_INSTAGRAM_PUBLICATION_ENABLED = False
SHOPMAN_MARKETING_FACEBOOK_PUBLICATION_ENABLED = False
SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED = False
SHOPMAN_MARKETING_MEDIA_PROBE_ENABLED = False
SHOPMAN_MARKETING_WHATSAPP_DELIVERY_ENABLED = False
SHOPMAN_MARKETING_TARGET_HMAC_KEY = "test-only-marketing-target-hmac-key"
SHOPMAN_MARKETING_TARGET_HMAC_KEY_VERSION = 1
SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY = "test-only-privacy-receipt-hmac-key-v1"
SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY_VERSION = 1
SHOPMAN_PRIVACY_RECEIPT_HMAC_PREVIOUS_KEYS = {}
# ⚠️ TRUE, que é o valor do STAGING (.do/app.staging-subdomains.yaml).
#
SHOPMAN_ADMIN_REQUIRE_2FA = False
SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q = 0
STOREFRONT_TRACKING_POLL_SECONDS = 30
STOCKMAN_ALERT_COOLDOWN_MINUTES = 60
GOOGLE_MAPS_API_KEY = ""
GOOGLE_MAPS_BROWSER_API_KEY = ""
GOOGLE_MAPS_SERVER_API_KEY = ""

# ⚠️ Base de cidade DESLIGADA por padrão na suíte, e explicitamente: o default de
# `config/settings.py` aponta para `<BASE_DIR>/data/GeoLite2-City.mmdb`, e uma máquina que
# tivesse esse arquivo faria os testes lerem a base real — verde aqui, vermelho na CI, ou
# pior, o contrário. Quem testa a cidade aponta para uma fixture com `settings.GEOIP_...`
# e chama `ip_location.reset_reader_cache()`.
GEOIP_CITY_DATABASE_PATH = ""
GEOIP_CITY_MAX_ACCURACY_RADIUS_KM = 50

# ── Adapters e seams plugáveis ───────────────────────────────────────────────
SHOPMAN_PAYMENT_ADAPTERS = {
    "pix": "shopman.shop.adapters.payment_mock",
    # Cartão aponta para o gateway real, como em produção — não existe cartão
    # simulado. As chaves do Stripe são vazias aqui, e `_get_stripe()` levanta
    # `StripeNotConfigured` ANTES de qualquer chamada de rede: quem testa cartão
    # de propósito faz patch de `payment_stripe._get_stripe`, e quem esbarra em
    # cartão sem querer recebe falha fechada, nunca uma autorização de mentira.
    "card": "shopman.shop.adapters.payment_stripe",
    "cash": None,
    "external": None,
}
# A suíte É um ambiente de gateway simulado — quase todo teste de pagamento roda
# no `payment_mock`. O valor honesto aqui é `True`, e ele passou a importar
# quando a env virou porta de RUNTIME no adapter (antes ela só alimentava o
# check de deploy `SHOPMAN_E003`, então o pino em `False` não custava nada).
# O runner do Django força `settings.DEBUG = False` durante os testes, então sem
# este opt-in o simulador se recusaria a rodar na própria suíte.
#
# ⚠️ Isto NÃO afrouxa o guarda: a porta fechada é testada de propósito, com
# `@override_settings(DEBUG=False, SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS=False)`
# em `shop/tests/test_payment_never_authorized_without_gateway.py`.
SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS = True
SHOPMAN_MOCK_PIX_AUTO_CONFIRM = False
SHOPMAN_MOCK_PIX_CONFIRM_DELAY_SECONDS = 10
SHOPMAN_NOTIFICATION_ADAPTERS = {
    "manychat": "shopman.shop.adapters.notification_manychat",
    "email": "shopman.shop.adapters.notification_email",
    "console": "shopman.shop.adapters.notification_console",  # DEBUG=true no CI
}
SHOPMAN_FISCAL_ADAPTER = None
SHOPMAN_FISCAL_EMISSION_RESOLVER = (
    "shopman.shop.fiscal_resolvers.on_request_or_tax_id,"
    "shopman.shop.fiscal_resolvers.on_requested_receipt,"
    "shopman.shop.fiscal_resolvers.intermediated_sale"
)
SHOPMAN_COURIER_ADAPTER = None
SHOPMAN_CUSTOMER_STRATEGY_MODULES = []
STOCKMAN["SKU_VALIDATOR"] = "shopman.shop.adapters.sku_validator.ComposedSkuValidator"  # noqa: F405
STOCKMAN["STRICT_SHELF_LIFE_WINDOW"] = False  # noqa: F405
GUESTMAN = {"ORDER_HISTORY_BACKEND": "shopman.guestman.adapters.orderman.OrdermanOrderHistoryBackend"}
OFFERMAN["PROJECTION_BACKENDS"] = {}  # noqa: F405 — IFOOD_CATALOG_PROJECTION desligado

# Trava de segurança dos adapters externos: sem opt-in de envio real na suíte.
SHOPMAN_ALLOW_EXTERNAL_IN_DEBUG = False
SHOPMAN_SMS_ALLOW_IN_DEBUG = False
SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG = False
SHOPMAN_WHATSAPP_ALLOW_IN_DEBUG = False
SHOPMAN_MACHINE_ALLOW_IN_DEBUG = False

# ── Credenciais externas: SEMPRE vazias na suíte (adapters inertes/no-op) ────
MANYCHAT_API_TOKEN = ""
MANYCHAT_WEBHOOK_SECRET = ""
MANYCHAT_WHATSAPP_ID_FIELD_ID = ""
SHOPMAN_MARKETING_META.update(  # noqa: F405
    page_id="",
    ig_user_id="",
    page_access_token="",
)
SHOPMAN_MARKETING_GOOGLE.update(  # noqa: F405
    access_token="",
    client_id="",
    client_secret="",
    refresh_token="",
    account_id="",
    location_id="",
)
SHOPMAN_MANYCHAT.update(  # noqa: F405
    api_token="",
    base_url="https://api.manychat.com/fb",
    timeout=15,
    whatsapp_id_field_id="",
    resolver="shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve",
    otp_resolver=(
        "shopman.guestman.contrib.manychat.resolver."
        "ManychatSubscriberResolver.resolve_active_customer"
    ),
)
SHOPMAN_MARKETING_TEST_TARGETS = {}
SHOPMAN_MARKETING_SIMULATION_IGNORE_QUIET_HOURS = False
SHOPMAN_MARKETING_SIMULATION_FLOWS = ()
SHOPMAN_WHATSAPP.update(  # noqa: F405
    VERIFY_TOKEN="",
    STOREFRONT_URL="",
    PHONE_NUMBER_ID="",
    ACCESS_TOKEN="",
    GRAPH_VERSION=GRAPH_API_VERSION,  # noqa: F405
    DEFAULT_LANG="pt_BR",
    timeout=15,
    templates={},
)
SHOPMAN_WA_VERIFY.update(  # noqa: F405
    number="",
    access_message_template="#menu {code}",
)
SHOPMAN_SMS.update(  # noqa: F405
    api_key="",
    route="",
    tag="shopman-otp",
    account_sid="",
    auth_token="",
    from_number="",
    messaging_service_sid="",
    code_message="",
    timeout=15,
)
SHOPMAN_IFOOD.update(  # noqa: F405
    webhook_token="",
    merchant_id="",
    client_id="",
    client_secret="",
    api_base="https://merchant-api.ifood.com.br",
    timeout=30,
    catalog_category_map={},
    catalog_default_category="",
    webhook_hmac_secret="",
)
SHOPMAN_MACHINE.update(  # noqa: F405
    base_url="https://api.taximachine.com.br/api/integracao",
    details_base="https://api.taximachine.com.br/api/integracao/v1",
    username="",
    password="",
    api_key="",
    webhook_token="",
    forma_pagamento="F",
    retorno=False,
    timeout=15,
)
STRIPE_PUBLISHABLE_KEY = ""
STRIPE_SECRET_KEY = ""
SHOPMAN_STRIPE.update(  # noqa: F405
    publishable_key="",
    secret_key="",
    webhook_secret="",
    capture_method="manual",
    domain="http://localhost:8000",
)
SHOPMAN_EFI.update(  # noqa: F405
    sandbox=True,
    client_id="",
    client_secret="",
    certificate_path="",
    pix_key="",
)
SHOPMAN_EFI_WEBHOOK.update(  # noqa: F405
    webhook_token="",
    mtls_header="HTTP_X_SSL_CLIENT_VERIFY",
)
SHOPMAN_FOCUS_NFE.update(  # noqa: F405
    environment="homologacao",
    token="",
    cnpj_emitente="",
    serie_nfce="",
    completa_nfce="1",
    local_destino_nfce="1",
    presenca_comprador_nfce="1",
    modalidade_frete_nfce="9",
    natureza_operacao="VENDA AO CONSUMIDOR",
    default_cfop_nfce="5102",
    timeout=30,
    base_url="",
)
SHOPMAN_PURCHASE_INVOICE_READER = ""  # noqa: F405
SHOPMAN_PURCHASE_NFE.update(  # noqa: F405
    environment="homologacao",
    uf="41",
    recipient_document="",
    certificate_path="",
    certificate_pfx_base64="",
    certificate_password="",
    auto_manifest_ciencia=False,
    xml_dir="",
    fuzzy_match_min_score=87,
)

# ── Doorman (chaves env-derivadas; o resto do dict fica como no base) ────────
DOORMAN.update(  # noqa: F405
    DEFAULT_DOMAIN="localhost:8000",
    USE_HTTPS=False,
    ACCESS_LINK_API_KEY="",
    MESSAGE_SENDER_CLASS="shopman.doorman.senders.ConsoleSender",
    IDENTITY_RESOLVER_CLASS="shopman.guestman.adapters.auth.IdentityResolver",
    MANYCHAT_IDENTITY_BRIDGE_CLASS="shopman.guestman.adapters.auth.ManychatIdentityBridge",
    DELIVERY_CHAIN=["sms", "console"],  # DEBUG=true, ambiente development
    ACCESS_LINK_ENTRY_URL="",
)

# ── Superfícies / URLs públicas ──────────────────────────────────────────────
SHOPMAN_STOREFRONT_BASE_URL = ""
SHOPMAN_POS_BASE_URL = ""
SHOPMAN_ORDERS_BASE_URL = ""
SHOPMAN_KDS_BASE_URL = ""
SHOPMAN_PRODUCTION_BASE_URL = ""
SHOPMAN_PURCHASE_BASE_URL = ""
SHOPMAN_SURFACE_URLS = {}
SHOPMAN_POS_CHANNEL_REF = "pdv"
SHOPMAN_OPERATOR_COOKIE_DOMAIN = ""
SHOPMAN_OPERATOR_API_HOST = ""

# ── DRF: rate limit no default do CI ─────────────────────────────────────────
REST_FRAMEWORK["DEFAULT_THROTTLE_RATES"] = {  # noqa: F405
    "anon": "120/minute",
    "pos_customer_search": "10000/minute",
    "marketing_audience_user": "10000/minute",
    "marketing_audience_shop": "10000/minute",
    "marketing_dangerous_user": "10000/minute",
    "marketing_dangerous_shop": "10000/minute",
    "marketing_fire_user": "10000/hour",
    "marketing_fire_shop": "10000/day",
    "marketing_ai": "10000/hour",
}

SHOPMAN_MARKETING_AI_ASSIST_V2 = False
SHOPMAN_MARKETING_AI_PROVIDER_POLICY_APPROVED = False
