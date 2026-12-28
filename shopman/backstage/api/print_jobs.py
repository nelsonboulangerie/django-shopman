"""Preparation print jobs: operator intent and relay delivery APIs."""

from __future__ import annotations

from dataclasses import replace

from django.urls import reverse
from django.utils.cache import patch_cache_control
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from rest_framework import serializers
from rest_framework.exceptions import APIException
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.backstage import station_trust
from shopman.backstage.api._production_mutations import (
    MutationAttemptSerializer,
    ProductionMutationValidationError,
    StrictMutationSerializer,
    validated_body,
)
from shopman.backstage.api.permissions import HasProductionCapability
from shopman.backstage.api.projections import projection_data
from shopman.backstage.models import PrintAgentCredential, PrintJob
from shopman.backstage.projections.production import (
    ProductionPrintDestinationProjection,
    build_production_weighing,
    resolve_production_access,
)
from shopman.backstage.services import print_jobs
from shopman.backstage.services.blind_prep_codes import allocate_blind_prep_codes


class PrintJobAPIError(APIException):
    def __init__(self, error: print_jobs.PrintJobError):
        self.status_code = error.status_code
        self.detail = {"detail": error.message, "error": {"code": error.code}}


def _validated(serializer_class, data) -> dict:
    serializer = serializer_class(data=data)
    try:
        serializer.is_valid(raise_exception=True)
    except serializers.ValidationError as exc:
        raise ProductionMutationValidationError(exc.detail) from exc
    return dict(serializer.validated_data)


class ProductionWeighingPrintJobSerializer(MutationAttemptSerializer):
    selected_date = serializers.DateField()
    position = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")
    base_recipe = serializers.CharField(required=False, allow_blank=True, max_length=100, default="")
    mode = serializers.ChoiceField(choices=("blind", "explicit"))
    transport = serializers.ChoiceField(choices=("relay", "browser"))
    ticket_refs = serializers.ListField(
        child=serializers.CharField(max_length=80, allow_blank=False),
        allow_empty=False,
        max_length=print_jobs.MAX_TICKETS_PER_REQUEST,
    )


class IdempotentJobActionSerializer(StrictMutationSerializer):
    idempotency_key = serializers.CharField(max_length=96, allow_blank=False, trim_whitespace=True)


class ReprintJobSerializer(IdempotentJobActionSerializer):
    transport = serializers.ChoiceField(choices=("relay", "browser"))


class ConfirmPrintJobSerializer(IdempotentJobActionSerializer):
    result = serializers.ChoiceField(choices=("confirmed", "incomplete", "not_printed", "failed"))
    detail = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class BrowserResultSerializer(IdempotentJobActionSerializer):
    result = serializers.ChoiceField(
        choices=("dialog_opened", "dialog_unavailable", "agent_spooled", "agent_failed")
    )
    detail = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")


class AgentUpdateAttemptSerializer(StrictMutationSerializer):
    from_build = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    to_build = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    result = serializers.ChoiceField(choices=("", "ok", "failed", "trying"), required=False, default="")
    reason = serializers.CharField(required=False, allow_blank=True, max_length=240, default="")
    at = serializers.CharField(required=False, allow_blank=True, max_length=40, default="")


class AgentUpdateSerializer(StrictMutationSerializer):
    """O que o agente sabe da própria atualização (#5618): diagnóstico, nunca autorização."""

    running = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    expected = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    checked_at = serializers.CharField(required=False, allow_blank=True, max_length=40, default="")
    last_attempt = AgentUpdateAttemptSerializer(required=False)


class AgentAutostartSerializer(StrictMutationSerializer):
    """O início automático que está de pé no balcão Windows (#5735)."""

    mode = serializers.ChoiceField(choices=("task", "startup", "none"))
    reason = serializers.CharField(required=False, allow_blank=True, max_length=240, default="")
    checked_at = serializers.CharField(required=False, allow_blank=True, max_length=40, default="")


class AgentTelemetrySerializer(StrictMutationSerializer):
    version = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")
    build = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    queue = serializers.CharField(required=False, allow_blank=True, max_length=160, default="")
    health = serializers.CharField(required=False, allow_blank=True, max_length=40, default="")
    # Accepted only for diagnostics. Authentication and routing always come
    # from the bearer credential, never from these self-reported values.
    agent_id = serializers.CharField(required=False, allow_blank=True, max_length=120, default="")
    station_ref = serializers.CharField(required=False, allow_blank=True, max_length=80, default="")
    update = AgentUpdateSerializer(required=False)
    autostart = AgentAutostartSerializer(required=False)


