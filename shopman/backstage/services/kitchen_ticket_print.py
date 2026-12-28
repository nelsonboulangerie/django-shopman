"""A Via Cozinha: o posto do KDS que não tem tela recebe os pedidos impressos.

Decisão do dono (26/09/2026): o posto de Lanches não tem tablet, tem uma
impressora térmica de rede (Epson TM-T20X, 48 colunas). Os itens roteados para
ele saem impressos sozinhos, e ligar isso é escolher a impressora no posto
(``KDSInstance.print_terminal``, no Admin das estações KDS). Posto sem
impressora escolhida continua sendo posto de tela, e nada aqui o toca.

## Um papel por ticket, pelo relay

O roteamento não muda: ``shop.services.kds.fire_lines`` cria um ``KDSTicket``
por posto por disparo, como sempre. Este módulo escuta o ``post_save`` do
ticket e, no commit, põe o papel na fila do relay (``PrintJob``, o mesmo das
etiquetas de produção e da DANFE da entrega) para o terminal do posto. O
agente daquele terminal busca o trabalho por HTTPS e o entrega à fila do
sistema operacional — para uma impressora de rede, a fila CUPS
``socket://IP:9100``.

O papel é composto aqui, no servidor, por ``receipt_escpos.kitchen_ticket`` a
partir da mesma projeção do card da tela. O agente é um cano.

## Três momentos imprimem

- **o ticket nasce** vivo (pedido novo, prato disparado da comanda): o papel
  do pedido;
- **o ticket nasce cancelado**: é o comprovante dos itens retirados de um
  ticket que continua vivo (``adapters.kds.unfire_session_lines``). Sai o papel
  CANCELADO só com eles;
- **o ticket vivo é cancelado** (pedido cancelado, comanda que desfez o
  disparo inteiro): sai o CANCELADO — mas só se o papel do pedido pode ter
  saído. Se o papel ainda está na fila, ele é cancelado na fila, e a cozinha
  não recebe nem um nem outro. Se nunca houve papel, não há o que desdizer.

## Idempotência

Cada papel tem uma série determinística por ticket (:func:`series_ref_for`,
``uuid5`` do id do ticket e do momento), e a série é única no banco com a via
1. O ``save`` que roda de novo, o ``on_commit`` duplicado ou o sinal que chega
duas vezes encontram a série e não imprimem outra vez.

## O tempo não vira papel velho

O trabalho vale :data:`AUTO_PRINT_WINDOW`, o mesmo prazo da DANFE da entrega:
um agente que volta de pane não pode imprimir a comanda de horas atrás, que
já foi resolvida de outro jeito (ou nunca vai ser).

## Quando não sai

Impressora do posto sem agente pareado, terminal desativado, agente que recusa
o papel ou que não o busca em :data:`RELAY_GRACE`: abre o alerta
``kitchen_print_failed`` (público pedidos — o posto não tem tela para vê-lo),
com o posto e o pedido no texto. Ele fecha sozinho quando o papel sai.

## A nota que muda depois da impressão

A estação com tela recebe a nota nova com som e Visto. Na que só tem impressora
sai sozinho um papel curto, NOTA NOVA, só com o pedido e a nota (decisão do dono,
28/12/2026), uma vez por nota: imprimir é o "Visto" da estação sem tela, e grava em
``KDSTicket.known_notes`` a nota que o papel leva (:func:`review_paper_notes`). A nota
do pedido sai no commit. A da comanda aberta sai da varredura
(:func:`sweep_new_notes`), depois de :data:`NOTE_SETTLE` sem mexer nela: o PDV grava
enquanto a pessoa digita, e meia nota não pode virar papel.

## O prato que muda de comanda

O papel na bancada segue dizendo a comanda de antes. O alerta pede a reimpressão
(:func:`review_moved_tickets`), que diz a comanda de agora e "Era a comanda Mesa 5".

## Reimprimir

O papel que não saiu, saiu manchado ou não se sabe se saiu volta pela mesma
série: :func:`reprint` põe na fila uma cópia nova (``copy_number`` seguinte,
marcada REIMPRESSÃO), para o mesmo terminal, pelo mesmo relay e com o mesmo
alerta. Repetir o gesto com uma cópia ainda na fila não dobra o papel. A
leitura do papel (:func:`paper_states`) segue a última cópia, que é a que está
na bancada.

## O que NÃO acontece ao imprimir

O status do ticket não muda. Decisão do dono (26/09/2026): imprimir não dá
baixa. Quem conclui o ticket da estação sem tela é a **Saída** (o "Pronto" do
chip da estação no card do pedido), o **PDV** (o card do ticket, aberto pela
linha que foi para a cozinha) ou o **leitor de código** da bancada, que lê o
QR impresso no papel (:func:`ticket_code`). O ponto
``KDSInstance.config["on_print"]`` (:data:`ON_PRINT_CONFIG_KEY`) continua com
um único valor, :data:`ON_PRINT_KEEP`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from shopman.utils.formatting import format_clock

logger = logging.getLogger(__name__)

#: O mesmo prazo da DANFE automática (``order_danfe.AUTO_PRINT_WINDOW``): depois
#: dele, o papel na fila expira em vez de sair.
AUTO_PRINT_WINDOW = timedelta(minutes=10)

#: O agente busca trabalho a cada 2 s. Papel parado na fila além disto é
#: impressora que não está respondendo, e vira alerta. Um minuto é trinta
#: buscas perdidas: folga larga para a fila de outros papéis, e curto o bastante
#: para o lanche não esperar. A varredura roda a cada 30 s
#: (``maintenance_worker.FAST_COMMANDS``): o alerta sai entre 60 e 90 s.
RELAY_GRACE = timedelta(minutes=1)

#: O alerta do papel que não saiu (``OperatorAlert``, público pedidos).
ALERT_TYPE = "kitchen_print_failed"

#: O que acontece com o ticket quando o papel sai. Decidido pelo dono
#: (26/09/2026): nada — imprimir não dá baixa; quem conclui é a Saída, o PDV ou
#: o leitor de código. O único valor é :data:`ON_PRINT_KEEP`.
ON_PRINT_CONFIG_KEY = "on_print"
ON_PRINT_KEEP = "keep"

#: Quanto a comanda aberta fica parada antes de a nota dela virar papel.
NOTE_SETTLE = timedelta(seconds=10)

#: Os papéis possíveis de um ticket. ``note``: uma cópia da série por nota nova.
MOMENT_FIRED = "fired"
MOMENT_CANCELLED = "cancelled"
MOMENT_NOTE = "note"

#: O ticket que ainda está na estação.
_OPEN = ("pending", "in_progress")

#: Estados em que o papel pode ter saído. Recusado, expirado ou cancelado na
#: fila nunca virou papel — e aí não há CANCELADO a mandar.
_PAPER_STATES = frozenset({"leased", "spooled", "awaiting_confirmation", "confirmed", "uncertain"})

_SERIES_NAMESPACE = uuid.UUID("5c0b7c9e-7a51-4c8e-9f0e-6b1f2e7c4a10")


def series_ref_for(ticket_pk: int, *, moment: str) -> uuid.UUID:
    """A série do papel deste ticket neste momento: a mesma em toda chamada."""
    return uuid.uuid5(_SERIES_NAMESPACE, f"kds-ticket:{int(ticket_pk)}:{moment}")


def on_print_behavior(instance) -> str:
    """O que a estação faz com o ticket ao imprimir: sempre :data:`ON_PRINT_KEEP`."""
    config = instance.config if isinstance(instance.config, dict) else {}
    value = str(config.get(ON_PRINT_CONFIG_KEY) or ON_PRINT_KEEP)
    if value != ON_PRINT_KEEP:
        logger.warning(
            "kitchen_ticket_print.on_print_unknown",
            extra={"kds_instance": instance.ref, "on_print": value},
        )
    return ON_PRINT_KEEP


# ── O código do papel: o leitor da bancada dá o pronto ────────────────
#
# A Via Cozinha imprime um QR com o código do ticket; o leitor de código no PC
# do PDV (modo teclado, HID) "digita" esse código e o balcão conclui o ticket
# (decisão do dono, 26/09/2026). O código não pode ser o pk puro: qualquer um
# que digitasse "KT-1235" concluiria o lanche do vizinho. Vai o pk E uma
# assinatura (HMAC com a SECRET_KEY) — adivinhar a assinatura de um ticket
# alheio é inviável.
#
# O alfabeto é o que um leitor em modo teclado entrega igual em qualquer
# leiaute (US ou ABNT2): letras, dígitos e o hífen. Nada de barra, dois
# pontos ou acento, que mudam de tecla entre leiautes.

TICKET_CODE_PREFIX = "KT-"
_TICKET_CODE_SIG_LEN = 10
_TICKET_CODE_SALT = "shopman.backstage.kitchen_ticket_code"


def _ticket_code_signature(ticket_pk: int) -> str:
    import base64

    from django.utils.crypto import salted_hmac

    digest = salted_hmac(_TICKET_CODE_SALT, f"kds-ticket:{int(ticket_pk)}", algorithm="sha256").digest()
    return base64.b32encode(digest).decode("ascii")[:_TICKET_CODE_SIG_LEN]


def ticket_code(ticket_pk: int) -> str:
    """O código impresso no QR da Via Cozinha: ``KT-<pk>-<assinatura>``."""
    return f"{TICKET_CODE_PREFIX}{int(ticket_pk)}-{_ticket_code_signature(ticket_pk)}"


def ticket_pk_from_code(code: str) -> int | None:
    """O ticket de um código lido; ``None`` para código que não é desta casa.

    Aceita minúsculas (leitor com Caps Lock trocado) e espaço nas pontas. A
    assinatura é comparada em tempo constante.
    """
    import re

    from django.utils.crypto import constant_time_compare

    pattern = r"KT-(\d{1,12})-([A-Z2-7]{" + str(_TICKET_CODE_SIG_LEN) + "})"
    match = re.fullmatch(pattern, str(code or "").strip().upper())
    if match is None:
        return None
    pk = int(match.group(1))
    if not constant_time_compare(match.group(2), _ticket_code_signature(pk)):
        return None
    return pk


# ── O que a Saída lê do papel ─────────────────────────────────────────


@dataclass(frozen=True)
class PaperState:
    """Em que pé está o papel de um ticket, na voz de quem está na Saída."""

    #: "impresso às 10:42" · "na fila da impressora" · "não imprimiu" ·
    #: "não se sabe se imprimiu"
    label: str
    #: O papel não saiu, ou não se sabe se saiu, e não vai sair sozinho: a
    #: estação precisa ser avisada.
    failed: bool = False
    #: O agente pegou o papel e caiu antes de responder: pode ter saído ou não.
    #: Quem está no balcão confere na bancada antes de mandar outro.
    uncertain: bool = False


#: Só o que o agente confirmou entregar à impressora vira "impresso".
_PRINTED_STATES = frozenset({"spooled", "awaiting_confirmation", "confirmed"})


def paper_states(ticket_pks) -> dict[int, PaperState]:
    """O papel do pedido (momento ``fired``) de cada ticket, quando houve papel.

    Com reimpressão, vale a última cópia: é ela que está a caminho da bancada.

    Ticket sem ``PrintJob`` fica de fora: a estação ganhou a impressora depois
    do disparo, ou o pedido era de teste. A hora do "impresso" é a da resposta
    do agente (``updated_at`` ao chegar num estado de papel) — a mais próxima
    da hora em que a folha caiu na bancada.

    O estado é o que o relógio já decidiu (``print_jobs.read_job_state``): o
    papel que o agente pegou e não respondeu no prazo do lease é incerto, e o
    que venceu na fila não imprimiu, mesmo antes de a manutenção gravar isso. Só o papel que o agente confirmou é
    "impresso"; o incerto nunca se passa por ele.
    """
    from shopman.backstage.models import PrintJob
    from shopman.backstage.services.print_jobs import read_job_state

    pks = [int(pk) for pk in ticket_pks]
    if not pks:
        return {}
    by_series = {series_ref_for(pk, moment=MOMENT_FIRED): pk for pk in pks}
    out: dict[int, PaperState] = {}
    # Em ordem de cópia: a última (a reimpressão, quando houve) é a que vale.
    for job in (
        PrintJob.objects.filter(series_ref__in=list(by_series))
        .only("series_ref", "copy_number", "status", "updated_at", "confirmed_at", "expires_at")
        .order_by("copy_number")
    ):
        pk = by_series.get(job.series_ref)
        if pk is None:
            continue
        job = read_job_state(job)
        if job.status in _PRINTED_STATES:
            when = job.confirmed_at or job.updated_at
            out[pk] = PaperState(label=f"impresso às {format_clock(when)}")
        elif job.status in {PrintJob.Status.QUEUED, PrintJob.Status.LEASED}:
            out[pk] = PaperState(label="na fila da impressora")
        elif job.status == PrintJob.Status.UNCERTAIN:
            out[pk] = PaperState(label="não se sabe se imprimiu", failed=True, uncertain=True)
        elif job.status in {PrintJob.Status.FAILED, PrintJob.Status.EXPIRED}:
            out[pk] = PaperState(label="não imprimiu", failed=True)
    return out


# ── O gatilho ─────────────────────────────────────────────────────────


def on_ticket_saved(sender, instance, created=False, update_fields=None, raw=False, **kwargs) -> None:
    """``post_save`` do ``KDSTicket``: ticket novo, ou ticket que virou cancelado."""
    if raw:
        return
    if instance.status == "done" and not created and (update_fields is None or "status" in update_fields):
        # O ticket saiu da estação: o alerta do papel dele perde a causa.
        ticket_pk = instance.pk
        transaction.on_commit(lambda: _resolve_alert(ticket_pk), robust=True)
        return
    becoming_cancelled = (
        not created
        and instance.status == "cancelled"
        and (update_fields is None or "status" in update_fields)
    )
    if not (created or becoming_cancelled):
        return
    # Posto sem impressora: nem agenda o trabalho. A pergunta é barata e evita
    # um on_commit por ticket em todo posto de tela.
    if not _station_prints(instance.kds_instance_id):
        return
    ticket_pk = instance.pk
    transaction.on_commit(lambda: _enqueue_safely(ticket_pk, created=created))


#: Fatos do pedido que podem trocar a nota que o papel já levou.
#: ``created``: a comanda paga vira pedido, com a nota escrita no fechamento.
_NOTE_EVENTS = frozenset({"kitchen_note_changed", "order_edited", "created"})


def on_order_event(sender, instance, created=False, raw=False, **kwargs) -> None:
    """``post_save`` do ``OrderEvent``: a nota do pedido pode ter mudado."""
    if created and not raw and instance.type in _NOTE_EVENTS:
        session_key = instance.order.session_key
        transaction.on_commit(lambda: review_paper_notes(session_key), robust=True)


def _open_paper_tickets():
    from shopman.backstage.models import KDSTicket

    return KDSTicket.objects.filter(status__in=_OPEN, kds_instance__print_terminal__isnull=False)


def review_paper_notes(session_key: str) -> int:
    """Imprime a nota nova de cada ticket aberto da venda. Devolve quantos papéis saíram."""
    if not session_key:
        return 0
    printed = 0
    for ticket in _open_paper_tickets().filter(session_key=session_key).select_related("kds_instance"):
        if not ticket.notes_changed():
            _settle(ticket)
            continue
        try:
            printed += _print_new_note(ticket.pk) is not None
        except Exception:
            logger.exception("kitchen_ticket_print.note_failed", extra={"ticket_pk": ticket.pk})
            _alert_stale_paper(ticket, _OLD_NOTE)
    return printed


def sweep_new_notes(*, now=None) -> int:
    """A nota nova que ainda não virou papel: a da comanda aberta e a que o commit não imprimiu."""
    from shopman.orderman.models import Session

    now = now or timezone.now()
    waiting = set(
        _open_paper_tickets().exclude(known_notes=None).order_by().values_list("session_key", flat=True).distinct()
    )
    being_edited = Session.objects.filter(session_key__in=waiting, state="open", updated_at__gt=now - NOTE_SETTLE)
    waiting -= set(being_edited.values_list("session_key", flat=True))
    return sum(review_paper_notes(session_key) for session_key in sorted(waiting))


def _print_new_note(ticket_pk: int):
    """Põe na fila o papel da nota nova, uma vez por nota. Devolve o ``PrintJob`` ou ``None``."""
    from shopman.backstage.models import KDSTicket, PrintJob
    from shopman.backstage.projections.kds import current_display_ref_and_notes

    with transaction.atomic():
        ticket = (
            KDSTicket.objects.select_for_update(of=("self",))
            .select_related("kds_instance", "kds_instance__print_terminal")
            .filter(pk=ticket_pk, status__in=_OPEN)
            .first()
        )
        # Relido com a trava: outro processo pode ter acabado de imprimir esta nota.
        if ticket is None or not ticket.notes_changed() or _is_test_order(ticket):
            return None
        terminal = ticket.kds_instance.print_terminal
        if terminal is None:
            return None
        paper = paper_states([ticket.pk]).get(ticket.pk)
        if paper is not None and paper.failed and not paper.uncertain:
            # O papel do pedido não saiu: o alerta dele já pede a reimpressão, que leva a nota.
            return None
        problem = _printer_problem(ticket.kds_instance, terminal)
        if not problem:
            series_ref = series_ref_for(ticket.pk, moment=MOMENT_NOTE)
            last = PrintJob.objects.filter(series_ref=series_ref).order_by("-copy_number").first()
            job = _create_job(
                ticket,
                terminal,
                moment=MOMENT_NOTE,
                series_ref=series_ref,
                copy_number=(last.copy_number + 1) if last is not None else 1,
            )
            if job is not None:
                _ref, ticket.known_notes = current_display_ref_and_notes(ticket.session_key)
                ticket.save(update_fields=["known_notes"])
            return job
    _alert_stale_paper(ticket, f"{_OLD_NOTE} {problem}")
    return None


def review_moved_tickets(ticket_pks) -> None:
    """O prato mudou de comanda: o papel na bancada ainda diz a de antes."""
    for ticket in _open_paper_tickets().filter(pk__in=list(ticket_pks)).select_related("kds_instance"):
        if not _is_test_order(ticket):
            _alert_moved(ticket)


def _station_prints(kds_instance_id) -> bool:
    from shopman.backstage.models import KDSInstance

    return KDSInstance.objects.filter(pk=kds_instance_id, print_terminal__isnull=False).exists()


def _enqueue_safely(ticket_pk: int, *, created: bool) -> None:
    try:
        enqueue(ticket_pk, created=created)
    except Exception:
        # O pedido e o disparo já aconteceram e não se desfazem por causa do
        # papel. O alerta é o aviso; o log guarda o porquê.
        logger.exception("kitchen_ticket_print.enqueue_failed", extra={"ticket_pk": ticket_pk})
        _alert_not_printed(ticket_pk, "O papel não pôde ser composto. Confira a estação no gestor.")


# ── O trabalho ────────────────────────────────────────────────────────


def enqueue(ticket_pk: int, *, created: bool = True):
    """Põe na fila o papel devido a este ticket, uma vez. Devolve o ``PrintJob`` ou ``None``."""
    from shopman.backstage.models import KDSTicket, PrintJob

    problem = ""
    with transaction.atomic():
        # ``of=("self",)``: a trava é do ticket (uma via por momento). O
        # ``print_terminal`` da estação é FK anulável, e o PostgreSQL recusa
        # ``FOR UPDATE`` no lado anulável do OUTER JOIN que o ``select_related``
        # monta; sem isto a Via Cozinha caía no alpha (mesma classe do #1640).
        ticket = (
            KDSTicket.objects.select_for_update(of=("self",))
            .select_related("kds_instance", "kds_instance__print_terminal")
            .filter(pk=ticket_pk)
            .first()
        )
        if ticket is None:
            return None
        station = ticket.kds_instance
        terminal = station.print_terminal
        if terminal is None:
            return None
        on_print_behavior(station)

        if ticket.status == "cancelled":
            moment = MOMENT_CANCELLED
            if not created:
                # Nenhuma cópia do papel do pedido ainda na fila sai depois do
                # cancelamento (a reimpressão incluída).
                _cancel_waiting(ticket.pk)
                if not _paper_may_exist_for(ticket):
                    # O papel do pedido nunca saiu: não há o que desdizer na
                    # bancada, e o alerta do papel que não saiu perde a causa.
                    _resolve_alert(ticket.pk)
                    return None
        else:
            moment = MOMENT_FIRED
            if _is_test_order(ticket):
                # Pedido de teste da homologação não vira trabalho na cozinha
                # (``kds.dispatch`` já o suprime; isto cobre o ticket que chegou
                # por outro caminho).
                return None

        series_ref = series_ref_for(ticket.pk, moment=moment)
        if PrintJob.objects.filter(series_ref=series_ref).exists():
            return None

        problem = _printer_problem(station, terminal)
        if not problem:
            return _create_job(ticket, terminal, moment=moment, series_ref=series_ref)
    _alert_not_printed(ticket_pk, problem)
    return None


def _printer_problem(station, terminal) -> str:
    """Por que a impressora da estação não recebe papel agora; vazio quando recebe."""
    from shopman.backstage.services.print_jobs import _destination_health

    label = _terminal_label(terminal)
    if not terminal.is_active:
        return (
            f"A impressora da estação {station.name} ({label}) está com o terminal desativado. "
            "No gestor, em Terminais do PDV, ative o terminal."
        )
    if not _destination_health(terminal).available:
        return (
            f"A impressora da estação {station.name} ({label}) não tem o agente de impressão "
            "pareado. No gestor, em Terminais do PDV, emita a credencial do agente."
        )
    return ""


def screen_station_refusal(station) -> str:
    """A recusa do "Reimprimir" na estação de tela: ela não tem papel."""
    return f"{station.name} tem tela: o pedido aparece lá, sem papel para reimprimir."


def reprint(ticket_pk: int, *, actor: str):
    """Manda de novo o papel do pedido deste ticket. Devolve ``(PrintJob, saiu_agora)``.

    Só ticket aberto (na fila ou em preparo) de estação com impressora: o pedido
    que já saiu da cozinha, ou foi cancelado, não volta à bancada. Uma cópia
    ainda na fila (ou que o agente acabou de pegar) é devolvida sem outra:
    repetir o gesto não dobra o papel. Recusa com o porquê e o que fazer
    (``KDSError``) quando a impressora não pode receber.
    """
    from shopman.backstage.models import KDSTicket, PrintJob
    from shopman.backstage.projections.kds import current_display_ref_and_notes
    from shopman.backstage.services.exceptions import KDSError, KDSTicketNotFound
    from shopman.backstage.services.print_jobs import reconcile_job_state

    with transaction.atomic():
        ticket = (
            KDSTicket.objects.select_for_update(of=("self",))
            .select_related("kds_instance", "kds_instance__print_terminal")
            .filter(pk=ticket_pk)
            .first()
        )
        if ticket is None:
            raise KDSTicketNotFound("Ticket não encontrado.")
        station = ticket.kds_instance
        terminal = station.print_terminal
        if terminal is None:
            raise KDSError(screen_station_refusal(station))
        if ticket.status not in ("pending", "in_progress"):
            raise KDSError(f"Este pedido já saiu de {station.name}: não há papel para reimprimir.")
        if _is_test_order(ticket):
            raise KDSError("Pedido de teste não vai para a cozinha: não há papel para reimprimir.")
        problem = _printer_problem(station, terminal)
        if problem:
            raise KDSError(problem)
        series_ref = series_ref_for(ticket.pk, moment=MOMENT_FIRED)
        jobs = PrintJob.objects.filter(series_ref=series_ref).order_by("-copy_number")
        last = jobs.first()
        # ``reconcile``, não ``read``: o veredito da cópia anterior (vencida na fila,
        # ou incerta) fica gravado agora, e o sweep não a reabre como alerta
        # depois de a cópia nova já ter saído.
        if last is not None and reconcile_job_state(last).status in {PrintJob.Status.QUEUED, PrintJob.Status.LEASED}:
            return last, False
        job = _create_job(
            ticket,
            terminal,
            moment=MOMENT_FIRED,
            series_ref=series_ref,
            copy_number=(last.copy_number + 1) if last is not None else 1,
            reprint_of=last,
            requested_by_ref=actor,
        )
        if job is None:
            raise KDSError("Outro pedido de reimpressão chegou junto. Confira a impressora antes de tentar de novo.")
        # A cópia leva o nome e a nota de agora: são eles que a estação passa a conhecer.
        ref, notes = current_display_ref_and_notes(ticket.session_key)
        if notes is not None and (ticket.known_ref, ticket.known_notes) != (ref[:150], notes):
            ticket.known_ref, ticket.known_notes = ref[:150], notes
            ticket.save(update_fields=["known_ref", "known_notes"])
        return job, True


def _paper_may_exist_for(ticket) -> bool:
    from shopman.backstage.models import PrintJob

    return PrintJob.objects.filter(
        series_ref=series_ref_for(ticket.pk, moment=MOMENT_FIRED),
        status__in=_PAPER_STATES,
    ).exists()


def _cancel_waiting(ticket_pk: int) -> None:
    """O papel do pedido e o da nota ainda na fila não saem mais: o ticket foi cancelado."""
    from shopman.backstage.models import PrintJob

    PrintJob.objects.filter(
        series_ref__in=[series_ref_for(ticket_pk, moment=moment) for moment in (MOMENT_FIRED, MOMENT_NOTE)],
        status=PrintJob.Status.QUEUED,
    ).update(status=PrintJob.Status.CANCELLED, updated_at=timezone.now())


def _create_job(
    ticket,
    terminal,
    *,
    moment: str,
    series_ref: uuid.UUID,
    copy_number: int = 1,
    reprint_of=None,
    requested_by_ref: str = "sistema",
):
    from shopman.backstage.models import PrintJob
    from shopman.backstage.services.receipt_escpos import kitchen_new_note, kitchen_ticket

    is_reprint = reprint_of is not None
    is_note = moment == MOMENT_NOTE
    payload = kitchen_new_note(ticket) if is_note else kitchen_ticket(ticket, reprint=is_reprint)
    order_ref = _order_ref(ticket)
    document = {
        "purpose": "kitchen_ticket",
        "kds_ticket": ticket.pk,
        "kds_instance": ticket.kds_instance.ref,
        "session_key": ticket.session_key,
        "moment": moment,
        "items": [] if is_note else ticket.items or [],
        "reprint": is_reprint,
    }
    document_bytes = json.dumps(document, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    try:
        with transaction.atomic():
            return PrintJob.objects.create(
                kind=PrintJob.Kind.KITCHEN_TICKET,
                transport=PrintJob.Transport.RELAY,
                status=PrintJob.Status.QUEUED,
                target_terminal=terminal,
                requested_by=None,
                requested_by_ref=str(requested_by_ref or "sistema")[:150],
                requested_station_ref=ticket.kds_instance.ref[:80],
                source_revision=f"kds_ticket:{ticket.pk}:{moment}"[:256],
                document=document,
                document_sha256=hashlib.sha256(document_bytes).hexdigest(),
                payload=payload,
                payload_sha256=hashlib.sha256(payload).hexdigest(),
                payload_size=len(payload),
                label_count=1,
                order_ref=order_ref,
                series_ref=series_ref,
                copy_number=copy_number,
                reprint_of=reprint_of,
                expires_at=timezone.now() + AUTO_PRINT_WINDOW,
            )
    except IntegrityError:
        # silêncio-deliberado: corrida com outro disparo do mesmo papel; a série única segurou
        return None


def _is_test_order(ticket) -> bool:
    from shopman.backstage.projections.kds import _resolve_ticket_source
    from shopman.shop.services.order_helpers import is_test_order

    source = _resolve_ticket_source(ticket)
    return source is not None and is_test_order(source)


def _order_ref(ticket) -> str:
    """O pedido dono do papel, quando ele já existe (a comanda aberta ainda não tem)."""
    from shopman.orderman.models import Order

    if not ticket.session_key:
        return ""
    return str(
        Order.objects.filter(session_key=ticket.session_key).order_by("-id").values_list("ref", flat=True).first()
        or ""
    )


def _terminal_label(terminal) -> str:
    return str(getattr(terminal, "label", "") or getattr(terminal, "ref", ""))


# ── Depois que a impressora responde ──────────────────────────────────


def _ticket_pk_of(job) -> int | None:
    document = job.document if isinstance(job.document, dict) else {}
    try:
        return int(document.get("kds_ticket"))
    except (TypeError, ValueError):
        # silêncio-deliberado: trabalho sem ticket da cozinha não é deste fluxo
        return None


def on_job_changed(job) -> None:
    """O agente respondeu: papel saiu fecha o alerta; recusa ou incerteza o abre."""
    from shopman.backstage.models import PrintJob

    if job.kind != PrintJob.Kind.KITCHEN_TICKET:
        return
    ticket_pk = _ticket_pk_of(job)
    if ticket_pk is None:
        return
    if job.status in {PrintJob.Status.SPOOLED, PrintJob.Status.AWAITING_CONFIRMATION, PrintJob.Status.CONFIRMED}:
        _paper_arrived(ticket_pk)
    elif job.status == PrintJob.Status.FAILED:
        _alert_not_printed(ticket_pk, "A impressora recusou o papel. Confira a bobina e a fila do agente.")
    elif job.status == PrintJob.Status.UNCERTAIN:
        _alert_not_printed(ticket_pk, _UNCERTAIN_PROBLEM, uncertain=True)


#: O porquê do papel incerto, na voz do alerta.
_UNCERTAIN_PROBLEM = "O agente da impressora pegou o papel e parou antes de responder."


def sweep_stale_jobs(*, now=None) -> int:
    """Papel que a impressora do posto não buscou vira alerta.

    Roda no ``maintenance_worker``: reconcilia filas vencidas (viram
    "expirado") e leases vencidos (viram "incerto") e alerta cada ticket cujo
    papel não saiu. O dedupe do alerta segura a repetição.
    """
    from shopman.backstage.models import PrintJob
    from shopman.backstage.services.print_jobs import reconcile_job_state

    now = now or timezone.now()
    alerted = 0
    stale = PrintJob.objects.filter(
        kind=PrintJob.Kind.KITCHEN_TICKET,
        status__in=(PrintJob.Status.QUEUED, PrintJob.Status.LEASED),
        created_at__lte=now - RELAY_GRACE,
    ).order_by("pk")
    for job in stale:
        job = reconcile_job_state(job)
        ticket_pk = _ticket_pk_of(job)
        if ticket_pk is None:
            continue
        if job.status in {PrintJob.Status.QUEUED, PrintJob.Status.EXPIRED}:
            _alert_not_printed(
                ticket_pk,
                "A impressora da estação não buscou o papel. Confira se o computador do agente está ligado.",
            )
            alerted += 1
        elif job.status == PrintJob.Status.UNCERTAIN:
            _alert_not_printed(ticket_pk, _UNCERTAIN_PROBLEM, uncertain=True)
            alerted += 1
    return alerted


def _alert_marker(ticket_pk: int) -> str:
    # O marcador aparece no texto: é por ele que o dedupe e a resolução acham o
    # alerta — a comanda aberta ainda não tem pedido para servir de chave.
    # Termina em ":" para "#1" não casar com "#12".
    return f"Via Cozinha #{int(ticket_pk)}:"


#: O que resolve, no fim de todo alerta do papel: mandar de novo (o "Reimprimir"
#: do card do ticket no PDV, ou da estação no cartão do pedido no Gestor) ou ir
#: até a bancada.
_ALERT_ACTION = "Reimprima pelo PDV ou pelo cartão do pedido, ou avise a bancada."


def _paper_arrived(ticket_pk: int) -> None:
    """Um papel saiu: fecha o alerta, se nada mais falta na bancada."""
    from shopman.backstage.models import KDSTicket

    ticket = KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()
    if ticket is None or ticket.status not in _OPEN:
        _resolve_alert(ticket_pk)
    else:
        _settle(ticket)


def _printed_paper(ticket_pk: int):
    """A última cópia do papel do pedido, se a impressora a recebeu."""
    from shopman.backstage.models import PrintJob
    from shopman.backstage.services.print_jobs import read_job_state

    jobs = PrintJob.objects.defer("payload").filter(series_ref=series_ref_for(ticket_pk, moment=MOMENT_FIRED))
    last = jobs.order_by("-copy_number").first()
    return last if last is not None and read_job_state(last).status in _PRINTED_STATES else None


def _settle(ticket) -> None:
    """Fecha o alerta do ticket aberto quando a bancada tem o papel certo; com o nome antigo, o abre."""
    from shopman.backstage.models import PrintJob
    from shopman.backstage.services.print_jobs import read_job_state

    paper = _printed_paper(ticket.pk)
    if paper is None:
        return
    if paper.document.get("session_key") != ticket.session_key:
        _alert_moved(ticket)
        return
    # A reimpressão leva a nota: só conta o papel de nota pedido depois dela.
    notes = PrintJob.objects.defer("payload").filter(
        series_ref=series_ref_for(ticket.pk, moment=MOMENT_NOTE), pk__gt=paper.pk,
    )
    if all(read_job_state(note).status in _PRINTED_STATES for note in notes):
        _resolve_alert(ticket.pk)


def _paper_subject(ticket, order_ref: str) -> str:
    """O dono do papel pelo nome que o balcão usa: "do pedido WEB-1012", "da comanda Mesa 5"."""
    from shopman.backstage.projections.kds import current_display_ref_and_notes

    if order_ref:
        return f"do pedido {order_ref}"
    tab, _notes = current_display_ref_and_notes(ticket.session_key)
    # Comanda descartada: sem origem aberta, vale o nome que a Cozinha guardou no envio.
    return f"da comanda {tab or ticket.known_ref or ticket.session_key}"


#: O papel na bancada ficou para trás, na voz do alerta. O texto não repete a nota: ela pode
#: mudar de novo com o alerta aberto, e a vencida seria lida como a certa.
_OLD_NOTE = "está com a nota antiga: ela mudou depois da impressão."


def _alert_moved(ticket) -> None:
    before = f"diz {ticket.known_ref}" if ticket.known_ref else "diz a comanda de antes"
    _alert_stale_paper(ticket, f"ainda {before}: o prato mudou de comanda.")


def _alert_stale_paper(ticket, what: str) -> None:
    """O papel na bancada não diz mais a verdade, e a reimpressão conserta."""
    from shopman.shop.services.observability import create_operator_alert

    order_ref = _order_ref(ticket)
    marker = _alert_marker(ticket.pk)
    create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        order_ref=order_ref,
        dedupe_key=marker,
        message=(
            f"{marker} O papel {_paper_subject(ticket, order_ref)} na estação {ticket.kds_instance.name} "
            f"{what} {_ALERT_ACTION}"
        ),
    )


def _alert_not_printed(ticket_pk: int, problem: str, *, uncertain: bool = False) -> None:
    """Abre (ou mantém) o alerta do papel da estação.

    ``uncertain``: o papel pode ter saído. O alerta diz que não se sabe, nunca
    que não saiu: quem lê confere na bancada antes de agir.
    """
    from shopman.backstage.models import KDSTicket
    from shopman.shop.services.observability import create_operator_alert

    ticket = KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()
    if ticket is None:
        return
    order_ref = _order_ref(ticket)
    marker = _alert_marker(ticket_pk)
    # "o papel do pedido WEB-1012" · "o papel CANCELADO da comanda Mesa 5"
    if ticket.status == "cancelled":
        paper = "o papel CANCELADO"
    else:
        # Com o papel do pedido já impresso, o que falta na bancada é o da nota.
        paper = "o papel" if _printed_paper(ticket_pk) is None else "o papel da nota nova"
    subject = _paper_subject(ticket, order_ref)
    station = ticket.kds_instance.name
    if uncertain:
        headline = f"Não se sabe se {paper} {subject} saiu na impressora da estação {station}."
    else:
        headline = f"{paper[0].upper()}{paper[1:]} {subject} não saiu na impressora da estação {station}."
    # O papel CANCELADO não se reimprime (o ticket já saiu da estação): só a bancada resolve.
    action = "Avise a bancada." if ticket.status == "cancelled" else _ALERT_ACTION
    create_operator_alert(
        type=ALERT_TYPE,
        severity="warning",
        order_ref=order_ref,
        dedupe_key=marker,
        message=(f"{marker} {headline} {problem} {action}").replace("  ", " "),
    )


def _resolve_alert(ticket_pk: int) -> None:
    from shopman.shop.adapters import alert as alert_adapter

    alert_adapter.resolve_matching(ALERT_TYPE, message_contains=_alert_marker(ticket_pk), actor="Via Cozinha impressa")
