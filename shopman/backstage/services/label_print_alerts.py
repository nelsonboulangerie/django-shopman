"""Etiqueta de preparo que não saiu vira aviso no topo da Produção (#6340).

A DANFE e a Via Cozinha já avisam (``order_danfe``, ``kitchen_ticket_print``); a etiqueta só dizia no
diálogo, e com ele fechado ninguém sabia. Um aviso por pedido de impressão, achado pelo rastro técnico
(``label_request``); o botão abre o diálogo no trabalho que não saiu. Quem imprime é a pessoa, nunca o aviso.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from django.utils import timezone

from shopman.backstage.models import PrintJob

ALERT_TYPE = "production_labels_not_printed"
KINDS = (PrintJob.Kind.PRODUCTION_WEIGHING, PrintJob.Kind.PRODUCTION_PREPARATION)

_PROBLEMS = {
    PrintJob.Status.FAILED: "A impressão falhou. Confira a impressora, a bobina e a tampa.",
    PrintJob.Status.EXPIRED: "A impressora não buscou o papel. Confira se o computador dela está ligado.",
    PrintJob.Status.UNCERTAIN: "O computador da impressora parou no meio do envio. Confira o papel antes de reimprimir.",
}
#: O navegador ou o agente do dispositivo não respondeu: a tela fechou no meio, e o papel é incerto.
_SILENT = "O dispositivo não respondeu. Confira o papel antes de imprimir de novo."
#: Quanto a tela que está imprimindo tem para responder.
DEVICE_GRACE = timedelta(minutes=5)
_JOB_REF = re.compile(r"print_job=([0-9a-f-]{36});")


def job_ref(technical_detail: str) -> str:
    found = _JOB_REF.search(technical_detail or "")
    return found.group(1) if found else ""


def _problem(job: PrintJob) -> str:
    """O que houve com o papel, ou vazio: saiu, está a caminho, alguém já respondeu por ele ou o dia passou."""
    if job.confirmation or str(job.document["selected_date"]) < timezone.localdate().isoformat():
        return ""
    if job.transport == PrintJob.Transport.BROWSER and job.status in (PrintJob.Status.PREPARED, PrintJob.Status.EXPIRED):
        return _SILENT if job.updated_at <= timezone.now() - DEVICE_GRACE else ""
    return _PROBLEMS.get(job.status, "")


def on_job_changed(job: PrintJob) -> None:
    """O papel mudou de estado: abre o aviso do que não saiu, ou o fecha quando saiu ou alguém já cuida."""
    from shopman.backstage.services.print_jobs import current_job
    from shopman.shop.adapters import alert as alert_adapter
    from shopman.shop.services.observability import create_operator_alert

    current = current_job(job)
    series = (current.document.get("batch") or {}).get("series") or [current.series_ref]
    key = f"label_request={series[0]};"
    rows = alert_adapter.rows_with_detail(ALERT_TYPE, resolved_since=current.updated_at)
    told = {detail: pk for pk, _at, _end, detail in rows}
    opened = [pk for pk, _at, end, detail in rows if end is None and detail.startswith(key)]
    problem = _problem(current)
    if not problem:
        for pk in opened:
            alert_adapter.resolve_pk(pk, actor="etiquetas: saíram, foram mandadas de novo ou o dia passou")
        return
    state = "silent" if problem is _SILENT else current.status
    detail = f"{key} print_job={current.ref}; status={state};"
    if detail in told:  # já avisado; se alguém encerrou o aviso, a varredura não o reabre
        return
    message = _message(current, problem)
    for pk in opened:
        alert_adapter.revise(pk, message=message, technical_detail=detail, reopen=True)
    if not opened:
        create_operator_alert(
            type=ALERT_TYPE, severity="error", message=message, technical_detail=detail, stamp_dedupe=False
        )


def _message(job: PrintJob, problem: str) -> str:
    batch, count = job.document.get("batch"), job.label_count
    if batch:
        first = batch["first_label"]
        span = f"{first} a {first + count - 1}" if count > 1 else str(first)
        what = f"etiquetas {span} de {batch['label_total']}"
    else:
        what = f"{count} etiquetas" if count > 1 else "1 etiqueta"
    what += " de pesagem" if job.kind == PrintJob.Kind.PRODUCTION_WEIGHING else " de preparo"
    day = date.fromisoformat(str(job.document["selected_date"])).strftime("%d/%m")
    lead = "Não se sabe se saiu" if problem in (_SILENT, _PROBLEMS[PrintJob.Status.UNCERTAIN]) else "Não saiu"
    return f"{lead}: {what}, do dia {day}. Quem pediu: {job.requested_by_ref}. {problem}"


def sweep_stale_jobs() -> None:
    """O papel que ninguém buscou, que o agente pegou e calou, ou que a tela fechada deixou; e o aviso de dia passado."""
    from shopman.backstage.services.print_jobs import reconcile_job_state
    from shopman.shop.adapters import alert as alert_adapter

    labels = PrintJob.objects.filter(kind__in=KINDS).order_by("pk")
    for job in labels.filter(status__in=(PrintJob.Status.QUEUED, PrintJob.Status.LEASED)):
        on_job_changed(reconcile_job_state(job))
    silent = labels.filter(status=PrintJob.Status.PREPARED, transport=PrintJob.Transport.BROWSER)
    now = timezone.now()
    for job in silent.filter(updated_at__lte=now - DEVICE_GRACE, created_at__gt=now - timedelta(days=1)):
        on_job_changed(job)
    refs = [job_ref(detail) for _pk, _at, _end, detail in alert_adapter.rows_with_detail(ALERT_TYPE)]
    for job in labels.filter(ref__in=[ref for ref in refs if ref]):
        on_job_changed(job)
