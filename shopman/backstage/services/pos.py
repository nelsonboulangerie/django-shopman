"""Mutações de caixa do PDV, sobre o ``cashman``.

O balcão fala em "abrir caixa", "sangria", "pedir troco"; o pacote fala em turno
e lançamento. Este módulo é a tradução: recebe o que a tela manda (texto de
dinheiro, tipo em português, PIN de gerente), valida o que é da superfície e
chama o único escritor do livro (``shopman.cashman.services``). Nada aqui grava
``Entry`` por conta própria, e nada aqui soma o livro: esperado e diferença são
do pacote e da retaguarda, nunca do terminal (fechamento cego, ADR-011 §4).
"""

from __future__ import annotations

import logging

from django.db import transaction

from shopman.backstage.services.exceptions import (
    POSClosePending,
    POSError,
    POSPermissionError,
    POSTerminalAmbiguous,
)
from shopman.shop.services.pos_drawer import DRAWER_BLIND_CAUSES, DRAWER_LOCK_OFF_CAUSES

logger = logging.getLogger(__name__)

#: Vocabulário do balcão ↔ tipo do livro. O PDV (rota ``pos/cash/movement/``,
#: relatório X/Z, capability ``movement_kinds``) fala ``sangria``/``suprimento``
#: porque é assim que o operador brasileiro chama; o livro fala ``cash_out``/
#: ``cash_in`` porque é assim que o pacote nomeia o efeito. A tradução mora aqui,
#: num lugar só, para o resto do backstage não decorar os dois dialetos.
MOVEMENT_KIND_BY_API: dict[str, str] = {"sangria": "cash_out", "suprimento": "cash_in"}
MOVEMENT_API_BY_KIND: dict[str, str] = {kind: api for api, kind in MOVEMENT_KIND_BY_API.items()}


def parse_money_to_q(raw) -> int:
    """Converte entrada do operador ("120", "120,50", "-10") em centavos.

    Entrada ilegível levanta POSError — devolver 0 silencioso num fechamento
    CEGO transformaria um typo ("12,,30") numa diferença gigante sem aviso.
    """
    from decimal import Decimal, InvalidOperation

    from shopman.utils.monetary import brl_to_q

    text = str(raw or "").strip().replace("R$", "").replace(" ", "")
    # Com vírgula, a vírgula é o decimal e o ponto é milhar ("5.000,00", que é como
    # o próprio sistema escreve o valor de volta). Antes o ponto sobrava e o
    # "5.000,00" virava "Valor ilegível", enquanto o "5000" passava calado.
    # Sem vírgula, o ponto continua sendo o decimal ("12.34").
    if "," in text:
        text = text.replace(".", "")
    text = text.replace(",", ".")
    if not text:
        return 0
    try:
        # "NaN" e "Infinity" são Decimal válidos e passam pelo parse; quebravam
        # adiante, no int(), com ValueError (500 no acerto de conta, mensagem
        # interna nos outros). Valor que não é número finito é valor inválido.
        if not Decimal(text).is_finite():
            raise POSError("Valor inválido.")
        # brl_to_q usa ROUND_HALF_UP (não banker's rounding), consistente com
        # o resto do sistema.
        return brl_to_q(text)
    except InvalidOperation as exc:
        raise POSError("Valor inválido.") from exc


def open_cash_shift(*, operator, opening_amount_raw="0", terminal_ref: str = ""):
    """Abre o turno da GAVETA com o fundo de troco; devolve o já aberto se houver.

    ``operator`` fica no turno como ``opened_by`` — quem declarou o fundo, não
    dono da custódia: o balcão inteiro trabalha nesta mesma gaveta até o fim do
    expediente, e cada ato leva o nome de quem o fez, no livro.

    Idempotente de propósito: a tela reenvia "abrir" depois de um refresh, e a
    constraint do pacote proíbe uma segunda custódia na mesma gaveta.
    """
    from shopman.cashman import services as cash
    from shopman.cashman.exceptions import CashError

    # Idempotência agora é por GAVETA: reenviar "abrir" na mesma gaveta devolve
    # o turno que já está lá, seja quem for que apertou.
    terminal = resolve_terminal(terminal_ref)
    existing = cash.open_shift_for_terminal(terminal)
    if existing:
        return existing

    # ⚠️ Sem `max(0, ...)`. A assimetria era gritante: o FECHAMENTO recusa negativo, e
    # o docstring do próprio `parse_money_to_q` diz que devolver zero silencioso num
    # fechamento cego transformaria um erro de digitação numa diferença gigante sem
    # aviso. A abertura fazia exatamente isso: o operador digitava `-10`, o parser
    # devolvia -1000, o clamp devolvia 0, o turno abria SEM lançar `FLOAT_IN` nenhum,
    # e o guard do cashman (`float_q < 0`) nunca via o sinal.
    #
    # O operador achava que tinha declarado o fundo; a contagem cega no fim do dia
    # acusava o fundo real como diferença sem explicação. O `CashError` do pacote já
    # vira `POSError` no `except` abaixo, e a view devolve 400 com o campo nomeado.
    # Vazio continua valendo zero.
    float_q = parse_money_to_q(opening_amount_raw)
    try:
        return cash.open_shift(operator=operator, terminal=terminal, float_q=float_q)
    except CashError as exc:
        if exc.code == "SHIFT_ALREADY_OPEN":
            # Duas aberturas da mesma gaveta no mesmo instante (dois dispositivos):
            # a outra venceu a constraint. A gaveta está aberta, que era o pedido;
            # devolve o turno dela, como o reenvio acima. "Turno ocupado por outra
            # pessoa" era da custódia por pessoa e não existe mais.
            existing = cash.open_shift_for_terminal(terminal)
            if existing:
                return existing
        raise POSError(exc.message) from exc


def recorded_float_q(shift) -> int:
    """O fundo de troco que está no livro do turno, e não o que a tela digitou."""
    from shopman.cashman.models import Entry

    return sum(shift.entries.filter(kind=Entry.Kind.FLOAT_IN).values_list("amount_q", flat=True))


def movement_removes_cash(movement_type: str, amount_q: int) -> bool:
    """O movimento TIRA dinheiro da gaveta?

    Só a sangria. É o único caminho pelo qual dinheiro sai E a contagem cega
    ainda bate — o próprio lançamento justifica a falta, e por isso ele exige a
    segunda assinatura. Suprimento só cria sobra, que aparece na conferência
    sozinha e não tem como esconder desfalque.
    """
    return movement_type == "sangria"


def register_cash_movement(
    *,
    operator,
    movement_type: str = "sangria",
    amount_raw="0",
    reason: str = "",
    manager_approval: dict | None = None,
    terminal_ref: str = "",
):
    """Lança sangria (``cash_out``) ou suprimento (``cash_in``) no turno aberto.

    Retirada exige PIN de gerente — SEM limiar, em qualquer valor. Antes um
    operador sozinho lançava sangria à vontade: como o esperado é a soma do
    livro, uma sangria inventada abaixava o esperado e a contagem cega fechava
    redonda. O dinheiro saía e o caixa batia. Agora a retirada tem duas
    assinaturas: quem lança (``operator``) e quem autoriza (``approved_by``),
    ambas gravadas na mesma linha do livro.
    """
    from shopman.shop.services.pos import validate_manager_override

    shift = _open_shift_or_raise(operator, terminal_ref)

    api_kind = movement_type if movement_type in MOVEMENT_KIND_BY_API else "sangria"
    amount_q = parse_money_to_q(amount_raw)
    # Sempre positivo na entrada: o sinal vive no TIPO. Aceitar negativo aqui
    # daria um segundo jeito de lançar sangria — disfarçada de suprimento, e sem
    # gerente. O livro recebe o valor já assinado.
    if amount_q <= 0:
        raise POSError("Valor inválido.")

    # O motivo da SAÍDA é exigência do servidor, não da tela. Ele era só do
    # `pos-nuxt`, e um contrato que só a superfície cobra não é contrato: quem
    # chamasse a API crua lançava sangria sem dizer para onde foi o dinheiro, e
    # a segunda assinatura ficaria autorizando um vazio. Na ENTRADA não se
    # pergunta: "entrada de caixa" já é a resposta inteira, e um campo com uma
    # opção só ensina o balcão a preencher qualquer coisa para passar.
    reason = str(reason or "").strip()[:120]
    if api_kind == "sangria" and not reason:
        raise POSError("Informe o motivo da saída.")

    approved_by = None
    if movement_removes_cash(api_kind, amount_q):
        # A segunda assinatura do livro é o User que o PIN autorizou, não uma
        # releitura pelo nome digitado: quem valida é quem persiste.
        approved_by = validate_manager_override(
            manager_approval or {},
            operator_username=operator.get_username(),
            action=f"cash_{api_kind}",
        )

    kind = MOVEMENT_KIND_BY_API[api_kind]
    signed_q = -amount_q if kind == "cash_out" else amount_q
    with transaction.atomic():
        if kind == "cash_out":
            # O saldo se lê SOB a trava do turno, na mesma transação que grava a
            # saída. Lido antes, duas saídas simultâneas viam o mesmo saldo, as
            # duas passavam e a gaveta ficava negativa no livro. A trava é a mesma
            # linha que o `cashman.record` tranca ao gravar (reentrante aqui).
            _lock_shift(shift)
            if _signers_see_drawer(operator, approved_by):
                _refuse_withdrawal_above_drawer(shift, amount_q)
        return _record(
            kind,
            shift=shift,
            operator=operator,
            amount_q=signed_q,
            approved_by=approved_by,
            reason=reason,
        )


