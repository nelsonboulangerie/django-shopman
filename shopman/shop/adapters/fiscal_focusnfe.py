"""Focus NFe fiscal adapter.

Provider naming is Focus NFe. The fiscal document emitted here is NFC-e.
Official endpoints used by this adapter:
- homologacao: https://homologacao.focusnfe.com.br/v2/nfce?ref=...
- producao: https://api.focusnfe.com.br/v2/nfce?ref=...
"""

from __future__ import annotations

import json
import logging
import re
from base64 import b64encode
from decimal import ROUND_HALF_UP, Decimal
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.utils import timezone
from shopman.fiscalman.contracts import FiscalCancellationResult, FiscalDocumentResult

from shopman.shop.services.fiscal_contingency import PENDING_STATUS as CONTINGENCY_PENDING

logger = logging.getLogger(__name__)

HOMOLOGATION_URL = "https://homologacao.focusnfe.com.br"
PRODUCTION_URL = "https://api.focusnfe.com.br"

PAYMENT_METHOD_CODES = {
    "cash": "01",
    "money": "01",
    "dinheiro": "01",
    "credit_card": "03",
    "credit": "03",
    "debit_card": "04",
    "debit": "04",
    # 21 "Crédito em Loja": saldo que o cliente JÁ TEM na casa (pago antes, vale
    # de devolução). Tabela de meios de pagamento da NT 2023.004 / IT 2024.002,
    # válida desde 01/07/2024.
    "store_credit": "21",
    # Conta na casa (fiado do balcão): a nota sai antes de o dinheiro entrar. Na
    # mesma tabela, 05 é "Cartão da Loja (Private Label)", descrito como "cartão
    # da loja, na forma de crediário etc.": o crediário próprio é o fiado. O 21
    # não serve: ele é crédito pago ANTES, o contrário da conta na casa.
    "account": "05",
    "house_account": "05",
    "boleto": "15",
    # 17 "PIX Dinâmico" (QR com txid, gerado pela cobrança Efí). O Pix atestado
    # no balcão ("Recebi o Pix", QR fixo ou chave da loja) é 20 "PIX Estático":
    # ver ``_payment_form``.
    "pix": "17",
    "external": "99",
}

# Cartão pela Stripe (loja e link de pagamento): crédito ou débito é o CLIENTE
# quem escolhe, lá no Checkout, e a Stripe conta depois da captura
# (`payment.card_funding`). Com o dado, 03/04 de verdade; sem ele, "99 outros"
# — afirmar crédito num débito seria mentir para a SEFAZ.
_CARD_BY_GATEWAY = frozenset({"card", "link"})
_FUNDING_CODES = {"credit": "03", "debit": "04"}


class FocusNFePayloadError(ValueError):
    """Raised when an order cannot be converted to a Focus NFe NFC-e payload."""


#: Falha de transporte com a Focus: o pedido pode ter chegado e o desfecho é
#: desconhecido. ``OSError`` cobre ``HTTPError``/``URLError``/timeout e a queda
#: no meio da resposta (``ConnectionResetError``, ``RemoteDisconnected``);
#: ``HTTPException`` cobre ``IncompleteRead`` e a linha de status ilegível; o
#: ``JSONDecodeError`` é o corpo que não é JSON (página de erro de proxy). Vira
#: ``focus_nfe_http_<código>`` ou ``focus_nfe_http_error``, que o handler trata
#: como transiente e consulta a referência antes de reenviar.
_TRANSPORT_ERRORS = (OSError, HTTPException, json.JSONDecodeError)

#: O ``status`` com que a Focus diz que a nota está cancelada.
_CANCELLED_STATUSES = frozenset({"cancelado", "cancelled"})


