"""Backstage KDS mutation facade."""

from __future__ import annotations

from shopman.backstage.services.exceptions import (
    KDSError,
    KDSInstanceNotFound,
    KDSOrderNotFound,
    KDSTicketNotFound,
)
from shopman.shop.services import kds as kds_core

OPEN_STATUSES = ("pending", "in_progress")


def _get_ticket(ticket_pk: int):
    from shopman.backstage.models import KDSTicket

    ticket = KDSTicket.objects.filter(pk=ticket_pk).first()
    if ticket is None:
        raise KDSTicketNotFound("Ticket não encontrado.")
    return ticket


def _ensure_ticket_due(ticket) -> None:
    try:
        kds_core.ensure_ticket_due(ticket)
    except kds_core.FutureWorkBlocked as exc:
        raise KDSError(str(exc)) from exc


def _refuse_stale_touch(ticket) -> None:
    """O card já foi para outro estado, por outro dispositivo ou por cancelamento.

    Diz o que houve e o que fazer. A ciência só é gesto na estação COM tela: na de
    papel, o aviso é a via CANCELADO, e a recusa não manda tocar num botão que não há.
    """
    ticket.refresh_from_db()
    if ticket.status == "cancelled":
        message = f"Este pedido foi cancelado em {ticket.kds_instance.name}: não prepare."
        if not ticket.kds_instance.print_terminal_id and ticket.acknowledged_at is None:
            message += " Toque em Recebi o cancelamento."
        raise KDSError(message)
    if ticket.status == "done":
        raise KDSError(
            "Este pedido já foi marcado Pronto nesta estação. "
            "Se ainda falta algo, toque em Reabrir no Histórico de hoje."
        )
    raise KDSError("Este pedido mudou em outra tela. Confira o cartão e toque de novo.")


def start_ticket(*, ticket_pk: int, actor: str):
    """Põe o ticket em preparo. Replay (dois tablets no mesmo card) é sucesso."""
    ticket = _get_ticket(ticket_pk)
    _ensure_ticket_due(ticket)
    try:
        started = kds_core.start_ticket(ticket, actor=actor)
    except kds_core.FutureWorkBlocked as exc:
        raise KDSError(str(exc)) from exc
    if not started:
        _refuse_stale_touch(ticket)
    ticket.refresh_from_db()
    return ticket


def mark_ticket_done(*, ticket_pk: int, actor: str):
    ticket = _get_ticket(ticket_pk)
    _ensure_ticket_due(ticket)
    if ticket.status == "done":
        # Replay (duas estações bumpando o mesmo ticket) = sucesso no-op,
        # mesma semântica do replay da Saída.
        return ticket
    try:
        completed = kds_core.complete_ticket(ticket, actor=actor)
    except (kds_core.TicketCompletionBlocked, kds_core.FutureWorkBlocked) as exc:
        # Gate do lifecycle (pagamento não capturado, pedido não confirmado):
        # a razão real chega ao operador — não é "ticket não está aberto".
        raise KDSError(str(exc)) from exc
    ticket.refresh_from_db()
    if not completed and ticket.status != "done":
        _refuse_stale_touch(ticket)
    # Concluído aqui, ou por outro dispositivo entre a leitura e o lock (dois
    # Pronto no mesmo instante): o estado pedido é o estado do ticket, sucesso.
    return ticket


def recall_ticket(*, ticket_pk: int, actor: str):
    ticket = _get_ticket(ticket_pk)
    _ensure_ticket_due(ticket)
    try:
        reopened = kds_core.reopen_ticket(ticket, actor=actor)
    except (kds_core.FutureWorkBlocked, kds_core.TicketRecallBlocked) as exc:
        raise KDSError(str(exc)) from exc
    ticket.refresh_from_db()
    # Reabrir tocado em dois dispositivos: o Pronto já foi desfeito (``reopenings``), que
    # é o pedido deste toque. É sucesso, como no Pronto. Esta porta é também a do Gestor,
    # então a recusa não cita gesto da tela da Cozinha.
    if not reopened and not (ticket.status == "in_progress" and ticket.reopenings):
        if ticket.status == "cancelled":
            raise KDSError(f"Este pedido foi cancelado em {ticket.kds_instance.name}: não há o que reabrir.")
        raise KDSError("Este pedido ainda não foi marcado Pronto: ele segue no quadro para preparar.")
    return ticket


def acknowledge_ticket(*, ticket_pk: int, actor: str):
    ticket = _get_ticket(ticket_pk)
    _ensure_ticket_due(ticket)
    try:
        acknowledged = kds_core.acknowledge_ticket(ticket, actor=actor)
    except kds_core.FutureWorkBlocked as exc:
        raise KDSError(str(exc)) from exc
    ticket.refresh_from_db()
    # Ciência dada em dois dispositivos: já está dada, e é sucesso para os dois.
    if not acknowledged and ticket.acknowledged_at is None:
        raise KDSError("Este pedido não foi cancelado nesta estação. Siga o preparo.")
    return ticket


