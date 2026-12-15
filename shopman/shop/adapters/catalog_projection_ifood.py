"""
iFood Catalog Projection adapter — catalog v2.0 (verified live 2026-06-30).

Implements ``CatalogProjectionBackend`` (Offerman) by pushing the internal
catalog (``ProjectedItem`` snapshots) to the iFood Merchant Catalog API.

Live contract (test store ``f36a17d0-…``)
----------------------------------------

Structure: **Merchant → Catálogos → Categorias → Itens**.

- **Upsert an item** — ``PUT /catalog/v2.0/merchants/{mid}/items`` → ``200``.
  Body is a *FullItemDto*::

        {
          "item":     {"id", "productId", "status", "price", "categoryId",
                       "externalCode", "index", "shifts"},
          "products": [{"id", "name", "description", "externalCode"}]
        }

  ``item.id``, ``item.productId`` and ``products[0].id`` **must be UUIDs**, and
  ``item.productId`` must equal ``products[0].id``. Um vínculo confirmado fornece
  os IDs remotos; sem vínculo, ambos são derivados deterministicamente de
  ``(merchant_id, sku)`` (uuid5), preservando a idempotência do upsert.

- **Toggle availability / retract** — ``PATCH /catalog/v2.0/merchants/{mid}/items/status``
  → ``200``. Body is a single object ``{"itemId": <item uuid>, "status":
  "AVAILABLE"|"UNAVAILABLE"}``.

- **Change price** — ``PATCH /catalog/v2.0/merchants/{mid}/items/price`` with
  only ``itemId`` and ``price``. ``price`` carries ``value`` and ``originalValue``
  with the same number, as the upsert does: sending only ``value`` makes iFood
  drop ``originalValue`` from the item. Both PATCH paths are confirmed by reading
  ``GET /items/{itemId}/flat`` before the projection is reported as synced.

- **Complementos** (``shop.ChannelAddonGroup``/``ChannelAddon``) viajam no mesmo
  ``PUT /items``: ``optionGroups`` e ``options`` no topo, um ``products`` por opção
  (nome e foto) e ``products[0].optionGroups`` com ``min``/``max`` do grupo. Forma
  lida de volta na loja de teste em 17/11/2026 (``GET /items/{id}/flat``). Preço e
  pausa de uma opção vão por ``PATCH /options/price`` e ``PATCH /options/status``
  (``optionId``), confirmados pela mesma leitura.

Authentication is OAuth 2.0 ``client_credentials`` via
:mod:`shopman.shop.services.ifood_auth` (Bearer + the mandatory own User-Agent —
iFood's WAF answers ``403`` to a generic UA). Config lives in the
``SHOPMAN_IFOOD`` Django setting:

    merchant_id:         iFood merchant UUID.
    api_base:            Base URL (default ``https://merchant-api.ifood.com.br``).
    catalog_category_map: ``{internal_collection_ref: ifood_category_uuid}``.
    catalog_default_category: iFood category UUID for items with no mapped
                         collection (optional). Items with neither a mapped
                         collection nor a default are reported as errors — an
                         item cannot be pushed without a target category.
"""

from __future__ import annotations

import base64
import hashlib
import logging
import uuid
from io import BytesIO
from urllib.parse import unquote, urlparse

import requests
from shopman.offerman.protocols.projection import ProjectedItem, ProjectionResult

from shopman.shop.services import ifood_auth

logger = logging.getLogger(__name__)

_MAX_IMAGE_BYTES = 5 * 1024 * 1024
_IMAGE_PATHS: dict[tuple[str, str], str] = {}


class IFoodRateLimitError(Exception):
    """Raised when the iFood API responds with 429 Too Many Requests."""

    def __init__(self, retry_after: int, intention: dict | None = None) -> None:
        self.retry_after = retry_after
        self.intention = intention
        super().__init__(f"iFood rate limit hit; retry after {retry_after}s")


class IFoodCategoryError(Exception):
    """Raised when an item has no resolvable iFood category."""


class IFoodImageError(Exception):
    """A foto não pôde ser lida, validada ou enviada ao iFood."""


class IFoodConfirmationError(Exception):
    """O PATCH não pôde ser confirmado por uma leitura remota equivalente."""


class IFoodRejected(Exception):
    """O iFood recusou a escrita; a mensagem é a que ele mesmo devolveu."""


_REJECTION_REASONS = (
    # (pedaço do campo ou do código, frase para o operador)
    ("imagepath", "A foto não foi aceita pelo iFood: formato, tamanho ou endereço inválido."),
    ("image", "A foto não foi aceita pelo iFood: formato, tamanho ou endereço inválido."),
    ("price", "O preço não foi aceito pelo iFood."),
    ("categoryid", "A categoria não foi aceita pelo iFood. Confira a categoria da coleção."),
    ("template", "A categoria não aceita este tipo de item."),
    ("name", "O nome não foi aceito pelo iFood."),
    ("optiongroup", "O grupo de complementos não foi aceito pelo iFood."),
    ("option", "Um complemento não foi aceito pelo iFood."),
    ("notanuuid", "O iFood recusou a identificação do item."),
)
#: Separa a frase do operador do texto original do iFood; a tela mostra o original em letra pequena.
IFOOD_ORIGINAL_MARK = " | iFood: "