class FocusNFeBackend:
    """FiscalBackend implementation for Focus NFe NFC-e emission."""

    @property
    def is_homologation(self) -> bool:
        """A nota vai para a homologação da Focus (sem valor fiscal)?

        Lido do MESMO destino que o ``emit`` usa (``_base_url``): um
        ``base_url`` apontado para produção vence o rótulo do ambiente. É o que
        a porta fiscal pergunta antes de emitir para pagamento simulado.
        """
        return _base_url(_get_config()) == HOMOLOGATION_URL

    def emit(
        self,
        *,
        reference: str,
        items: list[dict],
        customer: dict | None = None,
        payment: dict,
        additional_info: str | None = None,
        delivery: dict | None = None,
        intermediary: dict | None = None,
    ) -> FiscalDocumentResult:
        config = _get_config()
        missing = _missing_config(config)
        if missing:
            return FiscalDocumentResult(
                success=False,
                status="denied",
                error_code="focus_nfe_config_missing",
                error_message=f"Focus NFe sem configuração obrigatória: {', '.join(missing)}",
            )

        try:
            payload = _build_nfce_payload(
                config=config,
                reference=reference,
                items=items,
                customer=customer or {},
                payment=payment,
                additional_info=additional_info,
                delivery=delivery,
                intermediary=intermediary,
            )
            response = _request("POST", _nfce_path(reference, config), payload, config)
        except FocusNFePayloadError as exc:
            return FiscalDocumentResult(
                success=False,
                status="denied",
                error_code="focus_nfe_invalid_payload",
                error_message=str(exc),
            )
        except _TRANSPORT_ERRORS as exc:
            return _document_error_result(exc)
        except Exception as exc:
            logger.exception("focus_nfe_emit_unexpected reference=%s", reference)
            return FiscalDocumentResult(
                success=False,
                status="denied",
                error_code="focus_nfe_unexpected_error",
                error_message=str(exc),
            )

        return _with_authorization_date(_document_result(response, config), config)

    def query_status(self, *, reference: str) -> FiscalDocumentResult:
        config = _get_config()
        missing = _missing_config(config)
        if missing:
            return FiscalDocumentResult(
                success=False,
                status="denied",
                error_code="focus_nfe_config_missing",
                error_message=f"Focus NFe sem configuração obrigatória: {', '.join(missing)}",
            )
        try:
            response = _request("GET", _nfce_path(reference, config, consult=True), None, config)
        except _TRANSPORT_ERRORS as exc:
            return _document_error_result(exc)
        return _with_authorization_date(_document_result(response, config), config)

    def send_email(self, *, reference: str, emails: list[str]) -> tuple[bool, str]:
        """Pede ao Focus o envio da nota por e-mail (DANFE + XML).

        ``POST /v2/nfce/{ref}/email`` com ``{"emails": [...]}`` — o campo é
        LISTA, máx. 10 endereços, e o envio é assíncrono do lado do Focus: o
        200 significa "vai sair", nunca "chegou". 400 quando a nota ainda não
        está autorizada. Devolve ``(ok, mensagem-para-humano)``.
        """
        config = _get_config()
        missing = _missing_config(config)
        if missing:
            return False, f"Focus NFe sem configuração obrigatória: {', '.join(missing)}"

        cleaned = [str(e or "").strip() for e in emails]
        cleaned = [e for e in cleaned if e][:10]
        if not cleaned:
            return False, "Nenhum e-mail para enviar."

        try:
            response = _request(
                "POST",
                f"/v2/nfce/{quote(reference, safe='')}/email",
                {"emails": cleaned},
                config,
            )
        except HTTPError as exc:
            if exc.code == 400:
                return False, "A NFC-e ainda não está autorizada. Reenvie quando autorizar."
            return False, f"Focus NFe recusou o envio (HTTP {exc.code})."
        except _TRANSPORT_ERRORS as exc:
            return False, f"Focus NFe inacessível: {exc}"
        return True, str(response.get("mensagem") or "Os e-mails serão enviados em breve.")

    def cancel(self, *, reference: str, reason: str) -> FiscalCancellationResult:
        config = _get_config()
        missing = _missing_config(config)
        if missing:
            return FiscalCancellationResult(
                success=False,
                error_code="focus_nfe_config_missing",
                error_message=f"Focus NFe sem configuração obrigatória: {', '.join(missing)}",
            )

        reason = cancellation_justification(reason, reference=reference)

        try:
            response = _request(
                "DELETE",
                f"/v2/nfce/{quote(reference, safe='')}",
                {"justificativa": reason},
                config,
            )
        except _TRANSPORT_ERRORS as exc:
            return _cancellation_error_result(exc)

        status = _norm(response.get("status"))
        protocol = _first(response, "protocolo_cancelamento", "protocolo", "numero_protocolo")
        success = status in _CANCELLED_STATUSES or bool(protocol)
        return FiscalCancellationResult(
            success=success,
            protocol_number=str(protocol) if protocol else None,
            cancellation_date=_first(response, "data_cancelamento", "cancelled_at"),
            error_code=None if success else str(_first(response, "codigo", "codigo_erro", default="focus_nfe_cancel_failed")),
            error_message=None if success else _response_error_message(response),
        )

    def query_cancellation(self, *, reference: str) -> FiscalCancellationResult:
        """A nota desta referência já está cancelada na Focus? Só consulta, nunca cancela.

        O cancelamento cuja resposta se perdeu responde 422 (``already_processed``,
        "A nota fiscal foi cancelada") ao segundo pedido, e o 422 também recusa a
        nota não autorizada (https://doc.focusnfe.com.br/reference/cancelar_nfce):
        quem distingue os dois é o ``status`` da consulta. O protocolo que ela
        trouxer não é gravado: não dá para saber se é o da autorização.
        """
        config = _get_config()
        try:
            response = _request("GET", _nfce_path(reference, config, consult=True), None, config)
        except _TRANSPORT_ERRORS as exc:
            return _cancellation_error_result(exc)
        if _norm(response.get("status")) in _CANCELLED_STATUSES:
            return FiscalCancellationResult(
                success=True, cancellation_date=_first(response, "data_cancelamento", "cancelled_at"),
            )
        return FiscalCancellationResult(
            success=False, error_code="focus_nfe_not_cancelled", error_message=_response_error_message(response),
        )


#: A justificativa do cancelamento (``xJust``) tem de 15 a 255 caracteres: a
#: referência da Focus (https://doc.focusnfe.com.br/reference/cancelar_nfce,
#: "Justificativa do cancelamento (15 a 255 caracteres)") e o leiaute da SEFAZ.
JUSTIFICATION_MIN = 15
JUSTIFICATION_MAX = 255


def cancellation_justification(reason: object, *, reference: str) -> str:
    """O ``xJust`` dentro do leiaute: uma linha, de 15 a 255 caracteres.

    Quebra de linha e espaço repetido viram um espaço. Curta demais ganha o
    prefixo que diz quem pediu; longa demais é cortada em 255, nunca recusada:
    a recusa deixaria a nota da venda cancelada valendo.
    """
    text = " ".join(str(reason or "").split())
    if len(text) < JUSTIFICATION_MIN:
        text = f"Cancelamento solicitado pelo operador: {text or reference}"
    return text[:JUSTIFICATION_MAX].rstrip()


def _get_config() -> dict:
    return dict(getattr(settings, "SHOPMAN_FOCUS_NFE", {}) or {})


def _missing_config(config: dict) -> list[str]:
    missing = []
    if not str(config.get("token") or "").strip():
        missing.append("FOCUS_NFE_TOKEN")
    if not _focus_cnpj_emitente(config):
        missing.append("FOCUS_NFE_CNPJ_EMITENTE_or_Shop.document")
    return missing


def _base_url(config: dict) -> str:
    configured = str(config.get("base_url") or "").strip().rstrip("/")
    if configured:
        return configured
    env = str(config.get("environment") or "homologacao").strip().lower()
    if env in {"producao", "produção", "production", "prod"}:
        return PRODUCTION_URL
    return HOMOLOGATION_URL


def _nfce_path(reference: str, config: dict, *, consult: bool = False) -> str:
    params = {"completa": _nfce_completa(config)}
    if consult:
        return f"/v2/nfce/{quote(reference, safe='')}?{urlencode(params)}"
    params = {"ref": reference, **params}
    return f"/v2/nfce?{urlencode(params)}"


def _nfce_completa(config: dict) -> str:
    value = config.get("completa_nfce", "1")
    return "0" if str(value).strip().lower() in {"0", "false", "no", "nao", "não"} else "1"


def _request(method: str, path: str, payload: dict | None, config: dict) -> dict:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    token = str(config["token"]).strip()
    auth = b64encode(f"{token}:".encode()).decode("ascii")
    request = Request(
        f"{_base_url(config)}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "django-shopman/focus-nfe",
        },
    )
    with urlopen(request, timeout=int(config.get("timeout") or 30)) as response:
        raw = response.read().decode("utf-8")
        return json.loads(raw) if raw.strip() else {}


