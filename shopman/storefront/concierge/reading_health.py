"""A Concierge está lendo com modelo? A camada 3 da decisão do dono (19/11/2026, "opção 1").

Sem modelo a Concierge não conversa: cada cliente que escreve vai para a equipe. Este módulo
diz, por causa, se a conversa (propósito ``concierge_turn``) está sem modelo:

- ``no_connection``, ``ambiguous``, ``no_key``, ``not_approved``, ``no_model``: a conexão
  de IA (``ai.AINotConfigured.code``);
- ``brake``: o freio de gasto cortou (``ai_governor``);
- ``provider_failing``: a conexão existe, mas as últimas leituras falharam e nenhuma deu
  certo desde então (rede, cota, chave recusada pelo provedor).

Quem lê: a sonda do Watchman (``storefront.watchman_checks``) e o aviso do Gestor
(``sync_alert``, a cada ciclo do ``maintenance_worker``).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from django.core.cache import cache

logger = logging.getLogger(__name__)

#: O tipo do aviso no Gestor (``OperatorAlert.type``).
ALERT_TYPE = "concierge_no_model"
#: Falhas seguidas da leitura, sem nenhum acerto, para contar como provedor fora.
PROVIDER_FAILURES = 3
#: A conferência já se repete dentro da mensagem: uma mensagem que saiu sem ela basta para avisar.
CHECK_FAILURES = 1
_FAILURES_KEY = "concierge:reading:failures"
_FAILURES_TTL = 60 * 60

#: A causa, dita para quem opera (o aviso no Gestor; sem travessão, sem jargão).
CAUSE_TEXT = {
    "no_connection": "não há conexão de IA ativa para a leitura",
    "ambiguous": "há mais de uma conexão de IA e a loja não disse qual usar",
    "no_key": "a conexão de IA da leitura está sem chave",
    "not_approved": "a conexão de IA da leitura não está liberada para mensagem de cliente",
    "no_model": "a conexão de IA da leitura está sem modelo",
    "brake": "o freio de gasto de IA cortou a leitura",
    "provider_failing": "as últimas leituras falharam no provedor de IA",
    "not_configured": "a leitura está sem conexão de IA utilizável",
}
#: A conversa responde, mas ninguém lê o que a IA afirma: sai só a frase da casa.
UNCHECKED_TEXT = {
    "check_off": "a função da conferência está sem conexão de IA utilizável",
    "check_failing": "a última conferência falhou duas vezes no provedor de IA",
}


@dataclass(frozen=True)
class ReadingState:
    """``cause`` vazio: lê com modelo. ``active`` falso: a Concierge nem atende."""

    active: bool
    cause: str = ""
    detail: str = ""

    @property
    def without_model(self) -> bool:
        return self.active and bool(self.cause)


def current() -> ReadingState:
    """O estado de agora. Nunca levanta: falha ao medir conta como "não sei", sem aviso."""
    from shopman.shop import ai, ai_governor

    from . import service
    from .turn_mind import CHECK, PURPOSE  # fora do ``try``: se a finalidade mudar de lugar, isto quebra à vista

    if service.disabled_reason():
        return ReadingState(active=False)
    try:
        ai.resolve(PURPOSE)
    except (ai_governor.AIDisabled, ai_governor.AIBudgetExceeded) as exc:
        return ReadingState(True, "brake", str(exc))
    except ai.AINotConfigured as exc:
        return ReadingState(True, exc.code or "not_configured", str(exc))
    except Exception:
        logger.warning("concierge.reading_health.unreadable", exc_info=True)
        return ReadingState(True)
    if _failures() >= PROVIDER_FAILURES:
        return ReadingState(True, "provider_failing", f"{_failures()} leituras seguidas falharam")
    try:
        ai.resolve(CHECK)
    except ai.AINotConfigured as exc:
        return ReadingState(True, "check_off", str(exc))
    if _failures(CHECK) >= CHECK_FAILURES:
        return ReadingState(True, "check_failing", f"{_failures(CHECK)} mensagens seguidas sem conferência")
    return ReadingState(True)


def _failures(purpose: str = "") -> int:
    try:
        return int(cache.get(_FAILURES_KEY + purpose) or 0)
    except Exception:
        logger.warning("concierge.reading_health.cache_unreadable")
        return 0


def record_read(*, ok: bool, purpose: str = "") -> None:
    """A leitura com modelo deu certo ou falhou (``turn_mind.Mind``). A conferência tem a conta dela, uma por mensagem (``turn_run``)."""
    from .turn_mind import CHECK

    kind = purpose if purpose == CHECK else ""
    try:
        if ok:
            cache.delete(_FAILURES_KEY + kind)
        else:
            cache.set(_FAILURES_KEY + kind, _failures(kind) + 1, _FAILURES_TTL)
    except Exception:
        logger.warning("concierge.reading_health.cache_unwritable")


def alert_message(state: ReadingState) -> str:
    """O texto do aviso: o que acontece com o cliente e a causa."""
    if state.cause in UNCHECKED_TEXT:
        return (
            "A Concierge não consegue conferir o que a IA escreve, e o cliente recebe só a frase pronta da casa, sem a resposta "
            f"ao que perguntou. Causa: {UNCHECKED_TEXT[state.cause]}. Confira a função em Conexões de IA."
        )
    cause = CAUSE_TEXT.get(state.cause, CAUSE_TEXT["not_configured"])
    return (
        "A Concierge está atendendo sem modelo: sem ele ela não conversa, e cada cliente que escreve vai para a "
        f"equipe. Causa: {cause}."
    )


def sync_alert() -> dict[str, int]:
    """Abre o aviso da causa de agora e resolve os das causas que passaram.

    Um aviso por causa (``dedupe_key``): trocou a causa, o aviso velho sai e entra o novo.
    Chamado pelo ``maintenance_worker``; nunca levanta.
    """
    # Pela porta de avisos do shop (``adapters.alert``): o storefront não importa o backstage.
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    state = current()
    keep = f"concierge:no_model:{state.cause}" if state.without_model else ""
    opened = resolved = 0
    try:
        for cause in (*CAUSE_TEXT, *UNCHECKED_TEXT):
            other = f"concierge:no_model:{cause}"
            if other != keep:
                resolved += alert_adapter.resolve_matching(
                    ALERT_TYPE, message_contains=f"Dedupe: {other}", actor="concierge"
                )
        if keep and not alert_adapter.recent_exists(ALERT_TYPE, None, message_contains=f"Dedupe: {keep}"):
            created = create_operator_alert(
                type=ALERT_TYPE,
                severity="error",
                message=alert_message(state),
                dedupe_key=keep,
                debounce_minutes=1,
            )
            opened = 1 if created is not None else 0
    except Exception:
        logger.exception("concierge.reading_health.alert_failed")  # erro: o aviso que não abre não pode sumir calado
        return {"opened": 0, "resolved": 0}
    return {"opened": opened, "resolved": resolved}
