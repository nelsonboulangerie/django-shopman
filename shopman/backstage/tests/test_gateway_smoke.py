from __future__ import annotations

import json
from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings
from shopman.orderman.models import IdempotencyKey, Order
from shopman.payman.models import PaymentIntent, PaymentTransaction

from shopman.backstage.services.gateway_smoke import run_gateway_smoke


@pytest.mark.django_db
def test_gateway_smoke_local_fixtures_pass_and_rollback():
    before = {
        "orders": Order.objects.count(),
        "intents": PaymentIntent.objects.count(),
        "transactions": PaymentTransaction.objects.count(),
        "idempotency": IdempotencyKey.objects.count(),
    }

    report = run_gateway_smoke(
        include_local=True,
        include_sandbox_readiness=False,
        rollback=True,
    )

    assert report.status == "passed"
    assert report.counts["passed"] == 4
    assert not report.failed
    assert Order.objects.count() == before["orders"]
    assert PaymentIntent.objects.count() == before["intents"]
    assert PaymentTransaction.objects.count() == before["transactions"]
    assert IdempotencyKey.objects.count() == before["idempotency"]


@pytest.mark.django_db
@override_settings(
    SHOPMAN_EFI={"sandbox": False},
    SHOPMAN_PAYMENT_ADAPTERS={
        "pix": "shopman.shop.adapters.payment_efi",
        "card": "shopman.shop.adapters.payment_stripe",
        "cash": None,
        "external": None,
    },
)
def test_gateway_smoke_local_fixtures_do_not_call_real_payment_adapters():
    report = run_gateway_smoke(
        include_local=True,
        include_sandbox_readiness=False,
        rollback=True,
    )

    assert report.status == "passed"
    assert report.counts["passed"] == 4


@pytest.mark.django_db
def test_gateway_smoke_nenhum_dinheiro_sai_do_processo_com_provedores_de_producao(settings, monkeypatch):
    """No modo smoke nenhum dinheiro se move, com o Efí e o Stripe de produção configurados.

    A configuração de produção vem pelas duas camadas que o ``get_adapter`` lê (settings e
    ``Shop.integrations``). Todo verbo de dinheiro dos adaptadores reais e a saída HTTP do Efí
    recusam e anotam: o smoke tem de passar sem nenhuma anotação, e o estorno do Pix tardio fica
    no livro do simulador (#5669).
    """
    from shopman.shop.adapters import payment_efi, payment_stripe
    from shopman.shop.models import Shop

    settings.SHOPMAN_EFI = {
        "sandbox": False,
        "client_id": "efi-client",
        "client_secret": "efi-secret",
        "certificate_path": "/nao/existe.pem",
        "pix_key": "pix@example.com",
    }
    settings.SHOPMAN_STRIPE = {"secret_key": "sk_live_shopman", "webhook_secret": "whsec_shopman"}
    producao = {
        "pix": "shopman.shop.adapters.payment_efi",
        "card": "shopman.shop.adapters.payment_stripe",
        "cash": None,
        "external": None,
    }
    settings.SHOPMAN_PAYMENT_ADAPTERS = producao
    Shop.objects.create(name="Nelson", integrations={"payment": producao})

    chamadas: list[str] = []

    def recusa(nome):
        def _recusa(*args, **kwargs):
            chamadas.append(nome)
            raise AssertionError(f"o smoke chamou {nome}")

        return _recusa

    for modulo in (payment_efi, payment_stripe):
        for verbo in ("create_intent", "authorize", "capture", "refund", "cancel"):
            if hasattr(modulo, verbo):
                monkeypatch.setattr(modulo, verbo, recusa(f"{modulo.__name__}.{verbo}"))
    monkeypatch.setattr(payment_efi, "urlopen", recusa("payment_efi.urlopen"))

    report = run_gateway_smoke(include_local=True, include_sandbox_readiness=False, rollback=False)

    assert report.status == "passed", report.as_dict()
    assert chamadas == []
    estornos_pix = PaymentTransaction.objects.filter(
        type=PaymentTransaction.Type.REFUND, intent__method="pix",
    )
    assert estornos_pix.exists()
    assert {t.intent.gateway for t in estornos_pix} == {"mock"}
    assert all(t.gateway_id.startswith("mock_refund_") for t in estornos_pix)


@pytest.mark.django_db
def test_gateway_smoke_command_outputs_json_for_local_contract():
    stdout = StringIO()

    call_command("smoke_gateways", local_only=True, json=True, stdout=stdout)

    data = json.loads(stdout.getvalue())
    assert data["status"] == "passed"
    assert data["rolled_back"] is True
    assert data["counts"]["passed"] == 4
    assert {check["provider"] for check in data["checks"]} == {"efi", "stripe"}