def _build_nfce_payload(
    *,
    config: dict,
    reference: str,
    items: list[dict],
    customer: dict,
    payment: dict,
    additional_info: str | None,
    delivery: dict | None = None,
    intermediary: dict | None = None,
) -> dict:
    # Entrega é fato do pedido, inclusive grátis; taxa não decide indPres.
    # Dados fiscais incompletos recusam a emissão antes do HTTP, sem reclassificar
    # a operação nem reduzir o valor declarado para contornar validações.
    fee_items = [item for item in items if _is_delivery_fee_item(item)]
    expense_items = [item for item in items if _is_other_expense_item(item)]
    merchandise = [
        item for item in items if not _is_delivery_fee_item(item) and not _is_other_expense_item(item)
    ]
    freight_q = sum(int(item.get("total_q") or 0) for item in fee_items)
    other_q = sum(int(item.get("total_q") or 0) for item in expense_items)

    if not merchandise:
        raise FocusNFePayloadError("NFC-e exige ao menos um item.")

    if freight_q and delivery is None:
        raise FocusNFePayloadError("Pedido com taxa de entrega sem indicação de entrega a domicílio.")
    if other_q and delivery is not None:
        # Outras despesas é a taxa da nota PRESENCIAL; na nota de entrega a
        # mesma taxa é frete. As duas juntas contariam o dinheiro duas vezes.
        raise FocusNFePayloadError("Taxa de entrega como outras despesas numa nota de entrega a domicílio.")
    home_delivery = _home_delivery_fields(config, customer, delivery) if delivery is not None else None

    mapped_items = [_map_item(idx, item, config) for idx, item in enumerate(merchandise, start=1)]
    product_total_q = _sum_focus_money_q(mapped_items, "valor_bruto")
    payment_total_q = _payment_total_q(payment)
    note_total_q = payment_total_q or (product_total_q + freight_q + other_q)

    payload = {
        "cnpj_emitente": _focus_cnpj_emitente(config),
        "natureza_operacao": config.get("natureza_operacao") or "VENDA AO CONSUMIDOR",
        "data_emissao": timezone.localtime().isoformat(),
        "tipo_documento": "1",
        "finalidade_emissao": "1",
        "consumidor_final": "1",
        "local_destino": str(config.get("local_destino_nfce") or "1"),
        "presenca_comprador": str(config.get("presenca_comprador_nfce") or "1"),
        "modalidade_frete": str(config.get("modalidade_frete_nfce") or "9"),
        "valor_produtos": _money_q(product_total_q),
        "valor_total": _money_q(note_total_q),
        "items": mapped_items,
    }
    payload.update(_payment_group(payment))
    if home_delivery is not None:
        # Entrega a domicílio: indPres=4, frete no item (I15) e no total (W08).
        # A modalidade do frete (X02) diz QUEM transportou, e são dois casos —
        # ver _delivery_freight_mode.
        payload["presenca_comprador"] = "4"
        payload["modalidade_frete"] = _delivery_freight_mode(config, delivery)
        payload["valor_frete"] = _money_q(freight_q)
        _apportion_over_items(mapped_items, freight_q, field="valor_frete")
        payload.update(home_delivery)

    if other_q:
        # vOutro no total (W15) e rateado por item (I17a): a regra W15-10
        # confere o total contra o somatório dos itens, como o vDesc. Nome do
        # campo conferido na referência canônica da Focus
        # (campos.focusnfe.com.br, NotaFiscalXML e ItemNotaFiscalXML):
        # ``valor_outras_despesas`` nos dois níveis.
        payload["valor_outras_despesas"] = _money_q(other_q)
        _apportion_over_items(mapped_items, other_q, field="valor_outras_despesas")

    # SEFAZ valida vDesc do TOTAL contra o somatório dos itens (confirmado em
    # homologação): o desconto é rateado por item, proporcional ao valor
    # bruto, com o resíduo do arredondamento no último item.
    discount_q = product_total_q + freight_q + other_q - note_total_q
    if discount_q > 0:
        payload["valor_desconto"] = _money_q(discount_q)
        _apportion_over_items(mapped_items, discount_q, field="valor_desconto")
    # Só o grupo. O indPres NÃO se mexe aqui — ver NFCE_INDPRES e
    # INTERMEDIARY_INDPRES: marketplace com retirada continua indPres=1.
    if intermediary:
        payload.update(_intermediary_fields(intermediary))
    _assert_nfce_indpres(payload["presenca_comprador"], intermediary=bool(intermediary))
    if config.get("serie_nfce"):
        payload["serie"] = str(config["serie_nfce"])
    if additional_info:
        payload["informacoes_adicionais_contribuinte"] = str(additional_info)
    payload.update(_customer_fields(customer))
    payload["informacoes_adicionais_contribuinte"] = (
        payload.get("informacoes_adicionais_contribuinte") or f"Pedido {reference}"
    )
    return payload


#: Os ``indPres`` que a NFC-e (modelo 65) aceita.
#:
#: Regra de validação **B25b-20**, modelo 65 → **Rejeição 717**: recusa todo
#: ``indPres`` fora de **1, 4 e 5**.
#:
#: ⚠️ O MOC 7.00 Anexo I (nov/2020), que o CONFAZ ainda publica em PDF, traz a
#: versão ANTIGA desta regra (``indPres<>1 e 4``). O ``5`` entrou pela
#: NT 2025.002-RTC v1.51 (jul/2026; produção desde 03/08/2026), e quem está
#: vivo é o MOC Online da SEFAZ-PR, "atualizado até a NT 2026.002 v1.10a".
#: Em TODAS as versões, porém, o ``2`` é recusado — que é o que importa aqui.
#:
#: ⚠️ É tentador raciocinar que "pedido feito no app não é balcão, logo é
#: operação não presencial (2 = pela Internet)". A SEFAZ recusa a nota inteira
#: por isso: a retirada de um pedido do iFood é ``indPres=1``.
NFCE_INDPRES = frozenset({"1", "4", "5"})

#: Os ``indPres`` com os quais o intermediador PODE ser declarado.
#:
#: Regra **B25c-20** (modelo 55/65) → **Rejeição 435**: ``indIntermed=1`` é
#: proibido quando ``indPres`` está fora de {1, 2, 3, 4, 9}. Cruzando com a
#: B25b-20, o que isso recorta na NFC-e é exatamente o ``5``.
#:
#: ⚠️ **Não existe a regra inversa.** A referência de campos da Focus sugere
#: que o grupo "apenas pode ser informado se a operação for não-presencial
#: (2, 3, 4 ou 9)" — mas aquela página é compartilhada com a NF-e modelo 55, e
#: nenhuma regra numerada exige isso. A NT 2020.006 v1.31 diz o contrário na
#: letra: *"Se em alguma operação presencial (indPres=1) houver intermediador,
#: deve a empresa preencher indIntermed=1 e as informações do intermediador,
#: por força da legislação tributária"*. E o Ajuste SINIEF 22/20 fala em
#: transação *"realizada em ambiente virtual ou presencial"*.
#:
#: (A regra irmã, **B25c-10** → Rejeição 434, torna ``indIntermed`` obrigatório
#: em toda NF-e/NFC-e de saída com finalidade normal desde 04/04/2022. A casa
#: atende isso sem escrever nada: a Focus documenta ``0`` — operação sem
#: intermediador — como valor default do campo.)
INTERMEDIARY_INDPRES = frozenset({"1", "2", "3", "4", "9"})