def _lock_shift(shift) -> None:
    """Tranca a linha do turno até o fim da transação (``select_for_update``)."""
    from shopman.cashman.models import Shift

    Shift.objects.select_for_update().only("id").get(pk=shift.pk)


def _signers_see_drawer(operator, approved_by) -> bool:
    """Todos que leem a resposta desta saída podem ver o saldo da gaveta?

    A resposta é lida por quem lança e por quem assina, e recusar "acima do saldo"
    é dizer sim ou não sobre o saldo: por bisseção, a gerência achava o esperado e
    o digitava na contagem cega (#5239). Decisão do dono, 16/12/2026 (opção B):
    para quem não vê a diferença (``can_see_cash_difference``) a saída grava como
    qualquer outra, e o dono vê a sobra e a linha que a explica no Fim do dia
    (``projections/closing._shift_causes``). Se os dois veem (o dono), a recusa do
    dedo trocado (PDV-01) continua: lado conservador, escolhido no PR.
    """
    from shopman.backstage.permissions import can_see_cash_difference

    return can_see_cash_difference(operator) and (approved_by is None or can_see_cash_difference(approved_by))


def _refuse_withdrawal_above_drawer(shift, amount_q: int) -> None:
    """Retirada maior do que a gaveta tem é dedo trocado, não sangria.

    A gaveta física não entrega o que não tem: um "5000" lido como R$ 5.000,00
    passava pelo PIN do gerente e deixava o livro negativo. Só vale para quem vê
    o saldo (``_signers_see_drawer``): para os outros, a recusa era a sonda.
    """
    from shopman.cashman import services as cash

    if amount_q > cash.balance(shift):
        raise POSError("A gaveta não tem esse valor. Confira o valor digitado.")


def report_drawer_blind(*, operator, reason: str = "", terminal_ref: str = "", cause: str = "no_answer"):
    """A trava caiu numa estação que TINHA medição — registra e avisa o gerente.

    A trava só age quando SABE, e estado desconhecido nunca trava: um sensor
    ruim tem que degradar para "sem controle", nunca para "balcão parado com
    fila". Essa escolha está certa e não se reabre aqui — mas ela abria a fuga
    mais barata que existia contra a trava. Deixar a gaveta aberta é trabalhoso
    e visível; **puxar o cabo da gaveta é um gesto, uma vez, e desliga a
    proteção para sempre**. E era silencioso: o PDV lia "não sei", seguia a
    venda, e nada em lugar nenhum dizia que a trava tinha existido e sumido.

    Por isso a distinção que o agente passou a reportar (``calibrated``): a
    estação que NUNCA mediu não tem trava e não é notícia; a que MEDIU e parou
    de responder é regressão, e é esta função. Duas saídas, porque são duas
    perguntas diferentes: o ``note`` no livro responde "quando o caixa ficou
    cego" na conferência do turno, e o alerta responde "isso está acontecendo
    agora" para o gerente, com reconhecimento.

    Falhar aberto é aceitável. Falhar aberto e calado é um convite.
    """
    from shopman.backstage.services.alerts import create_alert

    cause = str(cause or "no_answer")
    if cause not in DRAWER_BLIND_CAUSES:
        raise POSError("A tela mandou um motivo de sensor da gaveta que o sistema não conhece. Recarregue o PDV.")
    line, why = DRAWER_BLIND_CAUSES[cause]
    reason = str(reason or "").strip()[:200]
    shift = _open_shift_or_raise(operator, terminal_ref)
    # Linha e alerta juntos ou nenhum: o livro não fica dizendo que o gerente soube.
    with transaction.atomic():
        # O alerta é o que chega ao gerente HOJE; o livro é o que sobrevive à
        # conferência. Um não substitui o outro: alerta reconhecido some da tela.
        alert = create_alert(
            type="pos_drawer_sensor_blind",
            severity="warning",
            message=f"A trava da gaveta parou de agir no terminal de {operator.get_username()}: "
            + why.format(reason=reason or "sem detalhe"),
        )
        # O pk na linha é o que deixa ``on_entry_closes_drawer_blind`` fechar ESTE aviso quando o sensor voltar.
        entry = _record(
            "note",
            shift=shift,
            operator=operator,
            reason=line,
            payload={"event": "drawer_sensor_blind", "cause": cause, "detail": reason, "alert_id": alert.pk},
        )
    return entry


def _sensor_answered(entry) -> bool:
    """O lançamento prova que o sensor da gaveta leu: a venda liberada com a trava armada e a leitura, ou o
    bloqueio que acabou porque o sensor leu fechada. A abertura (``drawer_open``) é o pulso, não a leitura."""
    from shopman.shop.services.pos_drawer import DRAWER_GATE_READINGS

    payload = entry.payload if isinstance(entry.payload, dict) else {}
    if entry.kind == "sale":
        gate = payload.get("drawer") if isinstance(payload.get("drawer"), dict) else {}
        return gate.get("lock") == "armed" and gate.get("reading") in DRAWER_GATE_READINGS
    return entry.kind == "note" and payload.get("event") == "drawer_blocked" and payload.get("outcome") == "closed"


def on_entry_closes_drawer_blind(sender, entry, **kwargs) -> None:
    """``entry_recorded``: o sensor do terminal voltou a ler, e o aviso "parou de responder" dele acaba (O2).

    Em 22/12/2026 o agente não respondeu por 21 s na troca do agente, a gaveta voltou na venda seguinte e o
    aviso 139901 ficou aberto para sempre (#5728). Só a causa ``no_answer``: a trava que mentiu ao pulso
    (``pulse_unseen``) só se prova pela abertura lida como aberta, que acontece na tela. A linha do livro fica.
    """
    from shopman.cashman.models import Entry

    from shopman.backstage.models import OperatorAlert
    from shopman.backstage.services.alerts import resolve_alert_pk

    try:
        if not _sensor_answered(entry):
            return
        open_ids = list(
            OperatorAlert.objects.filter(type="pos_drawer_sensor_blind", resolved_at__isnull=True).values_list("pk", flat=True)
        )
        if not open_ids:
            return
        blind = Entry.objects.filter(
            shift__terminal_id=entry.shift.terminal_id,
            kind=Entry.Kind.NOTE,
            payload__event="drawer_sensor_blind",
            payload__cause="no_answer",
            payload__alert_id__in=open_ids,
        )
        for alert_id in blind.values_list("payload__alert_id", flat=True):
            resolve_alert_pk(int(alert_id), actor="sistema: o sensor da gaveta voltou a responder")
    except Exception:
        # A venda já está no livro; o aviso segue aberto e a próxima leitura tenta de novo.
        logger.exception("pos.drawer_blind_close_failed", extra={"entry": getattr(entry, "pk", None)})


