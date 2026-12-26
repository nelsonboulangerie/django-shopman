"""O servidor Django registra a própria partida, e diz quando subiu de novo sem deploy (DEV-2026-1686).

A plataforma não entrega esse fato: em 26/12/2026 o ``web-operator`` foi trocado à 1h14, e nem o contador de reinícios
nem a lista de eventos do app o mostram. O nome da máquina entrega: ``web-operator-77dd8684fc-zs5kf`` é servidor, deploy
e instância. O build sozinho não serve: um deploy que só muda configuração sobe com o mesmo build.

Um deploy com mais de uma instância sobe todas com o mesmo ``77dd8684fc``. As que sobem até ``ROLLOUT`` depois da primeira
são do deploy; depois disso, a plataforma trocou uma sozinha (DEV-2026-1703).

Quanto tempo o servidor ficou fora não se sabe por aqui. A queda longa segue com a sonda ``web_operator``.
"""

from __future__ import annotations

import logging
import re
import socket
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

logger = logging.getLogger(__name__)

#: ``<componente>-<deploy>-<instância>``, como a App Platform nomeia a máquina.
_HOST = re.compile(r"(?P<deploy>(?P<component>[a-z][a-z0-9-]*)-[0-9a-f]{6,10})-[a-z0-9]{5}")
WATCHED = "web-operator"  # o servidor do Gestor, do PDV e da Cozinha
ALERT_TYPE = "server_restarted"
#: Quanto um deploy leva da primeira à última instância no ar. As trocas de 26/12/2026 vieram mais de 7 min depois.
ROLLOUT = timedelta(minutes=5)


def record_start() -> None:
    """Chamado por ``config/asgi.py`` no fim do boot. Nunca impede o servidor de subir."""
    if settings.DEBUG:
        return  # em desenvolvimento, cada arquivo salvo sobe outro processo
    from django.db import close_old_connections

    try:
        try:
            _record(socket.gethostname())
        finally:
            close_old_connections()  # a conexão do boot volta ao pool
    except Exception:
        logger.exception("server_starts.record_failed")


def _record(host: str) -> None:
    from shopman.watchman.release import current_release

    from shopman.backstage.models import ServerStart
    from shopman.shop.services.business_calendar import current_business_state

    name, now = _HOST.fullmatch(host), timezone.now()
    if name is None:
        # Sem o deploy no nome não há o que comparar: a partida fica gravada, e o log diz por que ela não julga.
        logger.warning("server_starts.unknown_host host=%s", host)
    component = name["component"] if name else "desconhecido"
    start = ServerStart.objects.create(
        started_at=now, component=component, host=host[:80], build=current_release().build_sha,
        out_of_deploy=bool(name) and _out_of_deploy(component, f"{name['deploy']}-", now),
        shop_open=current_business_state(now=now).is_open,
    )
    logger.info("server_starts.recorded host=%s out_of_deploy=%s", host, start.out_of_deploy)
    if start.out_of_deploy and start.shop_open and component == WATCHED:
        _alert(start)


def _out_of_deploy(component: str, deploy: str, now) -> bool:
    """A primeira partida deste deploy já passou de ``ROLLOUT``. Um deploy que volta (rollback) conta de novo."""
    from shopman.backstage.models import ServerStart

    starts = ServerStart.objects.filter(component=component)
    other = starts.exclude(host__startswith=deploy).first()
    same = starts.filter(host__startswith=deploy, **({"started_at__gt": other.started_at} if other else {}))
    first = same.last()
    return first is not None and now - first.started_at > ROLLOUT


def _alert(start) -> None:
    """Um por dia, no máximo: a segunda subida do dia fica gravada, sem outro aviso."""
    from shopman.utils.formatting import format_local

    from shopman.backstage.models import OperatorAlert
    from shopman.shop.services.observability import create_operator_alert

    midnight = timezone.localtime(start.started_at).replace(hour=0, minute=0, second=0, microsecond=0)
    if OperatorAlert.objects.filter(type=ALERT_TYPE, created_at__gte=midnight).exists():
        return
    create_operator_alert(
        type=ALERT_TYPE, severity="warning", stamp_dedupe=False,
        message=(
            f"O servidor do Gestor, do PDV e da Cozinha subiu de novo às {format_local(start.started_at, '{clock}')}, com a "
            "loja aberta e sem atualização do sistema. As telas podem ter ficado fora por alguns instantes. "
            "O que fazer: conferir no Gestor se os pedidos e as vendas desse horário entraram."
        ),
        technical_detail=f"host: {start.host}\nbuild: {start.build}\nPartidas: ServerStart (docs/runbooks/web-operator-resiliencia.md)",
    )
