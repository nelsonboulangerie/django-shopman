"""Dialeto canônico de erro HTTP das superfícies headless.

Toda resposta de erro JSON das APIs (storefront e backstage) fala o mesmo
dialeto, que os fronts leem via ``httpError.ts``:

    {
        "detail": "<mensagem humana principal>",          # SEMPRE presente
        "field": "<campo que causou o erro>",             # só em erro de campo
        "errors": {"<campo>": ["<mensagem>", ...], ...},  # mapa campo → mensagens
    }

- ``detail`` é o que as superfícies exibem (``errorDetail``/``httpErrorMessage``
  leem ``data.detail``); sem ele o cliente vê só o fallback genérico.
- ``field`` roteia o erro para o passo/campo certo (ex.: ``finalizar.vue``
  reabre o passo do checkout dono do campo). Campos aninhados usam caminho
  pontuado (``delivery_address_structured.cep``, ``items.0.sku``).
- ``errors`` preserva todas as mensagens por campo para render inline.

Erros de negócio construídos manualmente nas views já seguem esse shape.
O PDV fala um SUPERSET deliberado: ``{"detail": ..., "error": {code, message,
field, focus, recovery}}`` (ver ``shopman/shop/services/pos_intent.py``) —
``detail`` continua obrigatório lá também; este handler não o achata.

O storefront também tem um superset deliberado nas respostas de recuperação e
rate-limit (``error_code``/``title``/``actions``/``retry_after_seconds``,
consumidos pelo ``useCartState`` do app Nuxt). Respostas simples — em especial
todo 404 — falam só o canônico ``{detail, field, errors}``. Ver
``docs/reference/errors.md``.

Este handler existe porque o ``ValidationError`` de serializer DRF cru devolvia
``{"phone": ["Ensure this field..."]}`` sem ``detail`` — invisível para os
fronts. As mensagens dos validators chegam em pt-br via i18n do Django
(``LANGUAGE_CODE = "pt-br"`` + locale ``pt_BR`` do DRF).

Referência completa do dialeto: ``docs/reference/errors.md``.
"""

from __future__ import annotations

import logging
import math

from django.http import JsonResponse
from rest_framework import exceptions
from rest_framework.response import Response
from rest_framework.settings import api_settings
from rest_framework.views import exception_handler as drf_exception_handler

FALLBACK_DETAIL = "Não conseguimos processar os dados enviados. Confira e tente novamente."
UNAVAILABLE_DETAIL = "Não está disponível agora. Tente de novo em instantes."

logger = logging.getLogger(__name__)


def _public_error_types() -> tuple[type[BaseException], ...]:
    """Famílias de exceção que nascem com texto para a tela.

    ``OperatorRefusal`` é a recusa que a casa desenhou para a pessoa. ``OrderError``
    e ``CashError`` são as famílias do Core (``shopman.orderman.exceptions`` e
    ``shopman.cashman.exceptions``), com frase humana; o ``OrderError`` homônimo do
    backstage é outra classe e cai no fallback. O resto (``ValueError`` cru,
    ``BaseError`` dos cores, ``PaymentError``) também fica no fallback: o texto pode
    ser código, inglês ou detalhe de máquina.
    """
    from shopman.cashman.exceptions import CashError
    from shopman.orderman.exceptions import OrderError

    from shopman.shop.services.refusals import OperatorRefusal

    return (OperatorRefusal, OrderError, CashError)


def _public_message(exc: BaseException) -> str | None:
    """A frase humana da exceção pública, ou ``None`` se ela só carrega código."""
    if not isinstance(exc, _public_error_types()):
        return None
    message = str(getattr(exc, "message", "") or "")
    code = str(getattr(exc, "code", "") or "")
    return message if message and message != code else None


def is_public_error(exc: BaseException) -> bool:
    """A exceção fala a mesma língua pública de :func:`public_error_detail`?"""
    return _public_message(exc) is not None


def public_error_detail(exc: BaseException, fallback: str) -> str:
    """O ``detail`` que pode ir à tela para uma exceção pega por ``except Exception``.

    Só a família pública fala, e só quando ``message`` é uma frase humana diferente
    de ``code``: ``OrderError("no_handler")`` traz o código como mensagem padrão e
    não pode virar texto de tela. Qualquer outra exceção (banco, rede, bug) fala só
    o ``fallback`` fixo: o texto dela pode carregar SQL, caminho de arquivo ou dado
    de terceiro, e vai para o log com o traceback, nunca para o cliente.
    """
    if (message := _public_message(exc)) is not None:
        return message
    logger.warning("api_unexpected_error type=%s", type(exc).__name__, exc_info=exc)
    return fallback


