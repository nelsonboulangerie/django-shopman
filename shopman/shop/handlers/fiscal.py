"""
Fiscal handlers — emissão e cancelamento de NFC-e.

Tratamento de erro de produção:
- Rejeição da SEFAZ por GTIN → reemite na hora com "SEM GTIN", marca o
  produto e alerta (``_reemit_without_rejected_gtin``): o GTIN nunca trava a venda.
- Falha de transporte/5xx/processando → ``DirectiveTransientError`` (retry com
  backoff); rejeição/payload/4xx → ``DirectiveTerminalError`` (visível na fila).
- Retry NUNCA re-POSTa cego: consulta ``query_status`` primeiro. Um timeout
  pós-emissão deixa a nota autorizada na SEFAZ com o mesmo ``ref`` — o re-POST
  responderia 422 ("referência já utilizada") para sempre e a nota ficaria órfã.

O registro de autoridade da nota é o ``FiscalDocument`` do fiscalman (D-037,
#3428): a linha nasce ``pending`` ANTES do POST e a autorização, a consulta e o
cancelamento gravam nela (``shopman.fiscalman.services``), e quem lê a nota
a lê dali (``services/fiscal.note``). ``Order.data`` não guarda a nota (#3448).
"""

from __future__ import annotations

import logging
import re

from shopman.fiscalman import services as fiscal_documents
from shopman.fiscalman.contracts import FiscalBackend, FiscalCancellationResult, FiscalDocumentResult
from shopman.fiscalman.models import FiscalDocument
from shopman.orderman.exceptions import DirectiveTerminalError, DirectiveTransientError
from shopman.orderman.models import Directive

from shopman.shop.directives import FISCAL_CANCEL_NFCE, FISCAL_CONFIRM_CONTINGENCY, FISCAL_EMIT_NFCE

logger = logging.getLogger(__name__)

# Códigos que retry pode curar: transporte fora do ar, 5xx, rate limit e
# "processando_autorizacao" (async da SEFAZ). Qualquer 4xx/payload é terminal.
_TRANSIENT_PREFIXES = ("focus_nfe_http_5",)
_TRANSIENT_CODES = {
    "focus_nfe_http_error",
    "focus_nfe_http_429",
    "focus_nfe_http_408",
    "focus_nfe_processing",
}
_REFERENCE_CONFLICT_CODES = {"focus_nfe_http_422"}


def _is_transient(error_code: str | None) -> bool:
    code = str(error_code or "")
    return code in _TRANSIENT_CODES or code.startswith(_TRANSIENT_PREFIXES)


# A SEFAZ aponta o item pelo número dele na nota: "[nItem:3]" / "[nItem: 3]".
_ITEM_NUMBER = re.compile(r"nItem\s*:\s*(\d+)", re.IGNORECASE)

_NOT_NOTE_ITEM_SKUS = frozenset({"__DELIVERY_FEE__", "__OTHER_EXPENSE__"})
_NOT_NOTE_ITEM_TYPES = frozenset({"delivery_fee", "other_expense"})


def _is_note_item(item: dict) -> bool:
    """A linha vira item da nota e conta no nItem? A taxa de entrega nunca conta.

    Ela vira frete ou, na nota presencial, outras despesas. Mesma regra do adapter
    (``fiscal_focusnfe._build_nfce_payload``), que numera só a mercadoria: contar a
    taxa apontava o produto vizinho, e o GTIN certo dele é que saía da nota.
    """
    meta = item.get("meta") or {}
    return item.get("sku") not in _NOT_NOTE_ITEM_SKUS and meta.get("type") not in _NOT_NOTE_ITEM_TYPES


def _items_with_rejected_gtin(items: list[dict], sefaz_message: str) -> list[dict]:
    """Itens cujo GTIN sai da nota: o apontado pela SEFAZ, ou todos que o levam."""
    with_gtin = [item for item in items if str(item.get("gtin") or "").strip()]
    match = _ITEM_NUMBER.search(sefaz_message)
    if match:
        merchandise = [item for item in items if _is_note_item(item)]
        number = int(match.group(1))
        if 1 <= number <= len(merchandise):
            pointed = merchandise[number - 1]
            if str(pointed.get("gtin") or "").strip():
                return [pointed]
    return with_gtin