class AgentAckSerializer(AgentTelemetrySerializer):
    status = serializers.ChoiceField(choices=("spooled", "failed", "uncertain"))
    spooler_job_id = serializers.CharField(required=False, allow_blank=True, max_length=160, default="")
    detail = serializers.CharField(required=False, allow_blank=True, max_length=500, default="")
    payload_sha256 = serializers.RegexField(r"^[0-9a-f]{64}$")
    lease_token = serializers.CharField(min_length=20, max_length=128, trim_whitespace=True)


def destination_projection(*, request) -> ProductionPrintDestinationProjection:
    from shopman.cashman.models import Terminal

    from shopman.backstage.services.pos_hardware import DeviceAgentConfig

    station_ref = station_trust.station_ref(request)
    destination = print_jobs.resolve_destination(station_ref=station_ref)
    media = destination.config or print_jobs.PrinterConfig.browser_default()
    local_agent = None
    if station_ref:
        station = Terminal.objects.filter(ref=station_ref, is_active=True).first()
        if station is not None:
            local_agent = DeviceAgentConfig.from_terminal(station)
    local_agent_available = bool(local_agent and local_agent.available)
    return ProductionPrintDestinationProjection(
        label=destination.label,
        status_label=destination.status_label,
        available=destination.available,
        label_width_mm=media.label_width_mm,
        label_height_mm=media.label_height_mm,
        printable_width_mm=media.printable_width_mm,
        local_agent_available=local_agent_available,
        local_agent_url=local_agent.agent_url if local_agent_available else "",
        local_agent_token=local_agent.token if local_agent_available else "",
    )


def _weighing_for_request(request, body):
    access = resolve_production_access(
        request.user,
        trusted_station_ref=station_trust.station_ref(request),
        selected_date=body["selected_date"],
    )
    projection = build_production_weighing(
        selected_date=body["selected_date"],
        position_ref=body.get("position", ""),
        base_recipe=body.get("base_recipe", ""),
        access=access,
    )
    return replace(projection, print_destination=destination_projection(request=request))


class ProductionWeighingPrintJobCreateView(APIView):
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_print_prep"

    def post(self, request):
        action_href = "/api/v1/backstage/production/weighing/print-jobs/"
        raw_date = request.data.get("selected_date") if hasattr(request.data, "get") else None
        try:
            from django.utils.dateparse import parse_date

            selected_date = parse_date(str(raw_date or ""))
        except (TypeError, ValueError):
            selected_date = None
        if selected_date is None:
            raise ProductionMutationValidationError({"selected_date": "Informe uma data válida."})
        body = validated_body(
            request,
            ProductionWeighingPrintJobSerializer,
            projection_kind="weighing",
            action_kind="print_labels",
            action_href=action_href,
            action_ref=lambda value: (
                f"print_weighing:{value['selected_date'].isoformat()}:"
                f"{value.get('position', '')}:{value.get('base_recipe', '')}"
            ),
            selected_date=selected_date,
        )
        projection = _weighing_for_request(request, body)
        current = projection_data(
            projection,
            freshness_context=("weighing", projection.selected_date, f"user:{request.user.pk}"),
        )
        if print_jobs.projection_digest(current["source_revision"]) != print_jobs.projection_digest(body["source_revision"]):
            raise PrintJobAPIError(
                print_jobs.PrintJobError(
                    "A pesagem mudou desde que a tela foi aberta. Atualize antes de imprimir.",
                    code="stale_projection",
                    status_code=409,
                )
            )
        if not projection.codes_ready:
            allocate_blind_prep_codes(
                recipe_refs=tuple(ticket.recipe_ref for ticket in projection.tickets),
                selected_date=body["selected_date"],
            )
            projection = _weighing_for_request(request, body)
        try:
            job = print_jobs.create_job(
                projection=projection,
                mode=body["mode"],
                transport=body["transport"],
                ticket_refs=body["ticket_refs"],
                actor=request.user,
                station_ref=station_trust.station_ref(request),
                source_revision=body["source_revision"],
                idempotency_key=body["idempotency_key"],
            )
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        job = print_jobs.current_job(job)
        location = reverse("api-backstage-production-print-job", args=[job.ref])
        return Response(
            {"print_job": print_jobs.job_data(job, include_document=True)},
            status=201,
            headers={"Location": location},
        )


