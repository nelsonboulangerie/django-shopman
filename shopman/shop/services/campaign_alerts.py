"""O aviso da campanha agendada que não cria o anúncio (DEV-2026-1831, #5901).

De 02/10 a 19/12/2026 a "Relâmpago de fim de tarde" falhou 24 vezes, toda sexta e todo sábado, porque a oferta dela
tinha vencido, e ninguém ficou sabendo: a falha morria na fila. Aqui a primeira falha abre UM aviso por campanha, com o
motivo e o gesto. A falha seguinte pelo mesmo motivo não repete nada; por outro motivo, o aviso passa a dizer o novo.
Ele fecha por fato: a campanha criou um anúncio agendado depois dele, foi desligada, apagada ou deixou de ser agendada.
"""

from __future__ import annotations

import logging
import re

from django.utils import timezone
from django.utils.dateparse import parse_datetime
from shopman.utils.formatting import format_local

from shopman.shop.adapters import alert as alert_adapter
from shopman.shop.services.observability import create_operator_alert

logger = logging.getLogger(__name__)

ALERT_TYPE = "marketing_campaign_not_firing"
#: O que abre o ``last_error`` da recusa que a própria casa escreveu: o texto depois dele é frase de operador. Sem
#: ele, é erro técnico, que vai para o detalhe e nunca para a mensagem.
REFUSED = "Recusado: "
_MARKER = "campanha-agendada:{pk}:fim"
_MARKER_RE = re.compile(r"campanha-agendada:(\d+):fim")


def occurrence_failed(campaign_id, *, at: str, error: str) -> None:
    """A ocasião esgotou as tentativas sem criar o anúncio."""
    from shopman.shop.models import Campaign

    rule = Campaign.objects.filter(pk=campaign_id).first()
    if rule is None or not _still_scheduled(rule):
        return
    reason = error.removeprefix(REFUSED).strip() if error.startswith(REFUSED) else "erro interno. Avise a TI."
    moment = parse_datetime(at or "") or timezone.now()
    text = (
        f"A campanha “{rule.name}” não criou o anúncio de {format_local(moment, '%d/%m às {clock}')}. "
        f"Motivo: {reason} "
        "O que fazer: no Marketing, em Campanhas, corrigir o motivo (oferta vencida se renova ou se troca) ou desligar "
        "a campanha. Este aviso fecha sozinho quando ela voltar a criar anúncio ou for desligada."
    )
    marker = _MARKER.format(pk=rule.pk)
    open_row = next((row for row in alert_adapter.open_rows(ALERT_TYPE) if marker in row[2]), None)
    if open_row is None:
        create_operator_alert(
            type=ALERT_TYPE, severity="warning", message=text, dedupe_key=marker, debounce_minutes=1,
            technical_detail=error, campaign_id=rule.pk,
        )
    elif f"Motivo: {reason} " not in open_row[2]:
        alert_adapter.revise(open_row[0], message=f"{text}\n\nDedupe: {marker}", technical_detail=error, reopen=True)


def close_recovered() -> int:
    """Fecha o aviso de cada campanha que voltou a criar anúncio, foi desligada, apagada ou não é mais agendada."""
    from shopman.shop.models import Announcement, Campaign

    closed = 0
    for pk, _ref, body in alert_adapter.open_rows(ALERT_TYPE):
        found = _MARKER_RE.search(body)
        if found is None:
            logger.warning("campaign_alerts.marker_missing alert=%s", pk)
            continue
        rule = Campaign.objects.filter(pk=int(found[1])).first()
        if rule is None:
            why = "a campanha foi apagada"
        elif not _still_scheduled(rule):
            why = "a campanha foi desligada ou não é mais agendada"
        elif Announcement.objects.filter(
            rule=rule, occurrence_key__gt="", created_at__gt=alert_adapter.get(pk).created_at,
        ).exists():
            why = "a campanha voltou a criar anúncio"
        else:
            continue
        closed += alert_adapter.resolve_pk(pk, actor=f"sistema: {why}")
    return closed


def _still_scheduled(rule) -> bool:
    from shopman.shop.models import Trigger

    return rule.is_active and rule.trigger == Trigger.SCHEDULE


__all__ = ["ALERT_TYPE", "REFUSED", "close_recovered", "occurrence_failed"]