def report_drawer_lock_off(*, operator, cause: str, reason: str = "", terminal_ref: str = ""):
    """A venda começou com a trava da gaveta desligada: vira fato e alerta, uma vez por turno e causa.

    A venda nunca espera pela trava; o erro era o silêncio (DEV-2026-1486). O ``note``
    diz na conferência que o turno vendeu sem trava e por quê; o alerta diz ao gerente
    agora, com o gesto. Devolve a linha do livro (nova ou a existente).
    """
    from shopman.backstage.services.alerts import create_alert

    if cause not in DRAWER_LOCK_OFF_CAUSES:
        raise POSError("A tela mandou um motivo de trava desligada que o sistema não conhece. Recarregue o PDV.")
    reason = str(reason or "").strip()[:200]
    shift = _open_shift_or_raise(operator, terminal_ref)
    # Linha e alerta juntos ou nenhum: se o alerta falhar, a linha não fica para
    # trás fingindo que o gerente foi avisado, e a próxima venda tenta os dois.
    with transaction.atomic():
        # Trava no TURNO, não na linha: duas vendas simultâneas procurando uma
        # linha que ainda não existe não se bloqueariam, e as duas gravariam.
        locked = type(shift).objects.select_for_update().filter(pk=shift.pk).first()
        # O fechamento pode ter levado o turno enquanto esta esperava a vez.
        if locked is None or not locked.is_open:
            raise POSError("Caixa não aberto.")
        existing = (
            shift.entries.filter(kind="note", payload__event="drawer_lock_off", payload__cause=cause)
            .order_by("pk")
            .first()
        )
        if existing is not None:
            return existing
        entry = _record(
            "note",
            shift=shift,
            operator=operator,
            reason="Venda com a trava da gaveta desligada",
            payload={"event": "drawer_lock_off", "cause": cause, "detail": reason},
        )
        create_alert(
            type="pos_drawer_lock_off",
            severity="warning",
            message=(
                f"O caixa de {operator.get_username()} está vendendo com a trava da gaveta desligada: "
                f"{DRAWER_LOCK_OFF_CAUSES[cause]}. As vendas seguem, mas começam mesmo com a gaveta aberta."
            ),
        )
    return entry


#: Como um bloqueio da gaveta terminou. `closed` é o caminho normal (o operador
#: fechou a gaveta e o balcão voltou sozinho); os outros são exceção e precisam
#: ser distinguíveis dele no B.I., senão a anomalia some na média.
#:
#: ⚠️ `dismissed` entrou depois, e a lacuna que ele fecha foi achada OLHANDO A
#: TELA, não pelos testes: o X do canto do diálogo encerrava o bloqueio sem
#: gerar linha nenhuma. Não era brecha de venda — a próxima tentativa trava de
#: novo — mas era brecha de rastro, e dava para esbarrar na trava e desistir a
#: manhã inteira sem deixar registro.
DRAWER_OUTCOMES = ("closed", "sensor_lost", "manager_override", "dismissed")


def _drawer_outcome(value, *, default: str) -> str:
    outcome = str(value or "").strip()
    return outcome if outcome in DRAWER_OUTCOMES else default


def _duration_ms(value) -> int:
    """Duração vinda da tela: inteiro, não-negativo, e com teto de 24h.

    O número nasce no relógio do navegador do balcão, então não é confiável por
    construção — um kiosk com a hora errada, ou a aba dormindo, produz duração
    absurda. O teto impede que um outlier desses envenene a média do B.I. sem
    que ninguém entenda de onde veio.
    """
    if value is None:
        return 0
    try:
        ms = int(value)
    except (TypeError, ValueError):
        # O zero entra no B.I. da gaveta como duração: o dispositivo mandou algo torto.
        logger.warning("pos.drawer_duration_unreadable value=%r", value)
        return 0
    return max(0, min(ms, 24 * 60 * 60 * 1000))


def record_drawer_block(
    *,
    operator,
    duration_ms: int = 0,
    outcome: str = "closed",
    drawer_raw: str = "",
    terminal_ref: str = "",
):
    """O bloqueio da gaveta terminou — quanto tempo durou e como acabou.

    Este lançamento é a razão de a trava dura valer mais que o pedágio antigo:
    com a liberação vindo do sensor, o sistema passa a saber **quanto tempo a
    gaveta ficou aberta de verdade**. No desenho anterior o PIN cortava a
    medição no meio — liberava a venda e a gaveta seguia aberta sem ninguém
    contando.

    Efeito zero no dinheiro: é um ``note``, e o payload é o que o B.I. lê.
    """
    shift = _open_shift_or_raise(operator, terminal_ref)
    payload = {
        "event": "drawer_blocked",
        "outcome": _drawer_outcome(outcome, default="closed"),
        "duration_ms": _duration_ms(duration_ms),
    }
    drawer_raw = str(drawer_raw or "").strip()[:16]
    if drawer_raw:
        payload["drawer_raw"] = drawer_raw
    return _record(
        "note",
        shift=shift,
        operator=operator,
        reason="Bloqueio por gaveta aberta",
        payload=payload,
    )


def report_drawer_left_open(*, operator, minutes: int = 0, terminal_ref: str = ""):
    """A gaveta ficou aberta ENTRE vendas — avisa o gerente e grava.

    A trava dura resolve o instante da venda: com a gaveta aberta, o balcão não
    anda. Mas ela só age quando alguém tenta vender, e a hora morta ficava
    descoberta — ninguém inicia venda, ninguém olha, e a gaveta passa a tarde
    aberta. Este é o olho dessa hora: a página já sonda o agente a cada 60s, e
    passa a ler a gaveta junto.

    O limiar é do dono (regra `pos_drawer_idle_alert`, `minutes`), porque
    "tempo demais" é julgamento de balcão, não constante de código.
    """
    from shopman.backstage.services.alerts import create_alert

    minutes = max(0, int(minutes or 0))
    shift = _open_shift_or_raise(operator, terminal_ref)
    entry = _record(
        "note",
        shift=shift,
        operator=operator,
        reason="Gaveta aberta sem venda",
        payload={"event": "drawer_left_open", "minutes": minutes},
    )
    create_alert(
        type="pos_drawer_left_open",
        severity="warning",
        message=(
            f"A gaveta do terminal de {operator.get_username()} está aberta há "
            f"{minutes} min sem nenhuma venda começar. Confira o balcão."
        ),
    )
    return entry


#: O que aconteceu depois de alguém abrir a tela de PIN da trava.
UNLOCK_ATTEMPT_OUTCOMES = ("opened", "abandoned", "denied")


def record_unlock_attempt(*, operator, outcome: str = "opened", terminal_ref: str = ""):
    """Alguém ABRIU a tela de PIN da trava — mesmo que não tenha destravado.

    A tela de trava não mostra a saída de emergência (botão de PIN ensina o
    bypass: a exceção vira o caminho conhecido). Quem foi treinado sabe que Esc
    abre o PIN. Justamente por ser escondida, **procurar a saída é informação** —
    provavelmente a mais valiosa que essa tela produz.

    Registrar só o destrave bem-sucedido perderia o padrão que interessa: o
    operador que tenta o PIN do gerente cinco vezes por turno e desiste não
    aparece em lugar nenhum, e é exatamente ele que se quer enxergar. Por isso
    ``abandoned`` (Esc de volta) e ``denied`` (PIN recusado) entram no livro do
    mesmo jeito que ``opened``.
    """
    shift = _open_shift_or_raise(operator, terminal_ref)
    outcome = str(outcome or "").strip()
    if outcome not in UNLOCK_ATTEMPT_OUTCOMES:
        outcome = "opened"
    return _record(
        "note",
        shift=shift,
        operator=operator,
        reason="Tela de PIN da trava da gaveta",
        payload={"event": "drawer_unlock_attempt", "outcome": outcome},
    )