def ifood_rejection_text(details: list[dict], message: str) -> str:
    """Frase do operador + o texto original do iFood depois de ``IFOOD_ORIGINAL_MARK``."""
    original = "; ".join(
        f"{d.get('message')} ({d.get('field')})" if d.get("field") else str(d.get("message"))
        for d in details
        if d.get("message")
    ) or message
    keys = " ".join(f"{d.get('field', '')} {d.get('code', '')}" for d in details).lower()
    friendly = next((text for key, text in _REJECTION_REASONS if key in keys), "O iFood recusou o envio.")
    return f"{friendly}{IFOOD_ORIGINAL_MARK}{original}" if original else friendly


def _raise_for_ifood(resp) -> None:
    """Como ``raise_for_status``, mas com o motivo que o iFood escreveu.

    O iFood responde ``{"error": {"message", "details": [{"field", "code", "message"}]}}``.
    A tela mostra a frase traduzida ("A foto não foi aceita pelo iFood…") e, em letra
    pequena, o texto original dele; nunca "400 Client Error ... for url".
    """
    status = getattr(resp, "status_code", None)
    if not isinstance(status, int):
        resp.raise_for_status()
        return
    if status < 400:
        return
    try:
        error = (resp.json() or {}).get("error") or {}
    except Exception:  # silêncio-deliberado: corpo não-JSON cai na mensagem genérica.
        error = {}
    details = [d for d in (error.get("details") or []) if isinstance(d, dict)]
    raise IFoodRejected(ifood_rejection_text(details, str(error.get("message") or "")))


def _get_config(channel: str = "ifood") -> dict:
    from django.conf import settings
    from django.core.exceptions import AppRegistryNotReady
    from django.db import DatabaseError

    cfg = dict(getattr(settings, "SHOPMAN_IFOOD", {}) or {})
    from shopman.shop.services.ifood_catalog_categories import category_mapping

    try:
        mapping, default = category_mapping(channel, cfg)
    except (AppRegistryNotReady, DatabaseError, RuntimeError):
        # silêncio-deliberado: comandos de bootstrap e checks podem rodar antes das
        # tabelas existirem. Nessa fase, a configuração legada continua sendo a
        # única fonte segura.
        logger.debug("ifood category config unavailable; using settings", exc_info=True)
        return cfg
    cfg["catalog_category_map"] = mapping
    cfg["catalog_default_category"] = default
    return cfg


class IFoodCatalogWriteBlocked(Exception):
    """Escrita não autorizada para um merchant explicitamente de teste."""


def ensure_catalog_write_allowed(cfg: dict | None = None) -> None:
    """Nega por padrão, sem OAuth/HTTP ou inferência do tipo de loja."""
    from django.conf import settings

    policy = getattr(settings, "SHOPMAN_IFOOD_CATALOG_WRITE_POLICY", None)
    cfg = _get_config() if cfg is None else cfg
    message = ("Escrita de catálogo iFood bloqueada. Requer política explícita de teste "
               "SHOPMAN_IFOOD_CATALOG_WRITE_POLICY e merchant autorizado na allowlist.")
    if not isinstance(policy, dict) or policy.get("environment") != "test" or not isinstance(cfg, dict):
        raise IFoodCatalogWriteBlocked(message)
    merchants = policy.get("merchant_allowlist")
    if not isinstance(merchants, list) or not merchants:
        raise IFoodCatalogWriteBlocked(message)
    for merchant in merchants:
        if not isinstance(merchant, str):
            raise IFoodCatalogWriteBlocked(message)
        try:
            canonical = str(uuid.UUID(merchant))
        except (ValueError, AttributeError) as exc:
            raise IFoodCatalogWriteBlocked(message) from exc
        if canonical != merchant:
            raise IFoodCatalogWriteBlocked(message)
    if cfg.get("merchant_id") not in merchants:
        raise IFoodCatalogWriteBlocked(message)


def _base_url(cfg: dict) -> str:
    return str(cfg.get("api_base") or "https://merchant-api.ifood.com.br").rstrip("/")