def acknowledge_changes(
    *, ticket_pk: int, cancelled_pks, seen_ref: str, actor: str, seen_notes: dict | None = None,
) -> dict:
    """O Visto nas mudanças de um card vivo: o que a tela mostrava, e só isso.

    ``cancelled_pks`` são os cancelados que o card resumia; ``seen_ref`` é o nome
    do pedido que o card mostrava. Se o nome mudou de novo entre a leitura e o
    toque, o card continua dizendo "Era a comanda …" até o próximo Visto.
    ``seen_notes`` são as notas do pedido que o card mostrava, pela mesma régua; a tela
    que ainda não as manda (aberta antes desta versão) vale pelas de agora.
    """
    from shopman.backstage.projections.kds import current_display_ref_and_notes

    ticket = _get_ticket(ticket_pk)
    _ensure_ticket_due(ticket)
    if seen_notes is None:
        _ref, seen_notes = current_display_ref_and_notes(ticket.session_key)
    try:
        return kds_core.acknowledge_changes(
            ticket, cancelled_pks=cancelled_pks, known_ref=seen_ref, known_notes=seen_notes, actor=actor,
        )
    except kds_core.FutureWorkBlocked as exc:
        raise KDSError(str(exc)) from exc


def mark_station_seen(*, station_ref: str, ticket_pks, actor: str) -> int:
    """O "Visto" da estação (K20): grava no servidor que alguém da estação viu.

    Vale para a estação inteira: as duas telas do Forno param de tocar juntas,
    porque o quadro de cada uma lê ``seen`` do ticket. Só toca tickets DESTA
    estação que ainda pedem atenção (aberto sem visto, cancelado sem visto depois
    do cancelamento). Devolve quantos foram marcados; zero é replay, não erro.
    """
    from django.db.models import F, Q
    from django.utils import timezone

    from shopman.backstage.models import KDSInstance, KDSTicket

    instance = KDSInstance.objects.filter(ref=station_ref, is_active=True).first()
    if instance is None:
        raise KDSInstanceNotFound("Esta estação não existe mais.")
    pks = [int(pk) for pk in ticket_pks if isinstance(pk, int) and not isinstance(pk, bool)]
    if not pks:
        return 0
    now = timezone.now()
    pending = KDSTicket.objects.filter(kds_instance=instance, pk__in=pks).filter(
        Q(status="pending", seen_at__isnull=True)
        | Q(status="cancelled", acknowledged_at__isnull=True)
        & (Q(seen_at__isnull=True) | Q(seen_at__lt=F("cancelled_at")))
    )
    tickets = list(pending)
    for ticket in tickets:
        ticket.seen_at = now
        ticket.seen_by = str(actor or "")[:150]
    if tickets:
        KDSTicket.objects.bulk_update(tickets, ["seen_at", "seen_by"])
        from shopman.shop.handlers._sse_emitters import emit_kds_change
        from shopman.shop.services import kds_alerts

        # bulk_update não dispara post_save: o quadro das outras telas da estação
        # relê pelo mesmo canal de sempre, e o aviso no bolso some junto.
        emit_kds_change(tickets[0])
        for ticket in tickets:
            kds_alerts.resolve_new_ticket(ticket, outcome_code="kds_ticket_seen")
    return len(tickets)


def update_station_settings(*, station_ref: str, density: str | None = None, sound_enabled: bool | None = None):
    """Densidade e som da estação provisionada (prévia v4, nota 1): o cadastro guarda.

    ``KDSInstance.sound_enabled`` e ``KDSInstance.config["density"]``: todas as
    telas da estação seguem, e a escolha não depende do toque de quem passa.
    """
    from shopman.backstage.models import KDSInstance
    from shopman.backstage.projections.kds import STATION_DENSITIES

    instance = KDSInstance.objects.filter(ref=station_ref, is_active=True).first()
    if instance is None or instance.type == "expedition":
        raise KDSInstanceNotFound("Esta estação não existe mais.")
    fields: list[str] = []
    if density is not None:
        if density not in STATION_DENSITIES:
            raise KDSError("Tamanho do ticket inválido.")
        config = dict(instance.config or {})
        config["density"] = density
        instance.config = config
        fields.append("config")
    if sound_enabled is not None:
        instance.sound_enabled = bool(sound_enabled)
        fields.append("sound_enabled")
    if fields:
        instance.save(update_fields=fields)
        from shopman.shop.handlers._sse_emitters import emit_kds_station_settings

        emit_kds_station_settings(instance)
    return instance


