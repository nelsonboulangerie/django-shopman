"""Durable Google Business Profile post lane: update, event and offer posts.

The request body comes from ``marketing_google_post.request_payload`` — the same
module that validates the preview and the approval — so a button only exists when
the operator chose it, and the post type is the sealed ``publication_format``.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time
from urllib.parse import quote, urlsplit

from django.conf import settings

from shopman.shop.adapters._external import inert
from shopman.shop.adapters.marketing_delivery_http import (
    HTTPFailure,
    TransportFailure,
    request_form_json,
    request_json,
)
from shopman.shop.services import marketing_google_post as google_post
from shopman.shop.services.marketing_contracts import (
    MarketingContractError,
    ProviderCallFailure,
    ProviderOutcome,
    ProviderOutcomeKind,
)

#: ``lookup`` devolve o ``LocalPostState`` (LIVE/REJECTED/PROCESSING), não só a
#: existência do post — a passada de confirmação usa isso depois do aceite.
CONFIRMS_PUBLICATION_STATE = True

_POST_ID = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")
_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_TOKEN_LOCK = threading.Lock()
_TOKEN_EXPIRY_MARGIN_SECONDS = 60


def is_available() -> bool:
    config = _config()
    return bool(
        not inert()
        and getattr(settings, "SHOPMAN_MARKETING_GOOGLE_PUBLICATION_ENABLED", False)
        and _has_credentials(config)
        and config["account_id"]
        and config["location_id"]
    )


def send(*, artifact, target_key: str, idempotency_token: str) -> ProviderOutcome:
    del target_key, idempotency_token
    if not is_available():
        _not_attempted("google_publication_disabled")
    fields = dict(artifact.provider_fields)
    if (
        artifact.platform != "google_business"
        or fields.get("publication_format") not in google_post.TOPIC_TYPES
    ):
        _not_attempted("google_publication_format_missing_or_invalid")

    if artifact.image_url and not _public_media_url(artifact.image_url):
        _not_attempted("google_media_url_not_public")
    needs_link = fields.get("publication_format") == "offer" or (
        google_post.call_to_action(fields) not in {google_post.NO_CALL_TO_ACTION, "call"}
    )
    if needs_link and not _public_media_url(artifact.link):
        _not_attempted("google_link_not_public")
    try:
        google_post.validate_artifact(
            provider_fields=fields,
            body=artifact.body,
            hashtags=artifact.hashtags,
            link=artifact.link,
            image_url=artifact.image_url,
        )
    except MarketingContractError:
        # Sealed content that the post rules refuse never becomes a network call,
        # and repeating it would refuse again.
        raise ProviderCallFailure(
            ProviderOutcomeKind.FAILED_FINAL,
            "google_post_contract_invalid",
        ) from None
    config = _config()
    access_token = _access_token(config)
    payload = google_post.request_payload(artifact)

    try:
        result = request_json(
            method="POST",
            url=_posts_url(config),
            access_token=access_token,
            timeout=config["timeout"],
            payload=payload,
        )
    except HTTPFailure as exc:
        if exc.status == 401 and _oauth_configured(config):
            _invalidate_cached_token(config, rejected_token=access_token)
            raise ProviderCallFailure(
                ProviderOutcomeKind.FAILED_RETRYABLE,
                "google_publish_oauth_token_rejected",
            ) from None
        raise _http_failure(exc, stage="publish") from None
    except TransportFailure:
        raise ProviderCallFailure(
            ProviderOutcomeKind.UNKNOWN,
            "google_publish_outcome_unknown",
        ) from None
    post_id = _post_id(result)
    if not post_id:
        raise ProviderCallFailure(
            ProviderOutcomeKind.UNKNOWN,
            "google_publish_response_invalid",
        )
    return ProviderOutcome(
        kind=ProviderOutcomeKind.ACCEPTED_UNCONFIRMED,
        code=f"google_{fields['publication_format']}_post_accepted",
        retryable=False,
        provider_receipt_ref=f"gbp:{post_id}",
    )


def lookup(
    *, target_key: str, idempotency_token: str, provider_receipt_ref: str
) -> ProviderOutcome:
    del target_key, idempotency_token
    post_id = _receipt_id(provider_receipt_ref)
    if not is_available() or not post_id:
        _not_attempted("google_lookup_unavailable")
    config = _config()
    access_token = _access_token(config)
    try:
        result = request_json(
            method="GET",
            url=f"{_posts_url(config)}/{quote(post_id, safe='')}",
            access_token=access_token,
            timeout=config["timeout"],
        )
    except HTTPFailure as exc:
        if exc.status == 401 and _oauth_configured(config):
            _invalidate_cached_token(config, rejected_token=access_token)
            raise ProviderCallFailure(
                ProviderOutcomeKind.FAILED_RETRYABLE,
                "google_lookup_oauth_token_rejected",
            ) from None
        raise _http_failure(exc, stage="lookup") from None
    except TransportFailure:
        raise ProviderCallFailure(
            ProviderOutcomeKind.FAILED_RETRYABLE,
            "google_lookup_transport_failure",
        ) from None
    if _post_id(result) != post_id:
        raise ProviderCallFailure(
            ProviderOutcomeKind.UNKNOWN,
            "google_lookup_response_invalid",
        )
    return _state_outcome(str(result.get("state") or ""), post_id=post_id)


def _state_outcome(state: str, *, post_id: str) -> ProviderOutcome:
    """O ``LocalPostState`` do Google vira o estado do ledger.

    ``PROCESSING`` não é falha: a foto aparece ~1–2 min depois do texto, e o post
    fica aceito até o Google decidir. ``REJECTED`` é a política de conteúdo.
    """

    receipt = f"gbp:{post_id}"
    if state in {"LIVE", "RECURRING", "SCHEDULED"}:
        return ProviderOutcome(
            kind=ProviderOutcomeKind.CONFIRMED,
            code=f"google_post_{state.lower()}",
            retryable=False,
            provider_receipt_ref=receipt,
        )
    if state == "REJECTED":
        return ProviderOutcome(
            kind=ProviderOutcomeKind.FAILED_FINAL,
            code="google_post_rejected",
            retryable=False,
            provider_receipt_ref=receipt,
        )
    return ProviderOutcome(
        kind=ProviderOutcomeKind.ACCEPTED_UNCONFIRMED,
        code="google_post_processing",
        retryable=False,
        provider_receipt_ref=receipt,
    )


def _public_media_url(value: str) -> bool:
    try:
        parsed = urlsplit(str(value or ""))
    except ValueError:  # silêncio-deliberado: URL ilegível não é pública (falha fechada)
        return False
    return parsed.scheme.lower() == "https" and bool(parsed.hostname)


def _config() -> dict:
    raw = getattr(settings, "SHOPMAN_MARKETING_GOOGLE", {}) or {}
    return {
        "api_base": str(raw.get("api_base") or "https://mybusiness.googleapis.com").rstrip("/"),
        "api_version": str(raw.get("api_version") or "v4").strip("/"),
        "access_token": str(raw.get("access_token") or "").strip(),
        "client_id": str(raw.get("client_id") or "").strip(),
        "client_secret": str(raw.get("client_secret") or "").strip(),
        "refresh_token": str(raw.get("refresh_token") or "").strip(),
        "token_url": str(
            raw.get("token_url") or "https://oauth2.googleapis.com/token"
        ).strip(),
        "account_id": str(raw.get("account_id") or "").strip(),
        "location_id": str(raw.get("location_id") or "").strip(),
        "timeout": max(1, int(raw.get("timeout") or 30)),
    }


def _has_credentials(config: dict) -> bool:
    if _oauth_fields_present(config):
        return _oauth_configured(config)
    return bool(config["access_token"])


def _oauth_fields_present(config: dict) -> bool:
    return any(
        (config["client_id"], config["client_secret"], config["refresh_token"])
    )


def _oauth_configured(config: dict) -> bool:
    return bool(
        config["client_id"]
        and config["client_secret"]
        and config["refresh_token"]
        and _secure_token_url(config["token_url"])
    )


def _secure_token_url(value: str) -> bool:
    try:
        parsed = urlsplit(value)
    except ValueError:  # silêncio-deliberado: URL ilegível não é segura (falha fechada)
        return False
    return bool(
        parsed.scheme.lower() == "https"
        and parsed.hostname
        and parsed.username is None
        and parsed.password is None
    )


def _access_token(config: dict) -> str:
    """Return a renewable bearer token, retaining static-token canary support."""

    if not _oauth_fields_present(config):
        return config["access_token"]
    if not _oauth_configured(config):
        raise ProviderCallFailure(
            ProviderOutcomeKind.NOT_ATTEMPTED,
            "google_oauth_configuration_invalid",
        )

    cache_key = _token_cache_key(config)
    now = time.monotonic()
    cached = _TOKEN_CACHE.get(cache_key)
    if cached and cached[1] > now:
        return cached[0]

    # The provider refresh is kept inside the lock deliberately: concurrent
    # delivery workers in this process must not stampede the token endpoint.
    with _TOKEN_LOCK:
        now = time.monotonic()
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[1] > now:
            return cached[0]
        try:
            response = request_form_json(
                url=config["token_url"],
                timeout=config["timeout"],
                payload={
                    "client_id": config["client_id"],
                    "client_secret": config["client_secret"],
                    "refresh_token": config["refresh_token"],
                    "grant_type": "refresh_token",
                },
            )
        except HTTPFailure as exc:
            kind = (
                ProviderOutcomeKind.FAILED_RETRYABLE
                if exc.status == 429 or 500 <= exc.status <= 599
                else ProviderOutcomeKind.FAILED_FINAL
            )
            raise ProviderCallFailure(
                kind,
                "google_oauth_refresh_unavailable"
                if kind == ProviderOutcomeKind.FAILED_RETRYABLE
                else "google_oauth_refresh_rejected",
                exc.retry_after_seconds,
            ) from None
        except TransportFailure:
            raise ProviderCallFailure(
                ProviderOutcomeKind.FAILED_RETRYABLE,
                "google_oauth_refresh_unavailable",
            ) from None

        token = str(response.get("access_token") or "").strip()
        token_type = str(response.get("token_type") or "Bearer").strip().lower()
        if not token or token_type != "bearer":
            raise ProviderCallFailure(
                ProviderOutcomeKind.FAILED_FINAL,
                "google_oauth_refresh_response_invalid",
            )
        try:
            expires_in = max(1, int(response.get("expires_in") or 300))
        except (TypeError, ValueError):
            expires_in = 300
        usable_for = max(1, expires_in - _TOKEN_EXPIRY_MARGIN_SECONDS)
        _TOKEN_CACHE[cache_key] = (token, now + usable_for)
        return token


def _token_cache_key(config: dict) -> str:
    material = "\0".join(
        (config["token_url"], config["client_id"], config["refresh_token"])
    ).encode("utf-8")
    return hashlib.sha256(material).hexdigest()


def _invalidate_cached_token(config: dict, *, rejected_token: str) -> None:
    """Drop only the token that was actually rejected by the provider."""

    cache_key = _token_cache_key(config)
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(cache_key)
        if cached and cached[0] == rejected_token:
            _TOKEN_CACHE.pop(cache_key, None)


def _posts_url(config: dict) -> str:
    account = quote(config["account_id"], safe="")
    location = quote(config["location_id"], safe="")
    return (
        f"{config['api_base']}/{config['api_version']}/accounts/{account}"
        f"/locations/{location}/localPosts"
    )


def _post_id(payload: dict) -> str:
    name = str(payload.get("name") or "")
    post_id = name.rsplit("/", 1)[-1] if name else str(payload.get("id") or "")
    return post_id if _POST_ID.fullmatch(post_id) else ""


def _receipt_id(value: str) -> str:
    text = str(value or "")
    post_id = text[4:] if text.startswith("gbp:") else ""
    return post_id if _POST_ID.fullmatch(post_id) else ""


def _not_attempted(code: str) -> None:
    raise ProviderCallFailure(ProviderOutcomeKind.NOT_ATTEMPTED, code)


def _http_failure(exc: HTTPFailure, *, stage: str) -> ProviderCallFailure:
    if exc.status == 429:
        return ProviderCallFailure(
            ProviderOutcomeKind.FAILED_RETRYABLE,
            f"google_{stage}_rate_limited",
            exc.retry_after_seconds,
        )
    if 500 <= exc.status <= 599:
        kind = (
            ProviderOutcomeKind.UNKNOWN
            if stage == "publish"
            else ProviderOutcomeKind.FAILED_RETRYABLE
        )
        return ProviderCallFailure(kind, f"google_{stage}_server_failure")
    return ProviderCallFailure(
        ProviderOutcomeKind.FAILED_FINAL,
        f"google_{stage}_rejected",
    )
