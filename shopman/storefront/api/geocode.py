"""Server-side geocoding endpoints.

Reverse geocoding is done here (not in the browser) so the Maps key is never
exposed to clients for that path. The client-side Places Autocomplete loader
keeps using the public key, which must be domain-restricted in Google Cloud.
A consulta de CEP também é daqui: a mesma que a Concierge usa.
"""

from __future__ import annotations

from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from drf_spectacular.utils import extend_schema, extend_schema_view
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from shopman.shop.services.cep_lookup import CepLookupUnavailable, CepNotFound, cep_digits, lookup_cep
from shopman.shop.services.geocoding import GeocodingDailyLimitReached, GeocodingError, reverse_geocode

from .serializers import (
    CepLookupRequestSerializer,
    CepLookupResponseSerializer,
    DetailSerializer,
    ReverseGeocodeRequestSerializer,
    ReverseGeocodeResponseSerializer,
)


@extend_schema_view(
    post=extend_schema(
        tags=["geocode"],
        summary="Reverse geocode (server-side)",
        request=ReverseGeocodeRequestSerializer,
        responses={
            200: ReverseGeocodeResponseSerializer,
            400: DetailSerializer,
            429: DetailSerializer,
            502: DetailSerializer,
        },
    ),
)
@method_decorator(
    ratelimit(key="user_or_ip", rate="30/m", method="POST", block=False),
    name="dispatch",
)
class ReverseGeocodeView(APIView):
    """
    POST /api/v1/geocode/reverse

    Body: {"lat": float, "lng": float}

    Returns canonical structured address (same shape the storefront stores
    in `delivery_address_structured`). Never exposes the Maps API key.
    """

    permission_classes = [AllowAny]
    authentication_classes = []  # public; rate-limited by IP/user.
    serializer_class = ReverseGeocodeRequestSerializer

    def post(self, request):
        if getattr(request, "limited", False):
            return Response(
                {"detail": "Muitas requisições. Aguarde um instante."},
                status=429,
            )

        data = request.data or {}
        try:
            lat = float(data.get("lat"))
            lng = float(data.get("lng"))
        except (TypeError, ValueError):
            return Response({"detail": "lat e lng numéricos são obrigatórios."}, status=400)

        if not (-90.0 <= lat <= 90.0 and -180.0 <= lng <= 180.0):
            return Response({"detail": "Coordenadas fora do intervalo."}, status=400)

        try:
            result = reverse_geocode(lat, lng)
        except GeocodingDailyLimitReached as exc:
            # Teto diário GLOBAL de custo (não é o limite por IP acima): falha
            # fechada, com a saída que o cliente tem, digitar o endereço.
            return Response(
                {"detail": str(exc), "error": {"code": "geocode_daily_limit_reached"}},
                status=429,
            )
        except GeocodingError as exc:
            return Response({"detail": str(exc)}, status=502)

        return Response(result.to_dict())


@extend_schema_view(
    post=extend_schema(
        tags=["geocode"],
        summary="Endereço de um CEP (server-side)",
        request=CepLookupRequestSerializer,
        responses={
            200: CepLookupResponseSerializer,
            400: DetailSerializer,
            404: DetailSerializer,
            429: DetailSerializer,
            502: DetailSerializer,
        },
    ),
)
@method_decorator(
    ratelimit(key="user_or_ip", rate="30/m", method="POST", block=False),
    name="dispatch",
)
class CepLookupView(APIView):
    """POST /api/v1/geocode/cep/ com {"cep": "86010-000"} (no corpo: a URL vai para o log).

    404 com ``error.code = "cep_not_found"``: não existe. 502: a consulta não respondeu.
    """

    permission_classes = [AllowAny]
    authentication_classes = []  # public; rate-limited by IP/user.
    serializer_class = CepLookupRequestSerializer

    def post(self, request):
        if getattr(request, "limited", False):
            return Response({"detail": "Muitas requisições. Aguarde um instante."}, status=429)

        data = request.data if isinstance(request.data, dict) else {}
        cep = cep_digits(data.get("cep"))
        if not cep:
            return Response({"detail": "Informe um CEP com 8 dígitos.", "field": "cep"}, status=400)

        try:
            result = lookup_cep(cep)
        except CepNotFound:
            return Response(
                {"detail": "Não achamos esse CEP. Confira os números.", "error": {"code": "cep_not_found"}},
                status=404,
            )
        except CepLookupUnavailable:
            return Response({"detail": "Não conseguimos consultar o CEP agora. Escreva o endereço."}, status=502)
        return Response(result.to_dict())