def follow_station(*, station_ref: str, user) -> None:
    """Este operador leva a estação no bolso: o pedido novo chega por push.

    O celular da estação pequena (barista, lanches) apaga a tela; o aviso precisa
    sair do dispositivo do quadro e ir ao bolso (SUITE-UX §10.3). Um operador segue
    uma estação por vez; seguir outra deixa a anterior. Vale por um turno
    (``kds_alerts.FOLLOW_TTL``).
    """
    from shopman.backstage.models import KDSInstance
    from shopman.shop.services import kds_alerts

    instance = KDSInstance.objects.filter(ref=station_ref, is_active=True).first()
    if instance is None or instance.type == "expedition":
        raise KDSInstanceNotFound("Esta estação não existe mais.")
    kds_alerts.follow(instance, user)


# ── Estação sem tela: quem dá a baixa é outra porta ─────────────────────
#
# Decisão do dono (26/09/2026): a estação que não tem tela recebe o pedido em
# papel (``KDSInstance.print_terminal``) e imprimir não conclui nada. A baixa
# vem da Saída (o "Pronto" do chip da estação no card do pedido), do PDV (o
# card do ticket) ou do leitor de código na bancada.
#
# Os endpoints de ticket do KDS (``done``/``start``) aceitam qualquer ticket de
# quem opera o KDS. Estes aqui têm critério: só concluem ticket de estação SEM
# tela — a de tela conclui o próprio trabalho, e o balcão não fecha o card de
# um cozinheiro que está olhando para ele. O leitor de código é a exceção
# natural: o QR só existe no papel, e ler o papel é a prova de que ele existe.


def _require_printed_station(station) -> None:
    if not station.print_terminal_id:
        raise KDSError(f"{station.name} tem tela: o pronto é dado lá.")


def _acknowledge_printed_cancellations(ticket, *, actor: str) -> None:
    """O CANCELADO já saiu em papel na bancada: é a ciência da estação sem tela.

    Na estação de tela, o ticket com item cancelado só recebe o Pronto depois do
    "Recebi o cancelamento" do cozinheiro (``_complete_ticket_locked``). A
    estação sem tela não tem esse botão — o aviso dela é o papel CANCELADO que
    saiu na impressora. Sem isto, qualquer pedido com item retirado travaria o
    "Pronto" da Saída para sempre.
    """
    from shopman.backstage.models import KDSTicket

    for cancelled in KDSTicket.objects.filter(
        session_key=ticket.session_key,
        kds_instance_id=ticket.kds_instance_id,
        status="cancelled",
        acknowledged_at__isnull=True,
    ):
        kds_core.acknowledge_ticket(cancelled, actor=actor)


def _complete_printed(ticket, *, actor: str, via: str) -> bool:
    """Conclui um ticket de estação sem tela. False = já estava concluído."""
    if ticket.status == "done":
        return False
    if ticket.status == "cancelled":
        raise KDSError(f"Este pedido foi cancelado em {ticket.kds_instance.name}: não prepare.")
    _ensure_ticket_due(ticket)
    _acknowledge_printed_cancellations(ticket, actor=actor)
    try:
        completed = kds_core.complete_ticket(ticket, actor=actor, via=via)
    except (kds_core.TicketCompletionBlocked, kds_core.FutureWorkBlocked) as exc:
        raise KDSError(str(exc)) from exc
    if not completed:
        ticket.refresh_from_db()
        if ticket.status == "done":
            return False  # outra porta concluiu no meio: replay
        _refuse_stale_touch(ticket)
    return True


def mark_printed_ticket_done(*, ticket_pk: int, actor: str, via: str):
    """O "Pronto" do PDV no card do ticket. Replay (já concluído) é sucesso.

    Devolve ``(ticket, completed_now)``.
    """
    from shopman.backstage.models import KDSTicket

    ticket = KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()
    if ticket is None:
        raise KDSTicketNotFound("Ticket não encontrado.")
    _require_printed_station(ticket.kds_instance)
    completed = _complete_printed(ticket, actor=actor, via=via)
    ticket.refresh_from_db()
    return ticket, completed


