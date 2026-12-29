"""
Backstage Catalog API — matriz produto × superfície (read) + mutações (write).

Contrato consumido pelo Gestor (Nuxt). Read = projection da matriz; write =
pausa/publica/preço por célula e bulk scoped a superfície/coleção/seleção.
Gate: ``shop.manage_catalog``. Mutações delegam ao facade
``backstage.services.catalog`` (que dispara o auto-trigger / reconcilia).
"""

from __future__ import annotations

from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.backstage.api.permissions import HasBackstagePermission
from shopman.backstage.api.projections import projection_data, read_data
from shopman.backstage.api.telemetry import OperationalObservationMixin
from shopman.backstage.parsing import as_int
from shopman.backstage.services import catalog as catalog_service
from shopman.backstage.services.exceptions import (
    AiAssistError,
    AiAssistNotConfigured,
    CatalogError,
)
from shopman.shop.observability import ServerTimingMixin
from shopman.shop.services.refusals import named_error_payload


def _actor(request) -> str:
    """Quem agiu = quem está logado. A segunda identidade deixou de existir (D1-B)."""
    user = getattr(request, "user", None)
    return getattr(user, "username", None) or "operator"



def _not_applied(exc) -> dict:
    """Recusa no dialeto da casa: ``{detail, field, errors}`` quando há campo."""
    body = {"outcome": "not_applied", "detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}
    field = getattr(exc, "field", "")
    if field:
        body["field"] = field
        body["errors"] = {field: [str(exc)]}
    return body

class _CatalogBase(OperationalObservationMixin, APIView):
    permission_classes = [HasBackstagePermission]
    required_permission = "shop.manage_catalog"


class _CatalogPeriodSerializer(serializers.Serializer):
    date_from = serializers.DateField(required=False)
    date_to = serializers.DateField(required=False)

    def validate(self, attrs):
        if attrs.get("date_from") and attrs.get("date_to") and attrs["date_to"] < attrs["date_from"]:
            raise serializers.ValidationError({"date_to": ["A data final deve ser igual ou posterior à inicial."]})
        return attrs


@extend_schema_view(
    get=extend_schema(
        tags=["backstage"],
        summary="Catalog matrix (produto × superfície)",
        parameters=[_CatalogPeriodSerializer],
        responses={200: OpenApiResponse(description="Matriz de catálogo por superfície.")},
    ),
)
class CatalogMatrixView(ServerTimingMixin, _CatalogBase):
    def get(self, request):
        from shopman.backstage.projections.catalog import (
            build_catalog_matrix,
            curation_actions,
            product_create_action,
        )

        params = request.query_params
        period = _CatalogPeriodSerializer(data=params)
        period.is_valid(raise_exception=True)
        collection_ref = (params.get("collection") or "").strip()
        query = (params.get("q") or "").strip()
        order = (params.get("order") or "name").strip()
        filters = {name: params.get(name) == "true"
            for name in ("archived", "is_published", "is_sellable", "has_vocation", "pim_complete") if params.get(name) in ("true", "false")}
        # Listas de opção da faceta (estoque e envio): valor fora da lista é
        # ignorado pela projection, então não há recorte torto.
        for name in ("stock", "sync_status"):
            values = [part.strip() for part in (params.get(name) or "").split(",") if part.strip()]
            if values:
                filters[name] = values
        surface = [part.strip() for part in (params.get("surface") or "").split(",") if part.strip()]
        if surface:
            filters["surface"] = surface
        matrix = build_catalog_matrix(collection_ref, user=request.user, query=query, order=order,
            page=as_int(params, "page", default=1) or 1,
            page_size=as_int(params, "page_size", default=50) or 50, filters=filters, **period.validated_data)
        actions = (*curation_actions(collection_ref, request.user), product_create_action(request.user))
        return Response(read_data(matrix=projection_data(matrix), collection_ref=collection_ref,
            actions=[projection_data(action) for action in actions]))


class CatalogCellView(_CatalogBase):
    """One intended cell patch, with independent revisions and a local receipt."""

    def _scope(self, request, ref):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"operation": "catalog.cell", "actor": request.user.pk, "ref": ref})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key, ref = request.query_params.get("idempotency_key"), request.query_params.get("ref")
        if not key or not ref:
            return Response({"detail": "Informe a intenção e o recurso."}, status=400)
        try:
            result = lookup_local_mutation(scope=self._scope(request, ref), key=key)
            if result is None:
                return Response({"outcome": "unknown"}, status=202)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)

    def post(self, request):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        if not isinstance(data, dict):
            return Response({"detail": "Informe os campos da célula."}, status=400)
        sku, surface_ref = data.get("sku"), data.get("surface_ref")
        key = request.headers.get("Idempotency-Key")
        revisions, base = data.get("base_revisions"), data.get("base_revision")
        if not all(isinstance(value, str) and value for value in (sku, surface_ref, key, base)) or len(key) > 128 or not isinstance(revisions, dict):
            return Response({"detail": "Atualize a célula: a gravação exige intenção e revisão."}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira a célula."}, status=409)
        patch = {field: data[field] for field in ("is_published", "is_sellable", "price_q", "min_qty") if field in data}
        if "price_q" in patch:
            patch["price_q"] = as_int(data, "price_q", default=None)
        ref = mutation_fingerprint({"sku": sku, "surface": surface_ref})
        scope = self._scope(request, ref)

        def execute():
            try:
                item = catalog_service.set_cell(sku, surface_ref, **patch, actor=_actor(request), expected_revisions=revisions)
            except CatalogConflict as exc:
                return {"outcome": "not_applied", "detail": str(exc), "current": getattr(exc, "current", {}), "conflicting_fields": getattr(exc, "fields", [])}, 409
            except CatalogError as exc:
                return _not_applied(exc), 400
            return {"ok": True, "outcome": "applied", "intention": key, "sku": sku, "surface_ref": surface_ref,
                "is_published": item.is_published, "is_sellable": item.is_sellable, "price_q": item.price_q, "min_qty": str(getattr(item, "min_qty", ""))}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key,
                fingerprint=mutation_fingerprint({"scope": scope, "base": base, "revisions": revisions, "patch": patch}), execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra edição.", "code": "intention_conflict"}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)


class _CatalogBatchView(_CatalogBase):
    """Lote numa ida, com recibo linha a linha e recibo local."""

    operation = ""
    list_key = ""
    command = None

    def _scope(self, request):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": self.operation})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = str(request.query_params.get("idempotency_key") or "")
        if not key:
            return Response({"detail": "Informe a intenção."}, status=400)
        try:
            receipt = lookup_local_mutation(scope=self._scope(request), key=key)
        except RemoteMutationInProgress:
            receipt = None
        if receipt is None:
            return Response({"outcome": "unknown", "detail": "Resultado ainda não confirmado."}, status=202)
        return Response(receipt.response_body, status=receipt.response_code)

    def post(self, request):
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        key = request.headers.get("Idempotency-Key") or (data.get("idempotency_key") if isinstance(data, dict) else None)
        entries = data.get(self.list_key) if isinstance(data, dict) else None
        if (not isinstance(data, dict) or not isinstance(entries, list) or not entries
                or not isinstance(key, str) or not key or len(key) > 128 or not data.get("base_revision")):
            return Response({"detail": "Atualize o catálogo: o lote exige intenção e revisão.", "error": {"code": "intention_required"}}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira o lote.", "error": {"code": "actor_changed"}}, status=409)
        payload = {self.list_key: entries}
        scope = self._scope(request)
        fingerprint = mutation_fingerprint({"scope": scope, "payload": payload})

        def execute():
            try:
                result = type(self).command(entries, actor=_actor(request))
            except CatalogError as exc:
                return _not_applied(exc), 400
            return {"ok": True, "outcome": "applied", "intention": key, **result}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outro lote.", "error": {"code": "intention_conflict"}}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "unknown", "detail": "Lote em processamento; consulte esta intenção."}, status=202)


class CatalogCellsView(_CatalogBatchView):
    """Tabelão por canal: preço e flags de várias células numa ida."""

    operation = "catalog.cells"
    list_key = "cells"
    command = staticmethod(catalog_service.set_cells)


class CatalogProductSheetView(_CatalogBatchView):
    """Tabelão de produtos: GET sem intenção lê a planilha; POST grava as linhas."""

    operation = "catalog.product-sheet"
    list_key = "rows"
    command = staticmethod(catalog_service.set_product_rows)

    def get(self, request):
        if request.query_params.get("idempotency_key"):
            return super().get(request)
        return Response(catalog_service.product_sheet())


class CatalogProductsDuplicateView(_CatalogBatchView):
    """Duplicar vários: uma cópia oculta e fora de venda por produto selecionado."""

    operation = "catalog.products-duplicate"
    list_key = "products"
    command = staticmethod(catalog_service.duplicate_products)


class CatalogProductArchiveView(_CatalogBase):
    """Arquivar/desarquivar um ou vários produtos, com recibo por linha."""

    def _scope(self, request):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": "catalog.products-active"})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = str(request.query_params.get("idempotency_key") or "")
        if not key:
            return Response({"detail": "Informe a intenção."}, status=400)
        try:
            receipt = lookup_local_mutation(scope=self._scope(request), key=key)
        except RemoteMutationInProgress:
            receipt = None
        if receipt is None:
            return Response({"outcome": "unknown", "detail": "Resultado ainda não confirmado."}, status=202)
        return Response(receipt.response_body, status=receipt.response_code)

    def post(self, request):
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data if isinstance(request.data, dict) else {}
        key = request.headers.get("Idempotency-Key") or data.get("idempotency_key")
        products = data.get("products")
        is_active = data.get("is_active")
        if (
            not isinstance(key, str)
            or not key
            or len(key) > 128
            or not isinstance(products, list)
            or not products
            or not isinstance(is_active, bool)
            or not data.get("base_revision")
        ):
            return Response({"detail": "Atualize os produtos e confirme o gesto.", "error": {"code": "intention_required"}}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira os produtos.", "error": {"code": "actor_changed"}}, status=409)

        scope = self._scope(request)
        fingerprint = mutation_fingerprint({"scope": scope, "products": products, "is_active": is_active})

        def execute():
            try:
                receipt = catalog_service.set_products_active(products, is_active=is_active, actor=request.user)
            except CatalogError as exc:
                return _not_applied(exc), 400
            return {"ok": True, "outcome": "applied", "intention": key, **receipt}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outro gesto.", "error": {"code": "intention_conflict"}}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "unknown", "detail": "Gesto em processamento; consulte esta intenção."}, status=202)

class CatalogProductOptionsView(ServerTimingMixin, _CatalogBase):
    """Busca leve de produtos para compor um combo, sem montar a matriz."""

    def get(self, request):
        from django.db.models import Q
        from shopman.offerman.models import Product

        term = str(request.query_params.get("q") or "").strip()[:200]
        products = Product.objects.filter(is_active=True)
        if term:
            products = products.filter(Q(name__icontains=term) | Q(sku__icontains=term))
        rows = list(products.order_by("name", "sku").values("sku", "name", "unit")[:21])
        return Response({"products": rows[:20], "has_next": len(rows) > 20})


class CatalogNcmView(ServerTimingMixin, _CatalogBase):
    """O texto oficial de um NCM e os CEST possíveis, para quem classifica o produto."""

    def get(self, request, ncm):
        try:
            return Response(catalog_service.ncm_lookup(ncm))
        except CatalogError as exc:
            return Response({"detail": str(exc), "field": "ncm", "errors": {"ncm": [str(exc)]}}, status=400)


class CatalogProductDetailView(ServerTimingMixin, _CatalogBase):
    """Partial product edits have leaf revisions and an atomic local receipt."""

    def _scope(self, request, sku):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": "catalog.product-detail", "sku": sku})

    def _read(self, request, sku):
        from shopman.backstage.projections.catalog import product_detail_action

        product = catalog_service.get_product_detail(sku)
        from shopman.offerman.models import ListingItem

        from shopman.backstage.projections.catalog import cell_action
        from shopman.shop.models import Channel
        from shopman.shop.services import listing_mirror

        items = {item.listing.ref: item for item in ListingItem.objects.filter(product__sku=sku).select_related("listing", "product").order_by("-min_qty", "-pk")}
        links = []
        for channel in Channel.objects.filter(commerce_policy=Channel.CommercePolicy.ORDER).order_by("display_order", "pk"):
            item = items.get(channel.ref)
            action = projection_data(cell_action(sku, channel.ref, request.user, item=item, unit=product["unit"]))
            source = listing_mirror.source_ref_from_config(channel.config)
            if source:
                action["enabled"] = False
                action["reason"] = "Este canal acompanha o catálogo de outro canal. Edite o canal de origem."
            links.append({"surface_ref": channel.ref, "name": channel.name, "in_listing": item is not None,
                "price_q": item.price_q if item else product["base_price_q"], "min_qty": str(item.min_qty) if item else "1",
                "is_published": item.is_published if item else False, "is_sellable": item.is_sellable if item else False,
                "action": action})
        product["listing_links"] = links
        return {"product": product, "action": projection_data(product_detail_action(sku, product, request.user))}

    def get(self, request, sku: str):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        try:
            key = request.query_params.get("idempotency_key")
            if not key:
                return Response(self._read(request, sku))
            # A receipt is a committed fact, independent of a later projection
            # outage or product removal. This GET must never re-run that read.
            receipt = lookup_local_mutation(scope=self._scope(request, sku), key=key)
            if receipt is None:
                return Response({"outcome": "unknown"}, status=202)
            return Response(receipt.response_body, status=receipt.response_code)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)
        except CatalogError as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}, status=404)

    def patch(self, request, sku: str):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        key = request.headers.get("Idempotency-Key") or data.get("idempotency_key")
        patch = data.get("patch")
        revisions = data.get("base_revisions")
        if not isinstance(key, str) or not key or len(key) > 128 or not isinstance(patch, dict) or not isinstance(revisions, dict) or not data.get("base_revision"):
            return Response({"detail": "Atualize o produto: a gravação exige intenção e revisão.", "code": "intention_required"}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira o produto.", "code": "actor_changed"}, status=409)
        scope = self._scope(request, sku)
        fingerprint = mutation_fingerprint({"scope": scope, "patch": patch, "revisions": revisions, "base": data["base_revision"]})

        def execute():
            try:
                catalog_service.update_product_detail(sku, patch, actor=_actor(request), expected_revisions=revisions)
            except CatalogConflict as exc:
                return {"outcome": "not_applied", "detail": str(exc), "conflicting_fields": getattr(exc, "fields", [])}, 409
            except CatalogError as exc:
                body = {"outcome": "not_applied", "detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}
                if getattr(exc, "field", None):
                    body["field"] = exc.field
                return body, 400
            return {"ok": True, "outcome": "applied", "intention": key, "sku": sku, "changed_fields": list(patch)}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=execute)
            return Response({**result.response_body, "replayed": result.replayed, **self._read(request, sku)}, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra edição.", "code": "intention_conflict"}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)
        except CatalogError as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}, status=404)