def unlock_drawer(
    *,
    operator,
    manager_approval: dict | None = None,
    drawer_raw: str = "",
    duration_ms: int = 0,
    outcome: str = "manager_override",
    terminal_ref: str = "",
):
    """O gerente libera o balcão pela EMERGÊNCIA (``drawer_unlock``).

    ⚠️ Mudou de natureza (decisão do dono, 29/08). A trava era um pedágio — o
    gerente liberava UMA venda com a gaveta ainda aberta — e virou trava dura:
    o PDV não anda enquanto a gaveta estiver aberta, e **quem libera é o mundo
    físico**, o bloqueio cai sozinho quando o sensor diz que fechou.

    Então este caminho deixou de ser o destrave e passou a ser a **exceção**:
    gaveta emperrada fisicamente aberta, ou sensor morto. No dia normal ninguém
    digita PIN nenhum, porque fechar a gaveta já destrava — e é por isso que a
    fadiga de autorização (o gerente que digita no automático até virar reflexo)
    desapareceu por construção.

    ``outcome`` carrega essa natureza para o livro. Sem ele, a emergência ficaria
    indistinguível do fechamento normal e a anomalia que interessa — o gerente
    que libera 20× por dia — sumiria na média. ``duration_ms`` é quanto tempo a
    gaveta ficou aberta até aqui: antes o PIN mascarava esse número, porque
    liberava a venda sem ninguém saber se foram 10 segundos ou a manhã inteira.

    ``drawer_raw`` é o byte que o sensor devolveu: prova de que a trava agiu
    porque SABIA, não por palpite.
    """
    from shopman.shop.services.pos import validate_manager_override

    shift = _open_shift_or_raise(operator, terminal_ref)
    # A segunda assinatura do livro é o User que o PIN autorizou, não uma
    # releitura pelo nome digitado: quem valida é quem persiste.
    approved_by = validate_manager_override(
        manager_approval or {},
        operator_username=operator.get_username(),
        action="drawer_unlock",
    )
    payload = {"outcome": _drawer_outcome(outcome, default="manager_override")}
    drawer_raw = str(drawer_raw or "").strip()[:16]
    if drawer_raw:
        payload["drawer_raw"] = drawer_raw
    duration_ms = _duration_ms(duration_ms)
    if duration_ms:
        payload["duration_ms"] = duration_ms
    return _record(
        "drawer_unlock",
        shift=shift,
        operator=operator,
        approved_by=approved_by,
        payload=payload,
    )


#: O motivo da linha ``refund`` no livro do turno, por ``payment.refund_reason``.
_CASH_REFUND_LEDGER_REASONS = {
    "cancelled": "devolução de venda cancelada",
    "not_picked_up": "devolução de pedido não retirado",
    "returned": "devolução de venda devolvida",
    "partial_return": "devolução de parte da venda",
    "reduced": "devolução da diferença da encomenda editada",
}


def refund_cash(
    *, operator, order_ref: str, amount_q, manager_approval: dict | None = None, terminal_ref: str = ""
) -> int:
    """Devolve ao cliente o dinheiro de uma venda cancelada ou devolvida (toda ou em parte), ou a
    diferença de uma encomenda reduzida. É o "Devolvi em dinheiro" da Sessão de caixa.

    Cancelar não é devolver: o cancel (PDV fora da janela, gestor, de noite)
    deixa o dinheiro pendente; este é o gesto físico, com turno aberto e PIN de
    gerente (dinheiro sai da gaveta com segunda assinatura, como a sangria). O
    shop grava o Payman e a linha ``refund`` na mesma transação. ``amount_q`` é o
    valor que a tela mostrou, o que o operador entregou: sem ele, ou com o devido
    já diferente, recusa sem gravar (409 ``cash_refund_changed``).
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import payment as payment_service
    from shopman.shop.services.pos import validate_manager_override
    from shopman.shop.services.pos_intent import PosIntentError

    if type(amount_q) is not int or amount_q <= 0:
        raise PosIntentError(
            code="cash_refund_amount_required",
            message="A tela não mandou o valor da devolução. Atualize a tela e toque em Devolvi em dinheiro de novo.",
            field="amount_q",
        )
    shift = _open_shift_or_raise(operator, terminal_ref)
    approved_by = validate_manager_override(
        manager_approval or {},
        operator_username=operator.get_username(),
        action="cash_refund",
    )
    order = Order.objects.filter(ref=str(order_ref or "").strip()).first()
    if order is None:
        raise POSError("Pedido não encontrado.")
    cancelled = order.status in {Order.Status.CANCELLED, Order.Status.RETURNED}
    if not cancelled and payment_service.overpaid_q(order) <= 0:
        raise POSError("Só se devolve dinheiro de venda cancelada, devolvida ou de encomenda que ficou mais barata.")
    try:
        refunded_q = payment_service.refund_cash(
            order,
            shift=shift,
            actor=operator,
            approved_by=approved_by,
            reason=_CASH_REFUND_LEDGER_REASONS.get(payment_service.refund_reason(order), "devolução de venda cancelada"),
            shown_q=amount_q,
        )
    except payment_service.CashRefundChanged as exc:
        raise PosIntentError(
            code=exc.code, message=exc.message, field="amount_q", status=409, recovery=exc.recovery,
        ) from exc
    if refunded_q <= 0:
        raise POSError("Esta venda não tem dinheiro pendente de devolução.")
    return refunded_q


def record_card_machine_refund(
    *, operator, order_ref: str, amount_q, manager_approval: dict | None = None,
) -> int:
    """O operador estornou na maquininha ``amount_q``, o valor que a tela mostrou.

    O sistema não fala com a maquininha: o estorno é declarado, como a captura
    foi. Por isso pede o PIN de gerente (dinheiro volta para o cartão do
    cliente, com segunda assinatura, como a devolução em dinheiro) e não pede
    gaveta aberta — nada sai dela. Sem o valor visto, ou com a encomenda mudada
    depois da tela, recusa sem gravar (409 ``card_machine_refund_changed``).
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import payment as payment_service
    from shopman.shop.services.pos import validate_manager_override
    from shopman.shop.services.pos_intent import PosIntentError

    if type(amount_q) is not int or amount_q <= 0:
        raise PosIntentError(
            code="card_machine_refund_amount_required",
            message="A tela não mandou o valor do estorno. Atualize a tela e toque em Estornei na maquininha de novo.",
            field="amount_q",
        )
    approved_by = validate_manager_override(
        manager_approval or {},
        operator_username=operator.get_username(),
        action="card_machine_refund",
    )
    order = Order.objects.filter(ref=str(order_ref or "").strip()).first()
    if order is None:
        raise POSError("Pedido não encontrado.")
    try:
        recorded_q = payment_service.record_card_machine_refund(
            order, actor=operator.get_username(), amount_q=amount_q, approved_by=approved_by,
        )
    except payment_service.CardMachineRefundChanged as exc:
        raise PosIntentError(
            code=exc.code, message=exc.message, field="amount_q", status=409, recovery=exc.recovery,
        ) from exc
    except ValueError as exc:
        raise POSError(str(exc)) from exc
    if recorded_q <= 0:
        raise POSError("Esta encomenda não tem estorno pendente na maquininha.")
    return recorded_q


def settle_account(
    *,
    operator,
    customer_ref: str,
    amount_raw: str,
    method: str,
    terminal_ref: str = "",
    manager_approval: dict | None = None,
):
    """O cliente acertou (parte d)a conta. Em dinheiro, entra no turno ABERTO de quem recebeu.

    Em dinheiro não exige PIN (suprimento também não): a nota entra na gaveta e a
    contagem do fim do turno confere. O shop captura os intents ``account`` mais
    antigos inteiros até o valor e grava ``account_settled`` no livro na mesma
    transação.

    Pix, cartão e "outro" NÃO passam pela gaveta: nada no fim do turno confere
    que o dinheiro entrou. Sem segunda assinatura, a Caixa zerava a conta de
    qualquer cliente tocando "Pix" (beta 07/11: R$ 156,00 quitados sem cobrança
    nenhuma). Fora do dinheiro, o gerente assina, como na devolução e no estorno.
    """

    from shopman.shop.services import house_account
    from shopman.shop.services.pos import validate_manager_override

    method = str(method or "").strip().lower()
    approved_by = None
    if method and method != "cash":
        approved_by = validate_manager_override(
            manager_approval or {},
            operator_username=operator.get_username(),
            action="settle_account",
            message="Acerto fora do dinheiro precisa de um gerente.",
            recovery_required="Confira o Pix ou o comprovante da maquininha e chame um gerente para aprovar.",
        )
    # Em dinheiro isto GRAVA no livro da gaveta, então vale a mesma recusa das outras
    # mutações. Nos outros meios não há gaveta envolvida, e não há o que desambiguar.
    shift = current_shift(terminal_ref, strict=True) if method == "cash" else None
    try:
        return house_account.settle_account(
            customer_ref,
            parse_money_to_q(amount_raw),
            method,
            shift=shift,
            actor=operator,
            approved_by=approved_by,
        )
    except house_account.HouseAccountError as exc:
        raise POSError(str(exc)) from exc