def _assert_nfce_indpres(value: str, *, intermediary: bool) -> None:
    """Recusa aqui, nominalmente, o que a SEFAZ recusaria lá com 717 ou 435.

    Cobre também ``FOCUS_NFE_NFCE_PRESENCA_COMPRADOR`` mal configurado no
    deployment: o valor é env, e env errada viraria nota recusada em produção
    com uma mensagem que não diz de onde veio.
    """
    value = str(value)
    if value not in NFCE_INDPRES:
        raise FocusNFePayloadError(
            f"presenca_comprador={value} não vale em NFC-e (modelo 65): a regra "
            "B25b-20 aceita 1 (presencial), 4 (não presencial com entrega) ou 5 "
            "(presencial fora do estabelecimento), e rejeita o resto com 717. "
            "Confira FOCUS_NFE_NFCE_PRESENCA_COMPRADOR."
        )
    if intermediary and value not in INTERMEDIARY_INDPRES:
        raise FocusNFePayloadError(
            f"presenca_comprador={value} proíbe declarar o intermediador da venda "
            "(regra B25c-20, rejeição 435). Venda por plataforma de terceiro não "
            "pode ser emitida como operação presencial fora do estabelecimento."
        )


def _intermediary_fields(intermediary: dict) -> dict:
    """Grupo do intermediador da transação, no dialeto da Focus NF-e.

    Layout SEFAZ (Ajuste SINIEF 22/20 / NT 2020.006) → nome da Focus, conforme
    a referência de campos 4.00 deles (campos.focusnfe.com.br), que os põe
    PLANOS na raiz do JSON, sem objeto ``infIntermed``:

    - ``indIntermed`` (B25b)              → ``indicador_intermediario``
      (``0`` sem intermediador, ``1`` em plataforma de terceiros)
    - ``infIntermed/CNPJ`` (YB02)         → ``cnpj_intermediario``
    - ``infIntermed/idCadIntTran`` (YB03) → ``id_intermediario`` (String[2-60])

    ⚠️ É ``intermediario``, com "i" — não ``intermediador``. Os dois últimos são
    documentados como obrigatórios quando ``indicador_intermediario = 1``, e é
    por isso que quem monta o payload só manda o grupo com os dois preenchidos.
    """
    cnpj = _digits(intermediary.get("cnpj"))
    id_cad = str(intermediary.get("id_cad_int_tran") or "").strip()
    if len(cnpj) != 14 or len(id_cad) < 2:
        raise FocusNFePayloadError(
            "Intermediador da venda incompleto: o grupo exige CNPJ de 14 dígitos "
            "e o identificador do cadastro da loja na plataforma (2 a 60 caracteres)."
        )
    return {
        "indicador_intermediario": "1",
        "cnpj_intermediario": cnpj,
        "id_intermediario": id_cad[:60],
    }


def _house_transported(delivery: dict) -> bool:
    """Quem levou a mercadoria foi a CASA?

    A resposta é do PEDIDO, não do adapter: quem a monta é
    ``fiscal_intermediary.house_delivered``, e ela chega aqui dentro do próprio
    ``delivery``. O default é a casa porque entrega própria é a regra — no canal
    da loja não existe plataforma para entregar.
    """
    return bool(delivery.get("by_house", True)) if isinstance(delivery, dict) else True


def _delivery_freight_mode(config: dict, delivery: dict) -> str:
    """A modalidade do frete (X02) da nota de entrega a domicílio.

    Tabela do MOC 7.00, Anexo I, item 357, criada pela NT 2016.002::

        0 = Contratação do Frete por conta do Remetente (CIF)
        1 = Contratação do Frete por conta do Destinatário (FOB)
        2 = Contratação do Frete por conta de Terceiros
        3 = Transporte Próprio por conta do Remetente
        4 = Transporte Próprio por conta do Destinatário
        9 = Sem Ocorrência de Transporte

    **Entrega da casa: 3.** O emitente transporta com meios dele. É o que a
    regra X04-30 espera (com ``modFrete=3``, o CNPJ do transportador tem de ser
    igual ao do remetente) e continua sendo o caso do canal próprio.

    **Entrega da plataforma: 2.** Descarta-se um a um pelo texto literal: não é
    ``3`` nem ``4``, porque "transporte PRÓPRIO" é transportar com meios seus e
    o entregador do iFood não é nem a padaria nem o cliente; não é ``0`` nem
    ``1``, porque quem contratou o frete não foi o remetente nem o destinatário.
    Sobra ``2``, que é exatamente "por conta de Terceiros", e o terceiro tem
    nome, CNPJ e sai declarado no grupo do intermediador da MESMA nota.

    ⚠️ **``2`` × ``9`` é o único ponto que a norma não decide**, e a escolha
    aqui é argumentada, não sorteada. Varredura do MOC 7.00, das NTs vigentes e
    do manual de NFC-e da SEFAZ-RJ (edição de 16/07/2026): nenhuma fonte oficial
    — nacional ou estadual — diz qual dos dois usar quando quem entrega é
    marketplace. O que decide é a coerência interna do documento: esta nota já
    afirma ``indPres=4``, entrega a domicílio, com o endereço do destinatário
    dentro dela. Dizer ``9``, "Sem Ocorrência de Transporte", seria a mesma nota
    negando o que ela própria declara duas linhas acima. A X02-10 (rejeição
    753) confirma a direção: ``modFrete<>9`` só é aceito **com** ``indPres=4``,
    ou seja, a norma espera modalidade real justamente na entrega a domicílio.

    O contra-argumento honesto, para quem reabrir isto: nesta nota ``vFrete`` é
    zero (a taxa é receita do iFood e nem entra), e ``2`` declara frete
    contratado sem valor de frete. Não há regra exigindo ``vFrete>0`` com
    ``modFrete<>9`` — e zero é o número certo, porque o frete não é dinheiro da
    casa. Se o contador preferir ``9``, é uma env var
    (``FOCUS_NFE_NFCE_MODALIDADE_FRETE_TERCEIRO``), não um deploy de código.
    """
    if _house_transported(delivery):
        return str(config.get("modalidade_frete_delivery") or "3")
    return str(config.get("modalidade_frete_third_party") or "2")