class CatalogProductView(CatalogProductDetailView):
    """Global switches reuse the product editor's atomic writer and receipt."""

    http_method_names = ["get", "post", "head", "options"]

    def get(self, request):
        sku = request.query_params.get("ref")
        if not isinstance(sku, str) or not sku:
            return Response({"detail": "Informe o produto da intenção."}, status=400)
        return super().get(request, sku)

    def post(self, request):
        data = request.data
        if not isinstance(data, dict):
            return Response({"detail": "Informe os campos do produto."}, status=400)
        sku, patch = data.get("sku"), data.get("patch")
        if not isinstance(sku, str) or not sku or not isinstance(patch, dict) or not patch or set(patch) - {"is_published", "is_sellable"} or any(value is None for value in patch.values()):
            return Response({"detail": "Atualize o catálogo e confirme a disponibilidade do produto."}, status=400)
        return super().patch(request, sku)


class CatalogProductPurchaseView(_CatalogBase):
    """"Permitir compra": liga/desliga o cadastro de compra do mesmo SKU."""

    def post(self, request, sku: str):
        data = request.data if isinstance(request.data, dict) else {}
        enabled = data.get("enabled")
        if not isinstance(enabled, bool):
            return Response({"detail": "Diga se a compra deste produto fica permitida (sim ou não).", "field": "enabled"}, status=400)
        try:
            product = catalog_service.set_purchasable(sku, enabled)
        except CatalogError as exc:
            return Response({"detail": str(exc), "field": "enabled", "error": named_error_payload(exc, code="catalog_refused")}, status=400)
        message = (
            "Compra permitida: o item aparece no Compras e já pode receber nota."
            if enabled else "Compra desligada: o item sai do Compras. Custo e histórico ficam guardados."
        )
        return Response({"ok": True, "product": product, "message": message})