#: As cédulas e moedas que o balcão pode pedir, do maior para o menor.
#:
#: Não é a lista do dinheiro brasileiro — é a lista do que se PEDE como troco.
#: R$ 50, R$ 100 e R$ 200 existem e não estão aqui: ninguém pede troco em nota
#: grande, é o oposto do problema. `shape` só diz o desenho do botão (retangular
#: para cédula, redondo para moeda), porque é assim que a mão reconhece no
#: balcão sem ler.
#:
#: ⚠️ Esta é a FONTE. A tela recebe a lista pela projection (`cash_management`)
#: em vez de repetir os números em TypeScript: duas listas viram uma divergência
#: no dia em que a moeda de R$ 0,25 sair de circulação, e o pedido passaria a
#: falar de um dinheiro que não existe.
CHANGE_DENOMINATIONS: tuple[dict, ...] = (
    {"q": 2000, "label": "20", "shape": "note"},
    {"q": 1000, "label": "10", "shape": "note"},
    {"q": 500, "label": "5", "shape": "note"},
    {"q": 200, "label": "2", "shape": "note"},
    {"q": 100, "label": "1", "shape": "coin"},
    {"q": 50, "label": "0,50", "shape": "coin"},
    {"q": 25, "label": "0,25", "shape": "coin"},
    {"q": 10, "label": "0,10", "shape": "coin"},
    {"q": 5, "label": "0,05", "shape": "coin"},
)

CHANGE_DENOMINATION_VALUES: frozenset[int] = frozenset(d["q"] for d in CHANGE_DENOMINATIONS)


def _clean_denominations(raw) -> list[int]:
    """As cédulas e moedas pedidas, em centavos, do maior para o menor.

    Lista vazia é um pedido completo — "me traz R$ 100" basta, e exigir escolha
    travaria a fila por um detalhe que o gerente resolve com o que tiver no
    cofre. O que NÃO se aceita é valor fora da lista: um pedido de R$ 0,03 não
    é um pedido, é um dedo errado, e ele viajaria calado até o balcão.
    """
    if not raw:
        return []
    if not isinstance(raw, (list, tuple)):
        raise POSError("Denominações inválidas.")
    limpas: set[int] = set()
    for item in raw:
        try:
            valor = int(item)
        except (TypeError, ValueError):
            raise POSError("Denominações inválidas.") from None
        if valor not in CHANGE_DENOMINATION_VALUES:
            raise POSError("Denominação que não existe no troco.")
        limpas.add(valor)
    return sorted(limpas, reverse=True)


@transaction.atomic
def request_change(
    *, operator, amount_raw="0", denominations=None, note: str = "", terminal_ref: str = ""
):
    """O operador PEDE troco (``change_requested``). Ninguém sai do balcão.

    Este é o ponto todo da feature: quando falta troco, o operador atravessava a
    loja com dinheiro até o cofre, por um trajeto que a câmera só cobre em parte.
    Se sumisse dinheiro ali, ninguém provava nem desprovava, e a falta só
    aparecia no fechamento, horas depois, misturada com o turno inteiro. Aqui o
    dinheiro fica onde está: o operador pede, alguém traz, e a troca acontece no
    balcão, à vista, entre duas pessoas.

    ⚠️ Um pedido NÃO mexe no saldo e nunca vai mexer. Trocar uma nota de R$ 50
    por cinco de R$ 10 é NET ZERO: o total da gaveta não muda. O lançamento tem
    ``amount_q = 0`` por construção (CheckConstraint do pacote); se isto tivesse
    valor, o esperado cairia por um dinheiro que nunca saiu e o turno fecharia
    com falta fantasma — foi exatamente o defeito que o PR #178 teve de desfazer.
    """
    amount_q = parse_money_to_q(amount_raw)
    # O VALOR é o pedido, e é exato. Antes havia um tipo "aproximado" ao lado de
    # "moedas" e "notas pequenas": quem ia buscar o troco lia "moedas" e tinha de
    # adivinhar quanto, e voltava com o que achou. Um número redondo pedido de
    # verdade é o que faz a viagem valer.
    if amount_q <= 0:
        raise POSError("Informe o valor do troco.")

    denominations = _clean_denominations(denominations)
    note = str(note or "").strip()[:120]

    from shopman.backstage.services.cash_change_alerts import notify_change_request

    shift = _open_shift_or_raise(operator, terminal_ref)
    alert = notify_change_request(shift=shift, operator=operator, amount_q=amount_q, denominations=denominations, note=note)
    return _record(
        "change_requested",
        shift=shift,
        operator=operator,
        payload={"amount_q": amount_q, "denominations": denominations, "note": note, "alert_id": alert.pk},
    )


def serve_change_request(
    *, operator, request_ref: str, manager_approval: dict | None = None, terminal_ref: str = ""
):
    """O gerente traz o troco e assina no balcão (``change_served``). A gaveta abre; o esperado, não.

    Mesma permissão de quem autoriza uma sangria (``cashman.adjust_shift``)
    porque a gaveta abre com dinheiro dentro e alguém de fora do turno mexe nela:
    sem a segunda assinatura, "atender um pedido" viraria um jeito de abrir a
    gaveta sem ninguém olhando — o buraco que este fluxo existe para fechar.
    """
    from shopman.shop.services.pos import manager_pin_checked_before_transaction, validate_manager_override

    # O PIN se confere antes da transação: dentro dela, a recusa desfazia o
    # registro do erro e a trava do gerente nunca armava.
    with manager_pin_checked_before_transaction(manager_approval), transaction.atomic():
        approved_by = validate_manager_override(
            manager_approval or {},
            operator_username=operator.get_username(),
            action="cash_change_request_serve",
        )

        shift = _open_shift_or_raise(operator, terminal_ref)
        request = _pending_request(shift, request_ref)
        entry = _record(
            "change_served",
            shift=shift,
            operator=operator,
            approved_by=approved_by,
            parent=request,
        )
        _resolve_change_alert(request, operator)
        return entry


@transaction.atomic
def cancel_change_request(*, operator, request_ref: str, terminal_ref: str = ""):
    """O operador achou troco na gaveta e o pedido não vale mais (``change_cancelled``).

    Sem esta saída o pendente fica pendurado para sempre, e uma lista com
    pedidos mortos é uma lista em que ninguém acredita — daí a próxima falta de
    troco volta a ser resolvida na caminhada até o cofre.
    """
    shift = _open_shift_or_raise(operator, terminal_ref)
    request = _pending_request(shift, request_ref)
    entry = _record("change_cancelled", shift=shift, operator=operator, parent=request)
    _resolve_change_alert(request, operator)
    return entry


def _resolve_change_alert(request, operator):
    from shopman.backstage.services.cash_change_alerts import resolve_change_request

    resolve_change_request(request=request, actor=operator.get_username())


def pending_change_requests(shift) -> list[dict]:
    """Os pedidos que ainda esperam alguém trazer o troco.

    O estado não mora em coluna: o pacote dobra ``change_requested`` com o
    ``change_served``/``change_cancelled`` que aponta para ele por ``parent``.
    """
    from shopman.cashman import services as cash

    if shift is None:
        return []
    return [r for r in cash.change_requests(shift) if r.get("status") == "pending"]