class NFCeEmitHandler:
    """Directive handler para emissão de NFC-e. Topic: fiscal.emit_nfce"""

    topic = FISCAL_EMIT_NFCE
    # A transient fiscal outage gets a bounded recovery window (~64 minutes),
    # always querying the same reference before another emission attempt.
    retry_delays_seconds = (30, 60, 120, 300, 600, 900, 1800)

    def on_terminal_failure(self, *, message: Directive) -> None:
        from shopman.shop.services.observability import create_operator_alert

        order_ref = str((message.payload or {}).get("order_ref") or "")
        if self._undone_before_any_emission(order_ref, message):
            return
        create_operator_alert(
            type="fiscal_emit_failed", severity="critical", order_ref=order_ref,
            message=(
                f"A NFC-e do pedido {order_ref} não foi autorizada depois de {message.attempts} "
                "tentativa(s). Abra o pedido e toque em Reprocessar NFC-e; se falhar de novo, "
                "chame o contador."
            ),
            dedupe_key=f"fiscal_emit_failed:{order_ref}",
        )

    @staticmethod
    def _undone_before_any_emission(order_ref: str, message: Directive) -> bool:
        """Venda desfeita antes da 1ª tentativa: a recusa É o desfecho certo.

        Na 1ª execução (``attempts == 1``) nenhum POST aconteceu, então não há
        nota que possa ter ficado autorizada sem chave — não há o que o
        operador conferir. Alertar ``fiscal_emit_failed`` aqui só ensinava o
        balcão a ignorar o alerta que importa. Com ``attempts > 1`` (retry, ou
        emissão reaberta por ``fiscal.cancel`` para consulta) o alerta fica:
        pode haver nota órfã.
        """
        from shopman.orderman.models import Order

        if int(message.attempts or 0) > 1:
            return False
        status = Order.objects.filter(ref=order_ref).values_list("status", flat=True).first()
        if status is None:
            return False
        document = fiscal_documents.document_for(order_ref)
        return (
            status in (Order.Status.CANCELLED, Order.Status.RETURNED)
            and not (document is not None and document.access_key)
        )

    def __init__(self, backend: FiscalBackend):
        self.backend = backend

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        payload = message.payload
        order_ref = payload["order_ref"]

        try:
            order = Order.objects.get(ref=order_ref)
        except Order.DoesNotExist as exc:
            raise DirectiveTerminalError("Order not found") from exc

        document = fiscal_documents.document_for(order_ref)
        if document is not None and document.access_key:
            # A nota já existe (emitida por outro caminho, adotada num retry, ou
            # por uma directive irmã). O processo anterior pode ter morrido
            # depois de gravá-la e antes dos passos seguintes (#3463): sair só
            # com o e-mail perdia o cancelamento do pedido desfeito, a DANFE da
            # entrega e o aviso ao cliente. Cada passo tem a própria
            # idempotência: o e-mail (``nfce_email_sent_at``), o cancelamento
            # (um vivo por pedido, ``fiscal.cancel``), a DANFE (o carimbo de
            # impressa) e o aviso (a reserva no pedido).
            self._after_authorized(order)
            return

        # attempts > 1 (não > 0): o dispatcher incrementa attempts para 1 ANTES
        # de chamar o handler, então a PRIMEIRA execução já chega com attempts=1;
        # só a partir da 2ª (re-claim após transiente) é retry de verdade — e
        # só então pode existir um POST anterior com a resposta perdida.
        # A linha ``pending`` do documento diz o mesmo sem depender da contagem:
        # ela é gravada antes do POST e só sai de ``pending`` com a nota
        # confirmada, então um processo que morreu depois da autorização, uma
        # resposta perdida ou uma recusa a deixam para trás. O reprocesso
        # (``fiscal_emit``) nasce com attempts=1 e, sem esta guarda, re-POSTaria.
        retried = int(getattr(message, "attempts", 0) or 0) > 1
        left_pending = document is not None and document.status == FiscalDocument.Status.PENDING

        if order.status in (Order.Status.CANCELLED, Order.Status.RETURNED):
            # Venda desfeita enquanto a emissão estava em retry: o POST anterior
            # pode ter AUTORIZADO a nota (timeout pós-emissão). Recusar sem
            # consultar deixava nota válida na SEFAZ sem chave no pedido e sem
            # cancelamento — ``fiscal.cancel`` não age sem a chave. Nunca POSTa
            # para pedido desfeito: só consulta, adota e cancela.
            if (retried or left_pending) and self._adopt_for_cancellation(order, order_ref):
                return
            raise DirectiveTerminalError(
                f"Pedido {order_ref} está {order.status}: não emitir NFC-e."
            )

        # A linha nasce ANTES do POST e fica gravada mesmo que o processo morra
        # com a nota autorizada no provedor: é ela que o reenvio acha. Quem não a
        # criou agora não é o primeiro a tentar esta referência (processo
        # anterior, retry, ou um concorrente neste instante): consulta antes de
        # re-POSTar com o mesmo ref.
        _document, opened_now = fiscal_documents.open_pending(order_ref)
        if retried or not opened_now:
            if self._adopt_existing(order, order_ref):
                return

        result = self._emit(order_ref, payload)
        result = self._reemit_without_rejected_gtin(message, order_ref, payload, result)

        if result.success:
            self._record(order, result)
            self._after_authorized(order)
            return

        if result.error_code in _REFERENCE_CONFLICT_CODES:
            # "Referência já utilizada": a nota EXISTE no Focus — adotar.
            if self._adopt_existing(order, order_ref):
                return
            self._refuse(message, f"ref em conflito e consulta não autorizada ({result.error_message})")

        if _is_transient(result.error_code):
            raise DirectiveTransientError(
                f"NFC-e emission transient ({result.error_code}): {result.error_message}"
            )
        if result.error_code == "focus_nfe_invalid_payload":
            from shopman.shop.services.observability import record_integration_failure

            record_integration_failure(
                provider="fiscal", operation="emit_nfce",
                detail=f"Pedido {order_ref}: {result.error_message}",
                context={"order_ref": order_ref, "error_code": result.error_code},
            )
        self._refuse(message, result.error_message or "")

    def _refuse(self, message: Directive, answer: str) -> None:
        """A emissão recusada: grava a resposta do emissor num campo e encerra.

        ``emitter_answer`` no payload da própria directive é o que o Gestor lê
        para dizer o motivo na linha "NFC-e não autorizada"
        (``backstage/projections/order_pending.fiscal_failure_reason``). Antes
        ele recortava o motivo de ``last_error`` por um prefixo de texto, e
        mudar a frase aqui apagava o motivo da tela em silêncio. O reprocesso
        reconstrói o payload, e a resposta velha sai junto. ``last_error``
        segue com a frase inteira, para o log e o Admin.
        """
        payload = {**(message.payload or {}), "emitter_answer": str(answer or "").strip()}
        Directive.objects.filter(pk=message.pk).update(payload=payload)
        message.payload = payload
        # A linha do documento fica ``pending``: "recusada" e "resposta perdida
        # depois de autorizar" não se distinguem daqui (revisão do #3460), e o
        # reprocesso consulta antes de reenviar a referência.
        raise DirectiveTerminalError(f"NFC-e emission failed: {answer}")

    def _emit(self, order_ref: str, payload: dict) -> FiscalDocumentResult:
        return self.backend.emit(
            reference=order_ref, items=payload["items"],
            customer=payload.get("customer"), payment=payload["payment"],
            additional_info=payload.get("additional_info"),
            delivery=payload.get("delivery"),
            intermediary=payload.get("intermediary"),
        )

    def _reemit_without_rejected_gtin(
        self, message: Directive, order_ref: str, payload: dict, result: FiscalDocumentResult,
    ) -> FiscalDocumentResult:
        """SEFAZ recusou o GTIN → a mesma nota sai de novo com "SEM GTIN".

        Decisão do dono (24/09/2026): o GTIN nunca trava a venda. Para cada
        rejeição de GTIN (``services.fiscal.SEFAZ_GTIN_REJECTION_CODES``):

        1. o item culpado sai "SEM GTIN" — o apontado por ``[nItem:N]`` na
           mensagem da SEFAZ; sem apontamento (ou apontando item que não levava
           GTIN), TODOS os itens que levavam GTIN;
        2. o produto ganha ``metadata['gtin_nf_rejected']`` — dali em diante
           ``_trusted_gtin`` o manda "SEM GTIN" em toda nota, até alguém
           conferir a embalagem e limpar a marca;
        3. o payload da directive é regravado, para que um retry transiente
           depois daqui também saia "SEM GTIN";
        4. a nota é reenviada com a MESMA referência: nota rejeitada não fica
           na SEFAZ, e a Focus aceita o reenvio da ref em ``erro_autorizacao``
           (só recusa ref já autorizada — ``already_processed``).

        Repete enquanto a SEFAZ acusar outro item (ela aponta um por vez);
        termina porque cada volta tira ao menos um GTIN. Rejeição que não é de
        GTIN, ou GTIN que já não está na nota (889, por exemplo), volta ao
        caminho de sempre. Ao fim, um alerta diz qual produto e qual código.
        """
        from shopman.shop.services import fiscal as fiscal_service

        stripped: list[dict] = []
        while not result.success:
            code = fiscal_service.sefaz_gtin_rejection_code(result.error_code)
            if not code:
                break
            items = payload.get("items") or []
            targets = _items_with_rejected_gtin(items, result.error_message or "")
            if not targets:
                break
            for item in targets:
                sku = str(item.get("sku") or "")
                gtin = str(item.get("gtin") or "")
                item["gtin"] = ""
                fiscal_service.mark_gtin_rejected(
                    sku, gtin=gtin, code=code, reason=result.error_message or "", order_ref=order_ref,
                )
                stripped.append({
                    "sku": sku, "name": str(item.get("name") or sku), "gtin": gtin,
                    "code": code, "reason": result.error_message or "",
                })
            Directive.objects.filter(pk=message.pk).update(payload=payload)
            message.payload = payload
            logger.warning(
                "fiscal.emit: GTIN recusado pela SEFAZ (%s), reenviando SEM GTIN order=%s skus=%s",
                code, order_ref, [item.get("sku") for item in targets],
            )
            result = self._emit(order_ref, payload)

        if stripped:
            self._alert_gtin_rejected(order_ref, stripped, result)
        return result

    @staticmethod
    def _alert_gtin_rejected(order_ref: str, stripped: list[dict], result: FiscalDocumentResult) -> None:
        """Um alerta por produto: cada um tem o seu gesto no Catálogo e fecha sozinho.

        O alerta leva ao produto ("Conferir o GTIN no Catálogo"), onde o gestor
        corrige o código lido na embalagem ou confirma que ele sai sem GTIN
        (``backstage.services.catalog._settle_rejected_gtin``).
        """
        from shopman.shop.services import fiscal as fiscal_service
        from shopman.shop.services.observability import create_operator_alert

        outcome = (
            "A nota saiu de novo sem GTIN e foi autorizada."
            if result.success
            else "A nota foi enviada de novo sem GTIN e ainda não foi autorizada: "
            "abra o pedido e toque em Reprocessar NFC-e."
        )
        seen: set[str] = set()
        for row in stripped:
            if row["sku"] in seen:
                continue
            seen.add(row["sku"])
            create_operator_alert(
                type="fiscal_gtin_rejected",  # == fiscal_service.GTIN_REJECTED_ALERT_TYPE (literal para a varredura de tipos)
                severity="warning",
                message=(
                    f"A SEFAZ recusou o GTIN {row['gtin']} de {row['name']} (SKU {row['sku']}) "
                    f"na NFC-e do pedido {order_ref} (rejeição {row['code']}). {outcome} "
                    "Até alguém conferir, esse produto sai sem GTIN nas notas e a venda segue. "
                    "Abra o produto no Catálogo e compare com o código da embalagem."
                ),
                order_ref=order_ref,
                dedupe_key=fiscal_service.gtin_rejected_alert_dedupe_key(order_ref, row["sku"]),
            )

    def _adopt_existing(self, order, order_ref: str) -> bool:
        """Consulta o Focus pelo ref; se autorizada, adota a nota existente.

        ``True`` quando adotou. Consulta que ainda não sabe (nota em
        processamento na SEFAZ, Focus fora, 5xx, rate limit) levanta
        ``DirectiveTransientError``: a nota pode existir, e re-POSTar a mesma
        referência só colhe o 422 de "referência já utilizada", que virava
        falha terminal e deixava o pedido sem chave. ``False`` só quando a
        consulta respondeu que não há nota autorizada (não encontrada ou
        rejeitada): aí reenviar a referência é seguro.
        """
        query = getattr(self.backend, "query_status", None)
        if query is None:
            return False
        status = query(reference=order_ref)
        if status.success and status.access_key:
            self._record(order, status)
            self._after_authorized(order)
            logger.info("fiscal.emit: nota existente adotada via consulta order=%s", order_ref)
            return True
        if _is_transient(status.error_code):
            raise DirectiveTransientError(
                f"NFC-e do pedido {order_ref} sem resposta definitiva na consulta "
                f"({status.error_code}): consultar de novo antes de reenviar."
            )
        return False

    def _adopt_for_cancellation(self, order, order_ref: str) -> bool:
        """Pedido desfeito com POST anterior: a nota existe? Então adote e cancele.

        ``True`` quando adotou (a directive de emissão termina ``done`` e a de
        cancelamento fica na fila). Nota ainda em processamento ou Focus fora é
        transiente: consultar de novo, porque recusar agora é o que deixava a
        nota órfã. Sem nota, ``False`` — a recusa terminal segue no chamador.
        """
        query = getattr(self.backend, "query_status", None)
        if query is None:
            return False
        status = query(reference=order_ref)
        if status.success and status.access_key:
            self._record(order, status)
            self._after_authorized(order)
            logger.warning(
                "fiscal.emit: nota autorizada de pedido desfeito adotada para cancelamento order=%s",
                order_ref,
            )
            return True
        if _is_transient(status.error_code):
            raise DirectiveTransientError(
                f"Pedido {order_ref} desfeito com NFC-e sem resposta ({status.error_code}): "
                "consultar de novo antes de encerrar."
            )
        return False

    def _after_authorized(self, order) -> None:
        """Nota gravada: pedido vivo recebe o e-mail; pedido desfeito, o cancelamento.

        A venda pode ter sido desfeita com o POST em voo — ``_on_cancelled``
        chamou ``fiscal.cancel`` quando ainda não havia chave, e ninguém mais
        pediria o cancelamento desta nota. O status vem da linha, não do
        objeto lido no início do ``handle``.
        """
        from shopman.orderman.models import Order

        order.status = Order.objects.values_list("status", flat=True).get(pk=order.pk)
        if order.status in (Order.Status.CANCELLED, Order.Status.RETURNED):
            from shopman.shop.services import fiscal

            fiscal.cancel(order)
            return
        self._send_receipt_email(order)
        # A DANFE da entrega sai pela impressora do despacho, e quem sabe
        # imprimir é o backstage: o shop só anuncia.
        from shopman.shop.signals import nfce_authorized

        nfce_authorized.send(sender=type(self), order=order)
        self._notify_online_customer(order)

    @staticmethod
    def _notify_online_customer(order) -> None:
        """Pedido da loja online: a nota vai ao cliente, e numa mensagem só.

        Decisões do dono (25/09/2026): a loja online não imprime nem pede e-mail;
        a nota chega DIGITAL — na página do pedido e com o link da DANFE pela
        cadeia de avisos do pedido (WhatsApp primeiro). E menos mensagens: o link
        vai DENTRO da mensagem de status que ainda vai sair (pronto, saiu,
        entregue); o aviso avulso ``fiscal_note_ready`` só sai quando a nota
        autoriza depois da última delas. Quem decide é
        ``notification.send_fiscal_note_unless_carried`` (só o canal da loja: o
        balcão entrega a nota no papel ou no e-mail que o operador anotou, e o
        marketplace não é contato nosso).

        Best-effort, como o e-mail: a nota já existe, e o aviso não pode derrubar
        a directive de emissão. A menção é reservada no pedido, então o retry da
        directive não repete a mensagem.
        """
        try:
            from shopman.shop.services import notification

            notification.send_fiscal_note_unless_carried(order)
        except Exception:
            logger.warning("fiscal.notify: aviso da nota não agendado order=%s", order.ref, exc_info=True)

    def _send_receipt_email(self, order) -> None:
        """Nota autorizada + cliente pediu e-mail → o Focus envia (DANFE + XML).

        Best-effort de propósito: a nota JÁ EXISTE — falha de e-mail não pode
        derrubar a directive de emissão nem provocar retry que re-POSTaria o
        ref. O reenvio manual mora nas "Últimas vendas" do PDV. Idempotente por
        ``nfce_email_sent_at`` (o carimbo só entra quando o Focus aceitou).
        """
        send = getattr(self.backend, "send_email", None)
        if send is None:
            return
        data = order.data or {}
        if data.get("nfce_email_sent_at"):
            return
        receipt = data.get("receipt") or {}
        wants_email = receipt.get("mode") == "email" or "email" in (receipt.get("channels") or [])
        email = str(receipt.get("email") or (data.get("customer") or {}).get("email") or "").strip()
        if not (wants_email and email):
            return
        try:
            ok, message = send(reference=order.ref, emails=[email])
        except Exception as exc:
            logger.warning("fiscal.email: envio falhou order=%s", order.ref, exc_info=True)
            self._alert_email_failed(order, email, str(exc) or exc.__class__.__name__)
            return
        if not ok:
            logger.warning("fiscal.email: Focus recusou order=%s: %s", order.ref, message)
            self._alert_email_failed(order, email, message)
            return
        from django.db import transaction
        from django.utils import timezone
        from shopman.orderman.models import Order

        with transaction.atomic():
            locked = Order.objects.select_for_update().get(pk=order.pk)
            fresh = dict(locked.data or {})
            fresh["nfce_email_sent_at"] = timezone.now().isoformat()
            locked.data = fresh
            locked.save(update_fields=["data", "updated_at"])
        order.data = fresh
        logger.info("fiscal.email: enviado via Focus order=%s", order.ref)

    @staticmethod
    def _alert_email_failed(order, email: str, reason: str) -> None:
        """O cliente pediu a nota por e-mail e o envio não saiu — o balcão precisa saber.

        A nota está autorizada e o retry não pode ser automático (re-POSTar o ref
        traria 422), então o único caminho é humano: reenviar pelas "Últimas
        vendas" do PDV. Um ``logger.warning`` não chega a ninguém no balcão.
        """
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type="fiscal_email_failed",
            severity="warning",
            message=(
                f"A NFC-e do pedido {order.ref} foi autorizada, mas o envio para "
                f"{email} FALHOU ({reason}). O cliente pediu a nota por e-mail e não "
                "recebeu. Reenviar pelas Últimas vendas do PDV."
            ),
            order_ref=order.ref,
            dedupe_key=f"fiscal_email_failed:{order.ref}",
        )

    @staticmethod
    def _record(order, result: FiscalDocumentResult) -> None:
        """Grava a nota no ``FiscalDocument``, a autoridade dela (D-037).

        A autorização completa a MESMA linha que o ``open_pending`` abriu; chave
        diferente para a mesma referência é recusa terminal (duas notas para um
        pedido). Nada da nota vai para ``order.data`` (#3448): o JSON do pedido
        tem muitos donos e gravações concorrentes, e a nota não mora nele.
        """
        from django.db import transaction

        from shopman.shop.services import fiscal_contingency

        with transaction.atomic():
            try:
                fiscal_documents.record_authorized(order.ref, result)
            except fiscal_documents.FiscalDocumentConflict as exc:
                raise DirectiveTerminalError(f"NFC-e do pedido {order.ref}: {exc}") from exc
            # Nota em contingência: a chave existe e a bobina sai, mas a SEFAZ
            # ainda não autorizou. A pendência e a conferência entram na MESMA
            # transação da chave: o retry acha a chave e não grava mais nada.
            if fiscal_contingency.is_pending_result(result):
                fiscal_contingency.mark_pending(order)

        # A nota da entrega nasce com a sacola pronta e a DANFE vai dentro
        # dela: o Gestor precisa saber AGORA, não no próximo poll.
        from shopman.shop.handlers._sse_emitters import emit_fiscal_update

        emit_fiscal_update(order)


