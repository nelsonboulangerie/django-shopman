"""B.I. — endpoints de leitura analítica cross-suite (ADR-021).

Perm fina ``backstage.view_bi`` (persona gestor). Só leitura: o B.I. nunca
escreve; os ledgers seguem donos do fato.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, timedelta

from django.utils import timezone
from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.backstage.permissions import CASH_AUDIT_PERMISSION, can_audit_cash
from shopman.backstage.projections.bi_ai import build_bi_ai
from shopman.backstage.projections.bi_cash import build_bi_cash
from shopman.backstage.projections.bi_change import build_bi_change
from shopman.backstage.projections.bi_customers import build_bi_customers
from shopman.backstage.projections.bi_delivery_cost import build_bi_delivery_cost
from shopman.backstage.projections.bi_delivery_timing import build_bi_delivery_timing
from shopman.backstage.projections.bi_explore import (
    AUDIT_ONLY_FAMILIES,
    ExploreError,
    build_bi_explore,
    metric_family,
)
from shopman.backstage.projections.bi_forecast import ForecastError, build_bi_forecast
from shopman.backstage.projections.bi_over_short import build_bi_over_short
from shopman.backstage.projections.bi_preorder_kitchen import build_bi_preorder_kitchen
from shopman.backstage.projections.bi_production import build_bi_production
from shopman.backstage.projections.bi_profiles import build_bi_consumption_profiles
from shopman.backstage.projections.bi_sales import build_bi_sales
from shopman.backstage.projections.bi_scenarios import build_bi_scenarios, report_view

from .permissions import HasBackstagePermission
from .projections import projection_data


class _BIBase(APIView):
    """Shared gate for B.I. read endpoints."""

    permission_classes = [HasBackstagePermission]
    required_permission = "backstage.view_bi"


def _query_date(request, param: str) -> date | None:
    raw = (request.GET.get(param) or "").strip()
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        # silêncio-deliberado: data torta na URL vale a janela padrão; a projection normaliza
        return None  # janela inválida cai no default — a projection normaliza


def _bi_reading(report, *, status: int = 200) -> Response:
    """A resposta de toda leitura do B.I.: o relatório e a hora em que o servidor o gerou.

    ``generated_at`` (ISO, no fuso do projeto) é o que o ``ReadFreshness`` das telas
    mostra: a hora é a do SERVIDOR, não a de quando a resposta chegou ao dispositivo,
    então um relógio errado no dispositivo não envelhece nem rejuvenesce a leitura.
    """
    return Response(
        {"bi": projection_data(report), "generated_at": timezone.localtime().replace(microsecond=0).isoformat()},
        status=status,
    )


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. production: daily series, quality mix and oven real time",
        responses={200: OpenApiResponse(description="B.I. production report.")},
    ),
)
class BIProductionView(_BIBase):
    def get(self, request):
        report = build_bi_production(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. delivery timing: real prep time by SKU/hour/weekday and courier arrival by hour/weekday",
        responses={200: OpenApiResponse(description="B.I. delivery timing report.")},
    ),
)
class BIDeliveryTimingView(_BIBase):
    """O que a chamada antecipada do entregador vai aprender: preparo real e chegada."""

    def get(self, request):
        report = build_bi_delivery_timing(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. preorder kitchen times: per order, wait from kitchen arrival to start, and prep from start to ready",
        responses={200: OpenApiResponse(description="B.I. preorder kitchen report.")},
    ),
)
class BIPreorderKitchenView(_BIBase):
    """Os dois tempos da encomenda: espera na Cozinha e preparo, por pedido."""

    def get(self, request):
        report = build_bi_preorder_kitchen(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. delivery cost: what the house pays per ride, by delivery service, against the delivery fee charged",
        responses={200: OpenApiResponse(description="B.I. delivery cost report.")},
    ),
)
class BIDeliveryCostView(_BIBase):
    """Quanto a casa paga pelas entregas, por serviço, e quanto o frete cobre."""

    def get(self, request):
        report = build_bi_delivery_cost(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. over/short: made vs sold per product for one day, against the typical weekday",
        responses={200: OpenApiResponse(description="B.I. over/short report.")},
    ),
)
class BIOverShortView(_BIBase):
    """"Sobrou ou faltou?" de um dia (``?day=``; sem ele, o último dia aberto)."""

    def get(self, request):
        report = build_bi_over_short(
            day=_query_date(request, "day"),
            compare=(request.GET.get("compare") or "").strip(),
        )
        return _bi_reading(report)


@extend_schema_view(
    post=extend_schema(
        tags=["backstage"],
        summary="B.I. over/short: carry the day's shortages and leftovers to the next same-weekday plan",
        responses={200: OpenApiResponse(description="Plan day and how many notes were carried.")},
    ),
)
class BIOverShortCarryView(_BIBase):
    """"Levar ao plano do próximo sábado" (prévia ``bi-sobra4``, pino 3).

    O único gesto que escreve a partir do B.I., e ele não escreve fato de ledger:
    grava a nota do porquê ao lado da sugestão do Planejamento, que segue sendo
    da fórmula e do padeiro. Por isso pede, além da leitura, a permissão de quem
    planeja a produção.
    """

    def post(self, request):
        from shopman.backstage.projections.production import resolve_production_access
        from shopman.backstage.services.bi_plan_carry import carry_to_plan

        if not resolve_production_access(request.user).can_edit_plan:
            return Response(
                {"detail": "Levar ao plano é de quem planeja a produção.", "field": None, "errors": {}},
                status=403,
            )
        payload = request.data if isinstance(request.data, dict) else {}
        raw_day = str(payload.get("day") or "").strip()
        try:
            day = date.fromisoformat(raw_day) if raw_day else None
        except ValueError:
            return Response({"detail": "Dia inválido.", "field": "day", "errors": {"day": ["Use AAAA-MM-DD."]}}, status=400)
        result = carry_to_plan(day=day, actor=request.user, compare=str(payload.get("compare") or ""))
        return Response({"plan_day": result.plan_day, "carried": result.carried})


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. sales: daily revenue, channel mix, top SKUs, hour/weekday",
        responses={200: OpenApiResponse(description="B.I. sales report.")},
    ),
)
class BISalesView(_BIBase):
    def get(self, request):
        report = build_bi_sales(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
            channel=(request.GET.get("channel") or "").strip(),
            compare=(request.GET.get("compare") or "").strip(),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. cash: shift variance, movements and payment method mix",
        responses={200: OpenApiResponse(description="B.I. cash report.")},
    ),
)
class BICashView(_BIBase):
    """Apuração, não faturamento: quebra por operador é o que o fechamento cego
    existe para produzir. Por isso exige ``cashman.audit_shift`` além de
    ``view_bi`` — o gerente opera e conta às cegas; quem audita vê."""

    required_permission = ("backstage.view_bi", CASH_AUDIT_PERMISSION)

    def get(self, request):
        report = build_bi_cash(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. AI: spend by role and model (USD micros and BRL by PTAX), pre-send conference and safe fallbacks",
        responses={200: OpenApiResponse(description="B.I. AI report.")},
    ),
)
class BIAiView(_BIBase):
    """Quanto a casa gasta com IA e como a Concierge está respondendo.

    Só do Dono (a mesma permissão do Caixa): é gasto da casa e fala de cliente, e o
    Gerente não lê agregado financeiro (dono, 21/11/2026)."""

    required_permission = ("backstage.view_bi", CASH_AUDIT_PERMISSION)

    def get(self, request):
        report = build_bi_ai(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. customers: RFM distribution and new customers by week",
        responses={200: OpenApiResponse(description="B.I. customers report.")},
    ),
)
class BICustomersView(_BIBase):
    def get(self, request):
        report = build_bi_customers(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. explorer: metric × up to two dimensions (strict grammar)",
        responses={200: OpenApiResponse(description="B.I. explore report.")},
    ),
)
class BIExploreView(_BIBase):
    """A família ``cash`` (quebra de caixa) é apuração: só para quem audita.

    A gramática devolvida a quem não pode NÃO lista a métrica — a tela não
    oferece o que a API vai recusar —, e pedir por ela direto é 403.
    """

    def get(self, request):
        metric = str(request.GET.get("metric") or "revenue").strip()
        auditor = can_audit_cash(_permission_subject(request))
        if not auditor and metric_family(metric) in AUDIT_ONLY_FAMILIES:
            return Response(
                {"detail": "Apuração de caixa é só para quem audita o turno (cashman.audit_shift)."},
                status=403,
            )
        try:
            report = build_bi_explore(
                metric=metric,
                by=str(request.GET.get("by") or "time").strip(),
                by2=str(request.GET.get("by2") or "").strip(),
                date_from=_query_date(request, "date_from"),
                date_to=_query_date(request, "date_to"),
            )
        except ExploreError as exc:
            return Response({"detail": str(exc)}, status=400)
        if not auditor:
            report = replace(
                report,
                metrics=tuple(m for m in report.metrics if metric_family(m.key) not in AUDIT_ONLY_FAMILIES),
            )
        return _bi_reading(report)


def _permission_subject(request):
    """Quem responde pela permissão: o operador ativo (Opção C) ou a sessão."""
    return request.user  # a sessão É do operador (D1-B): não há segunda identidade


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. consumption profiles: counter orders in A/B/C, floor and ceiling",
        responses={200: OpenApiResponse(description="B.I. consumption profiles report.")},
    ),
)
class BIConsumptionProfilesView(_BIBase):
    """Perfis A/B/C do balcão, presumidos pela cesta, em três leituras.

    ``weekday`` (0 = segunda) e ``hour_band`` (chave da faixa) recortam; valor
    fora do vocabulário cai no "todos" — a projection normaliza, como faz com a
    janela.
    """

    def get(self, request):
        raw_weekday = (request.GET.get("weekday") or "").strip()
        weekday = int(raw_weekday) if raw_weekday.isdigit() else None
        report = build_bi_consumption_profiles(
            date_from=_query_date(request, "date_from"),
            date_to=_query_date(request, "date_to"),
            weekday=weekday,
            hour_band=str(request.GET.get("hour_band") or "").strip(),
        )
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. forecast: what to expect for a day, week or month",
        responses={200: OpenApiResponse(description="B.I. forecast report.")},
    ),
)
class BIForecastView(_BIBase):
    """O que esperar — projeção a partir dos dias parecidos.

    Sem ``target`` a pergunta é sobre amanhã, que é o horizonte que a casa usa
    todo dia para decidir a fornada.
    """

    def get(self, request):
        target = _query_date(request, "target") or timezone.localdate() + timedelta(days=1)
        try:
            report = build_bi_forecast(
                target=target,
                horizon=str(request.GET.get("horizon") or "day").strip(),
            )
        except ForecastError as exc:
            return Response({"detail": str(exc)}, status=400)
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. change: how much change money the day is likely to need",
        responses={200: OpenApiResponse(description="B.I. change report.")},
    ),
)
class BIChangeView(_BIBase):
    """Previsão de necessidade de troco.

    Mesmo default de ``target`` da projeção: a pergunta útil é sobre amanhã,
    porque abastecer troco é decisão de véspera.
    """

    def get(self, request):
        target = _query_date(request, "target") or timezone.localdate() + timedelta(days=1)
        try:
            report = build_bi_change(
                target=target,
                horizon=str(request.GET.get("horizon") or "day").strip(),
            )
        except ForecastError as exc:
            return Response({"detail": str(exc)}, status=400)
        return _bi_reading(report)


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="B.I. scenarios: AI-proposed scenarios over the read layer (versioned reports)",
        responses={200: OpenApiResponse(description="Scenario reports and whether generation is configured.")},
    ),
    post=extend_schema(
        tags=["backstage"],
        summary="B.I. scenarios: generate a new report for a focus (sales | production)",
        responses={201: OpenApiResponse(description="The new report, done or failed.")},
    ),
)
class BIScenariosView(_BIBase):
    """Cenários com IA: a IA propõe sobre a camada de leitura; nunca executa.

    O POST é uma rodada síncrona (o provedor demora segundos); a resposta é o
    relatório versionado, ``done`` ou ``failed`` com o motivo. Sem credencial
    configurada o GET já diz ``configured=false`` e o POST responde 409 — a
    tela não oferece o que a API vai recusar.
    """

    def get(self, request):
        return _bi_reading(build_bi_scenarios())

    def post(self, request):
        from shopman.backstage.bi.scenarios import ScenariosNotConfigured, generate
        from shopman.backstage.models import BIScenarioReport

        focus = str((request.data or {}).get("focus") or "sales").strip()
        if focus not in BIScenarioReport.Focus.values:
            return Response({"detail": f"Foco desconhecido: {focus!r}. Existem: sales, production.", "field": "focus"}, status=400)
        try:
            report = generate(
                focus=focus,
                requested_by=request.user,
                date_from=_query_date(request, "date_from"),
                date_to=_query_date(request, "date_to"),
            )
        except ScenariosNotConfigured as exc:
            return Response({"detail": str(exc)}, status=409)
        return _bi_reading(report_view(report), status=201)
