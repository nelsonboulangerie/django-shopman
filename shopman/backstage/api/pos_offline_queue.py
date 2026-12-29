"""O dispositivo do caixa declara as vendas que guarda sem enviar (DEV-2026-298, #3758).

A tela só declara; quem decide o que segura o fechamento é o servidor (``pos.close_pendencies``).
"""

from __future__ import annotations

from rest_framework.exceptions import ParseError
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.backstage import station_trust
from shopman.backstage.api.permissions import HasBackstagePermission
from shopman.backstage.services import pos_offline_queue
from shopman.shop.api_parsers import NonFiniteNumber

NO_STATION = "Este dispositivo não está vinculado a um caixa: as vendas guardadas nele não entram no fechamento."
RECOVERY = "Vincule este dispositivo ao caixa e abra o PDV de novo."


class POSOfflineQueueView(APIView):
    """``POST``: a fila inteira deste dispositivo troca a que o posto guardava dele."""

    permission_classes = [HasBackstagePermission]
    required_permission = "cashman.operate_pos"

    def post(self, request):
        ref, device_id = station_trust.station_ref(request), station_trust.station_device_id(request)
        try:
            payload = request.data
        except NonFiniteNumber:
            raise
        except ParseError:
            payload = None  # texto que não é JSON: a mesma recusa do corpo que não é objeto
        try:
            result = pos_offline_queue.save(ref, device_id, payload) if ref and device_id else None
        except pos_offline_queue.OfflineQueueInvalid as exc:
            error = {"code": "offline_queue_invalid", "message": str(exc), "field": exc.field}
            body = {"detail": str(exc), "field": exc.field, "errors": {exc.field: [str(exc)]}, "error": error}
            return Response(body, status=400)
        if result is None:
            error = {"code": "station_required", "message": NO_STATION, "recovery": RECOVERY}
            return Response({"detail": NO_STATION, "field": "", "errors": {}, "error": error}, status=409)
        return Response({"ok": True, **result})
