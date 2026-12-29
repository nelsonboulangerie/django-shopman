"""Sondas do Watchman da superfície de cliente (o kernel ``shopman.watchman`` não importa o host)."""

from __future__ import annotations

from shopman.watchman.contracts import CheckContext, CheckResult, Scope, Status


class ConciergeReadingCheck:
    """A Concierge atende com modelo na leitura de partes (dono, 19/11/2026).

    Falha com a Concierge ligada e a leitura sem modelo, com a causa (sem conexão, sem
    chave, freio de gasto, provedor falhando). Desligada, pula. Não chama modelo.
    """

    id = "concierge_reading"
    description = "The WhatsApp Concierge reads customer messages with a model."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0

    def run(self, context: CheckContext) -> CheckResult:
        from shopman.storefront.concierge import reading_health

        state = reading_health.current()
        if not state.active:
            return CheckResult(id=self.id, status=Status.SKIPPED, summary="the Concierge is not answering")
        if not state.without_model:
            return CheckResult(id=self.id, status=Status.PASS, summary="the Concierge reads with a model")
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary=f"the Concierge is answering without a model ({state.cause})",
            evidence={"cause": state.cause},
            remediation="Configure the AI connection of the 'intents' route (Admin, AI connections) or lift the spend brake.",
        )


class LoginCodeDeliveryCheck:
    """Nenhum código de acesso ficou no meio do envio (DEV-2026-1873).

    O Doorman marca o início do envio antes de falar com o provedor. Se o processo cai
    ali, ninguém sabe se a mensagem saiu, e ele recusa código novo para o mesmo número
    até uma pessoa conferir. A recusa é de propósito; faltava alguém ficar sabendo.
    Conta só depois de o código vencer: antes disso o envio ainda pode estar em curso.
    """

    id = "login_code_delivery"
    description = "No login code is stuck between the start and the outcome of its delivery."
    scopes = frozenset({Scope.DIAGNOSTIC})
    timeout_seconds = 2.0
    SHOWN = 10

    def run(self, context: CheckContext) -> CheckResult:
        from django.utils import timezone
        from shopman.doorman.models import VerificationCode

        stuck = VerificationCode.objects.filter(
            status=VerificationCode.Status.PENDING,
            delivery_started_at__isnull=False,
            expires_at__lte=timezone.now(),
        ).order_by("delivery_started_at")
        count = stuck.count()
        if not count:
            return CheckResult(id=self.id, status=Status.PASS, summary="no login code delivery was interrupted")
        where = "1 código parou no meio do envio." if count == 1 else f"{count} códigos pararam no meio do envio."
        return CheckResult(
            id=self.id,
            status=Status.FAIL,
            summary="a login code delivery was interrupted and waits for a person",
            # O id do código, e nunca o telefone: é o que o comando de conferência pede.
            evidence={
                "operator_where": where,
                "code_ids": [str(pk) for pk in stuck.values_list("pk", flat=True)[: self.SHOWN]],
            },
            remediation=(
                "Look the send up at the SMS provider, then run manage.py reconcile_otp_delivery_privacy "
                "--code-id <id> --outcome accepted|rejected --evidence-ref <provider reference>."
            ),
        )
