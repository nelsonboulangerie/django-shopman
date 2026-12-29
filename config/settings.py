"""
Django settings for the Shopman project.
"""

import json
import os
from base64 import b64decode
from pathlib import Path

from dotenv import load_dotenv

from config.media_storage import media_storage

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

load_dotenv(Path(BASE_DIR) / ".env")


def _csv_env_list(name: str, default: str = "") -> list[str]:
    """Parse a comma-separated env var into a clean list."""
    raw = os.environ.get(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


def _secret_key_fallbacks() -> list[str]:
    """As chaves antigas da ``SECRET_KEY``: uma por linha, ou uma lista JSON.

    Vírgula NÃO separa: uma chave pode conter vírgula, e partir a chave em duas
    transformaria a rotação em queda de sessão. Para várias chaves numa linha só
    de env, use ``["antiga-1", "antiga-2"]``.
    """
    raw = os.environ.get("DJANGO_SECRET_KEY_FALLBACKS", "").strip()
    if not raw:
        return []
    if raw.startswith("["):
        try:
            value = json.loads(raw)
        except ValueError:
            value = None
        if isinstance(value, list) and all(isinstance(item, str) for item in value):
            return [item.strip() for item in value if item.strip()]
    return [line.strip() for line in raw.splitlines() if line.strip()]


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.lower() in ("true", "1", "yes")


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


def _env_int_or_raw(name: str, default: int) -> int | str:
    """Parse an integer without hiding an explicitly invalid deployment value."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip()
    try:
        return int(value)
    except ValueError:
        return value


def _materialized_secret_file(*, content: str, filename: str) -> str:
    secret_dir = Path(os.environ.get("SHOPMAN_RUNTIME_SECRET_DIR", "/tmp/shopman-secrets"))
    secret_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    secret_path = secret_dir / filename
    if not secret_path.exists() or secret_path.read_text() != content:
        secret_path.write_text(content)
        secret_path.chmod(0o600)
    return str(secret_path)


def _efi_certificate_path() -> str:
    configured_path = os.environ.get("EFI_CERTIFICATE_PATH", "").strip()
    if configured_path:
        return configured_path

    encoded = (
        os.environ.get("EFI_CERTIFICATE_PEM_BASE64", "").strip() or os.environ.get("EFI_CERTIFICATE_BASE64", "").strip()
    )
    if encoded:
        pem = b64decode(encoded).decode("utf-8")
        return _materialized_secret_file(content=pem, filename="efi_certificate.pem")

    pem = os.environ.get("EFI_CERTIFICATE_PEM", "").strip()
    if pem:
        return _materialized_secret_file(content=pem.replace("\\n", "\n"), filename="efi_certificate.pem")

    return ""


# ⚠️ PRODUÇÃO: Definir via DJANGO_SECRET_KEY env var. NUNCA usar o default.
SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-secret-key-not-for-production")

# Chaves antigas aceitas durante a troca da SECRET_KEY (Django ≥ 4.1), uma por
# linha (ou lista JSON na mesma linha). O Django lê as sessões, cookies assinados
# e tokens com a chave atual e, se não conferir, com cada uma destas. É o que
# permite girar a chave sem derrubar quem já está logado: publique a chave nova
# em DJANGO_SECRET_KEY com a anterior aqui, espere a vida útil das sessões e então
# esvazie esta env. Vírgula não separa: uma chave pode conter vírgula.
# Sem ela, trocar a chave invalida todo cookie assinado e toda sessão de uma vez.
SECRET_KEY_FALLBACKS = _secret_key_fallbacks()

# ⚠️ PRODUÇÃO: Definir DJANGO_DEBUG=false (default já é false)
DEBUG = _env_bool("DJANGO_DEBUG", False)


# Ambiente é decisão EXPLÍCITA, nunca inferida de texto livre. `staging` só
# existe se o spec de deploy (.do/*.yaml) disser `SHOPMAN_ENVIRONMENT=staging`
# — um host de staging esquecido em DJANGO_ALLOWED_HOSTS não pode rebaixar
# produção, porque `staging` desliga as travas de refresh_seed_dates/
# qa_scenarios/seed --flush/import_backup. Ausência da env fora de DEBUG falha
# FECHADO: production, nunca staging.
SHOPMAN_ENVIRONMENT = (
    os.environ.get(
        "SHOPMAN_ENVIRONMENT",
        "development" if DEBUG else "production",
    )
    .strip()
    .lower()
)

# Pilha de teste local (#2585): uma pasta de controle que a suíte de operador escreve.
# ``clock`` fixa o "agora" do Django (config/test_clock.py) e o adapter fiscal de
# simulação (shopman/shop/adapters/fiscal_simulated.py) guarda nela as notas e o
# roteiro de recusa. É infraestrutura de teste, não configuração de loja, e só sobe
# em DEBUG fora de produção: o relógio troca ``timezone.now`` do processo inteiro.
TEST_STACK_CONTROL_DIR = os.environ.get("TEST_STACK_CONTROL_DIR", "").strip() or None
if TEST_STACK_CONTROL_DIR:
    if not DEBUG or SHOPMAN_ENVIRONMENT == "production":
        raise RuntimeError(
            "TEST_STACK_CONTROL_DIR é da pilha de teste local: só sobe com DJANGO_DEBUG=true "
            "e fora de produção. Apague a variável."
        )
    from config.test_clock import install as _install_test_clock

    _install_test_clock(Path(TEST_STACK_CONTROL_DIR) / "clock")

# Expand/canary flags. Approval may persist a transactional outbox, but neither
# boundary hands work to a provider until its independent switch is explicit.
SHOPMAN_MARKETING_OUTBOX_CONSUMER_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_OUTBOX_CONSUMER_ENABLED",
    False,
)
SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_DELIVERY_CONSUMER_ENABLED",
    False,
)
SHOPMAN_MARKETING_SIMULATION_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_SIMULATION_ENABLED",
    False,
)
# One-shot public publication canaries are deliberately independent from the
# batch consumers.  The management command still requires an exact outbox ref,
# its platform switch and an explicit consequence phrase before provider I/O.
SHOPMAN_MARKETING_PUBLICATION_CANARY_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_PUBLICATION_CANARY_ENABLED",
    False,
)
# Local rehearsal affordances remain inert unless the final delivery adapter is
# itself a hermetic simulator. Production must never gain either capability by
# setting one flag in isolation.
SHOPMAN_MARKETING_SIMULATION_IGNORE_QUIET_HOURS = False
SHOPMAN_MARKETING_SIMULATION_FLOWS: tuple[tuple[str, str], ...] = ()
SHOPMAN_MARKETING_DELIVERY_ADAPTERS: dict[str, str | None] = {}
SHOPMAN_MARKETING_INSTAGRAM_PUBLICATION_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_INSTAGRAM_PUBLICATION_ENABLED", False
)
SHOPMAN_MARKETING_FACEBOOK_PUBLICATION_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_FACEBOOK_PUBLICATION_ENABLED", False
)
SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED", False
)
SHOPMAN_MARKETING_TIKTOK_PUBLICATION_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_TIKTOK_PUBLICATION_ENABLED", False
)
# Mensagem direta de campanha por WhatsApp (ManyChat, ADR-009) no ledger durável.
# A flag só REGISTRA o adapter: quem recebe continua decidido por
# SHOPMAN_MARKETING_WHATSAPP_MODE (blocked/canary/open) na última porta.
SHOPMAN_MARKETING_WHATSAPP_DELIVERY_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_WHATSAPP_DELIVERY_ENABLED", False
)

# Continuum 0.2 — piloto conservador do cardápio. Tudo nasce desligado. O
# consumidor Nuxt tem flag própria e, sem snapshot, volta ao fetch monolítico.
# O kill switch domina as duas flags Django e fecha o endpoint imediatamente.
SHOPMAN_CONTINUUM = {
    "catalog_shadow_enabled": _env_bool("SHOPMAN_CONTINUUM_CATALOG_SHADOW_ENABLED", False),
    "catalog_snapshot_enabled": _env_bool("SHOPMAN_CONTINUUM_CATALOG_SNAPSHOT_ENABLED", False),
    "kill_switch": _env_bool("SHOPMAN_CONTINUUM_KILL_SWITCH", False),
    "fresh_for_ms": int(os.environ.get("SHOPMAN_CONTINUUM_FRESH_FOR_MS", "30000")),
    # Mesmo que um callback on_commit/signal se perca, o primeiro request depois
    # desta janela volta à fonte canônica. O default acompanha fresh_for_ms para
    # que um snapshot nunca seja renovado como fresco sem revalidação do banco.
    "reconcile_after_ms": int(os.environ.get("SHOPMAN_CONTINUUM_RECONCILE_AFTER_MS", "300000")),
    "stale_if_error_ms": int(os.environ.get("SHOPMAN_CONTINUUM_STALE_IF_ERROR_MS", "120000")),
    "snapshot_cache_seconds": int(os.environ.get("SHOPMAN_CONTINUUM_SNAPSHOT_CACHE_SECONDS", "300")),
    "limits": {
        "max_compressed_response_bytes": 262_144,
        "max_decoded_response_bytes": 1_048_576,
        "max_response_head_bytes": 65_536,
        "max_request_head_bytes": 65_536,
        "max_request_identifier_bytes": 16_384,
        "max_json_nodes": 100_000,
        "max_json_depth": 64,
        "max_result_bytes": 1_048_576,
        "max_resident_bytes": 4_194_304,
        "max_decompression_ratio_milli": 20_000,
        "max_decompression_ms": 1_000,
        "max_repair_attempts": 3,
        "max_retry_ms": 30_000,
    },
}
SHOPMAN_MARKETING_TARGET_HMAC_KEY = os.environ.get(
    "SHOPMAN_MARKETING_TARGET_HMAC_KEY",
    "",
).strip()
SHOPMAN_MARKETING_TARGET_HMAC_KEY_VERSION = max(
    1,
    _env_int("SHOPMAN_MARKETING_TARGET_HMAC_KEY_VERSION", 1),
)
# Recibos de direitos de dados usam segredo próprio e versionado. A chave
# anterior permanece no keyring durante a retenção dos recibos para que replay
# e prova de idempotência sobrevivam a rotações sem reutilizar SECRET_KEY.
SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY = os.environ.get(
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY",
    "",
).strip()
SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY_VERSION = _env_int_or_raw(
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_KEY_VERSION",
    1,
)
SHOPMAN_PRIVACY_RECEIPT_HMAC_PREVIOUS_KEYS = os.environ.get(
    "SHOPMAN_PRIVACY_RECEIPT_HMAC_PREVIOUS_KEYS",
    "{}",
).strip()

# ⚠️ PRODUÇÃO: Restringir a domínios reais. "*" é apenas para desenvolvimento.
ALLOWED_HOSTS = os.environ.get("DJANGO_ALLOWED_HOSTS", "*").split(",")

CSRF_TRUSTED_ORIGINS = [
    origin.strip() for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",") if origin.strip()
]

# SameSite explícito (não confiar no default do Django): os BFFs Nuxt
# auto-preenchem o token CSRF a partir do cookie (surfaces/*/server/utils/
# djangoProxy.ts), então a defesa CSRF real contra requests cross-site é o
# SameSite=Lax destes cookies. NUNCA mudar para "None" sem revisar essa cadeia.
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"

_trust_forwarded_proto = os.environ.get(
    "DJANGO_TRUST_X_FORWARDED_PROTO",
    "true" if not DEBUG else "false",
).lower() in ("true", "1", "yes")
if _trust_forwarded_proto:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True

if DEBUG:
    # Permitir os domínios públicos do ngrok ao expor o dev server.
    # ALLOWED_HOSTS recebe os padrões explicitamente para funcionar mesmo quando
    # DJANGO_ALLOWED_HOSTS está restrito no .env. O prefixo "." cobre qualquer subdomínio.
    ALLOWED_HOSTS += [
        ".ngrok-free.app",
        ".ngrok-free.dev",
        ".ngrok.io",
        ".ngrok.app",
        ".trycloudflare.com",
    ]
    CSRF_TRUSTED_ORIGINS += [
        "https://*.ngrok-free.app",
        "https://*.ngrok-free.dev",
        "https://*.ngrok.io",
        "https://*.ngrok.app",
        "https://*.trycloudflare.com",
        # Portas de dev das superfícies Nuxt — a MESMA lista de `dev_port` em
        # surfaces/registry.json (a trava de registro confere): loja :3000 ·
        # Central :3001 · PDV :3002 · Cozinha :3003 · Gestor :3004 ·
        # Produção :3005 · Marketing :3006 · B.I. :3007 · Compras :3008.
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3001",
        "http://127.0.0.1:3001",
        "http://localhost:3002",
        "http://127.0.0.1:3002",
        "http://localhost:3003",
        "http://127.0.0.1:3003",
        "http://localhost:3004",
        "http://127.0.0.1:3004",
        "http://localhost:3005",
        "http://127.0.0.1:3005",
        "http://localhost:3006",
        "http://127.0.0.1:3006",
        "http://localhost:3007",
        "http://127.0.0.1:3007",
        "http://localhost:3008",
        "http://127.0.0.1:3008",
        "http://localhost:3009",
        "http://127.0.0.1:3009",
    ]

SHOPMAN_INSTANCE_APPS = _csv_env_list("SHOPMAN_INSTANCE_APPS")

INSTALLED_APPS = [
    # Daphne — replaces runserver with ASGI handler so django-eventstream's
    # SSE views can stream without monopolizing a worker. MUST be at the top
    # so its `runserver` overrides the staticfiles one.
    "daphne",
    # Unfold admin theme (MUST be before django.contrib.admin)
    "unfold",
    "unfold.contrib.filters",
    "unfold.contrib.forms",
    # Django core
    "django.contrib.contenttypes",
    "django.contrib.auth",
    "django.contrib.admin",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # CustomerInsight declares a PostgreSQL GinIndex. Django requires this app
    # to be installed so its backend-specific index checks are registered.
    "django.contrib.postgres",
    # Third-party
    "csp",
    "taggit",
    "rest_framework",
    "drf_spectacular",
    "import_export",
    "unfold.contrib.import_export",
    "django_ratelimit",
    "django_eventstream",
    "simple_history",
    # 2FA (django-otp) — TOTP devices for admin step-up (gated by SHOPMAN_ADMIN_REQUIRE_2FA)
    "django_otp",
    "django_otp.plugins.otp_totp",
    "django_otp.plugins.otp_static",
    # Shopman core apps
    "shopman.refs",
    "shopman.utils",
    "shopman.watchman",
    "shopman.offerman",
    "shopman.stockman",
    "shopman.craftsman",
    "shopman.orderman",
    "shopman.payman",
    "shopman.guestman",
    "shopman.doorman",
    "shopman.buyman",
    "shopman.fiscalman",
    "shopman.cashman",
    # Shopman core integration contribs
    "shopman.craftsman.contrib.stockman",
    "shopman.craftsman.contrib.formula",
    # Shopman core Unfold contribs
    "shopman.refs.contrib.admin_unfold",
    "shopman.offerman.contrib.admin_unfold",
    "shopman.fiscalman.contrib.offerman",
    # Social PIM tab — must run AFTER fiscalman so both tabs stack on ProductAdmin.
    "shopman.offerman.contrib.social",
    "shopman.stockman.contrib.admin_unfold",
    "shopman.craftsman.contrib.admin_unfold",
    "shopman.payman.contrib.admin_unfold",
    "shopman.buyman.contrib.admin_unfold",
    "shopman.cashman.contrib.admin_unfold",
    "shopman.stockman.contrib.alerts",
    "shopman.guestman.contrib.consent",
    "shopman.guestman.contrib.identifiers",
    "shopman.guestman.contrib.insights",
    "shopman.guestman.contrib.loyalty",
    "shopman.guestman.contrib.preferences",
    "shopman.guestman.contrib.timeline",
    "shopman.guestman.contrib.merge",
    "shopman.guestman.contrib.admin_unfold",
    "shopman.doorman.contrib.admin_unfold",
    # Shopman orchestrator
    "shopman.shop",
    # Shopman surfaces
    "shopman.storefront",
    "shopman.backstage",
    # Deployment app — deployment-level tooling (the `seed` command). No models.
    "config",
    # Optional instance/distribution apps
    *SHOPMAN_INSTANCE_APPS,
]

# Watchman is the shared execution contract for local probes, CI diagnostics and
# management commands. Shopman-specific adapters stay in the host layer; public
# URLs and their rate limiter remain in shopman.shop.
WATCHMAN = {
    "CHECKS": [
        "shopman.watchman.checks.ProcessCheck",
        "shopman.shop.watchman_checks.PoolCheck",
        "shopman.shop.watchman_checks.DatabaseCheck",
        "shopman.shop.watchman_checks.CacheCheck",
        "shopman.shop.watchman_checks.MigrationsCheck",
        "shopman.shop.watchman_checks.DatabaseAheadCheck",
        "shopman.shop.watchman_checks.QueueCheck",
        "shopman.shop.watchman_checks.IfoodPollingCheck",
        "shopman.shop.watchman_checks.RecipeUnitsCheck",
        "shopman.shop.watchman_checks.CourierWebhooksCheck",
        "shopman.shop.watchman_checks.WebOperatorCheck",
        "shopman.shop.watchman_checks.MerchantListingsCheck",
        "shopman.shop.watchman_checks.SearchSoft404Check",
        "shopman.shop.watchman_checks.CestCheckedCheck",
        "shopman.shop.watchman_checks.NcmIngestCheck",
        "shopman.shop.watchman_checks.FiscalCodesCheck",
        "shopman.storefront.watchman_checks.ConciergeReadingCheck",
        "shopman.storefront.watchman_checks.LoginCodeDeliveryCheck",
        "shopman.backstage.watchman_checks.IncidentBridgeCheck",
        "shopman.backstage.watchman_checks.WorkflowDispatchCheck",
        "shopman.backstage.watchman_checks.FantasmaAlphaCheck",
        "shopman.backstage.watchman_checks.MaintenanceWorkerRestartsCheck",
        "shopman.backstage.watchman_checks.PrintRelayCheck",
        "shopman.backstage.watchman_checks.CounterAgentBuildCheck",
        "shopman.watchman.performance.PerformanceBudgetCheck",
        "shopman.shop.watchman_infrastructure.ProductionContractCheck",
        "shopman.shop.watchman_infrastructure.DeploymentDriftCheck",
        "shopman.shop.watchman_infrastructure.ExternalMonitoringContractCheck",
        "shopman.watchman.expiry.ExpiryLifecycleCheck",
        "shopman.watchman.release.ReleaseIdentityCheck",
    ],
    "PROFILES": {
        "liveness": ["process", "pool"],
        # Sonda da plataforma: banco alcançável e código que serve este banco (#4554).
        "platform_readiness": ["database", "db_ahead"],
        "readiness": ["database", "cache", "migrations", "queue"],
        "performance": ["performance_budgets"],
        "infrastructure": ["production_contract", "deployment_drift", "external_monitoring", "expiry_lifecycle"],
        # O diagnóstico interativo permanece curto. Os contratos de infraestrutura
        # são deliberadamente um perfil CLI separado porque podem levar minutos.
        "diagnostic": [
            "process", "pool", "database", "cache", "migrations", "queue", "ifood_polling", "performance_budgets",
        ],
        # Fora da prontidão de propósito: o poller do iFood é outro componente, e
        # reprovar a prontidão do web tiraria do ar a loja inteira por ele.
        "ifood": ["ifood_polling"],
        # Pergunta à TaOn (rede, até 40 s): fora do diagnóstico curto e da prontidão.
        "courier": ["courier_webhooks"],
        # O commit do `main` contra o que cada componente serve (WP-RELEASE-01 R1).
        # Perfil próprio, de CLI: pergunta a endereços públicos e ao git.
        "release": ["release_identity"],
        # O que reprova aqui vira aviso `watchman_check_failed` (`check_watchman_alerts`, #3960).
        "alerting": [
            "login_code_delivery",
            "courier_webhooks", "merchant_listings", "web_operator", "ifood_polling", "search_soft404", "incident_bridge",
            "workflow_dispatch", "print_relay", "fantasma_alpha", "counter_agent_build", "recipe_units", "cest_checked",
            "ncm_ingest", "fiscal_codes", "maintenance_worker_restarts",
        ],
    },
    # Texto (português, ao operador) e cadência de cada check do perfil `alerting`; sem `every_minutes`, toda rodada.
    # `fast`: só lê o banco ou o cache (prazo de 2 s) e roda nos passos rápidos de 30 s; sem ele, no ciclo.
    "ALERTING": {
        "login_code_delivery": {  # o envio interrompido segura o número até uma pessoa conferir (DEV-2026-1873)
            "fast": True,
            "every_minutes": 5,
            "passes_to_close": 1,  # a conferência feita já é o fato
            "fails_to_page": 10_000,  # nunca é urgência: o cliente entra pelo WhatsApp
            "label": "Envio do código de acesso à loja",
            "impact": "Quem esperava esse código não recebe outro no mesmo número. Entrar pelo WhatsApp segue valendo.",
            "action": "se o cliente reclamar, orientar a entrar pelo WhatsApp, e avisar a TI para conferir o envio.",
        },
        "courier_webhooks": {
            "every_minutes": 60,  # pergunta à TaOn (até 40 s): de hora em hora basta
            "label": "Cadastro dos avisos de entrega na TaOn",
            "impact": "Sem ele, o Gestor vê o andamento da entrega só pela conferência de cada minuto.",
            "action": "cadastrar de novo com manage.py machine_register_webhook <endereço público>.",
        },
        "web_operator": {  # todo ciclo (5 min): a queda é o que importa ver
            "label": "Servidor das telas de operador (web-operator)",
            "impact": "Enquanto ele não responde, o Gestor, o PDV e a Cozinha mostram indisponível.",
            "action": "ler os logs run e run_restarted do web-operator no painel da DigitalOcean antes do próximo deploy.",
        },
        "ifood_polling": {  # todo passo rápido (30 s), crítico e e-mail no 1º FAIL, fecha no 1º PASS (#5301)
            "fast": True,
            "fails_to_page": 1,
            "passes_to_close": 1,
            "page_now": True,
            "label": "Entrada dos pedidos do iFood",
            "impact": "Pedido novo do iFood não entra no sistema; o iFood cancela o que não for aceito em 8 minutos.",
            "action": "aceitar os pedidos novos pelo Portal do Parceiro do iFood e avisar a TI.",
        },
        "search_soft404": {  # até 13 URLs a cada 10 min, as que cabem em 60 s; no máximo 78 por hora (#5302)
            "every_minutes": 10,
            "passes_to_close": 1,  # o PASS já é "a última inspeção de cada URL saiu limpa"
            "label": "Páginas da loja no Google",
            "impact": "Página em soft 404 sai da busca do Google.",
            "action": "corrigir cada página listada no detalhe técnico e pedir nova indexação no Search Console.",
        },
        "incident_bridge": {  # o relógio do alpha vigia a ponte, porque o cron do GitHub não é relógio (DEV-2026-1356)
            "fast": True,
            "every_minutes": 30,
            "label": "Ponte dos alertas para as issues do GitHub",
            "impact": "Alerta novo não vira issue com dono, e issue verde não fecha sozinha.",
            "action": (
                "rodar à mão o workflow Incident Bridge no GitHub (Actions, Run workflow) e ler o log; credencial "
                "vencida se troca com manage.py issue_incident_reader_credential e o segredo INCIDENTS_TOKEN."
            ),
        },
        "print_relay": {  # o pdv-main ficou 3 meses sem a reserva e ninguém soube (DEV-2026-1497)
            "fast": True,
            "every_minutes": 5,  # a régua de antes (2 FAIL, 3 PASS a 5 min), agora sem esperar o ciclo (#5737)
            "label": "Reserva do agente do balcão",
            "impact": (
                "Sem ela, a gaveta não abre pelo tablet nem quando o navegador do balcão não alcança o agente, "
                "e a impressão mandada de outro dispositivo não sai."
            ),
            "action": (
                "no computador do balcão, abrir Admin › Caixa › Terminais › o terminal citado › “Baixar o agente e ver "
                "como instalar” e tocar em “Baixar instalador”. Se ele já se apresentava antes, conferir se esse "
                "computador está ligado e com internet."
            ),
        },
        "counter_agent_build": {  # 2 h atrás é troca que não aconteceu (#5618); `none` não volta ao reiniciar (#5735)
            "fast": True,
            "every_minutes": 30,
            "label": "Atualização e início automático do agente do balcão",
            "impact": "O balcão segue com o agente antigo, ou fica sem agente na próxima vez que o computador reiniciar.",
            "action": "abrir o instalador de novo no PC do caixa (Admin, Caixa, Terminais, página do agente do "
            "terminal); o motivo está no detalhe técnico.",
        },
        "workflow_dispatch": {  # lê só o cache que o disparo deixou (#5405)
            "fast": True,
            "every_minutes": 5,  # a régua de antes, a 5 min
            "label": "Disparo das vigias do GitHub pelo alpha",
            "impact": (
                "O GitHub recusou a credencial: as vigias que o alpha dispara voltam ao cron do GitHub, "
                "que entrega cerca de 2 rodadas por dia."
            ),
            "action": (
                "gerar no GitHub uma credencial fine-grained nova (só deste repositório, Actions: Read and write) "
                "e trocar GITHUB_ACTIONS_DISPATCH_TOKEN do maintenance-worker no painel da DigitalOcean."
            ),
        },
        "fantasma_alpha": {  # só no alpha: a volta diária (10h30) aconteceu e passou (#5647)
            "fast": True,
            "every_minutes": 60,
            "passes_to_close": 1,  # a volta ok do dia já é o fato
            "label": "Volta diária do fantasma no alpha",
            "impact": "Sem a volta, ninguém confere no alpha a venda do balcão nem se o Watchman percebe as paradas.",
            "action": (
                "ler o log do maintenance-worker perto das 10h30 e rodar manage.py fantasma_alpha --resultado; "
                "worker reiniciado sem motivo nos logs pode ser falta de memória."
            ),
        },
        "maintenance_worker_restarts": {  # caiu em 5 dias de 22 a 28/12 e ninguém no sistema soube (#5705)
            "fast": True,
            "every_minutes": 5,
            "passes_to_close": 1,  # o PASS já é "24 h sem queda"
            "label": "Processo das rotinas automáticas (maintenance-worker)",
            "impact": "A cada queda, as rotinas param por cerca de um minuto e a que rodava na hora fica pela metade.",
            "action": (
                "ler no painel da DigitalOcean o log e o gráfico de memória do maintenance-worker nos horários acima."
            ),
        },
        "recipe_units": {  # ficha gravada por fora da validação do Core
            "fast": True,
            "every_minutes": 60,
            "passes_to_close": 1,
            "label": "Unidade das fichas técnicas",
            "impact": "Cada venda ou fornada dessas fichas tira do estoque uma quantidade errada.",
            "action": "na Produção, em Receitas, abrir a ficha e escrever a linha ou o rendimento na unidade do estoque.",
        },
        "cest_checked": {  # a rotina é semanal; o que ela deixou se lê de hora em hora (DEV-2026-1621)
            "fast": True,
            "every_minutes": 60,
            "passes_to_close": 1,
            "fails_to_page": 10_000,  # nunca é urgência: só o aviso do Catálogo envelhece
            "label": "Conferência da tabela de CEST com o CONFAZ",
            "impact": "Código que o Conv. ICMS 142/2018 criou, retirou ou mudou pode faltar nos avisos do Catálogo.",
            "action": (
                "versão retida: abrir Admin, Fiscal, Tabelas oficiais, conferir a diferença e pôr em uso. Nos outros casos, "
                "avisar a TI, com o motivo acima. "
                "Fonte: www.confaz.fazenda.gov.br/legislacao/convenios/2018/CV142_18."
            ),
        },
        "ncm_ingest": {  # a rotina é semanal; o que ela deixou se lê de hora em hora (DEV-2026-1605)
            "fast": True,
            "every_minutes": 60,
            "passes_to_close": 1,
            "fails_to_page": 10_000,  # nunca é urgência: a tabela em uso continua valendo
            "label": "Tabela oficial da NCM",
            "impact": "O Catálogo segue avisando pela tabela que já estava em uso.",
            "action": "versão retida: abrir Admin, Fiscal, Tabelas oficiais, conferir a diferença e pôr em uso. Nos outros "
            "casos, avisar a TI: o motivo está no log do maintenance-worker (fiscal_sources.checked).",
        },
        "fiscal_codes": {
            "fast": True,
            "every_minutes": 60,
            "passes_to_close": 1,
            "fails_to_page": 10_000,  # a venda e a nota seguem
            "label": "NCM e CEST dos produtos à venda",
            "impact": "Código que a tabela oficial não reconhece pode ser recusado na nota ou pagar o imposto errado.",
            "action": "abrir cada produto no Catálogo, ler o aviso da parte fiscal e corrigir o código.",
        },
        "merchant_listings": {
            "every_minutes": 60,  # lê a Merchant API (até 60 s); o Google revisa em horas
            "label": "Itens aprovados no Google (Free listings)",
            "impact": "Item reprovado some da busca, do Shopping e do Maps do Google.",
            "action": "abrir o Diagnóstico do Merchant Center e corrigir os motivos do detalhe técnico deste aviso.",
        },
    },
    # Só NOMES de variável: os endereços e o commit esperado são de quem roda a
    # sonda (CI, shell do operador), não da aplicação observada. Os ids são os
    # componentes de deploy (`scripts/deploy_components.py`), e a equivalência usa
    # a mesma tabela de caminhos para não acusar atraso em componente que o deploy
    # seletivo, corretamente, não reconstruiu. Contrato:
    # docs/reference/release-contract.md.
    "RELEASE_IDENTITY": {
        "expected_sha_env": "WATCHMAN_EXPECTED_RELEASE_SHA",
        "equivalence": "shopman.shop.watchman_release.component_unchanged_since",
        "targets": [
            {"id": "web", "url_env": "WATCHMAN_RELEASE_URL_WEB"},
            {"id": "storefront-nuxt", "url_env": "WATCHMAN_RELEASE_URL_STOREFRONT"},
            {"id": "operator-floor", "url_env": "WATCHMAN_RELEASE_URL_OPERATOR_FLOOR"},
            {"id": "operator-office", "url_env": "WATCHMAN_RELEASE_URL_OPERATOR_OFFICE"},
        ],
    },
    # Metadados, nunca os segredos. A CI publica as datas em repository vars;
    # o Watchman transforma o calendário em ação antes de qualquer serviço parar.
    "EXPIRING_RESOURCES": [
        {
            "id": "digitalocean_watchman_read_token",
            "label": "Token de leitura da DigitalOcean usado pelo Watchman",
            "kind": "credential",
            "deadline_env": "DIGITALOCEAN_READ_TOKEN_EXPIRES_AT",
            "deadline_type": "expires",
            "warning_days": 60,
            "critical_days": 14,
            "owner": "ti@boulangerie.com.br",
            "impact": "A auditoria diária deixa de conferir drift e contratos da infraestrutura.",
            "action": "Criar um token read-only substituto, atualizar o secret e provar o job antes de revogar o anterior.",
            "runbook": "docs/runbooks/watchman-renewable-resources.md",
            "verification": "Executar Watchman Infrastructure e exigir todos os checks verdes.",
        },
        {
            "id": "digitalocean_ci_registry_token",
            "label": "Token da DigitalOcean usado pelo CI para imagens e leituras do app",
            "kind": "credential",
            "deadline_env": "DIGITALOCEAN_ACCESS_TOKEN_EXPIRES_AT",
            "deadline_type": "expires",
            "warning_days": 60,
            "critical_days": 14,
            "owner": "ti@boulangerie.com.br",
            "impact": "Builds deixam de publicar imagens e sondas do app perdem acesso.",
            "action": "Rotacionar DIGITALOCEAN_ACCESS_TOKEN com sobreposição e provar deploy-images e alpha-smoke.",
            "runbook": "docs/runbooks/watchman-renewable-resources.md",
            "verification": "Executar deploy-images e alpha-smoke com sucesso antes de revogar o token anterior.",
        },
        {
            "id": "digitalocean_ci_app_deploy_token",
            "label": "Token da DigitalOcean usado pelo CI para atualizar o app",
            "kind": "credential",
            "deadline_env": "DIGITALOCEAN_APP_DEPLOY_TOKEN_EXPIRES_AT",
            "deadline_type": "expires",
            "warning_days": 60,
            "critical_days": 14,
            "owner": "ti@boulangerie.com.br",
            "impact": "O CI publica imagens, mas não consegue promover a nova imagem no App Platform.",
            "action": "Rotacionar DIGITALOCEAN_APP_DEPLOY_TOKEN com sobreposição e provar um deploy completo.",
            "runbook": "docs/runbooks/watchman-renewable-resources.md",
            "verification": "Executar deploy-images até o deploy saudável antes de revogar o token anterior.",
        },
        {
            "id": "digitalocean_app_admin_token",
            "label": "Token administrativo do app na DigitalOcean",
            "kind": "credential",
            "deadline_env": "DIGITALOCEAN_APP_ADMIN_TOKEN_EXPIRES_AT",
            "deadline_type": "expires",
            "warning_days": 60,
            "critical_days": 14,
            "owner": "ti@boulangerie.com.br",
            "impact": "Operações administrativas do app e do banco que dependem dessa credencial deixam de funcionar.",
            "action": "Identificar consumidores ativos, criar substituto de menor privilégio e migrá-los com sobreposição.",
            "runbook": "docs/runbooks/watchman-renewable-resources.md",
            "verification": "Provar cada consumidor inventariado antes de revogar o token anterior.",
        },
        {
            "id": "sentry_watchman_read_token",
            "label": "Token de leitura do Sentry usado pelo Watchman",
            "kind": "credential",
            "deadline_env": "SENTRY_AUTH_TOKEN_ROTATE_BY",
            "deadline_type": "rotate_by",
            "warning_days": 60,
            "critical_days": 14,
            "owner": "ti@boulangerie.com.br",
            "impact": "A auditoria deixa de provar que monitores, workflow e destinatário continuam corretos.",
            "action": "Criar um token de leitura substituto, atualizar o secret, provar o job e só então revogar o anterior.",
            "runbook": "docs/runbooks/watchman-renewable-resources.md",
            "verification": "Executar Watchman Infrastructure e exigir external_monitoring=pass.",
        },
    ],
    # Limites generosos o bastante para não paginar por jitter, mas baixos o
    # bastante para capturar regressões humanas como o N+1 de Compras (29 s).
    # A chave é o padrão resolvido da URL: nunca inclui SKU, pessoa ou query string.
    # O pulso é por observações, não por relógio: não cria thread, timer, I/O ou
    # consulta. A primeira observação e depois uma a cada 1.000 provam que o
    # medidor está vivo, inclusive em rotas de baixo volume.
    "BUDGET_HEARTBEAT_SAMPLES": 1000,
    "BUDGETS": {
        "storefront_catalog": {
            "method": "GET",
            "route": "/api/v1/storefront/public/catalog/<slug:collection>/",
            "max_duration_ms": 1500,
            "max_queries": 60,
        },
        "pos_projection": {
            "method": "GET",
            "route": "/api/v1/backstage/pos/",
            "max_duration_ms": 2000,
            "max_queries": 55,
        },
        "purchase_board": {
            "method": "GET",
            "route": "/api/v1/backstage/purchase/",
            "max_duration_ms": 6000,
            "max_queries": 80,
        },
    },
}

# O cron do GitHub não é relógio: cada workflow agendado recebe cerca de 2 rodadas por dia, peça
# quantas pedir (#5404). O ciclo de 5 min do `maintenance_worker` dispara pelo `workflow_dispatch`
# (`dispatch_github_workflows`, dono em 17/12/2026) os que precisam da cadência que prometem. A lista
# é esta: arquivo do workflow → minutos entre disparos. Sem a credencial, nada é disparado.
# De fora, de propósito: cache-cleanup (dispara ao fim de cada workflow da fila), alpha-smoke (o
# observador de fora do alpha não depende do relógio do observado e já roda depois de cada deploy),
# playwright-cache-main (aquece cache que vive 7 dias) e as diárias (rodam todo dia, atrasadas, e o
# relatório delas só sai no `schedule`).
GITHUB_ACTIONS_DISPATCH = {
    "token": os.environ.get("GITHUB_ACTIONS_DISPATCH_TOKEN", "").strip(),
    "repository": "nelsonboulangerie/django-shopman",
    "ref": "main",
    "workflows": {
        "incident-bridge.yml": 120,
        "npm-audit-watch.yml": 60,
    },
}

MIDDLEWARE = [
    # Primeiro da cadeia: mede o request inteiro e vê o status final, inclusive o
    # que um middleware de baixo responde sozinho. Opt-in por SHOPMAN_ACCESS_LOG.
    "shopman.shop.middleware.AccessLogMiddleware",
    # Vê o status final de todo POST em /api/webhooks/ e conta a recusa em série.
    "shopman.shop.middleware.WebhookRejectionWatchMiddleware",
    "shopman.shop.middleware.AppPlatformHealthCheckHostMiddleware",
    "shopman.shop.middleware.BackupSheetDomainMiddleware",
    # Scopes session/CSRF cookies to the operator zone's parent domain (no-op
    # unless SHOPMAN_OPERATOR_COOKIE_DOMAIN). High in the stack so its response
    # phase runs AFTER Session/CSRF middleware set their cookies.
    "shopman.shop.middleware.OperatorSessionDomainMiddleware",
    # No host do Admin o cookie de CSRF do navegador se chama shopman_admin_csrftoken:
    # o `csrftoken` velho de Domain=.boulangerie.com.br derrubava todo POST (#3372).
    # Acima do CsrfViewMiddleware: renomeia antes de ele ler e depois de ele gravar.
    "shopman.shop.middleware.AdminCsrfCookieNameMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Memo por request da linha Channel (ChannelConfig.for_channel, is_channel_active,
    # política de superfície). Some no fim do request; ver shopman/shop/request_memo.py.
    "shopman.shop.request_memo.RequestMemoMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "csp.middleware.CSPMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    # Sessão de operador renova com o uso, no máximo 1 gravação/dia (7 dias parada
    # ⇒ expira). Depois de Session/Auth: a resposta dela passa pelo Session, que grava
    # e reemite o cookie. Admin intocado. Ver shopman/backstage/services/operator_session.py.
    "shopman.backstage.middleware.SessionRenewalMiddleware",
    # Gravação em nome de quem a tela já não mostra → 409 `operator_changed`.
    "shopman.backstage.middleware.ExpectedOperatorMiddleware",
    # OTP verification state (request.user.is_verified()) — must follow auth.
    "django_otp.middleware.OTPMiddleware",
    "shopman.doorman.middleware.AuthCustomerMiddleware",
    # Dispositivo confiável renova a cada uso (vence após 180 dias SEM uso): reemite o
    # cookie de confiança que o request usou. Ver shopman.doorman.services.device_trust.
    "shopman.doorman.middleware.DeviceTrustRenewalMiddleware",
    "simple_history.middleware.HistoryRequestMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "shopman.storefront.middleware.ChannelParamMiddleware",
    "shopman.backstage.middleware.OnboardingMiddleware",
    # Admin 2FA gate (no-op unless SHOPMAN_ADMIN_REQUIRE_2FA) — after OTPMiddleware.
    "shopman.backstage.middleware_2fa.AdminTwoFactorMiddleware",
    "shopman.shop.middleware.APIVersionHeaderMiddleware",
    # Qual dispositivo age nesta requisição, para o livro do caixa e os eventos
    # da comanda carimbarem sozinhos (shopman.utils.acting_device).
    "shopman.backstage.middleware.ActingDeviceMiddleware",
    # Quem age, de que dispositivo e em que requisição: todo fato gravado sai carimbado.
    "shopman.shop.fact_context.FactContextMiddleware",
]

AUTHENTICATION_BACKENDS = [
    "shopman.doorman.backends.PhoneOTPBackend",
    "django.contrib.auth.backends.ModelBackend",
]

# Senhas de staff/admin (clientes autenticam por OTP, sem senha). Sem estes
# validadores, `createsuperuser`/reset aceitavam qualquer coisa e o `check --deploy`
# não acusava. Os 4 defaults do Django: similaridade, comprimento mínimo, senhas
# comuns e não-100%-numérica.
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

DOORMAN = {
    "PRESERVE_SESSION_KEYS": ["cart_session_key"],
    # Nº de proxies confiáveis à frente do app: client_ip usa a N-ésima entrada
    # a partir da direita do X-Forwarded-For. O default 1 vale para um LB único
    # que anexa o IP do cliente. Atrás da DO App Platform o rightmost pode ser um
    # nó de ingress que ROTACIONA por request — aí o rate-limit por IP se dilui
    # (uma request de um cliente cai em buckets diferentes). Ajuste por env quando
    # a cadeia real do XFF for conhecida (ver SHOPMAN_LOG_CLIENT_IP).
    "TRUSTED_PROXY_DEPTH": _env_int("DOORMAN_TRUSTED_PROXY_DEPTH", 1),
    "DEFAULT_DOMAIN": os.environ.get("AUTH_DEFAULT_DOMAIN", "localhost:8000"),
    "USE_HTTPS": not DEBUG,
    "ACCESS_LINK_API_KEY": os.environ.get("DOORMAN_ACCESS_LINK_API_KEY", ""),
    "MESSAGE_SENDER_CLASS": os.environ.get(
        "DOORMAN_MESSAGE_SENDER_CLASS",
        "shopman.doorman.senders.ConsoleSender",
    ),
    "IDENTITY_RESOLVER_CLASS": os.environ.get(
        "DOORMAN_IDENTITY_RESOLVER_CLASS",
        "shopman.guestman.adapters.auth.IdentityResolver",
    ),
    "MANYCHAT_IDENTITY_BRIDGE_CLASS": "shopman.guestman.adapters.auth.ManychatIdentityBridge",
    # OTP delivery: WhatsApp (via ManyChat) → SMS → email
    # Configured dynamically below after MANYCHAT_API_TOKEN is read
}

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

# Database — Postgres quando DATABASE_URL estiver setado; SQLite como fallback leve.
# Postgres é o default documentado (`make up` + docker-compose) para exercitar
# select_for_update() e os testes de concorrência do Stockman.
import urllib.parse as _urlparse

_DB_URL = os.environ.get("DATABASE_URL", "").strip()
if _DB_URL:
    _parsed = _urlparse.urlparse(_DB_URL)
    _conn_max_age = int(os.environ.get("DATABASE_CONN_MAX_AGE", "60"))
    # Reuso de conexão sob ASGI: pool do psycopg, um por processo.
    #
    # Sob Daphne cada request roda numa thread nova, então `CONN_MAX_AGE > 0` não
    # reaproveita nada: só deixa backend ocioso até o GC (bancada de 01/10, D21). Por
    # isso o deploy roda com `DATABASE_CONN_MAX_AGE=0`, e cada request pagava uma
    # conexão nova (no ar, 30 a 160 ms de TLS até o PgBouncer). O pool resolve as
    # duas coisas: as conexões são do PROCESSO, não da thread, e voltam ao pool no
    # fim de cada request (e depois de cada leitura do SSE, ver shop/eventstream.py).
    #
    # Liga sozinho quando `CONN_MAX_AGE` é 0 (o Django recusa os dois juntos);
    # `DATABASE_POOL_MAX_SIZE=0` desliga sem deploy de código. Compatível com o
    # PgBouncer em modo transaction: o Django já desliga prepared statements
    # (`prepare_threshold=None`) e usa cursor de binding no cliente, e o deploy
    # mantém `DATABASE_DISABLE_SERVER_SIDE_CURSORS=true`. Quem conta conexão de
    # servidor é o PgBouncer; daqui saem só conexões de cliente até ele. Tamanho e
    # conta do pico do balcão: docs/guides/deploy-digitalocean.md.
    # O teto por processo fica abaixo do `max_connections` (25) do banco também no
    # caso de alguém apontar `DATABASE_URL` para a conexão direta.
    _pool_max_size = int(os.environ.get("DATABASE_POOL_MAX_SIZE", "8"))
    _db_options: dict = {}
    if _conn_max_age == 0 and _pool_max_size > 0:
        _db_options["pool"] = {
            "min_size": min(int(os.environ.get("DATABASE_POOL_MIN_SIZE", "1")), _pool_max_size),
            "max_size": _pool_max_size,
            # Espera por conexão livre antes de falhar o request (PoolTimeout).
            "timeout": float(os.environ.get("DATABASE_POOL_TIMEOUT", "10")),
            # Conexão parada sai do pool: não segura cliente no PgBouncer à toa.
            "max_idle": float(os.environ.get("DATABASE_POOL_MAX_IDLE", "300")),
        }
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": _parsed.path.lstrip("/"),
            "USER": _parsed.username or "",
            "PASSWORD": _parsed.password or "",
            "HOST": _parsed.hostname or "",
            "PORT": _parsed.port or 5432,
            "CONN_MAX_AGE": _conn_max_age,
            "CONN_HEALTH_CHECKS": _env_bool("DATABASE_CONN_HEALTH_CHECKS", True),
            "DISABLE_SERVER_SIDE_CURSORS": _env_bool("DATABASE_DISABLE_SERVER_SIDE_CURSORS", False),
            "OPTIONS": _db_options,
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": os.path.join(BASE_DIR, "db.sqlite3"),
            "OPTIONS": {
                "timeout": 10,
            },
        }
    }

# Cache: django-ratelimit exige backend compartilhado (Redis/Memcached), não LocMem.
# Dev sem Redis: LocMem + checks silenciados (rate limit só no processo atual).
# Produção: defina REDIS_URL (ex.: redis://127.0.0.1:6379/1).
_redis_url = os.environ.get("REDIS_URL", "").strip()
if _redis_url:
    _redis_parsed = _urlparse.urlparse(_redis_url)
    _redis_db = int((_redis_parsed.path or "/0").lstrip("/") or "0")
    _redis_kwargs = {
        "host": _redis_parsed.hostname or "localhost",
        "port": _redis_parsed.port or 6379,
        "db": _redis_db,
    }
    if _redis_parsed.username:
        _redis_kwargs["username"] = _urlparse.unquote(_redis_parsed.username)
    if _redis_parsed.password:
        _redis_kwargs["password"] = _urlparse.unquote(_redis_parsed.password)
    if _redis_parsed.scheme == "rediss":
        _redis_kwargs["ssl"] = True

    CACHES = {
        "default": {
            # O RedisCache nativo do Django, com UM pool de conexões por
            # processo (shopman/shop/cache.py): sob ASGI o nativo monta pool
            # novo por request e paga conexão (e TLS) a cada request.
            # django-ratelimit 4.1 tem allowlist velha e emite W001 para este
            # backend, silenciado abaixo depois do nosso próprio check de Redis.
            "BACKEND": "shopman.shop.cache.SharedPoolRedisCache",
            "LOCATION": _redis_url,
        }
    }
    SILENCED_SYSTEM_CHECKS = [
        *globals().get("SILENCED_SYSTEM_CHECKS", []),
        "django_ratelimit.W001",
    ]
    # django-eventstream uses this setting for multiprocess fanout: send_event
    # publishes to Redis and every Daphne/ASGI worker wakes its local listeners.
    EVENTSTREAM_REDIS = _redis_kwargs
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
        }
    }
    if DEBUG:
        SILENCED_SYSTEM_CHECKS = [
            "django_ratelimit.E003",
            "django_ratelimit.W001",
        ]

# django-ratelimit resolve o IP do cliente por este helper, não por REMOTE_ADDR
# cru. Atrás do load balancer, REMOTE_ADDR é o IP do proxy — todos os clientes
# cairiam num bucket único e um cliente agressivo bloquearia OTP/login de toda a
# loja. O helper usa o X-Forwarded-For pelo rightmost TRUSTED_PROXY_DEPTH (o
# mesmo caminho spoof-safe já usado pelos gates de IP do doorman).
RATELIMIT_IP_META_KEY = "shopman.shop.services.auth.client_ip"

# Segredo que os BFFs Nuxt (storefront-nuxt e os apps de operador via operator-kit,
# `NUXT_DJANGO_PROXY_SECRET`) apresentam no cabeçalho `X-Shopman-Proxy-Secret`. O BFF chama o `api.` pela rede
# pública, então a borda acrescenta o IP de SAÍDA do Nitro ao X-Forwarded-For e o
# rightmost TRUSTED_PROXY_DEPTH deixa de ser o cliente. Com o segredo, `client_ip`
# lê um salto a mais; sem ele (vazio = desligado), o cabeçalho não muda nada.
# Os dois lados precisam do MESMO valor — ver .do/app.alpha-subdomains.yaml.
SHOPMAN_BFF_PROXY_SECRET = os.environ.get("SHOPMAN_BFF_PROXY_SECRET", "").strip()

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STATIC_URL = "/static/"
STATIC_ROOT = os.environ.get("STATIC_ROOT", os.path.join(BASE_DIR, "staticfiles"))

_staticfiles_storage_backend = os.environ.get("DJANGO_STATICFILES_STORAGE") or (
    "whitenoise.storage.CompressedManifestStaticFilesStorage"
    if not DEBUG
    else "django.contrib.staticfiles.storage.StaticFilesStorage"
)
# Arquivos de USUÁRIO: disco local em desenvolvimento; no servidor, recusa todo envio até o Cloudflare R2 ser ligado com
# SHOPMAN_MEDIA_STORAGE=r2 (D6, 01/10/2026). Ligado sem credencial, o boot cai com
# ImproperlyConfigured listando as envs que faltam. Ver config/media_storage.py.
STORAGES = {
    "default": media_storage(debug=DEBUG),
    "staticfiles": {
        "BACKEND": _staticfiles_storage_backend,
    },
}
WHITENOISE_MANIFEST_STRICT = os.environ.get(
    "WHITENOISE_MANIFEST_STRICT",
    "true" if not DEBUG else "false",
).lower() in ("true", "1", "yes")

MEDIA_ROOT = os.path.join(BASE_DIR, "media")
MEDIA_URL = "/media/"

# ── Cidade aproximada do dispositivo (base LOCAL, sem terceiro) ─────────
# A tela "Segurança e dados" da loja escreve "Próximo a Londrina, PR · Brasil" ao lado do
# dispositivo confiável, para a pessoa reconhecer o acesso. Até 23/09/2026 esse rótulo vinha
# do `ip-api.com`, com o IP do titular saindo da casa em HTTP puro; a PR #991 removeu a
# chamada e esta é a volta do rótulo SEM terceiro — base GeoLite2-City lida do disco.
#
# Vazio (o default fora da imagem) = desligado, e a tela simplesmente não mostra a linha.
# Isso é de propósito: desenvolvimento e CI não baixam a base, e um rótulo de cidade não
# vale uma dependência de build para quem só quer rodar a suíte.
GEOIP_CITY_DATABASE_PATH = os.environ.get(
    "GEOIP_CITY_DATABASE_PATH",
    os.path.join(BASE_DIR, "data", "GeoLite2-City.mmdb"),
)

# O raio de precisão, em km, acima do qual a leitura NÃO vira rótulo. A base devolve o
# raio junto com a resposta; acima do limiar a linha fica só com navegador e data.
#
# ⚠️ 50 não é preferência, é medição. Agrupando por ligação simples as 300 cidades
# brasileiras com mais blocos de IP (base DB-IP Lite 2026-09, 14.345.887 redes lidas,
# 9.901 cidades distintas), o grupo de Londrina — a cidade da frase escolhida pelo dono —
# contém SÓ Londrina até 50 km. A 80 km ele passa a conter Maringá (80 km) e Sarandi
# (74 km): a partir daí "Próximo a Londrina" pode estar nomeando a cidade errada. A 150 km
# o país inteiro colapsa num grupo só de 187 âncoras e 1.580 km de diâmetro.
#
# O efeito colateral é o desejado: IP de saída de operadora de celular costuma vir com
# raio de 100 km para cima e é descartado aqui, que é exatamente o caso em que o rótulo
# mentiria. Em celular a linha fica só com navegador e data.
GEOIP_CITY_MAX_ACCURACY_RADIUS_KM = _env_int("GEOIP_CITY_MAX_ACCURACY_RADIUS_KM", 50)

# ── A base envelhece, e envelhecer CALADO é o defeito ────────────────────────
#
# A GeoLite2 não se atualiza sozinha: ela entra na imagem no build e só troca quando
# alguém bumpa o `GEOLITE2_SNAPSHOT` do Dockerfile. O problema não é a base velha em si —
# é que ela **responde errado em silêncio**. Um bloco de IP que mudou de operadora
# continua nomeando a cidade antiga, com raio de precisão bom, e a tela escreve
# "Próximo a X" com a mesma autoridade de uma leitura correta. Raio ruim a casa já
# descarta; data ruim não tinha quem percebesse.
#
# Todo `.mmdb` carrega a data em que foi construído (`metadata().build_epoch`), e são
# estes dois números que a transformam em sinal. Ver `shopman/shop/services/ip_location.py`
# e `docs/guides/geolite2-city.md`.

# Passando daqui, o operador é avisado (OperatorAlert `geoip_database_stale`), com o gesto
# escrito. A tela continua mostrando a cidade.
#
# ⚠️ 21 dias = TRÊS publicações perdidas. A MaxMind republica a GeoLite2-City toda terça,
# então 7 dias é o chão físico (abaixo disso não existe base mais nova) e avisar em 7 seria
# gritar sobre uma semana corrida. A casa já aprendeu essa lição por escrito no
# `check_integration_drift`: alerta que dispara sobre o normal "ensina a ignorar o
# vermelho". Três publicações seguidas sem bump não é semana corrida — é ninguém cuidando.
GEOIP_CITY_STALE_ALERT_DAYS = _env_int("GEOIP_CITY_STALE_ALERT_DAYS", 21)

# Passando daqui, a cidade DEIXA DE APARECER. A linha volta a ser só navegador e data.
#
# ⚠️ 90 dias é o ponto em que o alerta comprovadamente não funcionou: entre 21 e 90 cabem
# ~10 avisos semanais, e se nenhum virou bump, o deployment esqueceu que isto existe. A
# diferença entre "atrasado" e "abandonado" é o que este número separa.
#
# É largo de propósito, e o custo de ser largo é real: a linha existe para a pessoa
# responder "fui eu que entrei?", e calar cedo demais mataria o rótulo na prática — como o
# bump é manual, um limiar curto deixaria a tela permanentemente muda. Mas depois de um
# trimestre inteiro, "Próximo a X" errado é pior que ausência: a cidade errada faz o
# titular responder "não fui eu" sobre o PRÓPRIO acesso, que é o oposto exato da função
# da linha.
#
# ⚠️ O que NÃO foi medido, e por quê: a taxa de realocação de bloco entre operadoras
# exigiria comparar DUAS edições da base, e a segunda é um download que não foi feito.
# O que foi medido é a EXPOSIÇÃO — o tamanho do alvo. Nas 234.511 redes IPv4 brasileiras
# da DB-IP Lite 2026-09 (14.345.887 redes lidas, 88.123.296 endereços brasileiros):
#
#     /24 ................ 49,71% das redes
#     /23 ................ 10,34%
#     /22 .................. 3,79%
#     /22 ou menor ....... 97,87% das redes (62,04% dos endereços)
#     /16 ou maior ........ 0,09% das redes (23,72% dos endereços)
#
# Ou seja: o espaço brasileiro é dominado por alocações PEQUENAS, que são exatamente as
# que trocam de mão entre operadoras — metade das redes é um /24 sozinho. "Bloco de IP
# muda de dono" não é hipótese remota aqui, é a forma do espaço. Isso justifica existir um
# limiar; a largura dele continua sendo julgamento, e está escrito acima.
GEOIP_CITY_MAX_AGE_DAYS = _env_int("GEOIP_CITY_MAX_AGE_DAYS", 90)

# ── Google Maps ──────────────────────────────────────────────────────
# A chave do navegador aparece, por natureza, no bootstrap do Maps JS e deve ser
# limitada por referer + APIs. A chave de servidor nunca é projetada para o
# cliente e deve ser limitada ao Geocoding (e por IP quando houver egress fixo).
# GOOGLE_MAPS_API_KEY fica como compatibilidade temporária para rollout sem
# interrupção; os consumidores preferem sempre as credenciais separadas.
GOOGLE_MAPS_API_KEY = os.environ.get("GOOGLE_MAPS_API_KEY", "")
GOOGLE_MAPS_BROWSER_API_KEY = os.environ.get("GOOGLE_MAPS_BROWSER_API_KEY", "")
GOOGLE_MAPS_SERVER_API_KEY = os.environ.get("GOOGLE_MAPS_SERVER_API_KEY", "")
# Teto diário GLOBAL de chamadas pagas ao Google no geocoding reverso ("usar minha
# localização" e o pin do WhatsApp). O limite por IP do endpoint não segura custo;
# este sim. Atingido, o reverso recusa até a virada do dia (falha fechada), e o
# cliente digita o endereço. 300/dia fica dentro da faixa gratuita do Geocoding.
SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT = _env_int("SHOPMAN_GEOCODE_REVERSE_DAILY_LIMIT", 300)

# ── Stripe ────────────────────────────────────────────────────────────
STRIPE_PUBLISHABLE_KEY = os.environ.get("STRIPE_PUBLISHABLE_KEY", "")
STRIPE_SECRET_KEY = os.environ.get("STRIPE_SECRET_KEY", "")

# ── Manychat (WhatsApp via ManyChat) ────────────────────────────────
MANYCHAT_API_TOKEN = os.environ.get("MANYCHAT_API_TOKEN", "")
MANYCHAT_WEBHOOK_SECRET = os.environ.get("MANYCHAT_WEBHOOK_SECRET", "")
MANYCHAT_WHATSAPP_ID_FIELD_ID = os.environ.get("MANYCHAT_WHATSAPP_ID_FIELD_ID", "")
MANYCHAT_FLOW_MAP = {
    # Mapeia eventos de notificação → ManyChat flow namespace (o `ns` do flow que envia
    # o template aprovado na Meta). Evento sem flow cai no texto direto (`sendContent`),
    # que a Meta só entrega dentro da janela de 24h. Conferir com
    # `manage.py manychat_flows --check`. Runbook: docs/runbooks/ativar-whatsapp-transacional.md.
    #
    # Encomendas (templates aprovados em 29/09/2026; flows "Aviso: …" na conta):
    "order_rescheduled": "content20260929125821_042737",  # pedido_nova_data
    "order_updated": "content20260929130117_994990",  # pedido_atualizado
    # Variante do `order_accepted` na encomenda, com a data (aprovado pela Meta em
    # 20/10/2026, Utility; flow "Aviso: encomenda confirmada (order_accepted_preorder)").
    # Pedido do dia segue no `pedido_confirmado`, sem a data.
    "order_accepted_preorder": "content20261020201824_274658",  # pedido_encomenda_confirmada
    # Variante do `payment_requested` no novo pagamento depois do cartão recusado
    # (aprovado pela Meta em 07/11/2026, Utility; flow "Aviso: cartão falhou, novo
    # pagamento (payment_requested_card_repayment)"). Fora dela segue o `pagamento_solicitado`.
    "payment_requested_card_repayment": "content20261107173252_896774",  # pagamento_cartao_falhou
    # Variante do `order_dispatched` com o botão de rastreio do entregador
    # (`pedido_saiu_entrega_rastreio`): chave "order_dispatched_courier", ligada só
    # depois de aprovado o template. Sem ela o aviso sai pelo `pedido_saiu_entrega`.
}
try:
    MANYCHAT_API_TIMEOUT = int(os.environ.get("MANYCHAT_API_TIMEOUT", "15"))
except ValueError:
    MANYCHAT_API_TIMEOUT = 15

# Marketing por WhatsApp (flows de campanha e de "Me avise"). O flow lê CAMPOS
# PERSISTENTES do contato, então a isolação é por construção: uma mensagem com flow
# por contato por vez, reservada no cache compartilhado durante a janela abaixo.
# Modo `blocked` (padrão) fecha tudo; `canary` abre só para os refs listados;
# `open` abre para todo contato elegível. `canary` e `open` exigem cache
# compartilhado (Redis) — com cache local o estado continua bloqueado.
SHOPMAN_MARKETING_WHATSAPP_MODE = (
    os.environ.get("SHOPMAN_MARKETING_WHATSAPP_MODE", "blocked").strip().lower() or "blocked"
)
SHOPMAN_MARKETING_WHATSAPP_CANARY_CUSTOMER_REFS = tuple(
    ref.strip()
    for ref in os.environ.get("SHOPMAN_MARKETING_WHATSAPP_CANARY_CUSTOMER_REFS", "").split(",")
    if ref.strip()
)
SHOPMAN_MANYCHAT_FLOW_SETTLE_SECONDS = _env_int("SHOPMAN_MANYCHAT_FLOW_SETTLE_SECONDS", 120)
SHOPMAN_MANYCHAT = {
    "api_token": MANYCHAT_API_TOKEN,
    "base_url": os.environ.get("MANYCHAT_API_BASE", "https://api.manychat.com/fb"),
    "timeout": MANYCHAT_API_TIMEOUT,
    "whatsapp_id_field_id": MANYCHAT_WHATSAPP_ID_FIELD_ID,
    "resolver": os.environ.get(
        "MANYCHAT_SUBSCRIBER_RESOLVER",
        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve",
    ),
    "otp_resolver": os.environ.get(
        "MANYCHAT_OTP_SUBSCRIBER_RESOLVER",
        "shopman.guestman.contrib.manychat.resolver.ManychatSubscriberResolver.resolve_active_customer",
    ),
    "flow_map": MANYCHAT_FLOW_MAP,
}

# Test-send de Marketing é fechado por padrão. A env contém um objeto por ref
# segura; o recipient real jamais volta à API/log. Exemplo operacional:
# {"owner-sandbox":{"label":"Número verificado","recipient":"123456",
#  "backend":"manychat","sandbox":true,"ownership_verified":true}}
try:
    SHOPMAN_MARKETING_TEST_TARGETS = json.loads(
        os.environ.get("SHOPMAN_MARKETING_TEST_TARGETS_JSON", "{}")
    )
except json.JSONDecodeError:
    # Fail closed: configuração inválida equivale a nenhum alvo autorizado.
    SHOPMAN_MARKETING_TEST_TARGETS = {}

# Versão estável vigente da Graph API da Meta (v27.0, publicada em 04/11/2026).
# A v21.0 é removida pela Meta em 21/01/2027. Fonte:
# https://developers.facebook.com/docs/graph-api/changelog
GRAPH_API_VERSION = "v27.0"

# ── WhatsApp (Meta Cloud API direto — spike/avaliação) ──────────────
# Seam para o adapter notification_whatsapp (Meta Cloud API direto, sem ManyChat).
# Inerte enquanto PHONE_NUMBER_ID/ACCESS_TOKEN vazios. Decisão ManyChat-vs-direto:
# docs/plans/completed/WHATSAPP-TRANSACTIONAL-CHANNEL-PLAN.md.
SHOPMAN_WHATSAPP = {
    "VERIFY_TOKEN": os.environ.get("WHATSAPP_VERIFY_TOKEN", ""),
    "STOREFRONT_URL": os.environ.get("WHATSAPP_STOREFRONT_URL", ""),
    "PHONE_NUMBER_ID": os.environ.get("WHATSAPP_PHONE_NUMBER_ID", ""),
    "ACCESS_TOKEN": os.environ.get("WHATSAPP_ACCESS_TOKEN", ""),
    "GRAPH_VERSION": os.environ.get("WHATSAPP_GRAPH_VERSION", GRAPH_API_VERSION),
    "DEFAULT_LANG": os.environ.get("WHATSAPP_TEMPLATE_LANG", "pt_BR"),
    "timeout": MANYCHAT_API_TIMEOUT,
    # event → Meta template config. Vazio = manda texto (só dentro da janela 24h).
    # Preencher com os templates Utility/Auth aprovados na Meta:
    #   "order_accepted": {"name": "pedido_confirmado", "body": ["order_ref_short", "order_total_display"]},
    # (no corpo o pedido é o FINAL do ref, `order_ref_short`; o ref completo vai no botão)
    "templates": {},
}

# ── Login por WhatsApp (fluxo access-link via ManyChat) ─────────────
# O botão do site pré-preenche uma mensagem com um código NB-XxXx que carrega
# contexto (sacola + destino); o cliente envia, o ManyChat cria o access link e a
# sessão loga (identidade = número que ENVIA a mensagem, zero-telefone). Sem OTP,
# sem template. O código (prefixo NB-, TTL) é do doorman (``LINK_STATE_*``).
# ``number``: WhatsApp da loja em E.164 só-dígitos (ex.: 554333231997); vazio =
# cai para Shop.phone. Ver docs/guides/whatsapp-access-link.md.
SHOPMAN_WA_VERIFY = {
    "number": os.environ.get("SHOPMAN_WHATSAPP_VERIFY_NUMBER", "").strip(),
    # Mensagem pré-preenchida do botão do site. {shop} = nome da loja; {code} = o NB-XxXx
    # que carrega o contexto. Frase humana: para quem nunca falou com a loja, "#menu
    # NB-XxXx" parecia senha. ⚠️ O ManyChat dispara o flow por PALAVRA-CHAVE: o fluxo
    # "Fluxo Login Cardápio" aceita "#menu" OU "quero entrar no site" (26/09/2026).
    # Mudou a frase? Mude a palavra-chave lá antes, senão ninguém entra.
    "access_message_template": os.environ.get(
        "SHOPMAN_WA_ACCESS_MESSAGE_TEMPLATE",
        "Olá! Quero entrar no site da {shop} (ref. {code})",
    ),
}

# ── iFood (Marketplace F16) ────────────────────────────────────────
SHOPMAN_IFOOD = {
    "merchant_id": os.environ.get("IFOOD_MERCHANT_ID", ""),
    "catalog_id": os.environ.get("IFOOD_CATALOG_ID", "").strip(),
    "catalog_context": os.environ.get("IFOOD_CATALOG_CONTEXT", "DEFAULT").strip(),
    # API direta (OAuth client_credentials) — app no Portal do Desenvolvedor iFood.
    "client_id": os.environ.get("IFOOD_CLIENT_ID", "").strip(),
    "client_secret": os.environ.get("IFOOD_CLIENT_SECRET", "").strip(),
    "api_base": os.environ.get("IFOOD_API_BASE", "https://merchant-api.ifood.com.br"),
    "timeout": int(os.environ.get("IFOOD_TIMEOUT", "30")),
    # Catalog projection (v2.0): maps internal collection refs → iFood category
    # UUIDs. Items whose collection is unmapped fall back to the default; with
    # neither, the projection fails loudly (an item needs a target category).
    "catalog_category_map": json.loads(os.environ.get("IFOOD_CATALOG_CATEGORY_MAP", "{}")),
    "catalog_default_category": os.environ.get("IFOOD_CATALOG_DEFAULT_CATEGORY", ""),
    # Módulo Merchant: o Shopman como fonte única de "loja aberta" no iFood — grava
    # o horário semanal (PUT opening-hours), vira feriado/fechamento do calendário
    # em interrupção, deixa o gestor pausar a loja no iFood e confere o status do
    # iFood contra o da casa (OperatorAlert quando divergem). DESLIGADO por padrão:
    # enquanto estiver desligado, quem manda no horário do iFood é o Portal do
    # Parceiro, como sempre foi. Ver shopman/shop/services/ifood_merchant.py.
    "merchant_sync_enabled": _env_bool("IFOOD_MERCHANT_SYNC", False),
    # Webhook push (WP-5, optional): HMAC-SHA256 secret for X-IFood-Signature.
    # Defaults to client_secret (per plan). Set from the portal's webhook section
    # if iFood provisions a distinct signing secret.
    "webhook_hmac_secret": os.environ.get(
        "IFOOD_WEBHOOK_HMAC_SECRET", os.environ.get("IFOOD_CLIENT_SECRET", "")
    ).strip(),
}

# ── Meta (Instagram + Facebook Commerce Catalog) ───────────────────
# Push do catálogo p/ o Meta Commerce Catalog (IG Shopping + FB Shop; WhatsApp
# curado na Arc G) via Graph items_batch. Credencial = System User access token de
# longa duração do Business Manager (o token JÁ é a credencial; sem troca em runtime).
# Inerte sem access_token/catalog_id — o adapter roda em dry-run/mock. Ligado só
# quando META_CATALOG_PROJECTION=1 (registro abaixo), off by default.
SHOPMAN_META = {
    "catalog_id": os.environ.get("META_CATALOG_ID", "").strip(),
    "access_token": os.environ.get("META_ACCESS_TOKEN", "").strip(),
    "api_version": os.environ.get("META_API_VERSION", GRAPH_API_VERSION).strip(),
    "api_base": os.environ.get("META_API_BASE", "https://graph.facebook.com"),
    "currency": os.environ.get("META_CURRENCY", "BRL").strip(),
    "batch_size": int(os.environ.get("META_BATCH_SIZE", "5000")),
    "timeout": int(os.environ.get("META_TIMEOUT", "30")),
}

# ── Meta Campaign (FOMO — posting IG + FB via Graph API) ────────────
# Adapter F5 da Campanha: publica conteúdo no Instagram (IG Content Publishing
# API) e Facebook Page (feed/photos). Credencial = Page Access Token permanente
# com scopes instagram_content_publish, pages_manage_posts, pages_read_engagement.
# Inerte sem page_access_token — adapter roda em dry-run/mock.
# api_version e api_base reutilizam os valores de SHOPMAN_META (DRY).
SHOPMAN_MARKETING_META = {
    "page_id": os.environ.get("META_PAGE_ID", "").strip(),
    "ig_user_id": os.environ.get("META_IG_USER_ID", "").strip(),
    "page_access_token": os.environ.get("META_PAGE_ACCESS_TOKEN", "").strip(),
    "api_version": SHOPMAN_META["api_version"],
    "api_base": SHOPMAN_META["api_base"],
    "timeout": _env_int("META_MARKETING_TIMEOUT", 30),
}

# Public Google Business Profile posts. Renewable OAuth needs client ID,
# client secret and refresh token; the static access token remains only as a
# short-lived canary fallback. Account, location and the independent switch
# are always required before the adapter reports ready.
SHOPMAN_MARKETING_GOOGLE = {
    "access_token": os.environ.get("GOOGLE_BUSINESS_ACCESS_TOKEN", "").strip(),
    "client_id": os.environ.get("GOOGLE_BUSINESS_OAUTH_CLIENT_ID", "").strip(),
    "client_secret": os.environ.get("GOOGLE_BUSINESS_OAUTH_CLIENT_SECRET", "").strip(),
    "refresh_token": os.environ.get("GOOGLE_BUSINESS_OAUTH_REFRESH_TOKEN", "").strip(),
    # Fixed credential boundary: a production environment variable must not be
    # able to redirect long-lived secrets to another host. Tests may override
    # this settings dictionary with a fake HTTPS provider.
    "token_url": "https://oauth2.googleapis.com/token",
    "account_id": os.environ.get("GOOGLE_BUSINESS_ACCOUNT_ID", "").strip(),
    "location_id": os.environ.get("GOOGLE_BUSINESS_LOCATION_ID", "").strip(),
    "api_base": os.environ.get(
        "GOOGLE_BUSINESS_API_BASE", "https://mybusiness.googleapis.com"
    ).strip(),
    "api_version": os.environ.get("GOOGLE_BUSINESS_API_VERSION", "v4").strip(),
    "timeout": _env_int("GOOGLE_BUSINESS_TIMEOUT", 30),
}

# TikTok Content Posting API.  The static token exists only to exercise a
# controlled sandbox/canary while the OAuth connection store is not available;
# the platform remains absent from the selectable capability catalog.
SHOPMAN_MARKETING_TIKTOK = {
    "access_token": os.environ.get("TIKTOK_CONTENT_ACCESS_TOKEN", "").strip(),
    "api_base": os.environ.get(
        "TIKTOK_CONTENT_API_BASE", "https://open.tiktokapis.com"
    ).strip(),
    "timeout": _env_int("TIKTOK_CONTENT_TIMEOUT", 30),
}

# Register only explicitly enabled publication lanes. Independent consumer
# switches above still gate whether queued work can reach these adapters.
if SHOPMAN_MARKETING_INSTAGRAM_PUBLICATION_ENABLED:
    SHOPMAN_MARKETING_DELIVERY_ADAPTERS["instagram"] = (
        "shopman.shop.adapters.marketing_delivery_instagram"
    )
if SHOPMAN_MARKETING_FACEBOOK_PUBLICATION_ENABLED:
    SHOPMAN_MARKETING_DELIVERY_ADAPTERS["facebook"] = (
        "shopman.shop.adapters.marketing_delivery_facebook"
    )
if SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED:
    SHOPMAN_MARKETING_DELIVERY_ADAPTERS["google_business"] = (
        "shopman.shop.adapters.marketing_delivery_google"
    )
if SHOPMAN_MARKETING_TIKTOK_PUBLICATION_ENABLED:
    SHOPMAN_MARKETING_DELIVERY_ADAPTERS["tiktok"] = (
        "shopman.shop.adapters.marketing_delivery_tiktok"
    )
if SHOPMAN_MARKETING_WHATSAPP_DELIVERY_ENABLED:
    SHOPMAN_MARKETING_DELIVERY_ADAPTERS["whatsapp"] = (
        "shopman.shop.adapters.marketing_delivery_whatsapp"
    )

# ── Machine (courier — despacho de entregadores) ───────────────────
# API da central de entregas (TaOn roda sobre a Machine/Gaudium). O adapter só
# liga quando SHOPMAN_COURIER_ADAPTER aponta para courier_machine E o canal
# delivery tem fulfillment.courier="auto". Sem credenciais o deploy-check
# SHOPMAN_E011 bloqueia produção. Ver docs/plans/DELIVERY-EXTERNAL-LOGISTICS-PLAN.md.
SHOPMAN_MACHINE = {
    # Nome da central contratada, como o operador a conhece (ex.: "TaOn"). Só
    # copy: entra na pergunta de "Chamar entregador". Vazio: "central de entregas".
    "company_name": os.environ.get("MACHINE_COMPANY_NAME", "").strip(),
    "base_url": os.environ.get("MACHINE_API_BASE", "https://api.taximachine.com.br/api/integracao"),
    "details_base": os.environ.get("MACHINE_DETAILS_BASE", "https://api.taximachine.com.br/api/integracao/v1"),
    "username": os.environ.get("MACHINE_API_USER", "").strip(),
    "password": os.environ.get("MACHINE_API_PASSWORD", "").strip(),
    "api_key": os.environ.get("MACHINE_API_KEY", "").strip(),
    # Token do NOSSO endpoint (/api/webhooks/machine/?token=...), cadastrado na
    # Machine via `manage.py machine_register_webhook`. Sem ele o endpoint
    # rejeita tudo (fail-closed) e o status vem só por polling.
    "webhook_token": os.environ.get("MACHINE_WEBHOOK_TOKEN", "").strip(),
    # Forma de pagamento da corrida junto à central: F=faturado, R=carteira de
    # créditos, D=dinheiro. Confirmar com a central junto com as credenciais.
    "forma_pagamento": os.environ.get("MACHINE_FORMA_PAGAMENTO", "F"),
    "timeout": int(os.environ.get("MACHINE_TIMEOUT", "15")),
    # Parte FIXA do link de rastreio do entregador (tudo antes do pedaço que muda por
    # corrida). O botão "Acompanhar entregador" do template `pedido_saiu_entrega_rastreio`
    # é `<esta base>{{1}}`, e a Meta só aceita a variável no FIM de um prefixo fixo.
    # VAZIA = o WhatsApp sai pelo template sem rastreio (log de erro se o flow do
    # rastreio estiver ligado). Medir o formato real do link antes de preencher.
    "tracking_link_base": os.environ.get("MACHINE_TRACKING_LINK_BASE", "").strip(),
}
SHOPMAN_COURIER_ADAPTER = os.environ.get("SHOPMAN_COURIER_ADAPTER", "").strip() or None

# Catalog projection backends — project catalog changes (create/update/price/
# availability) to external channels. This is the *canonical* registry, owned by
# Offerman (OFFERMAN["PROJECTION_BACKENDS"], resolved by get_projection_backend()).
# Both the signal-driven auto-trigger (CatalogProjectHandler, per-SKU delta) and
# the manual sync_catalog_ifood command (CatalogService.project_listing, per-listing
# reconciliation) resolve their backend through this single registry.
# Missing key → handler + signals no-op. Present but broken path → raises at boot.
# Enabled per-environment via env flag so no deployment pushes to iFood until
# explicitly turned on (requires the iFood OAuth config to be present).
_CATALOG_PROJECTION_BACKENDS: dict[str, str] = {}
if os.environ.get("IFOOD_CATALOG_PROJECTION", "").strip().lower() in ("1", "true", "yes"):
    _CATALOG_PROJECTION_BACKENDS["ifood"] = "shopman.shop.adapters.catalog_projection_ifood.IFoodCatalogProjection"
# Meta (IG/FB) — projeção do catálogo social, off by default. Keyed pelo **ref do
# canal** (`meta-catalog`), igual a todo o resto do registry. Era `"meta"`, o `kind` do
# antigo `Showcase`: canal chaveava por ref e feed por kind, duas chaves para a mesma
# pergunta. Com a ADR-018 o feed É um canal, então sobra uma. Requer SHOPMAN_META
# (token + catalog_id) p/ ir live.
if os.environ.get("META_CATALOG_PROJECTION", "").strip().lower() in ("1", "true", "yes"):
    _CATALOG_PROJECTION_BACKENDS["meta-catalog"] = "shopman.shop.adapters.catalog_projection_meta.MetaCatalogProjection"

# Google Merchant — o canal de plataforma do Google (`google-shopping`) pela Merchant
# API, off by default. Escritor único do catálogo na conta: a fonte de dados é do tipo
# API, sem o arquivo do feed ao lado (docs/plans/CATALOG-PUSH-GOOGLE-META-PLAN.md).
# Conta e fonte de dados são dado da loja (`Shop.defaults["google_merchant"]`, ADR-042);
# aqui fica só o segredo (sem cofre por loja ainda) e o técnico.
SHOPMAN_GOOGLE_MERCHANT = {
    "service_account_b64": os.environ.get("GOOGLE_MERCHANT_SERVICE_ACCOUNT_B64", "").strip(),
    "api_base": os.environ.get("GOOGLE_MERCHANT_API_BASE", "https://merchantapi.googleapis.com"),
    "timeout": _env_int("GOOGLE_MERCHANT_TIMEOUT", 30),
}
if os.environ.get("GOOGLE_MERCHANT_PROJECTION", "").strip().lower() in ("1", "true", "yes"):
    _CATALOG_PROJECTION_BACKENDS["google-shopping"] = "shopman.shop.adapters.catalog_projection_google.GoogleMerchantProjection"

# ── SMS (Comtele — OTP por SMS) ─────────────────────────────────────
# WhatsApp OTP não é viável (ManyChat não tem categoria Authentication; o número único da marca
# não fica em ManyChat + Cloud API ao mesmo tempo). O código de login vai por SMS — canal padrão
# de OTP. Inerte até api_key + route. Ver docs/plans/completed/WHATSAPP-TRANSACTIONAL-CHANNEL-PLAN.md.
# API NOVA (portal.comtele.com.br): header `x-api-key` no endpoint api.comtele.com.br/messages/sms/send.
# A chave vem do portal (Configurações → Chaves de API). route = ID da rota de envio da conta
# (GET api.comtele.com.br/routes lista; use a transacional/Premium p/ OTP, não a Marketing).
SHOPMAN_SMS = {
    # Comtele (provedor BR — sender ativo). .strip() evita 401 por '\n'/espaço colado na env.
    "api_key": os.environ.get("COMTELE_API_KEY", "").strip(),
    "route": os.environ.get("COMTELE_ROUTE", "").strip(),
    "tag": os.environ.get("COMTELE_TAG", "shopman-otp"),
    # Twilio (fallback pronto — trocar o sender em DELIVERY_SENDERS['sms'] p/ usar).
    "account_sid": os.environ.get("TWILIO_ACCOUNT_SID", ""),
    "auth_token": os.environ.get("TWILIO_AUTH_TOKEN", ""),
    "from_number": os.environ.get("TWILIO_FROM_NUMBER", ""),
    "messaging_service_sid": os.environ.get("TWILIO_MESSAGING_SERVICE_SID", ""),
    "code_message": os.environ.get("SHOPMAN_SMS_CODE_MESSAGE", ""),
    "timeout": MANYCHAT_API_TIMEOUT,
}

# ── Dev-safety: adapters externos inertes em DEBUG ──────────────────
# Em DEBUG as credenciais reais ficam no .env, então SMS/WhatsApp/OTP disparariam
# mensagens de verdade num `seed`, num shell ou no dev server. A trava
# (shopman.shop.adapters._external.inert_in_debug) mantém esses adapters inertes
# em DEBUG salvo opt-in explícito. Fora de DEBUG nada disto tem efeito.
SHOPMAN_ALLOW_EXTERNAL_IN_DEBUG = _env_bool("SHOPMAN_ALLOW_EXTERNAL_IN_DEBUG", False)
SHOPMAN_SMS_ALLOW_IN_DEBUG = _env_bool("SHOPMAN_SMS_ALLOW_IN_DEBUG", False)
SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG = _env_bool("SHOPMAN_MANYCHAT_ALLOW_IN_DEBUG", False)
SHOPMAN_WHATSAPP_ALLOW_IN_DEBUG = _env_bool("SHOPMAN_WHATSAPP_ALLOW_IN_DEBUG", False)
SHOPMAN_MACHINE_ALLOW_IN_DEBUG = _env_bool("SHOPMAN_MACHINE_ALLOW_IN_DEBUG", False)
SHOPMAN_ENRICHMENT_ALLOW_IN_DEBUG = _env_bool("SHOPMAN_ENRICHMENT_ALLOW_IN_DEBUG", False)

# ── Sugestão de catálogo por GTIN (shop.services.product_enrichment) ──
# Token da API Cosmos (Bluesoft): nome, marca, NCM, peso e foto de referência.
# VAZIO = Cosmos inerte — a sugestão segue com a NF-e de compra e o Open Food
# Facts, e a tela diz que a Cosmos ficou de fora. O plano grátis dá 25
# consultas/dia; o token é segredo e mora no ambiente, nunca no repositório.
SHOPMAN_COSMOS_TOKEN = os.environ.get("SHOPMAN_COSMOS_TOKEN", "").strip()

# ── OTP Delivery Chain ───────────────────────────────────────────────
# SMS primário (Twilio), email como fallback. WhatsApp fica mapeado mas FORA da cadeia
# (ManyChat não emite template de Authentication). Debug usa console para ver o código.
DOORMAN["DELIVERY_SENDERS"] = {
    "sms": "shopman.shop.adapters.otp_sms_comtele.ComteleSMSSender",
    "email": "shopman.doorman.senders.EmailSender",
    "whatsapp": "shopman.shop.adapters.otp_manychat.ManychatOTPSender",
    "console": "shopman.doorman.senders.ConsoleSender",
}
# A cadeia escolhe apenas o transporte. OTP nunca integra resposta HTTP; testes
# e E2E capturam o código por sender explícito fora da superfície pública.
DOORMAN["DELIVERY_CHAIN"] = _csv_env_list(
    "SHOPMAN_OTP_DELIVERY_CHAIN",
    "sms,console" if DEBUG else "sms,email",
)
if DEBUG and not os.environ.get("DOORMAN_MESSAGE_SENDER_CLASS", "").strip():
    DOORMAN["MESSAGE_SENDER_CLASS"] = "shopman.doorman.senders.LogSender"

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True
# A hora que o Django formata sozinho (coluna de data do Admin) sai como a casa
# escreve, "12h45": ver config/formats/pt_BR/formats.py.
FORMAT_MODULE_PATH = ["config.formats"]

# Catálogo de tradução do projeto. O django-unfold não embarca traduções, então
# suas strings próprias ("Add new item", filtros, etc.) caem para o inglês — aqui
# fornecemos o pt-BR. Tem precedência sobre os catálogos dos apps.
LOCALE_PATHS = [os.path.join(BASE_DIR, "locale")]

# ── Unfold Admin ────────────────────────────────────────────────────
# SITE_TITLE callable reads Shop.name via model import (lazy).

from django.templatetags.static import static  # noqa: E402
from django.urls import reverse_lazy  # noqa: E402

# ── taggit ───────────────────────────────────────────────────────────
#
# Slug de tag em ASCII. Sem isto, "Sem glúten" gera o slug `sem-glúten`, e é o SLUG que
# viaja dentro de `Campaign.audience_rules` (`{"tags": ["sem-gluten"]}`): acento em chave
# de JSON é armadilha de encoding e de copiar-e-colar. Vale para as etiquetas de cliente
# (`CustomerTag`) e para as palavras-chave de produto — ninguém consulta tag por slug hoje
# (as buscas usam `name`), então a troca não muda comportamento nenhum.
TAGGIT_STRIP_UNICODE_WHEN_SLUGIFYING = True


def _unfold_site_title(request=None):
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return shop.name if shop else "Shopman"
    except Exception:
        return "Shopman"


UNFOLD = {
    "SITE_TITLE": _unfold_site_title,
    "SITE_HEADER": _unfold_site_title,
    "SITE_SYMBOL": "store",
    "DASHBOARD_CALLBACK": "shopman.backstage.admin.dashboard.dashboard_callback",
    "COMMAND": {
        "search_models": True,
        "show_history": True,
    },
    "SHOW_HISTORY": True,
    "SHOW_VIEW_ON_SITE": False,
    "SHOW_BACK_BUTTON": True,
    "STYLES": [lambda request: static("shop/css/admin.css")],
    "COLORS": {
        "primary": {
            "50": "rgb(245, 240, 235)",
            "100": "rgb(237, 229, 220)",
            "200": "rgb(213, 196, 170)",
            "300": "rgb(197, 165, 90)",
            "400": "rgb(178, 148, 75)",
            "500": "rgb(158, 131, 62)",
            "600": "rgb(130, 107, 48)",
            "700": "rgb(97, 80, 36)",
            "800": "rgb(61, 43, 31)",
            "900": "rgb(41, 29, 21)",
            "950": "rgb(25, 17, 12)",
        },
    },
    # ABA e MENU não podem apontar para a mesma tela. O Unfold marca como ativo
    # todo item do menu que participe do grupo de abas da página atual
    # (`_get_is_tab_active`), então quando Produtos, Coleções e Vitrines estavam
    # no menu E na mesma aba, os três acendiam juntos e não dava para saber onde
    # se estava. Mesmo efeito em Pedidos/Sessões/Cobranças.
    #
    # Regra: aba serve para a vizinhança que o menu NÃO mostra. Hoje isso são os
    # grupos que vivem na Configuração (preço, entrega, qualidade) — lá o menu
    # lista o escopo, não as telas, e a aba é o que liga uma tela à irmã.
    "TABS": [
        {
            "models": ["shop.promotion", "shop.coupon", "shop.ruleconfig"],
            "items": [
                {"title": "Regras de preço", "link": reverse_lazy("admin:shop_ruleconfig_changelist")},
                {"title": "Promoções", "link": reverse_lazy("admin:shop_promotion_changelist")},
                {"title": "Cupons", "link": reverse_lazy("admin:shop_coupon_changelist")},
            ],
        },
        {
            "models": [
                "shop.deliveryzone",
                "shop.deliverydistanceband",
                "shop.deliveryservice",
                "shop.courier",
                "shop.courierrate",
            ],
            "items": [
                {"title": "Zonas de entrega", "link": reverse_lazy("admin:shop_deliveryzone_changelist")},
                {"title": "Faixas de distância", "link": reverse_lazy("admin:shop_deliverydistanceband_changelist")},
                {"title": "Serviços de entrega", "link": reverse_lazy("admin:shop_deliveryservice_changelist")},
                {"title": "Entregadores da casa", "link": reverse_lazy("admin:shop_courier_changelist")},
                {"title": "Valores dos entregadores", "link": reverse_lazy("admin:shop_courierrate_changelist")},
            ],
        },
        {
            "models": ["shop.qualitydefect", "shop.qualitygrade"],
            "items": [
                {"title": "Defeitos de lote", "link": reverse_lazy("admin:shop_qualitydefect_changelist")},
                {"title": "Graus de qualidade", "link": reverse_lazy("admin:shop_qualitygrade_changelist")},
            ],
        },
        {
            "models": ["stockman.position", "stockman.stockalert"],
            "items": [
                {"title": "Posições", "link": reverse_lazy("admin:stockman_position_changelist")},
                {"title": "Alertas de estoque", "link": reverse_lazy("admin:stockman_stockalert_changelist")},
            ],
        },
        {
            "models": ["backstage.operationchecklisttemplate", "backstage.operationtasktemplate"],
            "items": [
                {
                    "title": "Modelos de checklist",
                    "link": reverse_lazy("admin:backstage_operationchecklisttemplate_changelist"),
                },
                {
                    "title": "Modelos de tarefa",
                    "link": reverse_lazy("admin:backstage_operationtasktemplate_changelist"),
                },
            ],
        },
    ],
    "SIDEBAR": {
        "show_search": True,
        "show_all_applications": False,
        "command_search": True,
        "navigation": "shopman.backstage.admin.navigation.get_sidebar_navigation",
    },
}

# ── Email ──────────────────────────────────────────────────────────

# ⚠️ O SETTING mudou de nome; a VARIÁVEL DE AMBIENTE não.
#
# O Django 6.1 deprecou todos os `EMAIL_*` e o Django 7 os remove — quem fica é
# `MAILERS`. A migração é tudo-ou-nada, e o Django faz questão disso:
#
#   1. declarar `MAILERS` junto de qualquer `EMAIL_*` levanta
#      `ImproperlyConfigured` já na carga do settings;
#   2. com `MAILERS` definido, ler `settings.EMAIL_BACKEND` levanta
#      `AttributeError` — e `getattr(settings, "EMAIL_BACKEND", "")` passa a
#      devolver o default CALADO, que é fail-open no canal de e-mail;
#   3. `override_settings(EMAIL_BACKEND=...)` deixa de valer.
#
# Por isso nenhum `EMAIL_*` sobra no código: quem lê a configuração resolvida é
# `shopman.shop.mailers.default_mailer()`, o leitor único da casa.
#
# ⚠️ Os NOMES das variáveis de ambiente continuam `EMAIL_BACKEND`, `EMAIL_HOST`,
# `EMAIL_PORT`, `EMAIL_USE_TLS`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` e
# `EMAIL_TIMEOUT`. Eles são o contrato do spec de deploy
# (`.do/app.subdomains.yaml`, `.do/app.alpha-subdomains.yaml`) e do runbook
# `conferir-spec-digitalocean.md` — ambiente vivo, não mecânica de repositório.
# O que se renomeou aqui foi o setting do Django, e só.
_EMAIL_BACKEND = os.environ.get("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
_EMAIL_HOST = os.environ.get("EMAIL_HOST", "")
_EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
_EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "true").lower() in ("true", "1")
_EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
_EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
# ⚠️ O default é DELIBERADAMENTE não-entregável, e não deve ser "consertado"
# para um domínio real. `.local` é TLD reservado a mDNS (RFC 6762): sem DNS
# público, sem SPF, sem DMARC. `notification_email.is_available()` reconhece
# esse domínio e devolve False — então "ninguém declarou o remetente" degrada
# para "canal indisponível", a cadeia de fallback segue para SMS/WhatsApp, e o
# cliente recebe o link de pagamento por outro caminho.
#
# Trocar isto por um endereço de aparência real reabre o fail-open: o relay
# aceitaria, `send()` devolveria True, a cadeia pararia no e-mail — e o cliente
# não receberia nada, com o log dizendo "Email sent".
# Em produção, declare `DEFAULT_FROM_EMAIL` no spec de deploy.
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "noreply@shopman.local")

# Web Push do backstage. O Storefront não lê estas chaves e a privada nunca
# atravessa a API. As três vazias mantêm o canal desativado; configuração
# parcial falha no deploy check SHOPMAN_E024.
VAPID_PRIVATE_KEY = os.environ.get("VAPID_PRIVATE_KEY", "").strip()
VAPID_PUBLIC_KEY = os.environ.get("VAPID_PUBLIC_KEY", "").strip()
VAPID_CLAIMS_EMAIL = os.environ.get("VAPID_CLAIMS_EMAIL", "").strip()
VAPID_TIMEOUT_SECONDS = _env_int("VAPID_TIMEOUT_SECONDS", 10)

# Quanto esperar por um servidor de SMTP que não responde. Sem isto o socket
# herda o timeout do sistema — na prática, dois minutos pendurado.
#
# Não é hipótese: a saída de rede de um PaaS pode bloquear a porta 587, e o
# sintoma dessa política não é uma recusa, é o SILÊNCIO. Um envio que pendura
# ocupa o worker de directives por dois minutos, e o que era "e-mail não saiu"
# vira "a fila de directives parou". Quinze segundos são folgados para um SMTP
# que funciona e curtos o bastante para um que não existe.
_EMAIL_TIMEOUT = int(os.environ.get("EMAIL_TIMEOUT", "15"))


# Teto de espera do botão "testar envio" do Admin. É mais curto que o do worker
# de propósito: ali há alguém olhando a tela, e um gestor não espera quinze
# segundos por um clique sem achar que travou.
_EMAIL_TIMEOUT_DIAGNOSTICO = 10


def _mailer_options(backend: str, *, timeout: int | None = None) -> dict:
    """As `OPTIONS` que ESTE backend aceita.

    ⚠️ Não dá para mandar o mesmo bloco para todo backend. No mundo dos settings
    antigos o backend de console simplesmente ignorava o host; em `MAILERS`, uma
    option que o backend não conhece levanta `InvalidMailer` ("Unknown
    options ...") — o `BaseEmailBackend` reporta em vez de engolir.

    `host` vai como string mesmo quando vazia, e de propósito: `None` levantaria
    `InvalidMailer` na construção do mailer, trocando o estado que a casa já
    trata ("SMTP sem host não entrega, a cadeia segue para SMS") por uma exceção
    em quem só queria perguntar se o canal está de pé.
    """
    if "smtp" not in backend.lower():
        return {}
    return {
        "host": _EMAIL_HOST,
        "port": _EMAIL_PORT,
        "use_tls": _EMAIL_USE_TLS,
        "username": _EMAIL_HOST_USER,
        "password": _EMAIL_HOST_PASSWORD,
        "timeout": _EMAIL_TIMEOUT if timeout is None else timeout,
    }


# Dois aliases, mesmo transporte, tetos de espera diferentes.
#
# O alias `diagnostics` existe porque a alternativa deixou de existir: o botão
# de teste do Admin pedia a conexão com `get_connection(timeout=...)`, e tanto
# o `get_connection()` quanto o argumento `connection=` do `EmailMessage` são
# deprecados no Django 6.1. Em `MAILERS`, "o mesmo servidor com outro teto" é
# um alias — e o efeito colateral é bom: os dois tetos passam a morar lado a
# lado, num lugar só, em vez de um em settings e o outro numa constante de view.
MAILERS = {
    "default": {
        "BACKEND": _EMAIL_BACKEND,
        "OPTIONS": _mailer_options(_EMAIL_BACKEND),
    },
    "diagnostics": {
        "BACKEND": _EMAIL_BACKEND,
        "OPTIONS": _mailer_options(_EMAIL_BACKEND, timeout=_EMAIL_TIMEOUT_DIAGNOSTICO),
    },
}

# `mail.E001` silenciado — a régua é do Django, a política é da casa.
#
# O check nasceu junto com `MAILERS` e reprova o `check --deploy` com ERRO
# quando o backend `default` é de desenvolvimento (console/locmem/dummy/file).
# A casa já responde a essa mesma pergunta, e responde melhor: a prontidão
# `otp_delivery` distingue "e-mail inerte" de "nenhum canal entrega", e só o
# segundo é erro. A decisão está escrita em
# `backstage/services/integration_readiness.py`: o SMS é o canal de OTP por si,
# o WhatsApp não faz OTP, e e-mail não configurado "não é pendência, é o
# desenho". Deixar o `mail.E001` de pé colocaria o Django reprovando o deploy
# por uma escolha deliberada — e um painel que fica vermelho por escolha da
# casa ensina a ignorar o vermelho que importa.
#
# ⚠️ Silenciar aqui NÃO deixa o canal mudo. Quem grita continua gritando, e em
# três lugares: `notification_email.is_available()` devolve `False` e a cadeia
# segue para SMS/WhatsApp; a projeção de diagnóstico diz na tela POR QUE não
# entrega; e a prontidão lista a perna que falta.
SILENCED_SYSTEM_CHECKS = [
    *globals().get("SILENCED_SYSTEM_CHECKS", []),
    "mail.E001",
]

# ── REST Framework ─────────────────────────────────────────────────

# Anonymous API throttle is a per-IP guardrail (120/min by default). It can be
# tuned — or disabled (empty string → no rate) — via env. Disable it ONLY for
# synthetic single-IP load testing, where one client IP would otherwise trip the
# shared limit and you'd be measuring the throttle instead of the backend.
_ANON_THROTTLE_RATE = os.environ.get("SHOPMAN_API_ANON_THROTTLE_RATE", "120/minute").strip()

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    # Dialeto canônico de erro: ValidationError de serializer sai como
    # {detail, field, errors} em vez do shape DRF cru {campo: [msgs]} — os
    # fronts leem data.detail e roteiam por data.field (shopman/shop/api_errors.py).
    "EXCEPTION_HANDLER": "shopman.shop.api_errors.exception_handler",
    # Só sessão — NUNCA BasicAuth: o default do DRF habilitaria user:senha em
    # toda a API, abrindo brute-force de senha staff sem lockout e contornando
    # o 2FA do Admin e o CSRF nos endpoints de operador.
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "DEFAULT_THROTTLE_CLASSES": [
        "shopman.shop.api_throttles.ClientIpAnonRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": _ANON_THROTTLE_RATE or None,
        "pos_customer_search": "30/minute",
        "marketing_audience_user": "30/minute",
        "marketing_audience_shop": "120/minute",
        "marketing_dangerous_user": "10/minute",
        "marketing_dangerous_shop": "30/minute",
        "marketing_fire_user": "10/hour",
        "marketing_fire_shop": "30/day",
        "marketing_ai": os.environ.get("SHOPMAN_MARKETING_AI_THROTTLE_RATE", "10/hour"),
    },
    # ⚠️ Sem isto, `BaseThrottle.get_ident` lê o PRIMEIRO valor do
    # X-Forwarded-For — o da ESQUERDA, que é o que o cliente escreve e portanto
    # forjável: trocar o cabeçalho a cada requisição zera o balde.
    # Com `NUM_PROXIES`, o DRF conta da DIREITA (`addrs[-NUM_PROXIES]`), que é a
    # ponta que a infraestrutura escreve — a mesma aritmética do
    # `doorman.get_client_ip(trusted_proxy_depth=...)`. As duas TÊM de casar,
    # senão o mesmo cliente é dois baldes diferentes; por isso leem a mesma env.
    #
    # O throttle anônimo padrão NÃO usa este número: `ClientIpAnonRateThrottle`
    # conta por `auth.client_ip`, que sabe ler o salto a mais do BFF da loja
    # (SHOPMAN_BFF_PROXY_SECRET). Fica para os throttles DRF que ainda usam o
    # `get_ident` de fábrica. Valor forjado entra à ESQUERDA e não desloca a
    # contagem pela direita.
    "NUM_PROXIES": _env_int("DOORMAN_TRUSTED_PROXY_DEPTH", 1),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "Shopman API",
    "DESCRIPTION": "API do Django Shopman — commerce suite modular.",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
    # O schema é o mapa das ~470 rotas, com corpo e resposta de cada uma: só staff
    # lê (laudo S5, 23/10). Anônimo e cliente logado recebem 403. Nenhuma
    # superfície busca `/api/schema/` em execução (os contratos saem dos
    # comandos `export_*_schema`, direto das projections).
    "SERVE_PERMISSIONS": ["rest_framework.permissions.IsAdminUser"],
    "ENUM_NAME_OVERRIDES": {
        "GuestmanCustomerTypeEnum": [
            ("individual", "Pessoa Física"),
            ("business", "Pessoa Jurídica"),
        ],
        # Fonte única dos rótulos de status da WorkOrder: os choices do modelo.
        "CraftsmanWorkOrderStatusEnum": "shopman.craftsman.models.work_order.WorkOrder.Status",
        "PaymanPaymentIntentStatusEnum": [
            ("pending", "Pendente"),
            ("authorized", "Autorizado"),
            ("captured", "Capturado"),
            ("failed", "Falhou"),
            ("cancelled", "Cancelado"),
            ("refunded", "Reembolsado"),
        ],
    },
}

# ── Logging ────────────────────────────────────────────────────────────

# ── Offerman ──────────────────────────────────────────────────────

OFFERMAN = {
    # Seam de leitura do Offerman (Product.reference_cost_q/margin_percent): o custo
    # VIVO (ADR-023), ficha técnica ativa (Craftsman) × custo preferencial do insumo
    # (Buyman). Sem custo de algum insumo obrigatório, responde None (sem chute).
    "COST_BACKEND": "shopman.shop.adapters.cost.RecipeCostBackend",
    "PRICING_BACKEND": "shopman.shop.adapters.pricing.PromotionPricingBackend",
    # Canonical catalog projection registry (env-gated above).
    "PROJECTION_BACKENDS": _CATALOG_PROJECTION_BACKENDS,
    # Alérgenos, dieta e porções são vocabulário do TENANT (shop.AttributeDefinition),
    # não do catálogo. O formulário de rótulo do Offerman renderiza os campos e
    # pergunta a este provedor como ler e gravar — é o que mantém o Core sem
    # importar o orquestrador. Sem provedor, os campos somem.
    "LABEL_ATTRIBUTES_PROVIDER": "shopman.shop.services.attributes.label_attributes_provider",
}

# ── IA ─────────────────────────────────────────────────────────────────
# Nenhuma chave, endereço ou modelo de IA mora aqui. A loja cadastra conexões
# (Admin → Conexões de IA: formato, endereço, chave cifrada, modelo, preço) e diz
# por propósito qual usa (`Shop.ai_routes`). Toda chamada passa por
# `shopman/shop/ai.py`. Texto de cliente só vai a conexão liberada para isso.
# Era `AI_ASSIST_*`/`JEV_*` por env até 12/11/2026 (ADR-042).

# Piloto de intenções da mensageria (INTENT-PILOT-PLAN).
# O ciclo automático do piloto no `maintenance_worker` (sorteia, pré-rotula, mede).
# Sem mensagem observada ele não faz nada; desligar é só pôr false.
SHOPMAN_INTENT_PILOT_ENABLED = _env_bool("SHOPMAN_INTENT_PILOT_ENABLED", True)


# MKT-038: the generic copy transport is not authorization to use it for Marketing.
# Both switches are deliberately false by default.  The second one records the human
# vendor-policy gate (retention, no-training and transfer); a credential alone must
# never make customer-facing AI appear in the operator surface.
SHOPMAN_MARKETING_AI_ASSIST_V2 = os.environ.get(
    "SHOPMAN_MARKETING_AI_ASSIST_V2", "false"
).lower() in ("true", "1", "yes")
SHOPMAN_MARKETING_AI_PROVIDER_POLICY_APPROVED = os.environ.get(
    "SHOPMAN_MARKETING_AI_PROVIDER_POLICY_APPROVED", "false"
).lower() in ("true", "1", "yes")
SHOPMAN_MARKETING_AI_TIMEOUT_SECONDS = float(
    os.environ.get("SHOPMAN_MARKETING_AI_TIMEOUT_SECONDS", "12")
)

# IP bruto da prova de consentimento (R11): no máximo 90 dias. O teto é
# irredutível por configuração; um prazo menor continua permitido. Só vale
# quando alguém roda `purge_consent_ip --apply` à mão — nada o agenda.
SHOPMAN_CONSENT_IP_RETENTION_DAYS = min(
    90,
    max(1, _env_int("SHOPMAN_CONSENT_IP_RETENTION_DAYS", 90)),
)

# ── Concierge multicanal (venda conversacional) ──────────────────────
#
# O atendente que vende pelo chat. A LÍNGUA é do modelo; o DINHEIRO é do código:
# preço, disponibilidade, sacola, prazo e pagamento saem das ferramentas
# (services do Shopman), nunca do texto gerado. Desligado por padrão: ligar é
# `SHOPMAN_CONCIERGE_ENABLED=true` + conexão de IA do propósito `concierge` liberada para mensagem de cliente.
# Cada connection declara adapter, conta, canal e autenticação próprios e permanece
# inativa até seu gate explícito. Nenhuma credencial liga outro provider por efeito
# colateral.
SHOPMAN_CONCIERGE = {
    # Contrato do núcleo. Transportes existem somente no registry explícito abaixo.
    "contract_version": int(os.environ.get("CONCIERGE_CONTRACT_VERSION", "0")),
    # Um modo por vez. Em ``observe`` nenhuma entrada chega ao modelo, à fila
    # de turnos ou ao fornecedor, mesmo se uma automação antiga chamar o endpoint.
    "operation_mode": os.environ.get("CONCIERGE_OPERATION_MODE", "assist"),
    "read_only": _env_bool("CONCIERGE_READ_ONLY", False),
    "human_return_enabled": _env_bool("CONCIERGE_HUMAN_RETURN_ENABLED", False),
    "output_retry_enabled": _env_bool("CONCIERGE_OUTPUT_RETRY_ENABLED", False),
    "transfer_enabled": _env_bool("CONCIERGE_TRANSFER_ENABLED", False),
    "enabled": _env_bool("SHOPMAN_CONCIERGE_ENABLED", False),
    # Canal de VENDA dos pedidos do chat (Channel.ref). Confirmação, pagamento e
    # estoque vêm da config desse canal, como em qualquer superfície.
    "channel_ref": os.environ.get("CONCIERGE_CHANNEL_REF", "whatsapp"),
    # Teto diário de turnos por conversa.
    "max_turns_per_day": int(os.environ.get("CONCIERGE_MAX_TURNS_PER_DAY", "80")),
    # Memória da conversa: por quantos dias o pedido entregue ou cancelado segue como
    # "pedido recente" ("chegou, obrigado", "esqueci o suco"), ou até o próximo pedido.
    "recent_order_days": int(os.environ.get("CONCIERGE_RECENT_ORDER_DAYS", "7")),
    # Segundos entre a chegada da mensagem e o processamento: o webhook responde
    # em milissegundos e a diretiva fica para o worker (nunca inline no request).
    "dispatch_delay_seconds": int(os.environ.get("CONCIERGE_DISPATCH_DELAY_SECONDS", "1")),
    # Sugestão de adicional no recap. Estava DESLIGADA porque a regra da casa era
    # "o item mais popular que não está na sacola" — cega ao contexto, ofereceu
    # Água a quem levava pão. Religada na F1 do WP-SUGESTÃO: quem escolhe agora é
    # `shop.projections.suggestions`, sobre co-ocorrência do histórico (lift, não
    # popularidade) e os pareamentos configuráveis de `suggestion.complement`.
    # Continua UMA por conversa — o `suggestion_offered` em `Conversation.flags`.
    "suggest_add_ons": _env_bool("CONCIERGE_SUGGEST_ADD_ONS", True),
    # Triagem (D32, aprovada pelo dono em 02/10/2026): toda mensagem ganha uma das
    # 12 intenções e uma urgência. A regra local roda sempre; com esta chave ligada,
    # o Jev (a conexão de IA do propósito `decision`, D-028) propõe a intenção e
    # diz se a mensagem traz mais de uma parte. A triagem não chama modelo de texto
    # (WP-08). Sem aprovação, sem chave ou com falha, vale a regra local.
    "triage_with_model": _env_bool("CONCIERGE_TRIAGE_WITH_MODEL", True),
    # Primeira connection real. Novos providers/canais entram como irmãos com o
    # mesmo contrato; nenhuma view ou service recebe defaults de transporte.
    "connections": {
        "manychat-whatsapp-primary": {
            "active": _env_bool("CONCIERGE_MANYCHAT_WHATSAPP_ACTIVE", False),
            "provider": "manychat",
            "account": os.environ.get("CONCIERGE_ACCOUNT_ID", ""),
            "channel": "whatsapp",
            "adapter_path": "shopman.storefront.concierge.transport.ManyChatWhatsAppAdapter",
            "options": {
                "authentication": {
                    "scheme": "api_key",
                    "keys": [
                        value
                        for value in (
                            os.environ.get("CONCIERGE_API_KEY", ""),
                            os.environ.get("CONCIERGE_API_KEY_PREVIOUS", ""),
                        )
                        if value
                    ],
                },
                "allowed_subjects": [
                    value.strip()
                    for value in os.environ.get("CONCIERGE_ALLOWED_SUBSCRIBERS", "").split(",")
                    if value.strip()
                ],
                "identity_link_enabled": _env_bool("CONCIERGE_IDENTITY_LINK_ENABLED", False),
                "stable_event_identity_verified": _env_bool(
                    "CONCIERGE_MANYCHAT_EVENT_ID_VERIFIED", False
                ),
                "delivery_receipts": False,
                "handoff_field": os.environ.get("CONCIERGE_HANDOFF_FIELD", "concierge_handoff"),
                "pilot_prefixes": ["#concierge", "#c"],
                "pilot_entry_text": "oi",
                # Captura passiva usa o mesmo ingresso autenticado, mas nunca
                # chama modelo/worker. Quatro gates independentes evitam coleta
                # geral por uma lista vazia ou por uma única flag equivocada.
                "observation": {
                    "enabled": _env_bool("CONCIERGE_OBSERVATION_ENABLED", False),
                    "privacy_approved": _env_bool(
                        "CONCIERGE_OBSERVATION_PRIVACY_APPROVED", False
                    ),
                    "notice_version": os.environ.get(
                        "CONCIERGE_OBSERVATION_NOTICE_VERSION", ""
                    ),
                    # O service converte e valida. Preservar o valor cru faz um
                    # typo falhar fechado em vez de virar silenciosamente 30 dias.
                    # 30 (o teto aceito) durante o aprendizado, por decisão do dono
                    # em 23/09/2026; depois encurta. Mudar o valor vale também para
                    # o que já foi guardado (``align_observation_retention``).
                    "retention_days": os.environ.get(
                        "CONCIERGE_OBSERVATION_RETENTION_DAYS", "30"
                    ),
                    "allow_all_subjects": _env_bool(
                        "CONCIERGE_OBSERVATION_ALLOW_ALL_SUBJECTS", False
                    ),
                    "allowed_subjects": [
                        value.strip()
                        for value in os.environ.get(
                            "CONCIERGE_OBSERVATION_ALLOWED_SUBSCRIBERS", ""
                        ).split(",")
                        if value.strip()
                    ],
                },
                "response_window": {
                    "policy": "manychat-whatsapp-customer-care-24h-v1",
                    "source": "manychat_whatsapp_last_interaction",
                    "field": "provider_timestamp",
                    "timezone": os.environ.get("CONCIERGE_WHATSAPP_INTERACTION_TIMEZONE", ""),
                    "authentication": "api_key",
                    "duration_seconds": 24 * 60 * 60,
                    "purposes": ["reply", "handoff_ack"],
                },
            },
        },
    },
}

# ── Craftsman (micro-MRP integration) ──────────────────────────────

CRAFTSMAN = {
    # Stock ledger writes (consume ingredients + receive output) flow through the
    # `production_changed` signal handlers in craftsman.contrib.stockman — the
    # single canonical write path. INVENTORY_BACKEND is the read-only seam de
    # validação de disponibilidade de insumos, ligado desde o WP-B5b (Buyman
    # Fase 1, com estoque de insumo no seed) — guardrail ativo em adjust/finish.
    "INVENTORY_BACKEND": "shopman.shop.adapters.inventory.InventoryAvailabilityBackend",
    # Demanda = pedidos (craftsman.contrib.demand) + a hora em que a prateleira
    # zerou (ledger de estoque). O dia que esgotou mostra o estoque que havia,
    # não a procura que houve; sem a correção, o produto que acaba cedo ensina
    # que vende pouco e a sugestão perpetua a falta.
    "DEMAND_BACKEND": "shopman.shop.adapters.demand.LedgerAwareDemandBackend",
    # Composed: Offerman (vendáveis) + Buyman (insumos/Material). Resolução-only
    # (unidade do insumo p/ cross-check de RecipeItem) — não toca disponibilidade.
    "CATALOG_BACKEND": "shopman.shop.adapters.catalog_backend.ComposedCatalogBackend",
    # Campo estruturado Recipe.meta["production_lifecycle"] no admin de receitas:
    # as variantes vivem no dispatch do orquestrador (ADR-007); o pacote só
    # renderiza o que o provider entrega (sem provider = sem campo).
    "PRODUCTION_LIFECYCLE_PROVIDER": "shopman.shop.production_lifecycle.production_lifecycle_choices",
    # Cross-aggregate production writes use the host's canonical facade without
    # making the standalone Craftsman package import a surface/orchestrator.
    "PRODUCTION_COMMAND_BACKEND": "shopman.shop.adapters.production.CanonicalProductionCommands",
}

STOCKMAN = {
    # Shelf-life LIGADO (Buyman WP-B5): validator composto resolve vendáveis pelo
    # Offerman (is_sellable/shelf_life/pause reais) e insumos pelo Buyman (Material).
    # Disponibilidade de VENDA filtra vencidos/pausados; holds de PRODUÇÃO
    # (purpose="workorder") reservam estoque físico e ignoram o gate de venda
    # (insumo é não-vendável por natureza) — ver StockHolds.hold + test_production_stock.
    # A lot-consistency (Batch.clean) ativa com validator real configurado.
    "SKU_VALIDATOR": os.environ.get(
        "STOCKMAN_SKU_VALIDATOR",
        "shopman.shop.adapters.sku_validator.ComposedSkuValidator",
    ),
    # When on, a lot whose expiry exceeds the product's shelf_life window is
    # rejected at save; off (default) surfaces it as a non-blocking admin warning.
    "STRICT_SHELF_LIFE_WINDOW": _env_bool("STOCKMAN_STRICT_SHELF_LIFE_WINDOW", False),
    # O pacote permanece agnóstico; o host projeta a política completa do
    # canal (posições, validade e allowlist opaca de graus) no read/write path.
    "CHANNEL_SCOPE_RESOLVER": "shopman.shop.adapters.stock.get_channel_scope",
}

# Cooldown between repeated stock alerts for the same SKU (minutes).
STOCKMAN_ALERT_COOLDOWN_MINUTES = int(os.environ.get("STOCKMAN_ALERT_COOLDOWN_MINUTES", "60"))

# ── Guestman ─────────────────────────────────────────────────────────

# Available keys: DEFAULT_REGION, EVENT_CLEANUP_DAYS, ORDER_HISTORY_BACKEND
# See packages/guestman/shopman/guestman/conf.py for defaults.
_GUESTMAN_ORDER_HISTORY_BACKEND = os.environ.get(
    "GUESTMAN_ORDER_HISTORY_BACKEND",
    "shopman.guestman.adapters.orderman.OrdermanOrderHistoryBackend",
)
GUESTMAN = {"ORDER_HISTORY_BACKEND": _GUESTMAN_ORDER_HISTORY_BACKEND} if _GUESTMAN_ORDER_HISTORY_BACKEND else {}

# RFM thresholds. Empty dict uses built-in defaults from conf.py.
# Keys: RFM_RECENCY_THRESHOLDS, RFM_FREQUENCY_THRESHOLDS, RFM_MONETARY_THRESHOLDS
GUESTMAN_INSIGHTS = {}

# Loyalty tier thresholds. Empty dict uses built-in defaults from conf.py.
# Keys: TIER_THRESHOLDS
GUESTMAN_LOYALTY = {}

# ── Orderman ─────────────────────────────────────────────────────────

# Available keys: DEFAULT_PERMISSION_CLASSES, ADMIN_PERMISSION_CLASSES,
# CUSTOMER_FENCE (porto da cerca do titular), CHANNEL_MODEL (o Channel do host).
# See packages/orderman/shopman/orderman/conf.py for defaults.
ORDERMAN = {
    "CUSTOMER_FENCE": "shopman.guestman.adapters.orderman.GuestmanCustomerFence",
    "CHANNEL_MODEL": "shop.Channel",
}

# ── Shopman Instance Hooks (optional) ────────────────────────────────

# Customer strategy modules to load on startup.
# Each module must register its strategies on import.
# Default is empty: the framework base must stay instance-agnostic.
SHOPMAN_CUSTOMER_STRATEGY_MODULES = _csv_env_list("SHOPMAN_CUSTOMER_STRATEGY_MODULES")

# ── Shopman Adapters ──────────────────────────────────────────────────

SHOPMAN_PAYMENT_ADAPTERS = {
    # Pix: a omissão configura o comportamento restritivo. Em DEBUG o simulador
    # é a conveniência certa de dev; fora de DEBUG, esquecer a env não pode
    # significar "cobre com gateway de mentira" — significa a Efí, que sem
    # credencial levanta `EfiNotConfigured` e para o pedido com erro visível.
    # (O `_DEFAULTS` do registry é o último recurso e nunca é alcançado
    # enquanto esta chave existir; por isso a trava honesta mora aqui.)
    "pix": os.environ.get("SHOPMAN_PIX_ADAPTER")
    or ("shopman.shop.adapters.payment_mock" if DEBUG else "shopman.shop.adapters.payment_efi"),
    # Cartão nasce apontando para o gateway REAL. Não há cartão simulado: o
    # `payment_mock` recusa `method="card"` de propósito, porque o que precisa
    # ser testado no cartão (redirect, 3DS, recusa, webhook) só existe no
    # gateway — e o Stripe entrega tudo isso em modo de teste (`sk_test_`).
    # Enquanto o default aqui era o simulador, esquecer de setar a env valia
    # "pedido pago sem cobrança"; agora vale "pagamento indisponível", que é o
    # erro certo para um sistema de dinheiro sem gateway. Desligar de propósito é
    # `SHOPMAN_CARD_ADAPTER=disabled` (`shop.adapters.PAYMENT_METHOD_DISABLED`).
    "card": os.environ.get("SHOPMAN_CARD_ADAPTER", "shopman.shop.adapters.payment_stripe"),
    # LINK DE PAGAMENTO — a cobrança remota que o balcão gera para um pedido que
    # o cliente paga depois, do celular. Nasce apontando para o mesmo gateway do
    # cartão porque é o que já está de pé e já entrega o que o link precisa
    # (URL hospedada, 3DS, recusa, webhook). Qual provedor fica é decisão de WP
    # próprio — Stone e Stripe estão os dois na mesa —, e trocar é trocar ESTA
    # env, não o código: o PDV só sabe que existe um `checkout_url` para mostrar.
    # Em DEBUG cai no simulador, pelo mesmo motivo do Pix logo acima: o que
    # precisa ser exercitado no dev é o GESTO do balcão (a URL aparecer, o
    # operador copiar, o pedido ficar aguardando), e sem isso o fluxo morre no
    # clique. Fora de DEBUG, esquecer a env NÃO pode significar "cobre com
    # gateway de mentira" — significa o gateway real do cartão, que sem
    # credencial para o pedido com erro visível.
    "link": os.environ.get("SHOPMAN_LINK_ADAPTER")
    or (
        "shopman.shop.adapters.payment_mock"
        if DEBUG
        else os.environ.get("SHOPMAN_CARD_ADAPTER", "shopman.shop.adapters.payment_stripe")
    ),
    # ⚠️ `credit` e `debit` NÃO entram aqui, e a ausência é a configuração: no
    # balcão a maquininha é FÍSICA e o operador atesta o que aconteceu. Eles
    # liquidam por `PaymentIntent.METHODS_WITHOUT_GATEWAY`. Quando o TEF da Stone
    # entrar (WP próprio), a captura passa a vir do terminal — e ainda assim não
    # é um adapter de gateway remoto que resolve isso.
    "cash": None,
    "external": None,
}
# ── Payman ───────────────────────────────────────────────────────────
# O estorno do Admin de cobranças devolve pelo gateway pelo MESMO caminho do
# estorno do pedido (adapters acima). Sem esta chave o Admin não estorna.
# See packages/payman/shopman/payman/conf.py.
PAYMAN = {"REFUND_BACKEND": "shopman.shop.adapters.payman_refund.GatewayRefundBackend"}
SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS = _env_bool("SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS", False)
# "O cliente pode quitar o próprio pedido com um clique?" — pergunta SEPARADA de
# "este ambiente pode rodar com gateway simulado?" (a de cima). Enquanto as duas
# compartilhavam interruptor, a loja pública de staging exibia "Simular pagamento"
# na tela de Pix de qualquer visitante. Nasce desligado: ligar é decisão de quem
# conduz uma rodada de testes. Ver `shop/services/payment.py::mock_capture_allowed`.
SHOPMAN_EXPOSE_MOCK_CAPTURE = _env_bool("SHOPMAN_EXPOSE_MOCK_CAPTURE", False)
SHOPMAN_MOCK_PIX_AUTO_CONFIRM = _env_bool("SHOPMAN_MOCK_PIX_AUTO_CONFIRM", False)
SHOPMAN_MOCK_PIX_CONFIRM_DELAY_SECONDS = int(os.environ.get("SHOPMAN_MOCK_PIX_CONFIRM_DELAY_SECONDS", "10"))

# ── Piloto automático de staging ─────────────────────────────────────
# Um testador sozinho no staging não tem cozinha nem gestor do outro lado: sem
# ninguém no backstage, o pedido dele para em "Aceito" e a cascata de estados
# nunca é vista até o fim. Com isto ligado, cada mudança de status agenda uma
# Directive `staging.autopilot` que dá o PRÓXIMO passo do operador — pelos
# MESMOS services do gestor (confirm_order/advance_order), com os mesmos
# guardas. Não existe caminho de lifecycle paralelo: só um operador de mentira
# apertando os botões de verdade.
#
# ⚠️ NUNCA em produção — o check SHOPMAN_E012 recusa o boot se
# SHOPMAN_ENVIRONMENT=production, e o próprio agendador se cala por garantia.
SHOPMAN_STAGING_AUTOPILOT = _env_bool("SHOPMAN_STAGING_AUTOPILOT", False)
# Espera entre um passo e o outro. Curta o bastante para o testador ver o
# pedido inteiro em poucos minutos, longa o bastante para ele LER cada estado.
SHOPMAN_STAGING_AUTOPILOT_DELAY_SECONDS = _env_int("SHOPMAN_STAGING_AUTOPILOT_DELAY_SECONDS", 30)
# Canais cobertos. Vazio (default) = todos. Preencher para deixar um canal de
# fora quando alguém estiver testando o backstage de verdade nele (ex.: "web"
# roda sozinho enquanto o PDV fica na mão do operador).
SHOPMAN_STAGING_AUTOPILOT_CHANNELS = _csv_env_list("SHOPMAN_STAGING_AUTOPILOT_CHANNELS")

# Observabilidade da fila de directives (ADR-003) — thresholds do
# check_directive_health, que roda no ciclo do maintenance_worker.
# Defaults seguem a ADR ("failed > 5 em 1h", "queued com available_at
# < now - 10min acumulam"); heartbeat 15min tolera restart de deploy sem flap.
SHOPMAN_DIRECTIVE_FAILED_ALERT_THRESHOLD = int(os.environ.get("SHOPMAN_DIRECTIVE_FAILED_ALERT_THRESHOLD", "5"))
SHOPMAN_DIRECTIVE_FAILED_WINDOW_MINUTES = int(os.environ.get("SHOPMAN_DIRECTIVE_FAILED_WINDOW_MINUTES", "60"))
SHOPMAN_DIRECTIVE_BACKLOG_ALERT_THRESHOLD = int(os.environ.get("SHOPMAN_DIRECTIVE_BACKLOG_ALERT_THRESHOLD", "5"))
SHOPMAN_DIRECTIVE_BACKLOG_AGE_MINUTES = int(os.environ.get("SHOPMAN_DIRECTIVE_BACKLOG_AGE_MINUTES", "10"))
SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES = int(os.environ.get("SHOPMAN_WORKER_HEARTBEAT_STALE_MINUTES", "15"))

# Erro não tratado (500) vira OperatorAlert — ver
# shopman/shop/services/unhandled_errors.py. A janela é a identidade do dedupe
# no tempo: dentro dela, o mesmo (exceção + arquivo:linha) é o mesmo aviso. Uma
# hora é o meio-termo entre "o dono soube" e "mil linhas de um bug só".
SHOPMAN_UNHANDLED_EXCEPTION_WINDOW_MINUTES = int(os.environ.get("SHOPMAN_UNHANDLED_EXCEPTION_WINDOW_MINUTES", "60"))

# Integrações cujo estado degradado é DECISÃO REGISTRADA deste deployment, e
# não desvio. Provedor listado aqui (pelo `provider` da prontidão: `focus_nfe`,
# `efi_pix`, `stripe_card`, `payment_link`, `otp_delivery` e, com Compras ligada,
# `purchase_nfe`) nunca passa de
# `warning` no check_integration_drift e usa a janela longa — lembrete semanal
# em vez de crítico diário. Existe para a instância que se declara `production`
# e mantém, de propósito, a NFC-e em homologação: um alerta que grita todo dia
# sobre uma escolha do dono ensina a ignorar o vermelho. Silenciar de vez não é
# opção: a decisão de hoje é a surpresa de daqui a três meses.
SHOPMAN_INTEGRATION_DRIFT_EXPECTED = _csv_env_list("SHOPMAN_INTEGRATION_DRIFT_EXPECTED")

SHOPMAN_NOTIFICATION_ADAPTERS = {
    "manychat": "shopman.shop.adapters.notification_manychat",
    "email": "shopman.shop.adapters.notification_email",
}
if DEBUG or os.environ.get("SHOPMAN_ENABLE_CONSOLE_NOTIFICATION_ADAPTER", "").lower() in ("true", "1", "yes"):
    SHOPMAN_NOTIFICATION_ADAPTERS["console"] = "shopman.shop.adapters.notification_console"

SHOPMAN_STOCK_ADAPTER = "shopman.shop.adapters.stock"

SHOPMAN_FISCAL_ADAPTER = os.environ.get("SHOPMAN_FISCAL_ADAPTER") or None

# Resolver(es) plugáveis que decidem SE a NFC-e é emitida por pedido: caminho pontilhado
# para um callable(order) -> bool. VÁRIOS separados por vírgula = OR. Motor em
# fiscal.emission_resolver; exemplos + combinadores (any_of/all_of/not_) em
# shopman.shop.fiscal_resolvers.
# PADRÃO PRÁTICO (Nelson): on_request_or_tax_id + on_requested_receipt — emite se o cliente
# informou CPF/CNPJ ("CPF na nota") OU se o balcão pediu o documento (impresso OU por
# e-mail). Os três são o mesmo gesto: pedir. E nem DANFE nem XML existem sem NFC-e
# autorizada — o papel e o anexo são espelhos da nota —, então o pedido de impressão e o
# pedido de e-mail têm que valer como pedido de nota, sob pena de o operador prometer a
# bobina (ou a caixa de entrada) e nada sair. E intermediated_sale: a venda por marketplace
# (iFood) emite sempre, presencial quando sem CPF (decisão de 24/09 e ADR-035); o pagamento
# dela é `external` e nenhum resolver de forma de pagamento o enxerga. Pablo redefine no
# go-live via env.
SHOPMAN_FISCAL_EMISSION_RESOLVER = (
    os.environ.get("SHOPMAN_FISCAL_EMISSION_RESOLVER")
    or "shopman.shop.fiscal_resolvers.on_request_or_tax_id,shopman.shop.fiscal_resolvers.on_requested_receipt,"
    "shopman.shop.fiscal_resolvers.intermediated_sale"
)
# Porteiro fiscal do catálogo: com isto LIGADO, publicar um vendável num canal de
# venda exige classificação fiscal completa (perfil + NCM; CEST na revenda) — em
# QUALQUER porta (admin, seed, sync do iFood, script), porque a guarda é signal.
# DESLIGADO no pré-go-live: o catálogo ainda está sendo classificado com o
# contador. Liga na virada, junto com o adapter fiscal. Gate em
# shopman.shop.handlers.fiscal_gate; para ver o estrago antes de ligar,
# `manage.py fiscal_audit_catalog`.
SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH = _env_bool("SHOPMAN_FISCAL_REQUIRE_CLASSIFICATION_ON_PUBLISH", False)

# Intermediador da transação (Ajuste SINIEF 22/20 — CONFAZ, efeitos desde abr/2021):
# a NFC-e de venda feita em plataforma de terceiro tem que identificar QUEM intermediou
# (indIntermed + grupo infIntermed: CNPJ do intermediador e o identificador do cadastro
# da LOJA na plataforma). Mapa canal → dados do intermediador; canal ausente aqui é
# venda direta da casa, e a nota dele não muda em nada.
#
# Declarar o canal aqui também corrige a BASE da nota: o total de um pedido de
# marketplace carrega receita da plataforma (o iFood documenta que as `additionalFees`
# "não devem ser adicionadas à nota fiscal") e uma taxa de entrega que só é da casa
# quando foi a casa que entregou. Motor em shopman.shop.fiscal_intermediary.
#
# ⚠️ `id_cad_int_tran` NASCE VAZIO de propósito: o que o Paraná aceita ali é pergunta
# em aberto para o contador, e sem ele o grupo não sai (a Focus exige os dois juntos).
# Enquanto estiver vazio, toda NFC-e de venda intermediada gera alerta de operador.
SHOPMAN_FISCAL_INTERMEDIARIES = {
    "ifood": {
        # iFood.com Agência de Restaurantes Online S.A.
        "cnpj": os.environ.get("FISCAL_INTERMEDIARY_IFOOD_CNPJ", "14380200000121"),
        "id_cad_int_tran": os.environ.get("FISCAL_INTERMEDIARY_IFOOD_ID_CAD", "").strip(),
    },
}

SHOPMAN_FOCUS_NFE = {
    "environment": os.environ.get("FOCUS_NFE_ENVIRONMENT", "homologacao").strip().lower() or "homologacao",
    "token": os.environ.get("FOCUS_NFE_TOKEN", ""),
    "cnpj_emitente": os.environ.get("FOCUS_NFE_CNPJ_EMITENTE", ""),
    "serie_nfce": os.environ.get("FOCUS_NFE_NFCE_SERIE", ""),
    "completa_nfce": os.environ.get("FOCUS_NFE_NFCE_COMPLETA", "1"),
    "local_destino_nfce": os.environ.get("FOCUS_NFE_NFCE_LOCAL_DESTINO", "1"),
    "presenca_comprador_nfce": os.environ.get("FOCUS_NFE_NFCE_PRESENCA_COMPRADOR", "1"),
    # Modalidade do frete (X02) — tabela do MOC 7.00, Anexo I, item 357, criada
    # pela NT 2016.002: 0=CIF remetente, 1=FOB destinatário, 2=por conta de
    # Terceiros, 3=Transporte Próprio do remetente, 4=Transporte Próprio do
    # destinatário, 9=Sem Ocorrência de Transporte.
    #
    # Três casos, três valores — ver `_delivery_freight_mode` no adapter:
    # venda sem entrega = 9; entrega da CASA = 3 (transporte próprio);
    # entrega de PLATAFORMA = 2 (o iFood contratou e bancou o frete; 9 seria
    # afirmar que transporte não houve, e houve).
    "modalidade_frete_nfce": os.environ.get("FOCUS_NFE_NFCE_MODALIDADE_FRETE", "9"),
    "modalidade_frete_delivery": os.environ.get("FOCUS_NFE_NFCE_MODALIDADE_FRETE_ENTREGA", "3"),
    "modalidade_frete_third_party": os.environ.get(
        "FOCUS_NFE_NFCE_MODALIDADE_FRETE_TERCEIRO", "2"
    ),
    "natureza_operacao": os.environ.get("FOCUS_NFE_NATUREZA_OPERACAO", "VENDA AO CONSUMIDOR"),
    # CFOP de fabricação própria decidido pelo dono em 2026-08-19 (5102, não 5101:
    # a Nelson não é registrada como indústria). Mesmo valor do perfil `standard`
    # em shopman.fiscalman.classification — docs/reference/fiscal-cfop-5101-vs-5102.md.
    "default_cfop_nfce": os.environ.get("FOCUS_NFE_NFCE_DEFAULT_CFOP", "5102"),
    "timeout": int(os.environ.get("FOCUS_NFE_TIMEOUT", "30")),
    "base_url": os.environ.get("FOCUS_NFE_BASE_URL", ""),
}
#: Em quantos MINUTOS após a Autorização de Uso uma NFC-e ainda pode ser
#: cancelada. É prazo de lei, não preferência da loja — por isso mora aqui, no
#: deployment (que sabe em que UF está), e não em ``Shop.defaults``.
#:
#: **30 minutos no Paraná.** RICMS/PR (Decreto 7.871/2017), Anexo III, Subanexo
#: I, art. 35, na redação do Decreto 10.858/2018 (alteração 194ª, efeitos desde
#: 1º.10.2018): "O emitente poderá solicitar o cancelamento da NFC-e, desde que
#: não tenha havido a saída da mercadoria, em prazo não superior a 30 (trinta)
#: minutos, contado do momento em que foi concedida a Autorização de Uso da
#: NFC-e". O nacional é o Ajuste SINIEF 19/16, cláusula décima quinta, na
#: redação do Ajuste SINIEF 7/18, que fixa os 30 minutos como TETO que cada UF
#: pode reduzir — o PR não reduziu.
#:
#: ⚠️ São DUAS condições cumulativas, e esta constante é só a primeira: a outra
#: é "não ter havido a saída da mercadoria". Ver
#: ``shopman.shop.services.fiscal.GOODS_NOT_DISPATCHED``.
#:
#: ⚠️ As 24 horas que circulam por aí são a redação ORIGINAL do art. 35, morta
#: em 30.9.2018 — e as 168 horas são NF-e modelo 55 (Subanexo I, art. 11), mais
#: a hipótese de contingência do art. 35-A. Nenhuma das duas vale para a NFC-e
#: desta casa. **Não existe cancelamento extemporâneo de NFC-e no PR**: fora do
#: prazo o caminho é documento fiscal de estorno (RICMS/2017, art. 298, VII),
#: limpo dentro do mesmo período de apuração e, depois dele, com os acréscimos
#: legais do § 2º do mesmo artigo.
#:
#: Só mexa daqui se a loja mudar de UF, e com a norma da UF nova na mão.
SHOPMAN_NFCE_CANCELLATION_WINDOW_MINUTES = int(
    os.environ.get("NFCE_CANCELLATION_WINDOW_MINUTES", "30")
)

SHOPMAN_PURCHASE_INVOICE_READER = os.environ.get("SHOPMAN_PURCHASE_INVOICE_READER", "").strip()
SHOPMAN_PURCHASE_NFE = {
    "environment": os.environ.get("PURCHASE_NFE_ENVIRONMENT", SHOPMAN_FOCUS_NFE["environment"]).strip().lower()
    or SHOPMAN_FOCUS_NFE["environment"],
    "uf": os.environ.get("PURCHASE_NFE_UF", "41").strip() or "41",
    "recipient_document": os.environ.get(
        "PURCHASE_NFE_RECIPIENT_DOCUMENT",
        os.environ.get("FOCUS_NFE_CNPJ_EMITENTE", ""),
    ).strip(),
    "certificate_path": os.environ.get("PURCHASE_NFE_CERTIFICATE_PATH", "").strip(),
    "certificate_pfx_base64": os.environ.get("PURCHASE_NFE_CERTIFICATE_PFX_BASE64", "").strip(),
    "certificate_password": os.environ.get("PURCHASE_NFE_CERTIFICATE_PASSWORD", ""),
    "auto_manifest_ciencia": _env_bool("PURCHASE_NFE_AUTO_MANIFEST_CIENCIA", False),
    "xml_dir": os.environ.get("PURCHASE_NFE_XML_DIR", "").strip(),
    # Fuzzy só gera sugestão visível na linha (nunca preenche materialSku);
    # 0 desliga.
    "fuzzy_match_min_score": int(os.environ.get("PURCHASE_NFE_FUZZY_MATCH_MIN_SCORE", "87") or 0),
}
# Desconto manual no PDV acima deste valor (centavos) exige aprovação gerencial
# por PIN. Default R$ 5,00 (500q) — política definida pelo Pablo (2026-07-13,
# Questão 2 do QA exploratório do backstage). Overrides de preço exigem
# aprovação SEMPRE, independente deste piso.
SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q = int(os.environ.get("SHOPMAN_POS_DISCOUNT_APPROVAL_THRESHOLD_Q", "500"))
SHOPMAN_ACCOUNTING_BACKEND = None

# Endereço que recebe os alertas críticos e as notificações de sistema (sem
# pedido): o dono/gestor, não o operador de balcão. Sem ele, o alerta crítico
# por e-mail termina num aviso de log e a notificação de sistema cai no
# DEFAULT_FROM_EMAIL.
SHOPMAN_ALERT_EMAIL = os.environ.get("SHOPMAN_ALERT_EMAIL", "").strip() or None

# Retenção da trilha de acessos de operador (SignInEvent), em dias.
# 180 dias: longo o bastante para investigar "mês passado", curto o bastante para
# a tabela nunca virar problema. A varredura roda no maintenance_worker.
SHOPMAN_SIGN_IN_AUDIT_RETENTION_DAYS = int(os.environ.get("SHOPMAN_SIGN_IN_AUDIT_RETENTION_DAYS", "180"))

SHOPMAN_STRIPE = {
    "publishable_key": STRIPE_PUBLISHABLE_KEY,
    "secret_key": STRIPE_SECRET_KEY,
    "webhook_secret": os.environ.get("STRIPE_WEBHOOK_SECRET", ""),
    "capture_method": os.environ.get("STRIPE_CAPTURE_METHOD", "manual"),
    # Public origin used to build absolute success_url / cancel_url passed to
    # Stripe Checkout. Must include scheme (http://localhost:8000 in dev).
    "domain": os.environ.get("SHOPMAN_DOMAIN", "http://localhost:8000"),
}

SHOPMAN_EFI = {
    "sandbox": os.environ.get("EFI_SANDBOX", "true").lower() in ("true", "1", "yes"),
    "client_id": os.environ.get("EFI_CLIENT_ID", ""),
    "client_secret": os.environ.get("EFI_CLIENT_SECRET", ""),
    "certificate_path": _efi_certificate_path(),
    "pix_key": os.environ.get("EFI_PIX_KEY", ""),
}

# Ambiente de cobrança (Efí) e fiscal (Focus) é decisão EXPLÍCITA do spec de
# deploy. Os defaults acima (`EFI_SANDBOX=true`, `homologacao`) continuam
# servindo o dev local e o staging, mas em produção a omissão não pode virar
# política: Pix que cobra num gateway que não recebe e NFC-e que não existe no
# SEFAZ, os dois calados. Esta lista diz quais das duas variáveis o ambiente
# NÃO declarou; o `SHOPMAN_E026` reprova o deploy de produção enquanto ela não
# estiver vazia (shopman/shop/checks.py). Vazio conta como não declarado.
SHOPMAN_UNDECLARED_PROVIDER_ENVIRONMENTS = tuple(
    name
    for name in ("EFI_SANDBOX", "FOCUS_NFE_ENVIRONMENT")
    if not os.environ.get(name, "").strip()
)

SHOPMAN_EFI_WEBHOOK = {
    # Shared secret between EFI dashboard and this service. MUST be set in
    # every environment — including local dev — because webhook authentication
    # uses the exact same code path in dev and prod. No bypass flag.
    #
    # Local dev: set EFI_WEBHOOK_TOKEN in `.env` to any non-empty value and
    # use `make shopman-efi-test-webhook` (or the equivalent test fixture) to
    # POST test payloads signed with the same token. See
    # shopman/shop/webhooks/efi.py for the verification contract.
    "webhook_token": os.environ.get("EFI_WEBHOOK_TOKEN", ""),
    # Optional: header name that a fronting proxy (nginx, traefik) sets to
    # "SUCCESS" after validating EFI's mTLS client certificate. When present
    # and equal to "SUCCESS", the request is treated as pre-authenticated by
    # the proxy. The shared token is still verified as defense-in-depth.
    "mtls_header": os.environ.get("EFI_MTLS_HEADER", "HTTP_X_SSL_CLIENT_VERIFY"),
    # Optional: IPs/CIDRs de onde a EFI notifica (EFI_WEBHOOK_IP_ALLOWLIST,
    # separados por vírgula). VAZIA = sem enforcement, e é esse o default: uma
    # lista ausente não pode derrubar o webhook de produção. Configurada, é a
    # terceira camada (a EFI documenta mTLS, allowlist de IP e hash na URL; sem
    # proxy mTLS na DO, só as duas últimas são nossas).
    #
    # ⚠️ Deliberadamente SEM exemplo de valor aqui. A EFI notifica de elastic IPs
    # da AWS e suas duas páginas oficiais discordam (a doc corrente publica um
    # endereço; a central de ajuda, 28, num artigo datado de 2017). Um exemplo
    # plausível neste arquivo vira valor copiado, e allowlist errada devolve 401
    # em todo webhook de pagamento — pior que allowlist ausente. Antes de ligar,
    # leia o levantamento e o procedimento em
    # docs/runbooks/release-secrets-runbook.md, seção "Allowlist de IP".
    #
    # Ver o contrato de o que é confiado como IP de origem em
    # shopman/shop/webhooks/efi.py.
    "ip_allowlist": tuple(
        entry.strip() for entry in os.environ.get("EFI_WEBHOOK_IP_ALLOWLIST", "").split(",") if entry.strip()
    ),
}

# ── Server-Sent Events (django-eventstream) ──────────────────────────
# Persistence backend for SSE events. The ORM backend stores reliable event ids.
# When REDIS_URL is set, EVENTSTREAM_REDIS is derived above so send_event from
# any process reaches every active SSE listener across Daphne/ASGI workers.
EVENTSTREAM_STORAGE_CLASS = "django_eventstream.storage.DjangoModelStorage"
EVENTSTREAM_CHANNELMANAGER_CLASS = "shopman.shop.eventstream.ShopmanChannelManager"
# Vida máxima de um stream SSE: no fim o servidor encerra e o EventSource reconecta
# sozinho (com Last-Event-ID). Limpa de quebra a conexão meio-aberta (cliente sumiu
# sem FIN), que de outra forma só cai quando o TCP desiste. 0 desliga.
SHOPMAN_SSE_MAX_LIFETIME_SECONDS = _env_int("SHOPMAN_SSE_MAX_LIFETIME_SECONDS", 1800)
# Teto de streams abertos ao mesmo tempo por sessão (por navegador). O excedente
# recebe 429 e a tela fica no poll de fallback. Higiene, não segurança: a chave é o
# cookie de sessão. 0 desliga.
SHOPMAN_SSE_MAX_STREAMS_PER_SESSION = _env_int("SHOPMAN_SSE_MAX_STREAMS_PER_SESSION", 12)
# Liveness (/health/live/): por quanto tempo o pool deste processo pode ficar sem
# entregar conexão, com o banco respondendo por fora, antes de a sonda pedir
# reinício (shopman/shop/pool_liveness.py).
SHOPMAN_LIVENESS_POOL_STUCK_SECONDS = _env_int("SHOPMAN_LIVENESS_POOL_STUCK_SECONDS", 30)
# Sonda do check `web_operator` (#4554), infraestrutura: o componente na rede privada do app; vazio em DEBUG.
SHOPMAN_WEB_OPERATOR_PROBE_ADDRESS = "" if DEBUG else "web-operator:8000"

ASGI_APPLICATION = "config.asgi.application"

# ── Storefront channel ────────────────────────────────────────────────
# Ref of the Channel that powers the web storefront. Override in instance settings
# if this instance uses a different ref (e.g. "site", "loja").
SHOPMAN_STOREFRONT_CHANNEL_REF = "web"

# O descritor de Instância deste deployment (config/instances/<ref>.json). Os comandos
# de release (`setup_groups`, `bootstrap_whatsapp_channel`) leem dele as personas RBAC e
# o canal que garantem no banco vivo: uma definição só, versionada, sem segunda cópia em
# código. O runtime NÃO lê este arquivo (o banco é a verdade de runtime). Outra
# instalação aponta a env para o seu próprio descritor.
SHOPMAN_INSTANCE_DESCRIPTOR = os.environ.get("SHOPMAN_INSTANCE_DESCRIPTOR") or os.path.join(
    BASE_DIR, "config", "instances", "nelson.json"
)

# Base URL pública da LOJA (superfície Nuxt) — FONTE ÚNICA dos links de cliente que o
# Django gera (notificações de pagamento/acompanhamento, magic links, "ver site").
# O Django é headless: não serve páginas de cliente, só aponta para a loja Nuxt.
# Na arquitetura desacoplada, em produção isto vira o apex (ex.: https://nelson.com);
# em staging path-routed, a base da loja (ex.: https://…/thing). Sem trailing slash.
SHOPMAN_STOREFRONT_BASE_URL = (
    (
        os.environ.get("SHOPMAN_STOREFRONT_BASE_URL")
        or os.environ.get("WHATSAPP_STOREFRONT_URL")
        or os.environ.get("SHOPMAN_DOMAIN")
        or ""
    )
    .strip()
    .rstrip("/")
)

# Hosts exatos cujas imagens podem chegar ao browser do operador e aos fetchers
# de plataformas de Marketing. Vazio é fail-closed; o host da storefront é
# incluído automaticamente. Sem wildcard, URL, porta ou IP privado.
SHOPMAN_MARKETING_MEDIA_HOSTS = tuple(
    host.strip()
    for host in os.environ.get("SHOPMAN_MARKETING_MEDIA_HOSTS", "").split(",")
    if host.strip()
)

# A prévia e a aprovação do Google leem o começo da foto (formato, peso, dimensão)
# num host da lista acima, sem seguir redirecionamento. Desligada só onde não há rede
# (testes e simulador); aí vale apenas a conferência pela URL.
SHOPMAN_MARKETING_MEDIA_PROBE_ENABLED = _env_bool(
    "SHOPMAN_MARKETING_MEDIA_PROBE_ENABLED", True
)

# Magic links (doorman AccessLink) land on the Nuxt store, so the session cookie
# is set on the store host — same single source as every other customer link.
DOORMAN["ACCESS_LINK_ENTRY_URL"] = SHOPMAN_STOREFRONT_BASE_URL
# A página de link inválido do doorman aponta para `doorman:code-request`, rota
# que o deployment não monta (config/urls.py): a entrada de login é a da loja.
DOORMAN["TEMPLATE_ACCESS_LINK_INVALID"] = "shop/access_link_invalid.html"

# Ref of the Channel used for POS/counter orders.
SHOPMAN_POS_CHANNEL_REF = os.environ.get("SHOPMAN_POS_CHANNEL_REF", "pdv")

# Base URL pública da superfície POS (operador) — a mesma ideia de
# SHOPMAN_STOREFRONT_BASE_URL, mas para o PDV, que migrou para o seu próprio
# app Nuxt (surfaces/pos-nuxt). Vazio ⇒ o POS não está conectado neste
# contexto (ex.: o gate Omotenashi storefront+operador não sobe o POS), e os
# links/checks de POS são pulados em vez de apontarem para uma rota morta.
SHOPMAN_POS_BASE_URL = (os.environ.get("SHOPMAN_POS_BASE_URL") or "").strip().rstrip("/")

# Base URL pública do Gestor de Pedidos (operador) — app Nuxt dedicado
# (surfaces/orders-nuxt). Vazio ⇒ o item "Pedidos" some do nav do Admin
# (sem link morto), e o operador acessa direto pelo subdomínio (gestor.).
SHOPMAN_ORDERS_BASE_URL = (os.environ.get("SHOPMAN_ORDERS_BASE_URL") or "").strip().rstrip("/")

# Base URL pública do KDS (operador) — app Nuxt dedicado (surfaces/kds-nuxt).
# Vazio ⇒ o item "KDS" some do nav do Admin (sem link morto).
SHOPMAN_KDS_BASE_URL = (os.environ.get("SHOPMAN_KDS_BASE_URL") or "").strip().rstrip("/")

# Base URL pública da Produção (operador) — app Nuxt dedicado
# (surfaces/production-nuxt). Vazio ⇒ o item "Produção ao vivo" some do nav
# do Admin (sem link morto), e o operador acessa direto pelo subdomínio (prod.).
SHOPMAN_PRODUCTION_BASE_URL = (os.environ.get("SHOPMAN_PRODUCTION_BASE_URL") or "").strip().rstrip("/")
SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_ROWS = int(
    os.environ.get("SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_ROWS", "50000")
)
SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_BYTES = int(
    os.environ.get("SHOPMAN_PRODUCTION_REPORT_EXPORT_MAX_BYTES", str(20 * 1024 * 1024))
)
SHOPMAN_PRODUCTION_REPORT_EXPORT_SPOOL_BYTES = int(
    os.environ.get("SHOPMAN_PRODUCTION_REPORT_EXPORT_SPOOL_BYTES", str(1024 * 1024))
)

# Base URL pública do Marketing (surfaces/marketing-nuxt) — app Nuxt dedicado,
# publicado em `sistema.<zona>/mkt` (ADR-052). Vazio ⇒ o tile
# "Marketing" some da Central, sem link morto.
SHOPMAN_MARKETING_BASE_URL = (os.environ.get("SHOPMAN_MARKETING_BASE_URL") or "").strip().rstrip("/")

# Base URL pública do B.I. (surfaces/bi-nuxt) — app Nuxt dedicado, publicado em
# `bi.` (staging: bi.boulangerie.com.br). Vazio ⇒ o tile "B.I." some da Central,
# sem link morto.
SHOPMAN_BI_BASE_URL = (os.environ.get("SHOPMAN_BI_BASE_URL") or "").strip().rstrip("/")

# Base URL pública do Compras (surfaces/purchase-nuxt) — app Nuxt dedicado,
# publicado em `compras.`. Vazio ⇒ o tile/link some, sem rota morta.
SHOPMAN_PURCHASE_BASE_URL = (os.environ.get("SHOPMAN_PURCHASE_BASE_URL") or "").strip().rstrip("/")

# Zona de operador (OPERATOR-AUTH-PLAN, Opção A) — login único + sessão Django
# escopada a um domínio-pai SEPARADO da loja pública. Os apps de operador
# (gestor./kds./pdv./prod.) moram nesse domínio e proxeiam para o alias de API
# abaixo; o `OperatorSessionDomainMiddleware` escopa o cookie de sessão/CSRF para
# `SHOPMAN_OPERATOR_COOKIE_DOMAIN` SÓ quando o host servido é o de operador — assim
# o login do cliente (host-only na loja) fica intocado.
#   · SHOPMAN_OPERATOR_COOKIE_DOMAIN: ex. ".boulangerie.com.br" (com ponto). Vazio ⇒
#     middleware é no-op (comportamento atual host-only para todos).
#   · SHOPMAN_OPERATOR_API_HOST: host da API que os apps de operador proxeiam, ex.
#     "api.boulangerie.com.br" (o proxy Nuxt reescreve o Host para esse alias).
SHOPMAN_OPERATOR_COOKIE_DOMAIN = (os.environ.get("SHOPMAN_OPERATOR_COOKIE_DOMAIN") or "").strip()
SHOPMAN_OPERATOR_API_HOST = (os.environ.get("SHOPMAN_OPERATOR_API_HOST") or "").strip()

# Sessão dos apps de operador (decisão de 17/09/2026): renova com o uso e expira
# após 7 dias SEM uso. Só vale para a sessão aberta nas portas de operador (senha do
# app, PIN, crachá), marcada no login. O uso regrava o prazo no máximo uma vez por
# intervalo, para o poll não virar UPDATE por requisição.
# Constantes de código, sem env: mudar a regra é decisão de produto, não de deploy.
SHOPMAN_OPERATOR_SESSION_IDLE_SECONDS = 7 * 24 * 60 * 60
SHOPMAN_OPERATOR_SESSION_RENEW_INTERVAL_SECONDS = 24 * 60 * 60

# Sessão do Admin. A decisão de 17/09 deixou o Admin de fora e ele ficou com o
# default do Django: 14 dias contados do LOGIN, sem renovação — um corte seco de
# duas em duas semanas mesmo para quem entra todo dia, e com 2FA cada corte custa
# o TOTP. Era essa a queixa que continuava voltando. O NÚMERO não muda: continua
# 14 dias, agora contados do último USO. Isso não afrouxa o prazo do navegador
# esquecido, só para de punir quem usa.
SHOPMAN_ADMIN_SESSION_IDLE_SECONDS = 14 * 24 * 60 * 60
SHOPMAN_ADMIN_SESSION_RENEW_INTERVAL_SECONDS = 24 * 60 * 60

# Para onde `LoginRequiredMixin` manda quem chega sem sessão. SEM isto o Django
# usa `/accounts/login/`, que NÃO existe neste projeto: a única view protegida
# assim é a DANFE (`shopman/shop/views/fiscal_danfe.py`), aberta em aba nova pelo
# PDV. Com a sessão vencida, o operador tomava 404 em vez da tela de login — o
# que se lê como "o login quebrou", e não como "a sessão venceu".
LOGIN_URL = "/admin/login/"

#: Host canônico do Admin. Nele, a raiz redireciona para `/admin/` — o host já
#: diz o que é, e obrigar a repetir a palavra no caminho é redundância.
#: Fora dele, toda rota `admin/…` é 404 (laudo S4, `config/urls.py`); só o
#: `GET /admin/login/` responde, e só com o cookie de CSRF, porque o BFF dos apps
#: de operador inicializa o CSRF batendo nele na API.
#:
#: Normalizado porque é usado de duas formas incompatíveis com lixo: comparado
#: com `request.get_host()` (que nunca traz esquema) e concatenado em
#: `https://{host}{caminho}` no QR do comprovante de caixa — onde um valor com
#: esquema viraria `https://https://…`, um QR que não abre nada.
SHOPMAN_ADMIN_HOST = (
    (os.environ.get("SHOPMAN_ADMIN_HOST", "")).strip().removeprefix("https://").removeprefix("http://").rstrip("/")
)

# URLs das superfícies para a Central (surfaces/hub-nuxt). REUSA as base URLs
# públicas que o nav do Admin já usa — UMA fonte por superfície (DRY): quem já configurou
# os links de operador do Admin (SHOPMAN_POS_BASE_URL etc.) ganha a Central de graça, sem
# env vars novas. Vazio ⇒ o tile some do launcher (nunca link morto); só em DEBUG o
# launcher cai nos defaults de dev (127.0.0.1:PORT) de `projections/hub.py`. O tile Loja
# abre a loja do cliente (storefront, mesma base dos links de cliente).
SHOPMAN_SURFACE_URLS = {
    key: url
    for key, url in {
        "pos": SHOPMAN_POS_BASE_URL,
        "kds": SHOPMAN_KDS_BASE_URL,
        "gestor": SHOPMAN_ORDERS_BASE_URL,
        "production": SHOPMAN_PRODUCTION_BASE_URL,
        "marketing": SHOPMAN_MARKETING_BASE_URL,
        "bi": SHOPMAN_BI_BASE_URL,
        "purchase": SHOPMAN_PURCHASE_BASE_URL,
        "loja": SHOPMAN_STOREFRONT_BASE_URL,
    }.items()
    if url
}

# Menuboard é superfície INTERNA (TV na loja), não pública: exige sessão de staff
# ou token de quiosque na URL (`manage.py menuboard_token <ref>`). O motivo está em
# shopman/shop/menuboard_access.py — o preço do menuboard vem do PDV, e preço
# alcançável publicamente é preço a honrar. Default FECHADO: o estado seguro é o
# default, e reabrir é decisão explícita. O feed XML da Meta segue público (a Meta
# precisa buscá-lo); o Google não tem feed, é escrito pela Merchant API.
SHOPMAN_MENUBOARD_PUBLIC = os.environ.get("SHOPMAN_MENUBOARD_PUBLIC", "false").strip().lower() == "true"

# 2FA obrigatório no Admin (django-otp/TOTP) — gated por env. Default OFF para não
# trancar fora antes da inscrição. `setup_admin_totp` apenas prepara a conta;
# ligar só após prova no navegador do autenticador e da recuperação de TODOS os
# staff ativos e `check_admin_2fa_ready` verde. Nenhuma ativação automática.
SHOPMAN_ADMIN_REQUIRE_2FA = (os.environ.get("SHOPMAN_ADMIN_REQUIRE_2FA", "") or "").strip().lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# ── Portas do Admin que a biblioteca deixa abertas por default ──────────────
# Quatro linhas, um bloco só de propósito: este arquivo passa de 1.500 linhas e é
# disputado por praticamente toda frente. Bloco contíguo torna o conflito trivial.

# A tela de TOTPDevice mostrava o SEGREDO e o link do QR de enrollment — default
# `False` da django-otp, que o projeto nunca definiu. Quem lê a chave de outro
# usuário gera os códigos dele, o que ANULA o step-up de 2FA como controle: o
# segundo fator vira o primeiro, para quem já está dentro. Hoje só superusuário
# alcança a tela, mas o hub de configurações já oferece o card — a intenção é abrir.
OTP_ADMIN_HIDE_SENSITIVE_DATA = True

# O mixin de import/export do catálogo devolve `True` quando o código de permissão
# não é definido (`import_export/admin.py:127`) — e o projeto não definia. Um
# usuário do grupo Caixa POSTava um CSV em /admin/offerman/product/import/ e
# reescrevia preço, publicação e vendabilidade de TODO o catálogo por SKU.
#
# O recorte reusa a permissão que já existe e já está certa: Gerente e Admin de
# Catálogo têm `change_product` (via `_escrever("offerman", "product", ...)`);
# Caixa e Cozinha não. Zero mudança em `setup_groups` — importar é editar em
# massa, e exportar é ler. Permissão dedicada só se o dono quiser separar as duas.
IMPORT_EXPORT_IMPORT_PERMISSION_CODE = "change"
IMPORT_EXPORT_EXPORT_PERMISSION_CODE = "view"

# Employee discount — configurable percentage
# Ponte do cofre de dados curados com o Google Drive (export/import_backup_*_drive).
# Vazio = ponte desligada; os comandos falham fechado com a instrução de setup.
SHOPMAN_GOOGLE_SERVICE_ACCOUNT_FILE = os.environ.get("SHOPMAN_GOOGLE_SERVICE_ACCOUNT_FILE", "")
SHOPMAN_BACKUP_DRIVE_FOLDER = os.environ.get("SHOPMAN_BACKUP_DRIVE_FOLDER", "")

# Ref do canal da loja online. Env-driven para o rename web→storefront acontecer
# por deploy (flip da env + rename no banco), sem varrer a suíte inteira num dia
# de esteira cheia; o default vira "storefront" no follow-up de faxina.
SHOPMAN_STOREFRONT_CHANNEL_REF = os.environ.get("SHOPMAN_STOREFRONT_CHANNEL_REF", "web")

# Atalho de domínio para a planilha viva do cofre (BackupSheetDomainMiddleware):
# o host redireciona (302) para a planilha; sem URL configurada, responde 404.
SHOPMAN_BACKUP_SHEET_HOST = os.environ.get("SHOPMAN_BACKUP_SHEET_HOST", "")
SHOPMAN_BACKUP_SHEET_URL = os.environ.get("SHOPMAN_BACKUP_SHEET_URL", "")


# ── Rules security — allowed module prefixes for RuleConfig.rule_path ──
# Any rule_path not starting with one of these prefixes is rejected at clean()
# and at load time (defense-in-depth). Extend with care — adding a prefix
# effectively grants staff the ability to instantiate arbitrary classes from
# that module, which is a security surface.
SHOPMAN_RULES_ALLOWED_MODULE_PREFIXES = [
    "shopman.shop.rules.",
    "shopman.shop.modifiers.",
]

# ── Logging ────────────────────────────────────────────────────────────

SHOPMAN_JSON_LOGS = os.environ.get(
    "SHOPMAN_JSON_LOGS",
    "true" if not DEBUG else "false",
).lower() in ("true", "1", "yes")
_SHOPMAN_LOG_FORMATTER = "json" if SHOPMAN_JSON_LOGS else "verbose"

# Access log da aplicação (logger `shopman.access`): método, ROTA resolvida,
# status e duração, sem IP, usuário, query string ou caminho cru. Substitui o do
# daphne, que segue em /dev/null por gravar `?token=` do webhook da Efí. Ver
# AccessLogMiddleware e docs/runbooks/web-operator-resiliencia.md.
SHOPMAN_ACCESS_LOG = _env_bool("SHOPMAN_ACCESS_LOG", False)

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            # A mesma barreira do JSON vale para o log legível: o formatter de
            # produção redigia PII e o de desenvolvimento não, então bastava
            # rodar sem `SHOPMAN_JSON_LOGS` para o dado sair em claro.
            "()": "shopman.shop.logging.PrivacySafeFormatter",
            "format": "{levelname} {asctime} {name} {message}",
            "style": "{",
        },
        "json": {
            "()": "shopman.shop.logging.JsonLogFormatter",
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": _SHOPMAN_LOG_FORMATTER,
        },
    },
    "root": {
        "handlers": ["console"],
        "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
    },
    "loggers": {
        "django": {
            "handlers": ["console"],
            "level": os.environ.get("DJANGO_LOG_LEVEL", "INFO"),
            "propagate": False,
        },
        "shopman": {
            "handlers": ["console"],
            "level": "DEBUG" if DEBUG else "INFO",
            "propagate": False,
        },
        # O fato operacional (webhook.rejected, operator_alert.*) chega ao console uma
        # vez só, qualquer que seja o estado de propagação do pai: quem religa a raiz
        # (outra suíte no mesmo processo) não o duplica no caplog nem no Sentry.
        "shopman.operational": {
            "handlers": ["console"],
            "propagate": False,
        },
    },
}

# ── Storefront: acompanhamento do pedido ─────────────────────────────
# Cadência do polling do tracking (segundos). Default 30 (referência iFood).
# Configurável por deployment enquanto o push por SSE não é o principal; o campo
# no Admin (Shop) é follow-up coordenado com a migração do backstage.
STOREFRONT_TRACKING_POLL_SECONDS = int(os.environ.get("STOREFRONT_TRACKING_POLL_SECONDS", "30") or "30")

# ── Error tracking (Sentry) ───────────────────────────────────────────
#
# Opt-in e à prova de ausência: só ativa quando SENTRY_DSN está setado E o
# sentry-sdk está instalado. Sem isso, um 500 no checkout só aparecia se alguém
# estivesse lendo o log do DO. Por privacidade (LGPD), nada de dado do cliente vai
# para o serviço externo: `data_collection` explícito abaixo + a fronteira local
# `scrub_sentry_event` no `before_send`, que não depende da política do SDK.
SENTRY_DSN = os.environ.get("SENTRY_DSN", "").strip()
if SENTRY_DSN:
    try:
        import sentry_sdk
        from sentry_sdk.integrations.django import DjangoIntegration

        _sentry_traces = float(os.environ.get("SENTRY_TRACES_SAMPLE_RATE", "0") or "0")

        def _strip_query_string(event, hint):
            """Aplica a barreira única de privacidade antes do evento sair daqui.

            A política de dados do SDK NÃO remove query string. E o webhook da
            Efí autentica por `?token=` — não por escolha nossa: a Efí não
            envia cabeçalho customizado, o mecanismo dela é hash no fim da URL
            registrada. Sem este corte, qualquer erro naquele endpoint manda o
            segredo de autenticação em texto puro para um serviço externo, e
            fica lá guardado.

            Vale para TODA URL, não só a da Efí: query string é onde token de
            acesso, chave de assinatura e telefone de cliente costumam viajar.
            """
            from shopman.shop.telemetry_redaction import scrub_sentry_event
            from shopman.shop.telemetry_throttle import drop_repeated_provider_error

            event = drop_repeated_provider_error(event)
            if event is None:
                return None
            return scrub_sentry_event(event)

        sentry_sdk.init(
            dsn=SENTRY_DSN,
            environment=SHOPMAN_ENVIRONMENT,
            integrations=[DjangoIntegration()],
            traces_sample_rate=_sentry_traces,
            # Explícito, igual ao que o sentry-sdk 2.x derivava de `send_default_pii=False`
            # (medido em 29/11). O 3.x REMOVEU `send_default_pii`: com ele aqui, o
            # init caía em TypeError e o error tracking desligava em silêncio (#3724).
            # Sem usuário, sem dado informado pelo usuário, cookies/cabeçalhos/query
            # em denylist, sem consulta de banco, fila nem IA.
            data_collection={
                "provided_by_user": False,
                "user_info": False,
                "cookies": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]},
                "http_headers": {"request": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]}},
                "http_bodies": ["incoming_request", "outgoing_request", "outgoing_response"],
                "url_query_params": {"mode": "denylist", "terms": ["forwarded", "-ip", "remote-", "via", "-user"]},
                "graphql": {"document": False, "variables": False},
                "gen_ai": {"inputs": False, "outputs": False},
                "database_query_data": False,
                "queues": False,
                "stack_frame_variables": True,
                "frame_context_lines": 5,
            },
            # O default do sentry-sdk é "medium": ele anexa o CORPO da request
            # até 10 KB. Num 500 de `/auth/request-code/` isso é o telefone do
            # cliente; num 500 de `/auth/verify/` é o telefone E o código OTP —
            # os dois saem daqui em texto puro para um serviço externo e ficam
            # guardados lá. A política de dados do SDK NÃO cobre isto: ela governa
            # usuário/IP/cookie, não o corpo.
            #
            # "never" é a única opção compatível com a LGPD para esta base: o
            # que precisamos do erro é o traceback e a rota, e esses continuam
            # vindo. Ver docs/plans/ALPHA-READINESS-CODE-AUDIT-2026-08.md (P2).
            max_request_body_size="never",
            before_send=_strip_query_string,
        )
    except Exception:  # pragma: no cover - inerte sem a dependência
        import logging as _logging

        _logging.getLogger("shopman.settings").warning(
            "SENTRY_DSN setado mas sentry-sdk não pôde inicializar — error tracking OFF.",
            exc_info=True,
        )

# ── Security ──────────────────────────────────────────────────────────

# Headers always active (safe in dev too)
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
SECURE_SSL_REDIRECT = os.environ.get(
    "DJANGO_SECURE_SSL_REDIRECT",
    "true" if not DEBUG else "false",
).lower() in ("true", "1", "yes")
SECURE_REDIRECT_EXEMPT = [
    r"^health/live/$",
    r"^health/ready/$",
    r"^health/database/$",
    r"^api/v1/health/live/$",
    r"^api/v1/health/ready/$",
    r"^health/$",
    r"^ready/$",
]

# Content Security Policy (django-csp v4 format)
# CDN audit:
#   HTMX        → unpkg.com
#   Alpine.js   → cdn.jsdelivr.net
#   Fonts/Icons → fonts.googleapis.com, fonts.gstatic.com
#   Maps        → maps.googleapis.com
#   Stripe      → js.stripe.com, api.stripe.com
CONTENT_SECURITY_POLICY = {
    "DIRECTIVES": {
        "default-src": ["'self'"],
        "script-src": [
            "'self'",
            "'unsafe-eval'",  # Alpine.js requires eval
            "https://unpkg.com",
            "https://cdn.jsdelivr.net",
            "https://maps.googleapis.com",
            "https://js.stripe.com",
        ],
        "style-src": [
            "'self'",
            "'unsafe-inline'",  # Tailwind + design tokens inline
            "https://fonts.googleapis.com",
        ],
        "img-src": ["'self'", "data:", "https:", "blob:"],
        "font-src": ["'self'", "https://fonts.gstatic.com"],
        "connect-src": [
            "'self'",
            "https://maps.googleapis.com",
            "https://api.stripe.com",
        ],
        "frame-src": ["https://js.stripe.com"],
    },
}

if DEBUG:
    # Relax CSP in development: allow inline scripts (HTMX config snippets, debug toolbar)
    # and local WebSocket for hot reload / ngrok tunnels.
    _csp_directives = CONTENT_SECURITY_POLICY["DIRECTIVES"]
    _csp_directives["script-src"] = list(_csp_directives["script-src"]) + ["'unsafe-inline'"]
    _csp_directives["connect-src"] = list(_csp_directives["connect-src"]) + ["ws://localhost:*"]

# PERMISSIONS_POLICY requires the separate django-permissions-policy package.
# Not configured here to avoid a broken/ignored setting.
# Install django-permissions-policy and add PermissionsPolicyMiddleware to enable it.

if not DEBUG:
    assert SECRET_KEY != "dev-secret-key-not-for-production", (
        "SECRET_KEY must be set in production (DJANGO_SECRET_KEY env var)"
    )
    assert ALLOWED_HOSTS != ["*"], "ALLOWED_HOSTS must be explicit in production (DJANGO_ALLOWED_HOSTS env var)"

    SECURE_BROWSER_XSS_FILTER = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