def _resolve_category_id(item: ProjectedItem, cfg: dict, *, binding_category: str = "") -> str:
    """Map the item's internal collection to an iFood category UUID.

    Raises :class:`IFoodCategoryError` when neither a mapped collection nor a
    configured default is available — pushing to the wrong category silently
    would be worse than failing loudly.
    """
    category_map = cfg.get("catalog_category_map") or {}
    if item.category and item.category in category_map:
        return str(category_map[item.category])
    if binding_category:
        return binding_category
    default = cfg.get("catalog_default_category")
    if default:
        return str(default)
    raise IFoodCategoryError(
        f"no iFood category for collection={item.category!r} "
        "(configure the channel category map or the legacy SHOPMAN_IFOOD map)"
    )


_ADDON_NS = uuid.UUID("5b0b7c0e-7d6f-5a51-9a3e-2f1d8c4b6a70")


def _uuid4_shaped(name: str) -> str:
    # O iFood valida ``optionIds`` como UUID versão 4 e recusa o uuid5 com
    # ``NotAnUUID`` (loja de teste, 17/11/2026). O valor continua derivado e
    # estável; só os bits de versão e variante dizem 4.
    return str(uuid.UUID(bytes=uuid.uuid5(_ADDON_NS, name).bytes, version=4))


def addon_identity(merchant_id: str, sku: str, group_ref: str, addon_ref: str = "") -> dict[str, str]:
    """UUIDs remotos de um grupo ou de uma opção, derivados como os do item.

    Mesmo ``(merchant, sku, ref)`` → mesmo UUID: reenviar o item atualiza o
    complemento que já está lá em vez de criar outro.
    """
    if not addon_ref:
        return {"group_id": _uuid4_shaped(f"{merchant_id}:group:{sku}:{group_ref}")}
    key = f"{merchant_id}:{sku}:{group_ref}:{addon_ref}"
    return {
        "option_id": _uuid4_shaped(f"option:{key}"),
        "product_id": _uuid4_shaped(f"product:{key}"),
    }


def addon_external_code(sku: str, group_ref: str, addon_ref: str = "") -> str:
    return f"{sku}-{group_ref}-{addon_ref}" if addon_ref else f"{sku}-{group_ref}"


def _addon_groups(sku: str, channel: str):
    if not channel:
        return []
    from shopman.shop.models import ChannelAddonGroup

    # Todos os grupos, inclusive desligados: se o SKU tem complemento cadastrado,
    # o PUT manda a lista inteira (só os ativos), e desligar o último grupo o tira
    # do iFood. SKU sem nenhum grupo não manda as chaves, e o que a loja tiver
    # criado no Portal para ele continua lá.
    return list(
        ChannelAddonGroup.objects.filter(channel__ref=channel, sku=sku)
        .prefetch_related("addons")
        .order_by("index", "pk")
    )


def _addon_payload(
    sku: str,
    groups,
    *,
    merchant_id: str,
    image_paths: dict[int, str] | None = None,
) -> dict:
    """``optionGroups``, ``options``, os ``products`` das opções e o elo no produto."""
    image_paths = image_paths or {}
    option_groups: list[dict] = []
    options: list[dict] = []
    products: list[dict] = []
    links: list[dict] = []
    for group in groups:
        if not group.is_active:
            continue
        group_id = addon_identity(merchant_id, sku, group.ref)["group_id"]
        addons = sorted(group.addons.all(), key=lambda addon: (addon.index, addon.pk))
        if not addons:
            # O iFood não aceita grupo sem ``optionIds``; o grupo sobe com a 1ª opção.
            continue
        option_ids: list[str] = []
        for addon in addons:
            ids = addon_identity(merchant_id, sku, group.ref, addon.ref)
            value = round(addon.price_q / 100, 2)
            option_ids.append(ids["option_id"])
            options.append({
                "id": ids["option_id"],
                "status": "AVAILABLE" if addon.is_active else "UNAVAILABLE",
                "index": addon.index,
                "productId": ids["product_id"],
                "price": {"value": value, "originalValue": value},
                "externalCode": addon_external_code(sku, group.ref, addon.ref),
            })
            product = {
                "id": ids["product_id"],
                "name": addon.name,
                "externalCode": addon_external_code(sku, group.ref, addon.ref),
            }
            if image_paths.get(addon.pk):
                product["imagePath"] = image_paths[addon.pk]
            products.append(product)
        option_groups.append({
            "id": group_id,
            "name": group.name,
            "externalCode": addon_external_code(sku, group.ref),
            "status": "AVAILABLE",
            "index": group.index,
            "optionGroupType": "DEFAULT",
            "optionIds": option_ids,
        })
        links.append({
            "id": group_id,
            "min": group.min_choices,
            "max": group.max_choices,
            "index": group.index,
        })
    return {"optionGroups": option_groups, "options": options, "products": products, "links": links}