def mark_printed_station_done_for_order(*, order_id: int, station_ref: str, actor: str) -> int:
    """O "Pronto" da Saída: a estação sem tela terminou a parte dela neste pedido.

    Conclui os tickets abertos DAQUELA estação DAQUELE pedido — e só eles: a
    ação diz qual pedido e qual estação, e o servidor confere as duas coisas
    antes de tocar em qualquer ticket. Devolve quantos concluiu (0 = replay:
    outra porta já tinha concluído).
    """
    from shopman.orderman.models import Order

    from shopman.backstage.models import KDSInstance, KDSTicket

    # ``values_list``, não ``only``: o Order guarda a linha de base no
    # ``__init__`` e um campo adiado vira recarga recursiva.
    session_key = Order.objects.filter(pk=order_id).values_list("session_key", flat=True).first()
    if not session_key:
        raise KDSOrderNotFound("Pedido não encontrado.")
    station = KDSInstance.objects.filter(ref=station_ref, is_active=True).first()
    if station is None:
        raise KDSInstanceNotFound("Estação não encontrada.")
    _require_printed_station(station)
    tickets = list(
        KDSTicket.objects.select_related("kds_instance")
        .filter(session_key=session_key, kds_instance=station, status__in=OPEN_STATUSES)
        .order_by("created_at", "pk")
    )
    done = 0
    for ticket in tickets:
        if _complete_printed(ticket, actor=actor, via=KDSTicket.COMPLETED_VIA_EXIT):
            done += 1
    return done


def _reprint_message(station_name: str, *, sent: bool, may_also_print_at: str = "") -> str:
    if sent and may_also_print_at:
        return (
            f"Via Cozinha enviada de novo para a impressora de {station_name}. O papel anterior ainda pode sair "
            f"em {may_also_print_at}: confira para não preparar em dobro."
        )
    if sent:
        return f"Via Cozinha enviada de novo para a impressora de {station_name}."
    return f"O papel já está na fila da impressora de {station_name}. Confira na bancada."


def reprint_printed_ticket(*, ticket_pk: int, actor: str) -> str:
    """O "Reimprimir" do PDV no card do ticket da estação sem tela. Devolve o aviso."""
    from shopman.backstage.models import KDSTicket
    from shopman.backstage.services import kitchen_ticket_print

    ticket = KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()
    if ticket is None:
        raise KDSTicketNotFound("Ticket não encontrado.")
    job, sent = kitchen_ticket_print.reprint(ticket.pk, actor=actor)
    return _reprint_message(
        ticket.kds_instance.name, sent=sent, may_also_print_at=kitchen_ticket_print.printer_of_replaced_paper(job)
    )


def reprint_printed_station_for_order(*, order_id: int, station_ref: str, actor: str) -> str:
    """O "Reimprimir" do cartão do Gestor: o papel da estação sem tela neste pedido.

    Reimprime cada ticket aberto DAQUELA estação DAQUELE pedido (o pedido
    disparado em duas levas tem dois papéis). Devolve o aviso.
    """
    from shopman.orderman.models import Order

    from shopman.backstage.models import KDSInstance, KDSTicket
    from shopman.backstage.services import kitchen_ticket_print

    session_key = Order.objects.filter(pk=order_id).values_list("session_key", flat=True).first()
    if not session_key:
        raise KDSOrderNotFound("Pedido não encontrado.")
    station = KDSInstance.objects.filter(ref=station_ref, is_active=True).first()
    if station is None:
        raise KDSInstanceNotFound("Estação não encontrada.")
    if not station.print_terminal_id:
        raise KDSError(kitchen_ticket_print.screen_station_refusal(station))
    pks = list(
        KDSTicket.objects.filter(session_key=session_key, kds_instance=station, status__in=OPEN_STATUSES)
        .order_by("created_at", "pk")
        .values_list("pk", flat=True)
    )
    if not pks:
        raise KDSError(f"Este pedido já saiu de {station.name}: não há papel para reimprimir.")
    sent, elsewhere = False, ""
    for pk in pks:
        job, now = kitchen_ticket_print.reprint(pk, actor=actor)
        if now:
            sent, elsewhere = True, elsewhere or kitchen_ticket_print.printer_of_replaced_paper(job)
    return _reprint_message(station.name, sent=sent, may_also_print_at=elsewhere)


def mark_scanned_ticket_done(*, code: str, actor: str):
    """O leitor de código da bancada leu o QR da Via Cozinha: o ticket fica pronto.

    O código assinado é a credencial do gesto (``ticket_pk_from_code``): quem o
    tem está com o papel na mão. Por isso não se exige aqui que a estação
    continue sem tela — se o gestor trocou a impressora por um tablet depois
    do papel sair, o papel ainda vale. Devolve ``(ticket, completed_now)``.
    """
    from shopman.backstage.models import KDSTicket
    from shopman.backstage.services.kitchen_ticket_print import ticket_pk_from_code

    ticket_pk = ticket_pk_from_code(code)
    ticket = (
        KDSTicket.objects.select_related("kds_instance").filter(pk=ticket_pk).first()
        if ticket_pk is not None
        else None
    )
    if ticket is None:
        raise KDSTicketNotFound("Código não reconhecido: não é de uma Via Cozinha desta loja.")
    completed = _complete_printed(ticket, actor=actor, via=KDSTicket.COMPLETED_VIA_SCANNER)
    ticket.refresh_from_db()
    return ticket, completed