def _home_delivery_fields(config: dict, customer: dict, delivery: dict) -> dict:
    """Exige identificação e endereço reais para entrega a domicílio.

    A régua é ``delivery_fiscal_identity.recipient_gaps``, a mesma que a porta do
    pedido aplica antes do commit (``DeliveryFiscalIdentityRule``): o que passa
    lá passa aqui.
    """
    from shopman.shop.services.delivery_fiscal_identity import recipient_gaps

    if not isinstance(delivery, dict) or not isinstance(delivery.get("address"), dict):
        raise FocusNFePayloadError("Entrega a domicílio: informe o endereço estruturado do destinatário.")
    address = delivery["address"]
    tax_id = _digits(customer.get("tax_id") or customer.get("cpf") or customer.get("cnpj"))
    gaps = recipient_gaps(tax_id=tax_id, address=address)
    if gaps:
        raise FocusNFePayloadError("Entrega a domicílio: confira " + ", ".join(gap.label for gap in gaps) + ".")
    street = str(address.get("route") or "").strip()
    city = str(address.get("city") or "").strip()
    state = str(address.get("state_code") or "").strip()
    cep = _digits(address.get("postal_code"))
    number = str(address.get("street_number") or "").strip()
    neighborhood = str(address.get("neighborhood") or "").strip()

    fields = {
        "logradouro_destinatario": street[:60],
        "numero_destinatario": number[:60],
        "bairro_destinatario": neighborhood[:60],
        "municipio_destinatario": city[:60],
        "uf_destinatario": state[:2].upper(),
        "cep_destinatario": cep,
    }
    if _house_transported(delivery):
        # A casa transportou: ela É a transportadora, e se declara como tal.
        fields["cnpj_transportador"] = _focus_cnpj_emitente(config)
        fields["nome_transportador"] = (_shop_name() or "Emitente")[:60]
    # Quem entregou foi a plataforma: o grupo X sai com a modalidade certa
    # (modFrete=2, "por conta de Terceiros" — ver _delivery_freight_mode) e
    # SEM o subgrupo X03 ``transporta``, porque nomear a padaria ali seria
    # declarar um transporte que ela não prestou.
    #
    # Omitir X03 é válido: no XSD v4.00 ``transporta`` é ``minOccurs="0"`` e
    # todos os campos internos também. A regra que o exigia na NFC-e de entrega
    # a domicílio — X03-20, rejeição 786 — foi DESABILITADA pela NT 2023.004,
    # seção 2.3.2, em produção desde 01/07/2024, e nenhuma NT posterior a
    # reativou (a NT 2026.002 reescreve meio grupo X e não a menciona). A
    # rejeição 845, que proíbe ``transporta`` junto de ``modFrete=9``, é do
    # modelo 55 e não alcança a NFC-e.
    return fields


def _shop_name() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return str(getattr(shop, "legal_name", "") or getattr(shop, "name", "") or "")
    except Exception:
        # A nota sai sem o nome do emitente.
        logger.warning("focus_nfe.shop_name_lookup_failed", exc_info=True)
        return ""


def _apportion_over_items(mapped_items: list[dict], total_q: int, *, field: str) -> None:
    """Rateia ``total_q`` (centavos) pelos itens, proporcional ao valor bruto.

    O resíduo do arredondamento vai no último item — a soma dos rateios bate
    EXATAMENTE com o total da nota, que é o que a SEFAZ valida.
    """
    weights = [_money_to_q(item.get("valor_bruto")) for item in mapped_items]
    weight_sum = sum(weights) or len(mapped_items)
    allocated = 0
    for idx, item in enumerate(mapped_items):
        if idx == len(mapped_items) - 1:
            share = total_q - allocated
        else:
            share = (total_q * weights[idx]) // weight_sum
        allocated += share
        if share > 0:
            item[field] = _money_q(share)