def _item_payload(
    item: ProjectedItem,
    *,
    merchant_id: str,
    category_id: str,
    in_stock: bool = True,
    image_path: str = "",
    channel: str = "",
    config: dict | None = None,
    identity=None,
    addons: dict | None = None,
) -> dict:
    """Build the FullItemDto body for ``PUT /items`` from a ProjectedItem.

    ``in_stock`` é a resposta de :mod:`shopman.shop.services.external_availability`:
    vendável zerado sai ``UNAVAILABLE``, e a pausa (``is_sellable``) continua vencendo.
    """
    price = round(item.price_q / 100, 2)
    from shopman.shop.policies.catalog_identity import resolve_catalog_identity

    if identity is None:
        identity = resolve_catalog_identity(
            item.sku,
            channel,
            config=config or {"merchant_id": merchant_id},
        )
    available = item.is_published and item.is_sellable and in_stock
    product = {
        "id": identity.product_id,
        "name": item.name,
        "description": item.description,
        "externalCode": item.sku,
    }
    if image_path:
        product["imagePath"] = image_path
    payload_addons = addons or {}
    if addons is not None:
        product["optionGroups"] = payload_addons.get("links", [])
    body = {
        "item": {
            "id": identity.item_id,
            "productId": identity.product_id,
            "status": "AVAILABLE" if available else "UNAVAILABLE",
            "price": {"value": price, "originalValue": price},
            "categoryId": category_id,
            "externalCode": item.sku,
            "index": 0,
            "shifts": [],
        },
        "products": [product, *payload_addons.get("products", [])],
    }
    if addons is not None:
        body["optionGroups"] = payload_addons.get("optionGroups", [])
        body["options"] = payload_addons.get("options", [])
    return body


def _storage_image(image_url: str) -> bytes | None:
    """Lê uma foto nossa direto do storage, sem dar uma volta por HTTP."""
    from django.core.files.storage import default_storage

    parsed = urlparse(image_url)
    path = unquote(parsed.path).lstrip("/")
    base_path = urlparse(str(getattr(default_storage, "base_url", "") or "")).path.strip("/")
    candidates = [path]
    if base_path and path.startswith(f"{base_path}/"):
        candidates.insert(0, path[len(base_path) + 1 :])
    if "/products/" in f"/{path}":
        candidates.append(f"products/{path.split('/products/', 1)[1]}")

    for name in dict.fromkeys(candidate for candidate in candidates if candidate):
        try:
            if not default_storage.exists(name):
                continue
            with default_storage.open(name, "rb") as source:
                return source.read(_MAX_IMAGE_BYTES + 1)
        except Exception:  # silêncio-deliberado: probe local falhou; o download HTTP é a segunda fonte.
            logger.debug("catalog_projection_ifood.storage_image degraded", exc_info=True)
    return None


def _download_image(image_url: str, cfg: dict) -> bytes:
    stored = _storage_image(image_url)
    if stored is not None:
        return stored
    try:
        response = requests.get(
            image_url,
            stream=True,
            timeout=int(cfg.get("image_timeout") or cfg.get("timeout") or 30),
        )
        response.raise_for_status()
    except requests.RequestException as exc:
        raise IFoodImageError("Não foi possível baixar a foto do produto.") from exc
    try:
        declared_size = int(response.headers.get("Content-Length") or 0)
    except (TypeError, ValueError):
        declared_size = 0
    if declared_size > _MAX_IMAGE_BYTES:
        response.close()
        raise IFoodImageError("A foto excede o limite de 5 MB do iFood.")
    chunks: list[bytes] = []
    size = 0
    try:
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            size += len(chunk)
            if size > _MAX_IMAGE_BYTES:
                raise IFoodImageError("A foto excede o limite de 5 MB do iFood.")
            chunks.append(chunk)
    finally:
        response.close()
    return b"".join(chunks)


def _validated_image(image_url: str, cfg: dict) -> tuple[bytes, str, str]:
    from PIL import Image, UnidentifiedImageError

    payload = _download_image(image_url, cfg)
    if len(payload) > _MAX_IMAGE_BYTES:
        raise IFoodImageError("A foto excede o limite de 5 MB do iFood.")
    try:
        with Image.open(BytesIO(payload)) as image:
            image_format = str(image.format or "").upper()
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise IFoodImageError("A foto não é um arquivo JPG, JPEG ou PNG válido.") from exc
    content_types = {"JPEG": "image/jpeg", "PNG": "image/png"}
    content_type = content_types.get(image_format)
    if not content_type:
        raise IFoodImageError("O iFood aceita somente fotos JPG, JPEG ou PNG.")
    return payload, content_type, hashlib.sha256(payload).hexdigest()