def _pending_request(shift, request_ref: str):
    """Acha o pedido pendente, ou explica qual dos dois erros aconteceu.

    Atendido/cancelado tem mensagem própria porque o caso real é duas pessoas na
    mesma tela: se o segundo toque dissesse "não encontrado", o gerente
    procuraria defeito no sistema em vez de ver que o pedido já foi resolvido.
    """
    from shopman.cashman.models import Entry

    entry_id = _int_or_none(request_ref)
    request = (
        Entry.objects.filter(pk=entry_id, shift=shift, kind=Entry.Kind.CHANGE_REQUESTED).first()
        if entry_id is not None
        else None
    )
    if request is None:
        raise POSError("Pedido de troco não encontrado.")
    state = change_request_state(shift, request.pk)
    if state.get("status") != "pending":
        raise POSError("Este pedido de troco já foi resolvido.")
    return request


def change_request_state(shift, entry_id: int) -> dict:
    """O estado dobrado de UM pedido de troco (pendente, atendido ou cancelado)."""
    from shopman.cashman import services as cash

    for request in cash.change_requests(shift):
        if request["entry_id"] == entry_id:
            return request
    return {"entry_id": entry_id}


def close_pendencies(shift, *, change_requests=None, cash_refunds=None) -> list[dict]:
    """O que ficou pendurado na gaveta e quem fecha precisa conferir (P2-11, WP-E11).

    Três coisas, todas lidas do servidor (estado compartilhado mora aqui, não no
    navegador de quem fecha):

    - **comanda que foi à cozinha e não foi paga** (``Session.data["fired_lines"]``
      numa sessão aberta do canal da gaveta): o cliente comeu, ou vai comer, e a
      conta não entrou;
    - **troco pedido e não atendido**: alguém espera cédula, e o pedido some da
      tela quando o turno fecha;
    - **devolução em dinheiro não feita**: o dinheiro do cliente está na gaveta e
      entra na contagem.

    Nada disso SEGURA o fechamento: a gerência pode fechar assim mesmo, mas só
    depois de ver cada item pelo nome. Cada item tem uma ``key`` estável; o PDV
    devolve as que mostrou (``acknowledged_pending``) e o servidor recusa o que a
    tela ainda não tinha mostrado. O valor é o de CADA registro, nunca uma soma.
    O estorno na maquininha fica de fora: não mexe na gaveta (a tela já avisa).

    ``change_requests`` e ``cash_refunds`` deixam a projeção do PDV, que já os leu,
    não ir ao banco de novo (o teto de consultas da leitura do terminal).
    """
    from shopman.utils.monetary import format_money

    if shift is None:
        return []
    if change_requests is None:
        change_requests = pending_change_requests(shift)
    if cash_refunds is None:
        from shopman.shop.services import payment as payment_service

        cash_refunds = payment_service.pending_cash_refunds(channel_ref=shift.terminal.channel_ref)

    out: list[dict] = []
    for tab in fired_open_tabs(shift.terminal.channel_ref):
        total = f" (R$ {format_money(tab['total_q'])})" if tab["total_q"] > 0 else ""
        out.append({
            "key": f"tab:{tab['ref']}",
            "kind": "kitchen_tab",
            "label": f"Comanda {tab['display']}",
            "detail": f"Foi à cozinha e não foi paga{total}.",
        })
    for request in change_requests:
        amount_q = int(request.get("amount_q") or 0)
        who = str(request.get("requested_by") or "")
        out.append({
            "key": f"change:{request.get('entry_id')}",
            "kind": "change_request",
            "label": f"Troco de R$ {format_money(amount_q)}" if amount_q > 0 else "Troco pedido",
            "detail": f"Pedido por {who} e ainda não atendido." if who else "Pedido e ainda não atendido.",
        })
    for refund in cash_refunds:
        out.append({
            "key": f"refund:{refund.order_ref}",
            "kind": "cash_refund",
            "label": f"Devolução da venda {refund.order_ref}",
            "detail": f"R$ {format_money(refund.amount_q)} do cliente ainda estão na gaveta.",
        })
    out.extend(_offline_sale_pendencies(shift))
    return out


def _offline_sale_pendencies(shift) -> list[dict]:
    """A venda guardada sem conexão num dispositivo do caixa (DEV-2026-298): nomeia, não segura a gaveta."""
    from django.utils.dateparse import parse_datetime
    from shopman.utils.formatting import format_clock
    from shopman.utils.monetary import format_money

    from shopman.backstage.services.pos_offline_queue import unsent_sales

    out: list[dict] = []
    for sale in unsent_sales(shift):
        captured = parse_datetime(str(sale.get("captured_at") or ""))
        when = f", cobrada às {format_clock(captured)}" if captured else ""
        todo = ("Recusada ao enviar: resolva nesse dispositivo." if sale.get("status") == "conflict"
                else "Ainda não enviada: abra o PDV nesse dispositivo para enviar.")
        out.append({
            "key": f"offline:{sale['device_id']}:{sale['id']}",
            "kind": "offline_sale",
            "label": f"Venda guardada em {sale['device_label'] or 'outro dispositivo'}",
            "detail": f"R$ {format_money(int(sale.get('total_q') or 0))}{when}. {todo}",
        })
    return out


def fired_open_tabs(channel_ref: str) -> list[dict]:
    """As comandas abertas do canal que já mandaram linha à cozinha: ``{ref, display, total_q}``.

    Uma consulta quando não há nenhuma (o caso comum); as linhas e os rótulos só
    quando há. O rótulo segue a ordem do quadro: o da sessão, o do cadastro, o ref.
    """
    from decimal import Decimal

    from shopman.orderman.models import Session
    from shopman.utils.monetary import monetary_mult

    from shopman.backstage.models import POSTab
    from shopman.shop.services import weighed_sale

    sessions = [
        session
        for session in Session.objects.filter(channel_ref=channel_ref, state="open", data__has_key="fired_lines")
        .prefetch_related("session_items")
        .order_by("opened_at", "pk")
        if (session.data or {}).get("fired_lines")
    ]
    if not sessions:
        return []
    refs = {str((s.data or {}).get("tab_ref") or s.handle_ref or "").strip() for s in sessions} - {""}
    labels = dict(POSTab.objects.filter(ref__in=refs).values_list("ref", "label")) if refs else {}
    out = []
    for session in sessions:
        data = session.data or {}
        ref = str(data.get("tab_ref") or session.handle_ref or "").strip()
        display = str(data.get("tab_display") or "").strip() or labels.get(ref) or (ref.lstrip("0") if ref.isdigit() else ref)
        total_q = sum(
            monetary_mult(Decimal(str(weighed_sale.qty_number(item.get("qty", 1)))), int(item.get("unit_price_q", 0)))
            for item in session.items
        )
        out.append({"ref": ref or session.session_key, "display": display or session.session_key, "total_q": max(0, int(total_q))})
    return out


def _close_pending_message(missing: list[dict]) -> str:
    names = ", ".join(item["label"] for item in missing)
    if len(missing) == 1:
        return f"1 pendência no caixa: {names}. Confira antes de fechar."
    return f"{len(missing)} pendências no caixa: {names}. Confira antes de fechar."


