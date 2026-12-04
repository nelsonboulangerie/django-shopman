"""Storefront intent types."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date as date_type

from shopman.shop.sentinels import UNSET, UnsetType


@dataclass
class SetQtyIntent:
    """Domain data for setting an absolute quantity for one SKU."""

    sku: str
    qty: int
    action: str          # "add" | "update" | "remove"
    line_id: str | None  # for "update" / "remove"
    unit_price_q: int    # for "add"
    product: object      # Product instance — carried for error-modal rendering


@dataclass
class CartIntentResult:
    """Result of a cart interpret function.

    On success: ``intent`` is set, ``error_type`` is None.
    On failure: ``intent`` is None, ``error_type`` names the failure,
    ``error_context`` carries context for the view to render the response.
    """

    intent: object | None
    error_type: str | None   # "not_found" | "not_sellable"
    error_context: dict


# ── Account intents ───────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ProfileUpdateIntent:
    """Edição de perfil com semântica de PATCH.

    ⚠️ `UNSET` não é enfeite: `PATCH /account/profile/` era um PUT disfarçado.
    O portão de boas-vindas (`entrar.vue`) manda SÓ `first_name`, e a view lia
    os quatro campos incondicionalmente — chave ausente virava `""`/`None`, e
    `""` no e-mail significa APAGAR o ContactPoint primário. Um cliente com
    e-mail e aniversário cadastrados que confirmasse o nome perdia os três, sem
    aviso. `UNSET` é "não veio no corpo"; `""` segue sendo "apague".
    """

    first_name: str
    last_name: str | UnsetType = UNSET
    email: str | UnsetType = UNSET
    birthday: date_type | None | UnsetType = UNSET


@dataclass(frozen=True)
class AddressIntent:
    label: str
    label_custom: str
    formatted_address: str
    route: str
    street_number: str
    neighborhood: str
    city: str
    state_code: str
    postal_code: str
    complement: str
    delivery_instructions: str
    place_id: str | None
    is_default: bool
    coordinates: tuple[float, float] | None
    is_verified: bool