class OperatorPrintJobMixin:
    permission_classes = [HasProductionCapability]
    required_production_capability = "can_print_prep"

    def job(self, request, ref):
        # Só etiquetas, por lista fechada: a DANFE da entrega e a Via Cozinha
        # também são PrintJob, mas são papéis de outro dono
        # (services/order_danfe.py, services/kitchen_ticket_print.py), e
        # reimprimi-los por aqui passaria o documento deles pelo compositor de
        # etiqueta. O próximo tipo de papel nasce fora daqui sem precisar
        # lembrar de se excluir.
        job = (
            PrintJob.objects.select_related("target_terminal")
            .filter(
                ref=ref,
                kind__in=(PrintJob.Kind.PRODUCTION_WEIGHING, PrintJob.Kind.PRODUCTION_PREPARATION),
            )
            .first()
        )
        if job is None:
            raise PrintJobAPIError(print_jobs.PrintJobError("Impressão não encontrada.", code="job_not_found", status_code=404))
        access = getattr(request, "production_access", None)
        trusted_ref = station_trust.station_ref(request)
        allowed = bool(
            getattr(access, "can_manage_all", False)
            or job.requested_by_id == request.user.pk
            or (
                trusted_ref
                and trusted_ref
                in {
                    job.requested_station_ref,
                    job.target_terminal.ref if job.target_terminal_id else "",
                }
            )
        )
        if not allowed:
            raise PrintJobAPIError(
                print_jobs.PrintJobError(
                    "Esta impressão pertence a outro operador ou estação.",
                    code="job_forbidden",
                    status_code=403,
                )
            )
        return job

    def command_job(self, request, ref):
        """O trabalho com o veredito do relógio GRAVADO, antes de um comando.

        O poll (GET) só lê o estado vencido (``read_job_state``); o comando é
        que precisa do estado persistido, porque é dele que repetir e
        reimprimir partem.
        """
        return print_jobs.reconcile_job_state(self.job(request, ref))


class ProductionPrintJobStatusView(OperatorPrintJobMixin, APIView):
    def get(self, request, job_ref):
        job = print_jobs.current_job(self.job(request, job_ref))
        return Response({"print_job": print_jobs.job_data(job, include_document=True)})


class ProductionPrintJobRetryView(OperatorPrintJobMixin, APIView):
    def post(self, request, job_ref):
        body = _validated(IdempotentJobActionSerializer, request.data)
        try:
            job = print_jobs.retry_job(job=self.command_job(request, job_ref), actor=request.user, idempotency_key=body["idempotency_key"])
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        return Response({"print_job": print_jobs.job_data(print_jobs.current_job(job), include_document=True)})


class ProductionPrintJobReprintView(OperatorPrintJobMixin, APIView):
    def post(self, request, job_ref):
        body = _validated(ReprintJobSerializer, request.data)
        try:
            job = print_jobs.reprint_job(
                job=self.command_job(request, job_ref),
                actor=request.user,
                station_ref=station_trust.station_ref(request),
                transport=body["transport"],
                idempotency_key=body["idempotency_key"],
            )
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        return Response({"print_job": print_jobs.job_data(print_jobs.current_job(job), include_document=True)})


class ProductionPrintJobConfirmView(OperatorPrintJobMixin, APIView):
    def post(self, request, job_ref):
        body = _validated(ConfirmPrintJobSerializer, request.data)
        try:
            job = print_jobs.confirm_job(
                job=self.command_job(request, job_ref),
                actor=request.user,
                result=body["result"],
                detail=body["detail"],
                idempotency_key=body["idempotency_key"],
            )
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        return Response({"print_job": print_jobs.job_data(print_jobs.current_job(job), include_document=True)})


class ProductionPrintJobBrowserResultView(OperatorPrintJobMixin, APIView):
    def post(self, request, job_ref):
        body = _validated(BrowserResultSerializer, request.data)
        try:
            job = print_jobs.record_browser_result(
                job=self.command_job(request, job_ref),
                actor=request.user,
                result=body["result"],
                detail=body["detail"],
                idempotency_key=body["idempotency_key"],
            )
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        return Response({"print_job": print_jobs.job_data(print_jobs.current_job(job), include_document=True)})


class PrintAgentMixin:
    permission_classes = [AllowAny]
    authentication_classes = []

    def credential(self, request) -> PrintAgentCredential:
        header = str(request.headers.get("Authorization") or "")
        scheme, _, token = header.partition(" ")
        credential = PrintAgentCredential.authenticate(token if scheme.lower() == "bearer" else "")
        if credential is None:
            raise PrintJobAPIError(print_jobs.PrintJobError("Credencial do relay inválida.", code="invalid_agent_credential", status_code=401))
        remote_addr = request.META.get("REMOTE_ADDR")
        if remote_addr:
            credential.last_remote_addr = remote_addr
            credential.save(update_fields=("last_remote_addr",))
        return credential


class PrintAgentClaimView(PrintAgentMixin, APIView):
    def post(self, request):
        credential = self.credential(request)
        telemetry = _validated(AgentTelemetrySerializer, request.data)
        claimed = print_jobs.claim_next_job(credential=credential, telemetry=telemetry)
        if claimed is None:
            return Response(status=204)
        job, attempt, lease_token = claimed
        return Response({"job": print_jobs.claimed_job_data(job, attempt, lease_token)})