def _upload_image(payload: bytes, content_type: str, cfg: dict, headers: dict) -> str:
    merchant_id = cfg["merchant_id"]
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/image/upload"
    encoded = base64.b64encode(payload).decode("ascii")
    try:
        response = requests.post(
            url,
            json={"image": f"data:{content_type};base64,{encoded}"},
            headers=headers,
            timeout=int(cfg.get("timeout") or 30),
        )
        _check_rate_limit(response)
        response.raise_for_status()
    except IFoodRateLimitError:
        raise
    except requests.RequestException as exc:
        raise IFoodImageError("Não foi possível enviar a foto ao iFood.") from exc
    try:
        image_path = str(response.json()["imagePath"]).strip()
    except (KeyError, TypeError, ValueError) as exc:
        raise IFoodImageError("O iFood recebeu a foto, mas não devolveu o caminho da imagem.") from exc
    if not image_path:
        raise IFoodImageError("O iFood recebeu a foto, mas devolveu um caminho vazio.")
    return image_path


def _image_path(image_url: str, cfg: dict, headers: dict, *, channel: str) -> str:
    """Resolve ``sha256(bytes) → imagePath`` em memória e no banco."""
    from django.db import transaction

    from shopman.shop.models import CatalogImageUpload

    payload, content_type, digest = _validated_image(image_url, cfg)
    merchant_id = str(cfg["merchant_id"])
    memory_key = (merchant_id, digest)
    if cached := _IMAGE_PATHS.get(memory_key):
        return cached

    record, _ = CatalogImageUpload.objects.get_or_create(
        channel_ref=channel,
        merchant_id=merchant_id,
        sha256=digest,
    )
    with transaction.atomic():
        record = CatalogImageUpload.objects.select_for_update().get(pk=record.pk)
        if not record.image_path:
            record.image_path = _upload_image(payload, content_type, cfg, headers)
            record.content_type = content_type
            record.size = len(payload)
            record.save(update_fields=["image_path", "content_type", "size", "updated_at"])
    _IMAGE_PATHS[memory_key] = record.image_path
    return record.image_path


def _check_rate_limit(resp: requests.Response) -> None:
    if resp.status_code == 429:
        retry_after = int(resp.headers.get("Retry-After", 60))
        raise IFoodRateLimitError(retry_after=retry_after)


def _headers(cfg: dict) -> tuple[dict | None, str]:
    """``(headers, "")`` or ``(None, reason)`` — the reason names the real cause.

    "No token" is not the same as "no credentials": the iFood edge also refuses
    the token call. Reporting the wrong cause sends whoever debugs to an
    environment variable that is already correct.
    """
    ensure_catalog_write_allowed(cfg)
    return ifood_auth.headers_with_reason({"Content-Type": "application/json"})


def _upsert_item(
    item: ProjectedItem,
    cfg: dict,
    headers: dict,
    *,
    in_stock: bool = True,
    image_path: str = "",
    channel: str = "",
    image_errors: list[str] | None = None,
) -> None:
    ensure_catalog_write_allowed(cfg)
    merchant_id = cfg["merchant_id"]
    from shopman.shop.policies.catalog_identity import resolve_catalog_identity

    identity = resolve_catalog_identity(item.sku, channel, config=cfg)
    groups = _addon_groups(item.sku, channel)
    addons = None
    if groups:
        image_paths: dict[int, str] = {}
        for group in groups:
            if not group.is_active:
                continue
            for addon in group.addons.all():
                if not addon.image_url:
                    continue
                try:
                    image_paths[addon.pk] = _image_path(addon.image_url, cfg, headers, channel=channel)
                except IFoodRateLimitError:
                    raise
                except Exception as exc:
                    # Como na foto do item: sem imagePath o iFood preserva a foto atual.
                    logger.warning("catalog_projection_ifood.addon image pending", exc_info=True)
                    if image_errors is not None:
                        image_errors.append(f"{item.sku}: foto do complemento {addon.name!r} pendente: {exc}")
        addons = _addon_payload(item.sku, groups, merchant_id=merchant_id, image_paths=image_paths)
    category_id = _resolve_category_id(item, cfg, binding_category=identity.category_ref)
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/items"
    payload = _item_payload(
        item,
        merchant_id=merchant_id,
        category_id=category_id,
        in_stock=in_stock,
        image_path=image_path,
        channel=channel,
        config=cfg,
        identity=identity,
        addons=addons,
    )
    resp = requests.put(
        url,
        json=payload,
        headers=headers,
        timeout=int(cfg.get("timeout") or 30),
    )
    _check_rate_limit(resp)
    _raise_for_ifood(resp)
    # O PUT grava o status na raiz, mas deixa o contexto DEFAULT AVAILABLE
    # (loja de teste, 17/11/2026: raiz UNAVAILABLE, contexto AVAILABLE logo
    # depois do PUT). O PATCH de status acerta os dois; sem ele, um item ou
    # complemento pausado voltaria a aparecer à venda a cada reenvio.
    if payload["item"]["status"] == "UNAVAILABLE":
        _patch_status("items", {"itemId": identity.item_id, "status": "UNAVAILABLE"}, cfg, headers)
    for option in payload.get("options", []):
        if option["status"] == "UNAVAILABLE":
            _patch_status("options", {"optionId": option["id"], "status": "UNAVAILABLE"}, cfg, headers)


