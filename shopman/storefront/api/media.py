"""A foto pública que a equipe enviou, servida do armazenamento por um endereço que não muda.

Sem DRF: não há sessão nem limite por IP, porque quem chega aqui é o servidor da loja, por todos os visitantes.
"""

from __future__ import annotations

import logging
from pathlib import PurePosixPath

from django.core.files.storage import default_storage
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt

from shopman.shop.media_uploads import is_public

logger = logging.getLogger(__name__)

#: O nome do arquivo é único e nunca é regravado: trocar a foto é outro endereço.
FOREVER = "public, max-age=31536000, immutable"
#: Os formatos que as três portas aceitam. Lista nossa: a do sistema não conhece WebP na imagem do servidor.
CONTENT_TYPES = {
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".svg": "image/svg+xml",
}


def _refusal(detail: str, status: int) -> JsonResponse:
    return JsonResponse({"detail": detail}, status=status, headers={"Cache-Control": "no-store"})


@csrf_exempt  # só lê; a recusa do método errado sai no formato da API, e não na página de CSRF do Django
def public_media_view(request, name: str):
    if request.method not in ("GET", "HEAD"):
        return _refusal("Este endereço só abre a imagem. Para trocar a foto, use o Catálogo do Gestor.", 405)
    content_type = CONTENT_TYPES.get(PurePosixPath(name).suffix.lower())
    if not is_public(name) or content_type is None:
        return _refusal("Imagem não encontrada.", 404)
    try:
        with default_storage.open(name, "rb") as source:
            content = source.read()
    except FileNotFoundError:
        return _refusal("Imagem não encontrada.", 404)
    except Exception:
        logger.exception("public_media: o armazenamento não respondeu (%s)", name)
        return _refusal("A imagem não está disponível agora. Tente de novo em instantes.", 503)
    return HttpResponse(content, content_type=content_type, headers={"Cache-Control": FOREVER})
