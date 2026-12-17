"""O relógio do alpha dispara os workflows agendados do GitHub (#5405).

O cron do GitHub entrega cerca de 2 rodadas por dia a cada workflow, peça quantas pedir (#5404).
O ``maintenance_worker`` (5 min, com vigia próprio) chama o ``workflow_dispatch`` de cada workflow
de ``settings.GITHUB_ACTIONS_DISPATCH["workflows"]`` na cadência que ele promete.

O último disparo mora no cache: ``cache.add`` com prazo da cadência é a vez de cada workflow, e é
atômico no Redis, então dois workers sobrepostos num deploy não disparam duas vezes. Perder o cache
custa, no máximo, um disparo a mais.

Sem a credencial, nada acontece. Credencial recusada (401 ou 403) fica registrada com a impressão
digital dela: a sonda ``workflow_dispatch`` do Watchman a mostra como aviso, a mesma credencial
tenta de novo só de hora em hora e a nova tenta no ciclo seguinte. Queda de rede ou 5xx devolve a
vez ao próximo ciclo. O valor da credencial nunca é registrado nem impresso.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import timedelta

import httpx
from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger(__name__)

API = "https://api.github.com"
REFUSED_KEY = "workflow_dispatch:refused"
#: A mesma credencial recusada não insiste a cada ciclo; 403 de limite do GitHub passa sozinho.
REFUSED_RETRY = timedelta(hours=1)
#: Folga da vez: o ciclo de 5 min não empurra o disparo uma volta inteira.
_SLACK = timedelta(minutes=1)
_REFUSED_TTL = 7 * 24 * 3600


def _config() -> dict:
    return getattr(settings, "GITHUB_ACTIONS_DISPATCH", {}) or {}


def _fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()[:12]


def refusal() -> dict | None:
    """A recusa da credencial EM USO (status, workflow, quando); a de uma credencial trocada não conta."""
    token = _config().get("token") or ""
    refused = cache.get(REFUSED_KEY)
    if not token or not refused or refused.get("token") != _fingerprint(token):
        return None
    return refused


def dispatching(workflow: str) -> bool:
    """O relógio do alpha dispara este workflow: credencial presente, não recusada, workflow na lista."""
    config = _config()
    return bool(config.get("token")) and workflow in (config.get("workflows") or {}) and refusal() is None


def claim_key(workflow: str) -> str:
    return f"workflow_dispatch:{workflow}:at"


def dispatch_due(*, transport: httpx.BaseTransport | None = None) -> dict[str, str]:
    """Dispara os workflows cuja vez chegou. Devolve ``{workflow: resultado}`` só dos que tentou."""
    config = _config()
    token = config.get("token") or ""
    if not token:
        return {}
    now = timezone.now()
    refused = refusal()
    if refused and now - refused["at"] < REFUSED_RETRY:
        return {}
    outcome: dict[str, str] = {}
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    with httpx.Client(base_url=API, headers=headers, timeout=10.0, transport=transport) as client:
        for workflow, minutes in (config.get("workflows") or {}).items():
            key = claim_key(workflow)
            if not cache.add(key, now, timeout=int((timedelta(minutes=minutes) - _SLACK).total_seconds())):
                continue  # a vez deste workflow ainda não chegou
            path = f"/repos/{config['repository']}/actions/workflows/{workflow}/dispatches"
            try:
                status = client.post(path, json={"ref": config.get("ref") or "main"}).status_code
            except httpx.HTTPError as exc:
                cache.delete(key)
                logger.warning("workflow_dispatch.unreachable workflow=%s error=%s", workflow, type(exc).__name__)
                outcome[workflow] = "sem resposta"
                continue
            if status == 204:
                cache.delete(REFUSED_KEY)
                outcome[workflow] = "disparado"
            elif status in (401, 403):
                cache.delete(key)  # a vez volta: a credencial nova dispara no ciclo seguinte
                cache.set(
                    REFUSED_KEY,
                    {"status": status, "workflow": workflow, "at": now, "token": _fingerprint(token)},
                    _REFUSED_TTL,
                )
                logger.error("workflow_dispatch.refused workflow=%s status=%s", workflow, status)
                outcome[workflow] = f"recusado ({status})"
                break  # a mesma credencial vale para todos: não insiste nos outros
            elif status >= 500:
                cache.delete(key)
                logger.warning("workflow_dispatch.github_error workflow=%s status=%s", workflow, status)
                outcome[workflow] = f"erro do GitHub ({status})"
            else:
                # 404/422: workflow fora do `main` ou sem `workflow_dispatch`. Defeito da lista, não do
                # GitHub: a vez fica até a cadência seguinte e o teste da lista o pega antes do deploy.
                logger.error("workflow_dispatch.rejected workflow=%s status=%s", workflow, status)
                outcome[workflow] = f"rejeitado ({status})"
    return outcome