def _patch_status(kind: str, body: dict, cfg: dict, headers: dict) -> None:
    ensure_catalog_write_allowed(cfg)
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{cfg['merchant_id']}/{kind}/status"
    resp = requests.patch(url, json=body, headers=headers, timeout=int(cfg.get("timeout") or 30))
    _check_rate_limit(resp)
    resp.raise_for_status()


def _patch_item_price(
    sku: str,
    price_q: int,
    cfg: dict,
    headers: dict,
    *,
    channel: str = "",
) -> tuple[str, float]:
    ensure_catalog_write_allowed(cfg)
    from shopman.shop.policies.catalog_identity import resolve_catalog_identity

    merchant_id = cfg["merchant_id"]
    item_id = resolve_catalog_identity(sku, channel, config=cfg).item_id
    value = round(price_q / 100, 2)
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/items/price"
    resp = requests.patch(
        url,
        json={"itemId": item_id, "price": {"value": value, "originalValue": value}},
        headers=headers,
        timeout=int(cfg.get("timeout") or 30),
    )
    _check_rate_limit(resp)
    resp.raise_for_status()
    return item_id, value


def _set_item_status(
    sku: str,
    status: str,
    cfg: dict,
    headers: dict,
    *,
    channel: str = "",
) -> str:
    ensure_catalog_write_allowed(cfg)
    from shopman.shop.policies.catalog_identity import resolve_catalog_identity

    merchant_id = cfg["merchant_id"]
    item_id = resolve_catalog_identity(sku, channel, config=cfg).item_id
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/items/status"
    resp = requests.patch(
        url,
        json={"itemId": item_id, "status": status},
        headers=headers,
        timeout=int(cfg.get("timeout") or 30),
    )
    _check_rate_limit(resp)
    resp.raise_for_status()
    return item_id


def _read_item(item_id: str, cfg: dict, headers: dict) -> dict:
    ensure_catalog_write_allowed(cfg)
    merchant_id = cfg["merchant_id"]
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/items/{item_id}/flat"
    resp = requests.get(
        url,
        headers=headers,
        timeout=int(cfg.get("timeout") or 30),
    )
    _check_rate_limit(resp)
    resp.raise_for_status()
    body = resp.json()
    if not isinstance(body, dict):
        raise IFoodConfirmationError("iFood returned an invalid item confirmation")
    item = body.get("item", body)
    if not isinstance(item, dict):
        raise IFoodConfirmationError("iFood returned an invalid item confirmation")
    return item


def _confirm_item_price(item_id: str, value: float, cfg: dict, headers: dict) -> None:
    remote = _read_item(item_id, cfg, headers)
    price = remote.get("price")
    remote_value = price.get("value") if isinstance(price, dict) else None
    if remote_value != value:
        raise IFoodConfirmationError("iFood did not confirm the requested item price")


def _confirm_item_status(item_id: str, status: str, cfg: dict, headers: dict) -> None:
    remote = _read_item(item_id, cfg, headers)
    if remote.get("status") != status:
        raise IFoodConfirmationError("iFood did not confirm the requested item status")


def _read_flat(item_id: str, cfg: dict, headers: dict) -> dict:
    ensure_catalog_write_allowed(cfg)
    merchant_id = cfg["merchant_id"]
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/items/{item_id}/flat"
    resp = requests.get(url, headers=headers, timeout=int(cfg.get("timeout") or 30))
    _check_rate_limit(resp)
    resp.raise_for_status()
    body = resp.json()
    if not isinstance(body, dict):
        raise IFoodConfirmationError("iFood returned an invalid item confirmation")
    return body


_CONFIRM_WAITS = (0.0, 1.0, 2.0, 3.0, 4.0)


def _confirm_option(item_id: str, option_id: str, cfg: dict, headers: dict, accept, message: str) -> dict:
    """Relê o item até a opção mostrar o estado pedido.

    O ``PATCH /options/status`` é eventualmente consistente: na loja de teste, a
    leitura logo depois ainda mostrou AVAILABLE e a de ~4 s depois mostrou
    UNAVAILABLE (17/11/2026). Uma leitura só daria falso negativo.
    """
    import time

    remote: dict = {}
    for wait in _CONFIRM_WAITS:
        if wait:
            time.sleep(wait)
        remote = _remote_option(_read_flat(item_id, cfg, headers), option_id)
        if accept(remote):
            return remote
    raise IFoodConfirmationError(message)


def _remote_option(body: dict, option_id: str) -> dict:
    options = body.get("options")
    match = next(
        (row for row in options or [] if isinstance(row, dict) and row.get("id") == option_id),
        None,
    )
    if match is None:
        raise IFoodConfirmationError("O iFood não devolveu o complemento na leitura do item.")
    return match