def close_cash_shift(
    *,
    actor_user,
    closing_amount_raw="0",
    notes: str = "",
    terminal_ref: str = "",
    manager_approval: dict | None = None,
    acknowledged_pending=None,
    noncash_count=None,
):
    """Fechamento cego da GAVETA no fim do expediente. Um caminho, um dono.

    Existiam dois: este e um ``close_blocking_shift`` "supervisório", que servia
    para destravar o beco em que a segunda pessoa do balcão caía — terminal com
    turno aberto de outra pessoa. Esse beco deixou de existir com a custódia na
    gaveta, e com ele o segundo caminho: fechar o caixa é uma coisa só.

    **Quem fecha é quem tem ``perform_closing``** (a gerência). Decisão do dono
    em 21/08/2026: a contagem é cega, então tecnicamente qualquer um poderia
    contar sem conseguir burlar — mas a responsabilidade começa na gerência. Não
    há mais exceção para "o dono do turno": a gaveta não tem dono.

    ⚠️ Consequência operacional: sem ninguém da gerência por perto, a gaveta fica
    aberta e as vendas do dia seguinte caem no turno de ontem. É o mesmo risco
    que já existe (há turno aberto no staging desde 19/08), agora com uma porta a
    menos. Afrouxar é uma linha: somar ``can_operate_pos`` ao teste abaixo.

    **Venda sem conexão "a conferir"** (dono, 03/11/2026): a venda cobrada por
    um preço que o catálogo não explica entrou (o dinheiro já estava na gaveta),
    mas o turno só fecha com o gerente: escolhido da lista, uma autorização, PIN
    conferido no servidor (``validate_manager_override``). A assinatura fica em
    cada pedido (``pos.offline.pricing.acknowledged_by``).

    **Cartão e Pix da venda mista** (dono, 16/12/2026, #5257): ``noncash_count`` é
    o que quem fecha digitou às cegas, o total do relatório de cada maquininha e o
    Pix atestado. Grava na mesma transação da contagem, com o veredito que só o
    dono lê (``services/cash_noncash``). Ausente, nada se grava.
    """
    from shopman.backstage.permissions import can_close_day
    from shopman.backstage.services import cash_noncash

    if not can_close_day(actor_user):
        raise POSPermissionError("Fechar o caixa é da gerência. Peça a quem fecha o dia.")
    noncash = cash_noncash.parse_count(noncash_count)

    shift = current_shift(terminal_ref, strict=True)
    if not shift:
        raise POSError("Caixa não aberto.")
    # O pendurado se confere ANTES do PIN do gerente: a recusa aqui não gasta
    # assinatura, e a tela relê a lista e mostra cada item pelo nome.
    seen = {str(key) for key in (acknowledged_pending or []) if str(key or "").strip()}
    missing = [item for item in close_pendencies(shift) if item["key"] not in seen]
    if missing:
        raise POSClosePending(_close_pending_message(missing), pendencies=missing)
    from shopman.shop.services import pos_offline_sale
    from shopman.shop.services.pos import manager_pin_checked_before_transaction, validate_manager_override

    # O PIN se confere antes da transação: dentro dela, a recusa desfazia o
    # registro do erro e a trava do gerente nunca armava.
    with manager_pin_checked_before_transaction(manager_approval), transaction.atomic():
        # De novo, com a linha do posto travada: a fila que um dispositivo grava agora
        # (``pos_offline_queue.save`` trava a mesma linha) ou já aparece aqui, ou espera.
        from shopman.backstage.models import Workstation

        Workstation.objects.select_for_update().filter(ref=shift.terminal.ref).first()
        missing = [item for item in close_pendencies(shift) if item["key"] not in seen]
        if missing:
            raise POSClosePending(_close_pending_message(missing), pendencies=missing)
        review = pos_offline_sale.review_sales(shift)
        if review:
            count = len({row["order_ref"] for row in review})
            approver = validate_manager_override(
                manager_approval or {},
                operator_username=actor_user.get_username(),
                action="cash_close_offline_review",
                message=(
                    "1 venda sem conexão está a conferir: o caixa só fecha com o gerente."
                    if count == 1
                    else f"{count} vendas sem conexão estão a conferir: o caixa só fecha com o gerente."
                ),
                recovery_required="Peça a um gerente para conferir as vendas e autorizar com o PIN ou o crachá.",
            )
            pos_offline_sale.acknowledge_review_sales(shift, approved_by=approver.get_username())
        _close(shift, actor=actor_user, counted_raw=closing_amount_raw, notes=notes)
        if noncash is not None:
            from shopman.cashman.exceptions import CashError

            try:
                cash_noncash.record_count(shift, actor=actor_user, count=noncash)
            except CashError as exc:
                raise POSError(exc.message) from exc
    return shift


def _close(shift, *, actor, counted_raw, notes: str) -> None:
    from shopman.cashman import services as cash
    from shopman.cashman.exceptions import CashError

    try:
        cash.close_shift(shift, counted_q=parse_money_to_q(counted_raw), actor=actor, notes=str(notes or "").strip())
    except CashError as exc:
        raise POSError(exc.message) from exc


def current_shift(terminal_ref: str = "", *, strict: bool = False):
    """O turno aberto da GAVETA em que se está trabalhando — ou ``None``.

    Dono único da pergunta "qual é o caixa aberto agora". Substituiu
    ``cash.open_shift_for(operator)``, que perguntava pela PESSOA: num balcão que
    se reveza, a segunda pessoa do dia não tinha turno seu e o sistema concluía
    que não havia caixa aberto.

    ⚠️ ``strict`` separa LEITURA de ESCRITA, e não "veio ref ou não". A leitura precisa
    devolver alguma coisa — derrubar o quadro do PDV por ambiguidade trocaria um
    problema por outro maior. A escrita precisa recusar: é onde o dinheiro anda, e
    escolher a gaveta errada com convicção é o modo de falha caro. Quem escreve passa
    ``strict=True`` (ver ``_open_shift_or_raise``).

    ⚠️ Sem ``terminal_ref``, ``resolve_terminal()`` devolve o primeiro terminal ativo.
    Com UMA gaveta isso é exato. Quando a loja tiver balcão + totem, quem chama
    precisa passar o ref — e é por isso que o parâmetro existe desde já, em vez
    de um default escondido que só quebraria no dia da segunda gaveta.
    """
    from shopman.cashman import services as cash

    return cash.open_shift_for_terminal(resolve_terminal(terminal_ref, strict=strict))


def resolve_terminal(terminal_ref: str = "", *, strict: bool = True):
    """A gaveta em que se está trabalhando. DONO ÚNICO da pergunta.

    ⚠️ Havia DOIS resolvers, e um segundo terminal cadastrado no Admin paralisava o
    PDV. A projection resolvia por `Terminal.default()` e mostrava `pdv-main`; toda
    mutação sem ref resolvia pelo primeiro ativo em ordem alfabética. Bastava a
    gerente cadastrar `balcao-2` em Equipamentos:

      * o turno abria em `pdv-main` (a tela mandava o ref que ela mostrava);
      * daí em diante, sangria, suprimento, gaveta, troco e devolução caíam em
        "Caixa não aberto";
      * review e close da venda davam 409 — NÃO SE VENDIA MAIS NADA;
      * e fechar o caixa não manda ref, então o turno aberto não podia ser fechado
        pela tela.

    O operador lia "abra o caixa antes de finalizar" numa tela que mostrava o caixa
    aberto. **Não havia saída pela UI.**

    ⚠️ **Falha fechado na ambiguidade.** Com 2+ gavetas ativas e ninguém dizendo qual,
    um resolver concordante ainda escolheria a errada COM CONVICÇÃO — os dois lados
    apontam para `balcao-2` consistentemente, e o operador do balcão 1 lança sangria na
    gaveta do balcão 2 sem erro nenhum. Em dinheiro, falha silenciosa é pior que falha
    ruidosa, e a régua da casa manda recusar aí. Levanta `POSTerminalAmbiguous` (409):
    o operador não errou nada, falta a loja dizer qual é o balcão dele.

    `strict=False` — o caminho de LEITURA, que resolve pelo cookie da estação — segue
    escolhendo, porque derrubar o quadro inteiro do PDV por ambiguidade trocaria um
    problema por outro maior. Quem recusa é a MUTAÇÃO, que é onde o dinheiro anda.

    Com UMA gaveta — o caso de hoje — nada muda.
    """
    from shopman.cashman.models import Terminal

    ref = str(terminal_ref or "").strip()
    if ref:
        terminal = Terminal.objects.filter(ref=ref, is_active=True).first()
        if terminal:
            return terminal
        # ⚠️ `strict` separa duas coisas que parecem uma. Um ref VINDO DO PAYLOAD é
        # uma afirmação de quem chama: se não existe, o pedido está errado e tem de
        # ser recusado. Um ref vindo do COOKIE DE ESTAÇÃO é contexto ambiente — o
        # dispositivo pode ter sido provisionado com um terminal que depois foi
        # desativado ou renomeado, e derrubar o PDV inteiro por causa disso seria
        # trocar um problema por outro maior.
        if strict:
            raise POSError("Terminal POS inválido.")

    ativos = list(Terminal.objects.filter(is_active=True).order_by("ref")[:2])
    if strict and len(ativos) > 1:
        raise POSTerminalAmbiguous(
            "Mais de um caixa ativo. Diga em qual balcão você está para continuar."
        )
    return ativos[0] if ativos else Terminal.default()



