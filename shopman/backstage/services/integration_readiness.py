"""Provider readiness facts for operational backstage surfaces."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from django.conf import settings
from django.utils import timezone

from shopman.shop.adapters import payment_method_disabled
from shopman.shop.environment import is_production

logger = logging.getLogger(__name__)

ReadinessMode = Literal["runtime", "staging"]

#: Vocabulário do TERCEIRO — como Focus/NF-e rotulam o próprio ambiente. Não
#: serve para responder "em que ambiente EU estou": essa pergunta é do
#: `shopman.shop.environment.is_production`.
_PRODUCTION_NAMES = {"producao", "produção", "production", "prod", "live"}

#: Adapters de pagamento que a prontidão sabe conferir.
_STRIPE_ADAPTER = "shopman.shop.adapters.payment_stripe"
_MOCK_ADAPTER = "shopman.shop.adapters.payment_mock"


@dataclass(frozen=True)
class ProviderReadiness:
    provider: str
    label: str
    kind: str
    environment: str
    status: str
    message: str
    missing: tuple[str, ...] = ()
    #: Último dia de validade do certificado digital do provedor, na hora local.
    #: Só existe para quem tem certificado (Efí, Compras) e quando ele abre.
    certificate_expires_on: date | None = None

    @property
    def ready(self) -> bool:
        return self.status == "ready"

    @property
    def disabled(self) -> bool:
        """Desligado de propósito no deploy: não está pronto, e não há o que cobrar de ninguém."""
        return self.status == "disabled"

    def as_projection(self) -> dict:
        data = {
            "provider": self.provider,
            "label": self.label,
            "kind": self.kind,
            "environment": self.environment,
            "status": self.status,
            "message": self.message,
        }
        if self.missing:
            data["missing"] = list(self.missing)
        if self.certificate_expires_on:
            data["certificate_expires_on"] = self.certificate_expires_on.isoformat()
        return data


@dataclass(frozen=True)
class KnownCertificate:
    """Um certificado digital que a casa guarda, e o que fazer quando ele vence.

    Não carrega o certificado nem a senha — só a data, e as frases que o gestor
    precisa para agir sem ter que descobrir sozinho de onde o arquivo veio.
    """

    provider: str
    label: str
    expires_at: datetime
    #: O que deixa de funcionar quando vence — dito no presente ("o Pix para…").
    consequence: str
    #: Onde renovar e o que trocar no deploy.
    remedy: str

    @property
    def expires_on(self) -> date:
        return timezone.localtime(self.expires_at).date()


def known_certificates() -> tuple[KnownCertificate, ...]:
    """Os certificados configurados neste deployment que abrem e têm data.

    A NFC-e fica de fora de propósito: o e-CNPJ dela mora no painel da Focus, e
    a API de emissão que a casa usa não informa a validade do certificado.
    """
    from shopman.backstage.services.certificate_readiness import certificate_expires_at

    found: list[KnownCertificate] = []
    efi_path = str(dict(getattr(settings, "SHOPMAN_EFI", {}) or {}).get("certificate_path") or "").strip()
    if efi_path and Path(efi_path).exists():
        expires_at = certificate_expires_at(path=efi_path)
        if expires_at:
            found.append(KnownCertificate(
                provider="efi_pix",
                label="O certificado da Efí (Pix)",
                expires_at=expires_at,
                consequence="Sem ele, o Pix não gera cobrança nem confirma pagamento.",
                remedy=(
                    "Gere um certificado novo no painel da Efí (API > Meus Certificados) "
                    "e troque EFI_CERTIFICATE_PEM_BASE64 no deploy."
                ),
            ))
    purchase = dict(getattr(settings, "SHOPMAN_PURCHASE_NFE", {}) or {})
    purchase_path = str(purchase.get("certificate_path") or "").strip()
    purchase_pfx = str(purchase.get("certificate_pfx_base64") or "").strip()
    if purchase_pfx or (purchase_path and Path(purchase_path).exists()):
        expires_at = certificate_expires_at(
            path=purchase_path,
            pfx_base64=purchase_pfx,
            password=str(purchase.get("certificate_password") or ""),
            pfx=True,
        )
        if expires_at:
            found.append(KnownCertificate(
                provider="purchase_nfe",
                label="O e-CNPJ A1 de Compras",
                expires_at=expires_at,
                consequence="Sem ele, as notas de compra deixam de chegar da SEFAZ.",
                remedy=(
                    "Renove o e-CNPJ A1 com a certificadora e troque "
                    "PURCHASE_NFE_CERTIFICATE_PFX_BASE64 e PURCHASE_NFE_CERTIFICATE_PASSWORD "
                    "no deploy. Se o mesmo e-CNPJ emite a NFC-e, envie o novo também no painel da Focus."
                ),
            ))
    return tuple(found)


def _with_certificate_expiry(readiness: ProviderReadiness) -> ProviderReadiness:
    """Acrescenta à prontidão a data em que o certificado dela vence."""
    for certificate in known_certificates():
        if certificate.provider == readiness.provider:
            expires_on = certificate.expires_on
            head = readiness.message.rstrip(".")
            return replace(
                readiness,
                certificate_expires_on=expires_on,
                message=f"{head}. Certificado válido até {expires_on:%d/%m/%Y}.",
            )
    return readiness


def build_provider_readiness(*, mode: ReadinessMode = "runtime") -> tuple[ProviderReadiness, ...]:
    """Return non-secret provider readiness facts for POS/payment/fiscal surfaces."""
    return (
        focus_nfe_readiness(mode=mode),
        efi_pix_readiness(mode=mode),
        stripe_card_readiness(mode=mode),
        # O link de pagamento do balcão tem linha própria: ele resolve o
        # provedor pelo adapter configurado, e a tecla L do PDV pergunta AQUI.
        payment_link_readiness(mode=mode),
        # ⚠️ O canal por onde o CLIENTE ENTRA faltava aqui, e a ausência era
        # cara: a tela de prontidão dizia tudo verde enquanto nenhum código de
        # login saía. Pagamento e fiscal sem login é uma loja que ninguém usa.
        otp_delivery_readiness(mode=mode),
    )


def build_monitored_readiness(*, mode: ReadinessMode = "runtime") -> tuple[ProviderReadiness, ...]:
    """A prontidão que a casa VIGIA: a do balcão, mais Compras quando está em uso.

    Compras não entra em ``build_provider_readiness`` porque não é pagamento nem
    emissão do balcão — o PDV e a guarda de deploy de produção não têm nada a
    decidir sobre ela. Mas o e-CNPJ A1 dela vence como qualquer outro, e o
    ``check_integration_drift`` e a tela de diagnóstico precisam olhar para ele.
    Só entra onde Compras está ligada: num deployment sem o leitor de NF-e, a
    falta de configuração de Compras é o desenho, não pendência.
    """
    readiness = build_provider_readiness(mode=mode)
    if purchase_nfe_in_use():
        readiness = (*readiness, purchase_nfe_readiness(mode=mode))
    return readiness


def purchase_nfe_in_use() -> bool:
    """Compras está ligada: o leitor de NF-e ou o certificado estão configurados."""
    config = dict(getattr(settings, "SHOPMAN_PURCHASE_NFE", {}) or {})
    reader_path = getattr(settings, "SHOPMAN_PURCHASE_INVOICE_READER", "")
    return bool(
        str(reader_path or "").strip()
        or str(config.get("certificate_path") or "").strip()
        or str(config.get("certificate_pfx_base64") or "").strip()
    )


def otp_delivery_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    """O cliente consegue RECEBER o código de login?

    Olha a cadeia inteira (``DOORMAN["DELIVERY_CHAIN"]``), não um provedor —
    porque a pergunta que importa não é "o Comtele está configurado?", é "alguém
    entrega?". Um SMS quebrado com e-mail funcionando é aviso; os dois quebrados
    é loja sem porta de entrada.

    ⚠️ Isto não existia. A tela cobria Focus, Efí, Stripe e NF-e de compras, e
    ficava verde com a cadeia de OTP vazia — que foi exatamente o estado do
    alpha: ninguém recebia código. Códigos legíveis só existem em senders de
    desenvolvimento, nunca no contrato HTTP.
    """
    doorman = dict(getattr(settings, "DOORMAN", {}) or {})
    chain = [str(c).strip() for c in (doorman.get("DELIVERY_CHAIN") or []) if str(c).strip()]

    missing: list[str] = []
    unsafe: list[str] = []
    entregam: list[str] = []

    if not chain:
        unsafe.append("DELIVERY_CHAIN_vazia")
    for canal in chain:
        if canal == "sms":
            cfg = dict(getattr(settings, "SHOPMAN_SMS", {}) or {})
            if str(cfg.get("api_key") or "").strip() and str(cfg.get("route") or "").strip():
                entregam.append("sms")
            else:
                missing.append("COMTELE_API_KEY/COMTELE_ROUTE")
        elif canal == "email":
            try:
                from shopman.shop.adapters import notification_email

                if notification_email.is_available():
                    entregam.append("email")
                else:
                    missing.append("EMAIL_HOST/EMAIL_BACKEND")
            except Exception:
                logger.warning("otp_delivery_readiness: email adapter unavailable", exc_info=True)
                missing.append("EMAIL_HOST/EMAIL_BACKEND")
        elif canal == "console":
            # Console entrega para o LOG, não para o cliente. Conta como canal em
            # DEBUG e como nada em qualquer outro lugar.
            if getattr(settings, "DEBUG", False):
                entregam.append("console")
            else:
                unsafe.append("DELIVERY_CHAIN_console_fora_de_DEBUG")

    # Nenhum canal entrega ⇒ erro, não aviso. É o cliente sem conseguir entrar.
    if chain and not entregam:
        unsafe.append("nenhum_canal_entrega_OTP")

    # ⚠️ UM canal que entrega já é pronto. O que faltar vira nota, não aviso.
    #
    # A primeira versão somava tudo em `missing` e devolvia "warning", e isso
    # transformava uma DECISÃO DA CASA em ruído permanente: o SMS é o canal de
    # OTP por si (o WhatsApp não pode fazer OTP — o ManyChat não tem template de
    # Authentication), então um e-mail não configurado não é pendência, é o
    # desenho. Um painel que fica amarelo por escolha deliberada ensina o gestor
    # a ignorar o amarelo — e aí ele ignora o amarelo que importa.
    #
    # Erro continua sendo erro: nenhum canal entregando é a loja sem porta.
    # ⚠️ E isto vê PRESENÇA, não entrega: o Comtele já devolveu 401 com chave e
    # rota presentes (provado não-nosso). A prova de entrega é o canário.
    status = "error" if unsafe else "ready"
    ambiente = ", ".join(entregam) if entregam else "sem canal"
    if status == "ready":
        mensagem = f"{ambiente}: o cliente recebe o código para entrar."
        if missing:
            # Dito, não alarmado: o gestor precisa SABER que só há uma perna.
            mensagem += f" Sem segunda via ({', '.join(missing)})."
    else:
        mensagem = _readiness_message(
            status=status,
            environment=ambiente,
            ready="O cliente consegue receber o código para entrar.",
            missing=tuple(unsafe),
        )
    return ProviderReadiness(
        provider="otp_delivery",
        label="Entrega do código de login",
        kind="auth_otp",
        environment=ambiente,
        status=status,
        message=mensagem,
        # `missing` segue completo: é o dado; quem decide o tom é o `status`.
        missing=tuple(missing + unsafe),
    )


def focus_nfe_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    config = dict(getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {})
    adapter_path = getattr(settings, "SHOPMAN_FISCAL_ADAPTER", None)
    environment = _normalized_environment(config.get("environment") or "homologacao")
    base_url = str(config.get("base_url") or "").strip().lower()
    missing: list[str] = []
    unsafe: list[str] = []

    if not _path_contains(adapter_path, "shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend"):
        missing.append("SHOPMAN_FISCAL_ADAPTER")
    if not str(config.get("token") or "").strip():
        missing.append("FOCUS_NFE_TOKEN")
    if not _focus_cnpj_emitente(config):
        missing.append("FOCUS_NFE_CNPJ_EMITENTE_or_Shop.document")

    if _requires_staging_safety(mode):
        if _is_production_name(environment):
            unsafe.append("FOCUS_NFE_ENVIRONMENT_homologacao")
        if base_url and "homologacao.focusnfe.com.br" not in base_url:
            unsafe.append("FOCUS_NFE_BASE_URL_homologacao")
    elif _requires_production_safety(mode) and not _is_production_name(environment):
        unsafe.append("FOCUS_NFE_ENVIRONMENT_producao")

    # Gate de catálogo: vendável sem NCM = primeira venda fiscal dele falha.
    # Só cobra quando a configuração base existe (senão o ruído esconde o resto).
    if not missing:
        ncm_gap = _sellable_products_without_ncm()
        if ncm_gap:
            missing.append(f"NCM_faltando_em_{ncm_gap}_produtos")

    issues = tuple(missing + unsafe)
    status = _status(missing=missing, unsafe=unsafe)
    return ProviderReadiness(
        provider="focus_nfe",
        label="Focus NFe / NFC-e",
        kind="fiscal_nfce",
        environment=environment,
        status=status,
        message=_readiness_message(
            status=status,
            environment=environment,
            ready="NFC-e configurada para emissão.",
            missing=issues,
        ),
        missing=issues,
    )


def _sellable_products_without_ncm() -> int:
    """Quantos produtos vendáveis/publicados não têm NCM em metadata.fiscal."""
    try:
        from shopman.offerman.models import Product

        count = 0
        for product in Product.objects.active().filter(
            is_sellable=True, is_published=True
        ).only("metadata"):
            fiscal = (product.metadata or {}).get("fiscal") or {}
            if not str(fiscal.get("ncm") or "").strip():
                count += 1
        return count
    except Exception:
        # Zero aqui diria "nenhum produto sem NCM" e o selo da nota fiscal ficaria verde.
        logger.warning("integration_readiness.ncm_scan_failed", exc_info=True)
        return 0


def efi_pix_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    payment_adapters = getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}) or {}
    config = dict(getattr(settings, "SHOPMAN_EFI", {}) or {})
    webhook = dict(getattr(settings, "SHOPMAN_EFI_WEBHOOK", {}) or {})
    sandbox = bool(config.get("sandbox", True))
    environment = "homologacao" if sandbox else "producao"
    missing: list[str] = []
    unsafe: list[str] = []

    from shopman.shop.adapters import get_adapter

    configured_for_efi = _payment_adapter_contains(
        payment_adapters, "pix", "shopman.shop.adapters.payment_efi",
    )
    effective_adapter = get_adapter("payment", method="pix")
    effective_path = str(getattr(effective_adapter, "__name__", "") or "")
    if effective_path != "shopman.shop.adapters.payment_efi":
        # Settings alone are not the runtime truth: Shop.integrations has higher
        # precedence.  Make an Admin override a deployment gate, not a green
        # readiness card followed by mock charges.
        if configured_for_efi:
            unsafe.append("SHOP_INTEGRATIONS_payment_pix_efi")
        else:
            missing.append("SHOPMAN_PIX_ADAPTER")
    for name, env_name in (
        ("client_id", "EFI_CLIENT_ID"),
        ("client_secret", "EFI_CLIENT_SECRET"),
        ("certificate_path", "EFI_CERTIFICATE_PATH"),
        ("pix_key", "EFI_PIX_KEY"),
    ):
        if not str(config.get(name) or "").strip():
            missing.append(env_name)
    certificate_path = str(config.get("certificate_path") or "").strip()
    if certificate_path and not Path(certificate_path).exists():
        missing.append("EFI_CERTIFICATE_PATH_exists")
    elif certificate_path:
        from shopman.backstage.services.certificate_readiness import certificate_issue
        issue = certificate_issue(path=certificate_path)
        if issue:
            unsafe.append(f"EFI_CERTIFICATE_{issue}")
    if not str(webhook.get("webhook_token") or "").strip():
        missing.append("EFI_WEBHOOK_TOKEN")

    if _requires_staging_safety(mode) and not sandbox:
        unsafe.append("EFI_SANDBOX_true")
    elif _requires_production_safety(mode) and sandbox:
        unsafe.append("EFI_SANDBOX_false")

    issues = tuple(missing + unsafe)
    status = _status(missing=missing, unsafe=unsafe)
    return _with_certificate_expiry(ProviderReadiness(
        provider="efi_pix",
        label="Efí PIX",
        kind="payment_pix",
        environment=environment,
        status=status,
        message=_readiness_message(
            status=status,
            environment=environment,
            ready="PIX Efí configurado para cobranças e webhooks.",
            missing=issues,
        ),
        missing=issues,
    ))


def stripe_card_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    if payment_method_disabled("card"):
        return _disabled_readiness(
            provider="stripe_card",
            label="Stripe cartões",
            kind="payment_card",
            message="Cartão online desligado neste deploy. A loja cobra pelas outras formas.",
        )
    payment_adapters = getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}) or {}
    missing: list[str] = []
    if not _payment_adapter_contains(payment_adapters, "card", _STRIPE_ADAPTER):
        missing.append("SHOPMAN_CARD_ADAPTER")
    stripe_missing, unsafe, environment = _stripe_checkout_issues(mode=mode)
    missing.extend(stripe_missing)

    issues = tuple(missing + unsafe)
    status = _status(missing=missing, unsafe=unsafe)
    return ProviderReadiness(
        provider="stripe_card",
        label="Stripe cartões",
        kind="payment_card",
        environment=environment,
        status=status,
        message=_readiness_message(
            status=status,
            environment=environment,
            ready="Stripe Checkout configurado para cartões e webhooks.",
            missing=issues,
        ),
        missing=issues,
    )


def payment_link_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    """O balcão pode gerar um LINK DE PAGAMENTO agora?

    A resposta é do ADAPTER configurado (``SHOPMAN_PAYMENT_ADAPTERS["link"]``),
    não do Stripe cravado. Enquanto a tecla L do PDV perguntava a
    ``stripe_card_readiness``, trocar ``SHOPMAN_LINK_ADAPTER`` para outro
    provedor não trocava nada: o balcão continuava consultando o Stripe do
    cartão para decidir se o link podia aparecer — e o link sumia exatamente
    quando o Stripe não estivesse configurado, mesmo com o provedor do link
    inteiro de pé.

    Três respostas possíveis, todas pelo adapter:

    - **Stripe**: as mesmas chaves e a mesma segurança do cartão
      (``_stripe_checkout_issues``) — é o mesmo Checkout, só a forma muda.
    - **Simulador**: em DEBUG ele É a prontidão; fora de DEBUG vale a política
      de ``SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS`` (aviso com opt-in, erro sem).
    - **Outro** (a Stone, quando vier): sem prontidão conhecida, e isso é
      aviso, não "pronto". Provedor novo traz a própria prontidão para cá;
      até lá o balcão não oferece o que não sabe se pode cumprir.
    """
    if payment_method_disabled("link"):
        return _disabled_readiness(
            provider="payment_link",
            label="Link de pagamento",
            kind="payment_link",
            message="Link de pagamento desligado neste deploy. O balcão cobra pelas outras formas.",
        )
    payment_adapters = getattr(settings, "SHOPMAN_PAYMENT_ADAPTERS", {}) or {}
    adapter = ""
    if isinstance(payment_adapters, dict):
        adapter = str(payment_adapters.get("link") or "").strip()
    missing: list[str] = []
    unsafe: list[str] = []

    if not adapter:
        environment = "sem adapter"
        ready = ""
        missing.append("SHOPMAN_LINK_ADAPTER")
    elif _path_contains(adapter, _STRIPE_ADAPTER):
        missing, unsafe, environment = _stripe_checkout_issues(mode=mode)
        ready = "Stripe Checkout configurado para o link de pagamento do balcão."
    elif _path_contains(adapter, _MOCK_ADAPTER):
        environment = "simulador"
        ready = "Link de pagamento no simulador (só em desenvolvimento)."
        if not getattr(settings, "DEBUG", False):
            if getattr(settings, "SHOPMAN_ALLOW_MOCK_PAYMENT_ADAPTERS", False):
                missing.append("SHOPMAN_LINK_ADAPTER_real")
            else:
                unsafe.append("SHOPMAN_LINK_ADAPTER_mock_fora_de_DEBUG")
    else:
        environment = "desconhecido"
        ready = ""
        missing.append("SHOPMAN_LINK_ADAPTER_sem_prontidao_conhecida")

    issues = tuple(missing + unsafe)
    status = _status(missing=missing, unsafe=unsafe)
    return ProviderReadiness(
        provider="payment_link",
        label="Link de pagamento",
        kind="payment_link",
        environment=environment,
        status=status,
        message=_readiness_message(
            status=status,
            environment=environment,
            ready=ready,
            missing=issues,
        ),
        missing=issues,
    )


def _disabled_readiness(*, provider: str, label: str, kind: str, message: str) -> ProviderReadiness:
    return ProviderReadiness(
        provider=provider, label=label, kind=kind, environment="desligado", status="disabled", message=message,
    )


def _stripe_checkout_issues(*, mode: ReadinessMode) -> tuple[list[str], list[str], str]:
    """Chaves e segurança do Stripe Checkout — a parte que não depende da FORMA.

    Cartão da loja e link do balcão passam pelo mesmo Checkout; o que muda entre
    eles é o adapter que cada um aponta, e isso quem confere é o chamador.
    Devolve ``(missing, unsafe, environment)``.
    """
    config = dict(getattr(settings, "SHOPMAN_STRIPE", {}) or {})
    secret_key = str(config.get("secret_key") or "").strip()
    publishable_key = str(config.get("publishable_key") or "").strip()
    domain = str(config.get("domain") or "").strip()
    missing: list[str] = []
    unsafe: list[str] = []

    if not secret_key:
        missing.append("STRIPE_SECRET_KEY")
    if not str(config.get("webhook_secret") or "").strip():
        missing.append("STRIPE_WEBHOOK_SECRET")
    if domain and not domain.startswith(("http://", "https://")):
        missing.append("SHOPMAN_DOMAIN_http")

    if _requires_staging_safety(mode):
        if secret_key and not secret_key.startswith("sk_test_"):
            unsafe.append("STRIPE_SECRET_KEY_test")
        if publishable_key and not publishable_key.startswith("pk_test_"):
            unsafe.append("STRIPE_PUBLISHABLE_KEY_test")
    elif _requires_production_safety(mode):
        if secret_key and not secret_key.startswith("sk_live_"):
            unsafe.append("STRIPE_SECRET_KEY_live")
        if publishable_key and not publishable_key.startswith("pk_live_"):
            unsafe.append("STRIPE_PUBLISHABLE_KEY_live")

    return missing, unsafe, _stripe_environment(secret_key)


def purchase_nfe_readiness(*, mode: ReadinessMode = "runtime") -> ProviderReadiness:
    config = dict(getattr(settings, "SHOPMAN_PURCHASE_NFE", {}) or {})
    reader_path = getattr(settings, "SHOPMAN_PURCHASE_INVOICE_READER", "")
    environment = _normalized_environment(config.get("environment") or "homologacao")
    missing: list[str] = []

    if not _path_contains(reader_path, "shopman.shop.adapters.purchase_invoice_nfe.read_invoice"):
        missing.append("SHOPMAN_PURCHASE_INVOICE_READER")
    if not _purchase_nfe_recipient_document(config):
        missing.append("PURCHASE_NFE_RECIPIENT_DOCUMENT_or_FOCUS_NFE_CNPJ_EMITENTE_or_Shop.document")
    cert_path = str(config.get("certificate_path") or "").strip()
    cert_pfx = str(config.get("certificate_pfx_base64") or "").strip()
    if not cert_path and not cert_pfx:
        missing.append("PURCHASE_NFE_CERTIFICATE_PATH_or_PURCHASE_NFE_CERTIFICATE_PFX_BASE64")
    if cert_path and not Path(cert_path).exists():
        missing.append("PURCHASE_NFE_CERTIFICATE_PATH_exists")

    unsafe: list[str] = []
    if cert_pfx or (cert_path and Path(cert_path).exists()):
        from shopman.backstage.services.certificate_readiness import certificate_issue
        issue = certificate_issue(path=cert_path, pfx_base64=cert_pfx,
            password=str(config.get("certificate_password") or ""), pfx=True)
        if issue:
            unsafe.append(f"PURCHASE_NFE_CERTIFICATE_{issue}")
    issues = tuple(missing + unsafe)
    status = _status(missing=missing, unsafe=unsafe)
    return _with_certificate_expiry(ProviderReadiness(
        provider="purchase_nfe",
        label="Compra NF-e / Distribuição DF-e",
        kind="fiscal_purchase_nfe",
        environment=environment,
        status=status,
        message=_readiness_message(
            status=status,
            environment=environment,
            ready="Leitor de NF-e de compra configurado.",
            missing=issues,
        ),
        missing=issues,
    ))


def staging_missing(provider: str) -> list[str]:
    readiness = {
        "focus_nfe": focus_nfe_readiness,
        "efi_pix": efi_pix_readiness,
        "purchase_nfe": purchase_nfe_readiness,
        "stripe_card": stripe_card_readiness,
        "payment_link": payment_link_readiness,
    }[provider](mode="staging")
    return list(readiness.missing)


def _status(*, missing: list[str], unsafe: list[str]) -> str:
    if unsafe:
        return "error"
    if missing:
        return "warning"
    return "ready"


def _readiness_message(*, status: str, environment: str, ready: str, missing: tuple[str, ...]) -> str:
    if status == "ready":
        return f"{environment}: {ready}"
    prefix = "configuração insegura" if status == "error" else "falta configuração"
    return f"{environment}: {prefix}: {', '.join(missing)}"


def _requires_staging_safety(mode: ReadinessMode) -> bool:
    if mode == "staging":
        return True
    return not _requires_production_safety(mode)


def _requires_production_safety(mode: ReadinessMode) -> bool:
    # A NOSSA variável passa pelo helper compartilhado (valor irreconhecível =
    # produção, então a prontidão cobra as credenciais reais em vez de relaxar).
    # `_is_production_name` continua valendo para o rótulo do TERCEIRO, que fala
    # o vocabulário dele ("producao" da Focus) — pergunta diferente.
    if mode == "staging":
        return False
    return is_production()


def _normalized_environment(value: object) -> str:
    return str(value or "").strip().lower() or "development"


def _is_production_name(value: object) -> bool:
    return _normalized_environment(value) in _PRODUCTION_NAMES


def _stripe_environment(secret_key: str) -> str:
    if secret_key.startswith("sk_live_"):
        return "producao"
    if secret_key.startswith("sk_test_"):
        return "test"
    return "test"


def _payment_adapter_contains(setting: object, method: str, expected: str) -> bool:
    if isinstance(setting, dict):
        return _path_contains(setting.get(method), expected)
    return _path_contains(setting, expected)


def _focus_cnpj_emitente(config: dict) -> str:
    configured = _digits(config.get("cnpj_emitente"))
    if configured:
        return configured
    return _digits(_shop_document())


def _purchase_nfe_recipient_document(config: dict) -> str:
    configured = _digits(config.get("recipient_document"))
    if configured:
        return configured
    focus = dict(getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {})
    focus_document = _digits(focus.get("cnpj_emitente"))
    if focus_document:
        return focus_document
    return _digits(_shop_document())


def _shop_document() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return str(getattr(shop, "document", "") or "")
    except Exception:
        # Sem o CNPJ lido, a prontidão diz que ele falta mesmo quando está cadastrado.
        logger.warning("integration_readiness.shop_document_failed", exc_info=True)
        return ""


def _path_contains(value: object, expected: str) -> bool:
    if value is None:
        return False
    if isinstance(value, (list, tuple, set)):
        return any(_path_contains(item, expected) for item in value)
    return expected in str(value)


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())