class NFCeCancelHandler:
    """Directive handler para cancelamento de NFC-e. Topic: fiscal.cancel_nfce"""

    topic = FISCAL_CANCEL_NFCE
    # O emissor fora do ar tem a janela inteira do cancelamento (art. 35, 30
    # min): a régua soma ~33 min. Passada a janela, a próxima tentativa vira a
    # pendência da nota de estorno (``cancellation_path``), não recusa da SEFAZ.
    retry_delays_seconds = (30, 60, 120, 300, 600, 900)

    def __init__(self, backend: FiscalBackend):
        self.backend = backend

    def on_terminal_failure(self, *, message: Directive) -> None:
        """A tentativa acabou e a nota segue autorizada: o operador PRECISA saber.

        Vale para a recusa e para o emissor que não respondeu em nenhuma
        tentativa da régua. Nota já cancelada, ou pedido sem nota, não alerta.
        """
        from shopman.orderman.models import Order

        order_ref = str((message.payload or {}).get("order_ref") or "")
        document = fiscal_documents.document_for(order_ref)
        if document is None or not document.access_key:
            return
        if document.status == FiscalDocument.Status.CANCELLED:
            return
        order = Order.objects.filter(ref=order_ref).first()
        if order is None:
            return
        self._alert_cancel_failed(
            order, f"o emissor não confirmou depois de {message.attempts} tentativa(s)",
        )

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        payload = message.payload
        order_ref = payload["order_ref"]
        reason = payload["reason"]

        try:
            order = Order.objects.get(ref=order_ref)
        except Order.DoesNotExist as exc:
            raise DirectiveTerminalError("Order not found") from exc

        document = fiscal_documents.document_for(order_ref)
        if document is not None and document.status == FiscalDocument.Status.CANCELLED:
            return
        if document is None or not document.access_key:
            # Sem documento autorizado não há o que cancelar, e cancelar "pela
            # referência" sem registro local é como a nota ficava órfã.
            raise DirectiveTerminalError(
                f"Pedido {order_ref} sem NFC-e autorizada no registro fiscal: nada a cancelar."
            )

        # A fila pode ter segurado o pedido além da janela (worker parado,
        # retry): fora dela, tentar só colhe a recusa da SEFAZ. Vira a
        # pendência da nota de estorno, como no ``fiscal.cancel``.
        from shopman.shop.services import fiscal

        if fiscal.cancellation_path(order)["path"] == fiscal.RETURN_NOTE:
            # A tentativa anterior pode ter cancelado e a resposta se perdido: nota
            # de estorno de nota já cancelada desfaria a venda duas vezes. (O
            # dispatcher entrega a 1ª execução com attempts=1.)
            if int(message.attempts or 0) > 1 and self._adopt_cancelled(order).success:
                return
            fiscal.open_return_note(order)
            return

        result = self.backend.cancel(reference=order_ref, reason=reason)
        if result.success:
            self._record_cancelled(order, result)
            return

        if result.error_code in _REFERENCE_CONFLICT_CODES:
            # O 422 responde tanto "a nota já foi cancelada" quanto "não está
            # autorizada": a consulta diz qual. Sem resposta dela, tenta de novo.
            adopted = self._adopt_cancelled(order)
            if adopted.success:
                return
            if _is_transient(adopted.error_code):
                result = adopted

        if _is_transient(result.error_code):
            raise DirectiveTransientError(
                f"NFC-e cancellation transient ({result.error_code}): {result.error_message}"
            )

        # Nota válida em pé para venda cancelada é passivo fiscal — o operador
        # PRECISA saber (fora da janela da SEFAZ o caminho é outro documento).
        self._alert_cancel_failed(order, result.error_message)
        raise DirectiveTerminalError(f"NFC-e cancellation failed: {result.error_message}")

    def _adopt_cancelled(self, order) -> FiscalCancellationResult:
        """Consulta o emissor; se a nota já está cancelada lá, grava aqui. Nunca cancela."""
        query = getattr(self.backend, "query_cancellation", None)
        if query is None:
            return FiscalCancellationResult(success=False)
        result = query(reference=order.ref)
        if result.success:
            self._record_cancelled(order, result)
            logger.info("fiscal.cancel: cancelamento adotado via consulta order=%s", order.ref)
        return result

    @staticmethod
    def _record_cancelled(order, result) -> None:
        """Grava o cancelamento no ``FiscalDocument``.

        O documento cancelado guarda a chave e o protocolo da autorização: o
        cancelamento grava só os campos dele, sob o lock do próprio serviço.
        """
        fiscal_documents.record_cancelled(order.ref, result)
        # A tentativa anterior pode ter falhado e aberto o aviso: a nota agora
        # está cancelada, então ele deixou de ser verdade.
        from shopman.shop.adapters import alert as alert_adapter

        alert_adapter.resolve("fiscal_cancel_failed", order_ref=order.ref, actor="nfce-cancelled")

    @staticmethod
    def _alert_cancel_failed(order, detail: str | None) -> None:
        from shopman.shop.services.observability import create_operator_alert

        create_operator_alert(
            type="fiscal_cancel_failed",
            severity="critical",
            message=(
                f"O cancelamento da NFC-e do pedido {order.ref} falhou "
                f"({detail}). A nota continua valendo na SEFAZ. "
                "Leve o caso ao contador: fora do prazo, o cancelamento é feito por outro documento."
            ),
            order_ref=order.ref,
            dedupe_key=f"fiscal_cancel_failed:{order.ref}",
        )