def _money_to_q(value) -> int:
    """"10.00" (formato Focus) → 1000 centavos."""
    return int((Decimal(str(value or "0")) * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _is_delivery_fee_item(item: dict) -> bool:
    meta = item.get("meta") or {}
    return item.get("sku") == "__DELIVERY_FEE__" or meta.get("type") == "delivery_fee"


def _is_other_expense_item(item: dict) -> bool:
    """Linha que a nota declara em outras despesas (``vOutro``), não como produto.

    Hoje nasce só em ``services.fiscal._intermediary_freight_item``: a taxa de
    entrega da casa numa venda intermediada emitida como presencial.
    """
    meta = item.get("meta") or {}
    return item.get("sku") == "__OTHER_EXPENSE__" or meta.get("type") == "other_expense"


# Campos tributários que o adapter NÃO adivinha. Cada um chega resolvido pelo
# perfil fiscal do Fiscalman (``resolve_fiscal_item``); ausente, significa que o
# item não passou pelo dono do schema — e o adapter não é lugar de ter uma
# segunda opinião fiscal. O adapter já falhava nominalmente por NCM ausente;
# esta é a mesma doutrina para o resto.
# Literal do leiaute NF-e/NFC-e 4.0 para cEAN/cEANTrib de produto sem GTIN.
# Campos na Focus: ``codigo_barras_comercial`` (cEAN) e
# ``codigo_barras_tributavel`` (cEANTrib) — https://campos.focusnfe.com.br/nfe/ItemNotaFiscalXML.html
NO_GTIN = "SEM GTIN"

_REQUIRED_TAX_FIELDS = (
    ("icms_origem", ("icms_origem", "origem"), "origem do ICMS", "icms_origem"),
    ("icms_situacao_tributaria", ("icms_situacao_tributaria", "csosn"), "CSOSN", "icms_situacao_tributaria"),
    ("pis_situacao_tributaria", ("pis_situacao_tributaria",), "CST do PIS", "pis_situacao_tributaria"),
    ("cofins_situacao_tributaria", ("cofins_situacao_tributaria",), "CST da COFINS", "cofins_situacao_tributaria"),
)


def _map_item(number: int, item: dict, config: dict) -> dict:
    fiscal = dict(item.get("fiscal") or {})
    ncm = _digits(_first(fiscal, "codigo_ncm", "ncm", default=""))
    if not ncm:
        raise FocusNFePayloadError(
            f"Produto {item.get('sku') or number} sem NCM em metadata.fiscal.ncm."
        )

    taxes = {}
    for target, aliases, label, key in _REQUIRED_TAX_FIELDS:
        value = str(_first(fiscal, *aliases, default="") or "").strip()
        if not value:
            raise FocusNFePayloadError(
                f"Produto {item.get('sku') or number} sem {label} em metadata.fiscal.{key}."
            )
        taxes[target] = value

    raw_qty = Decimal(str(item.get("qty") or 1))
    qty = _decimal(raw_qty, places="0.001")
    unit_price_q = int(item.get("unit_price_q") or 0)
    total_q = item.get("total_q")
    if total_q in (None, ""):
        total_q = int((Decimal(unit_price_q) * raw_qty).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    total_q = int(total_q)
    total = _money_q(total_q)
    # vProd é a fonte da verdade (o total cobrado da linha). Se um desconto rateado
    # (loyalty/manual/valor-fixo do pedido) deixou ``unit_price_q × qty ≠ line_total_q``,
    # emitir vUnCom com 2 casas faria ``vUnCom × qCom ≠ vProd`` → rejeição SEFAZ.
    # Nesse caso derivamos vUnCom de ``vProd/qCom`` com alta precisão (NFC-e aceita
    # até 10 casas em vUnCom); no caminho comum mantém-se as 2 casas.
    #
    # Venda por peso (qCom 0,312 × vUnCom 89,90 = 28,0488 → vProd 28,05) NÃO é esse
    # caso: a diferença é só o arredondamento do produto, menos de meio centavo, e
    # é o que toda balança de supermercado emite — a SEFAZ tolera até R$ 0,01. Aí
    # vUnCom fica o preço do quilo, que é o que a gôndola e a etiqueta dizem.
    if raw_qty > 0 and abs(Decimal(unit_price_q) * raw_qty - total_q) > Decimal("0.5"):
        unit_price = _decimal((Decimal(total_q) / Decimal("100")) / raw_qty, places="0.0000000001")
    else:
        unit_price = _money_q(unit_price_q)
    unit = str(_first(fiscal, "unidade_comercial", "unit", default=item.get("unit") or "UN")).upper()
    barcode = str(item.get("gtin") or "").strip() or NO_GTIN

    mapped = {
        "numero_item": str(number),
        "codigo_produto": str(item.get("sku") or number),
        "descricao": str(item.get("name") or item.get("description") or item.get("sku") or number)[:120],
        "codigo_ncm": ncm,
        # CFOP mantém fallback porque ``default_cfop_nfce`` é configuração
        # explícita do deployment (``FOCUS_NFE_NFCE_DEFAULT_CFOP``), não palpite
        # do adapter, e o valor default é o CFOP decidido (5102) — a mesma voz do
        # perfil `standard`, ver docs/reference/fiscal-cfop-5101-vs-5102.md.
        "cfop": str(_first(fiscal, "cfop", default=config.get("default_cfop_nfce") or "5102")),
        "unidade_comercial": unit,
        "quantidade_comercial": qty,
        "valor_unitario_comercial": unit_price,
        "valor_bruto": total,
        "unidade_tributavel": unit,
        "quantidade_tributavel": qty,
        "valor_unitario_tributavel": unit_price,
        # cEAN e cEANTrib: a casa vende na mesma unidade em que tributa, então
        # o GTIN é o mesmo nos dois. Só chega aqui GTIN de fonte confiável
        # (``services.fiscal._trusted_gtin``); sem ele, o leiaute 4.0 exige o
        # literal "SEM GTIN" nas duas tags.
        "codigo_barras_comercial": barcode,
        "codigo_barras_tributavel": barcode,
        **taxes,
    }

    optional_map = {
        "cest": "cest",
        "codigo_beneficio_fiscal": "codigo_beneficio_fiscal",
    }
    for source, target in optional_map.items():
        value = fiscal.get(source)
        if value:
            mapped[target] = str(value)
    return mapped


# Grupo do pagamento (``pag``/``detPag``) na API da Focus, conferido na
# referência canônica deles (https://campos.focusnfe.com.br/nfe/FormaPagamentoXML.html
# e NotaFiscalXML.html, 23/10/2026): ``forma_pagamento`` (tPag),
# ``descricao_pagamento`` (xPag, 2 a 60 caracteres, só no 99),
# ``valor_pagamento`` (vPag), ``tipo_integracao`` (tpIntegra),
# ``cnpj_credenciadora`` (CNPJ), ``bandeira_operadora`` (tBand),
# ``numero_autorizacao`` (cAut) e, no nível da NOTA, ``valor_troco`` (vTroco).
# Formas que exigem o grupo de cartão (``card``) na NFC-e: a regra YA04-10
# (rejeição 391) vale para cartão de crédito, de débito e Pix dinâmico (03, 04
# e 17). O Pix estático (20) é o contrário: a SEFAZ do Paraná RECUSA o grupo
# nele (rejeição 963, "Tipo de pagamento não aceita o grupo de cartões ou
# boletos"), medido em homologação em 27/10/2026 na venda PDV-261027-N09.
CARD_CODES = frozenset({"03", "04", "17"})
# tpIntegra 2: "pagamento não integrado com o sistema de automação". O 1
# (integrado: TEF ou comércio eletrônico) obriga CNPJ da instituição de
# pagamento e o código de autorização (cAut, obrigatório em todas as UFs desde a
# NT 2025.001), e o pedido ainda não grava o cAut do cartão da loja online. O 2
# passa na regra da 391 sem mais campos; migrar a loja online para o 1 é passo
# seguinte (docs/runbooks/nfce-formas-de-pagamento-homologacao.md, "tpIntegra").
CARD_NOT_INTEGRATED = "2"

# xPag do 99: o leiaute exige a descrição quando a forma é "outros". A frase diz
# o que se sabe do pagamento, sem afirmar o que não se sabe.
_OTHER_DESCRIPTIONS = {
    "external": "Pagamento pelo intermediador da venda",
    "card": "Cartão sem tipo informado pelo gateway",
    "link": "Cartão sem tipo informado pelo gateway",
}
_PREPAID_DESCRIPTION = "Cartão pré-pago"


def _payment_group(payment: dict) -> dict:
    """``formas_pagamento`` e, quando houve troco em dinheiro, ``valor_troco``."""
    payment = dict(payment or {})
    forms = _payment_forms(payment)
    group: dict = {"formas_pagamento": forms}
    change_q = _declarable_change_q(payment, forms)
    if change_q:
        # vPag do dinheiro volta a ser o que veio na mão; a nota fecha por
        # Σ vPag − vTroco = vNF. O valor_total continua o líquido.
        cash = next(form for form in reversed(forms) if form["forma_pagamento"] == "01")
        cash["valor_pagamento"] = _money_q(_money_to_q(cash["valor_pagamento"]) + change_q)
        group["valor_troco"] = _money_q(change_q)
    return group


def _declarable_change_q(payment: dict, forms: list[dict]) -> int:
    """Troco que a nota pode declarar, em centavos; 0 quando não fecha.

    ``change_q`` e ``tendered_q`` são do PDV e do acerto de entrega
    (``docs/reference/data-schemas.md``): o dinheiro que veio na mão e o que
    voltou. Só se declara troco quando as três contas batem (dinheiro líquido da
    nota + troco = dinheiro entregue). Sem essa prova, o vPag líquido sem
    vTroco continua sendo uma nota válida, e inventar troco não é.
    """
    change_q = max(0, int(payment.get("change_q") or 0))
    tendered_q = max(0, int(payment.get("tendered_q") or 0))
    if not change_q or not tendered_q:
        return 0
    cash_q = sum(
        _money_to_q(form["valor_pagamento"]) for form in forms if form["forma_pagamento"] == "01"
    )
    if not cash_q or cash_q + change_q != tendered_q:
        return 0
    return change_q


def _payment_forms(payment: dict) -> list[dict]:
    payment = dict(payment or {})
    amount_q = int(payment.get("amount_q") or 0)
    tenders = payment.get("tenders") or []
    if tenders:
        forms = []
        for tender in tenders:
            tender_amount_q = int(tender.get("amount_q") or 0)
            if tender_amount_q <= 0:
                continue
            forms.append(_payment_form(
                tender.get("method") or payment.get("method"),
                tender.get("card_funding") or payment.get("card_funding"),
                tender_amount_q,
                pix_attested=bool(tender.get("pix_confirmed_by")),
            ))
        if forms:
            return forms

    if amount_q <= 0:
        raise FocusNFePayloadError("Pagamento fiscal exige payment.amount_q > 0.")
    return [_payment_form(payment.get("method"), payment.get("card_funding"), amount_q)]


def _payment_form(
    method: object, card_funding: object, amount_q: int, *, pix_attested: bool = False,
) -> dict:
    code = _payment_code(method, card_funding)
    if code == "17" and pix_attested:
        # Atestado por gente no balcão: o Pix não passou por cobrança com txid.
        code = "20"
    form = {"forma_pagamento": code, "valor_pagamento": _money_q(amount_q)}
    if code in CARD_CODES:
        form["tipo_integracao"] = CARD_NOT_INTEGRATED
    elif code == "99":
        form["descricao_pagamento"] = _other_description(method, card_funding)
    return form


def _other_description(method: object, card_funding: object) -> str:
    value = str(method or "").strip().lower()
    if value in _CARD_BY_GATEWAY and str(card_funding or "").strip().lower() == "prepaid":
        return _PREPAID_DESCRIPTION
    if value in _OTHER_DESCRIPTIONS:
        return _OTHER_DESCRIPTIONS[value]
    label = str(method or "").strip()
    return f"Outro meio: {label}"[:60] if label else "Outro meio de pagamento"


def _payment_total_q(payment: dict) -> int:
    payment = dict(payment or {})
    tenders = payment.get("tenders") or []
    if tenders:
        return sum(max(0, int(tender.get("amount_q") or 0)) for tender in tenders if isinstance(tender, dict))
    return max(0, int(payment.get("amount_q") or 0))


def _payment_code(method: object, card_funding: object = None) -> str:
    value = str(method or "cash").strip().lower()
    if value in _CARD_BY_GATEWAY:
        funding = str(card_funding or "").strip().lower()
        return _FUNDING_CODES.get(funding, "99")
    return PAYMENT_METHOD_CODES.get(value, "99")


def _customer_fields(customer: dict) -> dict:
    from shopman.utils.documents import is_valid_tax_id

    customer = dict(customer or {})
    tax_id = _digits(customer.get("tax_id") or customer.get("cpf") or customer.get("cnpj"))
    if tax_id and not is_valid_tax_id(tax_id):
        # Melhor falhar aqui (claro, acionável) que rejeição assíncrona da SEFAZ.
        raise FocusNFePayloadError(
            f"CPF/CNPJ do cliente inválido ({tax_id[:4]}…): confira os dígitos."
        )
    # Sem documento NÃO existe destinatário: o schema da NFe exige CPF/CNPJ/
    # idEstrangeiro em qualquer bloco `dest`, e o telefone mora DENTRO do
    # `enderDest` — mandar telefone/e-mail sem documento gera XML inválido
    # ("Element enderDest: This element is not expected"). Consumidor não
    # identificado na nota = nenhum campo destinatario_*. O defeito ficou
    # invisível enquanto o CPF do cadastro entrava compulsório em toda nota.
    if not tax_id:
        return {}
    fields = {}
    if len(tax_id) == 11:
        fields["cpf_destinatario"] = tax_id
    elif len(tax_id) == 14:
        fields["cnpj_destinatario"] = tax_id
    fields["indicador_inscricao_estadual_destinatario"] = "9"
    if customer.get("name"):
        fields["nome_destinatario"] = str(customer["name"])[:60]
    if customer.get("email"):
        fields["email_destinatario"] = str(customer["email"])
    phone = _digits(customer.get("phone"))
    if phone:
        fields["telefone_destinatario"] = phone
    return fields


def _focus_cnpj_emitente(config: dict) -> str:
    configured = _digits(config.get("cnpj_emitente"))
    if configured:
        return configured
    return _digits(_shop_document())


def _shop_document() -> str:
    try:
        from shopman.shop.models import Shop

        shop = Shop.load()
        return str(getattr(shop, "document", "") or "")
    except Exception:
        # A nota sai sem o CNPJ do emitente.
        logger.warning("focus_nfe.shop_document_lookup_failed", exc_info=True)
        return ""


_DH_RECBTO = re.compile(r"<dhRecbto>([^<]+)</dhRecbto>")


def _with_authorization_date(result: FiscalDocumentResult, config: dict) -> FiscalDocumentResult:
    """Completa a hora da Autorização de Uso a partir do XML autorizado.

    ⚠️ A resposta da Focus para NFC-e NÃO traz ``data_autorizacao`` nem
    ``data_emissao`` (medido em homologação em 28/10/2026, nota 723 do alpha), e
    o prazo de cancelamento do art. 35 conta dessa hora. Sem ela o
    ``fiscal.cancellation_path`` não mede o prazo, o cancelamento fora da janela
    ia à SEFAZ e voltava recusado ("autorizada há mais de 30 minutos"), em vez de
    abrir a pendência da nota de estorno. A hora oficial é o ``dhRecbto`` do
    protocolo, dentro do XML que a própria Focus publica.

    Falha em ler o XML não derruba a emissão: a nota está autorizada, e a falta
    da hora tem caminho próprio ("não deu para medir o prazo").
    """
    if not result.success or result.authorization_date or not result.xml_url:
        return result
    if result.status == CONTINGENCY_PENDING:
        # A contingência ainda não tem Autorização de Uso: o XML não traz protocolo.
        return result
    try:
        with urlopen(
            Request(result.xml_url, headers={"User-Agent": "django-shopman/focus-nfe"}),
            timeout=int(config.get("timeout") or 30),
        ) as response:
            xml = response.read().decode("utf-8", errors="replace")
    # A queda no meio da resposta (reset, ``RemoteDisconnected``, ``IncompleteRead``) não vira
    # ``URLError``: a família de transporte é ``OSError`` (já cobre HTTP/URL/timeout) e ``HTTPException``.
    except (OSError, HTTPException, ValueError):
        logger.warning("focus_nfe_authorization_date_unreadable xml_url=%s", result.xml_url, exc_info=True)
        return result
    match = _DH_RECBTO.search(xml)
    if match is None:
        logger.warning("focus_nfe_authorization_date_missing xml_url=%s", result.xml_url)
        return result
    result.authorization_date = match.group(1).strip()
    return result


def _document_result(response: dict, config: dict | None = None) -> FiscalDocumentResult:
    status = _norm(response.get("status"))
    access_key = _first(response, "chave_nfe", "chave_nfce", "chave_acesso", "chave")
    # Chave presente NÃO significa autorizada: o Focus devolve chave também em
    # "processando_autorizacao" e em consultas de notas rejeitadas. Sucesso
    # exige status autorizado; chave sozinha só vale em resposta sem status.
    success = status in {"autorizado", "authorized", "emitido", "emitida"} or (
        not status and bool(access_key)
    )
    if not success and status in {"processando_autorizacao", "processando", "processing"}:
        return FiscalDocumentResult(
            success=False,
            document_id=_first(response, "ref", "id"),
            access_key=str(access_key) if access_key else None,
            status="processing",
            error_code="focus_nfe_processing",
            error_message="NFC-e em processamento na SEFAZ: consultar novamente.",
        )
    # Em contingência ainda não há Autorização de Uso: nem hora, nem protocolo.
    pending = success and _contingency_pending(response)
    return FiscalDocumentResult(
        success=success,
        document_id=_first(response, "ref", "id"),
        document_number=_int_or_none(_first(response, "numero", "numero_nfce", "numero_nfe")),
        document_series=_int_or_none(_first(response, "serie")),
        access_key=str(access_key) if access_key else None,
        authorization_date=None if pending else _first(response, "data_autorizacao", "data_emissao"),
        protocol_number=None if pending else _first(response, "protocolo", "protocolo_autorizacao", "numero_protocolo"),
        xml_url=_focus_url(_first(response, "caminho_xml_nota_fiscal", "xml_url"), config),
        danfe_url=_focus_url(_first(response, "caminho_danfe", "danfe_url"), config),
        qrcode_url=_first(response, "qrcode_url", "url_qrcode", "qrcode"),
        status=(CONTINGENCY_PENDING if pending else "authorized") if success else "denied",
        error_code=None if success else _denied_error_code(response),
        error_message=None if success else _response_error_message(response),
    )


def _contingency_pending(response: dict) -> bool:
    """Nota emitida em contingência que a SEFAZ ainda não autorizou?

    Com a SEFAZ fora do ar, a Focus responde ``autorizado`` com
    ``contingencia_offline: true`` e ``contingencia_offline_efetivada: false``, e
    transmite a nota depois pela mesma referência
    (https://doc.focusnfe.com.br/docs/nfce-mecanismo-de-contingencia-offline.md).
    Ler só o ``status`` gravava essa nota como autorizada comum e ninguém
    acompanhava a efetivação (DEV-2026-1270).
    """
    return _flag(response.get("contingencia_offline")) and not _flag(
        response.get("contingencia_offline_efetivada")
    )


def _flag(value) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in {"true", "1", "sim"}


def _denied_error_code(response: dict) -> str:
    """Código da recusa. Rejeição da SEFAZ vira ``sefaz_<cStat>``.

    A Focus responde a NFC-e rejeitada com HTTP 201, ``status:
    "erro_autorizacao"``, ``status_sefaz`` (o cStat) e ``mensagem_sefaz`` —
    https://doc.focusnfe.com.br/reference/emitir_nfce. Sem o cStat no código, o
    handler não distinguia "GTIN recusado" (reemite "SEM GTIN",
    ``services.fiscal.SEFAZ_GTIN_REJECTION_CODES``) de qualquer outra recusa.
    """
    cstat = _digits(response.get("status_sefaz"))
    if _norm(response.get("status")) == "erro_autorizacao" and cstat:
        return f"sefaz_{cstat}"
    return str(_first(response, "codigo", "codigo_erro", default="focus_nfe_not_authorized"))


def _document_error_result(exc: Exception) -> FiscalDocumentResult:
    body = _error_body(exc)
    return FiscalDocumentResult(
        success=False,
        status="denied",
        error_code=f"focus_nfe_http_{getattr(exc, 'code', 'error')}",
        error_message=body or str(exc),
    )


def _cancellation_error_result(exc: Exception) -> FiscalCancellationResult:
    body = _error_body(exc)
    return FiscalCancellationResult(
        success=False,
        error_code=f"focus_nfe_http_{getattr(exc, 'code', 'error')}",
        error_message=body or str(exc),
    )


def _response_error_message(response: dict) -> str:
    errors = response.get("erros") or response.get("errors")
    if isinstance(errors, list) and errors:
        return "; ".join(str(item.get("mensagem") or item.get("message") or item) for item in errors)
    return str(
        response.get("mensagem_sefaz")
        or response.get("mensagem")
        or response.get("message")
        or "Focus NFe não autorizou a NFC-e."
    )


def _error_body(exc: Exception) -> str:
    if isinstance(exc, HTTPError):
        raw = exc.read().decode("utf-8") if exc.fp else ""
        if not raw:
            return f"HTTP {exc.code}"
        try:
            parsed = json.loads(raw)
            return _response_error_message(parsed)
        except json.JSONDecodeError:
            return raw[:500]
    if isinstance(exc, URLError):
        return str(exc.reason)
    return str(exc)


def _focus_url(value: object, config: dict | None = None) -> str | None:
    if not value:
        return None
    text = str(value)
    if text.startswith(("http://", "https://")):
        return text
    base = _base_url(config or {})
    return f"{base}{text if text.startswith('/') else '/' + text}"


def _first(data: dict, *keys: str, default=None):
    for key in keys:
        value = data.get(key)
        if value not in (None, ""):
            return value
    return default


def _digits(value: object) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def _decimal(value: object, *, places: str) -> str:
    quant = Decimal(places)
    return str(Decimal(str(value)).quantize(quant, rounding=ROUND_HALF_UP))


def _money_q(value: object) -> str:
    return _decimal(Decimal(int(value or 0)) / Decimal("100"), places="0.01")


def _sum_focus_money_q(rows: list[dict], field: str) -> int:
    total = Decimal("0")
    for row in rows:
        total += Decimal(str(row.get(field) or "0"))
    return int((total * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def _norm(value: object) -> str:
    return str(value or "").strip().lower()


def _int_or_none(value: object) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        # Número ou série da nota que o provedor devolveu e não se lê: o documento fica sem eles.
        logger.warning("focus_nfe.int_unreadable raw=%r", value)
        return None


__all__ = ["FocusNFeBackend"]
