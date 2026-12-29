"""Backstage API — POS, Production, Day Closing, Orders Queue.

GET endpoints (read views):
  GET  /api/v1/backstage/pos/                 → POS terminal projection
  GET  /api/v1/backstage/production/          → Production board for today
  GET  /api/v1/backstage/production/kds/      → Production KDS (started WOs)
  GET  /api/v1/backstage/production/reports/  → Production reports (manager; ?format=csv)
  GET  /api/v1/backstage/production/management/ → Day KPIs (yield, capacity, late)
  GET  /api/v1/backstage/production/weighing/blind-map/ → Blind code ↔ prep map (manager)
  GET  /api/v1/backstage/closing/             → Day closing snapshot
  GET  /api/v1/backstage/orders/              → Operator order queue

POST endpoints (operator actions):
  POST /api/v1/backstage/orders/<ref>/advance/  → next status
  POST /api/v1/backstage/orders/<ref>/confirm/  → confirm pending order
  POST /api/v1/backstage/orders/<ref>/reject/   → reject pending order
  POST /api/v1/backstage/orders/<ref>/cancel/   → cancel order
  POST /api/v1/backstage/orders/<ref>/settle-delivery-cash/ → settle COD cash
  POST /api/v1/backstage/orders/<ref>/requeue-fiscal/ → requeue NFC-e emission
  POST /api/v1/backstage/orders/<ref>/resend-payment-link/ → resend the payment-link notice
  POST /api/v1/backstage/orders/<ref>/notes/    → save the operator's kitchen note
  POST /api/v1/backstage/production/plan/                 → plan/adjust matrix cell
  POST /api/v1/backstage/production/<wo_id>/start/        → start a planned WO
  POST /api/v1/backstage/production/<wo_id>/finish/       → finish a started WO
  POST /api/v1/backstage/production/quick-finish/         → plan + finish in one step
  POST /api/v1/backstage/production/<wo_id>/void/         → void work order
  POST /api/v1/backstage/closing/                    → finalize day closing
  POST /api/v1/backstage/pos/cash/open/              -> open cash shift
  POST /api/v1/backstage/pos/cash/close/             -> close cash shift
  POST /api/v1/backstage/pos/cash/movement/          → register cash movement
  GET  /api/v1/backstage/pos/cash/report/            → X/Z readings + shift history
  POST /api/v1/backstage/pos/sale/review/            → validate POS checkout without commit
  POST /api/v1/backstage/pos/sale/recent/cancel/     → cancel recent POS sale
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth import login
from django.core.exceptions import ObjectDoesNotExist
from django.db import IntegrityError, transaction
from django.http import FileResponse
from django.utils import timezone
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework.permissions import AllowAny
from rest_framework.renderers import BaseRenderer, JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView
from shopman.utils.monetary import format_money

from shopman.backstage import station_trust
from shopman.backstage.api._production_filters import (
    ProductionBlindMapQuerySerializer,
    ProductionBoardQuerySerializer,
    ProductionDateQuerySerializer,
    ProductionKDSQuerySerializer,
    ProductionManagementQuerySerializer,
    ProductionMiseEnPlaceQuerySerializer,
    ProductionWeighingQuerySerializer,
    encode_report_cursor,
    report_filters,
    validated_query,
)
from shopman.backstage.api._production_mutations import (
    ProductionBlindCodeAllocationSerializer,
    ProductionFinishMutationSerializer,
    ProductionFormulaDeviationMutationSerializer,
    ProductionMutationValidationError,
    ProductionOldDoughMutationSerializer,
    ProductionOvenArmMutationSerializer,
    ProductionOvenConcludeMutationSerializer,
    ProductionPlanMutationSerializer,
    ProductionPurchaseRequestSerializer,
    ProductionQualityCorrectionMutationSerializer,
    ProductionQualityReviewBatchMutationSerializer,
    ProductionQualityReviewMutationSerializer,
    ProductionQuickFinishMutationSerializer,
    ProductionShortageAuthorizationSerializer,
    ProductionStartMutationSerializer,
    ProductionVoidMutationSerializer,
    validated_body,
)
from shopman.backstage.api.pos_concurrency import tab_command
from shopman.backstage.api.production_freshness import (
    authorized_override_proof,
    override_attempt_digest,
    override_proof_error,
    override_shortage_snapshot,
    projection_revision_scope,
    signed_override_proof,
    validate_override_proof,
)
from shopman.backstage.api.telemetry import OperationalObservationMixin
from shopman.backstage.api.throttles import POSCustomerSearchThrottle
from shopman.backstage.constants import POS_CHANNEL_REF
from shopman.backstage.models import SignInMethod, SignInOutcome
from shopman.backstage.parsing import as_bool
from shopman.backstage.permissions import ORDER_BOARD_PERMISSIONS, can_audit_cash
from shopman.backstage.projections.cash_session import build_cash_session_report
from shopman.backstage.projections.closing import build_day_closing
from shopman.backstage.projections.hub import purchase_surface_url
from shopman.backstage.projections.order_queue import build_operator_order, build_two_zone_queue, payment_link_notice
from shopman.backstage.projections.pos import (
    build_open_tab,
    build_pos,
    build_pos_availability,
    build_pos_customer_lookup,
    build_pos_customer_lookup_by_ref,
    build_pos_customer_search,
    build_pos_shift_summary,
    build_pos_tabs,
    review_line_prices,
)
from shopman.backstage.projections.pos_payment_delivery import build_pos_payment_delivery
from shopman.backstage.projections.production import (
    build_production_blind_map,
    build_production_board,
    build_production_dashboard,
    build_production_forecast,
    build_production_kds,
    build_production_mise_en_place,
    build_production_report_page,
    build_production_reports,
    build_production_weighing,
    build_qc_kiosk,
    resolve_production_access,
    sort_production_reports,
)
from shopman.backstage.services import cash_float, operator_session, sign_in_audit
from shopman.backstage.services import (
    closing as closing_service,
)
from shopman.backstage.services import (
    orders as orders_service,
)
from shopman.backstage.services import (
    pos as pos_service,
)
from shopman.backstage.services import (
    production as production_service,
)
from shopman.backstage.services.blind_prep_codes import allocate_blind_prep_codes
from shopman.backstage.services.exceptions import (
    OrderConflict,
    OrderEditError,
    OrderError,
    POSError,
    POSTerminalAmbiguous,
    ProductionConflict,
    ProductionError,
    ProductionNotFound,
)
from shopman.backstage.services.production import ProductionOrderShortError, ProductionStockShortError
from shopman.shop.api_errors import is_public_error, public_error_detail
from shopman.shop.observability import ServerTimingMixin
from shopman.shop.policies import ifood_concluded
from shopman.shop.services import cancellation as cancellation_service
from shopman.shop.services import fiscal as fiscal_service
from shopman.shop.services import notification as notification_service
from shopman.shop.services import operator_orders
from shopman.shop.services import pos as pos_tabs_service
from shopman.shop.services.pos import (
    PosCustomerConflict,
    PosRecentSaleNotFound,
    PosTaxIdOverwriteError,
)
from shopman.shop.services.pos_intent import PosIntentError
from shopman.shop.services.quality import EffectiveQualityPartitionError
from shopman.shop.services.refusals import OperatorRefusal, named_error_payload

from .permissions import (
    HasAnyBackstagePermission,
    HasBackstagePermission,
    HasOrderBoardAccess,
    HasProductionCapability,
    IsBackstageOperator,
    IsTrustedStation,
    deny_production_capability,
)
from .projections import projection_data, read_data

logger = logging.getLogger(__name__)

#: Backend de sessão de quem se identifica por PIN ou crachá. A loja tem dois
#: configurados — OTP de telefone (cliente) e senha (staff) — e ``login()`` só
#: adivinha qual gravar quando foi ele mesmo quem autenticou.
MODEL_BACKEND = "django.contrib.auth.backends.ModelBackend"


def _actor(request) -> str:
    """O nome de quem agiu — que é simplesmente quem está logado.

    Tinha um ramo a mais: procurava um "operador ativo" guardado na sessão e só
    caía no usuário da sessão se não achasse. Existiam DUAS identidades, e a
    função escolhia entre elas. Agora a sessão É do operador (D1-B), então não há
    escolha a fazer: quem está logado é quem agiu.
    """
    user = getattr(request, "user", None)
    return getattr(user, "username", None) or "operator"


def _production_actor(request) -> str:
    """Audit attribution for production actions, matching the retired HTMX floor
    (``production:<username>``) so the event trail stays consistent post-cutover."""
    actor = f"production:{_actor(request)}"
    if len(actor) <= 100:
        return actor
    digest = hashlib.sha256(actor.encode("utf-8")).hexdigest()[:10]
    return f"{actor[:89]}:{digest}"


def _production_quantity(value) -> str:
    """Stable decimal wire format (``8``, never serializer-specific ``8.000``)."""
    return format(Decimal(str(value)).normalize(), "f")


def _plan_action_ref(body: dict) -> str:
    prefix = "plan_suggested" if body.get("source") == "suggested" else "plan"
    if body.get("work_order_id"):
        target = str(body["work_order_id"])
    else:
        target = f"{body['recipe_id']}:{body['target_date'].isoformat()}:{body['position_ref']}"
    quantity = f":{_production_quantity(body['quantity'])}" if prefix == "plan_suggested" else ""
    return f"{prefix}:{target}{quantity}"


def _resolved_production_access(request, *, selected_date=None):
    """Resolve once from the request actor and validated station context."""
    access = resolve_production_access(
        request.user,
        trusted_station_ref=station_trust.station_ref(request),
        selected_date=selected_date,
    )
    request.production_access = access
    return access


def _require_production_capability(request, capability: str) -> None:
    access = getattr(request, "production_access", None) or _resolved_production_access(request)
    if not getattr(access, capability, False):
        deny_production_capability(capability)


def _require_projected_work_order(
    request,
    work_order_id: int,
    *,
    committed_replay: bool = False,
) -> None:
    """Reject a direct target that the actor's projection would have hidden."""
    if committed_replay:
        return
    from shopman.craftsman.models import WorkOrder

    status = WorkOrder.objects.filter(pk=work_order_id).values_list("status", flat=True).first()
    if status is None:
        # The canonical service returns the typed 404 after request validation.
        return
    access = getattr(request, "production_access", None) or _resolved_production_access(request)
    visibility = {
        WorkOrder.Status.PLANNED: (access.can_view_planned, "can_view_planned"),
        WorkOrder.Status.STARTED: (access.can_view_started, "can_view_started"),
        WorkOrder.Status.FINISHED: (access.can_view_finished, "can_view_finished"),
        WorkOrder.Status.VOID: (access.can_manage_all, "can_manage_all"),
    }
    visible, capability = visibility.get(status, (False, "can_view_work_order"))
    if not visible:
        deny_production_capability(capability)


def _shortage_override_reason(request, *, reason: str) -> str:
    """Validate a separately-authorized override before the domain attempt.

    The durable/observable record is emitted by the service only when a real
    shortage exists and the mutation commits. Logging here used to create a
    false audit fact for stale, invalid, or non-short requests.
    """
    _require_production_capability(request, "can_override_shortage")
    reason = str(reason or "").strip()
    if not reason:
        raise ValueError("Justificativa é obrigatória para forçar uma falta.")
    return reason


def _authorize_shortage_override(request, body: dict) -> None:
    """Quem responde pela falta de insumo: a assinatura da lista, ou o próprio operador.

    A prova que veio assinada por quem autorizou (``ShortageAuthorizationView``,
    decisão 3 do dono, D-042) já conferiu o PIN da Gerente ou do Dono; aqui só se
    confere que essa pessoa ainda pode autorizar, e o motivo deixa de ser texto
    livre: é o nome dela (P1-24). Sem assinatura, vale a regra de antes: o próprio
    operador precisa da permissão e de uma justificativa.
    """
    from shopman.backstage.services import operator as operator_service

    authorized_by = body["_authorized_by"]
    if not authorized_by:
        body["reason"] = _shortage_override_reason(request, reason=body.get("reason", ""))
        return
    user = operator_service.shortage_authorizer(authorized_by)
    if user is None and body.get("_committed_replay"):
        # Já gravou com a assinatura válida na hora: a repetição só busca o recibo.
        body["reason"] = f"Autorizado por {authorized_by}, com PIN."
        return
    if user is None:
        raise ProductionMutationValidationError(
            {"override_proof": "Quem assinou não pode mais autorizar falta de insumo. Peça outra assinatura."}
        )
    body["reason"] = f"Autorizado por {operator_service.operator_card(user)['name']}, com PIN."


def _override_proof_errors(body: dict, proof: str) -> dict[str, str]:
    return validate_override_proof(
        override_proof=proof,
        action_proof=body["action_proof"],
        idempotency_key=body["idempotency_key"],
        attempt_digest=override_attempt_digest(body),
        committed_replay=body.get("_committed_replay", False),
    )


def _require_material_shortage_proof(body: dict) -> None:
    """A abertura "assim mesmo" só vale como a continuação que a recusa ofereceu."""
    proof = str(body.get("material_shortage_proof") or "")
    if not proof:
        return
    errors = _override_proof_errors(body, proof)
    if errors:
        raise ProductionMutationValidationError({"material_shortage_proof": next(iter(errors.values()))})
    snapshot = override_shortage_snapshot(proof)
    if not snapshot or snapshot.get("kind") != "material_shortage":
        raise ProductionMutationValidationError(
            {"material_shortage_proof": "A confirmação pertence a outra falta. Atualize o painel."}
        )
    body["_approved_material_shortage_snapshot"] = snapshot


def _require_shortage_override_proof(body: dict) -> None:
    """Accept force only as the signed continuation of a shortage response."""
    proof = str(body.get("override_proof") or "")
    if not body.get("force"):
        if proof:
            raise ProductionMutationValidationError({"override_proof": "Autorização de exceção sem force=true."})
        return
    errors = _override_proof_errors(body, proof)
    if errors:
        raise ProductionMutationValidationError(errors)
    body["_approved_shortage_snapshot"] = override_shortage_snapshot(proof)


def _require_short_lot_proof(body: dict) -> None:
    """Accept the short-lot confirmation only as the continuation it was offered as."""
    proof = str(body.get("short_lot_proof") or "")
    if not proof:
        return
    errors = _override_proof_errors(body, proof)
    if errors:
        raise ProductionMutationValidationError({"short_lot_proof": next(iter(errors.values()))})
    body["_approved_short_lot_snapshot"] = override_shortage_snapshot(proof)


def _shortage_override_proof(body: dict, exc: ProductionError) -> str:
    snapshot = production_service.production_shortage_snapshot(exc)
    if snapshot is None:
        return ""
    return signed_override_proof(
        action_proof=body["action_proof"],
        idempotency_key=body["idempotency_key"],
        attempt_digest=override_attempt_digest(body),
        shortage_snapshot=snapshot,
    )


PURCHASE_REQUEST_SALT = "shopman.backstage.production.purchase_request"
#: A prova da solicitação vale o tempo de alguém ler o aviso e tocar no botão.
PURCHASE_REQUEST_MAX_AGE_SECONDS = 60 * 60


def _purchase_request_proof(exc, produced_here: set[str]) -> str:
    """Assina o que a recusa mediu: o lote e quanto falta de cada insumo comprado.

    A solicitação grava exatamente isto. Insumo sem cadastro de compra não entra
    (não há onde o Compras vê-lo); sem nenhum, não há solicitação a oferecer.
    """
    from django.apps import apps
    from django.core import signing

    Material = apps.get_model("buyman", "Material")
    bought = [item for item in exc.missing if item.sku not in produced_here and item.shortage > 0]
    known = set(Material.objects.filter(sku__in={item.sku for item in bought}).values_list("sku", flat=True))
    items = [
        {
            "sku": item.sku,
            "quantity": format(item.shortage.quantize(Decimal("0.001")).normalize(), "f"),
            "unit": item.unit,
        }
        for item in bought
        if item.sku in known
    ]
    if not items:
        return ""
    return signing.dumps(
        {"work_order_ref": exc.work_order_ref, "output_sku": exc.output_sku, "items": items},
        salt=PURCHASE_REQUEST_SALT,
    )


def _material_display_names(skus: set[str]) -> dict[str, str]:
    """Nome legível de cada insumo em falta: catálogo, compras ou ficha."""
    from shopman.craftsman.models import Recipe

    from shopman.backstage.projections.production import _product_names

    names = _product_names(skus)
    missing = skus - names.keys()
    if missing:
        names.update(
            (sku, name)
            for sku, name in Recipe.objects.filter(output_sku__in=missing, is_active=True).values_list(
                "output_sku", "name"
            )
            if str(name or "").strip()
        )
    return names


def _production_error_response(
    exc: ProductionError,
    *,
    idempotency_key: str = "",
    can_override_shortage: bool = False,
    projection_generated_at=None,
    override_proof: str = "",
    short_lot_action: str = "",
    purchase_url: str = "",
) -> Response | None:
    """Structured error envelope for production error states.

    ``short_lot_action`` ("start" ou "finish"): a recusa de encomenda dessa ação
    oferece "confirmar" (o lote curto segue com o número verdadeiro), assinada com
    o mesmo impacto. Sem ela, só "Revisar quantidade".

    The floor app reproduces the material/order shortage modals from this
    payload (mirrors the POS error envelope shape ``{detail, error: {code,…}}``),
    and state conflicts (fornada fechada/estornada em outra tela) come out as
    409 ``conflict`` so the kiosk can refresh instead of guessing.
    Domain validation failures use the same closed envelope as serializer
    failures; no production endpoint falls back to an untyped ``{detail}``.
    """
    if isinstance(exc, ProductionConflict):
        data = dict(getattr(exc, "data", {}) or {})
        current = _current_work_order_projection(data.get("work_order"))
        recovery_action = data.get("recovery_action") or "refresh"
        recovery_label = data.get("recovery_label") or "Atualizar painel"
        if data.get("cause") == "stale_revision":
            return Response(
                {
                    "detail": str(exc),
                    "error": {
                        "code": "stale_projection",
                        "age_seconds": _projection_age_seconds(projection_generated_at),
                        "sent_rev": data.get("expected_rev"),
                        "current_rev": data.get("current_rev")
                        if data.get("current_rev") is not None
                        else (current or {}).get("rev"),
                        "current": current,
                        "recovery": {
                            "action": "refresh",
                            "label": "Atualizar painel",
                        },
                    },
                },
                status=409,
            )
        return Response(
            {
                "detail": str(exc),
                "error": {
                    "code": getattr(exc, "code", "conflict"),
                    "sent_rev": data.get("expected_rev"),
                    "current_rev": data.get("current_rev")
                    if data.get("current_rev") is not None
                    else (current or {}).get("rev"),
                    "current": current,
                    "recovery": {
                        "action": recovery_action,
                        "label": recovery_label,
                    },
                },
            },
            status=409,
        )
    if isinstance(exc, ProductionNotFound):
        return Response(
            {
                "detail": str(exc),
                "error": {
                    "code": "not_found",
                    "resource": exc.resource,
                    "identifier": exc.identifier,
                },
            },
            status=404,
        )
    if isinstance(exc, ProductionStockShortError):
        from shopman.craftsman.models import Recipe

        from shopman.backstage.projections.production import _preparation_measure
        from shopman.backstage.services import operator as operator_service

        material_names = _material_display_names({item.sku for item in exc.missing})
        # O que a casa produz (massa, recheio) não se pede ao Compras: o link e a frase
        # do Compras só valem quando falta algo comprado.
        produced_here = set(
            Recipe.objects.filter(
                output_sku__in={item.sku for item in exc.missing}, is_active=True
            ).values_list("output_sku", flat=True)
        )
        bought_missing = any(item.sku not in produced_here for item in exc.missing)
        # A próxima ação está no envelope (WP-F11): na abertura a falta é aviso, e
        # o padeiro escolhe entre pedir no Compras e abrir assim mesmo; no
        # fechamento é trava, e a saída é a assinatura de quem pode autorizar,
        # escolhido da lista (decisão 3 do dono, D-042).
        opening = exc.stage == "start"
        # Os insumos já saíram e não falta nada: é pergunta, sem PIN, nas três entradas.
        asking = not exc.missing
        authorizers = [] if opening or asking else operator_service.shortage_authorizers()
        retry_label = "Revisar quantidade" if opening else "Tentar novamente"
        possibilities = [
            {
                "kind": "retry",
                "label": "É a mesma, não registrar" if asking else retry_label,
                "enabled": True,
                "proof": "",
                "href": "",
            },
        ]
        if purchase_url and bought_missing:
            possibilities.append(
                {
                    "kind": "purchase",
                    "label": "Pedir no Compras",
                    "enabled": True,
                    "proof": "",
                    "href": purchase_url,
                }
            )
        elif bought_missing:
            # Quem não opera o Compras não pede ao fornecedor: deixa a solicitação,
            # que o "Comprar" mostra a quem opera (decisão do dono, 26/11/2026).
            request_proof = _purchase_request_proof(exc, produced_here)
            if request_proof:
                possibilities.append(
                    {
                        "kind": "request_purchase",
                        "label": "Solicitar ao Compras",
                        "enabled": True,
                        "proof": request_proof,
                        "href": "",
                    }
                )
        if (opening or asking) and override_proof:
            possibilities.append(
                {
                    "kind": "confirm",
                    "label": "É outra, seguir" if asking else "Abrir assim mesmo",
                    "enabled": True,
                    "proof": override_proof,
                    "href": "",
                }
            )
        elif not opening and override_proof and (authorizers or can_override_shortage):
            possibilities.append(
                {
                    "kind": "force",
                    "label": "Fechar com autorização",
                    "enabled": bool(authorizers),
                    "proof": override_proof,
                    "href": "",
                }
            )
        return Response(
            {
                "detail": str(exc),
                "error": {
                    "code": "material_shortage",
                    "stage": "start" if opening else "finish",
                    "already_out": exc.already_out.question if exc.already_out else "",
                    "work_order_ref": exc.work_order_ref,
                    "idempotency_key": idempotency_key,
                    "possibilities": possibilities,
                    "authorizers": authorizers,
                    # Nome e unidade para a tela escrever "Massa de croissant:
                    # precisa 336 kg", nunca o SKU cru com três casas (beta 05/11).
                    "missing": [
                        {
                            "sku": item.sku,
                            "name": material_names.get(item.sku, item.sku),
                            "unit": item.unit,
                            # Três casas, sem zero à direita: a bruta vezes o
                            # coeficiente dava "0.300000000000000" na tela.
                            "needed": _production_quantity(item.needed.quantize(Decimal("0.001"))),
                            "available": _production_quantity(item.available.quantize(Decimal("0.001"))),
                            "shortage": _production_quantity(item.shortage.quantize(Decimal("0.001"))),
                            # A medida da bancada ("300 g", nunca "0,3 kg"), a
                            # mesma do aviso da sugestão no Planejamento.
                            "shortage_display": _preparation_measure(item.shortage, item.unit),
                            "needed_display": _preparation_measure(item.needed, item.unit),
                            "available_display": _preparation_measure(item.available, item.unit),
                            "produced_here": item.sku in produced_here,
                        }
                        for item in exc.missing
                    ],
                },
            },
            status=409,
        )
    if isinstance(exc, ProductionOrderShortError):
        possibilities = [
            {
                "kind": "retry",
                "label": "Revisar quantidade",
                "enabled": True,
                "proof": "",
                "href": "",
            },
        ]
        if can_override_shortage and exc.allow_override:
            possibilities.append(
                {
                    "kind": "force",
                    "label": "Salvar com justificativa",
                    "enabled": True,
                    "proof": override_proof,
                    "href": "",
                }
            )
        if short_lot_action and exc.confirmable and override_proof:
            requested = _production_quantity(exc.requested)
            possibilities.append(
                {
                    "kind": "confirm",
                    "label": (
                        # Sem prometer o aviso ao Gestor enquanto a lista daqui e o aviso de lá
                        # saem de réguas diferentes (#3457); o WP-F08 devolve a promessa exata.
                        f"Fechar com {requested}"
                        if short_lot_action == "finish"
                        else f"Abrir com {requested}"
                    ),
                    "enabled": True,
                    "proof": override_proof,
                    "href": "",
                }
            )
        return Response(
            {
                "detail": str(exc),
                "error": {
                    "code": "order_shortage",
                    "work_order_ref": exc.work_order_ref,
                    "idempotency_key": idempotency_key,
                    "possibilities": possibilities,
                    "required": _production_quantity(exc.required),
                    "requested": _production_quantity(exc.requested),
                    "order_refs": list(exc.order_refs),
                    "orders": [{"ref": ref, "qty": _production_quantity(quantity)} for ref, quantity in exc.orders],
                },
            },
            status=409,
        )
    return _production_validation_error_response(
        exc,
        fallback="Dados de produção inválidos.",
    )


def _production_validation_error_response(
    exc: Exception,
    *,
    fallback: str,
) -> Response:
    from shopman.backstage.api._production_mutations import validation_error_body

    message = str(exc) or fallback
    return Response(
        validation_error_body([{"field": "non_field_errors", "code": "invalid", "message": message}]),
        status=400,
    )


def _projection_age_seconds(projection_generated_at) -> int | None:
    if projection_generated_at is None:
        return None
    return max(
        0,
        int((timezone.now() - projection_generated_at).total_seconds()),
    )


def _current_work_order_projection(ref_or_pk) -> dict | None:
    """Minimal authoritative state safe to include in a 409/success envelope."""
    if ref_or_pk in (None, ""):
        return None
    from django.db.models import Q
    from shopman.craftsman.models import WorkOrder

    lookup = Q(ref=str(ref_or_pk))
    try:
        lookup |= Q(pk=int(ref_or_pk))
    except (TypeError, ValueError):  # silêncio-deliberado: ref textual continua sendo uma chave válida
        pass
    row = WorkOrder.objects.filter(lookup).values("pk", "ref", "status", "rev").first()
    return dict(row) if row else None


def _cash_shift_result(shift) -> dict:
    # Fechamento cego: o operador vê só o que contou, nunca o esperado nem a
    # diferença. Os dois são provados pelo livro (``cashman``) e lidos pela
    # retaguarda (Admin, fechamento do dia), jamais pelo terminal.
    from shopman.cashman import services as cash

    return {
        "id": shift.pk,
        "terminal_ref": shift.terminal.ref,
        "operator": shift.opened_by.get_username(),
        "status": shift.status,
        "opened_at": shift.opened_at.isoformat() if shift.opened_at else "",
        "closed_at": shift.closed_at.isoformat() if shift.closed_at else "",
        "opening_amount_q": pos_service.recorded_float_q(shift),
        "blind_closing_amount_q": cash.counted(shift),
    }


_SHIFT_UNSET = object()


def _pos_payload_with_runtime(request, body: dict, *, cash_shift=_SHIFT_UNSET) -> dict:
    """Attach the active POS runtime context that browser surfaces should not invent.

    ``cash_shift`` evita resolver o turno duas vezes quando a view já o resolveu.
    """
    payload = dict(body or {})
    payload.pop("cash_shift_id", None)
    payload.pop("pos_terminal_ref", None)
    if cash_shift is _SHIFT_UNSET:
        cash_shift = _open_cash_shift_for_request(request)
    if cash_shift:
        # O servidor CONHECE o turno do operador — o browser nunca decide a
        # atribuição de caixa (um id forjado/null desviaria a venda do turno).
        payload["cash_shift_id"] = cash_shift.pk
        payload["pos_terminal_ref"] = cash_shift.terminal.ref
    return payload


def _open_cash_shift_for_request(request):
    """Resolve o turno exclusivamente pela estação desta requisição."""
    return pos_service.current_shift(_terminal_do_pedido(request), strict=True)


def _cash_shift_required_response() -> Response:
    return Response(
        {
            "detail": "Abra o caixa antes de revisar ou validar uma venda.",
            "error": {
                "code": "cash_shift_required",
                "message": "Abra o caixa antes de revisar ou validar uma venda.",
                "field": "cash_shift_id",
                "focus": "cash",
                "recovery": "Abra um turno de caixa neste terminal e tente novamente.",
            },
        },
        status=409,
    )


def _delivery_fee_waiver_payload(waiver: dict | None) -> dict | None:
    if not waiver:
        return None
    return {
        **waiver,
        "threshold_display": f"R$ {format_money(int(waiver.get('threshold_q') or 0))}",
        "base_fee_display": f"R$ {format_money(int(waiver.get('base_fee_q') or 0))}",
    }


def _qty_number(value) -> int | float:
    number = Decimal(str(value or 0))
    return int(number) if number == number.to_integral_value() else float(number)


def _over_plan_line_payload(line: dict) -> dict:
    return {
        "sku": line["sku"],
        "name": line["name"],
        "date": line["date"],
        "requested_qty": _qty_number(line["requested_qty"]),
        "planned_qty": _qty_number(line["planned_qty"]),
        "unclaimed_qty": _qty_number(line["unclaimed_qty"]),
    }


def _pos_sale_review_payload(review) -> dict:
    return {
        "intent_version": review.intent_version,
        "tab_ref": review.tab_ref,
        "subtotal_q": review.subtotal_q,
        "subtotal_display": f"R$ {format_money(review.subtotal_q)}",
        "discount_q": review.discount_q,
        "discount_display": f"R$ {format_money(review.discount_q)}",
        # Os dois escopos, para o bloco de totais nomear cada um: o desconto que
        # o operador deu nos ITENS e o que deu na VENDA. A soma é `discount_q`.
        "line_discount_q": review.line_discount_q,
        "line_discount_display": f"R$ {format_money(review.line_discount_q)}",
        "order_discount_q": review.order_discount_q,
        "order_discount_display": f"R$ {format_money(review.order_discount_q)}",
        "delivery_fee_q": review.delivery_fee_q,
        "delivery_fee_display": f"R$ {format_money(review.delivery_fee_q)}",
        "total_q": review.total_q,
        "total_display": f"R$ {format_money(review.total_q)}",
        "payment_method": review.payment_method,
        "payment_collection": review.payment_collection,
        "tender_total_q": review.tender_total_q,
        "tender_total_display": f"R$ {format_money(review.tender_total_q)}",
        "tender_count": review.tender_count,
        "tendered_q": review.tendered_q,
        "tendered_amount_display": f"R$ {format_money(review.tendered_q)}",
        "change_q": review.change_q,
        "change_display": f"R$ {format_money(review.change_q)}",
        "requires_manager_approval": review.requires_manager_approval,
        "manager_approval_threshold_q": review.manager_approval_threshold_q,
        "approval_reasons": list(review.approval_reasons),
        # Conta na casa acima do limite: saldo de hoje, limite e quanto passa,
        # para o aviso e o diálogo do gerente dizerem o que ele assina.
        "house_account_limit": review.house_account_limit,
        # Encomenda acima do plano da data (D-041): por linha, o pedido, a fornada
        # planejada e o que dela segue sem encomenda, para o Validar travar e o gerente ver os números.
        "preorder_over_plan": [_over_plan_line_payload(line) for line in review.preorder_over_plan],
        "receipt_channels": list(review.receipt_channels),
        "fiscal_tax_id_requested": review.fiscal_tax_id_requested,
        "warnings": list(review.warnings),
        # Entrega: a taxa vem RESOLVIDA (com a origem, para a tela se explicar) e
        # os horários vêm do expediente do dia. A tela pergunta; não inventa.
        "delivery_fee_source": review.delivery_fee_source,
        "delivery_distance_km": review.delivery_distance_km,
        # Frete grátis (ou abatido) pela loja e por qual regra: a promoção pelo
        # nome, ou o valor mínimo da compra. A tela diz isso ao operador.
        "delivery_fee_waiver": _delivery_fee_waiver_payload(review.delivery_fee_waiver),
        "delivery_date": review.delivery_date,
        "delivery_slots": list(review.delivery_slots),
        "delivery_earliest_slot": review.delivery_earliest_slot,
        # O que cada linha cobra e o desconto que a venceu ("Aliança Francesa
        # −10%"), no formato do eco do salvar da comanda, com o aviso de desconto
        # manual descartado. Todas as linhas voltam também ao remover o desconto.
        "line_prices": review_line_prices(getattr(review, "priced_lines", ())),
        # O cupom da venda e quanto ele tirou (já no preço das linhas, como a
        # promoção). ``null`` sem cupom; desconto zero vem com o aviso dele.
        "coupon": _coupon_review_payload(getattr(review, "coupon", None)),
    }


def _coupon_review_payload(coupon: dict | None) -> dict | None:
    if not coupon:
        return None
    return {
        "code": coupon["code"],
        "discount_q": coupon["discount_q"],
        "discount_display": f"R$ {format_money(coupon['discount_q'])}",
    }


# ── Read endpoints ────────────────────────────────────────────────────


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="POS terminal projection",
        responses={200: OpenApiResponse(description="Products, tabs, payment methods, shift summary.")},
    ),
)
class POSView(ServerTimingMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request):
        from shopman.backstage.services.operator import operator_card, pin_must_change

        # ``?only=tabs``: só o quadro de comandas. É o que o aviso de comanda
        # (SSE ``backstage-tabs-update``) precisa reler: cada salvar de qualquer
        # balcão avisa todas as estações, e cada uma relia a projeção inteira
        # (catálogo com disponibilidade, turno, operadores). Com três ou quatro
        # dispositivos abertos, cada pausa do operador vendendo virava vários
        # segundos de CPU no servidor, na frente da próxima ida dele.
        if request.query_params.get("only") == "tabs":
            return Response({"tabs": projection_data(build_pos_tabs(query=request.query_params.get("q", "")))})
        # ``?only=availability``: só os selos da grade. É o que o aviso de estoque
        # (SSE ``stock-update`` do canal do PDV) relê: outro balcão vendeu a
        # última unidade e o tile vira "Esgotado" sem ninguém tocar. Preço,
        # coleção e comandas não mudam com o estoque.
        if request.query_params.get("only") == "availability":
            return Response({"availability": build_pos_availability()})

        # A ESTAÇÃO diz qual gaveta é esta — o cookie de confiança carrega o ref. É o
        # que permite a loja de duas gavetas ler o quadro certo em cada balcão, em vez
        # de os dois disputarem o primeiro em ordem alfabética.
        pos = build_pos(operator=request.user, terminal_ref=station_trust.station_ref(request))
        shift = build_pos_shift_summary()
        query = request.query_params.get("q", "")
        tabs = build_pos_tabs(query=query)
        # Quem opera é quem está logado — não há mais um cartão de "operador
        # ativo" na sessão para consultar ao lado da conta do dispositivo.
        return Response(
            {
                "pos": projection_data(pos),
                "shift": projection_data(shift),
                "tabs": projection_data(tabs),
                "operator": operator_card(request.user),
                "pin_must_change": pin_must_change(request.user),
                # Este dispositivo pode calcular e cobrar? (a régua das mutações)
                "station": station_trust.pos_station_readiness(request),
            }
        )


class POSPaymentStatusView(APIView):
    """GET /pos/payment/<ref>/status/ — polling do estado de pagamento (PIX no PDV).

    O status endpoint do storefront é gateado pela sessão de checkout do CLIENTE
    (anônima) — o operador (staff) não se encaixa. Este é o equivalente operador,
    gateado por operate_pos, para o POS ver a confirmação do PIX chegar sem sair
    do balcão. Reusa build_payment_status (por-order, is_paid/is_cancelled/…).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request, ref: str):
        from django.http import Http404
        from shopman.orderman.models import Order

        from shopman.shop.projections.payment_status import build_payment_status

        try:
            order = Order.objects.get(ref=ref)
        except Order.DoesNotExist as exc:
            raise Http404("Order not found") from exc

        # Leitura não produz efeito: o prazo vencido (auto-cancel do Pix,
        # confirmação) é a directive do worker, que roda a cada segundo e
        # pergunta ao gateway antes de cancelar. O balcão vê pelo próximo poll.
        payload = projection_data(build_payment_status(order))
        payload["payment_delivery"] = build_pos_payment_delivery(order)
        return Response(payload)


# ── Generic operator identification (PIN / badge) — shared by all surfaces ──
# (The former POS-specific operator/unlock|lock views were folded into the generic
#  endpoints below; the POS surface now uses them with perm=operate_pos.)
# The device session is the station trust (IsBackstageOperator); these establish
# WHO is operating (active operator) for the Opção C authorization layer. They are
# gated on the device session only — never on an active operator (chicken-egg).

# Permissions a surface may ask the operator to satisfy at unlock (whitelist, so a
# client can only restrict — never widen — who may unlock there).
_OPERATOR_UNLOCK_PERMS = {
    "cashman.operate_pos",
    "backstage.operate_kds",
    "backstage.operate_production",
    "backstage.operate_purchase",
    "shop.manage_orders",
    # Catálogo diário mora no Gestor. Este grant abre só a persona de catálogo;
    # os endpoints de pedidos/clientes continuam com seus próprios gates.
    "shop.manage_catalog",
    # Campanha (surfaces/marketing-nuxt): sem esta entrada a tela de destravar
    # rejeita a permissão e o app fica trancado para sempre com o gate ligado.
    "shop.view_marketing",
    # B.I. (surfaces/bi-nuxt, ADR-021): mesma armadilha da campanha acima.
    "backstage.view_bi",
    # Preview protegido do catálogo, sem concessão automática aos operadores.
    "backstage.view_operator_kitchen_sink",
    # Clientes do Gestor: não destrava app nenhum. A barra do Gestor pergunta
    # por ela para mostrar a aba só a quem pode usá-la (decisão do dono,
    # 24/09/2026) — a resposta é sim/não sobre quem está operando, nunca a lista.
    "shop.manage_customers",
    # Postos do Gestor: mesma lógica de Clientes. A barra pergunta para mostrar a aba
    # só a quem gere operadores (quem vincula dispositivos e cadastra postos).
    "cashman.manage_operators",
    # Rotinas do Gestor: a entrada em Ajustes só aparece para quem pode executar
    # tarefas operacionais; supervisão continua conferida na mutation própria.
    "backstage.perform_operation_task",
}


def _validated_unlock_perm(raw) -> tuple[str | None, bool]:
    """A permissão da superfície, conferida contra a lista.

    Aceita alternativas (``a|b``, ``permissions.surface_perm_codes``): o Gestor
    deixa entrar quem gerencia pedidos E quem só expede (SUITE-UX §15). Cada
    código tem de estar na lista; a primeira é a chave da trava da superfície.
    """
    from shopman.backstage.permissions import SURFACE_PERM_SEPARATOR, surface_perm_codes

    codes = surface_perm_codes(raw)
    if not codes:
        return None, True
    if any(code not in _OPERATOR_UNLOCK_PERMS for code in codes):
        return None, False
    return SURFACE_PERM_SEPARATOR.join(codes), True


def _surface_lock_key(perm: str | None) -> str | None:
    """A capability que a trava da superfície tranca: a primeira das alternativas."""
    from shopman.backstage.permissions import surface_perm_codes

    codes = surface_perm_codes(perm)
    return codes[0] if codes else None


class OperatorSessionView(APIView):
    """Estado da antessala: qual estação é esta, e quem (se alguém) está operando.

    Gate de ESTAÇÃO, não de sessão: quando o balcão está travado não há ninguém
    logado, e exigir sessão aqui deixaria a tela sem saber sequer que precisa
    pedir PIN.
    """

    permission_classes = [IsTrustedStation]

    def get(self, request):
        from shopman.backstage.services.operator import operator_card, pin_must_change
        from shopman.backstage.services.workstations import card as workstation_card
        from shopman.backstage.station_trust import station_ref, station_workstation

        required_perm, valid_perm = _validated_unlock_perm(request.query_params.get("perm"))
        if not valid_perm:
            return Response({"detail": "Permissão desconhecida."}, status=400)
        from shopman.backstage.permissions import (
            GESTOR_SURFACE_PERMISSIONS,
            gestor_surface_role,
            has_surface_perm,
            surface_perm_codes,
        )
        from shopman.backstage.services import operator_session

        operador = request.user if getattr(request.user, "is_authenticated", False) else None
        lock_key = _surface_lock_key(required_perm)
        locked = bool(
            operador is None
            or operator_session.is_device_locked(request)
            or (
                lock_key
                and operator_session.is_capability_locked(request, lock_key)
            )
        )
        is_gestor = surface_perm_codes(required_perm) == GESTOR_SURFACE_PERMISSIONS
        surface_role = gestor_surface_role(operador) if is_gestor and operador and not locked else None
        if required_perm == "backstage.view_bi" and operador and not locked:
            # O B.I. é do Dono (dono, 21/11/2026). Quem lê sem auditar o caixa (o
            # superusuário de suporte, uma concessão avulsa) segue sem a seção do
            # Caixa: o rail a esconde em vez de abrir uma tela que só sabe dizer
            # "tentar de novo" (beta 05/11, ge:BI-07).
            from shopman.backstage.permissions import can_audit_cash

            surface_role = "cash_auditor" if can_audit_cash(operador) else "reader"
        return Response({
            # `station` substituiu `device_user`: o que a tela precisa saber é de
            # QUE BALCÃO ela é, não com que conta a máquina entrou — porque não
            # há mais conta de máquina.
            "station": station_ref(request),
            # O posto que a estação nomeia, para o rail dizer "Posto Expedição".
            "workstation": workstation_card(station_workstation(request)),
            "operator": operator_card(operador) if operador else None,
            "locked": locked,
            "pin_must_change": pin_must_change(operador),
            # A antessala responde sobre a capability pedida pela superfície sem
            # concedê-la nem listar permissões. Assim o shell barra o mount antes
            # de qualquer fetch protegido e diferencia login de acesso negado.
            "authorized": bool(
                operador
                and not locked
                and has_surface_perm(operador, required_perm)
            ),
            # O shell usa isto só para landing/navegação; role não é grant.
            "surface_role": surface_role,
            "landing_path": "/catalog" if surface_role == "catalog" else "/",
        })


def _login_username_key(group, request):
    """Chave de rate-limit pela conta-alvo do login.

    O BFF envia JSON (onde `request.POST` fica vazio); o teste e forms enviam
    form-encoded. Lê os dois para que o limite por-username funcione em produção —
    sem isso, JSON colapsaria todas as contas num único bucket global.
    """
    username = request.POST.get("username")
    if not username and "json" in (request.content_type or ""):
        try:
            username = (json.loads(request.body or b"{}") or {}).get("username")
        except (ValueError, TypeError):
            username = None
    return (str(username or "").strip().lower()) or "anon"


#: Falhas de senha por conta-alvo: 5 por minuto. Só a FALHA conta (beta 05/11,
#: BI-08/MKT-19): o decorator contava todo POST, e a Gerente que abria seis
#: dispositivos de manhã travava a própria conta com a senha certa.
_LOGIN_FAILURE_GROUP = "operator-login-failure"
_LOGIN_FAILURE_RATE = "5/m"


def _login_failures(request, *, increment: bool) -> dict | None:
    """O balde de falhas de senha da conta-alvo (``get_usage`` do django-ratelimit).

    ``get_usage`` não lê ``RATELIMIT_ENABLE`` (só o decorator lê): sem a guarda,
    desligar os freios deixava este ligado, e o balde em cache atravessava testes.
    """
    from django.conf import settings
    from django_ratelimit.core import get_usage

    if not getattr(settings, "RATELIMIT_ENABLE", True):
        return None
    return get_usage(
        request,
        group=_LOGIN_FAILURE_GROUP,
        key=_login_username_key,
        rate=_LOGIN_FAILURE_RATE,
        method="POST",
        increment=increment,
    )


def _login_rate_limited_response(usage: dict | None) -> Response:
    # `time_left` vem -1 quando o cache falhou: aí não se sabe, e o teto é a janela.
    restante = int((usage or {}).get("time_left") or 0)
    segundos = restante if 0 < restante <= 60 else 60
    if segundos >= 60:
        espera = "um minuto"
    elif segundos == 1:
        espera = "1 segundo"
    else:
        espera = f"{segundos} segundos"
    return Response(
        {
            "detail": f"Muitas senhas erradas para este usuário. Tente de novo em {espera}.",
            "error": {"code": "operator_login_rate_limited", "retry_after": segundos},
        },
        status=429,
        headers={"Retry-After": str(segundos)},
    )


def _password_opens_station(user) -> bool:
    """Num posto vinculado, a senha entra só para quem vincula postos e para o Dono."""
    from shopman.backstage.permissions import can_audit_cash

    return user.has_perm(station_trust.PROVISION_PERM) or can_audit_cash(user)


@method_decorator(ratelimit(key="ip", rate="30/m", method="POST", block=False), name="dispatch")
class OperatorLoginView(APIView):
    """Login de operador NO PRÓPRIO app (sem bounce pro Django admin).

    Reusa a auth do Django (mesma credencial do admin): valida usuário+senha e abre a
    sessão DAQUELA PESSOA (o cookie é escopado ao domínio de operador pelo middleware).
    O front mostra um formulário e já entra — uma tela, um submit, sem sair do app. Só
    concede sessão a staff.

    É o caminho de quem tem senha: quem provisiona a estação, e o operador de um
    dispositivo pessoal. No balcão, o caminho normal é o PIN/crachá — mas a sessão
    que sai daqui é a mesma coisa, a identidade de uma pessoa. Não existe login
    "do dispositivo": o dispositivo é reconhecido por confiança de dispositivo.

    Freio contra brute-force de senha staff: 5 FALHAS por minuto por username
    (ataque a uma conta) e teto por-IP de 30/min, generoso porque os dispositivos da
    loja compartilham o IP (NAT). O balde por conta conta só a senha errada: login
    certo não gasta tentativa de ninguém. Estourado, nem a senha certa entra até a
    janela virar (o 429 diz quanto falta).
    """

    permission_classes = [AllowAny]

    def post(self, request):
        from django.contrib.auth import authenticate

        from shopman.backstage.services.operator import operator_card

        if getattr(request, "limited", False):
            # O teto por IP (a loja inteira atrás do mesmo NAT), não a conta.
            return Response(
                {
                    "detail": "Muitas tentativas de login. Aguarde um minuto e tente de novo.",
                    "error": {"code": "operator_login_rate_limited"},
                },
                status=429,
            )

        body = request.data or {}
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if not username or not password:
            return Response({"detail": "Informe usuário e senha."}, status=400)

        falhas = _login_failures(request, increment=False)
        if falhas and falhas.get("should_limit"):
            return _login_rate_limited_response(falhas)

        user = authenticate(request, username=username, password=password)
        if user is None or not user.is_staff:
            falhas = _login_failures(request, increment=True)
            if falhas and falhas.get("should_limit"):
                return _login_rate_limited_response(falhas)
            return Response(
                {"detail": "Usuário ou senha inválidos.", "error": {"code": "operator_login_invalid"}},
                status=403,
            )
        # Num posto vinculado a senha não é a porta de quem opera (#2334): ali se
        # entra pelo PIN ou pelo crachá, que têm bloqueio progressivo e aviso ao
        # gerente. Até aqui qualquer staff com senha abria sessão num posto pela API,
        # pulando a régua que a trava já cobra (``OperatorUnlockPasswordView``).
        # Ficam com a senha: quem vincula postos (o reparo do posto é com a senha
        # dela) e o Dono, que não tem PIN (a mesma exceção da trava, 06/11/2026).
        # A senha está certa daqui para baixo: a recusa é da porta e não conta como
        # senha errada; fica na trilha, como toda recusa.
        if station_trust.is_trusted_station(request) and not _password_opens_station(user):
            codigo = "operator_password_station_pin_only"
            sign_in_audit.record(
                user=user,
                method=SignInMethod.PASSWORD,
                outcome=SignInOutcome.FAILED,
                request=request,
                reason=codigo,
            )
            frase = "Neste posto, entre pelo PIN ou pelo crachá. Sem PIN, peça um ao gerente."
            return Response({"detail": frase, "error": {"code": codigo}}, status=403)
        # Quem sabe por qual porta a pessoa entrou é quem abre a porta: o
        # backend de autenticação não distingue senha de PIN nem de crachá. A
        # linha da trilha quem grava é o receiver do `user_logged_in`.
        sign_in_audit.mark_method(request, SignInMethod.PASSWORD)
        login(request, user)
        operator_session.start(request)
        # A senha prova a pessoa mais do que o PIN: as travas desta sessão caem.
        # Sem isto, quem travou e entrava com a PRÓPRIA senha ("Entrar com senha",
        # na trava) continuava travado: o `login()` da mesma pessoa só cicla a
        # chave e guarda as travas, e a tela não saía do lugar (beta 05/11, BI-09).
        operator_session.unlock_capability(request, None)
        # `operator`, e não `device_user`: entrar com senha é identificar-se como
        # aquela pessoa. Não existe mais conta de máquina para nomear aqui.
        return Response({"ok": True, "operator": operator_card(user)})


class OperatorEligibleView(APIView):
    """Operators who may unlock this surface (the lock-screen picker)."""

    permission_classes = [IsTrustedStation]

    def get(self, request):
        from shopman.backstage.services.operator import eligible_operators, operator_card

        perm, ok = _validated_unlock_perm(request.query_params.get("perm"))
        if not ok:
            return Response({"detail": "Permissão de operador inválida."}, status=400)
        return Response({"operators": [operator_card(u) for u in eligible_operators(perm=perm)]})


def _unlock_target_key(group, request):
    """Chave de rate-limit pela conta-alvo do PIN (destrave, crachá perdido, troca).

    Mesma forma do ``_login_username_key``: lê form e JSON (o BFF manda JSON).
    Crachá não nomeia conta, então o balde é o da ESTAÇÃO que leu o crachá: um
    balde global deixava qualquer dispositivo esgotar o crachá da loja inteira
    (laudo S6). Sem ``operator_id``, a conta-alvo é quem está operando (a troca
    de PIN depois do destrave), para que esse fluxo não divida um balde anônimo.
    """
    data = request.POST
    if not data and "json" in (request.content_type or ""):
        try:
            data = json.loads(request.body or b"{}") or {}
        except (ValueError, TypeError):
            data = {}
    if not hasattr(data, "get"):
        data = {}
    if str(data.get("badge") or "").strip():
        station = station_trust.station_device_id(request) or station_trust.station_ref(request)
        return f"badge:{station or 'sem-estacao'}"
    operator_id = str(data.get("operator_id") or "").strip()
    if not operator_id:
        user = getattr(request, "user", None)
        if user is not None and user.is_authenticated:
            operator_id = str(user.pk)
    return f"op:{operator_id or 'anon'}"


#: O mesmo par de freios do destrave, para toda view em que errar o PIN conta.
#: Por IP, 30/min (os dispositivos da loja dividem o IP); por conta-alvo, 5/min.
_PIN_RATE_LIMITS = (
    method_decorator(ratelimit(key="ip", rate="30/m", method="POST", block=False), name="dispatch"),
    method_decorator(ratelimit(key=_unlock_target_key, rate="5/m", method="POST", block=False), name="dispatch"),
)


def _pin_rate_limited(cls):
    for decorator in reversed(_PIN_RATE_LIMITS):
        cls = decorator(cls)
    return cls


def _pin_rate_limited_response() -> Response:
    return Response(
        {
            "detail": "Muitas tentativas com PIN. Aguarde um minuto e tente de novo.",
            "error": {"code": "operator_pin_rate_limited"},
        },
        status=429,
    )


def _pin_locked_response(locked_until) -> Response:
    """423 com a frase do bloqueio e a hora em que ele vence.

    PIN bloqueado não é PIN errado, e as duas recusas não podem ter a mesma cara:
    com "Identificação inválida." a pessoa acha que errou o dedo e segue tentando,
    e o bloqueio é progressivo (beta 05/11, CEN-01).
    """
    from shopman.backstage.services.operator import pin_locked_message

    return Response(
        {
            "detail": pin_locked_message(locked_until),
            "error": {"code": "pin_locked", "locked_until": locked_until.isoformat()},
        },
        status=423,
    )


def _pin_locked_by_this_failure(user):
    """Se a falha que acabou de acontecer TRAVOU o PIN, avisa e devolve até quando.

    Quem chama já sabe que o PIN NÃO estava bloqueado antes da tentativa (a
    recusa de bloqueado sai antes de verificar), então achar o bloqueio agora é a
    transição. É o momento de avisar: o dono da conta e quem pode desbloquear
    recebem um aviso só, em vez de descobrir pela fila de "Tentativa recusada".
    """
    from shopman.backstage.services.operator import pin_locked_until

    ate = pin_locked_until(user)
    if ate is not None:
        sign_in_audit.notify_pin_locked(user, ate)
    return ate


@method_decorator(ratelimit(key="ip", rate="30/m", method="POST", block=False), name="dispatch")
@method_decorator(ratelimit(key=_unlock_target_key, rate="5/m", method="POST", block=False), name="dispatch")
class OperatorUnlockView(APIView):
    """Establish the active operator by PIN (operator_id + pin) or badge (token).

    Optional ``perm`` (the surface's capability) restricts who may unlock here.

    Gate de ESTAÇÃO, e não de sessão: é AQUI que o balcão travado cria uma, e
    exigir sessão para criar sessão é a porta que não abre de manhã. A
    autorização real deste endpoint não é o gate — é provar o PIN ou o crachá.

    Freio contra adivinhar PIN (4 dígitos = 10 mil combinações): o mesmo par do
    ``OperatorLoginView``. Por conta-alvo, 5/min (ataque a um operador); teto por
    IP, 30/min, generoso porque os dispositivos da loja dividem o IP (NAT). Até
    19/10 este endpoint não tinha limite nenhum, e a estação confiável era o único
    portão antes dele. Ambos ``block=False``: o handler devolve 429 amigável.
    """

    permission_classes = [IsTrustedStation]

    def post(self, request):
        from django.contrib.auth import get_user_model

        from shopman.backstage.services import operator as operator_service

        body = request.data or {}
        perm, ok = _validated_unlock_perm(body.get("perm"))

        if getattr(request, "limited", False):
            # O freio por conta e o bloqueio do PIN disparam juntos na quinta
            # falha. Quando o PIN está bloqueado, é isso que a pessoa precisa
            # ler (até que horas, e quem resolve), e não "aguarde um minuto",
            # que vence antes do bloqueio e manda tentar de novo.
            bloqueado_ate = self._locked_target(body, perm) if ok else None
            if bloqueado_ate is not None:
                return _pin_locked_response(bloqueado_ate)
            return Response(
                {
                    "detail": "Muitas tentativas de identificação. Aguarde um minuto e tente de novo.",
                    "error": {"code": "operator_unlock_rate_limited"},
                },
                status=429,
            )

        if not ok:
            return Response({"detail": "Permissão de operador inválida."}, status=400)

        badge = str(body.get("badge") or "").strip()
        if badge:
            metodo = SignInMethod.BADGE
            tentado = ""
            # Crachá que não bate não tem conta a nomear, e é isso mesmo que a
            # linha deve dizer: ninguém a ser avisado, só o log registrando que
            # alguém passou um crachá que não existe.
            alvo = None
            operator = operator_service.resolve_operator_by_badge(badge, required_perm=perm)
        else:
            metodo = SignInMethod.PIN
            operator_id = str(body.get("operator_id") or "").strip()
            pin = str(body.get("pin") or "")
            operator = get_user_model().objects.filter(pk=operator_id, is_active=True).first() if operator_id else None
            tentado = operator.get_username() if operator is not None else ""
            # Guardado ANTES da verificação: se o PIN falhar, `operator` vira
            # None e some a única referência à conta-alvo — que é justamente
            # quem precisa ser avisado de que alguém errou o PIN dela.
            alvo = operator
            # PIN bloqueado responde COMO bloqueado, antes de verificar: o
            # `verify` recusaria até o PIN certo, com a mesma cara de um errado.
            # Só para quem pode se identificar aqui (a lista da trava já mostra
            # essas pessoas), e sem gravar falha nova nem avisar de novo: o aviso
            # do bloqueio já saiu na transição.
            bloqueado_ate = (
                operator_service.pin_locked_until(operator)
                if operator is not None and operator_service.is_eligible_operator(operator, required_perm=perm)
                else None
            )
            if bloqueado_ate is not None:
                sign_in_audit.record(
                    user=operator,
                    method=metodo,
                    outcome=SignInOutcome.FAILED,
                    request=request,
                    reason="operator_pin_locked",
                    notify_owner=False,
                )
                return _pin_locked_response(bloqueado_ate)
            if operator is not None and not operator_service.verify_operator_pin(operator, pin, required_perm=perm):
                operator = None

        if operator is None:
            travou_ate = (
                _pin_locked_by_this_failure(alvo)
                if alvo is not None and operator_service.is_eligible_operator(alvo, required_perm=perm)
                else None
            )
            # A recusa de PIN/crachá NÃO passa por `authenticate()`, então não
            # existe `user_login_failed` para ouvir: é aqui, na única view que a
            # produz, que ela vira linha. Mesma função de gravação do sucesso —
            # duas origens para um fato que o Django só anuncia pela metade, e
            # não dois caminhos de trilha.
            #
            # Crachá recusado não tem conta a nomear (o token não bateu com
            # ninguém), e é isso mesmo que a linha deve dizer.
            sign_in_audit.record(
                user=alvo,
                username=tentado or sign_in_audit.UNKNOWN_SUBJECT,
                method=metodo,
                outcome=SignInOutcome.FAILED,
                request=request,
                reason="operator_unlock_invalid",
                # A falha que travou o PIN avisa pelo aviso do bloqueio, não por
                # mais um "Tentativa recusada".
                notify_owner=travou_ate is None,
            )
            if travou_ate is not None:
                return _pin_locked_response(travou_ate)
            # A recusa diz o que houve (beta test de 05/11/2026, PDV-20 e
            # PDV-24): o "Identificação inválida." não dizia se era o PIN, o
            # crachá ou o acesso, nem quantas tentativas restam antes da trava.
            # O acesso só se conta de quem a tela já lista.
            if metodo != SignInMethod.BADGE and alvo is not None and not operator_service.is_eligible_operator(
                alvo, required_perm=perm
            ):
                detail = "Esta pessoa não tem acesso a este app. Fale com o gerente."
            else:
                detail = operator_service.unlock_refusal_detail(alvo, badge=metodo == SignInMethod.BADGE)
            return Response(
                {"detail": detail, "error": {"code": "operator_unlock_invalid"}},
                status=403,
            )
        # `login()` de verdade, e não um cartão guardado na sessão: a partir daqui
        # `request.user` É a pessoa, e toda permissão passa a ser dela por
        # construção. Era a existência de DUAS identidades que abria o buraco —
        # sempre havia um caminho que perguntava para a errada.
        #
        # A chave de sessão cicla no login (Django troca ao mudar de usuário), e
        # isso é desejável: nada do turno anterior atravessa a troca de operador.
        # A identidade da ESTAÇÃO sobrevive porque não mora na sessão — mora no
        # cookie de confiança de dispositivo, que o ciclo não toca.
        # ``backend=`` explícito porque quem provou a identidade foi o PIN/crachá, e
        # não um backend de autenticação: com dois configurados (OTP de cliente,
        # senha de staff) o Django não adivinha qual gravar na sessão e levanta
        # ``ValueError``. Sem isto, o destrave respondia 500 no balcão.
        sign_in_audit.mark_method(request, metodo)
        login(request, operator, backend=MODEL_BACKEND)
        operator_session.start(request)
        operator_session.unlock_capability(request, _surface_lock_key(perm))
        return Response({"ok": True, "operator": operator_service.operator_card(operator)})

    @staticmethod
    def _locked_target(body, perm):
        """Até quando está bloqueado o PIN da conta nomeada no corpo, ou ``None``.

        Só para quem pode se identificar nesta superfície, como no caminho normal.
        """
        from django.contrib.auth import get_user_model

        from shopman.backstage.services import operator as operator_service

        operator_id = str(body.get("operator_id") or "").strip()
        if not operator_id or str(body.get("badge") or "").strip():
            return None
        alvo = get_user_model().objects.filter(pk=operator_id, is_active=True).first()
        if alvo is None or not operator_service.is_eligible_operator(alvo, required_perm=perm):
            return None
        return operator_service.pin_locked_until(alvo)


@method_decorator(ratelimit(key="ip", rate="30/m", method="POST", block=False), name="dispatch")
class OperatorUnlockPasswordView(APIView):
    """"Entrar com senha" na trava: a porta de quem NÃO tem PIN.

    Decisão do dono (06/11/2026, beta PDV-21): a Dona, que não tem PIN, destrava
    o balcão com a senha dela. A trava lista só quem tem PIN, e sem esta porta o
    Dono não chegava ao relatório de caixa pelo PDV.

    A régua, conferida no servidor (a tela só mostra o botão):

    * **Quem tem PIN entra pelo PIN.** O PIN tem bloqueio progressivo e aviso ao
      gerente; a senha na trava não pode ser o atalho que pula isso.
    * **Num posto da loja (estação vinculada), só o Dono** (superusuário ou quem
      audita o caixa, ``can_audit_cash``). Caixa e Gerente usam PIN no balcão.
      Fora de posto (o dispositivo pessoal de quem travou, beta BI-09), basta não
      ter PIN: a pessoa já entrou com senha naquele dispositivo.
    * **Precisa poder usar a superfície** (o mesmo ``perm`` da lista da trava).

    Mesma trilha e mesmos freios da senha do ``OperatorLoginView``: a recusa de
    senha vira linha pelo ``user_login_failed`` (o ``authenticate()`` o emite), o
    acerto pelo ``user_logged_in`` com o método ``password``, e o balde de falhas
    por conta é o MESMO dos dois caminhos (5 senhas erradas por minuto). Duas
    portas com baldes separados dobrariam a cota de quem tenta adivinhar.
    """

    permission_classes = [IsTrustedStation]

    def post(self, request):
        from django.contrib.auth import authenticate
        from shopman.doorman.models import PinCredential

        from shopman.backstage.permissions import can_audit_cash
        from shopman.backstage.services import operator as operator_service

        if getattr(request, "limited", False):
            return Response(
                {
                    "detail": "Muitas tentativas de login. Aguarde um minuto e tente de novo.",
                    "error": {"code": "operator_login_rate_limited"},
                },
                status=429,
            )

        body = request.data or {}
        perm, ok = _validated_unlock_perm(body.get("perm"))
        if not ok:
            return Response({"detail": "Permissão de operador inválida."}, status=400)
        username = str(body.get("username") or "").strip()
        password = str(body.get("password") or "")
        if not username or not password:
            return Response({"detail": "Informe usuário e senha."}, status=400)

        falhas = _login_failures(request, increment=False)
        if falhas and falhas.get("should_limit"):
            return _login_rate_limited_response(falhas)

        user = authenticate(request, username=username, password=password)
        if user is None or not user.is_staff:
            falhas = _login_failures(request, increment=True)
            if falhas and falhas.get("should_limit"):
                return _login_rate_limited_response(falhas)
            return Response(
                {"detail": "Usuário ou senha inválidos.", "error": {"code": "operator_login_invalid"}},
                status=403,
            )

        # A senha está certa daqui para baixo: a recusa é da régua da porta, e
        # não conta como senha errada. Fica na trilha, como toda recusa.
        if not operator_service.is_eligible_operator(user, required_perm=perm):
            recusa = ("operator_unlock_invalid", "Esta pessoa não tem acesso a este app. Fale com o gerente.")
        elif PinCredential.objects.filter(user=user).exists():
            recusa = ("operator_password_has_pin", "Você tem PIN: escolha seu nome na lista e digite o PIN.")
        elif station_trust.is_trusted_station(request) and not can_audit_cash(user):
            recusa = (
                "operator_password_owner_only",
                "Neste posto, só o Dono entra com senha. Peça um PIN ao gerente.",
            )
        else:
            recusa = None
        if recusa is not None:
            codigo, frase = recusa
            sign_in_audit.record(
                user=user,
                method=SignInMethod.PASSWORD,
                outcome=SignInOutcome.FAILED,
                request=request,
                reason=codigo,
            )
            return Response({"detail": frase, "error": {"code": codigo}}, status=403)

        sign_in_audit.mark_method(request, SignInMethod.PASSWORD)
        login(request, user)
        operator_session.start(request)
        # Como no login com senha (beta BI-09): a senha prova a pessoa mais do
        # que o PIN, e as travas desta sessão caem.
        operator_session.unlock_capability(request, None)
        return Response({"ok": True, "operator": operator_service.operator_card(user)})


class OperatorLockView(APIView):
    """Trava só a superfície pedida; a sessão compartilhada continua viva.

    ``{"scope": "device"}`` (o Bloquear da Central, V6-KIT) trava o dispositivo
    inteiro: toda superfície desta sessão passa a pedir PIN/crachá, até alguém
    provar a identidade em qualquer uma delas.
    """

    permission_classes = [IsBackstageOperator]

    def post(self, request):
        from shopman.backstage.services import operator_session

        if (request.data or {}).get("scope") == "device":
            operator_session.lock_device(request)
            return Response({"ok": True})
        perm, valid = _validated_unlock_perm((request.data or {}).get("perm"))
        if not valid or perm is None:
            return Response({"detail": "Permissão de operador inválida."}, status=400)
        operator_session.lock_capability(request, _surface_lock_key(perm))
        return Response({"ok": True})


class OperatorLogoutView(APIView):
    """Sair deste dispositivo: encerra a sessão da pessoa, e só ela.

    O Bloquear fecha a superfície e deixa a sessão viva para a troca por PIN; num
    celular pessoal ou num PC de escritório sem posto, isso deixava a lista de
    operadores à mostra para quem achasse o dispositivo (beta 05/11, CEN-07).
    Sair derruba a sessão: o dispositivo sem posto volta a pedir senha.

    O vínculo de POSTO não é tocado. Ele é da loja, não de quem saiu, e tem gesto
    próprio ("Desvincular deste posto"); revogá-lo aqui faria o balcão amanhecer
    pedindo senha porque alguém tocou em Sair. Num posto, sair é ficar na trava.
    """

    permission_classes = [AllowAny]

    def post(self, request):
        from django.contrib.auth import logout

        logout(request)
        return Response({"ok": True})


@_pin_rate_limited
class OperatorBadgeLostView(APIView):
    """O operador declara que perdeu o crachá, provando o PIN.

    Ativo, não reativo: quem perde o crachá às 6h não espera o ladrão usar.
    Mesmo efeito do "não fui eu" — sessões caem, crachá morre, PIN fica de pé.

    Gate de ESTAÇÃO e não de sessão, igual à troca de PIN: quem chega sem crachá
    está na tela de destrave, ainda sem sessão. **Provar o PIN é a autorização** —
    o crachá é de quem sabe o PIN daquela conta. PIN errado conta para o lockout.
    """

    permission_classes = [IsTrustedStation]

    def post(self, request):
        from shopman.backstage.services import operator as operator_service

        if getattr(request, "limited", False):
            return _pin_rate_limited_response()

        body = request.data or {}
        # Confirmação ANTES do PIN: um cliente que esqueceu a flag não pode
        # gastar uma tentativa do lockout de quem nem pediu nada.
        if str(body.get("confirm") or "").lower() not in ("1", "true", "yes"):
            return Response(
                {
                    "ok": False,
                    "needs_confirmation": True,
                    "detail": (
                        "Seu crachá será invalidado e as sessões abertas da sua conta "
                        "serão encerradas. Seu PIN continua valendo. Um gerente emite "
                        "outro crachá."
                    ),
                },
                status=409,
            )

        pin = str(body.get("pin") or "")
        if not pin:
            return Response({"detail": "Informe o seu PIN.", "field": "pin"}, status=400)

        alvo = operator_service.resolve_target_for_pin_change(request, body.get("operator_id"))
        if alvo is None:
            return Response(
                {"detail": "Operador não identificado.", "error": {"code": "no_credential"}},
                status=400,
            )

        bloqueado_ate = operator_service.pin_locked_until(alvo)
        if bloqueado_ate is not None:
            return _pin_locked_response(bloqueado_ate)

        # `required_perm=None`: o crachá é da PESSOA, não da tela. Exigir a
        # permissão desta superfície deixaria quem opera só a Produção sem poder
        # matar o próprio crachá a partir do balcão em que está.
        if not operator_service.verify_operator_pin(alvo, pin, required_perm=None):
            travou_ate = _pin_locked_by_this_failure(alvo)
            # Errar o PIN aqui é tentar matar o crachá de alguém: vira linha, e o
            # dono é avisado como em qualquer recusa.
            sign_in_audit.record(
                user=alvo,
                method=SignInMethod.PIN,
                outcome=SignInOutcome.FAILED,
                request=request,
                reason="badge_lost_invalid",
                notify_owner=travou_ate is None,
            )
            if travou_ate is not None:
                return _pin_locked_response(travou_ate)
            return Response(
                {"detail": operator_service.wrong_pin_detail(alvo), "error": {"code": "operator_pin_invalid"}},
                status=403,
            )

        try:
            resultado = sign_in_audit.revoke_access(
                # Provar o PIN É ser o dono — a mesma autorização da troca de PIN.
                user=alvo,
                requested_by=alvo,
                reason=sign_in_audit.REASON_LOST,
                request=request,
            )
        except sign_in_audit.RevokeError as exc:
            return Response({"detail": str(exc), "error": {"code": exc.code}}, status=400)

        return Response({"ok": True, **resultado})


@_pin_rate_limited
class OperatorPinChangeView(APIView):
    """Operator changes their OWN PIN, proving the current one.

    Knowing the current PIN *is* the authorization: you can only rotate a PIN you
    already hold. Target is the active operator (post-unlock), or an explicit
    ``operator_id`` (the lock-screen forced-change flow, where the temp PIN is the
    "current"). A wrong current PIN counts toward lockout.
    """

    permission_classes = [IsTrustedStation]

    def post(self, request):
        from shopman.doorman.models import PinCredentialError

        from shopman.backstage.services import operator as operator_service

        if getattr(request, "limited", False):
            return _pin_rate_limited_response()

        body = request.data or {}
        current_pin = str(body.get("current_pin") or "")
        new_pin = str(body.get("new_pin") or "")
        if not current_pin or not new_pin:
            return Response({"detail": "Informe o PIN atual e o novo PIN."}, status=400)

        target = operator_service.resolve_target_for_pin_change(request, body.get("operator_id"))
        if target is None:
            return Response(
                {"detail": "Operador não identificado.", "error": {"code": "no_credential"}},
                status=400,
            )

        try:
            operator_service.change_own_pin(target, current_pin, new_pin)
        except operator_service.PinChangeError as exc:
            bloqueado_ate = operator_service.pin_locked_until(target) if exc.code == "locked" else None
            if bloqueado_ate is not None:
                return _pin_locked_response(bloqueado_ate)
            if exc.code == "invalid_current":
                travou_ate = _pin_locked_by_this_failure(target)
                if travou_ate is not None:
                    return _pin_locked_response(travou_ate)
            return Response({"detail": str(exc), "error": {"code": exc.code}}, status=400)
        except PinCredentialError as exc:
            return Response({"detail": str(exc), "error": {"code": "pin_policy"}}, status=400)
        return Response({"ok": True})


class StationProvisionView(APIView):
    """Vincula ESTE dispositivo a um posto de trabalho, ou o desvincula dele.

    É o que faltava para tudo o mais existir: sem provisionamento, nenhum
    dispositivo é reconhecido, o balcão amanhece sem antessala e a única entrada é
    senha de gestor todo dia. O gate da estação é a chave da antessala; isto é
    quem entrega a chave.

    O ato é de GESTÃO e acontece UMA vez por dispositivo: alguém com
    ``cashman.manage_operators`` entra com senha naquele dispositivo e diz "este
    fica no posto Expedição". A partir daí o cookie HttpOnly durável responde por
    ele, revogável no cadastro de Postos ou aqui mesmo, com a máquina na mão.

    O posto é um só para todos os apps (o cookie vale no domínio inteiro); o
    ``?surface=<app>`` só escolhe quais postos aquele app oferece
    (``workstation_vocabulary.SURFACE_KINDS``). A copy da tela vem junto, da fonte
    única, para renomear em uma linha.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = station_trust.PROVISION_PERM

    def get(self, request):
        from shopman.backstage.services import workstations

        surface = str(request.query_params.get("surface") or "").strip()
        return Response(
            workstations.provision_state(surface=surface, current_ref=station_trust.station_ref(request))
        )

    def post(self, request):
        from shopman.backstage.services import workstations
        from shopman.backstage.workstation_vocabulary import COPY

        body = request.data or {}
        ref = str(body.get("workstation_ref") or "").strip()
        workstation = workstations.get_active(ref)
        if workstation is None or (workstation.terminal_id and not workstation.terminal.is_active):
            # Um ref inexistente gravaria uma confiança que nunca resolve posto.
            return Response(
                {
                    "detail": COPY["unknown"],
                    "field": "workstation_ref",
                    "errors": {"workstation_ref": [COPY["unknown"]]},
                    "error": {"code": "workstation_unknown"},
                },
                status=400,
            )
        # Caixa com outro dispositivo: avisa e pede confirmação, nunca recusa (D-007),
        # porque dividem a gaveta e o turno. Posto sem caixa (duas telas na Sala Forno)
        # não divide nada que precise de segunda palavra.
        # O próprio navegador revinculando não conta como "outro".
        if workstation.has_cash_desk:
            proprios = station_trust.presented_station_device_ids(request)
            outros = [d for d in station_trust.active_station_devices(ref) if d.pk not in proprios]
            if outros and str(body.get("confirm") or "").strip().lower() not in {"1", "true", "yes", "sim"}:
                return _cash_desk_shared_response(ref, len(outros))
        resposta = Response({"ok": True, "station": ref, "workstation": workstations.card(workstation)})
        station_trust.provision(request, resposta, ref)
        return resposta

    def delete(self, request):
        from shopman.backstage.workstation_vocabulary import COPY

        ref = str(request.query_params.get("workstation_ref") or station_trust.station_ref(request)).strip()
        if not ref:
            return Response({"detail": COPY["not_a_workstation"]}, status=400)
        resposta = Response({"ok": True, "station": ""})
        station_trust.revoke(request, resposta, ref)
        return resposta


def _cash_desk_shared_response(workstation_ref: str, others: int) -> Response:
    """409 que pede a segunda palavra: o caixa já tem outro dispositivo."""
    from shopman.backstage.workstation_vocabulary import COPY

    outros = "1 outro dispositivo" if others == 1 else f"{others} outros dispositivos"
    message = COPY["shared_cash_desk"].format(others=outros)
    return Response(
        {
            "detail": message,
            "field": "confirm",
            "errors": {"confirm": [message]},
            "error": {
                "code": "station_cash_desk_shared",
                "message": message,
                "field": "confirm",
                "recovery": "Confirme, ou escolha outro posto.",
                "context": {"workstation_ref": workstation_ref, "other_devices": others},
            },
        },
        status=409,
    )


class OperatorPinResetView(APIView):
    """Manager resets an operator's PIN → temp PIN + forced change on first use.

    Gated by ``cashman.manage_operators``, que é a permissão de gerir operadores —
    conferida, como todas, contra quem está operando. O PIN temporário volta uma
    vez só: o gerente o lê para o operador, e só o digest HMAC fica guardado.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.manage_operators"

    def post(self, request):
        from django.contrib.auth import get_user_model
        from shopman.doorman.models import PinCredentialError

        from shopman.backstage.services import operator as operator_service

        body = request.data or {}
        user_model = get_user_model()
        target = None
        raw_id = str(body.get("user_id") or body.get("operator_id") or "").strip()
        username = str(body.get("username") or "").strip()
        if raw_id:
            target = user_model.objects.filter(pk=raw_id, is_staff=True).first()
        elif username:
            target = user_model.objects.filter(username=username, is_staff=True).first()

        try:
            temp_pin = operator_service.reset_operator_pin(target, temp_pin=body.get("temp_pin"))
        except operator_service.PinChangeError as exc:
            # `superuser_target` é recusa de AUTORIZAÇÃO, não pedido malformado: quem
            # tem `manage_operators` não tem, por isso, poder sobre a conta que
            # administra o sistema. 403 é o código honesto.
            status = {"no_target": 404, "superuser_target": 403}.get(exc.code, 400)
            return Response({"detail": str(exc), "error": {"code": exc.code}}, status=status)
        except PinCredentialError as exc:
            return Response({"detail": str(exc), "error": {"code": "pin_policy"}}, status=400)
        return Response({"ok": True, "temp_pin": temp_pin, "must_change": True})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Production board",
        responses={200: OpenApiResponse(description="Work orders for the selected date.")},
    ),
)
class ProductionBoardView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_access_board"

    def get(self, request):
        query = validated_query(request, ProductionBoardQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        board = build_production_board(
            selected_date=query.get("date"),
            position_ref=query.get("position", ""),
            access=access,
            purchase_url=purchase_surface_url(request.user),
        )
        return Response(
            {
                "board": projection_data(
                    board,
                    freshness_context=(
                        "board",
                        board.selected_date,
                        f"user:{request.user.pk}",
                    ),
                )
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Orders committed within a period (order-ticket batch preview)",
        responses={200: OpenApiResponse(description="Orders in the period, panel-ordered.")},
    ),
)
class OrderTicketBatchView(APIView):
    """O que sairia no lote, sem imprimir nem carimbar os pedidos.

    A tela única usa a leitura de Encomendas para montar o lote visível, mas
    esta rota continua sendo um contrato operacional válido para conferir um
    intervalo antes de a bobina andar.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request):
        from shopman.backstage.services import order_ticket as tickets

        date_from, date_to = tickets.parse_period(request.GET.get("date_from"), request.GET.get("date_to"))
        orders = tickets.orders_for_period(date_from, date_to)
        return Response(
            {
                "ok": True,
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "count": len(orders),
                "max_batch": tickets.MAX_BATCH,
                "orders": tickets.preview_rows(orders),
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Production forecast board (airport-style panel for the store team)",
        responses={200: OpenApiResponse(description="Per-batch forecast: quantities, ETA and status.")},
    ),
)
class ProductionForecastView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_access_board"

    def get(self, request):
        query = validated_query(request, ProductionDateQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        forecast = build_production_forecast(
            selected_date=query.get("date"),
            access=access,
        )
        return Response({"forecast": projection_data(forecast)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Production KDS (started work orders)",
        responses={200: OpenApiResponse(description="Live KDS board for production.")},
    ),
)
class ProductionKDSView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_started"

    def get(self, request):
        query = validated_query(request, ProductionKDSQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        kds = build_production_kds(
            selected_date=query.get("date"),
            position_ref=query.get("position", ""),
            access=access,
        )
        return Response(
            {
                "kds": projection_data(
                    kds,
                    freshness_context=(
                        "kds",
                        kds.selected_date,
                        f"user:{request.user.pk}",
                    ),
                )
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="QC kiosk (day's batches + quality catalogs)",
        responses={200: OpenApiResponse(description="QC kiosk projection for the fournil.")},
    ),
)
class ProductionQCView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_qc"

    def get(self, request):
        query = validated_query(request, ProductionDateQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        kiosk = build_qc_kiosk(selected_date=query.get("date"), access=access)
        return Response(
            {
                "qc": projection_data(
                    kiosk,
                    freshness_context=(
                        "qc",
                        kiosk.selected_date,
                        f"user:{request.user.pk}",
                    ),
                )
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Mise en place (aggregated material needs for the day)",
        responses={200: OpenApiResponse(description="Aggregated ingredient list for open work orders.")},
    ),
)
class ProductionMiseEnPlaceView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_prep"

    def get(self, request):
        query = validated_query(request, ProductionMiseEnPlaceQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        mise_en_place = build_production_mise_en_place(
            selected_date=query.get("date"),
            expand=query["expand"],
            access=access,
            purchase_url=purchase_surface_url(request.user),
        )
        return Response({"mise_en_place": projection_data(mise_en_place)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Weighing tickets (per-prep scaled ingredients + blind codes)",
        responses={200: OpenApiResponse(description="Per-prep weighing tickets for the day.")},
    ),
)
class ProductionWeighingView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_prep"

    def get(self, request):
        query = validated_query(request, ProductionWeighingQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        weighing = build_production_weighing(
            selected_date=query.get("date"),
            position_ref=query.get("position", ""),
            base_recipe=query.get("base_recipe", ""),
            access=access,
        )
        from shopman.backstage.api.print_jobs import destination_projection

        weighing = replace(
            weighing,
            print_destination=destination_projection(request=request),
        )
        return Response(
            {
                "weighing": projection_data(
                    weighing,
                    freshness_context=(
                        "weighing",
                        weighing.selected_date,
                        f"user:{request.user.pk}",
                    ),
                )
            }
        )


class ProductionBlindCodeAllocationView(APIView):
    """Comando idempotente que prepara os códigos exibidos pela projection."""

    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_prep"

    def post(self, request):
        raw_date = request.data.get("selected_date") if hasattr(request.data, "get") else None
        from django.utils.dateparse import parse_date

        selected_date = parse_date(str(raw_date or ""))
        if selected_date is None:
            raise ProductionMutationValidationError({"selected_date": "Informe uma data válida."})
        action_href = "/api/v1/backstage/production/weighing/blind-codes/"
        body = validated_body(
            request,
            ProductionBlindCodeAllocationSerializer,
            projection_kind="weighing",
            action_kind="allocate_blind_codes",
            action_href=action_href,
            action_ref=lambda value: (
                f"allocate_blind_codes:{value['selected_date'].isoformat()}:"
                f"{value.get('position', '')}:{value.get('base_recipe', '')}"
            ),
            selected_date=selected_date,
        )
        access = _resolved_production_access(request, selected_date=selected_date)
        current = build_production_weighing(
            selected_date=selected_date,
            position_ref=body.get("position", ""),
            base_recipe=body.get("base_recipe", ""),
            access=access,
        )
        allocate_blind_prep_codes(
            recipe_refs=tuple(ticket.recipe_ref for ticket in current.tickets),
            selected_date=selected_date,
        )
        weighing = build_production_weighing(
            selected_date=selected_date,
            position_ref=body.get("position", ""),
            base_recipe=body.get("base_recipe", ""),
            access=access,
        )
        from shopman.backstage.api.print_jobs import destination_projection

        weighing = replace(weighing, print_destination=destination_projection(request=request))
        return Response(
            {
                "weighing": projection_data(
                    weighing,
                    freshness_context=("weighing", weighing.selected_date, f"user:{request.user.pk}"),
                )
            }
        )


class ProductionReportsCSVRenderer(BaseRenderer):
    """Renderer pass-through do CSV pronto (``export_reports_csv`` já emite BOM UTF-8).

    Registrado na view de relatórios para o ``?format=csv`` canônico do DRF
    selecionar o download em vez de cair no 404 da negociação de conteúdo.
    """

    media_type = "text/csv"
    format = "csv"
    charset = None
    render_style = "binary"

    def render(self, data, accepted_media_type=None, renderer_context=None):
        if isinstance(data, bytes):
            return data
        # Erros (403 etc.) chegam como dict do exception handler — vira JSON legível.
        return json.dumps(data).encode("utf-8")


def _quality_report_unavailable_response() -> Response:
    return Response(
        {
            "detail": "Não foi possível confirmar a qualidade efetiva. Tente novamente sem usar dados parciais.",
            "error": {"code": "quality_projection_unavailable", "recovery": "retry"},
        },
        status=503,
    )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Production reports (history, operator productivity, recipe waste)",
        responses={
            200: OpenApiResponse(description="Report rows for the requested filters (or CSV with ?format=csv).")
        },
    ),
)
class ProductionReportsView(APIView):
    """Relatórios de produção — persona GESTOR (perm fina, não o gate de chão)."""

    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_reports"
    renderer_classes = [JSONRenderer, ProductionReportsCSVRenderer]

    def get(self, request):
        filters = report_filters(request)
        access = _resolved_production_access(
            request,
            selected_date=filters["date_to"],
        )
        if request.accepted_renderer.format == "csv":
            filename = f"producao_{filters['report_kind']}_{filters['date_from']}_{filters['date_to']}.csv"
            try:
                prepared = production_service.prepare_reports_csv(filters["report_kind"], filters)
            except production_service.ProductionReportExportLimitExceeded as exc:
                return Response(
                    {
                        "detail": "O relatório é grande demais para exportação síncrona. Reduza o período ou os filtros.",
                        "error": {
                            "code": "report_export_too_large",
                            "recovery": "narrow_filters",
                            "limit": exc.limit,
                            "maximum": exc.maximum,
                        },
                    },
                    status=413,
                )
            except production_service.ProductionReportChangedDuringExport:
                return Response(
                    {
                        "detail": "O relatório mudou durante a preparação. Aplique os filtros e tente novamente.",
                        "error": {"code": "stale_report_export", "recovery": "apply_filters"},
                    },
                    status=409,
                )
            except EffectiveQualityPartitionError:
                return _quality_report_unavailable_response()
            return FileResponse(
                prepared,
                as_attachment=True,
                filename=filename,
                content_type="text/csv; charset=utf-8",
            )
        if not filters["selected_only"]:
            try:
                reports = sort_production_reports(
                    build_production_reports(filters, access=access),
                    filters["sort"],
                )
            except EffectiveQualityPartitionError:
                return _quality_report_unavailable_response()
            field = {
                "history": "history_rows",
                "operator_productivity": "operator_rows",
                "recipe_waste": "waste_rows",
                "quality": "quality_rows",
            }[filters["report_kind"]]
            total = len(getattr(reports, field))
            return Response(
                {
                    "reports": projection_data(reports),
                    "pagination": {
                        "total": total,
                        "page_size": total,
                        "from": 1 if total else 0,
                        "to": total,
                        "sort": filters["sort"],
                        "next_cursor": "",
                        "previous_cursor": "",
                    },
                }
            )
        page_size = filters["page_size"]
        page_offset = filters["page_offset"]
        try:
            reports, total, revision, stable = build_production_report_page(
                filters,
                sort=filters["sort"],
                offset=page_offset,
                page_size=page_size,
                access=access,
            )
        except EffectiveQualityPartitionError:
            return _quality_report_unavailable_response()
        if not stable or (filters["cursor_revision"] and filters["cursor_revision"] != revision):
            return Response(
                {
                    "detail": "O relatório mudou desde a página anterior. Aplique os filtros novamente.",
                    "error": {
                        "code": "stale_report_cursor",
                        "recovery": "apply_filters",
                    },
                },
                status=409,
            )
        next_offset = page_offset + page_size
        previous_offset = max(0, page_offset - page_size)
        return Response(
            {
                "reports": projection_data(reports),
                "pagination": {
                    "total": total,
                    "page_size": page_size,
                    "from": page_offset + 1 if total else 0,
                    "to": min(page_offset + page_size, total),
                    "sort": filters["sort"],
                    "next_cursor": (
                        encode_report_cursor(filters, next_offset, revision) if next_offset < total else ""
                    ),
                    "previous_cursor": (
                        encode_report_cursor(filters, previous_offset, revision) if page_offset else ""
                    ),
                },
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Production management KPIs (average yield, capacity, late orders)",
        responses={200: OpenApiResponse(description="Day-level management dashboard for production.")},
    ),
)
class ProductionManagementView(APIView):
    """KPIs de gestão do dia — persona GESTOR (perm fina, não o gate de chão)."""

    permission_classes = [HasProductionCapability]
    required_production_capability = "can_view_reports"

    def get(self, request):
        query = validated_query(request, ProductionManagementQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        dashboard = build_production_dashboard(
            selected_date=query.get("date"),
            position_ref=query.get("position", ""),
            access=access,
        )
        return Response({"management": projection_data(dashboard)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Blind code ↔ prep map (manager-only correlation of weighing labels)",
        responses={200: OpenApiResponse(description="The day's blind codes with their preps.")},
    ),
)
class ProductionBlindMapView(APIView):
    """Mapa código-cego ↔ preparo — persona GESTOR; as telas de chão são cegas."""

    permission_classes = [HasProductionCapability]
    required_production_capability = "can_reveal_blind_map"

    def get(self, request):
        query = validated_query(request, ProductionBlindMapQuerySerializer)
        access = _resolved_production_access(request, selected_date=query.get("date"))
        blind_map = build_production_blind_map(
            selected_date=query.get("date"),
            position_ref=query.get("position", ""),
            base_recipe=query.get("base_recipe", ""),
            access=access,
        )
        return Response({"blind_map": projection_data(blind_map)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Day closing snapshot",
        responses={200: OpenApiResponse(description="Items pending closing decision.")},
    ),
)
class OperationEpisodeAnswerView(APIView):
    """O operador responde o que houve — uma escolha, não um formulário.

    Corpo: ``{"kind_ref": "falta-de-energia"}`` para explicar, ou
    ``{"kind_ref": ""}`` para dizer que não houve nada (falso alarme).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "backstage.perform_closing"

    def post(self, request, episode_id: int):
        from shopman.backstage.services.episodes import answer

        kind_ref = str(request.data.get("kind_ref", "") or "").strip()
        note = str(request.data.get("note", "") or "").strip()
        try:
            episode = answer(
                episode_id,
                kind_ref=kind_ref,
                actor=request.user.get_username(),
                note=note,
            )
        except ObjectDoesNotExist:
            return Response(
                {"detail": "Episódio ou motivo não encontrado.", "field": "kind_ref"},
                status=404,
            )
        return Response({"ok": True, "status": episode.status})


# O que responde a contagem cega: com qualquer um destes números no payload,
# a contagem vira conferência — basta abrir a aba de rede. `qty_expiring` e
# `qty_nonconforming` contam porque, no item que vence inteiro, SÃO o estoque.
_BLIND_ITEM_FIELDS = ("qty_available", "qty_expiring", "qty_nonconforming")
_BLIND_CLOSING_FIELDS = ("total_available", "production_summary")


def _blind_closing_data(closing) -> dict:
    """O fechamento como o gerente pode recebê-lo: cego até a contagem.

    Antes do registro, o servidor não manda o que a contagem deveria
    descobrir (disponível por SKU, total, produzido no dia); a `classification`
    fica, porque é o que diz ao operador o destino da sobra. Depois do registro
    a contagem já foi feita e o quadro volta inteiro. Dinheiro (esperado,
    diferença, mix de meios) só passa por aqui para quem a loja deixa ver: a
    diferença e o veredito de cada turno fechado (``cash_review[]``) saem vazios
    sem ``can_see_cash_difference`` (padrão: só o dono, 30/11/2026); as causas
    prováveis são registros um a um.
    """
    data = projection_data(closing)
    for owner_only in ("cash_review", "cash_review_state", "last_closed_day"):
        if data[owner_only] is None:  # quem lê não é o dono, ou a leitura falhou: a chave nem sai
            del data[owner_only]
    if closing.already_closed:
        return data
    for field in _BLIND_CLOSING_FIELDS:
        data.pop(field, None)
    for item in data["items"]:
        for field in _BLIND_ITEM_FIELDS:
            item.pop(field, None)
    return data


def _closing_refusal_payload(exc) -> dict:
    """O ``error`` de uma recusa nomeada do fechamento, no payload canônico da casa.

    O código específico da exceção vence; o genérico ``operator_refusal`` cede a
    ``closing_refused``. ``field``, ``focus`` e ``context`` do desafio do PDV
    continuam no payload quando existem.
    """
    payload = named_error_payload(exc, code="closing_refused")
    for campo in ("field", "focus", "context"):
        if valor := getattr(exc, campo, None):
            payload[campo] = valor
    return payload


class DayClosingView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "backstage.perform_closing"

    def get(self, request):
        from dataclasses import replace

        # O operador decide só se a diferença e o veredito aparecem (quem a loja deixa).
        # A tela que relê diz o dia que está mostrando: depois da meia-noite ela não troca de dia.
        try:
            day = date.fromisoformat(request.GET.get("closing_date", ""))
        except ValueError:
            day = None
        closing = build_day_closing(operator=request.user, day=day)
        # "Admin · gerência" (v4): quem fecha, no chip do cabeçalho do corredor. O
        # fechamento é ritual da gerência (esta mesma permissão).
        user = request.user
        name = (user.get_full_name().strip() or user.get_username()) if user.is_authenticated else ""
        if name:
            closing = replace(closing, operator_display=f"{name} · gerência")
        return Response({"closing": _blind_closing_data(closing)})

    def post(self, request):
        """Finalize the day closing.

        Body: { "closing_date": "AAAA-MM-DD" (o dia que a tela mostrou, obrigatório),
        "quantities": { "<sku>": "<qty>", ... },
        "expired_materials": { "<sku>": "<qty>", ... } } (o insumo da casa vencido).
        Sem nada na tela para contar: { "quantities": {}, "nothing_to_count": true }
        """
        quantities = request.data.get("quantities", {}) if hasattr(request, "data") else {}
        expired = request.data.get("expired_materials", {}) if hasattr(request, "data") else {}
        nothing_to_count = hasattr(request, "data") and request.data.get("nothing_to_count") is True
        if not isinstance(quantities, dict) or not isinstance(expired, dict):
            return Response({"detail": "Envie as quantidades como um objeto (sku: quantidade)."}, status=400)

        try:
            day = closing_service.closing_day(request.data.get("closing_date") if hasattr(request, "data") else None)
        except closing_service.ClosingDayRefused as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc)}, status=409)
        closing = build_day_closing(day=day)

        release = request.data.get("production_release") if hasattr(request, "data") else None
        if release is not None and not isinstance(release, dict):
            return Response(
                {"detail": "Envie a liberação como um objeto (motivo e autorização).", "field": "production_release"},
                status=400,
            )
        try:
            closing_date = closing_service.perform_day_closing(
                user=request.user,
                items=list(closing.items),
                quantities_by_sku={str(k): str(v) for k, v in quantities.items()},
                closing_date=day,
                expired_quantities={str(k): str(v) for k, v in expired.items()},
                production_release=release,
                nothing_to_count=nothing_to_count,
            )
        except closing_service.ClosingDayRefused as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc)}, status=409)
        except closing_service.PendingProductionBlocksClosing as exc:
            # Produção aberta impede selar (decisão do dono, 05/11/2026). 409: o
            # pedido está certo, o estado do dia é que não deixa.
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "error": {"code": exc.code, "message": str(exc), "field": exc.field},
                },
                status=409,
            )
        except PosIntentError as exc:
            # A assinatura do gerente que libera: o mesmo desafio da sangria.
            return Response({"detail": exc.message, "error": _closing_refusal_payload(exc)}, status=exc.status)
        except OperatorRefusal as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="closing_refused")}, status=400)
        # Sem catch genérico: a falha inesperada sobe para o handler500, que responde o JSON
        # fixo em /api/v1/ e deixa o OperatorAlert no got_request_exception. Um 400 aqui
        # esconderia o bug e calaria o aviso (#4823).

        return Response({"ok": True, "closing_date": closing_date.isoformat()})


class DayClosingNotPickedUpView(APIView):
    """O gesto em lote do fechamento: encerrar como não retirado os prontos da lista.

    Opcional (decisão da coordenação em 22/11/2026, reversível): fechar o dia não
    depende dele. Body: ``{"orders": [{"ref", "revision"}], "manager_approval":
    {"username", "pin"} | {"badge"}}``.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "backstage.perform_closing"

    def post(self, request):
        body = request.data if isinstance(getattr(request, "data", None), dict) else {}
        try:
            record = closing_service.resolve_not_picked_up(user=request.user, release=body)
        except closing_service.NotPickedUpBatchRefused as exc:
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "error": {"code": exc.code, "message": str(exc), "field": exc.field},
                },
                status=409,
            )
        except PosIntentError as exc:
            # A assinatura do gerente: o mesmo desafio da sangria e da produção aberta.
            return Response({"detail": exc.message, "error": _closing_refusal_payload(exc)}, status=exc.status)
        return Response({"ok": True, "orders": record["orders"], "approved_by": record["approved_by"]})


class DayClosingCountCorrectionView(APIView):
    """Corrigir a contagem de um caixa fechado (``count_correction`` do Cashman).

    Quem fecha o dia diz quanto havia de fato na gaveta, com o motivo e a assinatura
    de um gerente. Body: ``{"shift_id", "counted": "480,00", "reason",
    "manager_approval": {"username", "pin"} | {"badge"}}``. Para corrigir o cartão e
    o Pix da venda mista (#5278), ``noncash_count: {"card": [str], "pix": str}`` no
    lugar de ``counted``. A resposta não diz diferença nem veredito: a contagem segue
    cega para quem conta.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "backstage.perform_closing"

    def post(self, request):
        body = request.data if isinstance(getattr(request, "data", None), dict) else {}
        try:
            result = closing_service.correct_shift_count(
                user=request.user,
                shift_id=body.get("shift_id"),
                counted_raw=body.get("counted"),
                reason=str(body.get("reason") or ""),
                manager_approval=body.get("manager_approval"),
                noncash_raw=body.get("noncash_count"),
            )
        except closing_service.CountCorrectionRefused as exc:
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "error": {"code": exc.code, "message": str(exc), "field": exc.field},
                },
                status=409,
            )
        except PosIntentError as exc:
            # A assinatura do gerente: o mesmo desafio da saída de caixa e do fechamento.
            return Response({"detail": exc.message, "error": _closing_refusal_payload(exc)}, status=exc.status)
        return Response({"ok": True, "entry_id": result["entry_id"], "approved_by": result["approved_by"]})


def _payment_check_due(order) -> bool:
    """A tela deve pedir a conferência do pagamento (``payment/check/``)? Só LÊ.

    Cartão/link em aberto, sem captura. Degrada para ``False``: a leitura do
    pedido não pode cair porque o Payman não respondeu.
    """
    try:
        from shopman.shop.services import payment as payment_service

        return payment_service.gateway_check_applies(order)
    except Exception:
        logger.warning("order_detail.payment_check_due degraded ref=%s", order.ref, exc_info=True)
        return False


def _check_payment_with_gateway(order) -> bool:
    """Pergunta ao gateway (throttled) se este pedido de cartão já foi pago.

    Mesma função que a volta do Stripe usa na loja: um dono só para a regra,
    duas portas de entrada. Degrada em silêncio (``False``): o gesto do
    operador não pode cair porque o provedor não respondeu.
    """
    try:
        from shopman.shop.services import payment as payment_service

        return payment_service.reconcile_with_gateway_if_due(order)
    except Exception:
        logger.warning("order_detail.gateway_reconcile degraded ref=%s", order.ref, exc_info=True)
        return False


def _payment_check_response(order) -> Response:
    changed = _check_payment_with_gateway(order)
    return Response({"ok": True, "changed": changed, "payment_check_due": _payment_check_due(order)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Operator order detail",
        responses={200: OpenApiResponse(description="Full operator order projection.")},
    ),
)
class OrderDetailView(OperationalObservationMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        # Leitura não produz efeito (A8-1). A pergunta ao gateway é o comando
        # ``POST orders/<ref>/payment/check/`` (``OrderPaymentCheckView``), que a
        # tela pede ao abrir o pedido enquanto ``payment_check_due`` diz que ele
        # deve cartão.
        proj = build_operator_order(order, user=request.user)
        # A impressora desta estação, a mesma que o quadro recebe: o "Imprimir Via
        # Pedido" do detalhe sai por ela (P2-19).
        return Response(
            read_data(
                order=projection_data(proj),
                device_agent=_station_device_agent(request),
                payment_check_due=_payment_check_due(order),
            )
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Ask the card gateway now whether this order was paid",
        responses={200: OpenApiResponse(description="Checked; `changed` says the payment moved.")},
    ),
)
class OrderPaymentCheckView(APIView):
    """⚠️ O OPERADOR TAMBÉM PRECISA PODER PERGUNTAR AO GATEWAY.

    A reconciliação contra webhook perdido nasceu só no acompanhamento do
    cliente, e isso deixou a verdade do Gestor pendurada no navegador de outra
    pessoa: cliente que paga e fecha a aba (ou paga em outro dispositivo) some do
    circuito, e o card fica em "Aguardando pagamento…" sem que exista, na loja,
    um gesto capaz de resolver. O worker (``reconcile_payments``) resgata em
    minutos; abrir o pedido resolve agora: a tela do detalhe pede este comando
    ao abrir, enquanto o detalhe diz ``payment_check_due``.

    Custo: o mesmo throttle de ``GATEWAY_RECHECK_SECONDS`` do cliente, e só para
    cartão em aberto. A fila (``OrderQueueView``) segue fora disto de propósito:
    ela relê o board inteiro o tempo todo, e uma chamada por card viraria
    enxurrada no provedor. Era o GET do detalhe que perguntava, e leitura com
    efeito perguntava a cada releitura da tela.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        return _payment_check_response(order)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Operator order queue (two-zone view)",
        responses={200: OpenApiResponse(description="Active and recent orders for operator.")},
    ),
)
class OrderQueueView(OperationalObservationMixin, APIView):
    """O quadro do Gestor. Quem só expede (SUITE-UX §15) lê o mesmo quadro: as
    ações de cada card já vêm com a régua dele (``operator_orders.operational_actions``)."""

    permission_classes = [HasOrderBoardAccess]

    def get(self, request):
        queue = build_two_zone_queue(user=request.user)
        return Response(read_data(queue=projection_data(queue), device_agent=_station_device_agent(request)))


class DeliveriesView(APIView):
    """A seção Entregas do Gestor: o que aguarda entregador e as corridas vivas
    da TaOn, com as coordenadas para o mapa (``projections.deliveries``)."""

    permission_classes = [HasOrderBoardAccess]

    def get(self, request):
        from shopman.backstage.projections.deliveries import build_deliveries

        # ``?plan=0``: sem o plano das corridas (que pergunta à central). É a leitura da
        # coluna Saída dos Pedidos, que só quer as corridas da casa (M3d, #2937).
        with_plan = request.GET.get("plan") != "0"
        return Response(projection_data(build_deliveries(user=request.user, with_plan=with_plan)))


class DeliveriesCountView(APIView):
    """O selo de Entregas no menu e o "Chamar entregador" do cartão Pronto do Painel:
    ``{waiting, call_refs}`` (entregas do dia sem corrida chamada; os prontos que dá
    para chamar agora, #2876)."""

    permission_classes = [HasOrderBoardAccess]

    def get(self, request):
        from shopman.backstage.projections.deliveries import deliveries_waiting_summary

        return Response(deliveries_waiting_summary())


class DeliveryDriverPhotoView(APIView):
    """A foto do entregador de uma corrida VIVA, servida pelo servidor.

    A tela nunca vê o endereço da TaOn (assinado e pessoal). A foto mora só em
    cache e só enquanto a corrida vive (decisão do dono, LGPD): corrida
    encerrada responde 404. ``Cache-Control: no-store`` para o navegador também
    não guardar.

    Quem vê: quem gerencia pedidos ou expede (o Gestor) e quem opera o caixa
    (o painel da corrida do PDV): decisão do dono, 22/11 (#3150). A foto segue
    viva só enquanto a corrida vive; nada muda no quanto ela dura.
    """

    permission_classes = [HasAnyBackstagePermission]
    any_permission = (*ORDER_BOARD_PERMISSIONS, "cashman.operate_pos")

    def get(self, request, ride: str):
        from django.http import HttpResponse

        from shopman.shop.services import courier

        photo = courier.driver_photo(ride)
        if photo is None:
            response = HttpResponse(status=404)
        else:
            body, content_type = photo
            response = HttpResponse(body, content_type=content_type)
        response["Cache-Control"] = "no-store"
        return response


class OrderRailCountsView(APIView):
    """Os selos do rail fora do quadro (G26): ``{intake, exit}``, a mesma régua do quadro.
    Leve de propósito: o Catálogo, os Clientes e os Canais leem isto em vez do quadro.
    ``new_attention`` são os novos que pedem alguém, para o som tocar também ali, e
    ``service_day`` é o dia da memória do que o dispositivo já avisou (a do quadro)."""

    permission_classes = [HasOrderBoardAccess]

    def get(self, request):
        from shopman.backstage.projections.order_queue import board_rail_counts, new_orders_needing_someone

        return Response({
            **board_rail_counts(),
            "new_attention": new_orders_needing_someone(),
            "service_day": timezone.localdate().isoformat(),
        })


class LockedOrderAlertView(APIView):
    """O pedido novo toca também com o Gestor travado pela tela de PIN (DEV-2026-1970).

    Antessala: sem ninguém identificado, a resposta não diz nada do pedido. Cada novo que
    pede alguém vira uma marca opaca, que só serve para o dispositivo tocar uma vez por ele.
    """

    permission_classes = [IsTrustedStation]

    def get(self, request):
        from django.utils.crypto import salted_hmac

        from shopman.backstage.projections.order_queue import new_orders_needing_someone

        return Response({
            "new_attention": [
                salted_hmac("backstage.locked-order-alert", ref, algorithm="sha256").hexdigest()[:16]
                for ref in new_orders_needing_someone()
            ],
            "service_day": timezone.localdate().isoformat(),
        })


class OrderBoardLayoutView(APIView):
    """A arrumação das colunas do Gestor neste POSTO (SUITE-UX §16, lei L7).

    GET devolve o que o posto guardou (ou ``columns: null``, e a tela abre com as
    três colunas). PUT grava. O posto é a estação confiável da requisição; sem ela
    não há de quem ser a arrumação e o PUT responde 409 (a tela segue com o que o
    operador arrumou, só que sem lembrar). Mesma permissão de ler o quadro.
    """

    permission_classes = [HasOrderBoardAccess]

    def get(self, request):
        from shopman.backstage import station_trust
        from shopman.backstage.services.order_board_layout import read_columns

        station = station_trust.station_ref(request)
        columns = read_columns(station) if station else None
        return Response({"station": station, "columns": columns})

    def put(self, request):
        from shopman.backstage import station_trust
        from shopman.backstage.services.order_board_layout import LayoutError, save_columns

        station = station_trust.station_ref(request)
        if not station:
            return Response(
                {"detail": "Este dispositivo não é um posto: a arrumação vale só até recarregar a tela."},
                status=409,
            )
        payload = request.data if isinstance(request.data, dict) else {}
        try:
            columns = save_columns(station, payload.get("columns"))
        except LayoutError:
            # A tela só manda o que o kit higienizou; recusa aqui é defeito, não
            # conversa com o operador. O motivo fica no log, a resposta é fixa.
            logger.warning("order_board_layout.rejected", exc_info=True)
            return Response(
                {
                    "detail": "Arrumação das colunas inválida. Nada foi guardado.",
                    "field": "columns",
                    "errors": {"columns": ["Arrumação das colunas inválida."]},
                },
                status=400,
            )
        if columns is None:
            return Response({"detail": "O posto deste dispositivo não está mais ativo."}, status=409)
        return Response({"station": station, "columns": columns})


def _station_device_agent(request) -> dict:
    """A impressora DESTA estação, para o Gestor mandar a DANFE da sacola.

    O mesmo bloco que o PDV recebe (``DeviceAgentConfig.surface_payload``):
    quem alcança a loopback do balcão é a página. Sem estação confiável, ou
    estação sem agente, a resposta diz que não imprime — e o card oferece o
    botão assim mesmo, para o operador saber que a DANFE existe.
    """
    from shopman.cashman.models import Terminal

    from shopman.backstage import station_trust
    from shopman.backstage.services.pos_hardware import DeviceAgentConfig

    station_ref = station_trust.station_ref(request)
    terminal = Terminal.objects.filter(ref=station_ref, is_active=True).first() if station_ref else None
    return DeviceAgentConfig.from_terminal(terminal).surface_payload()


# ── Order action endpoints ────────────────────────────────────────────


def _intention_scope(request, operation: str, resource: str) -> str:
    """O escopo de uma intenção: a pessoa, a operação e o recurso (o pedido, ou "" na corrida em grupo)."""
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": f"orders.{operation}", "ref": resource})


def _intention_response(request, *, operation, resource, inputs, execute, prepare=None, base=None, finish=None,
                        where="o pedido"):
    """O protocolo de intenção das ações de operador, num lugar só.

    Quem age é quem a tela leu (``expected_actor_id``), sobre o que a tela leu
    (``base``: a ``base_revision`` do corpo, ou o que a view passar, como o mapa
    de revisões de uma corrida de vários pedidos), uma vez só
    (``Idempotency-Key``): repetir a mesma chave devolve o mesmo resultado, com
    ``replayed``. ``execute(base)`` grava e devolve o que acrescentar à resposta;
    as recusas de negócio viram recibo ``not_applied`` no dialeto canônico.
    ``prepare`` roda antes de qualquer gravação e só na primeira vez; ``finish``
    acrescenta leitura fresca à resposta (nunca ao recibo). ``resource`` é o
    pedido da ação, ou "" quando ela é de vários; ``where`` é como a mensagem
    chama o que o operador precisa atualizar.
    """
    from shopman.shop.services.operator_orders import OrderStateConflict
    from shopman.shop.services.remote_mutations import (
        RemoteMutationConflict,
        RemoteMutationInProgress,
        lookup_local_mutation,
        mutation_fingerprint,
        run_idempotent_mutation,
    )

    if request.data.get("expected_actor_id") != request.user.pk:
        return Response({"detail": f"A identificação mudou. Atualize {where} antes de gravar.", "code": "actor_changed"}, status=409)
    key = str(request.headers.get("Idempotency-Key") or request.data.get("idempotency_key") or "").strip()
    if base is None:
        base = str(request.data.get("base_revision") or "")
    if not key or len(key) > 128 or not base:
        return Response({"detail": f"Esta tela está desatualizada. Atualize {where} e tente de novo.", "code": "intention_required"}, status=400)
    scope = _intention_scope(request, operation, resource)
    fingerprint = mutation_fingerprint({"scope": scope, "base": base, "inputs": inputs})

    def apply():
        try:
            extra = execute(base) or {}
        except (OrderStateConflict, OrderConflict) as exc:
            body = {"detail": str(exc), "outcome": "not_applied", "intention": key}
            # Conflito nomeado (``revision_changed`` da corrida): o código onde as
            # telas o procuram e, no dialeto canônico, o que mudou em ``errors``.
            code = getattr(exc, "code", "")
            if code:
                body.update({"code": code, "error": {"code": code, "message": str(exc)}})
            errors = getattr(exc, "errors", None)
            if errors:
                body["errors"] = errors
            return body, 409
        except notification_service.NotificationResendRefused as exc:
            # silêncio-deliberado: a recusa do reenvio volta como resposta com o código e o status dela
            return {"detail": exc.message, "error": {"code": exc.code, "message": exc.message}, "outcome": "not_applied", "intention": key}, exc.status
        except OrderError as exc:
            body = {"detail": str(exc), "outcome": "not_applied", "intention": key}
            # Recusa de campo (reagendar: ``date``/``slot``) sai no dialeto
            # canônico ``{detail, field, errors}`` para a tela apontar a entrada.
            field = getattr(exc, "field", "")
            if field:
                body.update({"field": field, "errors": {field: [str(exc)]}})
            code = getattr(exc, "code", "")
            if code:
                body["code"] = code
                # O mesmo código onde as telas de operador o procuram
                # (``httpErrorCode`` lê ``error.code``).
                body["error"] = {"code": code, "message": str(exc)}
            return body, 400
        return {"ok": True, **({"ref": resource} if resource else {}), "outcome": "applied", "intention": key, **extra}, 200

    try:
        result = lookup_local_mutation(scope=scope, key=key, fingerprint=fingerprint)
        if result is None:
            # Provider reads and approval checks precede the local transaction.
            # A committed replay never repeats this preparation.
            if prepare is not None:
                refusal = prepare()
                if refusal is not None:
                    # O preparo roda ANTES de qualquer gravação: recusa aqui nunca
                    # aplicou nada, e a tela precisa saber disso para liberar a
                    # intenção. Sem o carimbo, um 503 (iFood fora do ar ao ler os
                    # motivos) parecia "talvez gravou", o recibo dizia
                    # "desconhecido" e a tela prendia a intenção até o F5 — foi
                    # assim que um cancelamento travou na homologação de 21/09.
                    if isinstance(refusal.data, dict):
                        refusal.data.setdefault("outcome", "not_applied")
                        refusal.data.setdefault("intention", key)
                    return refusal
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=apply)
    except RemoteMutationConflict as exc:
        return Response({"detail": str(exc), "code": "intention_conflict"}, status=409)
    except RemoteMutationInProgress:
        return Response({"outcome": "in_progress", "intention": key}, status=202)
    return Response({**result.response_body, "replayed": result.replayed, **(finish() if finish else {})}, status=result.response_code)


def _intention_receipt(request, *, operation, resource):
    """A consulta pura do resultado de uma intenção (``GET ?idempotency_key=``): nunca executa nada."""
    from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

    key = str(request.query_params.get("idempotency_key") or "")
    if not operation or not key or len(key) > 128:
        return Response({"detail": "Intenção indisponível."}, status=400)
    try:
        result = lookup_local_mutation(scope=_intention_scope(request, operation, resource), key=key)
    except RemoteMutationInProgress:
        result = None
    if result is None:
        return Response({"outcome": "unknown", "intention": key}, status=202)
    return Response({**result.response_body, "replayed": True}, status=result.response_code)


class _OrderActionBase(OperationalObservationMixin, APIView):
    """Shared base for order action endpoints (advance/confirm/reject/cancel)."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def _context_response(self, request, order, operation, inputs, execute, *, prepare=None):
        def with_order():
            order.refresh_from_db()
            return {"order": projection_data(build_operator_order(order, user=request.user))}

        return _intention_response(
            request, operation=operation, resource=order.ref, inputs=inputs, execute=execute,
            prepare=prepare, finish=with_order,
        )

    def get(self, request, ref: str):
        return _intention_receipt(request, operation=getattr(self, "intention_operation", ""), resource=ref)

    def _get_order(self, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return None, Response({"detail": "Pedido não encontrado."}, status=404)
        return order, None


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Advance order to next status",
        responses={200: OpenApiResponse(description="Order advanced.")},
    ),
)
class OrderAdvanceView(_OrderActionBase):
    # Quem só expede também avança: a régua do que ele pode (só a saída do
    # pedido pronto, sem troco nem maquininha) é do serviço, sob o lock.
    permission_classes = [HasOrderBoardAccess]

    def _scope(self, request, ref):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": "orders.advance", "ref": ref})

    def get(self, request, ref: str):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = str(request.query_params.get("idempotency_key") or "")
        if not key or len(key) > 128:
            return Response({"detail": "Informe a intenção a consultar."}, status=400)
        try:
            result = lookup_local_mutation(scope=self._scope(request, ref), key=key)
        except RemoteMutationInProgress:
            result = None
        if result is None:
            return Response({"intention": key, "outcome": "unknown", "detail": "Ainda não há resultado confirmado para esta intenção."}, status=202)
        return Response({**result.response_body, "replayed": True}, status=result.response_code)

    def post(self, request, ref: str):
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        order, err = self._get_order(ref)
        if err:
            return err
        body = request.data or {}
        if body.get("expected_actor_id") is not None and body.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Atualize o pedido antes de continuar.", "code": "actor_changed"}, status=409)
        key = str(request.headers.get("Idempotency-Key") or body.get("idempotency_key") or "").strip()
        base = str(body.get("base_revision") or request.headers.get("If-Match") or "").strip('"')
        target = body.get("target_status")
        if not key or len(key) > 128 or not base or not isinstance(target, str) or not target or body.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "Esta tela está desatualizada. Atualize o pedido e tente de novo.", "code": "intention_required"}, status=400)
        equipment = body.get("equipment") or []
        if not isinstance(equipment, list) or any(not isinstance(value, str) for value in equipment):
            return Response({"detail": "Maquininhas devem ser uma lista de referências."}, status=400)
        equipment = sorted(set(equipment))
        trip_ref = body.get("trip_ref") or ""
        if not isinstance(trip_ref, str):
            return Response({"detail": "A saída deve ser a referência de um pedido."}, status=400)
        change_out = body.get("change_out")
        if change_out is not None:
            from shopman.backstage.services.exceptions import POSError
            from shopman.backstage.services.pos import parse_money_to_q

            try:
                change_q = parse_money_to_q(str(change_out))
            except POSError as exc:
                return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=400)
        else:
            change_q = None
        fingerprint = mutation_fingerprint({"version": 1, "scope": self._scope(request, ref), "base": base, "target": target, "equipment": equipment, "change_out_q": change_q, **({"trip_ref": trip_ref} if trip_ref else {})})

        def execute():
            try:
                orders_service.advance_order(
                    order, actor=_actor(request), operator=request.user,
                    change_out_raw=None if change_out is None else str(change_out),
                    equipment=equipment, expected_revision=base, target_status=target, trip_ref=trip_ref,
                    # Entrou pelo quadro sem gerenciar pedidos = só expede. A pergunta
                    # é a negativa de propósito: qualquer outra porta cai na régua estreita.
                    expedite_only=not request.user.has_perm("shop.manage_orders"),
                )
            except orders_service.OrderChangeOutRequired as exc:
                return {"detail": str(exc), "code": "change_out_required", "suggested_q": exc.suggested_q, "outcome": "not_applied", "intention": key}, 409
            except OrderConflict as exc:
                return {"detail": str(exc), "outcome": "not_applied", "intention": key}, 409
            except OrderError as exc:
                return {"detail": str(exc) or "Ação inválida.", "outcome": "not_applied", "intention": key}, 400
            return {"ok": True, "ref": ref, "intention": key, "outcome": "applied", "applied": {"status": target}, "pending": ["lifecycle"]}, 200

        try:
            result = run_idempotent_mutation(scope=self._scope(request, ref), key=key, fingerprint=fingerprint, execute=execute)
        except RemoteMutationConflict as exc:
            return Response({"detail": str(exc), "code": "intention_conflict", "outcome": "not_applied"}, status=409)
        except RemoteMutationInProgress:
            return Response({"intention": key, "outcome": "in_progress", "detail": "A intenção está em andamento; consulte o resultado."}, status=202)
        order.refresh_from_db()
        return Response({**result.response_body, "replayed": result.replayed, "order": projection_data(build_operator_order(order, user=request.user))}, status=result.response_code)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Confirm pending order",
        responses={
            200: OpenApiResponse(description="Order confirmed."),
            409: OpenApiResponse(description="Order already left the pending state."),
        },
    ),
)
class OrderConfirmView(_OrderActionBase):
    intention_operation = "confirm"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        return self._context_response(request, order, "confirm", {},
            lambda base: orders_service.confirm_order(order, actor=_actor(request), expected_revision=base))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Reject pending order",
        responses={
            200: OpenApiResponse(description="Order rejected."),
            409: OpenApiResponse(description="Order already left the pending state."),
        },
    ),
)
class OrderRejectView(_OrderActionBase):
    intention_operation = "reject"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        from shopman.shop.services import cancel_reasons

        # A MESMA lista do cancelar (``cancel_reasons``), em qualquer canal: o motivo
        # é a chave, o cliente lê o texto revisado dela, e a observação livre é
        # interna. No iFood, o código dele sai da chave (``DEFAULT_REASON_CODES``).
        reason_key = str(request.data.get("reason_key") or "").strip()
        internal_note = str(request.data.get("internal_note") or "").strip()
        problem = cancel_reasons.validation_message(reason_key, channel_ref=order.channel_ref)
        if problem:
            return Response({"detail": problem, "field": "reason_key", "errors": {"reason_key": [problem]}}, status=400)
        reason = cancel_reasons.cancel_reason(reason_key).label
        prepared = {}

        def prepare():
            # O iFood já concluiu: não há o que recusar lá, e a leitura dos motivos
            # falharia com um 503 sem sentido. Recusa de antemão, dizendo o porquê.
            concluded = ifood_concluded.concluded_refusal(order, verb="recusar")
            if concluded:
                return Response({"detail": concluded, "error": {"code": "ifood_concluded", "message": concluded}}, status=409)
            try:
                prepared["identity"] = orders_service.prepare_cancellation(order, reason_key)
            except operator_orders.CancellationReasonsUnavailable as exc:
                return Response({"detail": str(exc), "error": {"code": "cancellation_reasons_unavailable"}}, status=503)
            except OperatorRefusal as exc:
                return Response({"detail": str(exc), "error": named_error_payload(exc, code="order_refused")}, status=400)

        def execute(base):
            orders_service.reject_order(order, reason=reason, actor=_actor(request),
                rejected_by="operator", reason_key=reason_key,
                internal_note=internal_note, expected_revision=base,
                prepared_identity=prepared["identity"])

        return self._context_response(
            request, order, "reject",
            {"reason_key": reason_key, "internal_note": internal_note},
            execute, prepare=prepare,
        )


class OrderIFoodEvidenceView(OperationalObservationMixin, APIView):
    """Download a registered negotiation attachment with server-held credentials."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        from django.http import HttpResponse

        from shopman.shop.services.ifood_evidence import EvidenceUnavailable, fetch_evidence

        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        try:
            index = int(request.query_params.get("index", ""))
        except (ValueError, TypeError):
            return Response({"detail": "Evidência inválida."}, status=400)
        try:
            content, mime = fetch_evidence(order, dispute_id=str(request.query_params.get("dispute_id") or ""), index=index)
        except EvidenceUnavailable as exc:
            return Response({"detail": str(exc)}, status=503)
        extension = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp", "application/pdf": "pdf"}.get(mime, "bin")
        response = HttpResponse(content, content_type=mime)
        response["Content-Disposition"] = f'attachment; filename="ifood-evidence-{index}.{extension}"'
        response["X-Content-Type-Options"] = "nosniff"
        response["Cache-Control"] = "private, no-store"
        return response


class OrderIFoodHandshakeView(_OrderActionBase):
    """Persist an explicit operator response; the worker contacts iFood later."""

    intention_operation = "ifood-handshake"

    def post(self, request, ref: str):
        from shopman.shop.services import ifood_handshake

        order, err = self._get_order(ref)
        if err:
            return err
        inputs = {key: str(request.data.get(key) or "").strip() for key in (
            "dispute_id", "decision", "reason", "detail_reason", "alternative_id",
        )}
        # Contraproposta: valor em centavos (``amount_q``) e tempo em minutos são
        # inteiros. Vazio é "não informado"; o resto é recusado antes de qualquer
        # gravação, no dialeto ``{detail, field, errors}``.
        for field, message in (("amount_q", "Valor inválido. Informe o valor em centavos."),
                               ("minutes", "Tempo inválido. Escolha um dos tempos oferecidos pelo iFood.")):
            value = request.data.get(field)
            if value is None or value == "":
                inputs[field] = None
            elif isinstance(value, int) and not isinstance(value, bool):
                inputs[field] = value
            elif isinstance(value, str) and value.strip().isascii() and value.strip().isdigit() and len(value.strip()) < 15:
                inputs[field] = int(value.strip())
            else:
                return Response({"detail": message, "field": field, "errors": {field: [message]},
                                 "outcome": "not_applied"}, status=400)

        def execute(base):
            try:
                ifood_handshake.enqueue_response(order, **inputs, actor=_actor(request), expected_revision=base)
            except ifood_handshake.HandshakeValidationError as exc:
                error = OrderError(str(exc))
                error.field = exc.field  # o ``_context_response`` devolve ``{detail, field, errors}``
                raise error from exc
            return {"response_queued": True}

        return self._context_response(request, order, "ifood-handshake", inputs, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Cancel order",
        responses={200: OpenApiResponse(description="Order cancelled.")},
    ),
)
class OrderCancelView(_OrderActionBase):
    """Cancelamento pelo operador — três camadas, cada uma respondendo o que é dela.

    A régua (``snapshot.lifecycle.transitions``) diz se a transição é possível
    para ESTE pedido; ``operator_cancel_policy`` diz se é permitida AGORA,
    olhando o ciclo do pagamento; e aqui se responde se ESTE ator pode.

    Cancelar um pedido em estado avançado (``ready``/``completed``) é de gerente:
    ``shop.manage_orders`` sozinho continua cancelando o que sempre cancelou
    (``new``/``accepted``/``preparing``), que é o trabalho do Caixa. E pedido
    PAGO exige segunda assinatura, com ou sem estado avançado — é a mesma régua
    que o PDV já aplica em ``POSCancelRecentSaleView``, agora valendo para todo
    caminho de operador em vez de só naquele endpoint.
    """

    intention_operation = "cancel"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        from shopman.shop.services import cancel_reasons

        # O motivo é OBRIGATÓRIO e vem da lista única (``cancel_reasons``), em
        # qualquer canal: o cliente lê o texto revisado da chave, nunca o que o
        # operador digitou. A observação livre é interna. No iFood, o código dele
        # sai da chave (``ifood_callbacks.DEFAULT_REASON_CODES``).
        reason_key = str(request.data.get("reason_key") or "").strip()
        internal_note = str(request.data.get("internal_note") or "").strip()
        problem = cancel_reasons.validation_message(reason_key, channel_ref=order.channel_ref)
        if problem:
            return Response({"detail": problem, "field": "reason_key", "errors": {"reason_key": [problem]}}, status=400)
        reason = cancel_reasons.cancel_reason(reason_key).label
        prepared = {}

        def prepare():
            prepared["authority"] = cancellation_service.authority_revision(order)
            policy = cancellation_service.operator_cancel_policy(order)
            if not policy.allowed:
                return Response({"detail": policy.reason}, status=409)

            if cancellation_service.is_advanced_cancel(order) and not request.user.has_perm(
                cancellation_service.ADVANCED_CANCEL_PERMISSION
            ):
                return Response(
                    {
                        "detail": f"Cancelar pedido em {order.get_status_display()} é do gerente.",
                        "error": {"code": "cancel_requires_manager"},
                    },
                    status=403,
                )

            if policy.requires_approval:
                try:
                    # O validador levanta com código próprio (`manager_approval_required`
                    # x `manager_approval_invalid`) e devolve o User que assinou — a
                    # tela distingue "falta gerente" de "PIN errado" sem ler a frase.
                    pos_tabs_service.validate_manager_override(
                        request.data.get("manager_approval"),
                        operator_username=_username(request),
                        action="cancel_paid_order",
                    )
                except PosIntentError as exc:
                    return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)

            try:
                prepared["identity"] = orders_service.prepare_cancellation(order, reason_key)
            except operator_orders.CancellationReasonsUnavailable as exc:
                return Response({"detail": str(exc), "error": {"code": "cancellation_reasons_unavailable"}}, status=503)
            except OperatorRefusal as exc:
                return Response({"detail": str(exc), "error": named_error_payload(exc, code="order_refused")}, status=400)

        def execute(base):
            orders_service.cancel_order(order, reason=reason, actor=_actor(request),
                reason_key=reason_key, internal_note=internal_note, expected_revision=base,
                expected_authority_revision=prepared["authority"], prepared_identity=prepared["identity"])

        # Credentials are validated transiently; they are never fingerprinted or retained.
        return self._context_response(
            request, order, "cancel",
            {"reason_key": reason_key, "internal_note": internal_note},
            execute, prepare=prepare,
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Return preview: what can still come back, and where the money goes",
        responses={200: OpenApiResponse(description="Return preview.")},
    ),
)
class OrderReturnPreviewView(OperationalObservationMixin, APIView):
    """A prévia da devolução (WP-G12): itens que ainda podem voltar, o preço pago de
    cada um, para onde o dinheiro volta e a ação com a base que o comando confere."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        from shopman.backstage.projections.order_return import build_order_return

        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        return Response(build_order_return(order, user=request.user))


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Promise at risk: the choices of the \"Resolver\" dialog and the message to the customer",
        responses={
            200: OpenApiResponse(description="Facts, choices (swap, reschedule, remove, cancel) and the customer message."),
            404: OpenApiResponse(description="Order not found."),
            409: OpenApiResponse(description="The order's promise is not at risk anymore: {detail}."),
        },
    ),
)
class OrderPromiseResolutionView(OperationalObservationMixin, APIView):
    """O diálogo "Resolver" da promessa em risco (WP-G08): o fato, as escolhas, o que
    acontece com o dinheiro e a mensagem ao cliente de cada uma, lidos na hora em que
    o diálogo abre. Nada é gravado nem enviado."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        from shopman.backstage.projections.order_promise_resolution import NOT_AT_RISK, build_promise_resolution

        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        resolution = build_promise_resolution(order, user=request.user)
        if resolution is None:
            return Response({"detail": NOT_AT_RISK}, status=409)
        return Response(projection_data(resolution))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Register a return after the sale (items, reason and the manager's PIN)",
        responses={200: OpenApiResponse(description="Return registered.")},
    ),
)
class OrderReturnView(_OrderActionBase):
    """Registrar devolução depois da venda (decisão 2 do dono, 17/11/2026).

    ``POST {items: [{line_id, qty}], reason, base_revision, expected_actor_id,
    manager_approval}``. Sempre com o PIN de um Gerente escolhido da lista (ou o
    crachá): devolver é dinheiro saindo da casa. O comando é o
    ``ReturnService.initiate_return``, que grava o registro e enfileira o estoque e
    o estorno (``return.process``); o dinheiro volta pelo caminho que já existe para
    cada meio (gateway sozinho; dinheiro e maquininha pendentes no PDV).
    """

    intention_operation = "return"

    def post(self, request, ref: str):
        from shopman.orderman.exceptions import InvalidTransition
        from shopman.orderman.models import Order

        from shopman.backstage.projections.order_return import return_block_reason, return_revision
        from shopman.shop.handlers.returns import ReturnService
        from shopman.shop.services.operator_orders import OrderStateConflict

        order, err = self._get_order(ref)
        if err:
            return err
        reason = str(request.data.get("reason") or "").strip()
        if not reason:
            problem = "Escreva o motivo da devolução."
            return Response({"detail": problem, "field": "reason", "errors": {"reason": [problem]}}, status=400)
        raw_items = request.data.get("items")
        items: list[dict] = []
        for raw in raw_items if isinstance(raw_items, list) else []:
            if not isinstance(raw, dict):
                continue
            line_id = str(raw.get("line_id") or "").strip()
            try:
                qty = Decimal(str(raw.get("qty") or "0"))
            except (ArithmeticError, ValueError):
                qty = Decimal("0")
            if line_id and qty > 0:
                items.append({"line_id": line_id, "qty": format(qty.normalize(), "f")})
        if not items:
            problem = "Escolha ao menos um item e quanto dele volta."
            return Response({"detail": problem, "field": "items", "errors": {"items": [problem]}}, status=400)
        prepared: dict = {}

        def prepare():
            blocked = return_block_reason(order)
            if blocked:
                return Response({"detail": blocked, "error": {"code": "return_not_allowed"}}, status=409)
            try:
                prepared["approver"] = pos_tabs_service.validate_manager_override(
                    request.data.get("manager_approval"),
                    operator_username=_username(request),
                    action="order_return",
                    message="Devolução pede a autorização de um gerente.",
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)

        def execute(base):
            with transaction.atomic():
                locked = Order.objects.select_for_update().get(pk=order.pk)
                if return_revision(locked) != base:
                    raise OrderStateConflict("O pedido mudou depois que você abriu a devolução. Confira e tente de novo.")
                blocked = return_block_reason(locked)
                if blocked:
                    raise OrderConflict(blocked)
                try:
                    result = ReturnService.initiate_return(
                        locked, items, reason, _actor(request),
                        approved_by=prepared["approver"].get_username(),
                    )
                except InvalidTransition as exc:
                    raise OrderConflict(str(exc)) from exc
                if not result.success:
                    raise OrderError(result.error or "Não foi possível registrar a devolução.")
            return {"refund_total_q": result.refund_total_q, "return_type": result.return_type}

        # A assinatura é conferida e descartada: nunca entra na impressão digital da intenção.
        return self._context_response(
            request, order, "return", {"items": items, "reason": reason}, execute, prepare=prepare,
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="No-show preview: what goes back on sale, what is lost and where the money goes",
        responses={200: OpenApiResponse(description="No-show preview.")},
    ),
)
class OrderNoShowPreviewView(OperationalObservationMixin, APIView):
    """A prévia do "Não retirado" (WP-G11): o destino de cada linha, quanto volta ao
    cliente e por onde, quanto fica com a loja, o texto que o cliente vai ler e a ação
    com a base que o comando confere."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        from shopman.backstage.projections.order_no_show import build_order_no_show

        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        return Response(build_order_no_show(order, user=request.user))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Close a ready pickup order the customer never collected (manager's PIN)",
        responses={200: OpenApiResponse(description="Order closed as not picked up.")},
    ),
)
class OrderNoShowView(_OrderActionBase):
    """Encerrar como não retirado (WP-G11): o dinheiro segue o produto.

    ``POST {base_revision, expected_actor_id, manager_approval}``. Sempre com o PIN de
    um Gerente escolhido da lista (ou o crachá): o gesto decide dinheiro do cliente e
    perda de estoque. Não há corpo a escolher: o destino de cada linha é do servidor
    (``no_show.decide_destiny``), e a base confere que o Gerente assinou o que a prévia
    mostrou. O comando é ``no_show.mark_not_picked_up``; estoque, estorno e aviso saem
    do cancelamento de sempre, lendo ``order.data["no_show"]``.
    """

    intention_operation = "no-show"

    def post(self, request, ref: str):
        from shopman.shop.services import no_show
        from shopman.shop.services.operator_orders import OrderStateConflict

        order, err = self._get_order(ref)
        if err:
            return err
        prepared: dict = {}

        def prepare():
            blocked = no_show.block_reason(order)
            if blocked:
                return Response({"detail": blocked, "error": {"code": "no_show_not_allowed"}}, status=409)
            try:
                prepared["approver"] = pos_tabs_service.validate_manager_override(
                    request.data.get("manager_approval"),
                    operator_username=_username(request),
                    action="order_no_show",
                    message="Não retirado pede a autorização de um gerente.",
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)

        def execute(base):
            try:
                block = no_show.mark_not_picked_up(
                    order,
                    actor=_actor(request),
                    approved_by=prepared["approver"].get_username(),
                    expected_revision=base,
                )
            except no_show.NoShowStale as exc:
                raise OrderStateConflict(str(exc)) from exc
            except no_show.NoShowRefused as exc:
                raise OrderConflict(str(exc)) from exc
            return {"refund_q": block["refund_q"], "retained_q": block["retained_q"]}

        # A assinatura é conferida e descartada: nunca entra na impressão digital da intenção.
        return self._context_response(request, order, "no-show", {}, execute, prepare=prepare)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Ask the gateway again for a refund that failed (manager's PIN)",
        responses={200: OpenApiResponse(description="Attempt recorded; `refund.outcome` says whether the money went back.")},
    ),
)
class OrderRefundRetryView(_OrderActionBase):
    """Tentar o estorno de novo (WP-G13, decisão 3 do dono, 17/11/2026).

    ``POST {base_revision, expected_actor_id, manager_approval}``. Só existe para o
    pedido em "Estorno não saiu": o cancelado e, desde a #2727, a devolução, a
    encomenda editada que ficou mais barata e o pagamento que chegou depois do
    balcão (``refund_retry.plan``); em qualquer outro estado, 409 com a frase do motivo. Sempre com o PIN de um Gerente escolhido da
    lista (ou o crachá), a mesma assinatura do cancelamento de pedido pago. O valor
    e as cobranças são do servidor (``refund_retry.plan``); a tela não escolhe nada.

    A chave da intenção (``Idempotency-Key``) é a chave DA TENTATIVA: repetir a
    mesma devolve o mesmo recibo sem falar com o gateway de novo, e uma tentativa
    nova, depois de outra recusada, leva outra chave ao gateway.

    A resposta é 200 também quando o gateway recusa: a tentativa FOI gravada (o
    evento ``payment.refund_retry`` do pedido, com quem tentou e quem autorizou), e
    ``refund`` diz o que houve: ``{outcome, amount_q, refunded_q, message}``, com
    ``outcome`` em ``refunded`` · ``refused`` · ``unconfirmed`` · ``unrecorded`` e
    ``message`` com o que o gateway respondeu.
    """

    intention_operation = "refund-retry"

    def post(self, request, ref: str):
        from shopman.backstage.services import refund_retry
        from shopman.shop.services.operator_orders import OrderStateConflict

        order, err = self._get_order(ref)
        if err:
            return err
        attempt_key = str(request.headers.get("Idempotency-Key") or request.data.get("idempotency_key") or "").strip()
        prepared: dict = {}

        def prepare():
            blocked = refund_retry.plan(order).block_reason
            if blocked:
                return Response({"detail": blocked, "error": {"code": "refund_retry_not_allowed"}}, status=409)
            try:
                prepared["approver"] = pos_tabs_service.validate_manager_override(
                    request.data.get("manager_approval"),
                    operator_username=_username(request),
                    action="order_refund_retry",
                    message="Tentar o estorno de novo pede a autorização de um gerente.",
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)

        def execute(base):
            try:
                result = refund_retry.retry(
                    order,
                    actor=_actor(request),
                    approved_by=prepared["approver"].get_username(),
                    attempt_key=attempt_key,
                    expected_revision=base,
                )
            except refund_retry.RefundRetryStale as exc:
                raise OrderStateConflict(str(exc)) from exc
            except refund_retry.RefundRetryRefused as exc:
                raise OrderConflict(str(exc)) from exc
            return {"refund": result}

        # A assinatura é conferida e descartada: nunca entra na impressão digital da intenção.
        return self._context_response(request, order, "refund-retry", {}, execute, prepare=prepare)


#: Estornar UM pedido: a exceção financeira do Gerente (#2727, item 5). Pede quem
#: opera o Gestor E a permissão dedicada; ``payman.*`` nunca entra aqui.
_ORDER_REFUND_PERMISSIONS = ("shop.manage_orders", "backstage.refund_single_order")


class OrderRefundPreviewView(OperationalObservationMixin, APIView):
    """O que o diálogo "Estornar" mostra: o valor pago naquela cobrança, o que já
    voltou, o que ainda pode voltar e a ação com a base. Valores de UMA cobrança;
    com mais de uma no pedido, cada uma com o valor dela, para a escolha
    (``?intent=<ref>`` lê a escolhida). Nenhuma soma (``order_refund.preview``)."""

    permission_classes = [HasBackstagePermission]
    required_permission = _ORDER_REFUND_PERMISSIONS

    def get(self, request, ref: str):
        from shopman.backstage.services import order_refund

        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        intent_ref = str(request.query_params.get("intent") or "").strip()
        return Response(order_refund.preview(order, user=request.user, intent_ref=intent_ref))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Refund one order's online charge (full or partial), from the order detail",
        responses={200: OpenApiResponse(description="Attempt recorded; `refund.outcome` says whether the money went back.")},
    ),
)
class OrderRefundView(_OrderActionBase):
    """Estornar UM pedido no Gestor (#2727, item 5; dono, 21/11/2026).

    ``POST {base_revision, expected_actor_id, intent_ref?, amount_q?, confirm: true}``.
    ``intent_ref`` é a cobrança escolhida, quando o pedido tem mais de uma (#3134). Só com
    ``backstage.refund_single_order``: o Gerente estorna partindo do pedido e vê só o
    valor daquela cobrança, sem ``payman.view_paymentintent`` (o Admin de cobranças
    lista, e listar é proibido a ele). ``amount_q`` em centavos, até o disponível; sem
    ele, o disponível inteiro. ``confirm`` é a segunda confirmação, a mesma marca do
    diálogo do Admin: sem ela, nada é estornado.

    O dinheiro sai por ``payment.refund_intent_at_gateway``, o mesmo caminho do
    estorno do Admin (``order_refund.refund``). A chave da intenção
    (``Idempotency-Key``) é a chave da tentativa: repetir a mesma devolve o mesmo
    recibo sem falar com o gateway de novo.

    A resposta é 200 também quando o gateway recusa: a tentativa FOI gravada (o
    evento ``payment.order_refund``), e ``refund`` diz o que houve:
    ``{outcome, amount_q, refunded_q, available_q, message}``, só desta cobrança.
    """

    required_permission = _ORDER_REFUND_PERMISSIONS
    intention_operation = "refund"

    def post(self, request, ref: str):
        from shopman.backstage.services import order_refund
        from shopman.shop.services.operator_orders import OrderStateConflict

        order, err = self._get_order(ref)
        if err:
            return err
        attempt_key = str(request.headers.get("Idempotency-Key") or request.data.get("idempotency_key") or "").strip()
        if request.data.get("confirm") is not True:
            return Response(
                {"detail": order_refund.CONFIRM_REQUIRED, "field": "confirm",
                 "errors": {"confirm": [order_refund.CONFIRM_REQUIRED]}},
                status=400,
            )
        intent_ref = str(request.data.get("intent_ref") or "").strip()
        try:
            amount_q = order_refund.parse_amount_q(request.data.get("amount_q"))
        except order_refund.OrderRefundRefused as exc:
            return Response({"detail": str(exc), "field": "amount_q", "errors": {"amount_q": [str(exc)]}}, status=400)

        def execute(base):
            try:
                result = order_refund.refund(
                    order, actor=_actor(request), amount_q=amount_q, attempt_key=attempt_key,
                    expected_revision=base, intent_ref=intent_ref,
                )
            except order_refund.OrderRefundStale as exc:
                raise OrderStateConflict(str(exc)) from exc
            except order_refund.OrderRefundRefused as exc:
                raise OrderConflict(str(exc)) from exc
            return {"refund": result}

        # Sem a leitura do pedido na resposta (``_context_response``): o que volta é só o
        # recibo desta cobrança, e a tela relê o pedido pelo caminho de sempre.
        return _intention_response(
            request, operation="refund", resource=order.ref, inputs={"amount_q": amount_q}, execute=execute,
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Register payment collected at pickup or delivery in the operator's open shift",
        responses={200: OpenApiResponse(description="Payment registered.")},
    ),
)
class OrderSettleDeliveryCashView(_OrderActionBase):
    intention_operation = "settle-delivery-cash"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        change_back = request.data.get("change_back")
        equipment_back = request.data.get("equipment_back", False)
        if not isinstance(equipment_back, bool):
            return Response({"detail": "Informe a devolução da maquininha como verdadeiro ou falso."}, status=400)
        # Como o cliente pagou de fato, quando não foi como combinou. Sem isto, vale o combinado.
        tenders = request.data.get("tenders")
        if tenders is not None and not isinstance(tenders, list):
            problem = "Forma de pagamento inválida."
            return Response({"detail": problem, "field": "tenders", "errors": {"tenders": [problem]}}, status=400)
        amount = str(request.data.get("amount", ""))
        change = None if change_back is None else str(change_back)
        inputs = {"amount": amount, "change_back": change, "equipment_back": equipment_back}
        if tenders is not None:
            inputs["tenders"] = tenders

        def execute(base):
            amount_q = orders_service.settle_delivery_cash(order, operator=request.user,
                amount_raw=amount, actor=_actor(request), change_back_raw=change,
                equipment_back=equipment_back, expected_revision=base, tenders=tenders)
            return {"amount_q": amount_q}

        return self._context_response(request, order, "settle-delivery-cash", inputs, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Undo a handoff (deliver/dispatch) still inside its undo window",
        responses={200: OpenApiResponse(description="Handoff undone."), 409: OpenApiResponse(description="Window closed or order changed.")},
    ),
)
class OrderUndoHandoffView(_OrderActionBase):
    intention_operation = "undo-handoff"
    # Desfazer a saída é de quem expede também (era da Saída da Cozinha).
    permission_classes = [HasOrderBoardAccess]

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        token = str(request.data.get("token") or "")

        def execute(base):
            orders_service.undo_handoff(order, token=token, actor=_actor(request))

        return self._context_response(request, order, "undo-handoff", {"token": token}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Undo an automatic ready (kitchen concluded) inside its undo window",
        responses={200: OpenApiResponse(description="Back to preparing."), 409: OpenApiResponse(description="Window closed or order changed.")},
    ),
)
class OrderUndoReadyView(_OrderActionBase):
    intention_operation = "undo-ready"
    # O pronto automático desfeito reabre o ticket: o mesmo que o recall da
    # Cozinha, que quem expede já fazia.
    permission_classes = [HasOrderBoardAccess]

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        token = str(request.data.get("token") or "")

        def execute(base):
            orders_service.undo_auto_ready(order, token=token, actor=_actor(request), expected_revision=base)

        return self._context_response(request, order, "undo-ready", {"token": token}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Courier returned the equipment (card machine) taken at dispatch",
        responses={200: OpenApiResponse(description="Equipment marked as returned.")},
    ),
)
class OrderEquipmentBackView(_OrderActionBase):
    intention_operation = "equipment-back"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def execute(base):
            custody = orders_service.mark_equipment_returned(order, actor=_actor(request), expected_revision=base)
            return {"equipment": list(custody.equipment), "back_at": custody.back_at}

        return self._context_response(request, order, "equipment-back", {}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Courier came back: close the whole trip (delivery, cash, change and card machine)",
        responses={200: OpenApiResponse(description="Trip closed.")},
    ),
)
class OrderCourierBackView(_OrderActionBase):
    intention_operation = "courier-back"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def execute(base):
            return {"closed": orders_service.courier_returned(order, actor=_actor(request), expected_revision=base)}

        return self._context_response(request, order, "courier-back", {}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Requeue fiscal (NFC-e) emission for an order",
        responses={200: OpenApiResponse(description="Fiscal emission requeued.")},
    ),
)
class OrderRequeueFiscalView(_OrderActionBase):
    intention_operation = "requeue-fiscal"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def execute(base):
            directive = orders_service.requeue_fiscal_emission(order, actor=_actor(request), expected_revision=base)
            return {"effect_status": "queued", "directive_id": directive.pk}

        return self._context_response(request, order, "requeue-fiscal", {}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Send the order acceptance (confirm) to iFood again, when it did not reach iFood",
        responses={
            200: OpenApiResponse(description="The acceptance is queued to go out now."),
            400: OpenApiResponse(description="Refused: {detail}: iFood already has it, or nothing to retry."),
            409: OpenApiResponse(description="The acceptance state changed since it was read."),
        },
    ),
)
class OrderIFoodAcceptRetryView(_OrderActionBase):
    """Tentar de novo: o aceite que não chegou ao iFood (P1-3) — ``ifood_accept_sync.retry``."""

    intention_operation = "ifood-accept-retry"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def execute(base):
            from shopman.shop.services import ifood_accept_sync

            try:
                directive = ifood_accept_sync.retry(order, actor=_actor(request), expected_revision=base)
            except ifood_accept_sync.AcceptRetryStale as exc:
                raise OrderConflict(str(exc)) from exc
            except ifood_accept_sync.AcceptRetryRefused as exc:
                raise OrderError(str(exc)) from exc
            return {"effect_status": "queued", "directive_id": directive.pk}

        return self._context_response(request, order, "ifood-accept-retry", {}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Reschedule the agreed date/window of an order (moves alarm, reminder, stock and production)",
        responses={
            200: OpenApiResponse(description="Order rescheduled (or already on that date/window)."),
            400: OpenApiResponse(description="Refused: {detail, field, errors} — date/slot rule, no stock, already in preparation."),
            409: OpenApiResponse(description="The order changed since it was read."),
        },
    ),
)
class OrderRescheduleView(_OrderActionBase):
    """Trocar a data combinada da encomenda — ``shop.services.reschedule``."""

    intention_operation = "reschedule"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        day = str(request.data.get("date") or "").strip()
        slot = str(request.data.get("slot") or "").strip()
        reason = str(request.data.get("reason") or "").strip()
        if not day:
            return Response({"detail": "Escolha a nova data.", "field": "date", "errors": {"date": ["Escolha a nova data."]}}, status=400)
        if len(reason) > 500:
            return Response({"detail": "Motivo longo demais (máximo 500 caracteres).", "field": "reason",
                "errors": {"reason": ["Motivo longo demais (máximo 500 caracteres)."]}}, status=400)

        def execute(base):
            result = orders_service.reschedule_order(order, date=day, slot=slot, reason=reason,
                actor=_actor(request), expected_revision=base)
            return {"changed": result.changed, "from_date": result.from_date, "from_slot": result.from_slot,
                "to_date": result.to_date, "to_slot": result.to_slot, "activated_now": result.activated_now}

        return self._context_response(request, order, "reschedule", {"date": day, "slot": slot, "reason": reason}, execute)


def _order_edit_inputs(request) -> tuple[dict | None, Response | None]:
    """O corpo da edição: só o que veio muda; o que não veio fica como está."""
    data = request.data
    inputs: dict = {"lines": None, "notes": None, "fulfillment": None, "schedule": None}
    if "items" in data:
        if not isinstance(data.get("items"), list):
            return None, Response({"detail": "Lista de itens inválida.", "field": "items",
                "errors": {"items": ["Lista de itens inválida."]}}, status=400)
        inputs["lines"] = data.get("items")
    if "notes" in data:
        if data.get("notes") is not None and not isinstance(data.get("notes"), str):
            return None, Response({"detail": "Observação inválida.", "field": "notes",
                "errors": {"notes": ["Observação inválida."]}}, status=400)
        inputs["notes"] = data.get("notes") or ""
    if data.get("fulfillment") is not None:
        if not isinstance(data.get("fulfillment"), dict):
            return None, Response({"detail": "Recebimento inválido.", "field": "fulfillment",
                "errors": {"fulfillment": ["Recebimento inválido."]}}, status=400)
        inputs["fulfillment"] = data.get("fulfillment")
    if "date" in data or "slot" in data:
        inputs["schedule"] = {"date": data.get("date"), "slot": data.get("slot")}
    return inputs, None


def _order_edit_preview_data(order, result) -> dict:
    """A prévia no formato da tela: novo total, diferença e o que acontece com ela."""
    new_lines = set(result.new_line_ids)
    return {
        "changed": result.changed,
        "items_changed": result.items_changed,
        "items": [
            {
                "line_id": item["line_id"],
                "sku": item["sku"],
                "name": item["name"],
                "qty": item["qty"],
                "unit_price_q": item["unit_price_q"],
                "line_total_q": item["line_total_q"],
                "is_new": item["line_id"] in new_lines,
                "is_delivery_fee": (item.get("meta") or {}).get("type") == "delivery_fee",
            }
            for item in result.items
        ],
        "previous_total_q": result.previous_total_q,
        "total_q": result.total_q,
        "difference_q": result.difference_q,
        "diff": result.diff,
        "notes": {"before": result.notes_before, "after": result.notes_after, "changed": result.notes_changed},
        "fulfillment": {
            "before": result.fulfillment_before,
            "after": result.fulfillment_after,
            "changed": result.fulfillment_changed,
            "delivery_address": result.delivery_address_after,
            "delivery_fee_before_q": result.delivery_fee_before_q,
            "delivery_fee_after_q": result.delivery_fee_after_q,
        },
        "schedule": {"changed": result.schedule_changed, "date": result.date_after, "slot": result.slot_after},
        "settlement": {
            "kind": result.settlement.kind,
            "amount_q": result.settlement.amount_q,
            "method": result.settlement.method,
        },
        "balance_before_q": result.balance_before_q,
        "balance_after_q": result.balance_after_q,
        "requires_manager_approval": result.requires_manager_approval,
        "customer_note": result.customer_note,
    }


def _customer_notice_inputs(request) -> tuple[dict | None, Response | None]:
    """A escolha do "Avisar o cliente": o aviso, a hora nova ou o que vai faltar."""
    data = request.data
    kind = str(data.get("kind") or "").strip()
    eta = str(data.get("eta") or "").strip()
    raw_lines = data.get("lines") or []
    if not isinstance(raw_lines, list) or len(raw_lines) > 100 or len(eta) > 64:
        message = "A escolha dos itens veio num formato que a tela não manda."
        return None, Response({"detail": message, "field": "lines", "errors": {"lines": [message]}}, status=400)
    lines = []
    for entry in raw_lines:
        if not isinstance(entry, dict):
            message = "A escolha dos itens veio num formato que a tela não manda."
            return None, Response({"detail": message, "field": "lines", "errors": {"lines": [message]}}, status=400)
        lines.append({"line_id": str(entry.get("line_id") or "")[:64], "qty": str(entry.get("qty") or "")[:32]})
    return {"kind": kind, "eta": eta, "lines": lines}, None


def _customer_notice_refusal(exc: OrderError) -> Response:
    code = getattr(exc, "code", "")
    field = getattr(exc, "field", "")
    body = {"detail": str(exc), "code": code, "error": {"code": code, "message": str(exc)}}
    if field:
        body.update({"field": field, "errors": {field: [str(exc)]}})
    return Response(body, status=400)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="The three 'tell the customer' notices of an order: what each needs and why one is closed",
        responses={200: OpenApiResponse(description="Options and the base_revision the send must carry.")},
    ),
    post=extend_schema(
        tags=["backstage"],
        summary="Preview a 'tell the customer' notice: the message as the customer reads it",
        responses={
            200: OpenApiResponse(description="Preview: nothing is written or sent."),
            400: OpenApiResponse(description="Refused: {detail, field, errors, code}."),
        },
    ),
)
class OrderCustomerNoticePreviewView(APIView):
    """O "Avisar o cliente" antes de enviar (WP-G07): as escolhas e a mensagem pronta."""

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        options = orders_service.customer_notice_options(order)
        # O que o envio exige, no formato das outras ações do Gestor (``payload_schema``).
        return Response({
            "ref": order.ref,
            "notices": options["notices"],
            "payload_schema": {"base_revision": options["base_revision"], "expected_actor_id": request.user.pk},
        })

    def post(self, request, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        inputs, err = _customer_notice_inputs(request)
        if err:
            return err
        try:
            preview = orders_service.preview_customer_notice(order, **inputs)
        except OrderError as exc:
            return _customer_notice_refusal(exc)
        return Response({"ok": True, "ref": order.ref, **preview})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Send a 'tell the customer' notice (delayed, item missing, reschedule) through the notification chain",
        responses={
            200: OpenApiResponse(description="Notice queued; the receipt shows on the order."),
            400: OpenApiResponse(description="Refused: {detail, field, errors, code}."),
            409: OpenApiResponse(description="The order changed, or the previous notice is still going out / too recent."),
        },
    ),
)
class OrderCustomerNoticeView(_OrderActionBase):
    """Avisar o cliente com um toque, pela API (WP-G07; decisão 4 do dono, 17/11/2026)."""

    intention_operation = "customer-notice"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        inputs, err = _customer_notice_inputs(request)
        if err:
            return err

        def execute(base):
            directive, message = orders_service.notify_customer(order, expected_revision=base, **inputs)
            return {"detail": "Aviso na fila de envio.", "effect_status": "queued", "directive_id": directive.pk,
                "kind": inputs["kind"], "message": message}

        return self._context_response(request, order, "customer-notice", inputs, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Preview an order edit (items, notes, receiving, date): new total, difference and what happens to it",
        responses={
            200: OpenApiResponse(description="Preview — nothing is written."),
            400: OpenApiResponse(description="Refused: {detail, field, errors, code}."),
        },
    ),
)
class OrderEditPreviewView(APIView):
    """A prévia de ``OrderEditView``: o que muda, o total novo e o destino da diferença.

    Mesmo corpo da edição, nada gravado. Devolve também a ``base_revision``
    que a gravação deve mandar (a revisão ``edit`` do pedido lido agora).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        order = orders_service.find_order(ref)
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        inputs, err = _order_edit_inputs(request)
        if err:
            return err
        try:
            result = orders_service.preview_order_edit(order, **inputs)
        except OrderError as exc:
            code = getattr(exc, "code", "")
            field = getattr(exc, "field", "")
            body = {"detail": str(exc), "code": code, "error": {"code": code, "message": str(exc)}}
            if field:
                body.update({"field": field, "errors": {field: [str(exc)]}})
            return Response(body, status=400)
        return Response({
            "ok": True,
            "ref": order.ref,
            "base_revision": operator_orders.operational_revision(order, field="edit"),
            "preview": _order_edit_preview_data(order, result),
        })


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Edit an order in place: final item list, notes, receiving and date — the difference goes back by the same payment method",
        responses={
            200: OpenApiResponse(description="Order edited (or nothing to change)."),
            400: OpenApiResponse(description="Refused: {detail, field, errors, code} — nothing changed."),
            409: OpenApiResponse(description="The order changed since it was read."),
        },
    ),
)
class OrderEditView(_OrderActionBase):
    """Editar a encomenda no próprio pedido — ``shop.services.order_edit``.

    ``POST {items?, notes?, fulfillment?, date?, slot?, manager_approval?,
    base_revision, expected_actor_id, idempotency_key}``. ``base_revision`` é a
    revisão ``edit`` (da prévia ou do detalhe). Redução com dinheiro recebido
    exige o PIN de um gerente (a régua do cancelamento de pedido pago): sem ele,
    ``manager_approval_required``.
    """

    intention_operation = "edit"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        inputs, err = _order_edit_inputs(request)
        if err:
            return err
        return _order_edit_response(self, request, order, inputs)


def _order_edit_response(view, request, order, inputs, *, intention_inputs=None, before_edit=None):
    """Grava a edição da encomenda pelo protocolo de intenção: a mesma porta do Gestor e do PDV.

    ``inputs`` é o corpo da edição (``lines``, ``notes``, ``fulfillment``,
    ``schedule``). ``intention_inputs`` é o que identifica o gesto (padrão:
    ``inputs``). ``before_edit`` roda dentro da gravação, antes de editar, e
    recusa levantando ``OrderEditError`` (a troca do PDV relê ali as
    alternativas). O gerente assina quando a prévia diz que a encomenda paga
    ficou mais barata.
    """
    prepared: dict = {}

    def prepare():
        try:
            result = orders_service.preview_order_edit(order, **inputs)
        except OrderError:
            # silêncio-deliberado: a recusa sai no dialeto da gravação, logo abaixo
            return None  # a recusa sai no dialeto da gravação, logo abaixo
        if not result.requires_manager_approval:
            return None
        try:
            prepared["approver"] = pos_tabs_service.validate_manager_override(
                request.data.get("manager_approval"),
                operator_username=_username(request),
                action="order_edit_refund",
                message="A encomenda paga ficou mais barata: um gerente precisa autorizar a devolução.",
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        return None

    def execute(base):
        if before_edit is not None:
            before_edit()
        result = orders_service.edit_order(
            order, **inputs, actor=_actor(request), approved_by=prepared.get("approver"),
            expected_revision=base,
        )
        return {
            "changed": result.plan.changed,
            "revision": result.revision,
            "preview": _order_edit_preview_data(order, result.plan),
        }

    return view._context_response(
        request, order, view.intention_operation, inputs if intention_inputs is None else intention_inputs,
        execute, prepare=prepare,
    )


def _resend_payment_link_response(order) -> Response:
    """Reenvia o aviso do link e responde no dialeto da casa.

    Uma função para as duas portas (PDV e gestor): a regra mora no service, a
    recusa sai como ``{detail, error: {code, message}}`` — ``detail`` para quem
    só lê o canônico, ``error.code`` para a tela distinguir "venceu" de
    "cedo demais" sem casar a frase em português.
    """
    try:
        notification_service.resend_payment_link(order)
    except notification_service.NotificationResendRefused as exc:
        return Response(
            {"detail": exc.message, "error": {"code": exc.code, "message": exc.message}},
            status=exc.status,
        )
    return Response(
        {
            "ok": True,
            "ref": order.ref,
            "detail": "Reenvio do link solicitado.",
            "payment_link_notice": payment_link_notice(order),
            "payment_delivery": build_pos_payment_delivery(order),
        }
    )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Resend the payment-link notice to the customer",
        responses={
            200: OpenApiResponse(description="Notice queued again."),
            409: OpenApiResponse(description="Refused: no link, cancelled, paid, expired, pending or too soon."),
        },
    ),
)
class OrderResendPaymentLinkView(_OrderActionBase):
    """O cliente disse não chegou: reenviar a mesma URL mediante recibo local."""
    intention_operation = "resend-payment-link"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def execute(base):
            directive = notification_service.resend_payment_link(order, expected_revision=base)
            return {"detail": "Reenvio do link solicitado.", "effect_status": "queued", "directive_id": directive.pk,
                "payment_link_notice": payment_link_notice(order)}

        return self._context_response(request, order, "resend-payment-link", {}, execute)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Datas e janelas combináveis para o pedido (agendamento do PDV)",
        responses={200: OpenApiResponse(description="Available dates and readiness-annotated windows.")},
    ),
)
class POSDeliveryFeeView(APIView):
    """A taxa de entrega na tela de venda, antes do pagamento (#2402).

    ``POST {delivery_address_structured, delivery_address, merchandise_q,
    customer_ref}``. Responde os mesmos campos de taxa da review, para o
    Recebimento mostrar o número que a loja calcula, em vez de "calculada no
    pagamento". A geocodificação de quem chega sem coordenada é por endereço e
    fica em cache, então perguntar de novo quando a venda muda não sai caro.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        body = request.data or {}
        address = body.get("delivery_address_structured")
        try:
            merchandise_q = max(0, int(body.get("merchandise_q") or 0))
        except (TypeError, ValueError):
            frase = "O valor dos produtos chegou ilegível."
            return Response(
                {"detail": frase, "field": "merchandise_q", "errors": {"merchandise_q": [frase]}},
                status=400,
            )
        delivery = pos_tabs_service.resolve_delivery_fee(
            address_structured=address if isinstance(address, dict) else {},
            address_text=str(body.get("delivery_address") or ""),
            merchandise_q=merchandise_q,
            channel_ref=POS_CHANNEL_REF,
            customer_ref=str(body.get("customer_ref") or "").strip(),
        )
        return Response({"ok": True, **_delivery_fee_quote_payload(delivery)})


def _delivery_fee_quote_payload(delivery) -> dict:
    """Os campos de taxa da review (``_pos_sale_review_payload``), para a mesma tela ler."""
    waiver = delivery.waiver
    waiver_review = None
    if waiver is not None and delivery.source not in ("manual", "blocked"):
        waiver_review = {
            "reason": waiver.reason,
            "promotion_name": waiver.promotion_name,
            "threshold_q": waiver.threshold_q,
            "base_fee_q": waiver.base_fee_q,
            "group_name": waiver.group_name,
        }
    return {
        "delivery_fee_q": delivery.fee_q,
        "delivery_fee_source": delivery.source,
        "delivery_distance_km": delivery.distance_km,
        "delivery_fee_waiver": _delivery_fee_waiver_payload(waiver_review),
    }


class POSScheduleView(APIView):
    """As datas e janelas combináveis — perguntado na ABERTURA, não no pagamento.

    ``GET ?date=YYYY-MM-DD&skus=BF,CR``. Os SKUs vêm porque a janela oferecível
    depende do que está no carrinho: prometer 09:00 com uma baguete de tradição
    dentro é quebra de contrato com quem aparece às 9h.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request):
        from shopman.backstage.projections.pos import build_pos_schedule

        skus = [sku for raw in str(request.GET.get("skus") or "").split(",") if (sku := raw.strip())]
        return Response(
            {
                "ok": True,
                **build_pos_schedule(delivery_date=str(request.GET.get("date") or "").strip(), skus=skus),
            }
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Recent POS sales with fiscal state (print/resend/requeue home)",
        responses={200: OpenApiResponse(description="Recent sales list.")},
    ),
)
class POSRecentSalesView(APIView):
    """Últimas vendas do balcão — a casa da DANFE depois que a tela da venda passou.

    ``GET ?before=<position>`` traz a página seguinte à venda daquela posição.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request):
        from shopman.backstage.projections.pos import build_pos_recent_sales, parse_recent_sale_position

        before = str(request.GET.get("before") or "").strip()
        try:
            if before:
                parse_recent_sale_position(before)
        except ValueError:
            detail = "Não deu para achar esse ponto da lista. Atualize as últimas vendas."
            return Response({"detail": detail, "field": "before", "errors": {"before": [detail]}}, status=400)
        return Response({"ok": True, **build_pos_recent_sales(actor_id=request.user.pk, before=before)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="POS preorders: every order with pickup/delivery by committed date",
        responses={200: OpenApiResponse(description="Preorders grouped by committed date.")},
    ),
)
class POSPreorderListView(APIView):
    """A seção Encomendas do PDV por período: o modo Dia e o modo Semana.

    ``GET ?week=2026-W40`` — a semana ISO, de segunda a domingo. Ou
    ``?date_from=&date_to=`` na régua canônica da casa
    (``order_ticket.parse_period``: padrão hoje + 6, ilegível cai no padrão,
    invertido é trocado) com o teto de ``preorders.MAX_SPAN_DAYS``. O corte e o
    saldo moram em ``projections.preorders``; a busca tem rota própria
    (``pos/preorders/search/``), porque não tem período.

    Duas permissões: a do balcão (é tela do PDV) e a do pedido (o documento é
    do pedido, como na Via Pedido — o grupo Caixa tem as duas).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def get(self, request):
        from dataclasses import asdict

        from shopman.backstage.projections import preorders

        date_from, date_to = preorders.parse_range(
            request.GET.get("date_from"), request.GET.get("date_to"), week=request.GET.get("week"),
        )
        projection = preorders.build_preorder_list(
            date_from=date_from,
            date_to=date_to,
            show_money_sums=can_audit_cash(request.user),
        )
        return Response({"ok": True, **asdict(projection)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="POS preorder search: open preorders of any date, completed ones on request",
        responses={200: OpenApiResponse(description="Open and (optionally) completed preorders matching the query.")},
    ),
)
class POSPreorderSearchView(APIView):
    """"Cliente veio buscar": ``GET ?q=&include_completed=1``.

    Sem período: em aberto de qualquer data; com ``include_completed``, também
    as concluídas dos últimos ``preorders.COMPLETED_SEARCH_DAYS`` dias, numa
    seção à parte. Mesmas permissões da lista.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def get(self, request):
        from dataclasses import asdict

        from shopman.backstage.projections import preorders

        projection = preorders.build_preorder_search(
            str(request.GET.get("q") or ""),
            include_completed=str(request.GET.get("include_completed") or "").lower() in {"1", "true"},
        )
        return Response({"ok": True, **asdict(projection)})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="POS preorder detail — the operator order detail in the counter context",
        responses={200: OpenApiResponse(description="One preorder."), 404: OpenApiResponse(description="Not a preorder.")},
    ),
)
class POSPreorderDetailView(APIView):
    """Uma encomenda — o MESMO detalhe do Gestor, no contexto do balcão.

    O contrato é o de ``OrderDetailView`` (``build_operator_order``, envelope
    ``read_data(order=...)``); o que muda é ``context="pos"``: as ações são as do
    balcão, e os gestos dele vêm em ``order.counter``. A rota é própria porque a
    porta é outra — o balcão (``cashman.operate_pos``) e o corte da seção.

    404 para pedido que não existe E para pedido fora do corte (venda de
    Balcão, cancelado, devolvido): o detalhe da seção não lê qualquer pedido.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def get(self, request, ref: str):
        from shopman.backstage.projections import preorders

        order = preorders.find_preorder(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        # Leitura não produz efeito (A8-1): a pergunta ao gateway é o comando
        # ``POST pos/preorders/<ref>/payment/check/``, que a tela pede ao abrir
        # enquanto ``payment_check_due`` diz que a encomenda deve cartão.
        projection = build_operator_order(order, user=request.user, context="pos")
        return Response(
            read_data(order=projection_data(projection), payment_check_due=_payment_check_due(order))
        )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Swap the missing item of a preorder: the alternatives the batch of the date covers, read now",
        responses={
            200: OpenApiResponse(description="Items to swap (SKUs not in the order are ignored), alternatives and the price difference."),
            404: OpenApiResponse(description="Not a preorder."),
        },
    ),
    post=extend_schema(
        tags=["backstage"],
        summary="Swap the missing item for an alternative, through the preorder edit",
        responses={
            200: OpenApiResponse(description="Swapped."),
            400: OpenApiResponse(description="Refused: {detail, field, errors, code} (the alternative does not fit anymore, the order is not editable). Nothing changed."),
            409: OpenApiResponse(description="The order changed since it was read."),
        },
    ),
)
class POSPreorderSwapView(_OrderActionBase):
    """Trocar o item que falta da encomenda, no balcão (#2765).

    ``GET ?sku=<sku>&sku=<sku>``: os SKUs do endereço que o Gestor abre
    (``?swap=``); o que não é item do pedido é ignorado. Para cada um, as
    alternativas de ``order_promise.alternatives_for`` (a régua do aviso), lidas
    agora, com a prévia da edição (``projections/pos_preorder_swap``).

    ``POST {sku, offer, base_revision, expected_actor_id, idempotency_key,
    manager_approval?}``: relê as alternativas e, se ``offer`` ainda cabe, grava
    pela edição da encomenda (``order_edit``), com a quantidade da linha.
    Mesmo corte e mesma porta do detalhe da encomenda do PDV.
    """

    required_permission = ("cashman.operate_pos", "shop.manage_orders")
    intention_operation = "preorder-swap"

    def get(self, request, ref: str):
        from shopman.backstage.projections import preorders
        from shopman.backstage.projections.pos_preorder_swap import build_preorder_swap

        if request.query_params.get("idempotency_key"):
            return _intention_receipt(request, operation=self.intention_operation, resource=ref)
        order = preorders.find_preorder(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        return Response(projection_data(build_preorder_swap(order, request.query_params.getlist("sku"), user=request.user)))

    def post(self, request, ref: str):
        from shopman.backstage.projections import order_promise, preorders
        from shopman.backstage.projections.pos_preorder_swap import swapped_lines

        order = preorders.find_preorder(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        sku = str(request.data.get("sku") or "").strip()
        offer = str(request.data.get("offer") or "").strip()
        lines = swapped_lines(order, sku, offer) if sku and offer else None
        if lines is None:
            field = "offer" if sku and not offer else "sku"
            message = "Escolha o produto que entra no lugar." if field == "offer" else "Este item não está na encomenda."
            return Response({"detail": message, "field": field, "errors": {field: [message]}}, status=400)
        inputs = {"lines": lines, "notes": None, "fulfillment": None, "schedule": None}

        def still_fits():
            # O lote da data muda entre a leitura e o toque: a troca relê as
            # alternativas pela MESMA régua e recusa o que deixou de caber.
            found = order_promise.alternatives_for(order, sku)
            if found is None:
                raise OrderEditError(
                    "Não deu para conferir agora se a troca ainda cabe. Nada mudou: tente de novo.",
                    code="swap_unverified",
                )
            match = next((option for option in found if option.sku == offer), None)
            if match is None:
                raise OrderEditError(
                    "Este produto não está mais livre para a data da encomenda. Nada mudou: escolha outra alternativa.",
                    code="swap_offer_gone", field="offer",
                )

        return _order_edit_response(
            self, request, order, inputs, intention_inputs={"sku": sku, "offer": offer}, before_edit=still_fits,
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Ask the card gateway now whether this preorder was paid",
        responses={200: OpenApiResponse(description="Checked; `changed` says the payment moved."), 404: OpenApiResponse(description="Not a preorder.")},
    ),
)
class POSPreorderPaymentCheckView(APIView):
    """A mesma pergunta ao gateway que o Gestor faz ao abrir o pedido, no balcão.

    O balcão vai receber o saldo, e o cartão pago cujo webhook se perdeu não pode
    aparecer como "a pagar" justo aqui. A tela do detalhe da encomenda pede este
    comando ao abrir, enquanto o detalhe diz ``payment_check_due``. Mesmo corte
    e mesma porta do detalhe (``POSPreorderDetailView``).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.projections import preorders

        order = preorders.find_preorder(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        return _payment_check_response(order)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="POS preorder hand-over: receive the balance (if any) and deliver at the counter",
        responses={200: OpenApiResponse(description="Delivered."), 409: OpenApiResponse(description="Changed or blocked.")},
    ),
)
class POSPreorderHandOverView(APIView):
    """Receber o saldo e entregar a encomenda no balcão — um gesto, uma transação.

    ``POST {base_revision, tenders?: [{method, amount_q}], cash_tendered_q?,
    client_request_id, terminal_ref?}``. O dinheiro entra no turno ABERTO da
    gaveta DESTA estação (``_terminal_do_pedido``); encomenda já paga só é
    entregue. A régua e a transação moram em
    ``operator_orders.hand_over_at_counter`` (acerto canônico + avanço canônico,
    ``payment_gate`` valendo). Idempotente pela tentativa (``client_request_id``),
    como toda mutação de caixa do PDV.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.cashman.exceptions import CashError
        from shopman.orderman.exceptions import InvalidTransition

        from shopman.shop.services import operator_orders

        order = operator_orders.find_order(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        base = str(request.data.get("base_revision") or "").strip()
        if not base:
            return Response({"detail": "Esta tela está desatualizada. Atualize a encomenda e tente de novo.",
                "error": {"code": "base_revision_required"}}, status=400)
        raw_tenders = request.data.get("tenders")
        if raw_tenders is not None and not isinstance(raw_tenders, list):
            return Response({"detail": "Forma de pagamento inválida.", "field": "tenders"}, status=400)
        raw_tendered = request.data.get("cash_tendered_q")
        try:
            cash_tendered_q = int(raw_tendered) if raw_tendered not in (None, "") else None
        except (TypeError, ValueError):
            return Response({"detail": "Valor recebido inválido.", "field": "cash_tendered_q"}, status=400)

        def executar():
            try:
                terminal_ref = _terminal_do_pedido(request)
                shift = pos_service.current_shift(terminal_ref, strict=True)
                received_q = operator_orders.hand_over_at_counter(
                    order, cash_shift=shift, actor=_actor(request),
                    tenders=raw_tenders, cash_tendered_q=cash_tendered_q, expected_revision=base,
                )
            except operator_orders.OrderStateConflict as exc:
                return Response({"detail": str(exc), "error": {"code": "preorder_changed"}}, status=409)
            except CashError as exc:
                return Response({"detail": exc.message}, status=400)
            except (OperatorRefusal, InvalidTransition) as exc:
                detail = str(getattr(exc, "message", "") or exc)
                return Response({"detail": detail, "error": named_error_payload(exc, code="pos_refused")}, status=400)
            except Exception as exc:
                logger.warning("pos_preorder_hand_over_failed order=%s", order.ref, exc_info=True)
                return _falha_do_caixa(exc, "Não deu para entregar a encomenda.")
            order.refresh_from_db()
            # Onde a NFC-e está depois da entrega (ela nasce na conclusão da
            # retirada): é o que diz ao balcão se há DANFE a esperar e imprimir.
            return Response({"ok": True, "ref": order.ref, "received_q": received_q, "status": order.status,
                "fiscal_state": _fiscal_state(order)})

        def executar_com_takeover():
            # O claim remoto durável abaixo nasce ANTES desta primeira chamada ao
            # provedor. O acerto local conserva seu claim transacional próprio:
            # se o processo cair entre o acerto e o recibo externo, o retry
            # recupera exatamente a resposta já commitada, sem cobrar de novo.
            nonlocal base
            from shopman.shop.services import counter_takeover

            if counter_takeover.pending_digital_method(order):
                try:
                    shift = pos_service.current_shift(_terminal_do_pedido(request), strict=True)
                    revised = operator_orders.take_over_before_hand_over(
                        order, cash_shift=shift, actor=_actor(request), tenders=raw_tenders,
                        expected_revision=base,
                        takeover_attempt_id=str(request.data.get("client_request_id") or "").strip(),
                    )
                except counter_takeover.PaidOnline as exc:
                    return Response({"detail": str(exc), "error": {"code": "preorder_paid_online"}}, status=409)
                except counter_takeover.TakeoverFailed as exc:
                    return Response({"detail": str(exc), "error": {"code": "digital_charge_not_cancelled"}}, status=409)
                except operator_orders.OrderStateConflict as exc:
                    return Response({"detail": str(exc), "error": {"code": "preorder_changed"}}, status=409)
                except CashError as exc:
                    return Response({"detail": exc.message}, status=400)
                except OperatorRefusal as exc:
                    return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=400)
                except Exception:
                    logger.warning("pos_preorder_counter_takeover_failed order=%s", order.ref, exc_info=True)
                    return Response({"detail": counter_takeover.CANCEL_FAILED_MESSAGE,
                        "error": {"code": "digital_charge_not_cancelled"}}, status=409)
                if revised is not None:
                    base = revised
            return _cash_idempotent(request, acao="preorder-hand-over", executar=executar)

        return _cash_remote_idempotent(
            request, acao="preorder-hand-over", executar=executar_com_takeover,
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="POS preorder balance in Pix: the Pix charge (QR) for the balance, without a double charge",
        responses={200: OpenApiResponse(description="Pix charge (QR)."), 409: OpenApiResponse(description="Changed, paid online or charge not cancelled.")},
    ),
)
class POSPreorderCounterPixView(APIView):
    """O saldo da encomenda em Pix no balcão (#2897): o QR, do jeito da venda.

    ``POST {base_revision, terminal_ref?, client_request_id?}`` devolve
    ``{ok, ref, payment}`` com ``payment`` no formato da venda de balcão
    (``pos._pos_payment_response``): QR, copia e cola, prazo. A confirmação é a
    de sempre: o PDV acompanha por ``pos/payment/<ref>/status/`` e, pago, entrega
    pelo ``hand-over``. A régua e a proteção contra cobrança dupla moram em
    ``counter_pix.start``; idempotente (o Pix do balcão ainda pagável volta como
    está).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.shop.services import counter_pix, counter_takeover, operator_orders

        order = operator_orders.find_order(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        base = str(request.data.get("base_revision") or "").strip()
        if not base:
            return Response({"detail": "Esta tela está desatualizada. Atualize a encomenda e tente de novo.",
                "error": {"code": "base_revision_required"}}, status=400)
        terminal_ref = _terminal_do_pedido(request)
        try:
            pos_service.current_shift(terminal_ref, strict=True)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_preorder_counter_pix_no_shift order=%s", order.ref, exc_info=True)
            return _falha_do_caixa(exc, "Abra o caixa para receber o Pix.")
        if operator_orders.operational_revision(order) != base:
            return Response({"detail": "A encomenda mudou. Confira o estado atualizado antes de receber.",
                "error": {"code": "preorder_changed"}}, status=409)
        try:
            payment = counter_pix.start(
                order, actor=_actor(request), terminal_ref=terminal_ref,
                attempt_id=str(request.data.get("client_request_id") or "").strip(),
            )
        except counter_takeover.PaidOnline as exc:
            return Response({"detail": str(exc), "error": {"code": "preorder_paid_online"}}, status=409)
        except counter_takeover.TakeoverFailed as exc:
            return Response({"detail": str(exc), "error": {"code": "digital_charge_not_cancelled"}}, status=409)
        except counter_pix.CounterPixRefused as exc:
            return Response({"detail": str(exc), "error": {"code": "counter_pix_refused"}}, status=400)
        return Response({"ok": True, "ref": order.ref, "payment": payment})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Open (or resume) the virtual tab that edits a preorder in the POS sale screen",
        responses={200: OpenApiResponse(description="Virtual tab + edit context."), 409: OpenApiResponse(description="Not editable.")},
    ),
)
class POSPreorderEditSessionView(APIView):
    """A tela de venda em modo edição: a comanda virtual pré-montada com a encomenda.

    ``POST`` abre (ou retoma, se o pedido não mudou) a sessão de
    ``shop.services.pos_edit_session`` e devolve a comanda no formato de
    sempre (``tab``) mais o contexto da edição (``edit``): o pedido, a revisão
    ``edit`` que a gravação vai conferir, quem está identificado e o
    ``original`` — a encomenda como estava, para a tela mandar só o que mudou.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.projections.pos import build_open_tab
        from shopman.shop.services import operator_orders, pos_edit_session

        order = operator_orders.find_order(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        try:
            session = pos_edit_session.open_edit_session(
                order, channel_ref=POS_CHANNEL_REF, actor=_actor_pos(request), operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=409)
        info = pos_edit_session.edit_info(session)
        return Response({
            "ok": True,
            "tab": build_open_tab(session),
            "edit": {
                "order_ref": order.ref,
                "base_revision": info.get("base_revision", ""),
                "actor_id": request.user.pk,
                "original": pos_edit_session.cart_payload(order),
            },
        })


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Open the sale tab pre-filled with a cancelled preorder (cancel and redo)",
        responses={200: OpenApiResponse(description="Sale tab + redo context."), 409: OpenApiResponse(description="Not redoable.")},
    ),
)
class POSPreorderRedoTabView(APIView):
    """"Cancelar e refazer": a comanda de venda comum pré-montada com a encomenda cancelada.

    ``POST`` abre (ou retoma) a comanda ``Refazer <ref>`` de
    ``shop.services.pos_edit_session.open_redo_tab`` e a devolve no formato de
    sempre (``tab``), com o contexto (``redo``): de qual encomenda ela veio, se
    foi retomada e, quando a data antiga não vale mais, a razão.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = ("cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.projections.pos import build_open_tab
        from shopman.shop.services import operator_orders, pos_edit_session

        order = operator_orders.find_order(ref)
        if order is None:
            return Response({"detail": "Encomenda não encontrada."}, status=404)
        try:
            redo = pos_edit_session.open_redo_tab(
                order, channel_ref=POS_CHANNEL_REF, actor=_actor_pos(request), operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=409)
        except OperatorRefusal as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=400)
        return Response({
            "ok": True,
            "tab": build_open_tab(redo.session),
            "redo": {
                "order_ref": order.ref,
                "resumed": redo.resumed,
                "schedule_dropped": redo.schedule_dropped,
            },
        })


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="DANFE NFC-e bytes (ESC/POS, base64) for the counter agent",
        responses={200: OpenApiResponse(description="DANFE payload.")},
    ),
)
class POSDanfeEscposView(APIView):
    """O servidor compõe a DANFE em bobina; o navegador relaia ao agente do balcão.

    O carimbo "2ª via" é decisão DESTE lado: a primeira composição grava
    ``danfe_printed_at`` em ``Order.data`` e toda composição seguinte sai
    carimbada. Antes a tela chutava por heurística (venda completa + e-mail
    enviado) e errava nos dois sentidos.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        import base64

        from shopman.backstage.services.receipt_escpos import danfe_nfce
        from shopman.shop.views.fiscal_danfe import build_danfe

        doc = build_danfe(ref)
        if doc is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        if not doc.emitted:
            return Response({"detail": "NFC-e ainda não autorizada para este pedido."}, status=409)
        if not doc.source_verified:
            return Response(
                {
                    "detail": doc.source_problem,
                    "danfe_url": doc.danfe_url if doc.status != "cancelada" else "",
                },
                status=409,
            )
        try:
            payload = danfe_nfce(doc)
        except ValueError:
            return Response(
                {
                    "detail": "Não foi possível compor o DANFE para esta bobina. Abra a via no Focus.",
                    "danfe_url": doc.danfe_url,
                },
                status=409,
            )
        reprint = _stamp_first_print(ref, "danfe_printed_at")
        if reprint:
            payload = danfe_nfce(doc, reprint=True)
        from shopman.backstage.services import pos_print_outcome

        # Compor para o balcão é pedir o papel: a tela conta o fim, ou a varredura alerta.
        pos_print_outcome.mark_requested(ref, "danfe")
        return Response(
            {
                "ok": True,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "title": f"danfe:{ref}",
                "reprint": reprint,
            }
        )


def _stamp_first_print(order_ref: str, key: str) -> bool:
    """Registra a primeira composição de um papel e responde "isto é 2ª via?".

    A marca vive em ``Order.data`` (``receipt_printed_at``/``danfe_printed_at``,
    documentadas em docs/reference/data-schemas.md). Marca na COMPOSIÇÃO, não na
    confirmação do papel: o que importa é que um papel daquele pedido já saiu
    para o mundo uma vez — a partir daí, todo seguinte circula como segunda via.

    Por isso toda rota que compõe papel é POST: pedir os bytes é emitir a via, e
    leitura (GET) não carimba nada.
    """
    from django.utils import timezone
    from shopman.orderman.models import Order

    # A trava da linha faz dois toques ao mesmo tempo darem UMA primeira via:
    # o segundo espera o primeiro gravar e lê o carimbo.
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(ref=order_ref).first()
        if order is None:
            return False
        data = order.data or {}
        if data.get(key):
            return True
        data[key] = timezone.now().isoformat()
        order.data = data
        order.save(update_fields=["data", "updated_at"])
    return False


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Report what happened to a counter paper (DANFE or receipt) of a POS sale",
        responses={200: OpenApiResponse(description="Outcome recorded.")},
    ),
)
class POSPrintOutcomeView(APIView):
    """O navegador conta o que o agente do balcão respondeu sobre o papel.

    Só a tela sabe se o agente aceitou os bytes; sem este relato, o papel que não
    saiu era um toast que sumia em 7 s (PDV-261221-N85). Falha vira fato no
    pedido e alerta ``pos_print_failed``; papel enviado resolve o alerta. Quem
    nunca relata é pego pela varredura (``pos_print_outcome.sweep_unanswered``).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.orderman.models import Order

        from shopman.backstage.services import pos_print_outcome

        try:
            fact = pos_print_outcome.record(
                ref,
                document=str(request.data.get("document") or ""),
                status=str(request.data.get("status") or ""),
                detail=str(request.data.get("detail") or ""),
                # Só a estação confiável; dispositivo sem vínculo ainda relata: o fato vale mais que a estação.
                terminal_ref=station_trust.station_ref(request) or "",
            )
        except Order.DoesNotExist:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        except pos_print_outcome.PrintOutcomeError as exc:
            return Response(
                {
                    "detail": str(exc),
                    "field": exc.field,
                    "errors": {},
                    "error": {
                        "code": "invalid_print_outcome",
                        "message": str(exc),
                        "field": exc.field,
                        "recovery": pos_print_outcome.RECOVERY,
                    },
                },
                status=400,
            )
        return Response({"ok": True, "outcome": fact})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Non-fiscal sale receipt bytes (ESC/POS, base64) for the counter agent",
        responses={200: OpenApiResponse(description="Receipt payload.")},
    ),
)
class POSSaleReceiptEscposView(APIView):
    """Recibo não fiscal da venda, composto no servidor a partir do que ela gravou.

    Mesmo desenho da DANFE em bobina: o servidor compõe os bytes, o navegador
    relaia ao agente do balcão. Quando o agente falha, a tela cai no diálogo de
    impressão do navegador — mas avisando, nunca em silêncio. A decisão de
    "2ª via" também é daqui (``receipt_printed_at`` em ``Order.data``).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        import base64

        from shopman.orderman.models import Order

        from shopman.shop.models import Shop

        order = Order.objects.filter(ref=ref).prefetch_related("items").first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        shop = Shop.objects.first()
        shop_name = (getattr(shop, "brand_name", "") or getattr(shop, "name", "") or "") if shop else ""
        reprint = _stamp_first_print(ref, "receipt_printed_at")
        from shopman.backstage.services.receipt_escpos import sale_receipt

        payload = sale_receipt(order, shop_name=shop_name, reprint=reprint)
        from shopman.backstage.services import pos_print_outcome

        pos_print_outcome.mark_requested(ref, "receipt")
        return Response(
            {
                "ok": True,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "title": f"recibo:{ref}",
                "reprint": reprint,
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Order ticket bytes (ESC/POS, base64) for the counter agent",
        responses={200: OpenApiResponse(description="Order ticket payload.")},
    ),
)
class OrderTicketEscposView(APIView):
    """A filipeta de UM pedido remoto, composta no servidor.

    Mesmo desenho do recibo e da DANFE em bobina — o servidor compõe, o
    navegador relaia ao agente do balcão — e mesma decisão de 2ª via deste lado
    (``ticket_printed_at`` em ``Order.data``). A permissão, porém, é a do
    GESTOR: a filipeta é documento do pedido, não do caixa, e quem imprime a
    semana é quem cuida da fila.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        import base64

        from shopman.orderman.models import Order

        from shopman.backstage.services import order_ticket as tickets

        order = Order.objects.filter(ref=ref).prefetch_related("items").first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        reprint = _stamp_first_print(ref, "ticket_printed_at")
        payload = tickets.ticket_bytes(order, reprint=reprint)
        return Response(
            {
                "ok": True,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "title": f"filipeta:{ref}",
                "reprint": reprint,
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Retained-amount receipt bytes (ESC/POS, base64) of a not-picked-up order, for the station agent",
        responses={
            200: OpenApiResponse(description="Receipt payload."),
            404: OpenApiResponse(description="No retained amount on this order."),
        },
    ),
)
class OrderRetentionReceiptEscposView(APIView):
    """O recibo do valor retido de uma encomenda não retirada (#3538).

    Contador (24/11/2026, #2695): o valor que a loja retém é multa, com recibo e
    sem NFC-e. O papel é composto aqui (``receipt_escpos.retention_receipt``) a
    partir do que o gesto do "Não retirado" gravou, e a página relaia ao agente
    local da estação, como a Via Pedido. Sai sozinho no fim do gesto e pode ser
    reimpresso pelo pedido; a partir do segundo, é 2ª via
    (``retention_receipt_printed_at`` em ``Order.data``).

    Não é uma das vias do pedido (``order_documents``): é o documento do
    encerramento, como a DANFE é o da venda. Mesma permissão do gesto e da
    filipeta (``shop.manage_orders``).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        import base64

        from shopman.orderman.models import Order

        from shopman.backstage.services.receipt_escpos import retention_receipt
        from shopman.shop.services import no_show, storefront_links

        order = Order.objects.filter(ref=ref).first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        receipt = no_show.retention_receipt(order)
        if receipt is None:
            return Response({"detail": "Este pedido não tem valor retido pela loja."}, status=404)
        reprint = _stamp_first_print(ref, "retention_receipt_printed_at")
        payload = retention_receipt(
            receipt, verify_url=storefront_links.order_tracking_url(ref), reprint=reprint,
        )
        return Response(
            {
                "ok": True,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "title": f"recibo-retido:{ref}",
                "reprint": reprint,
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Print the delivery DANFE on the dispatch printer (relay), or return bytes for the station agent",
        responses={200: OpenApiResponse(description="DANFE payload.")},
    ),
)
class OrderDanfeEscposView(APIView):
    """O botão "Imprimir DANFE" do card do Gestor.

    A DANFE vai pela impressora do despacho, pelo relay do servidor, e não pela
    tela que está aberta (``services/order_danfe.print_on_demand``). Só quando a
    loja não tem impressora de despacho a resposta volta com os bytes, para a
    página relaiar ao agente local desta estação (``local_agent: true`` diz que
    ela tem um). A automática não passa por aqui: quem a dispara é o servidor,
    quando a nota autoriza ou o pedido sai. POST porque grava o carimbo.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        import base64

        from shopman.backstage import station_trust
        from shopman.backstage.services import order_danfe

        try:
            printed = order_danfe.print_on_demand(
                ref,
                actor=request.user,
                station_ref=station_trust.station_ref(request) or "",
                local_agent=request.data.get("local_agent") is True,
            )
        except order_danfe.DanfeRefused as refused:
            return Response({"detail": refused.message, "code": refused.code}, status=refused.status)
        body = {"ok": True, "via": printed.via, "reprint": printed.reprint}
        if printed.via == "relay":
            body["target_label"] = printed.target_label
        else:
            body["payload_b64"] = base64.b64encode(printed.payload).decode("ascii")
            body["title"] = f"danfe:{ref}"
        return Response(body)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Courier ticket bytes (ESC/POS, base64) for the counter agent",
        responses={200: OpenApiResponse(description="Courier ticket payload.")},
    ),
)
class CourierTicketEscposView(APIView):
    """A via do ENTREGADOR de um pedido — o único papel do trio que sai da casa.

    Rota separada da filipeta de propósito: são dois papéis com destinatários
    diferentes, e quem imprime escolhe qual. O carimbo de 2ª via também é
    próprio (``courier_ticket_printed_at``) — a ficha já ter ido para o painel
    não faz da primeira via do entregador uma segunda.

    ⚠️ **Qual via sai não é escolha de quem chama.** Identificada ou Anônima é
    decisão da configuração do canal, com um piso que ela não fura quando a
    entrega é de terceiro (``order_helpers.courier_ticket_variant``). Um
    parâmetro de rota aqui seria exatamente a porta pela qual o endereço do
    cliente sairia num papel de parceiro de entrega. A resposta DIZ qual via
    saiu (``variant``), para a tela poder nomear o papel que o operador pegou.

    Mesma permissão da filipeta (``shop.manage_orders``): quem despacha é quem
    cuida da fila.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request, ref: str):
        import base64

        from shopman.orderman.models import Order

        from shopman.backstage.services import order_ticket as tickets
        from shopman.shop.services.order_helpers import courier_ticket_variant

        order = Order.objects.filter(ref=ref).prefetch_related("items").first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        reprint = _stamp_first_print(ref, "courier_ticket_printed_at")
        payload = tickets.courier_ticket_bytes(order, reprint=reprint)
        variant = courier_ticket_variant(order)
        return Response(
            {
                "ok": True,
                "payload_b64": base64.b64encode(payload).decode("ascii"),
                "title": f"via-do-entregador:{ref}",
                "variant": variant,
                "variant_label": (
                    "Via do entregador (identificada)"
                    if variant == "identified"
                    else "Via do entregador (anônima)"
                ),
                "reprint": reprint,
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Order-ticket batch bytes (ESC/POS, base64) for a committed period",
        responses={200: OpenApiResponse(description="Consecutive order tickets on one roll.")},
    ),
)
class OrderTicketBatchEscposView(APIView):
    """A semana inteira em filipetas consecutivas na bobina — UM trabalho só.

    Os bytes saem concatenados de propósito: cada filipeta termina no corte
    parcial do ESC/POS, então um POST ao agente rende N papéis destacáveis, na
    ordem em que vão para o painel. Mandar N requisições faria a ordem depender
    da rede.

    Carimba cada pedido individualmente: compor é ter soltado o papel no mundo,
    e a filipeta seguinte daquele pedido sai marcada como 2ª via — a mesma
    regra do recibo, aplicada pedido a pedido dentro do lote. O carimbo é o que
    a tela das Encomendas lê para "Falta imprimir".

    ``?refs=A,B,C`` recorta o lote ao que a tela MOSTRA (período + filtros):
    "Imprimir 3 vias" imprime as três que o operador vê, nunca o período
    inteiro. O recorte só estreita (``order_ticket.select_refs``).
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def post(self, request):
        import base64

        from shopman.backstage.services import order_ticket as tickets

        body = request.data
        date_from, date_to = tickets.parse_period(body.get("date_from"), body.get("date_to"))
        orders = tickets.select_refs(
            tickets.orders_for_period(date_from, date_to), tickets.parse_refs(body.get("refs")),
        )
        if len(orders) > tickets.MAX_BATCH:
            return Response(
                {"detail": str(tickets.BatchTooLarge(len(orders))), "count": len(orders)},
                status=409,
            )

        shop_name = tickets.shop_display_name()
        payload = bytearray()
        refs: list[str] = []
        reprints = 0
        # ⚠️ Tudo ou nada. Sem a transação, uma exceção no meio do lote deixaria
        # os pedidos já percorridos carimbados sem que papel nenhum tivesse
        # saído — e a tentativa seguinte os imprimiria como "2a VIA" de uma
        # primeira via que nunca existiu.
        with transaction.atomic():
            for order in orders:
                reprint = _stamp_first_print(order.ref, "ticket_printed_at")
                reprints += 1 if reprint else 0
                payload += tickets.ticket_bytes(order, shop_name=shop_name, reprint=reprint)
                refs.append(order.ref)

        return Response(
            {
                "ok": True,
                "date_from": date_from.isoformat(),
                "date_to": date_to.isoformat(),
                "count": len(refs),
                "reprint_count": reprints,
                "refs": refs,
                "payload_b64": base64.b64encode(bytes(payload)).decode("ascii"),
                "title": f"filipetas:{date_from.isoformat()}:{date_to.isoformat()}",
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Update customer counter profile (fiscal prefs, notes, restrictions)",
        responses={200: OpenApiResponse(description="Profile updated.")},
    ),
)
class POSCustomerProfileView(APIView):
    """Preferências do cliente editáveis por quem está com a mão na massa.

    O gravador passivo (`_remember_fiscal_prefs`) só liga; AQUI o operador liga
    E desliga explicitamente — "nunca mais" é gesto de cadastro, e este é o
    cadastro que o balcão alcança. Parcial: só as chaves presentes mudam.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        try:
            result = pos_tabs_service.update_pos_customer_profile(
                customer_ref=ref,
                payload=request.data or {},
            )
        except ImportError:
            return Response({"detail": "Guestman indisponível."}, status=503)
        except pos_tabs_service.PosCustomerUnavailable:
            return Response({"detail": "Cliente não encontrado."}, status=404)
        except OperatorRefusal as exc:
            detail = str(exc)
            field = "fiscal_prefs" if getattr(exc, "code", "") == "fiscal_prefs_invalid" else None
            return Response(
                {"detail": detail, **({"field": field} if field else {}), "error": named_error_payload(exc, code="pos_refused")},
                status=400,
            )
        return Response(result)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Resend the NFC-e by email via the fiscal provider",
        responses={200: OpenApiResponse(description="Email queued at provider.")},
    ),
)
class POSResendFiscalEmailView(APIView):
    """Reenvio da nota por e-mail — o Focus entrega DANFE + XML; nós só pedimos."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.orderman.models import Order

        from shopman.shop.fiscal import fiscal_pool

        order = Order.objects.filter(ref=ref).first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        from shopman.shop.services import fiscal

        if not fiscal.has_note(order):
            return Response({"detail": "NFC-e ainda não autorizada para este pedido."}, status=409)
        email = str((request.data or {}).get("email") or "").strip()
        if not email:
            data = order.data or {}
            email = str(
                (data.get("receipt") or {}).get("email") or (data.get("customer") or {}).get("email") or ""
            ).strip()
        if not email:
            return Response({"detail": "Informe o e-mail de destino.", "field": "email"}, status=400)
        backend = fiscal_pool.get_backend()
        send = getattr(backend, "send_email", None)
        if send is None:
            return Response({"detail": "Backend fiscal não suporta envio de e-mail."}, status=501)
        ok, message = send(reference=ref, emails=[email])
        if not ok:
            return Response({"detail": message}, status=502)
        return Response({"ok": True, "detail": message})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Issue the NFC-e the emission rule skipped (manager-approved, from the POS recent sales)",
        responses={
            200: OpenApiResponse(description="Emission queued."),
            404: OpenApiResponse(description="Order not found."),
            409: OpenApiResponse(description="Refused: already issued, cancelled, too old, payment pending or fiscal not configured."),
            422: OpenApiResponse(description="Manager approval missing or invalid."),
        },
    ),
)
class POSEmitFiscalView(APIView):
    """Emissão avulsa da NFC-e — a venda que a regra da casa não emitiu.

    A regra padrão emite só a pedido; quando o cliente volta pedindo a nota, o
    balcão emite por aqui. Sempre sob o desafio gerencial (crachá ou PIN, o
    MESMO ``validate_manager_override`` do cancelamento), e quem assina é o
    aprovador que o validador devolveu, nunca o nome do corpo.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.orderman.models import Order

        order = Order.objects.filter(ref=ref, channel_ref=POS_CHANNEL_REF).first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        try:
            approver = pos_tabs_service.validate_manager_override(
                request.data.get("manager_approval"),
                operator_username=_username(request),
                action="emit_fiscal",
                message="A emissão avulsa da NFC-e exige a autorização de um gerente.",
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        try:
            orders_service.emit_fiscal_on_demand(
                order, actor=_actor_pos(request), approved_by_username=approver.get_username(),
            )
        except OrderError as exc:
            return Response({"detail": str(exc)}, status=409)
        return Response({
            "ok": True,
            "order_ref": order.ref,
            "detail": f"NFC-e de {order.ref} em emissão. A nota sai com a data e a hora de agora.",
        })


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Give up the POS Pix that was not created and free the sale to be paid another way",
        responses={
            200: OpenApiResponse(description="Sale cancelled (nothing was charged); stock released."),
            404: OpenApiResponse(description="Sale not found in the POS."),
            409: OpenApiResponse(description="Refused: the Pix was created, or the payment is being checked."),
        },
    ),
)
class POSPayAnotherWayView(APIView):
    """"Receber de outra forma": a venda cujo Pix não foi gerado sai, e o carrinho segue na tela.

    O servidor confere que nada foi cobrado (``pos_sale_recovery.release_charge_not_created``);
    o operador fecha de novo, em dinheiro ou cartão, como venda nova.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.shop.services import pos_sale_recovery

        try:
            pos_sale_recovery.release_charge_not_created(ref, actor=_actor_pos(request))
        except PosIntentError as exc:
            return _resposta_no_dialeto(Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status))
        return Response({"ok": True, "order_ref": ref})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Resend the payment-link notice from the POS",
        responses={
            200: OpenApiResponse(description="Notice queued again."),
            409: OpenApiResponse(description="Refused: no link, cancelled, paid, expired, pending or too soon."),
        },
    ),
)
class POSResendPaymentLinkView(APIView):
    """Reenvio do link pelo balcão — ao lado do "Copiar link", na tela de resultado."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.orderman.models import Order

        order = Order.objects.filter(ref=ref).first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        return _resend_payment_link_response(order)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"], summary="Send or resend a pending PIX/payment-link notice from the POS",
        responses={200: OpenApiResponse(description="Current delivery evidence."),
                   400: OpenApiResponse(description="Invalid action."),
                   409: OpenApiResponse(description="Payment or delivery state refuses the action.")},
    ),
)
class POSSendPaymentNoticeView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, ref: str):
        from shopman.orderman.models import Order

        order = Order.objects.filter(ref=ref, channel_ref=POS_CHANNEL_REF).first()
        if order is None:
            return Response({"detail": "Pedido não encontrado."}, status=404)
        action = str((request.data or {}).get("action") or "send").strip().lower()
        try:
            notification_service.send_or_resend_payment_notice(order, action=action)
        except notification_service.NotificationResendRefused as exc:
            order.refresh_from_db()
            return Response(
                {"detail": exc.message, "error": {"code": exc.code, "message": exc.message},
                 "payment_delivery": build_pos_payment_delivery(order)}, status=exc.status,
            )
        order.refresh_from_db()
        return Response({"ok": True, "order_ref": order.ref,
                         "payment_delivery": build_pos_payment_delivery(order)})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Dispatch (or re-dispatch) the external courier ride",
        responses={200: OpenApiResponse(description="Courier dispatch queued.")},
    ),
)
class OrderCourierDispatchView(_OrderActionBase):
    intention_operation = "courier-dispatch"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        # A custódia que sai com o entregador da TaOn (troco da gaveta, maquininha),
        # no mesmo formato do despacho do Gestor.
        equipment = request.data.get("equipment") or []
        if not isinstance(equipment, list) or any(not isinstance(value, str) for value in equipment):
            return Response({"detail": "Maquininhas devem ser uma lista de referências."}, status=400)
        equipment = sorted(set(equipment))
        change_out = request.data.get("change_out")
        if change_out is not None and not isinstance(change_out, str | int | float):
            return Response({"detail": "Troco inválido."}, status=400)
        change_out = None if change_out is None else str(change_out)
        # O número (letra e cor) que a tela mostrava para esta corrida, quando a
        # chamada vem das Entregas; vale se ainda estiver livre.
        ride_number, valid = _ride_number_input(request.data)
        if not valid:
            return Response({"detail": "Número de corrida inválido.", "field": "ride_number",
                             "errors": {"ride_number": ["Número de corrida inválido."]}}, status=400)

        def enqueue(base):
            from shopman.shop.services import courier

            task = orders_service.courier_dispatch(
                order, actor=_actor(request), expected_revision=base, operator=request.user,
                change_out_raw=change_out, equipment=equipment, ride_number=ride_number,
            )
            order.refresh_from_db()
            number = courier.get_block(order).get("ride_number")
            return {"directive_id": task.pk, "status": task.status,
                    "ride_number": number, "ride_letter": courier.ride_letter(number)}

        inputs = {"change_out": change_out, "equipment": equipment}
        if ride_number is not None:
            inputs["ride_number"] = ride_number
        return self._context_response(request, order, self.intention_operation, inputs, enqueue)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Release a courier dispatch without confirmed outcome and dispatch again",
        responses={200: OpenApiResponse(description="Unconfirmed dispatch released; new dispatch queued.")},
    ),
)
class OrderCourierDispatchAgainView(_OrderActionBase):
    intention_operation = "courier-dispatch-again"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err

        def enqueue(base):
            task = orders_service.courier_dispatch_again(order, actor=_actor(request), expected_revision=base)
            return {"directive_id": task.pk, "status": task.status}

        return self._context_response(request, order, self.intention_operation, {}, enqueue)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Dismiss the temporary 'call the courier' reminder of an order (all devices)",
        responses={200: OpenApiResponse(description="Reminder dismissed (idempotent).")},
    ),
)
class OrderCourierReminderDismissView(_OrderActionBase):
    """"Dispensar" o lembrete de chamar o entregador, pela intenção (DEV-2026-1382).

    Dispensar de novo é sucesso; a chave faz o toque repetido devolver o mesmo recibo.
    A base lida não trava: o lembrete dispensado não depende do que a tela leu.
    """

    intention_operation = "courier-reminder-dismiss"

    def post(self, request, ref: str):
        from shopman.backstage.services import courier_reminder

        order, err = self._get_order(ref)
        if err:
            return err

        def execute(_base):
            courier_reminder.dismiss(order, actor=_actor(request))

        return self._context_response(request, order, self.intention_operation, {}, execute)


def _same_revision(order, base: str) -> None:
    """A estação age sobre o pedido que a tela leu; mudou no meio, recusa sem gravar."""
    if operator_orders.operational_revision(order) != base:
        raise OrderConflict("O pedido mudou desde a leitura. Atualize o painel e confira antes de tentar de novo.")


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Gestor: the printed station finished its part of this order (intention)",
        responses={
            200: OpenApiResponse(description="Tickets completed (or replay of the same intention)."),
            400: OpenApiResponse(description="Refused: {detail}: station with screen, unknown station, cancelled ticket."),
            409: OpenApiResponse(description="The order changed since it was read."),
        },
    ),
)
class OrderStationReadyView(_OrderActionBase):
    """O "Pronto" da estação sem tela no cartão do Gestor, pela intenção (DEV-2026-1382).

    O mesmo serviço da Saída (``kds.mark_printed_station_done_for_order``); a porta
    é a do pedido, com chave, para o toque repetido não virar um segundo pronto às cegas.
    """

    intention_operation = "station-ready"
    permission_classes = [HasAnyBackstagePermission]
    any_permission = ("backstage.operate_kds", "cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.services import kds as kds_service
        from shopman.backstage.services.exceptions import KDSError

        order, err = self._get_order(ref)
        if err:
            return err
        station_ref = str(request.data.get("station_ref") or "").strip()
        if not station_ref:
            return Response({"detail": "Escolha a estação.", "field": "station_ref",
                "errors": {"station_ref": ["Escolha a estação."]}}, status=400)

        def execute(base):
            _same_revision(order, base)
            try:
                completed = kds_service.mark_printed_station_done_for_order(
                    order_id=order.pk, station_ref=station_ref, actor=_actor(request),
                )
            except KDSError as exc:
                raise OrderError(str(exc) or "Não deu para marcar a estação como pronta.") from exc
            return {"completed": completed, "station_ref": station_ref}

        return self._context_response(request, order, self.intention_operation, {"station_ref": station_ref}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Gestor: send a done kitchen ticket of this order back to its station (intention)",
        responses={
            200: OpenApiResponse(description="Ticket reopened (or replay of the same intention)."),
            400: OpenApiResponse(description="Refused: {detail}: ticket of another order, not done, or order leaving."),
            409: OpenApiResponse(description="The order changed since it was read."),
        },
    ),
)
class OrderStationRecallView(_OrderActionBase):
    """O "Voltar para a estação" do cartão do Gestor, pela intenção (DEV-2026-1382).

    O mesmo serviço da Cozinha (``kds.recall_ticket``), só para ticket DESTE pedido.
    """

    intention_operation = "station-recall"
    permission_classes = [HasAnyBackstagePermission]
    any_permission = ("backstage.operate_kds", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.models import KDSTicket
        from shopman.backstage.services import kds as kds_service
        from shopman.backstage.services.exceptions import KDSError

        order, err = self._get_order(ref)
        if err:
            return err
        raw = request.data.get("ticket_pk")
        ticket_pk = raw if isinstance(raw, int) and not isinstance(raw, bool) else None
        if ticket_pk is None:
            return Response({"detail": "Escolha a estação para onde o pedido volta.", "field": "ticket_pk",
                "errors": {"ticket_pk": ["Escolha a estação para onde o pedido volta."]}}, status=400)

        def execute(base):
            _same_revision(order, base)
            if not KDSTicket.objects.filter(pk=ticket_pk, session_key=order.session_key).exists():
                raise OrderError("Este ticket não é deste pedido. Atualize o painel e escolha de novo.")
            try:
                kds_service.recall_ticket(ticket_pk=ticket_pk, actor=_actor(request))
            except KDSError as exc:
                raise OrderError(str(exc) or "Não deu para devolver à estação.") from exc
            return {"ticket_pk": ticket_pk}

        return self._context_response(request, order, self.intention_operation, {"ticket_pk": ticket_pk}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Gestor: send the paper of the printed station of this order again (intention)",
        responses={
            200: OpenApiResponse(description="Paper sent again, or already in the printer queue (or replay of the same intention)."),
            400: OpenApiResponse(description="Refused: {detail}: station with screen, order already out of the station, printer without agent."),
        },
    ),
)
class OrderStationReprintView(_OrderActionBase):
    """O "Reimprimir" da estação sem tela no cartão do Gestor, pela intenção (DEV-2026-1387).

    O mesmo serviço da Saída (``kds.reprint_printed_station_for_order``); a porta é a
    do pedido, com chave: a resposta perdida na rede repete o mesmo toque e devolve o
    mesmo recibo, sem mandar outro papel. A base lida não trava: reimprimir não muda o pedido.
    """

    intention_operation = "station-reprint"
    permission_classes = [HasAnyBackstagePermission]
    any_permission = ("backstage.operate_kds", "cashman.operate_pos", "shop.manage_orders")

    def post(self, request, ref: str):
        from shopman.backstage.services import kds as kds_service
        from shopman.backstage.services.exceptions import KDSError

        order, err = self._get_order(ref)
        if err:
            return err
        station_ref = str(request.data.get("station_ref") or "").strip()
        if not station_ref:
            return Response({"detail": "Escolha a estação.", "field": "station_ref",
                "errors": {"station_ref": ["Escolha a estação."]}}, status=400)

        def execute(_base):
            try:
                message = kds_service.reprint_printed_station_for_order(
                    order_id=order.pk, station_ref=station_ref, actor=_actor(request),
                )
            except KDSError as exc:
                raise OrderError(str(exc) or "Não deu para reimprimir.") from exc
            return {"message": message, "station_ref": station_ref}

        return self._context_response(request, order, self.intention_operation, {"station_ref": station_ref}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Close the customer's contact request (ombudsman) with what the team did",
        responses={
            200: OpenApiResponse(description="Contact request resolved."),
            400: OpenApiResponse(description="Missing note."),
            409: OpenApiResponse(description="No open contact request."),
        },
    ),
)
class OrderCustomerContactResolveView(_OrderActionBase):
    """"Resolvido" da ouvidoria: fecha o caso com a nota do que foi feito."""

    def post(self, request, ref: str):
        from shopman.shop.services import customer_contact

        order, err = self._get_order(ref)
        if err:
            return err
        note = str(request.data.get("note") or "").strip()
        if not note:
            return Response(
                {"detail": "Conte em uma frase o que foi feito.", "field": "note"},
                status=400,
            )
        try:
            customer_contact.resolve(order, note=note, actor=_actor(request))
        except customer_contact.ContactRequestNotOpen:
            return Response(
                {"detail": "Este pedido não tem pedido de contato em aberto.", "code": "contact_request_not_open"},
                status=409,
            )
        return Response({"ok": True, "ref": order.ref})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Cancel the active external courier ride",
        responses={200: OpenApiResponse(description="Courier cancellation queued; remote outcome pending.")},
    ),
)
class OrderCourierCancelView(_OrderActionBase):
    intention_operation = "courier-cancel"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        reason_id = request.data.get("reason_id")
        if reason_id is not None and (type(reason_id) is not int or reason_id <= 0):
            return Response({"detail": "reason_id deve ser inteiro positivo."}, status=400)

        def enqueue(base):
            task = orders_service.courier_cancel(order, actor=_actor(request), reason_id=reason_id, expected_revision=base)
            return {"directive_id": task.pk, "status": task.status}

        return self._context_response(request, order, self.intention_operation, {"reason_id": reason_id}, enqueue)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Separate again the change and the card machine of a ride the courier central resumed",
        responses={200: OpenApiResponse(description="Custody recorded.")},
    ),
)
class OrderCourierCustodyView(_OrderActionBase):
    intention_operation = "courier-custody"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        # O mesmo formato da custódia da chamada (``OrderCourierDispatchView``).
        equipment = request.data.get("equipment") or []
        if not isinstance(equipment, list) or any(not isinstance(value, str) for value in equipment):
            return Response({"detail": "Maquininhas devem ser uma lista de referências."}, status=400)
        equipment = sorted(set(equipment))
        change_out = request.data.get("change_out")
        if change_out is not None and not isinstance(change_out, str | int | float):
            return Response({"detail": "Troco inválido."}, status=400)
        change_out = None if change_out is None else str(change_out)

        def execute(base):
            return orders_service.courier_custody(
                order, actor=_actor(request), expected_revision=base, operator=request.user,
                change_out_raw=change_out, equipment=equipment,
            )

        return self._context_response(request, order, self.intention_operation,
                                      {"change_out": change_out, "equipment": equipment}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Close here the ride the courier central never closed (delivered or back at the store)",
        responses={200: OpenApiResponse(description="Ride closed here.")},
    ),
)
class OrderCourierCloseHereView(_OrderActionBase):
    intention_operation = "courier-close-here"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        outcome = str(request.data.get("outcome") or "")

        def execute(base):
            closed = orders_service.courier_close_here(order, outcome=outcome, actor=_actor(request), expected_revision=base)
            return {"closed": closed, "outcome": outcome}

        return self._context_response(request, order, self.intention_operation, {"outcome": outcome}, execute)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Quote the external courier ride without dispatching",
        responses={200: OpenApiResponse(description="Courier quote.")},
    ),
)
class OrderCourierQuoteView(_OrderActionBase):
    intention_operation = "courier-quote"

    def post(self, request, ref: str):
        from shopman.shop.services import courier

        order, err = self._get_order(ref)
        if err:
            return err
        prepared = {}

        def prepare():
            try:
                prepared.update(orders_service.courier_quote(order))
            except OrderError as exc:
                return Response({"detail": str(exc) or "Cotação indisponível."}, status=400)
            return None

        def save(base):
            courier.store_estimate(order, prepared, expected_revision=base, require_quotable=True)
            return {"quote": prepared}

        return self._context_response(request, order, self.intention_operation, {}, save, prepare=prepare)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Save the operator's kitchen note on an order",
        responses={200: OpenApiResponse(description="Note saved.")},
    ),
)
class OrderNotesView(_OrderActionBase):
    intention_operation = "notes"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        notes = request.data.get("notes", "")
        if not isinstance(notes, str):
            return Response({"detail": "Nota deve ser texto."}, status=400)
        return self._context_response(request, order, "notes", {"notes": notes}, lambda base: orders_service.save_kitchen_note(order, notes=notes, expected_revision=base, actor=_actor(request)))


class OrderVolumesView(_OrderActionBase):
    """Quantos volumes o pedido leva, declarado por quem embala (``Order.data["volumes"]``).

    Quem embalou declara, onde estiver (dono, 04/10/2026): o ⋯ do cartão do Gestor
    (``surface: "orders"``, o padrão), o posto Saída do Gestor (``"exit"``) e a
    estação da Cozinha (``"kds"``). Mesma porta de quem opera o quadro (gerencia
    pedidos ou expede, que inclui a Cozinha); o evento guarda quem e de onde.
    """

    intention_operation = "volumes"
    permission_classes = [HasOrderBoardAccess]

    def post(self, request, ref: str):
        from shopman.shop.services.operator_orders import VOLUME_SURFACES

        order, err = self._get_order(ref)
        if err:
            return err
        volumes = request.data.get("volumes")
        if isinstance(volumes, bool) or not isinstance(volumes, int):
            return Response({"detail": "Volumes deve ser um número inteiro.", "field": "volumes", "errors": {"volumes": ["Volumes deve ser um número inteiro."]}}, status=400)
        surface = request.data.get("surface") or "orders"
        if surface not in VOLUME_SURFACES:
            return Response({"detail": "Superfície desconhecida.", "field": "surface", "errors": {"surface": ["Superfície desconhecida."]}}, status=400)
        return self._context_response(request, order, "volumes", {"volumes": volumes, "surface": surface}, lambda base: orders_service.save_volumes(order, volumes=volumes, expected_revision=base, actor=_actor(request), surface=surface))


class OrderVolumeCheckView(APIView):
    """Bipar a sacola na Saída: confere o volume pelo QR da Via Pedido (P1-13).

    ``code`` é o que o leitor digitou; ``expected_ref``, o pedido em conferência
    (o detalhe aberto, ou o primeiro bipado no quadro). Responde sempre 200 com o
    resultado (``outcome``): a bipada nunca segura o despacho, só diz o que achou.
    Sacola de outro pedido volta como ``other_order``, com a frase forte.
    """

    permission_classes = [HasOrderBoardAccess]

    def post(self, request):
        from shopman.shop.services import volume_check

        code = request.data.get("code")
        if not isinstance(code, str) or not code.strip():
            return Response({"detail": "Leia o QR da sacola.", "field": "code", "errors": {"code": ["Leia o QR da sacola."]}}, status=400)
        expected = request.data.get("expected_ref") or ""
        if not isinstance(expected, str):
            return Response({"detail": "Pedido inválido.", "field": "expected_ref", "errors": {"expected_ref": ["Pedido inválido."]}}, status=400)
        result = volume_check.check_volume(code[:96], actor=_actor(request), expected_ref=expected[:64])
        return Response({
            "outcome": result.outcome,
            "message": result.message,
            "order_ref": result.order_ref,
            "expected_ref": result.expected_ref,
            "volume": result.k,
            "volumes": result.n,
            "checked": result.checked,
            "total": result.total,
            "complete": result.complete,
        })


def _ride_number_input(data) -> tuple[int | None, bool]:
    """O número de corrida que a tela mostrava (``ride_number``): ``(valor, válido)``."""
    from shopman.shop.services import courier

    value = data.get("ride_number")
    if value is None:
        return None, True
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= courier.RIDE_LETTERS:
        return None, False
    return value, True


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="One courier ride for several orders (one stop per order)",
        responses={
            200: OpenApiResponse(description="Ride dispatch queued (or already called)."),
            409: OpenApiResponse(description="An order changed since the screen read it (revision_changed)."),
        },
    ),
    get=extend_schema(
        tags=["backstage"],
        summary="Read the committed result of a courier ride intention",
        responses={200: OpenApiResponse(description="Committed result."),
                   202: OpenApiResponse(description="No committed result yet.")},
    ),
)
class OrderCourierRideView(OperationalObservationMixin, APIView):
    """Uma corrida da TaOn para vários pedidos: uma solicitação, uma parada por pedido.

    Passa pelo protocolo de intenção, como a chamada de um pedido só
    (``courier-dispatch``): ``expected_actor_id`` (quem a tela leu), uma
    ``Idempotency-Key`` por corrida e ``base_revisions`` (``{ref:
    courier.dispatch_revision}``, o que a tela leu de CADA pedido), conferidas
    com os pedidos travados antes de gravar. A projeção entrega isso pronto na
    ação ``courier-ride`` (``group_action`` das Entregas, ``ride_action`` do
    Painel e do detalhe).

    ``refs``: os pedidos, de 2 a ``courier.MAX_RIDE_STOPS``, cada um podendo ser
    chamado sozinho (``courier.group_refusal``). A custódia vem junto, como na
    chamada de um pedido: ``change_out`` é ``{ref: "20,00"}`` para os pedidos
    que pedem troco, e ``machine`` a maquininha da corrida (uma só, para todos
    os pedidos de cartão). ``ride_number`` é o número que a tela mostrava; vale
    se ainda estiver livre, e a resposta diz o que ficou (``ride_number`` e
    ``ride_letter``).

    Recusas: pedido que mudou devolve 409 ``revision_changed`` com
    ``errors{ref}``; as de negócio dizem qual pedido e por quê. Repetir a mesma
    chave devolve o mesmo resultado (``replayed``); a corrida que já existe com
    estes mesmos pedidos conta como feita (``already_called``).
    ``GET ?idempotency_key=`` lê o resultado sem executar nada.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"
    intention_operation = "courier-ride"

    def get(self, request):
        return _intention_receipt(request, operation=self.intention_operation, resource="")

    def post(self, request):
        from shopman.orderman.models import Order

        from shopman.shop.services import courier

        refs = request.data.get("refs")
        if not isinstance(refs, list) or any(not isinstance(ref, str) or not ref.strip() for ref in refs):
            return Response({"detail": "Escolha os pedidos da corrida.", "field": "refs",
                             "errors": {"refs": ["Escolha os pedidos da corrida."]}}, status=400)
        change_out = request.data.get("change_out") or {}
        if not isinstance(change_out, dict) or any(
            not isinstance(value, str | int | float) for value in change_out.values()
        ):
            return Response({"detail": "Troco inválido.", "field": "change_out",
                             "errors": {"change_out": ["Troco inválido."]}}, status=400)
        machine = request.data.get("machine") or ""
        if not isinstance(machine, str):
            return Response({"detail": "Maquininha inválida.", "field": "machine",
                             "errors": {"machine": ["Maquininha inválida."]}}, status=400)
        ride_number, valid = _ride_number_input(request.data)
        if not valid:
            return Response({"detail": "Número de corrida inválido.", "field": "ride_number",
                             "errors": {"ride_number": ["Número de corrida inválido."]}}, status=400)
        refs = list(dict.fromkeys(ref.strip()[:64] for ref in refs))
        revisions = request.data.get("base_revisions")
        if not isinstance(revisions, dict):
            revisions = {}
        # Só as revisões dos pedidos desta corrida; faltou uma, a tela está velha.
        base = {ref: revisions[ref] for ref in refs if isinstance(revisions.get(ref), str) and revisions[ref]}
        if len(base) != len(refs):
            base = None
        change_out = {str(ref): str(value) for ref, value in change_out.items()}
        machine = machine.strip()
        found: dict[str, Order] = {}

        def prepare():
            found.update({order.ref: order for order in Order.objects.filter(ref__in=refs)})
            if len(found) != len(refs):
                return Response({"detail": "Algum pedido não existe mais. Atualize a fila."}, status=409)
            return None

        def enqueue(expected):
            if not found and prepare() is not None:
                raise OrderConflict("Algum pedido não existe mais. Atualize a fila.")
            orders = [found[ref] for ref in refs]
            try:
                task = orders_service.courier_group_dispatch(
                    orders, actor=_actor(request), operator=request.user, change_out_raw=change_out,
                    machine=machine, expected_revisions=expected, ride_number=ride_number,
                )
            except orders_service.OrderRideAlreadyCalled as exc:
                # A corrida pedida já existe com estes mesmos pedidos (outro
                # dispositivo, ou a tela que perdeu a resposta): é o que o
                # operador queria. Nada é gravado de novo, nem troco nem maquininha.
                return {"refs": refs, "already_called": True, "detail": str(exc),
                        **({"directive_id": exc.directive_id} if exc.directive_id else {}),
                        "ride_number": exc.ride_number, "ride_letter": courier.ride_letter(exc.ride_number)}
            number = courier.get_block(Order.objects.get(ref=task.payload["order_ref"])).get("ride_number")
            return {"refs": refs, "directive_id": task.pk, "status": task.status,
                    "ride_number": number, "ride_letter": courier.ride_letter(number)}

        return _intention_response(
            request, operation=self.intention_operation, resource="", base=base or "",
            inputs={"refs": refs, "change_out": change_out, "machine": machine, "ride_number": ride_number},
            execute=enqueue, prepare=prepare, where="a fila",
        )


class OrderCourierRideQuoteView(APIView):
    """Quanto custa a corrida com estas paradas, antes de chamar.

    ``?refs=A&refs=B``: os pedidos, de 1 a ``courier.MAX_RIDE_STOPS``. A mesma
    corrida que a chamada vai abrir (ordem do percurso, retorno), cotada na TaOn.
    ``estimate`` nulo com ``detail`` quando não dá para cotar (pedido sem
    endereço com coordenada, TaOn fora): a chamada continua possível.

    Com 2 ou mais pedidos, ``separate_value_q`` (a soma das corridas sozinhas) e
    ``saving_q`` (separadas menos juntas; negativo quando separadas sai mais
    barato) vêm SÓ quando todas as sozinhas cotaram: comparação com buraco mente.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_orders"

    def get(self, request):
        from shopman.orderman.models import Order

        from shopman.backstage.projections.order_queue import courier_estimate_display
        from shopman.shop.services import courier
        from shopman.shop.services.operator_orders import short_ref

        refs = list(dict.fromkeys(ref.strip()[:64] for ref in request.GET.getlist("refs") if ref.strip()))
        if not 1 <= len(refs) <= courier.MAX_RIDE_STOPS:
            return Response({"detail": f"Escolha de 1 a {courier.MAX_RIDE_STOPS} pedidos.", "field": "refs"},
                            status=400)
        by_ref = {order.ref: order for order in Order.objects.filter(ref__in=refs)}
        if len(by_ref) != len(refs):
            return Response({"detail": "Algum pedido não existe mais. Atualize a fila."}, status=409)
        orders = [by_ref[ref] for ref in refs]
        if len(orders) == 1:
            solo = courier.estimate_for_order(orders[0])
            estimate = {**solo, "stops": [orders[0].ref]} if solo else None
        else:
            estimate = courier.estimate_for_ride(orders)
        if estimate is None:
            from shopman.shop.services import delivery_services

            # A corrida que ainda vai abrir vai pelo serviço padrão do Admin.
            return Response({"estimate": None,
                             "detail": f"A {delivery_services.service_name()} não cotou esta corrida agora. "
                                       "Dá para chamar mesmo assim."})
        order_line = " → ".join(short_ref(ref) for ref in estimate["stops"])
        compare = {}
        if len(orders) > 1:
            solos = [courier.estimate_for_order(order) for order in orders]
            if all(solo and solo.get("value_q") is not None for solo in solos):
                separate_q = sum(int(solo["value_q"]) for solo in solos)
                compare = {"separate_value_q": separate_q, "saving_q": separate_q - int(estimate["value_q"])}
        return Response({"estimate": {**estimate, **compare, "display": courier_estimate_display(estimate),
                                      "route": order_line}})


def _operator_identity(request) -> tuple[int, str]:
    """A quem creditar a retirada de um pedido — que é quem está logado.

    Tinha dois caminhos: o "operador ativo" guardado na sessão, e a conta do
    dispositivo como reserva. Com uma identidade, os dois passaram a devolver a
    mesma pessoa; ficou o que sempre foi a intenção.
    """
    user = getattr(request, "user", None)
    if user is None or not user.is_authenticated:
        return 0, "operador"
    return user.pk, (user.get_full_name().strip() or user.get_username())


class OrderAssignView(_OrderActionBase):
    intention_operation = "assign"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        operator_id, operator_name = _operator_identity(request)
        def execute(base):
            orders_service.assign_order(order, operator_id=operator_id, operator_name=operator_name, actor=_actor(request), expected_revision=base)
            return {"assigned_operator": operator_name}

        return self._context_response(request, order, "assign", {}, execute)


class OrderUnassignView(_OrderActionBase):
    intention_operation = "unassign"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        return self._context_response(request, order, "unassign", {}, lambda base: orders_service.unassign_order(order, actor=_actor(request), expected_revision=base))


class OrderCommentView(_OrderActionBase):
    intention_operation = "comment"

    def post(self, request, ref: str):
        order, err = self._get_order(ref)
        if err:
            return err
        note = str(request.data.get("note", "") or "").strip()
        if not note:
            return Response({"detail": "Comentário vazio"}, status=400)
        return self._context_response(request, order, "comment", {"note": note},
            lambda base: orders_service.add_comment(order, note=note, actor=_actor(request), expected_revision=base))


# ── Production action endpoints ───────────────────────────────────────


class _ProductionActionBase(APIView):
    """Shared effective-capability gate for production mutations."""

    permission_classes = [HasProductionCapability]


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Plan (or adjust) production for a recipe/date (matrix cell)",
        responses={200: OpenApiResponse(description="Planned quantity set.")},
    ),
)
class WorkOrderPlanView(_ProductionActionBase):
    required_production_capability = "can_edit_plan"

    def post(self, request):
        body = validated_body(
            request,
            ProductionPlanMutationSerializer,
            projection_kind="board",
            action_kind="plan",
            action_href="/api/v1/backstage/production/plan/",
            action_ref=_plan_action_ref,
        )
        force = body["force"]
        try:
            _require_production_capability(
                request,
                "can_edit_suggested" if body["source"] == "suggested" else "can_edit_planned",
            )
            if Decimal(str(body["quantity"])) == 0:
                # Zerar tira o lote do plano: é cancelar, e cancelar é com quem
                # pode cancelar (P0-1 do plano de excelência da Produção).
                access = getattr(request, "production_access", None) or _resolved_production_access(request)
                if not access.can_void:
                    deny_production_capability("can_void", detail="Cancelar lote é com o gerente.")
            if force:
                _authorize_shortage_override(request, body)
            _require_shortage_override_proof(body)
            output_sku, wo_ref, qty, result = production_service.apply_planned(
                recipe_id=body["recipe_id"],
                quantity=body["quantity"],
                target_date_value=body["target_date"],
                position_ref=body.get("position_ref", ""),
                operator_ref=body.get("operator_ref", ""),
                reason=body.get("reason", ""),
                actor=_production_actor(request),
                force=force,
                source_ref=("formula:suggestion" if body["source"] == "suggested" else "production_matrix"),
                expected_rev=body.get("expected_rev"),
                idempotency_key=body["idempotency_key"],
                work_order_id=body.get("work_order_id"),
                approved_shortage=body.get("_approved_shortage_snapshot"),
                projected_action_proof=body["action_proof"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                can_override_shortage=request.production_access.can_override_shortage,
                projection_generated_at=body.get("projection_generated_at"),
                override_proof=_shortage_override_proof(body, exc),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados de planejamento inválidos.",
            )
        return Response(
            {
                "ok": True,
                "result": result,
                "output_sku": output_sku,
                "wo_ref": wo_ref,
                "quantity": _production_quantity(qty),
                "current": _current_work_order_projection(wo_ref),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Start a planned work order",
        responses={200: OpenApiResponse(description="Work order started.")},
    ),
)
class WorkOrderStartView(_ProductionActionBase):
    required_production_capability = "can_start"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionStartMutationSerializer,
            projection_kind="board",
            action_kind="start",
            action_href=f"/api/v1/backstage/production/{wo_id}/start/",
            action_ref=f"start:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            _require_short_lot_proof(body)
            _require_material_shortage_proof(body)
            wo_ref, quantity = production_service.apply_start(
                work_order_id=wo_id,
                quantity=body["quantity"],
                position_id=body.get("position_id", ""),
                operator_ref=body.get("operator_ref", ""),
                note=body.get("note", ""),
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
                approved_short_lot=body.get("_approved_short_lot_snapshot"),
                approved_material_shortage=body.get("_approved_material_shortage_snapshot"),
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
                override_proof=_shortage_override_proof(body, exc),
                short_lot_action="start",
                purchase_url=purchase_surface_url(request.user),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados inválidos.",
            )
        return Response(
            {
                "ok": True,
                "wo_ref": wo_ref,
                "quantity": _production_quantity(quantity),
                "current": _current_work_order_projection(wo_ref),
            }
        )


def _shortage_auth_refusal(field: str, message: str) -> Response:
    """A recusa da assinatura com a frase do problema no ``detail``.

    O envelope de validação genérico diz "Corrija os campos indicados", e a tela de
    quem autoriza mostraria isso no lugar de "PIN incorreto. Restam 3 tentativas".
    """
    return Response(
        {
            "detail": message,
            "field": field,
            "errors": {field: [message]},
            "error": {
                "code": "validation_error",
                "issues": [{"field": field, "code": "invalid", "message": message}],
            },
        },
        status=400,
    )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Leave a purchase request for the Purchase app (material shortage)",
        responses={200: OpenApiResponse(description="Purchase request recorded.")},
    ),
)
class ProductionPurchaseRequestView(_ProductionActionBase):
    """"Solicitar ao Compras": quem não opera o Compras deixa a falta para quem opera.

    Recebe a prova que a recusa da falta devolveu (o lote e quanto falta de cada
    insumo comprado) e grava a solicitação no cadastro de compra de cada insumo
    (`purchase.internal_requests`). Nada sai para o fornecedor: o Compras vê a
    linha no "Comprar" e decide o pedido. Decisão do dono ao aprovar o WP-F11 (26/11).
    """

    def post(self, request):
        from django.core import signing
        from shopman.craftsman.models import Recipe, WorkOrder

        from shopman.backstage.projections.production import _product_names
        from shopman.backstage.services.purchase import (
            ProductionPurchaseRequestItem,
            request_purchase_from_production,
        )

        access = getattr(request, "production_access", None)
        if access is not None and not (access.can_start or access.can_close_qc):
            return _shortage_auth_refusal("purchase_request_proof", "Quem não abre nem fecha lote não solicita compra.")
        serializer = ProductionPurchaseRequestSerializer(data=request.data)
        if not serializer.is_valid():
            field, messages = next(iter(serializer.errors.items()))
            return _shortage_auth_refusal(field, str(messages[0]))
        try:
            snapshot = signing.loads(
                serializer.validated_data["purchase_request_proof"],
                salt=PURCHASE_REQUEST_SALT,
                max_age=PURCHASE_REQUEST_MAX_AGE_SECONDS,
            )
        except signing.BadSignature:
            return _shortage_auth_refusal(
                "purchase_request_proof", "Este aviso de falta ficou antigo. Tente a ação de novo para ver a falta de agora."
            )
        work_order_ref = snapshot.get("work_order_ref") or ""
        # A falta do lote avulso não tem lote: a prova traz o que se ia produzir.
        output_sku, recipe_name = snapshot.get("output_sku") or "", ""
        if work_order_ref or not output_sku:
            work_order = WorkOrder.objects.select_related("recipe").filter(ref=work_order_ref).first()
            if work_order is None:
                return _shortage_auth_refusal("purchase_request_proof", "Este lote não existe mais. Atualize o painel.")
            output_sku, recipe_name = work_order.output_sku, getattr(work_order.recipe, "name", "")
        else:
            recipe_name = Recipe.objects.filter(output_sku=output_sku, is_active=True).values_list("name", flat=True).first()
        product = _product_names({output_sku}).get(output_sku) or recipe_name or output_sku
        items = [
            ProductionPurchaseRequestItem(sku=str(row["sku"]), quantity=Decimal(str(row["quantity"])), unit=str(row["unit"]))
            for row in snapshot.get("items") or ()
        ]
        requested = request_purchase_from_production(
            work_order_ref=work_order_ref,
            product_name=product,
            items=items,
            user=request.user,
        )
        if not requested:
            return _shortage_auth_refusal("purchase_request_proof", "Nenhum insumo desta falta tem cadastro de compra.")
        logger.info(
            "production_purchase_request operator=%s work_order=%s skus=%s",
            _production_actor(request),
            work_order_ref or f"avulso:{output_sku}",
            ",".join(requested),
        )
        return Response({"requested_skus": requested, "detail": "Solicitado ao Compras."})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Sign a material shortage with the PIN of who may authorize it",
        responses={200: OpenApiResponse(description="Signed shortage proof.")},
    ),
)
class ProductionShortageAuthorizationView(_ProductionActionBase):
    """A Gerente ou o Dono assina a falta de insumo com o próprio PIN (D-042, WP-F11).

    Recebe a prova que a recusa de fechamento devolveu, o usuário escolhido na
    lista e o PIN dele. Devolve a MESMA prova assinada pelo nome de quem autorizou;
    a tentativa de fechar segue pelo caminho de sempre (``force`` + ``override_proof``),
    e o motivo sai do nome, não de texto livre (P1-24). PIN errado conta na
    credencial da pessoa (trava progressiva, como no PDV).
    """

    required_production_capability = "can_close_qc"

    def post(self, request):
        from shopman.backstage.services import operator as operator_service

        serializer = ProductionShortageAuthorizationSerializer(data=request.data)
        if not serializer.is_valid():
            field, messages = next(iter(serializer.errors.items()))
            return _shortage_auth_refusal(field, str(messages[0]))
        data = serializer.validated_data
        proof = data["override_proof"]
        if error := override_proof_error(proof):
            return _shortage_auth_refusal("override_proof", error)
        snapshot = override_shortage_snapshot(proof)
        if not snapshot or snapshot.get("kind") != "material_shortage":
            return _shortage_auth_refusal("override_proof", "Esta autorização não é de falta de insumo. Atualize o painel.")
        if data.get("badge"):
            # O crachá é a posse no lugar do PIN, como no destrave e no PDV.
            user = operator_service.resolve_operator_by_badge(
                data["badge"], required_perm=operator_service.OVERRIDE_PRODUCTION_SHORTAGE
            )
            if user is None:
                return _shortage_auth_refusal("badge", "Crachá não reconhecido, ou de quem não autoriza falta de insumo.")
            return self._signed(proof, user, operator_service)
        user = operator_service.shortage_authorizer(data.get("username", ""))
        if user is None:
            return _shortage_auth_refusal("username", "Esta pessoa não pode autorizar falta de insumo.")
        locked_until = operator_service.pin_locked_until(user)
        if locked_until is not None:
            return _shortage_auth_refusal("pin", operator_service.pin_locked_message(locked_until))
        if not operator_service.verify_shortage_authorizer_pin(user, data.get("pin", "")):
            logger.warning(
                "production_shortage_pin_wrong operator=%s authorizer=%s work_order=%s",
                _production_actor(request),
                user.get_username(),
                snapshot.get("work_order_ref"),
            )
            return _shortage_auth_refusal("pin", operator_service.unlock_refusal_detail(user, badge=False))
        return self._signed(proof, user, operator_service)

    @staticmethod
    def _signed(proof: str, user, operator_service) -> Response:
        signed = authorized_override_proof(proof, authorized_by=user.get_username())
        if signed is None:
            return _shortage_auth_refusal("override_proof", "Autorização de exceção inválida.")
        return Response(
            {
                "override_proof": signed,
                "authorizer_name": operator_service.operator_card(user)["name"],
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Register reusable old dough from a production lot",
        responses={200: OpenApiResponse(description="Old dough stock lot registered.")},
    ),
)
class WorkOrderOldDoughView(_ProductionActionBase):
    required_production_capability = "can_start"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionOldDoughMutationSerializer,
            projection_kind="kds",
            action_kind="register_old_dough",
            action_href=f"/api/v1/backstage/production/{wo_id}/old-dough/",
            action_ref=f"register_old_dough:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            result = production_service.register_old_dough(
                work_order_id=wo_id,
                quantity=body["quantity"],
                unit=body["unit"],
                expiry_date=body["expiry_date"],
                position_ref=body.get("position_ref", ""),
                note=body.get("note", ""),
                actor=_production_actor(request),
                user=request.user,
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados da massa velha inválidos.",
            )
        return Response({"ok": True, **result})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Authorize an execution-only ingredient quantity deviation",
        responses={200: OpenApiResponse(description="Deviation authorized and effective BOM recalculated.")},
    ),
)
class WorkOrderFormulaDeviationView(_ProductionActionBase):
    required_production_capability = "can_override_shortage"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionFormulaDeviationMutationSerializer,
            projection_kind="kds",
            action_kind="authorize_formula_deviation",
            action_href=f"/api/v1/backstage/production/{wo_id}/formula-deviation/",
            action_ref=f"authorize_formula_deviation:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            result = production_service.authorize_formula_deviation(
                work_order_id=wo_id,
                ingredient_ref=body["ingredient_ref"],
                actual_quantity=body["actual_quantity"],
                batch_ref=body.get("batch_ref", ""),
                reason=body["reason"],
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados do desvio inválidos.",
            )
        return Response({"ok": True, **result})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Finish a started work order (force overrides material shortage)",
        responses={200: OpenApiResponse(description="Work order finished.")},
    ),
)
class WorkOrderFinishView(_ProductionActionBase):
    required_production_capability = "can_close_qc"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionFinishMutationSerializer,
            projection_kind="qc",
            action_kind="finish",
            action_href=f"/api/v1/backstage/production/{wo_id}/finish/",
            action_ref=f"finish:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        force = body["force"]
        try:
            if force:
                _authorize_shortage_override(request, body)
            from shopman.craftsman.models import WorkOrder

            work_order = WorkOrder.objects.filter(pk=wo_id).first()
            if work_order is not None and work_order.status not in (
                WorkOrder.Status.FINISHED,
                WorkOrder.Status.VOID,
            ):
                yield_anchor = work_order.started_qty or work_order.quantity
                # Rendeu menos (beta 05/11): vale com a confirmação e o motivo
                # do operador; sem eles, a diferença não pode sumir calada.
                shortfall_explained = body["yield_deviation_confirmed"] and bool(
                    str(body.get("yield_deviation_reason") or "").strip()
                )
                if body["quantity"] < yield_anchor and not shortfall_explained:
                    raise ProductionMutationValidationError(
                        {
                            "quantity": (
                                "O total ficou abaixo do previsto. Lance a perda com o motivo, "
                                "ou confirme que rendeu menos e diga por quê."
                            )
                        }
                    )
            _require_shortage_override_proof(body)
            _require_material_shortage_proof(body)
            _require_short_lot_proof(body)
            current = _current_work_order_projection(wo_id)
            allow_implicit_start = bool(current and current["status"] == "planned")
            if allow_implicit_start:
                _require_production_capability(request, "can_start")
            wo_ref, quantity = production_service.apply_finish(
                work_order_id=wo_id,
                quantity=body["quantity"],
                actor=_production_actor(request),
                force=force,
                # Classificação da fornada (refs de QualityGrade). Opcional: o
                # operador fecha sem pensar e cai no grau padrão do catálogo.
                quality=body.get("quality", ""),
                # Partição explícita (ADR-017): [{quantity, quality_grade_ref,
                # quality_defect_ref, loss}]. Quando presente, `quality` é
                # ignorado; grupo com loss=true é perda declarada com motivo.
                partition=body.get("partition"),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
                override_reason=body.get("reason", ""),
                yield_deviation_confirmed=body["yield_deviation_confirmed"],
                yield_deviation_reason=body.get("yield_deviation_reason", ""),
                allow_implicit_start=allow_implicit_start,
                approved_shortage=body.get("_approved_shortage_snapshot"),
                approved_material_shortage=body.get("_approved_material_shortage_snapshot"),
                approved_short_lot=body.get("_approved_short_lot_snapshot"),
                authorized_by=body.get("_authorized_by", ""),
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                can_override_shortage=request.production_access.can_override_shortage,
                projection_generated_at=body.get("projection_generated_at"),
                override_proof=_shortage_override_proof(body, exc),
                short_lot_action="finish",
                purchase_url=purchase_surface_url(request.user),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados inválidos.",
            )
        return Response(
            {
                "ok": True,
                "wo_ref": wo_ref,
                "quantity": _production_quantity(quantity),
                "current": _current_work_order_projection(wo_ref),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Confirm the effective quality of a finished production batch",
        responses={200: OpenApiResponse(description="Quality review recorded and customer alerts reconciled.")},
    ),
)
class WorkOrderQualityReviewView(_ProductionActionBase):
    required_production_capability = "can_correct_qc"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionQualityReviewMutationSerializer,
            projection_kind="qc",
            action_kind="review_qc",
            action_href=f"/api/v1/backstage/production/{wo_id}/quality-review/",
            action_ref=f"review_qc:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            work_order = production_service.apply_quality_review(
                work_order_id=wo_id,
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response(
            {
                "ok": True,
                "wo_ref": work_order.ref,
                "quantity": _production_quantity(work_order.finished or 0),
                "current": _current_work_order_projection(work_order.pk),
            }
        )


def _quality_review_batch_action_ref(body: dict) -> str:
    from shopman.backstage.projections.production import quality_review_batch_ref

    return quality_review_batch_ref(body["items"])


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Confirm the quality of every clean finished batch of a day at once (all or nothing)",
        responses={200: OpenApiResponse(description="Quality review recorded for every batch in the set.")},
    ),
)
class WorkOrderQualityReviewBatchView(_ProductionActionBase):
    required_production_capability = "can_correct_qc"

    def post(self, request):
        body = validated_body(
            request,
            ProductionQualityReviewBatchMutationSerializer,
            projection_kind="qc",
            action_kind="review_qc_batch",
            action_href="/api/v1/backstage/production/quality-review/batch/",
            action_ref=_quality_review_batch_action_ref,
        )
        for item in body["items"]:
            _require_projected_work_order(
                request,
                item["work_order_id"],
                committed_replay=body.get("_committed_replay", False),
            )
        try:
            work_orders = production_service.apply_quality_review_batch(
                items=body["items"],
                target_date=body["target_date"],
                actor=_production_actor(request),
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response(
            {
                "ok": True,
                "reviewed_count": len(work_orders),
                "current": [_current_work_order_projection(work_order.pk) for work_order in work_orders],
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Correct the effective quality of a finished production batch",
        responses={200: OpenApiResponse(description="Quality correction recorded and stock reclassified.")},
    ),
)
class WorkOrderQualityCorrectionView(_ProductionActionBase):
    required_production_capability = "can_correct_qc"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionQualityCorrectionMutationSerializer,
            projection_kind="qc",
            action_kind="correct_qc",
            action_href=f"/api/v1/backstage/production/{wo_id}/quality-correction/",
            action_ref=f"correct_qc:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            work_order = production_service.apply_quality_correction(
                work_order_id=wo_id,
                partition=body["partition"],
                reason=body["reason"],
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response(
            {
                "ok": True,
                "wo_ref": work_order.ref,
                "quantity": _production_quantity(work_order.finished or 0),
                "current": _current_work_order_projection(work_order.pk),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Quick-finish a recipe (plan + finish in one step)",
        responses={200: OpenApiResponse(description="Work order finished.")},
    ),
)
class WorkOrderQuickFinishView(_ProductionActionBase):
    required_production_capability = "can_quick_finish"

    def post(self, request):
        body = validated_body(
            request,
            ProductionQuickFinishMutationSerializer,
            projection_kind="qc",
            action_kind="quick_finish",
            action_href="/api/v1/backstage/production/quick-finish/",
            action_ref=lambda payload: f"quick_finish:{payload['recipe_id']}",
        )
        try:
            force = body["force"]
            if force:
                _authorize_shortage_override(request, body)
            _require_shortage_override_proof(body)
            _require_material_shortage_proof(body)
            _require_short_lot_proof(body)
            _, wo_ref, qty = production_service.apply_quick_finish(
                recipe_id=body["recipe_id"],
                quantity=body["quantity"],
                position_id=body.get("position_id", ""),
                actor=_production_actor(request),
                # Fornada avulsa fechada pelo quiosque de QC: mesma
                # partição do finish normal (ADR-017 §4).
                partition=body.get("partition"),
                force=force,
                idempotency_key=body["idempotency_key"],
                override_reason=body.get("reason", ""),
                projected_action_proof=body["action_proof"],
                approved_shortage=body.get("_approved_shortage_snapshot"),
                approved_material_shortage=body.get("_approved_material_shortage_snapshot"),
                approved_short_lot=body.get("_approved_short_lot_snapshot"),
                authorized_by=body.get("_authorized_by", ""),
                target_date=date.fromisoformat(projection_revision_scope(body["source_revision"])[1]),
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                can_override_shortage=request.production_access.can_override_shortage,
                projection_generated_at=body.get("projection_generated_at"),
                override_proof=_shortage_override_proof(body, exc),
                short_lot_action="finish",
                purchase_url=purchase_surface_url(request.user),
            )
        except ValueError as exc:
            return _production_validation_error_response(
                exc,
                fallback="Dados inválidos.",
            )
        return Response(
            {
                "ok": True,
                "wo_ref": wo_ref,
                "quantity": _production_quantity(qty),
                "current": _current_work_order_projection(wo_ref),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Void (cancel) a work order",
        responses={200: OpenApiResponse(description="Work order voided.")},
    ),
)
class WorkOrderVoidView(_ProductionActionBase):
    required_production_capability = "can_void"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionVoidMutationSerializer,
            projection_kind=("board", "kds"),
            action_kind="void",
            action_href=f"/api/v1/backstage/production/{wo_id}/void/",
            action_ref=f"void:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            ref = production_service.apply_void(
                wo_id,
                actor=_production_actor(request),
                reason=body["reason"],
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response({"ok": True, "wo_ref": ref, "current": _current_work_order_projection(ref)})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Declare oven-in for a work order (arm = enfornou)",
        responses={200: OpenApiResponse(description="Oven run opened.")},
    ),
)
class WorkOrderOvenArmView(_ProductionActionBase):
    required_production_capability = "can_record_oven_fact"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionOvenArmMutationSerializer,
            projection_kind="qc",
            action_kind="oven_arm",
            action_href=f"/api/v1/backstage/production/{wo_id}/oven/arm/",
            action_ref=f"oven_arm:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            run = production_service.apply_oven_arm(
                work_order_id=wo_id,
                planned_seconds=body["planned_seconds"],
                operator_ref=body.get("operator_ref", ""),
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response(
            {
                "ok": True,
                "run_id": run.pk,
                "run_status": run.status,
                "current": _current_work_order_projection(wo_id),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Declare oven-out for a work order (Concluir = retirou)",
        responses={200: OpenApiResponse(description="Oven run concluded (or nothing to measure).")},
    ),
)
class WorkOrderOvenConcludeView(_ProductionActionBase):
    required_production_capability = "can_record_oven_fact"

    def post(self, request, wo_id: int):
        body = validated_body(
            request,
            ProductionOvenConcludeMutationSerializer,
            projection_kind="qc",
            action_kind="oven_conclude",
            action_href=f"/api/v1/backstage/production/{wo_id}/oven/conclude/",
            action_ref=f"oven_conclude:{wo_id}",
            work_order_id=wo_id,
        )
        _require_projected_work_order(
            request,
            wo_id,
            committed_replay=body.get("_committed_replay", False),
        )
        try:
            run = production_service.apply_oven_conclude(
                work_order_id=wo_id,
                actor=_production_actor(request),
                expected_rev=body["expected_rev"],
                idempotency_key=body["idempotency_key"],
            )
        except ProductionError as exc:
            return _production_error_response(
                exc,
                idempotency_key=body["idempotency_key"],
                projection_generated_at=body.get("projection_generated_at"),
            )
        return Response(
            {
                "ok": True,
                "measured": True,
                "run_id": run.pk,
                "run_status": run.status,
                "current": _current_work_order_projection(wo_id),
            }
        )


# ── POS cash shift endpoints ──────────────────────────────────────────


#: Quantos PINs de gerente errados um operador digita antes de o PDV parar de
#: conferir (P2-12). O gerente trava no quinto erro (``DOORMAN.PIN_MAX_ATTEMPTS``), e
#: a conferência do PIN não gravava quem errou: a Caixa, sozinha, travava quem
#: autoriza. Com o teto abaixo do do gerente, o operador para antes, e cada erro fica
#: no log com quem digitou e para quem. A conta mora no mesmo rate-limit do
#: destrave do operador (``django_ratelimit``, cache compartilhado em produção).
MANAGER_PIN_OPERATOR_RATE = "3/15m"
MANAGER_PIN_OPERATOR_GROUP = "pos.manager_pin.wrong"
MANAGER_PIN_THROTTLED_DETAIL = (
    "Três PINs de gerente errados em 15 minutos. Espere ou peça ao gerente para assinar com o crachá."
)


def _pin_do_gerente(approval) -> str:
    """O gerente cujo PIN veio na aprovação, ou ``""`` (crachá e aprovação vazia não contam)."""
    if not isinstance(approval, dict) or str(approval.get("badge") or "").strip():
        return ""
    username = str(approval.get("username") or "").strip()
    return username if username and str(approval.get("pin") or "") else ""


def _uso_do_pin_errado(request, *, contar: bool) -> dict:
    from django_ratelimit.core import get_usage

    return get_usage(
        request, group=MANAGER_PIN_OPERATOR_GROUP, key="user",
        rate=MANAGER_PIN_OPERATOR_RATE, increment=contar,
    ) or {}


def _orcamento_de_pin_esgotado(request, approval) -> Response | None:
    """A recusa ANTES de conferir, quando este operador já errou o PIN demais."""
    if not _pin_do_gerente(approval):
        return None
    uso = _uso_do_pin_errado(request, contar=False)
    if not uso or int(uso.get("count") or 0) < int(uso.get("limit") or 0):
        return None
    logger.warning(
        "pos_manager_pin_throttled operator=%s manager=%s path=%s",
        _actor(request), _pin_do_gerente(approval), request.path,
    )
    return Response(
        {
            "detail": MANAGER_PIN_THROTTLED_DETAIL,
            "field": "manager_approval",
            "errors": {"manager_approval": [MANAGER_PIN_THROTTLED_DETAIL]},
            "error": {
                "code": "manager_approval_throttled",
                "message": MANAGER_PIN_THROTTLED_DETAIL,
                "field": "manager_approval",
                "focus": "approval",
                "recovery": "Espere ou use o crachá do gerente.",
            },
        },
        status=429,
    )


def _conta_pin_do_gerente(request, approval, resposta: Response) -> Response:
    """Grava o PIN errado na conta de quem DIGITOU, e no log com o nome do gerente."""
    gerente = _pin_do_gerente(approval)
    if not gerente:
        return resposta
    dados = resposta.data if isinstance(resposta.data, dict) else {}
    erro = dados.get("error") if isinstance(dados.get("error"), dict) else {}
    if erro.get("code") == "manager_approval_invalid":
        uso = _uso_do_pin_errado(request, contar=True)
        logger.warning(
            "pos_manager_pin_wrong operator=%s manager=%s path=%s wrong_in_window=%s",
            _actor(request), gerente, request.path, uso.get("count"),
        )
    return resposta


#: Escopo da trava das mutações de dinheiro do caixa, na `IdempotencyKey` do
#: orderman — a mesma tabela do commit de sessão, do replay de webhook e do submit
#: do PDV. Nenhum modelo novo, nenhuma migração.
CASH_IDEMPOTENCY_SCOPE = "pos.cash"


def _acknowledged_pending(raw) -> list[str]:
    """As chaves do pendurado que a tela mostrou a quem fecha; lixo vira lista vazia."""
    if not isinstance(raw, (list, tuple)):
        return []
    return [str(key) for key in raw if isinstance(key, str) and key.strip()][:500]


def _falha_do_caixa(exc, padrao: str) -> Response:
    """A resposta certa quando uma mutação de caixa não deu.

    ⚠️ O ``except Exception`` de cada view devolvia 400 para tudo, e engolia a
    ambiguidade de gaveta antes que ela chegasse a qualquer lugar. 400 diz "seu pedido
    está errado"; aqui o pedido está certo e o ESTADO da loja é que é ambíguo — mais de
    uma gaveta ativa e ninguém disse qual. O operador não tem o que corrigir no que
    mandou, então a resposta é 409, com o campo que falta nomeado.

    ⚠️ E devolvia ``str(exc)`` para QUALQUER exceção (P1-9 do plano de excelência do
    PDV): erro de banco, ``KeyError`` ou bug chegavam ao balcão como texto de
    programador, com 400, e o operador lia "seu pedido está errado" sobre uma falha
    que era do sistema. Agora são três casos, todos no dialeto ``{detail, field,
    errors}`` (``docs/reference/errors.md``):

    - ``APIException`` (a estação que não confere, por exemplo): o status e o
      ``detail`` dela, com ``field``/``errors`` quando ela nomeia o campo;
    - recusa de negócio (as famílias com texto para a tela, mais ``POSError`` do
      backstage): 400 (409 na gaveta ambígua) com a frase do serviço;
    - qualquer outra coisa é falha do SISTEMA: 500, com ``padrao`` (a frase do gesto
      que não aconteceu), e o texto da exceção só no log, com o traceback.
    """
    from rest_framework.exceptions import APIException, ValidationError

    from shopman.shop.api_errors import validation_error_payload

    if isinstance(exc, ValidationError):
        return Response(validation_error_payload(exc.detail), status=exc.status_code)
    if isinstance(exc, APIException):
        dados = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
        corpo = dict(dados)
        corpo["detail"] = str(corpo.get("detail") or padrao)
        return Response(_no_dialeto(corpo), status=exc.status_code)
    if isinstance(exc, POSTerminalAmbiguous):
        return Response(_no_dialeto({"detail": str(exc), "field": "terminal_ref"}), status=409)
    if isinstance(exc, ObjectDoesNotExist):
        return Response({"detail": padrao}, status=404)
    if isinstance(exc, POSError):
        return Response({"detail": str(exc) or padrao}, status=400)
    if _recusa_de_negocio(exc):
        return Response(
            {"detail": public_error_detail(exc, padrao), "error": named_error_payload(exc, code="cash_refused")},
            status=400,
        )
    logger.exception("pos_cash_unexpected_error type=%s", type(exc).__name__)
    return Response(
        {"detail": padrao, "error": {"code": "cash_system_error", "message": padrao}},
        status=500,
    )


def _recusa_de_negocio(exc) -> bool:
    """A exceção nasce com frase humana para a tela? (A mesma régua de ``public_error_detail``.)"""
    return is_public_error(exc)


def _resposta_no_dialeto(resposta: Response) -> Response:
    """A recusa de uma mutação de caixa sai no dialeto canônico (ver ``_no_dialeto``)."""
    if isinstance(resposta.data, dict) and resposta.data.get("detail"):
        resposta.data = _no_dialeto(dict(resposta.data))
    return resposta


def _no_dialeto(corpo: dict) -> dict:
    """Completa uma recusa no dialeto canônico ``{detail, field, errors}``.

    O PDV fala um superset (``error: {code, field, focus, recovery}``), e um front
    que só lê o canônico perdia o campo quando ele vinha só dentro de ``error``
    (#2347). Aqui o ``field`` sobe para o topo e ``errors`` ganha a frase sob o
    campo. Nada é removido: ``error`` continua inteiro para quem o lê.
    """
    detail = str(corpo.get("detail") or "")
    erro = corpo.get("error") if isinstance(corpo.get("error"), dict) else {}
    campo = corpo.get("field") or erro.get("field") or ""
    if campo:
        corpo["field"] = str(campo)
        erros = corpo.get("errors") if isinstance(corpo.get("errors"), dict) else {}
        erros.setdefault(str(campo), [detail])
        corpo["errors"] = erros
    elif "field" in corpo and not corpo["field"]:
        corpo.pop("field")
    return corpo


def _cash_idempotent(request, *, acao: str, executar, porta=None):
    """Efeito interno e recibo compartilham a transação e o conteúdo da tentativa."""
    return _local_idempotent(
        request,
        scope=f"{CASH_IDEMPOTENCY_SCOPE}.{acao}",
        terminal_ref=_terminal_do_pedido(request),
        executar=executar,
        porta=porta,
    )


#: Escopo da trava de replay das mutações do PDV que não são do caixa (hoje,
#: cancelar venda recente). Mesma tabela ``IdempotencyKey``, outro escopo.
POS_IDEMPOTENCY_SCOPE = "pos.sale"
TENTATIVA_DE_OUTRO = {"detail": "Esta tentativa pertence a outro conteúdo ou operador. Confira o resultado.",
    "error": {"code": "idempotency_conflict"}}


def _local_idempotent(request, *, scope: str, executar, terminal_ref: str = "", porta=None):
    """Claim + replay por ``client_request_id`` de uma mutação local do PDV.

    O mesmo ``client_request_id`` com o mesmo conteúdo devolve a resposta
    gravada da primeira vez, sem executar de novo; recusa (status >= 300) não
    queima a chave, e a próxima tentativa executa. O caixa usa com o terminal
    da estação na impressão digital; o cancelamento de venda, sem ele.

    Antes de conferir o PIN do gerente, o orçamento de PINs errados de quem digita
    (``_orcamento_de_pin_esgotado``, P2-12); depois, a conta do erro ou do acerto.
    """
    from shopman.shop.services.remote_mutations import mutation_fingerprint

    chave =str(request.data.get("client_request_id") or "").strip()
    if not chave or len(chave) > 128:
        return Response({"detail": "Identifique a tentativa antes de registrar.", "field": "client_request_id",
            "errors": {"client_request_id": ["Identifique a tentativa antes de registrar."]},
            "error": {"code": "client_request_id_required"}}, status=422)
    # ``acknowledged_pending`` (o pendurado que a tela mostrou no fechamento, WP-E11)
    # fica fora como a assinatura: conferir a lista de novo é o mesmo fechamento.
    payload = {
        k: v for k, v in request.data.items()
        if k not in {"client_request_id", "manager_approval", "acknowledged_pending"}
    }
    fingerprint = mutation_fingerprint({"actor": request.user.pk, "terminal": terminal_ref,
        "path": request.path, "payload": payload})
    if porta is not None and (resposta := _antes_do_pin(porta, scope=scope, chave=chave, fingerprint=fingerprint)):
        return resposta

    aprovacao = request.data.get("manager_approval")
    esgotado = _orcamento_de_pin_esgotado(request, aprovacao)
    if esgotado is not None:
        return esgotado
    return _conta_pin_do_gerente(
        request, aprovacao, _local_idempotent_com_pin(request, scope=scope, chave=chave,
                                                      fingerprint=fingerprint, executar=executar),
    )


def _antes_do_pin(porta, *, scope: str, chave: str, fingerprint: str) -> Response | None:
    """O recibo fala primeiro (o idêntico recebe o que gravou; outro conteúdo é conflito); só a chave nova ouve a ``porta``."""
    from shopman.shop.services.remote_mutations import RemoteMutationConflict, lookup_local_mutation
    recusa = None
    try:
        porta()
    except PosIntentError as exc:
        recusa = Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
    # A porta roda antes só para a leitura: se foi este mesmo pedido que mudou o caixa, o recibo já está gravado.
    try:
        recibo = lookup_local_mutation(scope=scope, key=chave, fingerprint=fingerprint)
    except RemoteMutationConflict:
        return Response(TENTATIVA_DE_OUTRO, status=409)
    return Response(recibo.response_body["data"], status=recibo.response_code) if recibo else recusa


def _local_idempotent_com_pin(request, *, scope: str, chave: str, fingerprint: str, executar):
    """O claim da tentativa, com o PIN do gerente conferido fora da transação."""
    from shopman.shop.services.remote_mutations import (
        RemoteMutationConflict,
        RemoteMutationInProgress,
        run_idempotent_mutation,
    )

    class CashMutationRejected(Exception):
        def __init__(self, response):
            self.response = response

    def _executar_para_o_claim():
        resposta = executar()
        if resposta.status_code >= 300:
            raise CashMutationRejected(resposta)
        return ({"status": resposta.status_code, "data": resposta.data}, resposta.status_code)

    try:
        # O PIN de gerente se confere aqui, FORA da transação da mutação: a recusa
        # desfaz tudo o que a mutação gravou, e o erro do PIN ia junto (a trava
        # nunca armava). Ver `manager_pin_checked_before_transaction`.
        with pos_tabs_service.manager_pin_checked_before_transaction(request.data.get("manager_approval")):
            resultado = run_idempotent_mutation(
                scope=scope,
                key=chave,
                fingerprint=fingerprint,
                execute=_executar_para_o_claim,
            )
    except CashMutationRejected as exc:
        return _resposta_no_dialeto(exc.response)
    except RemoteMutationConflict:
        return Response(TENTATIVA_DE_OUTRO, status=409)
    except RemoteMutationInProgress:
        return Response(
            {
                "detail": "Este lançamento já está sendo registrado. Aguarde um instante.",
                "error": {
                    "code": "cash_mutation_in_progress",
                    "message": "Este lançamento já está sendo registrado.",
                    "focus": "cash",
                    "recovery": "Aguarde a confirmação antes de tentar de novo.",
                },
            },
            status=409,
        )

    corpo = resultado.response_body or {}
    return Response(corpo.get("data"), status=int(corpo.get("status") or 200))


def _cash_remote_idempotent(request, *, acao: str, executar):
    """Reserva uma tentativa antes de I/O e mantém rede fora de transação longa.

    A mutação local chamada por ``executar`` ainda usa ``_cash_idempotent``;
    este recibo externo é o orquestrador recuperável do trecho com provedor.
    """
    from shopman.shop.services.remote_mutations import (
        RemoteMutationConflict,
        RemoteMutationInProgress,
        run_idempotent_mutation,
    )

    terminal_ref = _terminal_do_pedido(request)
    chave = str(request.data.get("client_request_id") or "").strip()
    if not chave or len(chave) > 128:
        return Response({"detail": "Identifique a tentativa antes de registrar.", "field": "client_request_id",
            "errors": {"client_request_id": ["Identifique a tentativa antes de registrar."]},
            "error": {"code": "client_request_id_required"}}, status=422)
    payload = {k: v for k, v in request.data.items() if k not in {"client_request_id", "manager_approval"}}
    intention = {"actor": request.user.pk, "terminal": terminal_ref, "path": request.path, "payload": payload}

    class CashMutationRejected(Exception):
        def __init__(self, response):
            self.response = response

    def _executar_para_o_claim():
        resposta = executar()
        if resposta.status_code >= 300:
            raise CashMutationRejected(resposta)
        return ({"status": resposta.status_code, "data": resposta.data}, resposta.status_code)

    try:
        resultado = run_idempotent_mutation(
            scope=f"{CASH_IDEMPOTENCY_SCOPE}.{acao}.remote",
            key=chave,
            payload=intention,
            in_progress_ttl=timedelta(minutes=15),
            execute=_executar_para_o_claim,
        )
    except CashMutationRejected as exc:
        return _resposta_no_dialeto(exc.response)
    except RemoteMutationConflict:
        return Response({"detail": "Esta tentativa pertence a outro conteúdo ou operador. Confira o resultado.",
            "error": {"code": "idempotency_conflict"}}, status=409)
    except RemoteMutationInProgress:
        return Response({"detail": "Este lançamento já está sendo registrado. Aguarde um instante.",
            "error": {"code": "cash_mutation_in_progress"}}, status=409)

    corpo = resultado.response_body or {}
    return Response(corpo.get("data"), status=int(corpo.get("status") or 200))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Open cash shift",
        responses={200: OpenApiResponse(description="Cash shift opened.")},
    ),
)
class POSCashOpenView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar():
            amount = request.data.get("opening_amount", "0")
            try:
                session = pos_service.open_cash_shift(
                    operator=request.user,
                    opening_amount_raw=str(amount),
                    terminal_ref=_terminal_do_pedido(request),
                )
            except POSError as exc:
                # Gaveta já aberta não é erro: o serviço devolve o turno dela.
                message = str(exc) or "Falha ao abrir caixa."
                return Response(
                    {
                        "detail": message,
                        "error": {
                            "code": "cash_shift_open_failed",
                            "message": message,
                            "field": "opening_amount",
                            "focus": "cash",
                            "recovery": "Corrija os dados de abertura do caixa e tente novamente.",
                        },
                    },
                    status=400,
                )
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_cash_shift_open_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu abrir o caixa.")
            return Response({
                "ok": True, "shift_id": session.pk, "terminal_ref": session.terminal.ref,
                "float_q": pos_service.recorded_float_q(session),
            })

        return _cash_idempotent(request, acao="open_cash_shift", executar=lambda: _executar())


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Correct the opening float before the first sale",
        responses={200: OpenApiResponse(description="Opening float corrected.")},
    ),
)
class POSCashFloatCorrectionView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        shown = (request.data.get("shift"), request.data.get("previous_q"))
        def _executar():
            try:
                entry = cash_float.correct(
                    operator=request.user,
                    amount_q=request.data.get("amount_q"),
                    reason=request.data.get("reason"),
                    shown=shown,
                    manager_approval=request.data.get("manager_approval"),
                    terminal_ref=_terminal_do_pedido(request),
                )
            # O desafio de PIN chega à tela COM o código, para o PDV abrir "Quem autoriza?".
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_cash_float_correction_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu corrigir o fundo de troco.")
            return Response({"ok": True, "previous_q": entry.payload["previous_q"], "float_q": entry.payload["corrected_q"], "reason": entry.payload["reason"]})

        return _cash_idempotent(request, acao="correct_cash_float", executar=lambda: _executar(),
            porta=lambda: cash_float.require_shown(pos_service.current_shift(_terminal_do_pedido(request), strict=True), shown))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Close cash shift",
        responses={200: OpenApiResponse(description="Cash shift closed.")},
    ),
)
class POSCashCloseView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar():
            from shopman.backstage.services.exceptions import POSClosePending, POSPermissionError

            amount = request.data.get("closing_amount", "0")
            notes = (request.data.get("notes") or "").strip()
            try:
                result = pos_service.close_cash_shift(
                    actor_user=request.user,
                    closing_amount_raw=str(amount),
                    notes=notes,
                    terminal_ref=_terminal_do_pedido(request),
                    manager_approval=request.data.get("manager_approval"),
                    acknowledged_pending=_acknowledged_pending(request.data.get("acknowledged_pending")),
                    noncash_count=request.data.get("noncash_count"),
                )
            except POSClosePending as exc:
                # O pendurado que a tela ainda não mostrou (WP-E11): 409 com a lista,
                # para o PDV reler e nomear cada item antes de quem fecha confirmar.
                return Response(
                    {
                        "detail": str(exc),
                        "error": {"code": "cash_close_pending", "message": str(exc), "pendencies": exc.pendencies},
                    },
                    status=409,
                )
            # Venda sem conexão "a conferir": o desafio do gerente chega à tela COM
            # o código, para o PDV abrir "Quem autoriza?" em vez de um toast.
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except POSPermissionError as exc:
                # Fechar o caixa é da gerência (decisão de 21/08). O balcão precisa
                # distinguir "sem permissão" de "falhou" para pedir a gerente em vez
                # de tentar de novo — por isso o código estável, não só o 400.
                return Response(
                    {"detail": str(exc), "error": {"code": "cash_close_forbidden", "message": str(exc)}},
                    status=403,
                )
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_cash_shift_close_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu fechar o caixa.")
            return Response({"ok": True, "result": _cash_shift_result(result) if result else None})

        return _cash_idempotent(request, acao="close_cash_shift", executar=lambda: _executar())


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Register cash movement (sangria/suprimento)",
        responses={200: OpenApiResponse(description="Movement registered.")},
    ),
)
class POSMovementView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar():
            kind = (request.data.get("kind") or "").strip()
            amount = request.data.get("amount", "0")
            reason = (request.data.get("reason") or "").strip()
            if kind not in {"sangria", "suprimento"}:
                return Response(
                    _no_dialeto({"detail": "Escolha entrada ou saída de caixa.", "field": "kind"}), status=400,
                )
            try:
                entry = pos_service.register_cash_movement(
                    operator=request.user,
                    movement_type=kind,
                    amount_raw=str(amount),
                    reason=reason,
                    manager_approval=request.data.get("manager_approval"),
                    terminal_ref=_terminal_do_pedido(request),
                )
            # O desafio de PIN da retirada precisa chegar à tela COM o código, para o
            # PDV abrir o diálogo do gerente em vez de mostrar um toast sem saída.
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_cash_movement_failed user=%s kind=%s", _actor(request), kind, exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu registrar o movimento no livro-caixa.")
            return Response({"ok": True, "entry_id": getattr(entry, "pk", None)})

        return _cash_idempotent(request, acao="cash_movement", executar=lambda: _executar())


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Cash movement receipt bytes (ESC/POS, base64) for the counter agent",
        responses={200: OpenApiResponse(description="Receipt payload.")},
    ),
    post=extend_schema(
        tags=["backstage"],
        summary="Record whether the receipt actually printed",
        responses={200: OpenApiResponse(description="Result recorded.")},
    ),
)
class POSCashReceiptView(APIView):
    """O papel da sangria: o servidor compõe, a tela relaia, o balcão responde.

    ⚠️ O `POST` existe porque **só o balcão sabe se imprimiu** — quem manda ao
    agente é o navegador. Sem ele, o registro ficaria "sem confirmação" para
    sempre e papel que faltou pareceria papel que alguém escondeu.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request, entry_id: int):
        reprint = str(request.query_params.get("reprint") or "").lower() in {"1", "true", "on"}
        # A gaveta do comprovante é a da ESTAÇÃO, como na leitura X: o query param
        # só confere. Ele escolhia a gaveta, e o balcão 1 reimprimia a sangria do 2.
        terminal_ref, refusal = _terminal_da_leitura(request)
        if refusal is not None:
            return refusal
        try:
            payload = pos_service.cash_movement_receipt_payload(
                operator=request.user,
                entry_id=entry_id,
                reprint=reprint,
                terminal_ref=terminal_ref,
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_receipt_payload_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao montar o comprovante.")}, status=400)
        return Response(payload)

    def post(self, request, entry_id: int):
        data = request.data  # fora do try: a recusa do leitor não vira falha do comprovante
        try:
            result = pos_service.record_receipt_result(
                operator=request.user,
                entry_id=entry_id,
                status=(data.get("status") or "").strip(),
                detail=request.data.get("detail") or "",
                terminal_ref=_terminal_do_pedido(request),
                reprint=request.data.get("reprint") is True,
                job_id=str(request.data.get("job_id") or ""),
                paper_reason=str(request.data.get("paper_reason") or ""),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_receipt_result_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao registrar o comprovante.")}, status=400)
        return Response({"ok": True, "receipt_status": str((result.payload or {}).get("status") or "")})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Open the cash drawer (sale or no-sale), locally or through the counter relay",
        responses={200: OpenApiResponse(description="Opening recorded; relay pulse queued when asked.")},
    ),
)
class POSCashDrawerOpenView(APIView):
    """Toda abertura de gaveta pedida por um operador, com autoria.

    Dois caminhos, um registro (``services/drawer_pulse.open_drawer``):

    * ``via=local`` — o navegador do Balcão chuta pelo agente da própria máquina,
      e só depois do ``ok`` daqui, para não existir gaveta aberta sem linha;
    * ``via=relay`` — o tablet (ou qualquer posto que não alcança o agente) pede,
      e o servidor põe o pulso na fila do relay do terminal. A resposta traz o
      ``pulse`` para a tela acompanhar em ``drawer-pulse/<ref>/``.

    ``purpose=sale`` exige o pedido cujo dinheiro entrou nesta gaveta;
    ``purpose=no_sale`` exige o motivo. A permissão é a dos movimentos de caixa.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        from shopman.backstage.services import drawer_pulse

        data = request.data
        try:
            entry, job = drawer_pulse.open_drawer(
                operator=request.user,
                terminal_ref=_terminal_do_pedido(request),
                purpose=str(data.get("purpose") or drawer_pulse.PURPOSE_NO_SALE),
                order_ref=str(data.get("order_ref") or ""),
                reason=str(data.get("reason") or ""),
                via=str(data.get("via") or drawer_pulse.VIA_LOCAL),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_open_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar a abertura da gaveta.")
        body = {"ok": True, "entry_id": entry.pk, "pulse": None}
        if job is not None:
            state = drawer_pulse._state_of(job)
            body["pulse"] = {"ref": state.ref, "state": state.state, "message": state.message}
        return Response(body)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Read where a relay drawer pulse is (sending, sent, failed, expired, uncertain)",
        responses={200: OpenApiResponse(description="Pulse state.")},
    ),
)
class POSCashDrawerPulseView(APIView):
    """O tablet acompanha o pulso que pediu até o agente responder ou o prazo vencer."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request, ref):
        from shopman.backstage.services import drawer_pulse

        try:
            state = drawer_pulse.pulse_state(ref=ref, terminal_ref=_terminal_do_pedido(request))
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_pulse_read_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não achou o pedido de abrir a gaveta.")
        return Response({"pulse": {"ref": state.ref, "state": state.state, "message": state.message}})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Record that someone opened the drawer-lock PIN screen",
        responses={200: OpenApiResponse(description="Attempt recorded.")},
    ),
)
class POSCashDrawerUnlockAttemptView(APIView):
    """Alguém abriu a tela de PIN da trava — inclusive quem desistiu.

    A saída de emergência é escondida de propósito (mostrar o botão ensina o
    bypass), e por isso quem a PROCURA é sinal. Registrar só o destrave que deu
    certo apagaria o padrão que mais interessa: quem tenta e desiste.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.record_unlock_attempt(
                operator=request.user,
                outcome=str(request.data.get("outcome") or "opened"),
                terminal_ref=_terminal_do_pedido(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_unlock_attempt_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar a tentativa.")
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Report a drawer left open between sales",
        responses={200: OpenApiResponse(description="Alert raised.")},
    ),
)
class POSCashDrawerLeftOpenView(APIView):
    """A gaveta ficou aberta entre vendas, além do limiar configurado.

    A trava cobre o instante da venda; isto cobre a hora morta. Quem conta o
    tempo é a página (o sensor vive na loopback do balcão), e o limiar vem da
    projeção — decisão do dono, não constante de código.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.report_drawer_left_open(
                operator=request.user,
                minutes=request.data.get("minutes") or 0,
                terminal_ref=_terminal_do_pedido(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_left_open_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar a gaveta aberta.")
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Record how long the drawer stayed open and how the block ended",
        responses={200: OpenApiResponse(description="Block recorded.")},
    ),
)
class POSCashDrawerBlockView(APIView):
    """O bloqueio por gaveta aberta terminou: quanto durou e como acabou.

    Com a trava dura, quem libera é o mundo físico — o bloqueio cai quando o
    sensor diz que a gaveta fechou. Isso torna a duração mensurável pela
    primeira vez: no desenho antigo o PIN cortava a medição no meio.

    Não segura nada: a venda já andou quando isto é chamado, e o dado de B.I.
    nunca pode custar uma venda.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.record_drawer_block(
                operator=request.user,
                duration_ms=request.data.get("duration_ms"),
                outcome=str(request.data.get("outcome") or "closed"),
                drawer_raw=str(request.data.get("drawer_raw") or ""),
                terminal_ref=_terminal_do_pedido(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_block_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar o bloqueio.")
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Report that the drawer sensor stopped answering on a calibrated station",
        responses={200: OpenApiResponse(description="Blindness recorded.")},
    ),
)
class POSCashDrawerBlindView(APIView):
    """A trava da gaveta caiu numa estação que TINHA medição.

    A trava falha aberta de propósito — sensor ruim nunca pode parar o balcão
    com fila de cliente na frente. O preço dessa escolha era a fuga mais barata
    contra ela: puxar o cabo da gaveta desligava a proteção para sempre, em
    silêncio. Este endpoint é o barulho. A venda já seguiu quando ele é
    chamado; ele não segura nada e não pode segurar.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.report_drawer_blind(
                operator=request.user,
                reason=str(request.data.get("reason") or ""),
                terminal_ref=_terminal_do_pedido(request),
                cause=str(request.data.get("cause") or "no_answer"),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_blind_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar o sensor da gaveta.")
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Report that a sale started with the drawer lock off",
        responses={200: OpenApiResponse(description="Lock-off recorded (once per shift and cause).")},
    ),
)
class POSCashDrawerLockOffView(APIView):
    """A venda começou com a trava da gaveta desligada (DEV-2026-1486): fato e alerta, nunca segura a venda."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.report_drawer_lock_off(
                operator=request.user,
                cause=str(request.data.get("cause") or ""),
                reason=str(request.data.get("reason") or ""),
                terminal_ref=_terminal_do_pedido(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_lock_off_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu registrar a trava da gaveta desligada.")
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Manager unlocks the next sale while the drawer is still open",
        responses={200: OpenApiResponse(description="Unlock recorded.")},
    ),
)
class POSCashDrawerUnlockView(APIView):
    """A trava da gaveta é do PDV; o destrave passa por aqui para ficar no livro.

    O PDV recusa iniciar a próxima venda enquanto SABE que a gaveta está aberta
    (quem lê o sensor é a página, pelo agente do balcão; o servidor não alcança).
    O gerente libera com PIN, mesmo desafio da sangria, e a liberação vira
    lançamento ``drawer_unlock`` com quem, para quem e quando. Sem este
    registro, o destrave seria a única exceção do caixa que não deixa rastro.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        try:
            pos_service.unlock_drawer(
                operator=request.user,
                manager_approval=request.data.get("manager_approval"),
                drawer_raw=str(request.data.get("drawer_raw") or ""),
                duration_ms=request.data.get("duration_ms"),
                outcome=str(request.data.get("outcome") or "manager_override"),
                terminal_ref=_terminal_do_pedido(request),
            )
        # O desafio de PIN precisa chegar à tela COM o código, para o PDV abrir o
        # diálogo do gerente em vez de mostrar um toast sem saída.
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_drawer_unlock_failed user=%s", _actor(request), exc_info=True)
            return _falha_do_caixa(exc, "O sistema não conseguiu liberar a gaveta.")
        return Response({"ok": True})


def _terminal_do_pedido(request) -> str:
    """O corpo pode confirmar a estação, nunca selecionar outra gaveta."""
    from rest_framework.exceptions import APIException
    from shopman.cashman.models import Terminal

    ref = station_trust.station_ref(request)
    body = getattr(request, "data", {}) or {}
    asserted = str(body.get("terminal_ref") or body.get("pos_terminal_ref") or "").strip()
    code = "pos_station_required"
    message = "Vincule este dispositivo a um único terminal ativo antes de operar."
    if ref and asserted and asserted != ref:
        code = "pos_terminal_mismatch"
        message = "O caixa informado não corresponde a este dispositivo. Atualize o balcão."
    elif ref and Terminal.objects.filter(ref=ref, is_active=True).exists():
        return ref
    exc = APIException({"detail": message, "field": "terminal_ref", "error": {"code": code, "message": message,
        "field": "terminal_ref", "focus": "cash", "recovery": message}})
    exc.status_code = 409
    raise exc


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Request change (exact amount, optional denominations) without leaving the counter",
        responses={200: OpenApiResponse(description="Change request registered.")},
    ),
)
class POSChangeRequestView(APIView):
    """O operador pede troco em vez de atravessar a loja com dinheiro.

    O trajeto até o cofre é a janela clássica de desvio: parte tem câmera, parte
    não, e a falta só apareceria no fechamento. Aqui o dinheiro fica no balcão e
    alguém traz o troco até ele.

    ⚠️ Um pedido não é movimento de caixa: a linha ``change_requested`` tem
    efeito zero no livro — a troca é net zero.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar():
            try:
                entry = pos_service.request_change(
                    operator=request.user,
                    amount_raw=str(request.data.get("amount", "0")),
                    denominations=request.data.get("denominations") or [],
                    note=request.data.get("note") or "",
                    terminal_ref=_terminal_do_pedido(request),
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_change_request_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu pedir o troco.")
            return Response({"ok": True, "request_ref": str(entry.pk)})

        return _cash_idempotent(request, acao="request_change", executar=lambda: _executar())


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Serve a pending change request (manager PIN, drawer opens, net zero)",
        responses={200: OpenApiResponse(description="Change request served.")},
    ),
)
class POSChangeRequestServeView(APIView):
    """O gerente atende o pedido no balcão, com PIN, à vista das duas pessoas.

    Mesmo gate da sangria (``cashman.adjust_shift``, validado no service):
    a gaveta vai abrir com dinheiro dentro e quem mexe nela é alguém de fora do
    turno. Sem a segunda assinatura, atender viraria um jeito de abrir a gaveta
    sem testemunha.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, request_ref: str):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar(
            request_ref,
        ):
            try:
                pos_service.serve_change_request(
                    operator=request.user,
                    request_ref=request_ref,
                    manager_approval=request.data.get("manager_approval"),
                    terminal_ref=_terminal_do_pedido(request),
                )
            # O desafio de PIN precisa chegar à tela COM o código, para o PDV abrir o
            # diálogo do gerente em vez de mostrar um toast sem saída.
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_change_request_serve_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu atender o pedido de troco.")
            return Response({"ok": True})

        return _cash_idempotent(request, acao="serve_change_request", executar=lambda: _executar(request_ref))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Cancel a pending change request",
        responses={200: OpenApiResponse(description="Change request cancelled.")},
    ),
)
class POSChangeRequestCancelView(APIView):
    """Achou troco na gaveta: o pedido morre aqui.

    Sem esta saída o pendente fica pendurado e a lista vira ruído — e lista em
    que ninguém acredita devolve o balcão à caminhada até o cofre.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, request_ref: str):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar(
            request_ref,
        ):
            try:
                pos_service.cancel_change_request(
                    operator=request.user,
                    request_ref=request_ref,
                    terminal_ref=_terminal_do_pedido(request),
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_change_request_cancel_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu cancelar o pedido de troco.")
            return Response({"ok": True})

        return _cash_idempotent(request, acao="cancel_change_request", executar=lambda: _executar(request_ref))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Record the refund made on the counter card machine for an order that got cheaper",
        responses={200: OpenApiResponse(description="Card machine refund recorded.")},
    ),
)
class POSCardMachineRefundView(APIView):
    """O operador estornou na maquininha: registrar (encomenda que ficou mais barata).

    O sistema não fala com a maquininha; a captura foi atestada e o estorno
    também é. PIN de gerente, como a devolução em dinheiro. O corpo leva
    ``amount_q``, o valor que a tela mostrou (e o operador estornou); se a
    encomenda mudou depois da tela, 409 ``card_machine_refund_changed`` e nada
    é gravado.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, order_ref: str):
        def _executar(order_ref):
            try:
                recorded_q = pos_service.record_card_machine_refund(
                    operator=request.user,
                    order_ref=order_ref,
                    amount_q=request.data.get("amount_q"),
                    manager_approval=request.data.get("manager_approval"),
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_card_machine_refund_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu registrar o estorno.")
            return Response({"ok": True, "refunded_q": recorded_q})

        return _cash_idempotent(request, acao="card_machine_refund", executar=lambda: _executar(order_ref))


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Hand back the cash of a cancelled sale from this shift's drawer",
        responses={200: OpenApiResponse(description="Cash refund recorded.")},
    ),
)
class POSCashRefundView(APIView):
    """Devolver o dinheiro de uma venda cancelada, pela gaveta de quem devolve.

    Cancelar não é devolver. O cancel pelo gestor (de noite, de casa) deixa a
    devolução pendente; quem entrega as notas é quem está com a gaveta aberta,
    e é nesse instante que o Payman e o livro registram, juntos. O corpo leva
    ``amount_q``, o valor que a tela mostrou; se ele mudou, 409
    ``cash_refund_changed`` e nada é gravado.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, order_ref: str):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar(
            order_ref,
        ):
            try:
                refunded_q = pos_service.refund_cash(
                    operator=request.user,
                    order_ref=order_ref,
                    amount_q=request.data.get("amount_q"),
                    manager_approval=request.data.get("manager_approval"),
                    terminal_ref=_terminal_do_pedido(request),
                )
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except Exception as exc:
                # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
                logger.debug("pos_cash_refund_failed user=%s", _actor(request), exc_info=True)
                return _falha_do_caixa(exc, "O sistema não conseguiu registrar a devolução.")
            return Response({"ok": True, "refunded_q": refunded_q})

        return _cash_idempotent(request, acao="refund_cash", executar=lambda: _executar(order_ref))


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="House accounts — customers with an open balance",
        responses={200: OpenApiResponse(description="Account balances.")},
    ),
)
class POSAccountBalancesView(APIView):
    """Quem deve quanto (derivado dos intents ``account`` autorizados). Só leitura."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def get(self, request):
        from shopman.backstage.projections.pos import account_balances

        return Response({"accounts": [projection_data(row) for row in account_balances()]})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Settle (part of) a customer's house account",
        responses={200: OpenApiResponse(description="Settlement recorded.")},
    ),
)
class POSAccountSettleView(APIView):
    """O acerto: captura FIFO por venda inteira; em dinheiro, a gaveta aberta recebe."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request, customer_ref: str):
        # A trava de replay do dinheiro — ver `_cash_idempotent`.
        def _executar(
            customer_ref,
        ):
            body = request.data or {}
            try:
                settlement = pos_service.settle_account(
                    operator=request.user,
                    customer_ref=customer_ref,
                    amount_raw=str(body.get("amount", "")),
                    method=str(body.get("method", "")),
                    terminal_ref=_terminal_do_pedido(request),
                    manager_approval=body.get("manager_approval"),
                )
            # Pix/cartão/outro sem assinatura: o código chega à tela para ela abrir
            # "Quem autoriza?" em vez de um toast.
            except PosIntentError as exc:
                return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
            except POSError as exc:
                return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=400)
            return Response(
                {
                    "ok": True,
                    "customer_ref": settlement.customer_ref,
                    "method": settlement.method,
                    "settled_q": settlement.settled_q,
                    "remaining_q": settlement.remaining_q,
                    "intent_refs": list(settlement.intent_refs),
                }
            )

        return _cash_idempotent(request, acao="settle_account", executar=lambda: _executar(customer_ref))


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Cash session report — X/Z readings and today's shift history",
        responses={200: OpenApiResponse(description="Cash session report.")},
    ),
)
class POSCashReportView(APIView):
    """Leitura X (turno aberto), leituras Z (turnos fechados) e histórico do dia.

    Gate `cashman.audit_shift`, e a razão MUDOU — vale registrar as duas, porque
    são perguntas diferentes:

    1. **Contagem cega.** A projection nunca expõe o ESPERADO nem a variância,
       nem no X nem no Z. Isso continua verdade e continua sendo por construção;
       não é este gate que garante.
    2. **Privacidade do faturamento.** O relatório mostra `sales_total`,
       `counted_total` e a quebra por método — quanto a casa vendeu hoje. Isso é
       questão financeira, e a decisão do dono é que ela não fica visível para
       quem opera, **nem para o gerente**: ele opera, autoriza exceção e fecha o
       turno contando às cegas; quem vê a apuração é quem audita.

    O balcão não perde o que precisa: a antesala segue mostrando a CONTAGEM de
    vendas do próprio turno, que é operação, não apuração.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.audit_shift"

    def get(self, request):
        terminal_ref, refusal = _terminal_da_leitura(request)
        if refusal is not None:
            return refusal
        report = build_cash_session_report(operator=request.user, terminal_ref=terminal_ref)
        return Response({"report": projection_data(report)})


def _terminal_da_leitura(request) -> tuple[str, Response | None]:
    """A gaveta da leitura X é a da ESTAÇÃO; a URL só confere.

    Mesma regra de ``_terminal_do_pedido`` (o corpo/URL nunca escolhe a gaveta),
    lida do query param porque o relatório é GET. Divergência ou estação sem
    terminal ativo: 409, com os mesmos códigos.
    """
    from shopman.cashman.models import Terminal

    ref = station_trust.station_ref(request)
    asserted = str(request.query_params.get("terminal_ref") or "").strip()
    if ref and asserted and asserted != ref:
        code = "pos_terminal_mismatch"
        message = "O caixa informado não corresponde a este dispositivo. Atualize o balcão."
    elif ref and Terminal.objects.filter(ref=ref, is_active=True).exists():
        return ref, None
    else:
        code = "pos_station_required"
        message = "Vincule este dispositivo a um único terminal ativo antes de operar."
    return "", Response(
        {
            "detail": message,
            "field": "terminal_ref",
            "errors": {"terminal_ref": [message]},
            "error": {"code": code, "message": message, "field": "terminal_ref", "focus": "cash", "recovery": message},
        },
        status=409,
    )


# ── POS tab (comanda) endpoints ───────────────────────────────────────


def _actor_pos(request) -> str:
    # ``_actor`` e não ``request.user``: com a flag do operador ativo ligada,
    # ``request.user`` é a conta do dispositivo. A venda saía com
    # ``actor="pos:admin"`` e ``operator_username="joyce"`` ao mesmo tempo — a
    # mesma request afirmando duas autorias.
    return f"pos:{_actor(request)}"


def _username(request) -> str:
    return _actor(request)


def _fiscal_expected(order_ref: str | None) -> bool:
    """A venda recém-fechada vai ter NFC-e? Quem responde é a regra fiscal."""
    if not order_ref:
        return False
    try:
        from shopman.orderman.models import Order

        return fiscal_service.emission_expected(Order.objects.get(ref=order_ref))
    except ObjectDoesNotExist:
        # silêncio-deliberado: pedido que não existe não espera nota
        return False


def _fiscal_state(order) -> str:
    """O estado da NFC-e da venda recém-fechada. Sem pedido carregado, não há nota."""
    if order is None:
        return fiscal_service.FISCAL_STATE_NOT_EXPECTED
    return fiscal_service.fiscal_state(order)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Register a new POS tab (comanda)",
        responses={200: OpenApiResponse(description="Tab created.")},
    ),
)
class POSTabCreateView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        tab_ref = (request.data.get("tab_ref") or "").strip()
        label = (request.data.get("label") or "").strip()
        if not tab_ref:
            return Response({"detail": "Referência da comanda é obrigatória."}, status=400)
        try:
            tab = pos_tabs_service.register_pos_tab(tab_ref=tab_ref, label=label)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_create_failed tab_ref=%s", tab_ref, exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao criar comanda.")}, status=400)
        return Response({"ok": True, "tab": tab})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Open or load a POS tab",
        responses={200: OpenApiResponse(description="Tab payload (items + customer + tab_ref).")},
    ),
)
class POSTabOpenView(ServerTimingMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    server_timing_methods = ("GET", "HEAD", "POST")

    def get(self, request, tab_ref: str):
        from shopman.orderman.models import Session

        try:
            ref = pos_tabs_service.normalize_tab_ref(tab_ref)
        except OperatorRefusal as exc:
            error = named_error_payload(exc, code="invalid_tab_ref")
            error.setdefault("recovery", "Use um hífen, por exemplo 77-2.")
            return Response(
                {"detail": f"{exc} Use um hífen, por exemplo 77-2.", "error": error},
                status=422,
            )
        session = Session.objects.filter(channel_ref=POS_CHANNEL_REF, state="open", handle_ref=ref).first()
        if session is None:
            return Response({"detail": "Esta comanda já foi encerrada.", "error": {"code": "tab_closed"}}, status=409)
        return Response(build_open_tab(session))

    def post(self, request, tab_ref: str):
        try:
            opening = pos_tabs_service.open_pos_tab_reporting(
                channel_ref=POS_CHANNEL_REF,
                tab_ref=tab_ref,
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_open_failed tab_ref=%s", tab_ref, exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao abrir comanda.")}, status=400)
        # ``created``: foi esta abertura que pôs a comanda em uso. É a deixa do PDV
        # para devolvê-la ao quadro se ele sair dela vazia (#2443).
        return Response({**build_open_tab(opening.session), "created": opening.created})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Reserve and open the next free numeric POS tab",
        responses={200: OpenApiResponse(description="Tab payload of the reserved tab.")},
    ),
)
class POSTabReserveNextFreeView(ServerTimingMixin, APIView):
    """A "Próxima livre" escolhida e reservada pelo servidor, numa ida só (#2443).

    Duas estações que tocam juntas recebem comandas diferentes: a reserva é a
    criação da conta, travada pelo banco.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    server_timing_methods = ("POST",)

    def post(self, request):
        try:
            body = request.data if isinstance(getattr(request, "data", None), dict) else {}
            session = pos_tabs_service.reserve_next_free_pos_tab(
                channel_ref=POS_CHANNEL_REF,
                operator_username=_username(request),
                client_request_id=str(body.get("client_request_id") or ""),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        return Response({**build_open_tab(session), "created": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Save the POS cart on its tab",
        responses={200: OpenApiResponse(description="Tab saved.")},
    ),
)
class POSTabSaveView(ServerTimingMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    server_timing_methods = ("POST",)

    @tab_command
    def post(self, request):
        body = request.data if hasattr(request, "data") else {}
        try:
            result = pos_tabs_service.save_pos_tab(
                channel_ref=POS_CHANNEL_REF,
                payload=body,
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except OperatorRefusal as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=400)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_save_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao salvar comanda.")}, status=400)
        response = Response(
            {
                "ok": True,
                "tab_ref": result.tab_ref,
                "tab_display": result.tab_display,
                "session_key": result.session_key,
            }
        )
        # ``?review=1``: salvar E revisar numa ida só. É o que o PDV faz ao abrir
        # o Pagamento: o total confirmado volta junto. A revisão roda aqui dentro,
        # depois do salvar e antes do commit, por dois motivos: ela lê a comanda
        # já gravada (o mesmo que a chamada avulsa a `sale/review/` leria), e o
        # aviso de "comanda mudou" que o commit dispara chega às telas só depois
        # do total pronto, sem disputar o servidor com ele.
        if request.query_params.get("review") == "1":
            response.data.update(_review_inside_save(request, body))
        return response


def _review_inside_save(request, body: dict) -> dict:
    """``{"review": ...}`` ou ``{"review_error": ...}``; nunca derruba o salvar.

    Num savepoint próprio: uma recusa da revisão (estação sem caixa, cliente em
    conflito) desfaz só o que a revisão tocou, e o salvar segue gravado.
    """
    from rest_framework.exceptions import APIException

    try:
        with transaction.atomic():
            review = _review_sale_response(request, body)
            if review.status_code >= 400:
                transaction.set_rollback(True)
    except APIException as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"detail": str(exc.detail)}
        return {"review_error": {"status": exc.status_code, **detail}}
    if review.status_code >= 400:
        return {"review_error": {"status": review.status_code, **(review.data or {})}}
    return {"review": review.data["review"]}


@extend_schema_view(
    delete=extend_schema(
        tags=["backstage"],
        summary="Clear a POS tab (abandon session)",
        responses={200: OpenApiResponse(description="Tab cleared.")},
    ),
)
class POSTabClearView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    @tab_command
    def delete(self, request, session_key: str):
        try:
            cleared = pos_tabs_service.clear_pos_tab(
                channel_ref=POS_CHANNEL_REF,
                session_key=session_key,
                operator_username=_username(request),
            )
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_clear_failed session_key=%s", session_key, exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao liberar comanda.")}, status=400)
        if not cleared:
            return Response({"detail": "Comanda não encontrada."}, status=404)
        return Response({"ok": True})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Move lines between POS tabs (transfer/split/merge)",
        responses={200: OpenApiResponse(description="Lines moved.")},
    ),
)
class POSTabMoveLinesView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    @tab_command
    def post(self, request):
        body = request.data if hasattr(request, "data") else {}
        try:
            # A MESA COMO DESTINO (dono, M=1, 13/10/2026): a comanda nova já nasce na mesa
            # livre escolhida. Que a mesa esteja no salão de hoje é conferido aqui (o
            # shop não lê o cadastro do backstage); que esteja livre, no serviço.
            seating_spot_ref = str(body.get("seating_spot_ref") or "").strip()
            seating_spot_label = ""
            if seating_spot_ref:
                from shopman.backstage.services.pos_seating import spot_label_today

                seating_spot_label = spot_label_today(seating_spot_ref)
            result = pos_tabs_service.move_pos_tab_lines(
                channel_ref=POS_CHANNEL_REF,
                from_session_key=str(body.get("from_session_key") or "").strip(),
                to_session_key=str(body.get("to_session_key") or "").strip(),
                to_tab_ref=str(body.get("to_tab_ref") or "").strip(),
                seating_spot_ref=seating_spot_ref,
                seating_spot_label=seating_spot_label,
                line_ids=body.get("line_ids") or [],
                close_source_when_empty=as_bool(body, "close_source_when_empty", default=False),
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_move_lines_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao mover itens entre comandas.")}, status=400)
        return Response(
            {
                "ok": True,
                "source_closed": result.source_closed,
                "source": None if result.source is None else build_open_tab(result.source),
                "target": build_open_tab(result.target),
            }
        )


class POSTabRenameView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    @tab_command
    def post(self, request):
        body = request.data if hasattr(request, "data") else {}
        try:
            session_key = str(body.get("session_key") or "").strip()
            session = pos_tabs_service.rename_pos_tab(
                channel_ref=POS_CHANNEL_REF,
                session_key=session_key,
                new_tab_ref=str(body.get("new_tab_ref") or "").strip(),
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
            # Vínculo OPCIONAL com a mesa do Salão: só quando o corpo traz a chave
            # (a mesa tocada no renomear, ou "" para "sem mesa"). Sem a chave, o
            # renomear não mexe no vínculo.
            if "seating_spot_ref" in body:
                from shopman.backstage.services.pos_seating import link_tab_to_spot

                session = link_tab_to_spot(
                    channel_ref=POS_CHANNEL_REF,
                    session_key=session.session_key,
                    seating_spot_ref=str(body.get("seating_spot_ref") or "").strip(),
                    operator_username=_username(request),
                )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_rename_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao renomear comanda.")}, status=400)
        return Response({"ok": True, "tab": build_open_tab(session)})


class POSTabFireView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    @tab_command
    def post(self, request):
        body = request.data if hasattr(request, "data") else {}
        try:
            result = pos_tabs_service.fire_pos_tab(
                channel_ref=POS_CHANNEL_REF,
                session_key=str(body.get("session_key") or "").strip(),
                line_ids=body.get("line_ids") or [],
                client_request_id=str(body.get("client_request_id") or "").strip(),
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_fire_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao enviar à cozinha.")}, status=400)
        return Response(
            {
                "ok": True,
                "fired_count": result.fired_count,
                "fired_lines": list(result.fired_lines),
                "tab": build_open_tab(result.session),
            }
        )


class POSTabUnfireView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    @tab_command
    def post(self, request):
        body = request.data if hasattr(request, "data") else {}
        try:
            raw_quantities = body.get("quantities")
            result = pos_tabs_service.cancel_fired_pos_tab_lines(
                channel_ref=POS_CHANNEL_REF,
                session_key=str(body.get("session_key") or "").strip(),
                line_ids=body.get("line_ids") or [],
                quantities=raw_quantities if isinstance(raw_quantities, dict) else None,
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except Exception as exc:
            # silêncio-deliberado: a resposta leva o motivo ao operador; a falha do sistema vai ao log com traceback no helper (_falha_do_caixa ou public_error_detail)
            logger.debug("pos_tab_unfire_failed user=%s", _actor(request), exc_info=True)
            return Response({"detail": public_error_detail(exc, "Falha ao cancelar envio à cozinha.")}, status=400)
        return Response(
            {
                "ok": True,
                "cancelled": result.cancelled,
                "trimmed": result.trimmed,
                "fired_lines": list(result.fired_lines),
                "tab": build_open_tab(result.session),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Look up customer by ref or phone",
        responses={200: OpenApiResponse(description="Customer projection or null.")},
    ),
)
class POSCustomerLookupView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # O telefone viaja no CORPO: na query string ele ficava no log de acesso
        # e no cache (beta test de 05/11/2026, PDV2-07). Leitura pura, POST só
        # para o dado pessoal não aparecer na URL.
        body = request.data if isinstance(request.data, dict) else {}
        ref = str(body.get("ref") or "").strip()
        phone = str(body.get("phone") or "").strip()
        # `ref` vence: é a chave exata do cadastro (cliente sem telefone existe).
        if ref:
            customer = build_pos_customer_lookup_by_ref(ref)
        elif phone:
            customer = build_pos_customer_lookup(phone)
        else:
            return Response({"customer": None})
        if customer is None:
            return Response({"customer": None})
        return Response({"customer": projection_data(customer)})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Search customers by any unique key (name/phone/CPF/email)",
        responses={200: OpenApiResponse(description="List of matching customers.")},
    ),
)
class POSCustomerSearchView(APIView):
    """A busca de cliente do PDV: leitura pura, mas por POST e com limite.

    O termo viaja no CORPO, como o telefone do lookup: na query string ele ficava
    no log de acesso e no cache (#2335). E a busca tem teto por operador (#2336):
    sem ele, "aa", "ab", "ac"... percorria a base de clientes inteira, ainda que
    mascarada. A régua é ``pos_customer_search`` em ``DEFAULT_THROTTLE_RATES``.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    throttle_classes = [POSCustomerSearchThrottle]

    def post(self, request):
        body = request.data if isinstance(request.data, dict) else {}
        query = str(body.get("q") or "").strip()
        results = build_pos_customer_search(query)
        return Response({"results": [projection_data(result) for result in results]})


def _pos_customer_conflict_response(exc: PosCustomerConflict) -> Response:
    """A recusa RICA, do mesmo jeito em toda porta do PDV.

    ⚠️ ``PosCustomerConflict`` herda de ``ValueError``, e um ``except
    ValueError`` genérico ACHATA a recusa: sai a frase e ficam para trás o
    `field` e os `candidates` — que é exatamente o que a tela precisa para
    oferecer a saída de um toque. Era o que acontecia no fechamento e na revisão
    da venda: a saída existia no resolve e nunca chegava a quem estava fechando.
    Por isso este handler vem SEMPRE antes do `except ValueError`.
    """
    return Response(
        {
            "detail": str(exc),
            "field": exc.field or None,
            "error": {
                "code": "customer_conflict",
                "field": exc.field,
                # Quem está na comanda, quem é dono do valor digitado, por qual
                # campo discordam — e se o dono é um cadastro DESATIVADO.
                "candidates": exc.candidates,
            },
        },
        status=422,
    )


def _pos_tax_id_overwrite_response(exc: PosTaxIdOverwriteError) -> Response:
    """Sobrescrever o CPF do cadastro sem a segunda palavra — recusa, no dialeto.

    ⚠️ SEMPRE antes do `except ValueError`. Ele é a superclasse, e o genérico do
    resolve rotula tudo como `customer_conflict` — a tela abriria o diálogo de
    conflito de cadastros para uma recusa que não é conflito nenhum: aqui não há
    dois donos, há um cadastro cujo documento não troca sem confirmação.
    """
    detail = str(exc)
    return Response(
        {
            "detail": detail,
            "field": exc.field,
            "errors": {exc.field: [detail]},
            "error": {"code": "tax_id_overwrite_unconfirmed", "field": exc.field},
        },
        status=422,
    )


def _pos_customer_integrity_response(exc: Exception, *, action: str) -> Response:
    """O balcão NUNCA pode ver um 500 mudo.

    ``IntegrityError`` não é ``ValueError`` nem ``PosIntentError``: escapava da
    view, virava HTTP 500 sem `detail`, e o operador lia a frase genérica do
    front com a venda travada e o cliente na frente. Aqui vira uma recusa
    nomeada, com o que fazer a seguir.
    """
    logger.exception("pos_%s_integrity_error", action)
    return Response(
        {
            "detail": (
                "Os dados do cliente conflitam com um cadastro que já existe. "
                "Revise WhatsApp, CPF/CNPJ e e-mail, ou busque o cliente pelo cadastro."
            ),
            "field": "customer_phone",
            "error": {"code": "customer_conflict", "field": "customer_phone", "candidates": []},
        },
        status=422,
    )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Check a manager approval (PIN or badge) and issue the single-use sale approval token",
        responses={200: OpenApiResponse(description="The approving manager's username and the signed approval token.")},
    ),
)
class POSManagerApprovalCheckView(APIView):
    """Confere o PIN (ou o crachá) do gerente NA HORA, no próprio diálogo.

    Beta test de 05/11/2026 (PDV-05). O diálogo "Quem autoriza?" guardava o PIN
    e fechava; a conferência só acontecia no fechamento, depois de o operador já
    ter confirmado "Recebi o Pix" com o cliente. PIN errado voltava como recusa
    da VENDA, com a tela já adiante.

    É o MESMO desafio do fechamento (``validate_manager_override``: permissão
    ``cashman.adjust_shift``, ``PinCredential`` com trava progressiva), então
    errar aqui conta na mesma trava. Não grava nada no livro: devolve o carimbo
    assinado (``issue_sale_approval``) que o fechamento resgata e confere.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        approval = (request.data or {}).get("manager_approval")
        if not isinstance(approval, dict):
            approval = {}
        esgotado = _orcamento_de_pin_esgotado(request, approval)
        if esgotado is not None:
            return esgotado
        return _conta_pin_do_gerente(request, approval, self._check(request, approval))

    def _check(self, request, approval):
        try:
            approver = pos_tabs_service.validate_manager_override(
                approval,
                operator_username=_username(request),
                action="sale_approval_check",
                # A saída fala da porta que o gerente usou: com o crachá, "digite o
                # PIN de novo" mandava refazer um gesto que ninguém fez (#2691).
                recovery_invalid=(
                    "Passe o crachá de novo, ou escolha o gerente e digite o PIN."
                    if str(approval.get("badge") or "").strip()
                    else "Confira o gerente e digite o PIN de novo."
                ),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=422)
        # O que sai daqui é o CARIMBO, não um "pode": preso ao operador, à comanda
        # e aos números que o diálogo mostrou ao gerente (#2558). O PIN fica no
        # diálogo; o fechamento resgata o carimbo uma vez e recusa valor diferente
        # do assinado.
        scope = pos_tabs_service.SaleApprovalScope.from_request((request.data or {}).get("scope"))
        # O motivo que o gerente escreveu no diálogo ao liberar a encomenda acima do
        # plano (#3688), opcional: entra no carimbo, e o fechamento o grava no pedido.
        token = pos_tabs_service.issue_sale_approval(
            approver, operator_username=_username(request), scope=scope, note=(request.data or {}).get("note"),
        )
        return Response({"approved_by": approver.get_username(), "token": token})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Resolve or create a customer just-in-time (get-or-create)",
        responses={200: OpenApiResponse(description="The resolved/created customer lookup.")},
    ),
)
class POSCustomerResolveView(APIView):
    """Just-in-time get-or-create: when the operator defines a customer on the
    counter, resolve them (phone/CPF/email) or create the record NOW, returning
    the same lookup projection as customer_lookup (ref + memory + addresses)."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        body = request.data or {}
        try:
            customer = pos_tabs_service.resolve_or_create_customer(
                # ⚠️ O cliente JÁ ASSOCIADO viaja. Sem ele, um telefone digitado
                # no formulário de edição achava um único candidato e trocava o
                # dono do pedido em silêncio — a detecção de conflito existia e
                # nunca era alcançada.
                ref=str(body.get("customer_ref") or "").strip(),
                name=str(body.get("customer_name") or "").strip(),
                phone=str(body.get("customer_phone") or "").strip(),
                tax_id=str(body.get("customer_tax_id") or "").strip(),
                email=str(body.get("customer_email") or "").strip(),
                contact_correction=as_bool(body, "customer_contact_correction", default=False),
                name_correction=as_bool(body, "customer_name_correction", default=False),
                receipt_identity_action=body.get("receipt_identity_action"),
                # Os PADRÕES do cliente novo (cpf_na_nota / email_receipt), virados
                # no modal antes de o cadastro existir. Ausente = nada a gravar.
                fiscal_prefs=body.get("fiscal_prefs"),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=422)
        except PosCustomerConflict as exc:
            return _pos_customer_conflict_response(exc)
        except PosTaxIdOverwriteError as exc:
            # ⚠️ ANTES do `except ValueError` — ver `_pos_tax_id_overwrite_response`.
            return _pos_tax_id_overwrite_response(exc)
        except OperatorRefusal as exc:
            # Mesma recusa do endpoint de perfil: payload malformado é 400 com o
            # campo nomeado, não "cadastro conflitante".
            if getattr(exc, "code", "") == "fiscal_prefs_invalid":
                return Response({"detail": str(exc), "field": "fiscal_prefs", "error": named_error_payload(exc, code="pos_refused")}, status=400)
            return Response(
                {"detail": str(exc) or "Cadastro conflitante.", "error": {"code": "customer_conflict"}},
                status=422,
            )
        except IntegrityError as exc:
            return _pos_customer_integrity_response(exc, action="customer_resolve")
        if not customer:
            return Response({"customer": None})
        # A resposta carrega SEMPRE a projeção do cliente resolvido, chaveada
        # pelo ref: o re-lookup por telefone devolvia null para cliente sem
        # telefone (cadastro só com CPF) e o front descartava o cadastro recém-
        # criado. `created` distingue "achei" de "criei agora" na tela.
        lookup = build_pos_customer_lookup_by_ref(customer.get("ref") or "")
        return Response(
            {
                "customer": projection_data(lookup) if lookup else None,
                "created": bool(customer.get("created")),
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Merge two customer records into one from the counter",
        responses={200: OpenApiResponse(description="Merge summary and the surviving customer.")},
    ),
)
class POSCustomerMergeView(APIView):
    """A TERCEIRA saída do conflito: os dois cadastros são a MESMA pessoa.

    "Atender o outro" e "manter quem está na comanda" resolvem quando são duas
    pessoas. Quando é uma só — o cliente cadastrado duas vezes, por telefone e
    por CPF — nenhuma das duas serve, e o operador ficava sem caminho.

    ⚠️ PERMISSÃO: hoje basta ``cashman.operate_pos``, a mesma de fechar a venda.
    O merge é destrutivo mas AUDITADO (``MergeAudit`` com snapshot) e
    REVERSÍVEL por 24h (``MergeService.undo``), e exigir PIN gerencial
    devolveria o beco sem saída quando não há gerente no balcão. Se o dono
    preferir o PIN, é o mesmo `validate_manager_override` do cancelamento de
    venda — uma linha.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        body = request.data or {}
        try:
            merged = pos_tabs_service.merge_pos_customers(
                # `source` desaparece (fica desativado), `target` sobrevive e
                # segue na comanda.
                source_ref=str(body.get("source_ref") or "").strip(),
                target_ref=str(body.get("target_ref") or "").strip(),
                operator_username=_username(request),
            )
        except OperatorRefusal as exc:
            return Response(
                {"detail": str(exc) or "Não foi possível unificar os cadastros.", "error": named_error_payload(exc, code="pos_refused")},
                status=422,
            )
        # A comanda segue no cadastro ALVO: a tela recebe a projeção dele, não
        # só o ref, para repor memória e endereço sem um segundo round-trip.
        lookup = build_pos_customer_lookup_by_ref(merged["target_ref"])
        return Response(
            {
                "ok": True,
                "customer": projection_data(lookup) if lookup else merged["customer"],
                "merge": {
                    "source_ref": merged["source_ref"],
                    "target_ref": merged["target_ref"],
                    "audit_id": merged["audit_id"],
                    "undo_deadline": merged["undo_deadline"],
                    "migrated": merged["migrated"],
                },
            }
        )


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Release a contact held by a deactivated customer record",
        responses={200: OpenApiResponse(description="Contact released.")},
    ),
)
class POSCustomerContactReleaseView(APIView):
    """A saída do conflito com dono DESATIVADO — a que o merge não dá.

    ``MergeService`` recusa unificar quando qualquer um dos lados está inativo,
    e é justamente o cadastro desativado que segura o número no UNIQUE global.
    Sem isto o operador lia "já é de outro cadastro", não achava esse cadastro
    na busca (ela só enxerga ativo) e a venda parava.

    ⚠️ ``confirmed`` é a RECONFIRMAÇÃO, e sem ela o service recusa. Liberar
    apaga o ``ContactPoint`` e não tem desfazer: a fricção mora no ato
    destrutivo. O que a recusa promete — que dá para reconstruir — é o
    ``ContactRelease`` que o service grava antes de apagar.
    """

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        body = request.data or {}
        try:
            released = pos_tabs_service.release_pos_customer_contact(
                field=str(body.get("field") or "").strip(),
                value=str(body.get("value") or "").strip(),
                operator_username=_username(request),
                # `as_bool` e não `bool()`: um "confirmed" que chega torto (uma
                # string qualquer, um 2) não pode virar "sim" por coerção. Aqui
                # a coerção autorizaria um apagamento.
                confirmed=as_bool(body, "confirmed", default=False),
            )
        except OperatorRefusal as exc:
            return Response(
                {"detail": str(exc) or "Não foi possível liberar o contato.", "error": named_error_payload(exc, code="pos_refused")},
                status=422,
            )
        return Response({"ok": True, **released})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Review POS sale intent without committing",
        responses={200: OpenApiResponse(description="Checkout review and normalized totals.")},
    ),
)
class POSReviewSaleView(ServerTimingMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    server_timing_methods = ("POST",)

    def post(self, request):
        return _review_sale_response(request, request.data if hasattr(request, "data") else {})


def _review_sale_response(request, body: dict) -> Response:
    """A revisão da venda (total, avisos, janelas) como resposta HTTP.

    Mora fora da view porque o salvar da comanda também a devolve, quando o PDV
    pede (``tabs/save/?review=1``): abrir o Pagamento era salvar, reler a
    projeção do terminal, reabrir a comanda, reler a projeção de novo e só então
    revisar. Cinco idas ao servidor em série antes do total aparecer.
    """
    cash_shift = _open_cash_shift_for_request(request)
    if cash_shift is None:
        return _cash_shift_required_response()
    try:
        review = pos_tabs_service.review_sale(
            channel_ref=POS_CHANNEL_REF,
            payload=_pos_payload_with_runtime(request, body, cash_shift=cash_shift),
            operator_username=_username(request),
        )
    except PosIntentError as exc:
        return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
    except PosCustomerConflict as exc:
        # ⚠️ ANTES do `except ValueError`: ele é a superclasse, e capturá-lo
        # primeiro jogava fora `field` e `candidates` — a saída de um toque
        # existia e chegava achatada em quem estava revisando a venda.
        return _pos_customer_conflict_response(exc)
    except IntegrityError as exc:
        return _pos_customer_integrity_response(exc, action="review_sale")
    except PosTaxIdOverwriteError as exc:
        # ⚠️ ANTES do `except ValueError` — ver `_pos_tax_id_overwrite_response`.
        return _pos_tax_id_overwrite_response(exc)
    except OperatorRefusal as exc:
        return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=422)
    return Response({"ok": True, "review": _pos_sale_review_payload(review)})


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Close POS sale (commit cart as order)",
        responses={200: OpenApiResponse(description="Order created.")},
    ),
)
class POSCloseSaleView(ServerTimingMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"
    server_timing_methods = ("POST",)

    def post(self, request):
        # Toda recusa do fechamento sai no dialeto canônico ``{detail, field,
        # errors}`` por cima do superset do PDV (#2347): o ``field`` que vinha só
        # dentro de ``error`` sobe para o topo, e ``errors`` diz a frase sob o campo.
        return _resposta_no_dialeto(self._close(request))

    def _close(self, request):
        # A chave da tentativa é o que faz o reenvio devolver a MESMA venda (resposta
        # perdida, fila sem conexão, toque duplo). Sem ela, a retentativa fechava uma
        # segunda venda. O PDV sempre manda (``cart.clientRequestId``); a regra é a
        # mesma das rotas de caixa (F8, #2565).
        if not str(request.data.get("client_request_id") or "").strip():
            return Response({"detail": "Identifique a tentativa antes de registrar.", "field": "client_request_id",
                "errors": {"client_request_id": ["Identifique a tentativa antes de registrar."]},
                "error": {"code": "client_request_id_required"}}, status=422)
        if (request.data.get("tab_session_key") or request.data.get("tab_ref")) and not request.data.get("expected_revision"):
            return Response({"detail": "Atualize a comanda antes de validar.", "field": "expected_revision",
                             "error": {"code": "tab_revision_required"}}, status=422)
        body = request.data if hasattr(request, "data") else {}
        # Sem turno aberto, quem recusa é o serviço (``cash_shift_required``), e só
        # a venda NOVA: o reenvio de uma venda que já fechou devolve o pedido mesmo
        # com o caixa já fechado.
        try:
            result = pos_tabs_service.close_sale(
                channel_ref=POS_CHANNEL_REF,
                payload=_pos_payload_with_runtime(request, body, cash_shift=_open_cash_shift_for_request(request)),
                actor=_actor_pos(request),
                operator_username=_username(request),
            )
        except PosIntentError as exc:
            # ``field``/``errors`` do canônico saem em ``post`` (``_no_dialeto``).
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except PosCustomerConflict as exc:
            # ⚠️ ANTES do `except ValueError` — ver `_pos_customer_conflict_response`.
            # O conflito de cliente sempre foi detectado no COMMIT; o que nunca
            # chegava ao balcão era a saída, achatada aqui em frase seca.
            return _pos_customer_conflict_response(exc)
        except IntegrityError as exc:
            return _pos_customer_integrity_response(exc, action="close_sale")
        except PosTaxIdOverwriteError as exc:
            # ⚠️ ANTES do `except ValueError` — ver `_pos_tax_id_overwrite_response`.
            return _pos_tax_id_overwrite_response(exc)
        except OperatorRefusal as exc:
            return Response({"detail": str(exc) or "Não foi possível validar a venda.", "error": named_error_payload(exc, code="pos_refused")}, status=422)
        order_ref = getattr(result, "order_ref", None)
        from shopman.orderman.models import Order

        closed_order = Order.objects.filter(ref=order_ref).first() if order_ref else None
        return Response(
            {
                "ok": True,
                "order_ref": order_ref,
                "tab_ref": getattr(result, "tab_ref", None),
                "payment": getattr(result, "payment", None) or {},
                "payment_delivery": build_pos_payment_delivery(closed_order) if closed_order else {},
                "fiscal_expected": _fiscal_expected(order_ref),
                # Em que pé a nota está AGORA (``fiscal_service.fiscal_state``):
                # ``not_expected`` | ``queued`` | ``awaiting_payment`` |
                # ``authorized`` | ``failed``. ``fiscal_expected`` fica por compat.
                "fiscal_state": _fiscal_state(closed_order),
            }
        )


def _card_machine_refund_due(order_ref: str) -> dict | None:
    """O estorno que a venda cancelada deixa para a maquininha, para a tela dizer na hora.

    ``None`` quando nada foi pela maquininha. A pendência em si é derivada e
    mora na Sessão de caixa; isto só é a frase do momento do cancelamento.
    """
    from shopman.orderman.models import Order

    from shopman.shop.services import payment as payment_service

    order = Order.objects.filter(ref=order_ref).first()
    if order is None:
        return None
    try:
        amount_q, refs = payment_service.card_machine_refund_due(order)
    except Exception:
        logger.warning("pos_cancel_card_machine_due_failed order=%s", order_ref, exc_info=True)
        return None
    if amount_q <= 0:
        return None
    from shopman.payman import PaymentService

    method = str(getattr(PaymentService.get(refs[-1]), "method", "") or "")
    return {
        "amount_q": amount_q,
        "amount_display": f"R$ {format_money(amount_q)}",
        "method_label": payment_service.CARD_MACHINE_METHOD_WORDS.get(method, "cartão"),
    }


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="Cancel a recent POS sale",
        responses={200: OpenApiResponse(description="Recent POS sale cancelled.")},
    ),
)
class POSCancelRecentSaleView(APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        # Trava de replay (fallbacks perigosos, item 18): o toque repetido depois
        # de uma resposta perdida no 4G devolve a resposta da primeira vez em vez
        # de executar de novo. Com motivo, a correção reabriria a venda duas
        # vezes; sem ele, o segundo toque virava "venda já cancelada" e o
        # operador perdia o aviso do estorno na maquininha.
        return _local_idempotent(
            request,
            scope=f"{POS_IDEMPOTENCY_SCOPE}.cancel_recent",
            executar=lambda: self._cancel(request),
        )

    def _cancel(self, request):
        order_ref = (request.data.get("order_ref") or "").strip()
        reason = (request.data.get("reason") or "").strip()
        if not order_ref:
            return Response({"detail": "Referência do pedido não informada."}, status=422)
        try:
            # Cancelar venda fechada é exceção auditada: sempre sob PIN de gerente,
            # mesmo dentro da janela otimista do operador.
            aprovador = pos_tabs_service.validate_manager_override(
                request.data.get("manager_approval"),
                operator_username=_username(request),
                action="cancel_recent_sale",
            )
            # Quem assina é quem o VALIDADOR devolveu, não o que veio no corpo.
            # Reler o payload dava certo enquanto a única porta era username+PIN;
            # com crachá o username chega vazio e a segunda assinatura sumiria —
            # exatamente o "validar A e persistir B" que o docstring do validador
            # descreve como buraco pronto para o primeiro refactor.
            approved_by_username = aprovador.get_username() if aprovador else ""
            if reason:
                pos_tabs_service.reopen_recent_order_for_correction(
                    order_ref=order_ref,
                    actor=_actor_pos(request),
                    reason=reason,
                    approved_by_username=approved_by_username,
                )
            else:
                pos_tabs_service.cancel_recent_order(
                    order_ref=order_ref,
                    actor=_actor_pos(request),
                    approved_by_username=approved_by_username,
                )
        except PosIntentError as exc:
            return Response({"detail": exc.message, "error": exc.as_dict()}, status=exc.status)
        except PosRecentSaleNotFound as exc:
            return Response({"detail": str(exc)}, status=404)
        except OperatorRefusal as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="pos_refused")}, status=422)
        return Response({"ok": True, "order_ref": order_ref, "card_machine_refund": _card_machine_refund_due(order_ref)})