class NFCeContingencyCheckHandler:
    """Confere a NFC-e em contingência até a SEFAZ autorizar. Topic: fiscal.confirm_contingency

    A Focus transmite a nota depois, pela mesma referência, e nenhum webhook avisa
    se a efetivação falhar. A consulta diz uma de três coisas: efetivou (a
    pendência sai e o aviso fecha), não autorizou (aviso já, e a conferência
    termina) ou ainda não (confere de novo na régua; passou do corte do dia, o
    gerente é avisado).
    """

    topic = FISCAL_CONFIRM_CONTINGENCY
    # De 15 em 15 min por pouco mais de 25 h: cobre as 24 h que a SEFAZ-PR dá
    # para a nota em contingência ser autorizada.
    retry_delays_seconds = (60, 300, 600) + (900,) * 100

    def __init__(self, backend: FiscalBackend):
        self.backend = backend

    def handle(self, *, message: Directive, ctx: dict) -> None:
        from shopman.orderman.models import Order

        from shopman.shop.services import fiscal_contingency

        order_ref = message.payload["order_ref"]
        order = Order.objects.filter(ref=order_ref).first()
        if order is None:
            raise DirectiveTerminalError("Order not found")
        entry = fiscal_contingency.pending(order)
        if entry is None:
            return

        status = self.backend.query_status(reference=order_ref)
        if status.success and status.access_key and not fiscal_contingency.is_pending_result(status):
            # Mesma chave: o Core completa o protocolo e a hora da Autorização de
            # Uso, de onde o prazo de cancelamento conta (Ajuste SINIEF 19/16, cl. 15ª).
            # Sem chave, protocolo e hora gravados, a efetivação não está provada: confere de novo.
            document = fiscal_documents.record_authorized(order_ref, status)
            if document.protocol_number and document.authorized_at:
                fiscal_contingency.settle(order)
                return
        if not status.success and not _is_transient(status.error_code):
            fiscal_contingency.alert_refused(order, entry, status.error_message)
            raise DirectiveTerminalError(
                f"NFC-e em contingência do pedido {order_ref} não autorizada: {status.error_message}"
            )
        fiscal_contingency.alert_if_overdue(order, entry)
        raise DirectiveTransientError(
            f"NFC-e do pedido {order_ref} em contingência, ainda sem autorização da SEFAZ: conferir de novo."
        )

    def on_terminal_failure(self, *, message: Directive) -> None:
        """A régua acabou com a nota ainda pendente: o aviso tem de existir."""
        from shopman.orderman.models import Order

        from shopman.shop.services import fiscal_contingency

        order = Order.objects.filter(ref=str((message.payload or {}).get("order_ref") or "")).first()
        if order is None:
            return
        entry = fiscal_contingency.pending(order)
        if entry is None or fiscal_contingency.alert_open(order):
            return
        fiscal_contingency.alert_if_overdue(order, entry)


__all__ = ["NFCeEmitHandler", "NFCeCancelHandler", "NFCeContingencyCheckHandler"]