def _patch_option(path: str, body: dict, cfg: dict, headers: dict) -> None:
    ensure_catalog_write_allowed(cfg)
    merchant_id = cfg["merchant_id"]
    url = f"{_base_url(cfg)}/catalog/v2.0/merchants/{merchant_id}/options/{path}"
    resp = requests.patch(url, json=body, headers=headers, timeout=int(cfg.get("timeout") or 30))
    _check_rate_limit(resp)
    _raise_for_ifood(resp)


def _addon_ids(addon, cfg: dict, channel: str) -> tuple[str, str]:
    from shopman.shop.policies.catalog_identity import resolve_catalog_identity

    group = addon.group
    item_id = resolve_catalog_identity(group.sku, channel, config=cfg).item_id
    option_id = addon_identity(cfg["merchant_id"], group.sku, group.ref, addon.ref)["option_id"]
    return item_id, option_id


class IFoodCatalogProjection:
    """Pushes catalog items to the iFood Merchant Catalog API (v2.0)."""

    def project(
        self,
        items: list[ProjectedItem],
        *,
        channel: str,
        full_sync: bool = False,
    ) -> ProjectionResult:
        cfg = _get_config(channel)
        try:
            ensure_catalog_write_allowed(cfg)
        except IFoodCatalogWriteBlocked as exc:
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        headers, reason = _headers(cfg)
        if not headers:
            return ProjectionResult(
                success=False,
                errors=[ifood_auth.failure_message(reason)],
                channel=channel,
            )

        from shopman.shop.services import external_availability

        errors: list[str] = []
        projected = 0
        for item in items:
            try:
                # Estoque só se consulta para o que as flags já deixariam vender.
                in_stock = (
                    external_availability.in_stock(item.sku, channel_ref=channel)
                    if item.is_published and item.is_sellable
                    else True
                )
                image_path = ""
                if item.image_url:
                    try:
                        image_path = _image_path(
                            item.image_url,
                            cfg,
                            headers,
                            channel=channel,
                        )
                    except Exception as exc:
                        # O PUT sem imagePath preserva a foto que já está no iFood.
                        # A pendência continua visível e pode ser tentada novamente
                        # sem impedir preço, disponibilidade ou texto de avançarem.
                        logger.warning(
                            "catalog_projection_ifood.image pending for %s",
                            item.sku,
                            exc_info=True,
                        )
                        errors.append(f"{item.sku}: foto pendente: {exc}")
                _upsert_item(
                    item,
                    cfg,
                    headers,
                    in_stock=in_stock,
                    image_path=image_path,
                    channel=channel,
                    image_errors=errors,
                )
                projected += 1
            except IFoodRateLimitError:
                raise
            except Exception as exc:
                logger.debug("catalog_projection_ifood.project degraded", exc_info=True)
                errors.append(f"{item.sku}: {exc}")

        return ProjectionResult(
            success=len(errors) == 0,
            projected=projected,
            errors=errors,
            channel=channel,
        )

    def update_price(self, item: ProjectedItem, *, channel: str) -> ProjectionResult:
        """Atualiza só preço e confirma o estado remoto pela leitura canônica."""
        cfg = _get_config(channel)
        try:
            ensure_catalog_write_allowed(cfg)
        except IFoodCatalogWriteBlocked as exc:
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        headers, reason = _headers(cfg)
        if not headers:
            return ProjectionResult(
                success=False, errors=[ifood_auth.failure_message(reason)], channel=channel,
            )
        try:
            item_id, value = _patch_item_price(
                item.sku,
                item.price_q,
                cfg,
                headers,
                channel=channel,
            )
            _confirm_item_price(item_id, value, cfg, headers)
        except IFoodRateLimitError:
            raise
        except Exception as exc:
            # O preço no iFood diverge do da casa até a próxima projeção.
            logger.warning("catalog_projection_ifood.update_price_failed sku=%s", item.sku, exc_info=True)
            return ProjectionResult(success=False, errors=[f"{item.sku}: {exc}"], channel=channel)
        return ProjectionResult(success=True, projected=1, channel=channel)

    def set_availability(self, item: ProjectedItem, *, channel: str) -> ProjectionResult:
        """Atualiza só status, considerando pausa e estoque, e confirma a leitura."""
        cfg = _get_config(channel)
        try:
            ensure_catalog_write_allowed(cfg)
        except IFoodCatalogWriteBlocked as exc:
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        headers, reason = _headers(cfg)
        if not headers:
            return ProjectionResult(
                success=False, errors=[ifood_auth.failure_message(reason)], channel=channel,
            )
        from shopman.shop.services import external_availability

        in_stock = (
            external_availability.in_stock(item.sku, channel_ref=channel)
            if item.is_published and item.is_sellable
            else True
        )
        status = (
            "AVAILABLE"
            if item.is_published and item.is_sellable and in_stock
            else "UNAVAILABLE"
        )
        try:
            item_id = _set_item_status(item.sku, status, cfg, headers, channel=channel)
            _confirm_item_status(item_id, status, cfg, headers)
        except IFoodRateLimitError:
            raise
        except Exception as exc:
            # O iFood segue vendendo (ou escondendo) o item fora do que a casa tem.
            logger.warning("catalog_projection_ifood.set_availability_failed sku=%s", item.sku, exc_info=True)
            return ProjectionResult(success=False, errors=[f"{item.sku}: {exc}"], channel=channel)
        return ProjectionResult(success=True, projected=1, channel=channel)

    def retract(self, skus: list[str], *, channel: str) -> ProjectionResult:
        cfg = _get_config(channel)
        try:
            ensure_catalog_write_allowed(cfg)
        except IFoodCatalogWriteBlocked as exc:
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        headers, reason = _headers(cfg)
        if not headers:
            return ProjectionResult(
                success=False,
                errors=[ifood_auth.failure_message(reason)],
                channel=channel,
            )

        errors: list[str] = []
        retracted = 0
        for sku in skus:
            try:
                item_id = _set_item_status(
                    sku,
                    "UNAVAILABLE",
                    cfg,
                    headers,
                    channel=channel,
                )
                _confirm_item_status(item_id, "UNAVAILABLE", cfg, headers)
                retracted += 1
            except IFoodRateLimitError:
                raise
            except Exception as exc:
                logger.debug("catalog_projection_ifood.retract degraded", exc_info=True)
                errors.append(f"{sku}: {exc}")

        return ProjectionResult(
            success=len(errors) == 0,
            projected=retracted,
            errors=errors,
            channel=channel,
        )