class CatalogAiAssistView(_CatalogBase):
    """Sugere o conteúdo de UM campo de texto de um produto (assist de IA).

    Por campo, nunca em lote: o operador pede a sugestão de um campo e aceita ou
    descarta ela sozinha na superfície. Não grava nada — quem persiste é o PATCH
    do produto (ou o POST social), depois do "Aceitar".

    503 quando não há conexão de IA para ``copy``: a superfície mostra um
    aviso, não um erro. O assist é conveniência, não caminho crítico.
    """

    def post(self, request):
        sku = (request.data.get("sku") or "").strip()
        field = (request.data.get("field") or "").strip()
        if not sku or not field:
            return Response({"detail": "sku e field são obrigatórios."}, status=400)

        try:
            suggestion = catalog_service.ai_assist_field(
                sku, field, current_value=str(request.data.get("current_value") or "")
            )
        except AiAssistNotConfigured as exc:
            return Response({"detail": str(exc)}, status=503)
        except AiAssistError as exc:
            return Response({"detail": str(exc)}, status=502)
        except CatalogError as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}, status=400)

        return Response({"suggestion": suggestion})


class _CatalogPreviewMutationView(_CatalogBase):
    """Exact preview and atomic local receipt; remote sync is independently recoverable."""

    operation = ""
    preview_command = None
    apply_command = None

    def _scope(self, request):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": self.operation})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = str(request.query_params.get("idempotency_key") or "")
        if not key:
            return Response({"detail": "Informe a intenção."}, status=400)
        try:
            receipt = lookup_local_mutation(scope=self._scope(request), key=key)
        except RemoteMutationInProgress:
            receipt = None
        if receipt is None:
            return Response({"outcome": "unknown", "detail": "Resultado ainda não confirmado."}, status=202)
        return Response(receipt.response_body, status=receipt.response_code)

    def post(self, request):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = dict(request.data)
        try:
            if data.get("preview") is True:
                return Response({"preview": self.preview_command(data, actor_id=request.user.pk)})
            key = request.headers.get("Idempotency-Key") or data.get("idempotency_key")
            if not isinstance(key, str) or not key or len(key) > 128 or not data.get("base_revision"):
                return Response({"detail": "Atualize o Gestor e revise a prévia antes de confirmar.", "error": {"code": "intention_required"}}, status=400)
            if data.get("expected_actor_id") != request.user.pk:
                return Response({"detail": "A identificação mudou. Revise a prévia.", "error": {"code": "actor_changed"}}, status=409)
            scope = self._scope(request)
            payload = {key: value for key, value in data.items() if key not in {"idempotency_key", "preview"}}

            def execute():
                try:
                    body = self.apply_command(payload, actor_id=request.user.pk)
                    return body, 422 if body.get("outcome") == "not_applied" else 200
                except CatalogConflict as exc:
                    return {"outcome": "not_applied", "detail": str(exc), "error": {"code": "catalog_changed"}}, 409
                except CatalogError as exc:
                    return _not_applied(exc), 400

            result = run_idempotent_mutation(
                scope=scope, key=key, fingerprint=mutation_fingerprint({"scope": scope, "payload": payload}), execute=execute,
            )
            return Response(result.response_body, status=result.response_code)
        except CatalogError as exc:
            # A prévia recusa no mesmo dialeto da confirmação: o campo vai junto.
            return Response(_not_applied(exc), status=400)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra alteração.", "error": {"code": "intention_conflict"}}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "unknown", "detail": "Alteração em processamento; consulte esta intenção."}, status=202)


