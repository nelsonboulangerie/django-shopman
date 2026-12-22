"""Pareamento do agente do balcão por código de uma vez (DEV-2026-1508).

O bearer do relay não passa mais pelo teclado. O gerente gera, no Admin, um
código curto que vale poucos minutos e uma vez só; ele vai dentro do comando de
instalação, e o instalador o troca aqui pela credencial, por HTTPS. O servidor
guarda só o HMAC do código, como já faz com o bearer.

Quem gera, quando, quando foi usado e de qual IP ficam no próprio
``PrintAgentPairing``: o fato não se perde quando o código morre.
"""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from shopman.backstage.models import PrintAgentCredential, PrintAgentPairing

#: Tempo para copiar o comando, ir até o PC do caixa e rodar. Curto o bastante
#: para o código no histórico do terminal não valer nada depois.
PAIRING_TTL = timedelta(minutes=10)


class PairingRefused(Exception):
    """Recusa com a causa própria; ``code`` é o que o instalador lê."""

    def __init__(self, code: str, status: int, detail: str, recovery: str = ""):
        super().__init__(detail)
        self.code = code
        self.status = status
        self.detail = detail
        self.recovery = recovery or NEW_COMMAND


#: A saída de quase toda recusa: o código não se conserta, gera-se outro.
_ONDE = (
    "No computador do balcão, abra Admin › Caixa › Terminais › o terminal › “Baixar o agente e ver como instalar” "
    "e toque em “Baixar instalador”."
)
NEW_COMMAND = f"Baixe outro instalador. {_ONDE}"


def issue_relay_bearer(terminal) -> tuple[PrintAgentCredential, str]:
    """Emite ou rotaciona o bearer do terminal. Chame com o terminal travado.

    Preservar a mesma credencial mantém o FK dos leases ainda no journal: depois
    da reinstalação, o bearer novo conclui o ACK antigo sem reimprimir.
    """
    active = list(
        PrintAgentCredential.objects.select_for_update()
        .filter(terminal=terminal, is_active=True)
        .order_by("-last_seen_at", "-pk")
    )
    if active:
        PrintAgentCredential.objects.filter(pk__in=[item.pk for item in active[1:]]).update(
            is_active=False,
            revoked_at=timezone.now(),
        )
        return active[0], active[0].rotate()
    return PrintAgentCredential.issue(
        terminal=terminal,
        label=f"{terminal.label or terminal.ref} · relay de impressão",
    )


def create_pairing(terminal, *, user) -> tuple[PrintAgentPairing, str]:
    """Gera o código do comando completo. Aposenta os anteriores ainda não usados."""
    now = timezone.now()
    PrintAgentPairing.objects.filter(terminal=terminal, used_at__isnull=True, revoked_at__isnull=True).update(
        revoked_at=now
    )
    code = secrets.token_urlsafe(16)
    pairing = PrintAgentPairing.objects.create(
        terminal=terminal,
        code_digest=PrintAgentCredential._digest(code),
        created_by=user if getattr(user, "pk", None) else None,
        expires_at=now + PAIRING_TTL,
    )
    return pairing, code


def redeem_pairing(*, code: str, station_ref: str, remote_addr: str | None) -> tuple[PrintAgentPairing, str]:
    """Troca o código pelo bearer, uma vez. Cada recusa tem a sua causa."""
    from shopman.cashman.models import Terminal

    digest = PrintAgentCredential._digest(str(code or "").strip())
    found = PrintAgentPairing.objects.filter(code_digest=digest).values_list("pk", "terminal_id").first()
    unknown = PairingRefused(
        "pairing_unknown",
        404,
        "O servidor não reconhece este código para este terminal.",
    )
    if found is None:
        raise unknown
    pairing_pk, terminal_pk = found
    with transaction.atomic():
        # Mesma ordem de trava do Admin (terminal, depois o resto): sem impasse.
        terminal = Terminal.objects.select_for_update().filter(pk=terminal_pk).first()
        pairing = PrintAgentPairing.objects.select_for_update().get(pk=pairing_pk)
        if terminal is None or terminal.ref != str(station_ref or "").strip():
            raise unknown
        if pairing.used_at is not None:
            raise PairingRefused(
                "pairing_used",
                409,
                "Este código já foi usado. Cada código vale uma vez.",
            )
        if pairing.revoked_at is not None:
            raise PairingRefused(
                "pairing_replaced",
                409,
                "Um comando mais novo foi gerado depois deste.",
                f"Abra o instalador mais novo, ou baixe outro. {_ONDE}",
            )
        now = timezone.now()
        if now >= pairing.expires_at:
            raise PairingRefused(
                "pairing_expired",
                410,
                "Este código passou da validade de 10 minutos.",
            )
        if not terminal.is_active:
            raise PairingRefused(
                "terminal_inactive",
                409,
                "Este terminal está desativado no Admin.",
                f"Reative o terminal em Admin › Caixa › Terminais e baixe outro instalador. {_ONDE}",
            )
        _credential, bearer = issue_relay_bearer(terminal)
        pairing.used_at = now
        pairing.used_from_addr = remote_addr or None
        pairing.save(update_fields=("used_at", "used_from_addr"))
    return pairing, bearer