class IFoodAddonProjection(IFoodCatalogProjection):
    """Os gestos de complemento, que só o iFood tem.

    O ``IFoodCatalogProjection`` honra o contrato fechado do Offerman
    (``IncrementalCatalogProjectionBackend``), que não conhece complemento. Os
    verbos de opção do iFood moram aqui, e só o serviço de complementos do canal
    (``shop.services.channel_addons``) os usa.
    """

    def _addon_call(self, channel: str, call):
        cfg = _get_config(channel)
        try:
            ensure_catalog_write_allowed(cfg)
        except IFoodCatalogWriteBlocked as exc:
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        headers, reason = _headers(cfg)
        if not headers:
            return ProjectionResult(
                success=False, errors=[ifood_auth.failure_message(reason)], channel=channel,
            )
        try:
            call(cfg, headers)
        except IFoodRateLimitError:
            raise
        except Exception as exc:
            # O complemento no iFood diverge do da casa até a próxima projeção.
            logger.warning("catalog_projection_ifood.addon_failed", exc_info=True)
            return ProjectionResult(success=False, errors=[str(exc)], channel=channel)
        return ProjectionResult(success=True, projected=1, channel=channel)

    def update_addon_price(self, addon, *, channel: str) -> ProjectionResult:
        """``PATCH /options/price`` só com o preço, confirmado pela leitura do item."""

        def call(cfg, headers):
            item_id, option_id = _addon_ids(addon, cfg, channel)
            value = round(addon.price_q / 100, 2)
            _patch_option(
                "price",
                {"optionId": option_id, "price": {"value": value, "originalValue": value}},
                cfg,
                headers,
            )
            _confirm_option(
                item_id, option_id, cfg, headers,
                lambda remote: isinstance(remote.get("price"), dict) and remote["price"].get("value") == value,
                "O iFood não confirmou o novo preço do complemento.",
            )

        return self._addon_call(channel, call)

    def set_addon_status(self, addon, *, channel: str) -> ProjectionResult:
        """``PATCH /options/status`` (pausar ou retomar), confirmado pela leitura."""

        def call(cfg, headers):
            item_id, option_id = _addon_ids(addon, cfg, channel)
            status = "AVAILABLE" if addon.is_active else "UNAVAILABLE"
            _patch_option("status", {"optionId": option_id, "status": status}, cfg, headers)
            _confirm_option(
                item_id, option_id, cfg, headers,
                lambda remote: remote.get("status") == status,
                "O iFood não confirmou o estado do complemento.",
            )

        return self._addon_call(channel, call)

    def read_item(self, sku: str, *, channel: str) -> dict:
        """Leitura do item inteiro no iFood (item, grupos, opções e produtos)."""
        from shopman.shop.policies.catalog_identity import resolve_catalog_identity

        cfg = _get_config(channel)
        ensure_catalog_write_allowed(cfg)
        headers, reason = _headers(cfg)
        if not headers:
            raise IFoodConfirmationError(ifood_auth.failure_message(reason))
        item_id = resolve_catalog_identity(sku, channel, config=cfg).item_id
        return _read_flat(item_id, cfg, headers)