class PrintAgentAckView(PrintAgentMixin, APIView):
    def post(self, request, job_ref):
        credential = self.credential(request)
        body = _validated(AgentAckSerializer, request.data)
        try:
            job = print_jobs.acknowledge_job(
                credential=credential,
                job_ref=job_ref,
                status=body["status"],
                spooler_job_id=body["spooler_job_id"],
                detail=body["detail"],
                payload_sha256=body["payload_sha256"],
                lease_token=body["lease_token"],
                telemetry=body,
            )
        except print_jobs.PrintJobError as error:
            raise PrintJobAPIError(error) from error
        return Response({"print_job": print_jobs.job_data(job)})


class PrintAgentReleaseView(PrintAgentMixin, APIView):
    """O build que o servidor espera no balcão, para o agente se atualizar sozinho (#5618)."""

    def get(self, request):
        from shopman.backstage.projections.pos_agent import AGENT_SOURCE, agent_source_sha256

        self.credential(request)
        sha256 = agent_source_sha256()
        response = Response(
            {
                "build": sha256[:8], "sha256": sha256, "size": AGENT_SOURCE.stat().st_size if sha256 else 0,
                # Campos novos da telemetria que este servidor aceita: o agente só os manda depois de ler isto.
                "accepts": ["autostart"],
            }
        )
        patch_cache_control(response, no_store=True, private=True)
        return response


class PrintAgentReleaseSourceView(PrintAgentMixin, APIView):
    """O arquivo do agente, o mesmo do download do Admin, pela credencial do relay (#5618)."""

    def get(self, request):
        from django.http import FileResponse

        from shopman.backstage.projections.pos_agent import AGENT_SOURCE

        self.credential(request)
        if not AGENT_SOURCE.is_file():
            raise PrintJobAPIError(
                print_jobs.PrintJobError("O servidor não tem o arquivo do agente.", code="agent_source_missing", status_code=404)
            )
        response = FileResponse(AGENT_SOURCE.open("rb"), content_type="text/x-python; charset=utf-8")
        patch_cache_control(response, no_store=True, private=True)
        return response


class PrintAgentOriginsView(PrintAgentMixin, APIView):
    """As origens dos apps de operador que o agente do balcão aceita, sem reinstalar (#5602).

    A mesma lista que o comando de instalação leva em ``--origin``: muda o endereço do sistema
    (``SHOPMAN_*_BASE_URL``), e o balcão passa a aceitar o novo no minuto seguinte.
    """

    def get(self, request):
        from shopman.backstage.projections.pos_agent import operator_origins

        self.credential(request)
        response = Response({"allowed_origins": list(operator_origins())})
        patch_cache_control(response, no_store=True, private=True)
        return response


class PrintAgentPairSerializer(StrictMutationSerializer):
    code = serializers.CharField(max_length=64)
    station = serializers.CharField(max_length=80)


@method_decorator(ratelimit(key="ip", rate="10/m", method="POST", block=False), name="dispatch")
class PrintAgentPairView(APIView):
    """O instalador troca o código de uma vez pela credencial do relay (DEV-2026-1508).

    Sem sessão e sem bearer: o próprio código é a prova, vale minutos e uma vez.
    Fora de qualquer contorno geral de autenticação; o limite por IP segura
    tentativa em série, e cada recusa diz a causa com o código que o agente lê.
    """

    permission_classes = [AllowAny]
    authentication_classes = []

    def post(self, request):
        from shopman.backstage.services.pos_hardware import DeviceAgentConfig
        from shopman.backstage.services.print_agent_pairing import PairingRefused, redeem_pairing
        from shopman.shop.services.auth import client_ip

        if getattr(request, "limited", False):
            return Response(
                {
                    "detail": "Muitas tentativas deste endereço.",
                    "error": {"code": "pairing_rate_limited", "recovery": "Espere um minuto e rode o mesmo comando."},
                },
                status=429,
            )
        body = _validated(PrintAgentPairSerializer, request.data)
        try:
            pairing, bearer = redeem_pairing(
                code=body["code"],
                station_ref=body["station"],
                remote_addr=client_ip(request) or None,
            )
        except PairingRefused as refused:
            return Response(
                {"detail": refused.detail, "error": {"code": refused.code, "recovery": refused.recovery}},
                status=refused.status,
            )
        response = Response(
            {
                "relay_token": bearer,
                # O token local da gaveta vem com o código: o instalador não o leva no arquivo (#5702).
                "agent_token": DeviceAgentConfig.from_terminal(pairing.terminal).token,
                "station": pairing.terminal.ref,
                "terminal_label": pairing.terminal.label or pairing.terminal.ref,
            }
        )
        patch_cache_control(response, no_store=True, private=True)
        return response