def cash_movement_receipt_payload(*, operator, entry_id: int, reprint: bool = False, terminal_ref: str = "") -> dict:
    """Bytes do comprovante de sangria/suprimento, prontos para o agente do balcão imprimir.

    O servidor compõe a partir da linha do livro; a tela só relaia. Devolve
    base64 porque JSON não carrega byte cru, e o caminho todo (tela → agente) já
    é JSON.
    """
    import base64

    from django.conf import settings

    from shopman.backstage.services.receipt_escpos import cash_movement_receipt
    from shopman.backstage.services.receipt_verify import code_for

    entry = _movement_entry(operator, entry_id, terminal_ref)
    code = code_for(entry.pk)
    # A URL sai do host canônico do Admin, não de uma constante inventada.
    #
    # O fallback mora AQUI e não no setting: `SHOPMAN_ADMIN_HOST` também decide
    # que a raiz daquele host redireciona para /admin/, e embutir o host da API
    # nele faria a raiz de `api.` virar porta de Admin — comportamento novo que
    # ninguém pediu. Para o papel, porém, `api.` serve: lá /admin/ responde, e um
    # QR que abre em api. é melhor que um QR mudo.
    host = (
        str(getattr(settings, "SHOPMAN_ADMIN_HOST", "") or "").strip()
        or str(getattr(settings, "SHOPMAN_OPERATOR_API_HOST", "") or "").strip()
    )
    verify_url = f"https://{host}/admin/cash/receipt/{code}/" if host else code
    payload = cash_movement_receipt(entry, verify_code=code, verify_url=verify_url, reprint=reprint)
    return {
        "entry_id": entry.pk,
        # O id do lançamento no título cruza o log do agente com o livro (#5652).
        "title": f"comprovante:{MOVEMENT_API_BY_KIND[entry.kind]}:{entry.pk}",
        "payload_b64": base64.b64encode(payload).decode("ascii"),
        "verify_code": code,
    }


def _receipt_result_statuses() -> tuple[str, ...]:
    """O que o balcão pode dizer sobre o papel — a lista é do pacote.

    ``pending`` não entra: é o estado de quem ainda não disse nada, e "dizer que
    não disse" seria linha vazia no livro. A validação aqui existe para a
    mensagem ser do dialeto do balcão; quem recusa de verdade é o único escritor
    (``cashman.services.record``), que lê a MESMA lista.
    """
    from shopman.cashman.models import Entry

    return tuple(sorted(Entry.RECEIPT_STATUSES))


def record_receipt_result(
    *,
    operator,
    entry_id: int,
    status: str,
    detail: str = "",
    terminal_ref: str = "",
    reprint: bool = False,
    job_id: str = "",
    paper_reason: str = "",
):
    """Grava o que ACONTECEU com o papel (``receipt_result`` apontando para a sangria/suprimento).

    ⚠️ Só o balcão sabe se imprimiu — quem manda ao agente é o navegador. Sem
    este registro, papel que faltou pareceria papel que alguém escondeu, e a
    sangria voltaria a não ter testemunha.

    SEMPRE acrescenta, sem ler antes (#5652): cada resposta do balcão é um fato
    (a segunda via que falhou depois do papel impresso também), e livro é livro.
    Quem não pode voltar atrás é a LEITURA (:func:`receipt_status_for`, o estado
    mais forte entre os filhos), não a escrita. Sem leitura antes da escrita não
    há janela de corrida, e o efeito no saldo é ZERO por construção.
    """
    if status not in _receipt_result_statuses():
        raise POSError("Resultado de impressão inválido.")

    from shopman.backstage.services import cash_paper

    entry = _movement_entry(operator, entry_id, terminal_ref)
    result = _record(
        "receipt_result",
        shift=entry.shift,
        operator=operator,
        parent=entry,
        payload={
            "status": status,
            "detail": str(detail or "").strip()[:200],
            "reprint": bool(reprint),
            "job_id": str(job_id or "").strip()[:80],
            "paper_reason": str(paper_reason or "").strip()[:200],
        },
    )
    # O balcão respondeu: o alerta de comprovante sem resposta, se nasceu, fecha.
    cash_paper.resolve(entry)
    return result


#: Do papel mais provado ao menos: o que já saiu não volta atrás por uma segunda via que falhou.
RECEIPT_STRENGTH = ("printed", "sent", "failed", "skipped")


def receipt_status_for(entry):
    """O ``receipt_result`` que diz o estado do papel desta linha, ou ``None`` (sem confirmação).

    É o de estado mais forte entre os filhos (``printed`` > ``sent`` > ``failed`` >
    ``skipped``) e, no empate, o primeiro: "impresso às 14:02" é quando o papel
    saiu, não quando saiu a segunda via. A única leitura do papel do caixa: a
    conferência do comprovante e o fechamento leem daqui.
    """
    from shopman.cashman.models import Entry

    best, best_rank = None, len(RECEIPT_STRENGTH)
    for result in entry.children.filter(kind=Entry.Kind.RECEIPT_RESULT).order_by("at", "id"):
        status = (result.payload or {}).get("status")
        rank = RECEIPT_STRENGTH.index(status) if status in RECEIPT_STRENGTH else len(RECEIPT_STRENGTH)
        if rank < best_rank:
            best, best_rank = result, rank
    return best


def _movement_entry(operator, entry_id: int, terminal_ref: str = ""):
    """A sangria/suprimento pedida, presa aos turnos DAQUELA GAVETA.

    A regra continua sendo "ninguém tira comprovante de caixa alheio"; o que
    mudou é o que *alheio* quer dizer. Era ``shift__operator=operator`` — o
    turno da pessoa. Num balcão que se reveza dentro de um turno só, isso
    recusaria a segunda via de uma sangria que a colega lançou meia hora antes,
    na MESMA gaveta. Alheio agora é outra gaveta: o balcão não imprime o
    comprovante do totem.

    ``operator`` fica na assinatura porque quem chama já o tem e o gate de
    permissão é dele; a busca, essa, é pela gaveta.

    Não exige turno aberto: o navegador pode confirmar a impressão (ou pedir a
    segunda via) depois de o turno fechar, e o pacote aceita ``receipt_result``
    em turno fechado exatamente por isso.
    """
    from shopman.cashman.models import Entry

    entry = (
        Entry.objects.filter(
            pk=_int_or_none(entry_id),
            shift__terminal=resolve_terminal(terminal_ref),
            kind__in=list(MOVEMENT_KIND_BY_API.values()),
        )
        .select_related("shift", "shift__terminal", "operator", "approved_by")
        .first()
    )
    if entry is None:
        raise POSError("Movimento não encontrado nesta gaveta.")
    return entry


def _open_shift_or_raise(operator, terminal_ref: str = ""):
    """O turno aberto DESTA gaveta.

    ⚠️ `terminal_ref` atravessa daqui até `resolve_terminal`, e é essa canalização que
    permite falhar fechado com duas gavetas ativas. Antes, as onze funções de caixa
    chamavam `current_shift()` sem ref: com 2+ gavetas e nenhuma estação vinculada, o
    resolver escolhia uma COM CONVICÇÃO e o operador do balcão 1 lançava sangria na
    gaveta do balcão 2 sem erro nenhum. Em dinheiro, falha silenciosa é pior que falha
    ruidosa.
    """
    shift = current_shift(terminal_ref, strict=True)
    if not shift:
        raise POSError("Caixa não aberto.")
    return shift


def _record(kind, **kwargs):
    """``cashman.services.record`` com a recusa traduzida para o dialeto da superfície."""
    from shopman.cashman import services as cash
    from shopman.cashman.exceptions import CashError

    try:
        return cash.record(kind, **kwargs)
    except CashError as exc:
        raise POSError(exc.message) from exc


def _int_or_none(value) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(value)
    except (TypeError, ValueError):
        # silêncio-deliberado: número torto vale como ausente; quem chama trata o None
        return None
