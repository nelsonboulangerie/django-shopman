"""Carimba o expediente realmente praticado em cada dia.

O horário da loja é **configuração viva**: muda quando a casa decide mudar, e
feriados e férias coletivas entram e saem do calendário. Ler o horário de hoje
para interpretar um dia de três meses atrás reescreve o passado — a métrica de
ontem mudaria de valor porque alguém mexeu no cadastro hoje.

Por isso o expediente de cada dia é **congelado** no contexto do dia, e é ele
que serve de denominador para qualquer métrica de tempo ("quanto do expediente
o produto ficou sem poder ser vendido"). Dia sem carimbo fica **nulo**, não
zero: não sabemos, e uma proporção sem denominador conhecido não é calculada.

Carimbar é idempotente e só olha para trás: o dia de hoje ainda não terminou, e
carimbá-lo antes da hora congelaria um expediente que ainda vai acontecer.

Dia já carimbado **não se recarimba**: a troca da grade de horário (ou um
feriado cadastrado depois) vale daqui para frente e não muda o expediente de um
dia que já passou. Corrigir um dia passado de propósito (um fechamento por
imprevisto registrado depois, por exemplo) é ato explícito: ``force=True``, ou
``stamp_business_days --force`` no comando.
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta

from django.utils import timezone

logger = logging.getLogger(__name__)


def stamp_day(day: date, *, force: bool = False) -> dict:
    """Congela o expediente de ``day`` no contexto do dia. Idempotente.

    Se o dia já tem carimbo, devolve o que está congelado sem regravar, a menos
    que ``force`` peça a correção deliberada.
    """
    from shopman.backstage.models import DayContext

    if not force:
        stamped = _stamped_values(day)
        if stamped is not None:
            return stamped
    from shopman.shop.services.business_calendar import (
        _closed_dates,
        _load_shop,
        closed_date_for,
        selling_hours_for,
    )

    shop = _load_shop(None)
    closed, label, _ = closed_date_for(day, _closed_dates(shop)) if shop else (False, "", "")
    window = None if closed else selling_hours_for(day, shop=shop)

    if window is None:
        values = {
            "open_minutes": 0,
            "opens_at": None,
            "closes_at": None,
            "closed_reason": label or ("feriado ou férias" if closed else "sem expediente"),
        }
    else:
        opens_at, closes_at = window
        values = {
            "open_minutes": _minutes_between(opens_at, closes_at),
            "opens_at": opens_at,
            "closes_at": closes_at,
            "closed_reason": "",
        }

    context, _ = DayContext.objects.get_or_create(date=day)
    for field, value in values.items():
        setattr(context, field, value)
    context.sources = {**(context.sources or {}), "business_day": "calendario"}
    context.save()
    return values


def stamp_recent_days(*, days: int = 7, force: bool = False) -> int:
    """Carimba os últimos ``days`` dias fechados (nunca o de hoje).

    Roda no ciclo de manutenção: pega o dia que acabou e, de quebra, preenche
    lacunas recentes se o worker ficou parado. Dia já carimbado fica como está,
    salvo ``force``. Devolve quantos dias foram carimbados nesta chamada.
    """
    today = timezone.localdate()
    stamped = 0
    for offset in range(1, days + 1):
        day = today - timedelta(days=offset)
        if not force and _stamped_values(day) is not None:
            continue
        try:
            stamp_day(day, force=force)
            stamped += 1
        except Exception:
            logger.debug("stamp_day falhou", exc_info=True)
    return stamped


def open_minutes_for(day: date) -> int | None:
    """Minutos de expediente do dia, do carimbo. ``None`` = não sabemos."""
    from shopman.backstage.models import DayContext

    return (
        DayContext.objects.filter(date=day)
        .values_list("open_minutes", flat=True)
        .first()
    )


def _stamped_values(day: date) -> dict | None:
    """O expediente já congelado de ``day``, ou ``None`` se ainda não há carimbo."""
    from shopman.backstage.models import DayContext

    context = DayContext.objects.filter(date=day).first()
    if context is None or "business_day" not in (context.sources or {}):
        return None
    return {
        "open_minutes": context.open_minutes,
        "opens_at": context.opens_at,
        "closes_at": context.closes_at,
        "closed_reason": context.closed_reason,
    }


def _minutes_between(opens_at, closes_at) -> int:
    base = date(2000, 1, 1)
    delta = datetime.combine(base, closes_at) - datetime.combine(base, opens_at)
    return max(0, int(delta.total_seconds() // 60))