def exception_handler(exc, context):
    """DRF ``EXCEPTION_HANDLER``: converte ValidationError para o dialeto da casa.

    ``Throttled`` ganha recuperação estruturada e uma mensagem humana neutra;
    ``NotFound`` e as demais exceções DRF já saem do handler default como
    ``{"detail": ...}``. ``PermissionDenied`` nomeado e ``NotAuthenticated``
    ganham o superset ``error.code`` (ver ``_attach_permission_code``). O status
    HTTP nunca muda aqui.
    """
    from shopman.shop.services.remote_mutations import RemoteMutationConflict
    if isinstance(exc, RemoteMutationConflict):
        return Response({"detail": str(exc), "error_code": "idempotency_conflict"}, status=409)
    response = drf_exception_handler(exc, context)
    if response is None:
        # Exceção fora do DRF segue para o handler500, que responde JSON em
        # /api/v1/ e deixa o alerta no got_request_exception.
        return None
    if isinstance(exc, exceptions.ValidationError):
        response.data = validation_error_payload(exc.detail)
    elif isinstance(exc, exceptions.Throttled):
        retry_after_seconds = max(1, math.ceil(float(exc.wait or 1)))
        response.data = {
            "detail": "Muitas tentativas em pouco tempo. Aguarde antes de tentar novamente.",
            "retry_after_seconds": retry_after_seconds,
        }
    elif isinstance(exc, (exceptions.PermissionDenied, exceptions.NotAuthenticated)):
        _attach_permission_code(response, exc)
    return response


def _attach_permission_code(response, exc) -> None:
    """Publica o código da recusa em ``error.code`` quando a recusa nomeia um.

    Um 403 sem código obriga a tela a adivinhar pela mensagem em português qual
    recusa aconteceu. A estação travada precisa ser distinguível de falta de
    permissão: a primeira se resolve com o PIN na hora, a segunda não. Só o
    superset ``error`` é adicionado — ``detail`` continua onde estava.

    ``NotAuthenticated`` entra aqui pelo mesmo motivo, e por um que é só dele:
    **o backstage nunca devolve 401.** ``DEFAULT_AUTHENTICATION_CLASSES`` tem uma
    classe só (``SessionAuthentication``), que não implementa
    ``authenticate_header()`` — e sem header de desafio o DRF rebaixa o 401 para
    403. Uma requisição anônima a ``/api/v1/backstage/hub/`` volta 403 com a
    mesma cara de uma recusa de permissão, e as sete superfícies não têm como
    separar "sua sessão caiu" (resolve com login) de "você não tem permissão"
    (login não resolve) sem casar a mensagem em português — que é exatamente o
    que este superset existe para evitar.

    ``PermissionDenied`` genérico continua saindo SEM ``error``: o guarda abaixo
    ignora ``code == "permission_denied"``, e é assim que o front distingue a
    recusa nomeada da recusa comum. Nada foi alargado.
    """
    code = getattr(getattr(exc, "detail", None), "code", "")
    if not code or code == "permission_denied":
        return
    if not isinstance(response.data, dict):
        return
    response.data = {
        **response.data,
        "error": {"code": code, "message": str(exc.detail)},
    }


def server_error(request, template_name: str = "500.html"):
    """O 500 fora de view DRF: ``/api/v1/`` fala JSON, o resto segue o Django."""
    if request.path.startswith("/api/v1/"):
        return JsonResponse({"detail": UNAVAILABLE_DETAIL}, status=500)
    from django.views.defaults import server_error as django_server_error

    return django_server_error(request, template_name=template_name)


def validation_error_payload(detail) -> dict:
    """Normaliza o ``detail`` de um ValidationError DRF para o dialeto canônico."""
    errors = _flatten_errors(detail)
    payload_detail = FALLBACK_DETAIL
    payload: dict = {"detail": payload_detail, "errors": errors}

    for field, messages in errors.items():
        if not messages:
            continue
        payload["detail"] = messages[0]
        if field != api_settings.NON_FIELD_ERRORS_KEY:
            payload["field"] = field
        break
    return payload


def _flatten_errors(detail, prefix: str = "") -> dict[str, list[str]]:
    """Achata o detail (dict/list/str aninhados) em ``{caminho: [mensagens]}``.

    Caminhos aninhados viram pontuados (``endereco.cep``, ``items.0.sku``) — o
    mesmo formato de ``field`` que o dialeto rico do PDV já usa. Mensagens
    soltas na raiz entram como ``non_field_errors``.
    """
    flat: dict[str, list[str]] = {}

    if isinstance(detail, dict):
        for key, value in detail.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            for inner_key, messages in _flatten_errors(value, path).items():
                flat.setdefault(inner_key, []).extend(messages)
        return flat

    if isinstance(detail, list):
        for index, item in enumerate(detail):
            if isinstance(item, (dict, list)):
                path = f"{prefix}.{index}" if prefix else str(index)
                for inner_key, messages in _flatten_errors(item, path).items():
                    flat.setdefault(inner_key, []).extend(messages)
            else:
                key = prefix or api_settings.NON_FIELD_ERRORS_KEY
                flat.setdefault(key, []).append(str(item))
        return flat

    key = prefix or api_settings.NON_FIELD_ERRORS_KEY
    flat.setdefault(key, []).append(str(detail))
    return flat