class CatalogBulkPriceView(_CatalogPreviewMutationView):
    operation = "catalog.bulk-price"
    preview_command = staticmethod(catalog_service.preview_bulk_price)
    apply_command = staticmethod(catalog_service.apply_bulk_price_intention)


class CatalogBulkView(_CatalogPreviewMutationView):
    operation = "catalog.bulk-publication"
    preview_command = staticmethod(catalog_service.preview_bulk_publication)
    apply_command = staticmethod(catalog_service.apply_bulk_publication_intention)


class CatalogProductImportView(_CatalogPreviewMutationView):
    """Import CSV de produto: previa sem gravar, aplicacao com intencao e recibo."""

    operation = "catalog.product-import"
    preview_command = staticmethod(catalog_service.preview_product_import)
    apply_command = staticmethod(catalog_service.apply_product_import)

class _CatalogReorderView(_CatalogBase):
    operation = ""
    field = ""

    def _scope(self, request, ref):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"actor": request.user.pk, "operation": self.operation, "ref": ref})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = request.query_params.get("idempotency_key")
        ref = request.query_params.get("ref", "")
        if not key:
            return Response({"detail": "Informe a intenção para consultar."}, status=400)
        try:
            result = lookup_local_mutation(scope=self._scope(request, ref), key=key)
            if result is None:
                return Response({"outcome": "unknown"}, status=202)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)

    def post(self, request):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        key = request.headers.get("Idempotency-Key")
        ref = data.get("ref", "")
        ordered = data.get(self.field)
        base = data.get("base_revision")
        if not isinstance(key, str) or not key or len(key) > 128 or not isinstance(base, str) or not base:
            return Response({"detail": "Atualize o catálogo: a ordenação exige intenção e revisão."}, status=400)
        if not isinstance(ref, str) or not isinstance(ordered, list) or not ordered or any(not isinstance(value, str) for value in ordered):
            return Response({"detail": "Informe a coleção e a lista completa de referências."}, status=400)
        if (self.operation == "reorder-items" and not ref) or (self.operation == "reorder-collections" and ref):
            return Response({"detail": "O recurso não corresponde à ordenação."}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira a ordem."}, status=409)
        scope = self._scope(request, ref)

        def execute():
            try:
                if self.operation == "reorder-items":
                    count = catalog_service.reorder_collection_items(ref, ordered, actor=_actor(request), expected_revision=base)
                else:
                    count = catalog_service.reorder_collections(ordered, actor=_actor(request), expected_revision=base)
            except CatalogConflict as exc:
                return {"outcome": "not_applied", "detail": str(exc)}, 409
            except CatalogError as exc:
                return _not_applied(exc), 400
            return {"ok": True, "outcome": "applied", "count": count}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key,
                fingerprint=mutation_fingerprint({"scope": scope, "base": base, "ordered": ordered}), execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra ordem.", "code": "intention_conflict"}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)


class CatalogReorderCollectionsView(_CatalogReorderView):
    operation = "reorder-collections"
    field = "ordered_refs"


class CatalogReorderItemsView(_CatalogReorderView):
    operation = "reorder-items"
    field = "ordered_skus"


class CatalogSyncStatusView(_CatalogBase):
    """Estado de sync por produto × plataforma (para o selo de cada célula)."""

    def get(self, request):
        from shopman.shop.services.catalog_sync import sync_status_map

        channel_ref = (request.query_params.get("channel_ref") or "").strip() or None
        skus_param = (request.query_params.get("sku") or "").strip()
        skus = [s for s in (part.strip() for part in skus_param.split(",")) if s] or None
        return Response({"sync_status": sync_status_map(skus, channel_ref=channel_ref)})


class CatalogSocialView(CatalogProductDetailView):
    """Social subset of the same product writer; old unversioned bodies cannot write."""

    http_method_names = ["get", "post", "head", "options"]

    @staticmethod
    def _social_response(response):
        data = response.data
        if "product" in data:
            product = data.pop("product")
            data.update(sku=product["sku"], social=product["social"])
            action = data["action"]
            action.update(ref="edit-social", method="POST")
            action["payload_schema"]["ref"] = product["sku"]
        return response

    def get(self, request):
        sku = request.query_params.get("sku") or request.query_params.get("ref")
        if not isinstance(sku, str) or not sku:
            return Response({"detail": "sku é obrigatório."}, status=400)
        return self._social_response(super().get(request, sku))

    def post(self, request):
        sku, patch = request.data.get("sku"), request.data.get("patch")
        if not isinstance(sku, str) or not sku or not isinstance(patch, dict) or set(patch) != {"social"}:
            return Response({"detail": "Atualize os dados sociais: a edição exige intenção, revisão e campos explícitos."}, status=400)
        return self._social_response(super().patch(request, sku))


class CatalogResyncView(_CatalogBase):
    """One enqueue decision, with canonical task refs and a durable receipt."""

    def _scope(self, request, sku):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"operation": "catalog.resync", "sku": sku, "actor": request.user.pk})

    def get(self, request):
        from shopman.backstage.projections.catalog import resync_action
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        sku = request.query_params.get("sku") or request.query_params.get("ref")
        if not isinstance(sku, str) or not sku:
            return Response({"detail": "Informe o produto."}, status=400)
        try:
            key = request.query_params.get("idempotency_key")
            if key:
                receipt = lookup_local_mutation(scope=self._scope(request, sku), key=key)
                return Response(receipt.response_body, status=receipt.response_code) if receipt else Response({"outcome": "unknown"}, status=202)
            product, targets = catalog_service.resync_snapshot(sku)
            return Response({"action": projection_data(resync_action(product, targets, request.user))})
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)
        except CatalogError as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}, status=404)

    def post(self, request):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        sku, key = data.get("sku"), request.headers.get("Idempotency-Key") or data.get("idempotency_key")
        if not isinstance(sku, str) or not sku or not isinstance(key, str) or not key or len(key) > 128 or not data.get("base_revision"):
            return Response({"detail": "Atualize o catálogo: o reenvio exige intenção e revisão."}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira o produto."}, status=409)
        payload = {"sku": sku, "channel_ref": data.get("channel_ref") or "", "base_revision": data["base_revision"]}
        scope = self._scope(request, sku)

        def execute():
            try:
                return catalog_service.apply_resync_intention(payload), 200
            except CatalogConflict as exc:
                return {"outcome": "not_applied", "detail": str(exc)}, 409
            except CatalogError as exc:
                return _not_applied(exc), 400

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=mutation_fingerprint(payload), execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outro reenvio.", "code": "intention_conflict"}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)


class CatalogProductCreateView(_CatalogBase):
    """Cria um produto do zero, com intenção, revisão e recibo local."""

    def _scope(self, request):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk, "operation": "catalog.product-create"})

    def get(self, request):
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        key = str(request.query_params.get("idempotency_key") or "")
        if not key:
            return Response({"detail": "Informe a intenção."}, status=400)
        try:
            receipt = lookup_local_mutation(scope=self._scope(request), key=key)
        except RemoteMutationInProgress:
            receipt = None
        if receipt is None:
            return Response({"outcome": "unknown", "detail": "Resultado ainda não confirmado."}, status=202)
        return Response(receipt.response_body, status=receipt.response_code)

    def post(self, request):
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        key = request.headers.get("Idempotency-Key") or (data.get("idempotency_key") if isinstance(data, dict) else None)
        if not isinstance(data, dict) or not isinstance(key, str) or not key or len(key) > 128 or not data.get("base_revision"):
            return Response({"detail": "Atualize o catálogo: a criação exige intenção e revisão.", "error": {"code": "intention_required"}}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira o produto.", "error": {"code": "actor_changed"}}, status=409)
        payload = {name: value for name, value in data.items() if name not in {"idempotency_key"}}
        scope = self._scope(request)
        fingerprint = mutation_fingerprint({"scope": scope, "payload": payload})

        def execute():
            try:
                product, enrichment = catalog_service.create_product(payload, actor=_actor(request))
            except CatalogError as exc:
                body = {"outcome": "not_applied", "detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}
                if getattr(exc, "field", None):
                    body["field"] = exc.field
                return body, 400
            result = {"ok": True, "outcome": "applied", "intention": key, "product": product}
            if enrichment is not None:
                result["enrichment"] = enrichment
            return result, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra criação.", "error": {"code": "intention_conflict"}}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "unknown", "detail": "Criação em processamento; consulte esta intenção."}, status=202)


class CatalogProductDuplicateView(_CatalogBase):
    """Duplica o conteúdo de um produto num SKU novo, com intenção e revisão."""

    def _scope(self, request, sku):
        from shopman.shop.services.remote_mutations import mutation_fingerprint

        return mutation_fingerprint({"version": 1, "actor": request.user.pk,
            "operation": "catalog.product-duplicate", "sku": sku})

    def get(self, request):
        from shopman.backstage.projections.catalog import product_duplicate_action
        from shopman.shop.services.remote_mutations import RemoteMutationInProgress, lookup_local_mutation

        sku = request.query_params.get("ref") or request.query_params.get("sku")
        if not isinstance(sku, str) or not sku:
            return Response({"detail": "Informe o produto de origem."}, status=400)
        try:
            key = request.query_params.get("idempotency_key")
            if key:
                receipt = lookup_local_mutation(scope=self._scope(request, sku), key=key)
                return Response(receipt.response_body, status=receipt.response_code) if receipt else Response({"outcome": "unknown"}, status=202)
            detail = catalog_service.get_product_detail(sku)
            return Response({
                "source": {"sku": detail["sku"], "name": detail["name"]},
                "suggested_sku": catalog_service.suggested_duplicate_sku(sku),
                "suggested_name": catalog_service.suggested_duplicate_name(detail["name"]),
                "action": projection_data(product_duplicate_action(sku, request.user)),
            })
        except RemoteMutationInProgress:
            return Response({"outcome": "in_progress"}, status=202)
        except CatalogError as exc:
            return Response({"detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}, status=404)

    def post(self, request):
        from shopman.backstage.services.exceptions import CatalogConflict
        from shopman.shop.services.remote_mutations import (
            RemoteMutationConflict,
            RemoteMutationInProgress,
            mutation_fingerprint,
            run_idempotent_mutation,
        )

        data = request.data
        key = request.headers.get("Idempotency-Key") or (data.get("idempotency_key") if isinstance(data, dict) else None)
        sku = data.get("ref") if isinstance(data, dict) else None
        if (not isinstance(data, dict) or not isinstance(sku, str) or not sku
                or not isinstance(key, str) or not key or len(key) > 128 or not data.get("base_revision")):
            return Response({"detail": "Atualize o catálogo: a cópia exige intenção e revisão.", "error": {"code": "intention_required"}}, status=400)
        if data.get("expected_actor_id") != request.user.pk:
            return Response({"detail": "A identificação mudou. Confira o produto.", "error": {"code": "actor_changed"}}, status=409)
        payload = {name: value for name, value in data.items() if name not in {"idempotency_key"}}
        scope = self._scope(request, sku)
        fingerprint = mutation_fingerprint({"scope": scope, "payload": payload})

        def execute():
            try:
                product = catalog_service.duplicate_product(sku, payload, actor=_actor(request),
                    expected_revision=payload.get("base_revision"))
            except CatalogConflict as exc:
                return {"outcome": "not_applied", "detail": str(exc), "error": {"code": "catalog_changed"}}, 409
            except CatalogError as exc:
                body = {"outcome": "not_applied", "detail": str(exc), "error": named_error_payload(exc, code="catalog_refused")}
                if getattr(exc, "field", None):
                    body["field"] = exc.field
                return body, 400
            return {"ok": True, "outcome": "applied", "intention": key,
                "sku": payload.get("sku"), "product": product}, 200

        try:
            result = run_idempotent_mutation(scope=scope, key=key, fingerprint=fingerprint, execute=execute)
            return Response(result.response_body, status=result.response_code)
        except RemoteMutationConflict:
            return Response({"detail": "Esta intenção já representa outra cópia.", "error": {"code": "intention_conflict"}}, status=409)
        except RemoteMutationInProgress:
            return Response({"outcome": "unknown", "detail": "Cópia em processamento; consulte esta intenção."}, status=202)


class CatalogProductDraftView(_CatalogBase):
    """Rascunho por GTIN para a tela de criar: campos com origem e correlação."""

    def post(self, request):
        data = request.data
        gtin = data.get("gtin") if isinstance(data, dict) else None
        try:
            draft = catalog_service.product_draft(gtin)
        except CatalogError as exc:
            return Response({"detail": str(exc), "field": "gtin", "error": named_error_payload(exc, code="catalog_refused")}, status=400)
        return Response({"draft": draft})


class CatalogProductPhotoView(_CatalogBase):
    """Melhoria DETERMINÍSTICA da foto; sem provedor ligado, 503 e a tela avisa."""

    def post(self, request):
        from shopman.backstage.services.exceptions import AiAssistNotConfigured

        image = request.data.get("image") if isinstance(request.data, dict) else None
        try:
            return Response(catalog_service.enhance_product_photo(image))
        except AiAssistNotConfigured as exc:
            return Response({"detail": str(exc)}, status=503)
        except CatalogError as exc:
            return Response({"detail": str(exc), "field": "image", "error": named_error_payload(exc, code="catalog_refused")}, status=400)


class CatalogProductPhotoUploadView(_CatalogBase):
    """Grava a foto no storage default e devolve a URL; sem storage, 503."""

    def post(self, request):
        from shopman.backstage.services.exceptions import AiAssistNotConfigured

        data = request.data if isinstance(request.data, dict) else {}
        try:
            return Response(catalog_service.store_product_photo(data.get("image"), filename=data.get("filename") or ""))
        except AiAssistNotConfigured as exc:
            return Response({"detail": str(exc)}, status=503)
        except CatalogError as exc:
            return Response({"detail": str(exc), "field": "image", "error": named_error_payload(exc, code="catalog_refused")}, status=400)