@pytest.mark.django_db
@override_settings(
    SHOPMAN_EFI={"sandbox": True, "client_id": "", "client_secret": "", "certificate_path": "", "pix_key": ""},
    SHOPMAN_EFI_WEBHOOK={"webhook_token": ""},
    SHOPMAN_STRIPE={"secret_key": "", "webhook_secret": ""},
    SHOPMAN_FISCAL_ADAPTER=None,
    SHOPMAN_FOCUS_NFE={"environment": "homologacao", "token": "", "cnpj_emitente": "", "base_url": ""},
    SHOPMAN_IFOOD={"merchant_id": ""},
    MANYCHAT_API_TOKEN="",
    MANYCHAT_WEBHOOK_SECRET="",
    DOORMAN={"ACCESS_LINK_API_KEY": ""},
)
def test_gateway_smoke_sandbox_required_blocks_without_credentials():
    stdout = StringIO()

    with pytest.raises(CommandError):
        call_command("smoke_gateways", sandbox_only=True, require_sandbox=True, json=True, stdout=stdout)

    data = json.loads(stdout.getvalue())
    assert data["status"] == "blocked_by_credentials"
    assert data["counts"]["blocked_by_credentials"] == 6
    assert all(check["scope"] == "sandbox_readiness" for check in data["checks"])


@pytest.mark.django_db
@override_settings(
    SHOPMAN_FISCAL_ADAPTER="shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend",
    SHOPMAN_FOCUS_NFE={
        "environment": "homologacao",
        "token": "focus-token",
        "cnpj_emitente": "12345678000190",
        "base_url": "",
    },
)
def test_gateway_smoke_reports_focus_nfe_homologation_ready():
    report = run_gateway_smoke(include_local=False, include_sandbox_readiness=True)

    focus = next(check for check in report.checks if check.provider == "focus_nfe")
    assert focus.status == "ready"
    assert focus.name == "homologation_credentials"


@pytest.mark.django_db
@override_settings(
    SHOPMAN_FISCAL_ADAPTER="shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend",
    SHOPMAN_FOCUS_NFE={
        "environment": "producao",
        "token": "focus-token",
        "cnpj_emitente": "12345678000190",
        "base_url": "https://api.focusnfe.com.br",
    },
)
def test_gateway_smoke_blocks_focus_nfe_production_config_for_staging():
    report = run_gateway_smoke(include_local=False, include_sandbox_readiness=True)

    focus = next(check for check in report.checks if check.provider == "focus_nfe")
    assert focus.status == "blocked_by_credentials"
    assert "FOCUS_NFE_ENVIRONMENT_homologacao" in focus.details["missing"]


@pytest.mark.django_db
def test_gateway_smoke_runtime_readiness_accepts_production_provider_config(tmp_path, settings):
    certificate = tmp_path / "efi.pem"
    from shopman.backstage.tests.certificate_fixtures import synthetic_certificate
    certificate.write_bytes(synthetic_certificate())
    settings.SHOPMAN_ENVIRONMENT = "production"
    settings.SHOPMAN_PAYMENT_ADAPTERS = {
        "pix": "shopman.shop.adapters.payment_efi",
        "card": "shopman.shop.adapters.payment_stripe",
        "cash": None,
        "external": None,
    }
    settings.SHOPMAN_FISCAL_ADAPTER = "shopman.shop.adapters.fiscal_focusnfe.FocusNFeBackend"
    settings.SHOPMAN_FOCUS_NFE = {
        "environment": "producao",
        "token": "focus-token",
        "cnpj_emitente": "12345678000190",
        "base_url": "https://api.focusnfe.com.br",
    }
    settings.SHOPMAN_EFI = {
        "sandbox": False,
        "client_id": "efi-client",
        "client_secret": "efi-secret",
        "certificate_path": str(certificate),
        "pix_key": "pix@example.com",
    }
    settings.SHOPMAN_EFI_WEBHOOK = {"webhook_token": "efi-webhook-token"}
    settings.SHOPMAN_STRIPE = {
        "publishable_key": "pk_live_shopman",
        "secret_key": "sk_live_shopman",
        "webhook_secret": "whsec_shopman",
        "capture_method": "manual",
        "domain": "https://boulangerie.com.br",
    }

    report = run_gateway_smoke(
        include_local=False,
        include_sandbox_readiness=True,
        readiness_mode="runtime",
    )

    by_provider = {check.provider: check for check in report.checks}
    assert by_provider["focus_nfe"].status == "ready"
    assert by_provider["efi"].status == "ready"
    assert by_provider["stripe"].status == "ready"


@pytest.mark.django_db
@override_settings(
    SHOPMAN_IFOOD={
        "webhook_token": "legacy-token",
        "merchant_id": "merchant-abc",
        "client_id": "",
        "client_secret": "",
    },
)
def test_gateway_smoke_ifood_readiness_requires_oauth_polling_credentials():
    report = run_gateway_smoke(include_local=False, include_sandbox_readiness=True)

    ifood = next(check for check in report.checks if check.provider == "ifood")
    assert ifood.status == "blocked_by_credentials"
    assert ifood.details["missing"] == ["IFOOD_CLIENT_ID", "IFOOD_CLIENT_SECRET"]


@pytest.mark.django_db
@override_settings(
    SHOPMAN_IFOOD={
        "webhook_token": "",
        "merchant_id": "merchant-abc",
        "client_id": "client-abc",
        "client_secret": "secret-abc",
    },
)
def test_gateway_smoke_ifood_readiness_accepts_oauth_polling_credentials():
    report = run_gateway_smoke(include_local=False, include_sandbox_readiness=True)

    ifood = next(check for check in report.checks if check.provider == "ifood")
    assert ifood.status == "ready"
