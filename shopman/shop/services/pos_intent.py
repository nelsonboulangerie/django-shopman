"""Versioned POS sale intent contract.

The POS UI sends an operator intent. This module validates and normalizes that
intent before the Orderman/cashman services expand it into domain writes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from shopman.shop.services.pos_drawer import normalize_drawer_gate
from shopman.shop.services.refusals import OperatorRefusal

logger = logging.getLogger(__name__)

POS_SALE_INTENT_VERSION = "pos.sale-intent.v1"

# Teto de sanidade por linha. Uma padaria não vende 10.000 unidades do mesmo item
# numa comanda de balcão; o que chega acima disso é erro de digitação ou entrada
# malformada, e sem teto o número viajava até estourar a Decimal no fechamento.
MAX_LINE_QTY = 9999

_ALLOWED_TOP_LEVEL_KEYS = {
    "intent_version",
    "schema_version",
    "items",
    "customer_name",
    "customer_ref",
    "customer_phone",
    "customer_tax_id",
    "fiscal_tax_id",
    "customer_email",
    "customer_memory_action",
    "fulfillment_type",
    "sales_mode",
    "delivery_address",
    "delivery_address_structured",
    "delivery_date",
    "delivery_time_slot",
    "delivery_fee_override_q",
    "order_notes",
    "counter_service",
    "payment_method",
    "payment_collection",
    "payment_tenders",
    "tendered_q",
    "change_for_q",
    "receipt_channels",
    "receipt_email",
    "receipt_identity_choices",
    # A ORDEM do operador para que o contato do comprovante vire cadastro. O
    # e-mail e o CPF pedidos na nota são fatos DA VENDA (o cliente pode pedir no
    # endereço do contador, no CPF da empresa) e por isso nunca viram identidade
    # sozinhos. Recusar sempre também era errado: quem dita o endereço no balcão
    # quase sempre quer que ele fique. A tela pergunta, e a resposta viaja aqui.
    "save_receipt_contact",
    "save_receipt_tax_id",
    # A SEGUNDA PALAVRA sobre o CPF — só o caso divergente a exige, e sem ela o
    # service recusa sobrescrever o documento do cadastro.
    "save_receipt_tax_id_confirmed",
    "client_request_id",
    "tab_ref",
    "tab_session_key",
    "expected_revision",
    # O total que a tela MOSTROU ao operador no fechamento (centavos). O servidor
    # recalcula e recusa a venda se o dele for outro (``close_sale``). O mesmo
    # nome do checkout da loja (``shop/services/checkout.py``). Campo à parte: não
    # mexe no valor de nenhuma linha de pagamento.
    "expected_total_q",
    "manual_discount",
    # O cupom que o cliente trouxe: o mesmo da loja, com as mesmas portas e o
    # mesmo motor (``cart.check_coupon`` e o ``DiscountModifier``).
    "coupon_code",
    # A conta dividida: quanto cada pessoa deve e o que já deu. É da comanda e volta com
    # ela; o que a venda cobra segue em ``payment_tenders``.
    "split_bill",
    "manager_approval",
    "cash_shift_id",
    "pos_terminal_ref",
    # Venda feita SEM CONEXÃO e guardada na fila do PDV (WP-PDV-SEM-CONEXAO): a
    # hora em que o balcão cobrou e a hora da leitura de preços que a tela usou.
    # Só registro: o fechamento segue a mesma régua (total da tela conferido,
    # idempotência por ``client_request_id``). Vão para ``order.data.pos.offline``.
    "offline_captured_at",
    "offline_prices_at",
    # O fato da gaveta que liberou esta venda (DEV-2026-1528): vai para a linha
    # ``sale`` do livro, ``payload.drawer``. Só registro: nunca recusa a venda.
    "drawer_gate",
}
# ⚠️ `card` continua aceito e NÃO é resíduo: é o vocabulário da loja online
# (onde o gateway sabe a bandeira e a distinção não muda nada para quem compra) e
# é o que está gravado no histórico. O que o BALCÃO passa a oferecer são
# `credit`/`debit` — lá a diferença importa, porque prazo de recebimento e taxa
# da adquirente são outros. Quem decide o que o PDV OFERECE é
# `_POS_PAYMENT_METHOD_REFS` na projection; aqui é só o que o intent ACEITA.
_ALLOWED_PAYMENT_METHODS = {
    "cash", "pix", "card", "credit", "debit", "link", "external", "account", "mixed",
}
_ALLOWED_PAYMENT_COLLECTIONS = {"terminal", "on_delivery"}
_ALLOWED_RECEIPT_CHANNELS = {"print", "email"}

POS_SALE_INTENT_PAYLOAD_KEYS = tuple(sorted(_ALLOWED_TOP_LEVEL_KEYS))
POS_SALE_INTENT_PAYMENT_METHODS = tuple(sorted(_ALLOWED_PAYMENT_METHODS))
POS_SALE_INTENT_PAYMENT_COLLECTIONS = tuple(sorted(_ALLOWED_PAYMENT_COLLECTIONS))
POS_SALE_INTENT_RECEIPT_CHANNELS = tuple(sorted(_ALLOWED_RECEIPT_CHANNELS))


# O limite da observação do pedido. A tela do PDV usa o mesmo número.
ORDER_NOTES_LIMIT = 500

#: Como a venda de balcão sai (#3193): comer aqui ("here") ou levar ("to_go").
#: A tela tem os dois chips; ausente = o balcão não disse (venda anterior a isto).
COUNTER_SERVICES: tuple[str, ...] = ("here", "to_go")


@dataclass(eq=False)
class PosIntentError(OperatorRefusal):
    """Validation error with stable recovery metadata for POS surfaces.

    ⚠️ NÃO pode ser ``frozen``: ao atravessar qualquer ``@contextmanager`` o
    Python 3.12 faz ``exc.__traceback__ = tb`` no ``__exit__``, e a dataclass
    congelada estoura ``FrozenInstanceError`` — o 422 com ``code``/``field``
    virava 500 sob ``OperationalObservationMixin``. ``eq=False`` mantém a
    identidade de exceção normal (hash por identidade), como toda ``ValueError``.
    """

    code: str
    message: str
    field: str = ""
    focus: str = ""
    status: int = 422
    recovery: str = ""
    context: dict | None = None

    def __str__(self) -> str:
        return self.message

    def as_dict(self) -> dict:
        payload = {
            "code": self.code,
            "message": self.message,
            "field": self.field,
            "focus": self.focus,
            "recovery": self.recovery,
        }
        if self.context:
            payload["context"] = self.context
        return payload


class PosCommittedSaleError(PosIntentError):
    """A post-commit refusal always identifies the order that already exists."""

    def __init__(self, *, order_ref: str, **kwargs):
        super().__init__(**kwargs)
        self.order_ref = order_ref

    def as_dict(self) -> dict:
        return {**super().as_dict(), "order_ref": self.order_ref, "order_created": True}


@dataclass(frozen=True)
class PosSaleIntent:
    """Normalized POS sale intent ready for the POS application service."""

    version: str
    payload: dict
    warnings: tuple[str, ...] = ()


def parse_pos_sale_intent(raw: dict, *, for_commit: bool = True) -> PosSaleIntent:
    """Validate and normalize a raw POS sale intent.

    Missing ``intent_version`` is accepted for Python-level callers that still
    build payloads directly in tests/services. Any explicit unknown version is
    rejected so browser/API contracts fail loudly on drift.
    """
    if not isinstance(raw, dict):
        raise PosIntentError(
            code="invalid_payload",
            message="Payload do PDV precisa ser um objeto JSON.",
            focus="search",
            status=400,
        )

    version = str(raw.get("intent_version") or raw.get("schema_version") or POS_SALE_INTENT_VERSION).strip()
    if version != POS_SALE_INTENT_VERSION:
        raise PosIntentError(
            code="unknown_intent_version",
            message="Versão do contrato POS não reconhecida. Atualize a tela e tente novamente.",
            field="intent_version",
            focus="search",
            status=400,
            recovery="Atualize o PDV antes de reenviar a venda.",
        )

    unknown = sorted(str(key) for key in raw.keys() if key not in _ALLOWED_TOP_LEVEL_KEYS)
    if unknown:
        raise PosIntentError(
            code="unexpected_intent_field",
            message=f"Payload do PDV contém campo não permitido: {unknown[0]}.",
            field=unknown[0],
            focus="search",
            status=400,
            recovery="Atualize o PDV antes de reenviar a venda.",
        )

    payload = dict(raw)
    payload["intent_version"] = POS_SALE_INTENT_VERSION
    payload["items"] = _items(payload.get("items"), for_commit=for_commit)

    from shopman.shop.services.pos_sales_mode import validate_sales_mode

    validate_sales_mode(payload, require_ready=for_commit or bool(payload["items"]))
    fulfillment_type = _fulfillment_type(payload.get("fulfillment_type"))
    if payload.get("sales_mode") == "order" and not for_commit and not payload["items"] and not payload.get("fulfillment_type"):
        fulfillment_type = ""
    payload["fulfillment_type"] = fulfillment_type

    payload["customer_name"] = _text(payload.get("customer_name"), limit=160)
    payload["customer_ref"] = _text(payload.get("customer_ref"), limit=80)
    payload["customer_phone"] = _text(payload.get("customer_phone"), limit=80)
    payload["customer_tax_id"] = _text(payload.get("customer_tax_id"), limit=32)
    if payload["customer_tax_id"]:
        from shopman.utils.documents import is_valid_tax_id

        if not is_valid_tax_id(payload["customer_tax_id"]):
            # Acusar na digitação: rejeição assíncrona da SEFAZ chega depois
            # que o cliente já foi embora.
            raise PosIntentError(
                code="invalid_customer_tax_id",
                message="CPF/CNPJ inválido: confira os dígitos.",
                field="customer_tax_id",
                focus="customer_tax_id",
                recovery="Corrija o documento ou remova para emitir sem CPF.",
            )
    payload["customer_email"] = _emailish(payload.get("customer_email"), field="customer_email")
    payload["customer_memory_action"] = _text(payload.get("customer_memory_action"), limit=80)

    payload["delivery_address"] = _text(payload.get("delivery_address"), limit=400)
    payload["delivery_time_slot"] = _text(payload.get("delivery_time_slot"), limit=80)
    payload["delivery_date"] = _text(payload.get("delivery_date"), limit=32)
    # Acima do limite RECUSA com o campo, em vez de cortar em silêncio: o
    # detalhe da encomenda terminava no meio da frase e ninguém sabia (beta
    # test de 05/11/2026, PDV2-08). O campo da tela já para no mesmo limite.
    order_notes = str(payload.get("order_notes") or "").strip()
    if len(order_notes) > ORDER_NOTES_LIMIT:
        raise PosIntentError(
            code="order_notes_too_long",
            message=f"A observação passou de {ORDER_NOTES_LIMIT} caracteres.",
            field="order_notes",
            focus="order_notes",
            recovery="Encurte a observação e tente de novo.",
        )
    payload["order_notes"] = order_notes
    # Balcão: comer aqui ou levar (#3193, opção A do dono). Só existe no modo
    # balcão; na encomenda quem diz como o pedido sai é o recebimento.
    counter_service = str(payload.get("counter_service") or "").strip()
    if counter_service and counter_service not in COUNTER_SERVICES:
        raise PosIntentError(
            code="invalid_counter_service",
            message="Escolha Consumir aqui ou Para levar.",
            field="counter_service",
            focus="fulfillment",
        )
    payload["counter_service"] = counter_service if payload.get("sales_mode") != "order" else ""
    # A taxa NÃO vem daqui: quem a resolve é o motor de entrega (zona/faixa),
    # em `pos._resolve_delivery_fee`. O que atravessa o intent é só a EXCEÇÃO
    # que o operador assume — e ela é opcional de verdade: ausente significa
    # "resolva", nunca "cobre zero".
    payload["delivery_fee_override_q"] = _optional_nonnegative_int(
        payload.get("delivery_fee_override_q"), "delivery_fee_override_q"
    )
    payload["delivery_address_structured"] = _structured_address(payload.get("delivery_address_structured"))
    if for_commit and fulfillment_type == "delivery" and not payload["delivery_address"]:
        raise PosIntentError(
            code="delivery_address_required",
            message="Informe o endereço de entrega antes de validar.",
            field="delivery_address",
            focus="delivery_address",
            recovery="Preencha endereço, referência e horário prometido.",
        )

    payment_method = _payment_method(payload.get("payment_method") or "cash")
    payment_collection = _payment_collection(payload.get("payment_collection") or "terminal")
    # ``on_delivery`` is the legacy wire value for payment collected at the
    # physical hand-off.  Orders may be handed off either by delivery or by a
    # scheduled pickup; an immediate counter sale still always settles now.
    if fulfillment_type != "delivery" and not (
        payload.get("sales_mode") == "order" and fulfillment_type == "pickup"
    ):
        payment_collection = "terminal"
    if payment_collection == "on_delivery" and payment_method not in {"cash", "credit", "debit", "mixed"}:
        handoff = "retirada" if fulfillment_type == "pickup" else "entrega"
        raise PosIntentError(
            code="invalid_on_delivery_payment",
            message=f"Na {handoff}, use dinheiro ou cartão na maquininha.",
            field="payment_collection",
            focus="payment",
            recovery=f"PIX Efí e pagamentos online exigem confirmação automática antes da {handoff}.",
        )
    payload["payment_method"] = payment_method
    payload["payment_collection"] = payment_collection
    payload["payment_tenders"] = _tenders(payload.get("payment_tenders"))
    # Ausente = quem salvou não falou de divisão (tela antiga): a gravada fica.
    if "split_bill" in payload:
        payload["split_bill"] = _split_bill(payload["split_bill"])
    payload["tendered_q"] = _optional_nonnegative_int(payload.get("tendered_q"), "tendered_q")
    payload["expected_total_q"] = _optional_nonnegative_int(payload.get("expected_total_q"), "expected_total_q")
    # "Troco para quanto?" do pagamento na entrega — a MESMA chave canônica do
    # checkout da loja (payment.change_for_q). Só faz sentido no COD: fora dele
    # o valor é descartado (recebimento no terminal tem tendered_q).
    payload["change_for_q"] = (
        _optional_nonnegative_int(payload.get("change_for_q"), "change_for_q")
        if payment_collection == "on_delivery"
        else None
    )

    # DUAS perguntas, dois campos. `customer_tax_id` é IDENTIDADE (o documento do
    # cadastro, editado no painel do cliente); `fiscal_tax_id` é o CPF PEDIDO
    # nesta venda, que o checkout pergunta e que sai na nota. O cadastro só
    # empresta o valor inicial ao segundo — editar no checkout não volta para o
    # cadastro, nem quando o campo de lá está vazio.
    #
    # Emitir ou não continua fora daqui: é decisão da regra
    # (`SHOPMAN_FISCAL_EMISSION_RESOLVER`), nunca do balcão.
    payload["fiscal_tax_id"] = _text(payload.get("fiscal_tax_id"), limit=20)
    if payload["fiscal_tax_id"]:
        from shopman.utils.documents import is_valid_tax_id

        digits = "".join(ch for ch in payload["fiscal_tax_id"] if ch.isdigit())
        if not is_valid_tax_id(digits):
            raise PosIntentError(
                code="invalid_fiscal_tax_id",
                message="CPF/CNPJ da nota inválido: confira os dígitos.",
                field="fiscal_tax_id",
                focus="receipt",
                recovery="Corrija o documento ou desligue \"CPF na nota\".",
            )
        payload["fiscal_tax_id"] = digits
    payload["receipt_channels"] = _receipt_channels(payload.get("receipt_channels"))
    payload["receipt_email"] = (
        _emailish(payload.get("receipt_email"), field="receipt_email")
        if "email" in payload["receipt_channels"] else ""
    )
    if for_commit and "email" in payload["receipt_channels"] and not payload["receipt_email"]:
        raise PosIntentError(
            code="receipt_email_required",
            message="Informe o e-mail para enviar o comprovante.",
            field="receipt_email",
            focus="receipt_email",
            recovery="Preencha o e-mail ou altere o comprovante para não emitir.",
        )

    # Sem valor não há o que salvar: a ordem sem o campo preenchido é ruído, e
    # deixá-la passar faria o balcão mandar "grave" sobre string vazia.
    payload["save_receipt_contact"] = _flag(payload.get("save_receipt_contact")) and bool(payload["receipt_email"])
    payload["save_receipt_tax_id"] = _flag(payload.get("save_receipt_tax_id")) and bool(payload["fiscal_tax_id"])
    # Confirmação sem a ordem que ela confirma é ruído — e ruído que autorizaria
    # uma troca de identidade fiscal se algum dia viajasse sozinha.
    payload["save_receipt_tax_id_confirmed"] = (
        _flag(payload.get("save_receipt_tax_id_confirmed")) and payload["save_receipt_tax_id"]
    )

    from shopman.shop.services.pos_receipt_identity import receipt_identity_choices

    payload["receipt_identity_choices"] = receipt_identity_choices(payload.get("receipt_identity_choices"))
    payload["client_request_id"] = _client_request_id(payload.get("client_request_id"))
    payload["tab_ref"] = _text(payload.get("tab_ref"), limit=64)
    payload["tab_session_key"] = _text(payload.get("tab_session_key"), limit=120)

    payload["manual_discount"] = _manual_discount(payload.get("manual_discount"))
    # Mesma grafia do cadastro (``Coupon.code`` em maiúsculas, migração 0110).
    payload["coupon_code"] = _text(payload.get("coupon_code"), limit=50).upper()
    payload["manager_approval"] = _manager_approval(payload.get("manager_approval"))
    if payload.get("cash_shift_id") not in (None, ""):
        payload["cash_shift_id"] = _nonnegative_int(payload.get("cash_shift_id"), "cash_shift_id")
    payload["pos_terminal_ref"] = _text(payload.get("pos_terminal_ref"), limit=120)
    for key in ("offline_captured_at", "offline_prices_at"):
        if key in payload:
            payload[key] = _iso_instant(payload.get(key), field=key)
    if "drawer_gate" in payload:
        payload["drawer_gate"] = normalize_drawer_gate(payload.get("drawer_gate"))

    return PosSaleIntent(version=POS_SALE_INTENT_VERSION, payload=payload)


def _items(raw, *, for_commit: bool) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        if for_commit:
            raise PosIntentError(
                code="cart_empty",
                message="A venda está vazia. Lance um produto antes de validar.",
                field="items",
                focus="search",
            )
        return []
    items = []
    seen_line_ids: set[str] = set()
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            raise PosIntentError("invalid_item", "Item inválido na venda.", field=f"items.{idx}", focus="search")
        sku = _text(item.get("sku"), limit=120)
        if not sku:
            raise PosIntentError("item_sku_required", "Item sem SKU na venda.", field=f"items.{idx}.sku", focus="search")
        weighed = _weighed(item.get("weighed"), f"items.{idx}.weighed")
        # Linha pesada: a quantidade NÃO vem do navegador. Ela sai do que o
        # operador tem em mãos (valor da etiqueta ou peso), convertido pelo preço
        # do quilo do catálogo em ``weighed_sale.apply_to_payload`` — que precisa
        # do banco e por isso roda no service, logo depois deste parser.
        qty = 1 if weighed else _positive_int(item.get("qty", 1), f"items.{idx}.qty")
        unit_price_q = _nonnegative_int(item.get("unit_price_q", 0), f"items.{idx}.unit_price_q")
        entry = {
            "sku": sku,
            "name": _text(item.get("name"), limit=180),
            "qty": qty,
            "unit_price_q": unit_price_q,
            "notes": _text(item.get("notes"), limit=280),
        }
        # A IDENTIDADE da linha, gerada pelo cliente. Este parser copia campo a
        # campo, então o que ele não nomeia não existe daqui para dentro: sem esta
        # linha o `line_id` morria na porta e o servidor regerava a identidade a
        # cada save. Com duas linhas do mesmo SKU (o segundo chá, pedido depois do
        # primeiro ir para a cozinha) isso significava desconto e observação
        # trocando de dono, e a comanda re-disparando no fechamento.
        #
        # Ausente é legítimo: o kernel gera (``Session._normalize_items``). O que
        # não é legítimo é REPETIDO — duas linhas com o mesmo id colapsam numa só
        # no `_persist_items`, e a linha comida some sem erro.
        line_id = _text(item.get("line_id"), limit=64)
        if line_id:
            if line_id in seen_line_ids:
                raise PosIntentError(
                    code="duplicate_line_id",
                    message="Duas linhas da venda estão registradas como o mesmo item.",
                    field=f"items.{idx}.line_id",
                    focus="cart",
                )
            seen_line_ids.add(line_id)
            entry["line_id"] = line_id
        # Preço de ETIQUETA da linha. A review precisa dele para medir o desconto
        # manual como o kernel mede — contra a tabela, e só valendo se ganhar do
        # automático. É ADVISORY: quando há comanda, o servidor sobrescreve pelo
        # que a sessão carimbou (``_stamp_list_prices_from_session``), e quem
        # cobra de verdade é o kernel no fechamento.
        list_price_q = _optional_nonnegative_int(item.get("list_price_q"), f"items.{idx}.list_price_q")
        if list_price_q:
            entry["list_price_q"] = list_price_q
        line_discount = _line_discount(item.get("discount"))
        if line_discount:
            entry["discount"] = line_discount
        if weighed:
            entry["weighed"] = weighed
        # Escolha no produto (sabor, adicionais): só ``{group, ref}`` passa daqui.
        # Nome, preço e insumo o serviço relê do cadastro (``product_options``).
        options = _options(item.get("options"), f"items.{idx}.options")
        if options:
            entry["options"] = options
        items.append(entry)
    return items


def _options(raw, field: str) -> list[dict]:
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list) or len(raw) > 20:
        raise PosIntentError("invalid_options", "Escolha do item inválida.", field=field, focus="cart")
    out = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise PosIntentError("invalid_options", "Escolha do item inválida.", field=field, focus="cart")
        group = _text(entry.get("group"), limit=40)
        ref = _text(entry.get("ref"), limit=40)
        if not group or not ref:
            raise PosIntentError("invalid_options", "Escolha do item inválida.", field=field, focus="cart")
        out.append({"group": group, "ref": ref})
    return out


#: Onde a autoria mora na linha da sessão (``items[].meta``). Ver
#: ``docs/reference/data-schemas.md``.
POS_AUTHORSHIP_META_KEY = "pos_authorship"


@dataclass(frozen=True)
class PosLineAuthor:
    """Quem pratica o ato sobre a linha.

    ``id`` é o ``User.pk`` como texto (estável: sobrevive a renomear a pessoa);
    ``label`` é o nome legível NO MOMENTO do ato, congelado na linha.
    """

    id: str
    label: str


def pos_line_author(operator_username: str) -> PosLineAuthor:
    """Resolve o operador da requisição. Sem ``User``, recusa: autoria sem dono é
    promessa vazia, e a tela diria "Lançado por" alguém que ninguém sabe quem é."""
    from django.contrib.auth import get_user_model

    User = get_user_model()
    username = str(operator_username or "").strip()
    user = User.objects.filter(**{User.USERNAME_FIELD: username}).first() if username else None
    if user is None:
        raise PosIntentError(
            code="operator_unidentified",
            message="Operador não identificado. Entre de novo com seu PIN ou crachá.",
            focus="search",
            status=403,
            recovery="Identifique-se no PDV antes de alterar a comanda.",
        )
    return PosLineAuthor(id=str(user.pk), label=user.get_full_name().strip() or user.get_username())


def stamp_line_authorship(items: list[dict], *, previous_items: list[dict], author: PosLineAuthor, at: str) -> None:
    """O ÚNICO escritor da autoria por linha: carimba ``items[i]["pos_authorship"]``.

    Compara cada linha do payload com a da sessão pelo ``line_id``. Linha nova
    ganha ``created_*``; linha cujo conteúdo que o operador controla mudou ganha
    ``updated_*`` e PRESERVA ``created_*``; linha igual carrega o carimbo que já
    tinha. Linha que existia sem carimbo não ganha ``created_*`` inventado.
    """
    previous = {
        str(item.get("line_id")): item for item in (previous_items or []) if item.get("line_id")
    }
    for item in items:
        before = previous.get(str(item.get("line_id") or ""))
        if before is None:
            item[POS_AUTHORSHIP_META_KEY] = {
                "created_by": author.id,
                "created_label": author.label,
                "created_at": at,
            }
            continue
        stamp = dict((before.get("meta") or {}).get(POS_AUTHORSHIP_META_KEY) or {})
        if _payload_line_content(item) != _session_line_content(before):
            stamp.update({"updated_by": author.id, "updated_label": author.label, "updated_at": at})
        if stamp:
            item[POS_AUTHORSHIP_META_KEY] = stamp


def _qty_key(value) -> str:
    from decimal import Decimal, InvalidOperation

    try:
        return str(Decimal(str(value)).normalize())
    except (InvalidOperation, TypeError, ValueError):
        return str(value)


def _weighed_input(raw) -> dict | None:
    """Só o que o operador digitou; o peso resolvido é do catálogo."""
    if not isinstance(raw, dict):
        return None
    entry = raw.get("entry")
    field = "label_q" if entry == "label" else "weight_g"
    return {"entry": entry, field: raw.get(field)}


def _discount_input(raw) -> dict | None:
    if not isinstance(raw, dict) or not raw:
        return None
    return {"type": raw.get("type"), "value": float(raw.get("value") or 0), "reason": raw.get("reason") or ""}


def _payload_line_content(item: dict) -> tuple:
    weighed = _weighed_input(item.get("weighed"))
    return (
        str(item.get("sku") or ""),
        None if weighed else _qty_key(item.get("qty", 1)),
        str(item.get("notes") or "").strip(),
        _discount_input(item.get("discount")),
        weighed,
        _options_key(item.get("options")),
    )


def _session_line_content(item: dict) -> tuple:
    meta = item.get("meta") or {}
    weighed = _weighed_input(meta.get("weighed"))
    return (
        str(item.get("sku") or ""),
        None if weighed else _qty_key(item.get("qty", 1)),
        str(meta.get("notes") or "").strip(),
        _discount_input(meta.get("manual_discount")),
        weighed,
        _options_key(meta.get("options")),
    )


def _options_key(options) -> str:
    from shopman.shop import product_options

    return product_options.signature(options if isinstance(options, list) else [])


def _weighed(raw, field: str) -> dict | None:
    """O que o operador tem em mãos para a linha vendida por peso.

    ``{"entry": "label", "label_q": 2805}`` — o valor impresso na etiqueta, em
    centavos (o padrão: é o número maior e mais legível da etiqueta); ou
    ``{"entry": "weight", "weight_g": 312}`` — o peso, em gramas, só com a entrada
    por peso ligada na loja. Nunca um preço: o preço do quilo é do catálogo (ver
    ``shop/services/weighed_sale.py``).
    """
    if raw in (None, "", {}):
        return None
    if not isinstance(raw, dict):
        raise PosIntentError("invalid_weighed", "Venda por peso inválida.", field=field, focus="cart")
    entry = str(raw.get("entry") or "").strip().lower()
    if entry == "label":
        label_q = _positive_int_unbounded(raw.get("label_q"), f"{field}.label_q")
        return {"entry": "label", "label_q": label_q}
    if entry == "weight":
        weight_g = _positive_int_unbounded(raw.get("weight_g"), f"{field}.weight_g")
        return {"entry": "weight", "weight_g": weight_g}
    raise PosIntentError(
        "invalid_weighed",
        "Informe o valor da etiqueta ou o peso.",
        field=field,
        focus="cart",
    )


def _positive_int_unbounded(value, field: str) -> int:
    """Inteiro positivo sem o teto de quantidade (centavos e gramas passam de 9999)."""
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise PosIntentError("invalid_number", "Número inválido no POS.", field=field, focus="cart") from exc
    if parsed <= 0:
        raise PosIntentError("invalid_number", "Informe um valor maior que zero.", field=field, focus="cart")
    return parsed


def _line_discount(raw) -> dict | None:
    """Desconto manual de LINHA: ``percent`` (0–100) ou ``fixed`` (reais/unidade).

    ⚠️ O teto de 100 vale SÓ para percentual. Aplicado sem olhar o tipo, ele
    destruía um desconto em reais silenciosamente — R$ 150,00 numa linha cara
    virava R$ 100,00, e nada na tela dizia por quê. O ``fixed`` é clampado onde
    ele tem significado: contra o preço da própria linha, no kernel.
    """
    if not isinstance(raw, dict):
        return None
    try:
        value = float(raw.get("value") or 0)
    except (TypeError, ValueError):
        # O desconto que o operador deu não se lê: a linha sai a preço cheio.
        logger.warning("pos_intent.line_discount_unreadable raw=%r", raw.get("value"))
        return None
    if value <= 0:
        return None
    kind = str(raw.get("type") or "percent").strip().lower()
    if kind not in {"percent", "fixed"}:
        kind = "percent"
    return {
        "type": kind,
        "value": value if kind == "fixed" else min(100.0, value),
        "reason": _text(raw.get("reason"), limit=120) or "cortesia",
    }


def _tenders(raw) -> list[dict] | None:
    if raw in (None, "", []):
        return None
    if not isinstance(raw, list):
        raise PosIntentError("invalid_tenders", "Pagamentos informados são inválidos.", field="payment_tenders", focus="payment")
    tenders = []
    for idx, tender in enumerate(raw):
        if not isinstance(tender, dict):
            raise PosIntentError("invalid_tender", "Pagamento informado é inválido.", field=f"payment_tenders.{idx}", focus="payment")
        amount_q = _nonnegative_int(tender.get("amount_q"), f"payment_tenders.{idx}.amount_q")
        if amount_q <= 0:
            continue
        entry = {
            "method": _payment_method(tender.get("method") or "external"),
            "amount_q": amount_q,
            "collection": _payment_collection(tender.get("collection") or "terminal"),
            "reference": _text(tender.get("reference"), limit=120),
        }
        # O gesto "Recebi o Pix" da venda mista (P1-7). Só o booleano viaja: quem e
        # quando são carimbados no servidor, nunca aceitos do navegador.
        if entry["method"] == "pix" and tender.get("pix_confirmed") is True:
            entry["pix_confirmed"] = True
        tenders.append(entry)
    return tenders


def _split_bill(raw) -> dict:
    """A conta dividida, lida ao pé da letra: o que não é exatamente a forma combinada é recusado.

    Nada aqui se converte, se completa ou se descarta: um pagamento lido pela metade some da
    comanda, e quem já pagou paga de novo. ``{}`` é "Não dividir", e só ele. O total é o de
    quando a conta se dividiu: não se compara com o da comanda, para o item que entra depois salvar.
    """
    if raw == {}:
        return {}

    def refuse(path: str, message: str = "A divisão da conta chegou incompleta."):
        recovery = 'No Pagamento, abra "Dividir conta" e divida de novo.'
        raise PosIntentError("invalid_split", message, field=f"split_bill{path}", focus="payment", recovery=recovery)

    def check(value, path: str, kind: type, required: tuple = (), optional: tuple = ()):
        if not isinstance(value, kind):
            refuse(path)
        for key in (*required, *value) if kind is dict else ():
            if key not in value or key not in (*required, *optional):
                refuse(f"{path}.{key}")
        return value

    def cents(value, path: str, least: int) -> int:
        # ``type`` e não ``isinstance``: ``True`` é um ``int`` para o Python.
        if type(value) is not int or value < least:
            refuse(path, "Um valor da divisão da conta não é válido.")
        return value

    def payment(line, path: str) -> dict:
        check(line, path, dict, ("method", "amount_q"), ("pix_confirmed",))
        if check(line["method"], f"{path}.method", str) not in _ALLOWED_PAYMENT_METHODS - {"mixed"}:
            refuse(f"{path}.method")
        cents(line["amount_q"], f"{path}.amount_q", 1)
        if "pix_confirmed" in line and (line["pix_confirmed"] is not True or line["method"] != "pix"):
            refuse(f"{path}.pix_confirmed")
        return dict(line)

    check(raw, "", dict, ("total_q", "parts"))
    parts = []
    for idx, part in enumerate(check(raw["parts"], ".parts", list) or refuse(".parts")):
        path = f".parts.{idx}"
        check(part, path, dict, ("owed_q",), ("payments",))
        lines = check(part.get("payments", []), f"{path}.payments", list)
        parts.append({
            # Zero é válido: outra pessoa pagou a conta toda, e esta não deve nada.
            "owed_q": cents(part["owed_q"], f"{path}.owed_q", 0),
            "payments": [payment(line, f"{path}.payments.{n}") for n, line in enumerate(lines)],
        })
    if sum(part["owed_q"] for part in parts) != cents(raw["total_q"], ".total_q", 0):
        refuse(".total_q", "As partes da conta não somam o total.")
    return {"total_q": raw["total_q"], "parts": parts}


def _structured_address(raw) -> dict:
    if not isinstance(raw, dict):
        return {}
    text_limits = {
        "formatted_address": 500,
        "route": 200,
        "street_number": 40,
        "neighborhood": 120,
        "city": 120,
        "state": 80,
        "state_code": 10,
        "postal_code": 40,
        "country": 120,
        "country_code": 10,
        "place_id": 255,
        "complement": 160,
        "delivery_instructions": 500,
        "reference": 160,
    }
    cleaned: dict = {}
    for key, value in raw.items():
        if key in text_limits:
            text = _text(value, limit=text_limits[key])
            if text:
                cleaned[key] = text
        elif key in {"latitude", "longitude"}:
            number = _optional_float(value)
            if number is not None:
                cleaned[key] = number
        elif key == "is_verified":
            cleaned[key] = bool(value)
    return cleaned


def _manual_discount(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    discount_q = _optional_nonnegative_int(raw.get("discount_q"), "manual_discount.discount_q") or 0
    discount_type = str(raw.get("type") or "percent").strip().lower()
    if discount_type not in {"percent", "fixed"}:
        discount_type = "percent"
    value = raw.get("value", "")
    value_text = _text(value, limit=40)
    if discount_type == "percent" and value_text:
        try:
            percent = Decimal(value_text.replace(",", "."))
        except InvalidOperation:
            percent = Decimal("NaN")
        if not percent.is_finite() or percent < 0 or percent > 100:
            raise PosIntentError(
                "invalid_discount", "Informe um percentual de desconto entre 0 e 100.",
                field="manual_discount.value", focus="payment",
            )
    if discount_q <= 0 and not value_text:
        return None
    return {
        "type": discount_type,
        "value": value_text,
        "discount_q": discount_q,
        "reason": _text(raw.get("reason") or "cortesia", limit=120),
    }


def _manager_approval(raw) -> dict | None:
    """As DUAS portas do desafio gerencial — crachá e usuário+PIN.

    ⚠️ O parser copiava só ``username``/``pin``, então o crachá morria aqui: mesmo que
    a tela o mandasse, ele nunca chegava ao validador. O gerente com o crachá no
    pescoço liberava uma sangria encostando o crachá e precisava digitar usuário e PIN
    para liberar um desconto — e atrito é o que faz o time deixar de chamar o gerente.
    """
    if not isinstance(raw, dict):
        return None
    username = _text(raw.get("username"), limit=150)
    pin = str(raw.get("pin") or "")
    badge = _text(raw.get("badge"), limit=150)
    # O carimbo assinado que o diálogo do gerente devolve na venda (#2558): é
    # ele, e não o PIN, que o fechamento resgata. Ver ``issue_sale_approval``.
    token = str(raw.get("token") or "").strip()[:1024]
    if not username and not pin and not badge and not token:
        return None
    return {"username": username, "pin": pin, "badge": badge, "token": token}


def _fulfillment_type(value) -> str:
    return "delivery" if str(value or "pickup").strip().lower() == "delivery" else "pickup"


def _payment_method(value) -> str:
    method = str(value or "cash").strip().lower()
    if method not in _ALLOWED_PAYMENT_METHODS:
        raise PosIntentError("invalid_payment_method", "Forma de pagamento inválida.", field="payment_method", focus="payment")
    return method


def _payment_collection(value) -> str:
    collection = str(value or "terminal").strip().lower()
    if collection not in _ALLOWED_PAYMENT_COLLECTIONS:
        raise PosIntentError("invalid_payment_collection", "Recebimento inválido.", field="payment_collection", focus="payment")
    return collection


def _receipt_channels(value) -> list[str]:
    """Canais do comprovante — MULTI: imprimir E enviar não competem.

    "Sem comprovante" não é um estado: é a lista vazia. Canal desconhecido é
    recusa, não silêncio ([[feedback_rules_run_as_configured_or_not_at_all]]).
    """
    if value in (None, ""):
        return []
    if not isinstance(value, (list, tuple)):
        raise PosIntentError("invalid_receipt_channels", "Canais de comprovante inválidos.", field="receipt_channels", focus="receipt")
    channels = []
    for raw in value:
        channel = str(raw or "").strip().lower()
        if channel not in _ALLOWED_RECEIPT_CHANNELS:
            raise PosIntentError("invalid_receipt_channels", "Canais de comprovante inválidos.", field="receipt_channels", focus="receipt")
        if channel not in channels:
            channels.append(channel)
    return channels


def _client_request_id(value) -> str:
    raw = _text(value, limit=128)
    if not raw:
        return ""
    safe = "".join(ch for ch in raw if ch.isalnum() or ch in "-_:")
    if safe != raw:
        raise PosIntentError("invalid_client_request_id", "Identificador local da venda inválido.", field="client_request_id", focus="search")
    return raw


def _emailish(value, *, field: str) -> str:
    text = _text(value, limit=180).lower()
    if not text:
        return ""
    if "@" not in text or text.startswith("@") or text.endswith("@"):
        raise PosIntentError("invalid_email", "E-mail inválido.", field=field, focus="receipt_email")
    return text


def _flag(value) -> bool:
    """Um booleano do balcão — o JSON do navegador manda ``true``, ``"true"`` ou ``1``."""
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "on", "yes"}
    return bool(value)


def _iso_instant(value, *, field: str) -> str:
    """Um instante ISO 8601 com fuso, devolvido normalizado (ou vazio).

    Sem fuso é recusa: a fila guarda a hora do TABLET, e uma hora sem fuso lida
    no servidor viraria outra hora em silêncio.
    """
    from datetime import datetime

    raw = _text(value, limit=40)
    if not raw:
        return ""
    try:
        instant = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        instant = None
    if instant is None or instant.tzinfo is None:
        raise PosIntentError(
            f"invalid_{field}",
            "A hora da venda sem conexão chegou num formato que o servidor não lê.",
            field=field,
            focus="payment",
        )
    return instant.isoformat()


def _text(value, *, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) > limit:
        text = text[:limit]
    return text


def _optional_float(value) -> float | None:
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):  # silêncio-deliberado: opcional ilegível é ausente
        return None


def _positive_int(value, field: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise PosIntentError("invalid_number", "Número inválido no POS.", field=field, focus="search") from exc
    if parsed <= 0:
        raise PosIntentError("invalid_quantity", "Quantidade precisa ser maior que zero.", field=field, focus="search")
    if parsed > MAX_LINE_QTY:
        # Sem teto, uma quantidade absurda (dedo preso no 9, leitor despejando
        # dígitos) estourava a Decimal lá adiante, no meio do fechamento, e virava
        # HTTP 500 sem mensagem. Recusa aqui, com o dialeto de erro do PDV.
        raise PosIntentError(
            "quantity_too_large",
            f"Quantidade acima do máximo de {MAX_LINE_QTY} por item.",
            field=field,
            focus="search",
        )
    return parsed


def _nonnegative_int(value, field: str) -> int:
    parsed = _optional_nonnegative_int(value, field)
    return int(parsed or 0)


def _optional_nonnegative_int(value, field: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise PosIntentError("invalid_number", "Número inválido no POS.", field=field, focus="payment") from exc
    if parsed < 0:
        raise PosIntentError("invalid_negative_amount", "Valor não pode ser negativo.", field=field, focus="payment")
    return parsed


__all__ = [
    "POS_SALE_INTENT_PAYLOAD_KEYS",
    "POS_SALE_INTENT_PAYMENT_COLLECTIONS",
    "POS_SALE_INTENT_PAYMENT_METHODS",
    "POS_SALE_INTENT_RECEIPT_CHANNELS",
    "POS_SALE_INTENT_VERSION",
    "PosIntentError",
    "PosSaleIntent",
    "parse_pos_sale_intent",
]


def pos_session_revision(session) -> str:
    """Opaque observed version; clients return it without deriving one."""
    return f"v1:{session.rev}:{session.updated_at.isoformat()}"
