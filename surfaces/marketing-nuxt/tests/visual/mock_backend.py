#!/usr/bin/env python3
"""Backend HTTP hermético para a matriz visual do Marketing.

O cenário vem de um cookie do contexto Playwright. Nenhuma resposta contém PII,
nenhum adapter/provider é importado e nenhum estado sobrevive a uma requisição.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import UTC
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from urllib.parse import parse_qs, urlparse

# ⚠️ O relógio é FIXO de propósito: baseline visual com data relativa vira vermelho
# sozinha no dia seguinte — a casa já perdeu uma matriz inteira assim. A folga existe
# só para o preview local, onde "Expirou" em cima de tudo torna a tela injulgável:
# MARKETING_MOCK_LIVE_CLOCK=1 anda o relógio para hoje SEM mexer no que os testes veem.
_FIXED_LOCAL = "2026-09-10T10:30:00-03:00"
_FIXED_UTC = "2026-09-10T13:30:00+00:00"

if os.environ.get("MARKETING_MOCK_LIVE_CLOCK") == "1":
    from datetime import datetime, timedelta
    from datetime import timezone as _tz

    _agora = datetime.now(_tz(timedelta(hours=-3)))
    _DESLOCAMENTO = _agora - datetime.fromisoformat(_FIXED_LOCAL)
    FIXED_NOW = _agora.isoformat(timespec="seconds")
    FIXED_UTC = _agora.astimezone(UTC).isoformat(timespec="seconds")

    def _anda(carimbo: str) -> str:
        """Empurra um instante da fixture pelo mesmo tanto que o 'agora' andou."""
        return (datetime.fromisoformat(carimbo) + _DESLOCAMENTO).isoformat(timespec="seconds")
else:
    _DESLOCAMENTO = None
    FIXED_NOW = _FIXED_LOCAL
    FIXED_UTC = _FIXED_UTC

    def _anda(carimbo: str) -> str:
        return carimbo
REQUEST_REF = "visual-mkt046-request"
VISUAL_STORY_IMAGE = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
    "viewBox='0 0 900 1600'%3E%3Cdefs%3E%3ClinearGradient id='g' x2='0' y2='1'"
    "%3E%3Cstop stop-color='%23c78f58'/%3E%3Cstop offset='1' stop-color='%235b301d'/%3E"
    "%3C/linearGradient%3E%3C/defs%3E%3Crect width='900' height='1600' fill='url(%23g)'/"
    "%3E%3Ccircle cx='450' cy='700' r='260' fill='%23f4d7a3'/%3E%3Cpath d='M250 760"
    "c120-300 280-300 400 0-90 150-310 150-400 0Z' fill='%239a582d'/%3E%3C/svg%3E"
)

# A peça 1:1 do mural e a 16:9 do Google: o retrato em tamanho real existe para mostrar
# o ENQUADRAMENTO, e enquadramento só aparece quando a proporção da peça é a de verdade.
VISUAL_SQUARE_IMAGE = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
    "viewBox='0 0 1080 1080'%3E%3Cdefs%3E%3ClinearGradient id='s' x2='0' y2='1'"
    "%3E%3Cstop stop-color='%23e3b878'/%3E%3Cstop offset='1' stop-color='%236b3a22'/%3E"
    "%3C/linearGradient%3E%3C/defs%3E%3Crect width='1080' height='1080' fill='url(%23s)'/"
    "%3E%3Ccircle cx='540' cy='540' r='300' fill='%23f4d7a3'/%3E%3Cpath d='M300 600"
    "c130-320 310-320 440 0-100 160-340 160-440 0Z' fill='%239a582d'/%3E%3C/svg%3E"
)
VISUAL_WIDE_IMAGE = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' "
    "viewBox='0 0 1200 675'%3E%3Cdefs%3E%3ClinearGradient id='w' x2='0' y2='1'"
    "%3E%3Cstop stop-color='%23d8ab6f'/%3E%3Cstop offset='1' stop-color='%23643520'/%3E"
    "%3C/linearGradient%3E%3C/defs%3E%3Crect width='1200' height='675' fill='url(%23w)'/"
    "%3E%3Ccircle cx='600' cy='330' r='190' fill='%23f4d7a3'/%3E%3Cpath d='M440 370"
    "c80-200 240-200 320 0-60 100-260 100-320 0Z' fill='%239a582d'/%3E%3C/svg%3E"
)


def action(
    resource: str,
    kind: str,
    href: str,
    *,
    enabled: bool = True,
    reason: str = "",
    method: str = "GET",
    count: int = 0,
    version: int = 1,
) -> dict:
    return {
        "ref": f"{resource}:{kind}:v{version}",
        "resource_ref": resource,
        "kind": kind,
        "label": kind,
        "priority": "primary",
        "enabled": enabled,
        "reason": reason,
        "href": href,
        "method": method,
        "payload_schema": f"marketing.command.{kind}.v2",
        "idempotency": "required" if method != "GET" else "none",
        "confirmation": {
            "mode": "summary" if method != "GET" else "none",
            "token_required": method != "GET",
            "consequence_code": "creates_campaign_announcement" if kind == "fire_campaign" else "",
            "step_up": "none",
            "dual_control": False,
        },
        "eligible_count": count,
        "required_capabilities": [],
        "creates_external_effect": method != "GET",
    }


def decision_queue(scenario: str) -> dict:
    """A fila de decisões (UX-M1): revisão, falha repetível e o incerto conferido sozinho."""

    empty = scenario in {"board-empty", "board-normal"}
    items = [] if empty else [
        {
            "ref": "review:announcement:41",
            "kind": "review",
            "announcement_id": 41,
            "announcement_version": 3,
            "campaign_name": "Fornada artesanal",
            "trigger": "production_finished",
            "product_name": "Pão artesanal",
            "platform_refs": ["instagram", "whatsapp"],
            "reach": {"posts": 1, "people": 12},
            "deadline_at": _anda("2026-09-10T10:42:00-03:00"),
            "scheduled_for": None,
            "created_at": _anda("2026-09-10T10:00:00-03:00"),
            "failures": [],
            "href": "/announcements/41#review",
        },
        {
            "ref": "retry_failed:announcement:40",
            "kind": "retry_failed",
            "announcement_id": 40,
            "announcement_version": 5,
            "campaign_name": "Fornada artesanal",
            "trigger": "production_finished",
            "product_name": "Pain au chocolat",
            "platform_refs": ["instagram"],
            "reach": {"posts": 1, "people": 0},
            "deadline_at": _anda("2026-09-10T11:40:00-03:00"),
            "scheduled_for": None,
            "created_at": _anda("2026-09-10T09:40:00-03:00"),
            "failures": [
                {
                    "platform_ref": "instagram",
                    "delivery_kind": "publication",
                    "count": 1,
                    "reason_code": "instagram_prepare_transport_failure",
                }
            ],
            "href": "/announcements/40#result",
        },
    ]
    checks = [] if empty else [
        {
            "ref": "check:announcement:39:google_business",
            "announcement_id": 39,
            "campaign_name": "Pão de queijo",
            "platform_ref": "google_business",
            "delivery_kind": "publication",
            "state": "confirmed",
            "target_count": 1,
            "checked_at": _anda("2026-09-10T09:58:00-03:00"),
            "href": "/announcements/39#result",
        }
    ]
    scheduled = [] if scenario == "board-empty" else [
        {
            "ref": "scheduled:announcement:42",
            "announcement_id": 42,
            "campaign_name": "Relâmpago de fim de tarde",
            "trigger": "schedule",
            "product_name": "",
            "platform_refs": ["whatsapp"],
            "reach": {"posts": 0, "people": 142},
            "scheduled_for": _anda("2026-09-10T17:30:00-03:00"),
            "href": "/announcements/42",
        }
    ]
    return {
        "queue": {
            "generated_at": FIXED_NOW,
            "shop_timezone": "America/Sao_Paulo",
            "items": items,
            "automatic_checks": checks,
            "scheduled": scheduled,
            "scheduled_today_count": len(scheduled),
            "active_campaign_count": 3,
        },
        # Quem olha a fila (beta 05/11, ge:MKT-03/MKT-17): o operador sintético decide e dispara.
        "viewer": {"can_decide": True, "can_fire": True},
    }


def campaign(pk: int, *, active: bool = True, long: bool = False) -> dict:
    suffix = " — clientes recorrentes da unidade central e encomendas especiais" if long else ""
    return {
        "pk": pk,
        "version": 1,
        "name": f"Fornada artesanal {pk:02d}{suffix}",
        "trigger": "production_finished",
        "trigger_label": "Produção concluída",
        "trigger_filter": {"collections": ["paes-artesanais"]},
        "template_id": 1,
        "template_name": "Novidades da padaria",
        "platforms": ["instagram", "whatsapp"] if pk % 2 else ["facebook"],
        "audience_rules": {"tags": ["clientes-da-casa"]},
        "exclusive_price_tiers": [],
        "promotion_ref": "",
        "schedule": {"type": "immediate", "timezone": "America/Sao_Paulo"},
        "schedule_label": "Assim que o lote terminar",
        "fires_on_its_own": False,
        "sent_count": 12 if pk % 3 else 0,
        "reached_total": 999 if pk % 3 else 0,
        "failed_count": 1 if pk == 2 else 0,
        "last_failure": "a plataforma recusou a credencial" if pk == 2 else "",
        "exhausted": False,
        "requires_approval": True,
        "expires_after_minutes": 90,
        "is_active": active,
        "updated_at": "2026-09-10T09:45:00-03:00",
    }


def template(pk: int = 1, *, dependency: bool = False, requires_product: bool = False) -> dict:
    return {
        "pk": pk,
        "name": "Novidades da padaria" if pk == 1 else f"Modelo sazonal {pk}",
        "body": (
            "{{ product_name }} disponível a partir das 10h. "
            "Reserve pelo site e retire ainda hoje. 🥖✨"
        ),
        "platform_variants": {
            "instagram": {
                "body": "{{ product_name }} disponível a partir das 10h 🥖",
                "publication_format": "story",
            },
            "whatsapp": {"body": "{{ product_name }} disponível a partir das 10h."},
        },
        "variables": ["product_name"],
        "use_ai_generation": False,
        "ai_prompt": "",
        "image_source": "product",
        "is_active": True,
        "updated_at": "2026-09-10T09:40:00-03:00",
        "used_by_campaigns": ["Fornada artesanal 01", "Volta do pão integral"] if dependency else [],
        "requires_product": requires_product,
    }


def legacy_announcement(pk: int = 41, *, status: str = "pending_review") -> dict:
    labels = {
        "pending_review": "Aguardando decisão",
        "expired": "Expirado",
        "cancelled": "Cancelado",
        "settled": "Entrega concluída",
        "failed": "Falha na entrega",
        "rejected": "Recusado",
    }
    return {
        "pk": pk,
        "version": 3,
        "status": status,
        "status_label": labels.get(status, status),
        "body": "Pães de fermentação natural disponíveis a partir das 10h. Reserve para retirar hoje.",
        "image_url": "",
        "platform_content": {
            "instagram": {
                "publication_format": "story",
                "image_url": VISUAL_STORY_IMAGE,
            },
            "whatsapp": {},
        },
        "hashtags": ["padaria", "fermentacaonatural"],
        "link": "/produtos/pao-artesanal/",
        "platforms": ["instagram", "whatsapp"],
        "audience": {"eligible": 12},
        "audience_total": 12,
        "platform_results": [],
        "trigger": "production_finished",
        "trigger_label": "Produção concluída",
        "rule_name": "Fornada artesanal",
        "template_name": "Novidades da padaria",
        "sku": "PAO-VISUAL-001",
        "created_at": "2026-09-10T10:00:00-03:00",
        "expires_at": _anda("2026-09-10T11:30:00-03:00"),
        "expires_in_minutes": 60 if status == "pending_review" else 0,
        "scheduled_for": "",
        "published_at": "2026-09-10T10:10:00-03:00" if status == "settled" else "",
        "approved_by": "Operadora Visual" if status not in {"pending_review", "expired"} else "",
        "rejected_by": "Operadora Visual" if status == "rejected" else "",
        "rejected_reason": "A informação do lote mudou." if status == "rejected" else "",
        "ai_suggestion_enabled": False,
    }


def all_formats_announcement() -> dict:
    """Um anúncio que sai nos quatro retratos ao mesmo tempo: Story, Feed, Atualização
    do Google e mensagem de WhatsApp. É o cenário que prova a prévia em tamanho real."""
    post = legacy_announcement()
    post["platforms"] = ["instagram", "facebook", "google_business", "whatsapp"]
    post["platform_content"] = {
        "instagram": {
            "publication_format": "story",
            "image_url": VISUAL_STORY_IMAGE,
        },
        "facebook": {
            "publication_format": "feed",
            "image_url": VISUAL_SQUARE_IMAGE,
        },
        "google_business": {
            "publication_format": "standard",
            "call_to_action": "call",
            "image_url": VISUAL_WIDE_IMAGE,
        },
        "whatsapp": {"image_url": VISUAL_SQUARE_IMAGE},
    }
    return post


def counts(**overrides: int) -> dict:
    base = {
        "planned": 13,
        "suppressed": 0,
        "queued": 0,
        "sending": 0,
        "accepted": 0,
        "confirmed": 13,
        "failed_retryable": 0,
        "failed_final": 0,
        "unknown": 0,
        "cancelled": 0,
        "expired": 0,
    }
    return base | overrides


def v2_announcement(
    pk: int = 41,
    *,
    state: str = "settled",
    delivery: str = "succeeded",
) -> dict:
    delivery_counts = counts()
    if delivery == "not_started":
        delivery_counts = counts(planned=12, confirmed=0)
    elif delivery == "completed_with_failures":
        delivery_counts = counts(planned=13, confirmed=10, failed_final=3)
    elif delivery == "unknown":
        delivery_counts = counts(planned=13, confirmed=10, unknown=3)
    elif delivery == "cancelled":
        delivery_counts = counts(planned=13, confirmed=0, cancelled=13)
    platform_counts = counts(**dict.fromkeys(counts(), 0))
    platform_counts["planned"] = 1
    platform_counts["confirmed"] = 1 if delivery == "succeeded" else 0
    if delivery == "completed_with_failures":
        platform_counts["failed_final"] = 1
    if delivery == "unknown":
        platform_counts["unknown"] = 1
    return {
        "ref": f"announcement:{pk}",
        "version": 3,
        "state": state,
        "reason_code": "review_required" if state == "pending_review" else "",
        "decision_actor_policy": "operator",
        "facts": {
            "trigger": "production_finished",
            "campaign_ref": "campaign:1",
            "template_ref": "template:1",
            "product_ref": "product:PAO-VISUAL-001",
            "promotion_ref": "",
            "link_ref": "/produtos/pao-artesanal/",
            "content_as_of": "2026-09-10T10:00:00-03:00",
            "content_fresh_until": "2026-09-10T11:30:00-03:00",
            "content_facts_hash": "a" * 64,
            "fact_variable_refs": ["product_name"],
        },
        "platform_refs": ["instagram", "whatsapp"],
        "created_at": "2026-09-10T10:00:00-03:00",
        "age_seconds": 1800,
        "expires_at": _anda("2026-09-10T11:30:00-03:00"),
        "expires_in_seconds": 3600 if state == "pending_review" else 0,
        "scheduled_for": None,
        "approved_at": "2026-09-10T10:05:00-03:00" if state != "pending_review" else None,
        "rejected_at": None,
        "published_at": "2026-09-10T10:10:00-03:00" if state == "settled" else None,
        "settled_at": "2026-09-10T10:12:00-03:00" if state == "settled" else None,
        "audience": {
            "source_ref": "campaign:1",
            "version": 3,
            "eligible_count": 12,
            "excluded_by_reason": {"consentimento ausente": 2},
            "deduplicated_count": 0,
            "vip_count": 0,
            "general_count": 12,
            "wave_count": 1,
            "policy_version": "visual-v1",
            "cohort_hash": "b" * 64,
            "calculated_at": "2026-09-10T10:04:00-03:00",
            "expires_at": _anda("2026-09-10T11:30:00-03:00"),
            "freshness": {"state": "fresh", "as_of": FIXED_NOW, "degraded_sources": []},
        },
        "artifact": None,
        "readiness": {
            "state": "ready",
            "platforms": [
                {
                    "platform_ref": "instagram",
                    "state": "ready",
                    "reason_code": "",
                    "version": 2,
                    "checked_at": FIXED_NOW,
                    "facts_as_of": FIXED_NOW,
                    "fresh_until": "2026-09-10T10:35:00-03:00",
                    "source_status": "visual",
                }
            ],
        },
        "delivery": {
            "state": delivery,
            "counts": delivery_counts,
            "target_count": delivery_counts["planned"],
            "fanout_expected": delivery_counts["planned"],
            "fanout_materialized": delivery_counts["planned"],
            "platforms": [
                {
                    "platform_ref": "instagram",
                    "state": delivery,
                    "counts": platform_counts,
                    "target_count": 1,
                    "fanout_expected": 1,
                    "fanout_materialized": 1,
                    "lane_count": 1,
                    "complete_lane_count": 1,
                }
            ],
            "freshness": {"state": "fresh", "as_of": FIXED_NOW, "degraded_sources": []},
        },
    }


def envelope(data: dict, *, freshness: str = "fresh", actions: list[dict] | None = None) -> dict:
    return {
        "contract": "marketing.v2",
        "generated_at": FIXED_NOW,
        "shop_timezone": "America/Sao_Paulo",
        "resource_version": 7,
        "freshness": {
            "state": freshness,
            "as_of": FIXED_NOW,
            "degraded_sources": ["estado das plataformas"] if freshness != "fresh" else [],
        },
        "data": data,
        "actions": actions or [],
    }


def platform(ref: str, state: str = "ready", *, in_use: bool = True) -> dict:
    labels = {
        "instagram": "Instagram",
        "facebook": "Facebook",
        "google_business": "Google Meu Negócio",
        "whatsapp": "WhatsApp",
    }
    return {
        "platform": ref,
        "label": labels[ref],
        "kind": "direct_message" if ref == "whatsapp" else "publication",
        "state": state,
        "reason_code": "credential_missing" if state == "blocked" else "",
        "version": 2,
        "ready": state == "ready",
        "checked_at": FIXED_NOW,
        "facts_as_of": FIXED_NOW,
        "fresh_until": "2026-09-10T10:35:00-03:00",
        "source_status": "visual",
        "reason": "A credencial não está disponível." if state == "blocked" else "Nada impede a entrega.",
        "action": "Peça ao responsável pelas plataformas para renovar a credencial." if state == "blocked" else "",
        "limitation": "Alcança apenas conversas na janela de 24 horas." if state == "degraded" else "",
        "in_use": in_use,
    }


def provider_format(
    ref: str,
    label: str,
    state: str,
    *,
    delivery_kind: str = "publication",
    variants: tuple[str, ...] = (),
    operational_refs: tuple[str, ...] = (),
) -> dict:
    return {
        "ref": ref,
        "label": label,
        "delivery_kind": delivery_kind,
        "implementation_state": state,
        "implemented_variants": list(variants),
        "operational_format_refs": list(operational_refs),
        "fields": [],
        "media": {
            "min_items": 0,
            "max_items": 1,
            "kinds": ["image"],
            "image_formats": ["jpeg"],
            "video_formats": [],
            "notes": [],
        },
        "cta_model": "none",
        "notes": [],
    }


def provider_capability(
    platform_ref: str,
    label: str,
    formats: list[dict],
    *,
    connector_state: str = "active",
    notes: list[str] | None = None,
) -> dict:
    return {
        "platform": platform_ref,
        "label": label,
        "connector_state": connector_state,
        "formats": formats,
        "notes": notes or [],
    }


def notification(pk: int, lifecycle: str = "unseen", *, stale: bool = False) -> dict:
    resource = f"notification:{pk}"
    return {
        "pk": pk,
        "category": "marketing_approval",
        "title": "Revisão de lote aguardando decisão",
        "message": "O anúncio expira em uma hora e alcança 12 pessoas elegíveis.",
        "lifecycle": lifecycle,
        "severity": "action_required",
        "source": {"condition": "announcement_review", "ref": "announcement:41", "version": 3},
        "owner": {"user_id": 7, "role": "product"},
        "escalation": {"role": "ops", "at": "2026-09-10T11:00:00-03:00"},
        "expires_at": _anda("2026-09-10T11:30:00-03:00"),
        "seen_at": None,
        "acknowledged_at": None,
        "resolved_at": None,
        "version": 2,
        "created_at": "2026-09-10T10:00:00-03:00",
        "created_at_display": "hoje às 10:00",
        # ⚠️ As duas ações de ciclo dependem do `lifecycle`, como no Django. A
        # lista era fixa, e um alerta já `acknowledged` vinha oferecendo
        # "reconhecer" de novo — estado que `shopman/backstage/projections/
        # marketing_actions.py` NUNCA emite, porque lá `acknowledge_notification`
        # só entra em UNSEEN/SEEN e `mark_notification_seen` só em UNSEEN.
        #
        # Não era detalhe de fixture: o retrato `notifications__dedupe` saía com
        # a palavra "Visto" TRÊS vezes na mesma caixa — chip no cartão
        # reconhecido e botão nos dois. O PR #849 decidiu que `seen` não tem
        # chip justamente para não dar "um carimbo para dois estados", e o
        # retrato que deveria provar essa decisão era o único lugar do sistema
        # onde ela parecia errada.
        "actions": [
            action(
                "announcement:41",
                "open_announcement",
                "/announcements/41#review",
                enabled=not stale,
                reason="announcement_no_longer_actionable" if stale else "",
            ),
            *(
                [action(resource, "mark_notification_seen", "/api/v1/backstage/notifications/v2/seen/", method="POST")]
                if lifecycle == "unseen"
                else []
            ),
            *(
                [action(resource, "acknowledge_notification", f"/api/v1/backstage/notifications/{pk}/acknowledge/", method="POST")]
                if lifecycle in {"unseen", "seen"}
                else []
            ),
        ],
    }


class QuietServer(ThreadingHTTPServer):
    def server_bind(self) -> None:
        # HTTPServer.server_bind() faz reverse-DNS de 127.0.0.1 antes de começar
        # a aceitar conexões. No runner macOS esse lookup pode bloquear por mais
        # de 30 s, embora a aplicação não use server_name. O mock é estritamente
        # loopback; bind direto mantém os atributos esperados sem depender de DNS.
        TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name = str(host)
        self.server_port = int(port)

    def handle_error(self, _request, _client_address) -> None:
        return


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format: str, *_args) -> None:
        return

    def _scenario(self) -> str:
        cookie = SimpleCookie(self.headers.get("Cookie", ""))
        morsel = cookie.get("visual_scenario")
        return morsel.value if morsel else "board-normal"

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", 0) or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            return {}

    def _send(self, status: int, payload, *, content_type: str = "application/json", headers: dict | None = None) -> None:
        raw = payload if isinstance(payload, bytes) else (
            payload.encode() if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False).encode()
        )
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("X-API-Version", "1.0")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def do_HEAD(self) -> None:
        self.do_GET()

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)
        scenario = self._scenario()

        if path == "/admin/login/":
            self._send(
                200,
                "<html><body>visual csrf</body></html>",
                content_type="text/html",
                headers={"Set-Cookie": "csrftoken=visual-csrf; Path=/; SameSite=Lax"},
            )
            return
        if path == "/api/v1/backstage/operator/session/":
            if scenario in {"login-anonymous", "login-invalid", "login-rate-limited"}:
                self._send(403, {"detail": "Entre para continuar."})
                return
            if scenario == "login-offline":
                self._send(503, {"detail": "Sessão temporariamente indisponível."})
                return
            self._send(
                200,
                {
                    "station": "estacao-visual",
                    "operator": {"id": 7, "username": "operadora-visual", "name": "Operadora Visual"},
                    "locked": False,
                    "pin_must_change": False,
                    "authorized": scenario != "login-forbidden",
                },
            )
            return
        # Os favoritos do painel de filtros (Enviados, Campanhas): nenhum na matriz.
        if path == "/api/v1/backstage/saved-views/":
            self._send(200, {"views": []})
            return
        if path == "/api/v1/backstage/marketing/":
            if scenario == "login-expired":
                self._send(401, {"detail": "Sua sessão terminou."})
                return
            if scenario == "board-all-formats":
                pending = [all_formats_announcement()]
            else:
                pending = [] if scenario in {"board-empty", "board-normal"} else [legacy_announcement()]
            recent = [legacy_announcement(40, status="settled")] if scenario == "board-normal" else []
            reach_limits = []
            if scenario == "board-degraded":
                reach_limits = [{
                    "code": "whatsapp_limited",
                    "platform": "whatsapp",
                    "platform_label": "WhatsApp",
                    "title": "WhatsApp com alcance limitado",
                    "detail": "Só conversas na janela de 24 horas podem receber agora.",
                    "action": "Confira a plataforma antes de publicar.",
                    "blocking": False,
                }]
            self._send(200, {"board": {
                "pending": pending,
                "recent": recent,
                "stats": {"pending_count": len(pending), "published_today": 1, "audience_reached_today": 13, "failed_today": 0},
                "reach_limits": reach_limits,
                "ai_assist_available": False,
                "shop_timezone": "America/Sao_Paulo",
                "quiet_hours_suspended_for_local_simulation": False,
            }})
            return
        if path == "/api/v1/backstage/marketing/decisions/":
            if scenario == "login-expired":
                self._send(401, {"detail": "Sua sessão terminou."})
                return
            self._send(200, decision_queue(scenario))
            return
        if path == "/api/v1/backstage/marketing/v2/":
            fresh = "degraded" if scenario == "board-degraded" else "fresh"
            pending = [] if scenario in {"board-empty", "board-normal"} else [v2_announcement(state="pending_review", delivery="not_started")]
            recent = [v2_announcement(40)] if scenario == "board-normal" else []
            self._send(200, envelope({
                "kind": "board",
                "pending": pending,
                "recent": recent,
                "counters": {
                    "pending_decision_count": len(pending),
                    # Nove pessoas e quatro murais: o retrato existe para provar que o
                    # Painel não volta a apresentar isso como "13 entregas".
                    "confirmed_people_today": 9,
                    "confirmed_posts_today": 4,
                    "accepted_unconfirmed_people_today": 1,
                    "accepted_unconfirmed_posts_today": 0,
                    "failed_final_people_today": 0,
                    "failed_final_posts_today": 0,
                    "unknown_people_open": 0,
                    "unknown_posts_open": 0,
                },
            }, freshness=fresh))
            return
        if path == "/api/v1/backstage/marketing/rules/":
            if scenario == "campaigns-outage":
                self._send(503, {"detail": "Lista indisponível."})
                return
            total = 28 if scenario in {"campaigns-dense", "campaigns-filters"} else 2
            rules = [campaign(index, active=index % 3 != 0, long=index in {1, 14}) for index in range(1, total + 1)]
            if scenario == "campaigns-empty":
                rules = []
            fire_enabled = scenario.startswith("fire-")
            actions = [
                action(
                    f"campaign:{rule['pk']}",
                    "edit_campaign",
                    f"/settings/campaigns#campaign-{rule['pk']}",
                    enabled=True,
                    version=rule["version"],
                )
                for rule in rules
            ] + [
                action(
                    f"campaign:{rule['pk']}",
                    "fire_campaign",
                    f"/api/v1/backstage/marketing/rules/{rule['pk']}/fire/",
                    enabled=fire_enabled and rule["is_active"],
                    reason="" if fire_enabled else "command_not_available",
                    method="POST",
                    version=rule["version"],
                )
                for rule in rules
            ]
            self._send(200, {"rules": rules, "actions": actions})
            return
        if path == "/api/v1/backstage/marketing/options/":
            self._send(200, {"options": {
                "triggers": [
                    {"value": "manual", "label": "Disparo manual"},
                    {"value": "production_finished", "label": "Produção concluída"},
                    {"value": "schedule", "label": "Agendado"},
                ],
                # A fixture de produto não pode esconder uma capacidade executável para
                # preservar screenshots antigos. Plataforma desconectada continua visível
                # com seu estado; quem limita a escolha é a allow-list do contrato.
                "platforms": [
                    {"value": "instagram", "label": "Instagram"},
                    {"value": "facebook", "label": "Facebook"},
                    {"value": "google_business", "label": "Google"},
                    {"value": "whatsapp", "label": "WhatsApp"},
                ],
                "delivery_capabilities": [
                    {
                        "platform": "instagram",
                        "label": "Instagram",
                        "delivery_kind": "publication",
                        "default_format": "story",
                        "formats": [
                            {"ref": "story", "label": "Stories", "provider_fields": ["publication_format"], "required_provider_fields": ["publication_format"], "media_required": True},
                            {"ref": "feed", "label": "Feed", "provider_fields": ["publication_format"], "required_provider_fields": ["publication_format"], "media_required": True},
                        ],
                    },
                    {
                        "platform": "facebook",
                        "label": "Facebook",
                        "delivery_kind": "publication",
                        "default_format": "feed",
                        "formats": [
                            {"ref": "feed", "label": "Feed", "provider_fields": ["publication_format"], "required_provider_fields": ["publication_format"], "media_required": False},
                        ],
                    },
                    {
                        "platform": "google_business",
                        "label": "Google Meu Negócio",
                        "delivery_kind": "publication",
                        "default_format": "standard",
                        "formats": [
                            {"ref": "standard", "label": "Atualização", "provider_fields": ["publication_format", "call_to_action"], "required_provider_fields": ["publication_format"], "media_required": False},
                            {"ref": "event", "label": "Evento", "provider_fields": ["publication_format", "call_to_action", "event_title", "event_start", "event_end"], "required_provider_fields": ["publication_format", "event_title", "event_start", "event_end"], "media_required": False},
                            {"ref": "offer", "label": "Oferta", "provider_fields": ["publication_format", "offer_title", "offer_start", "offer_end", "offer_terms"], "required_provider_fields": ["publication_format"], "media_required": False},
                        ],
                    },
                    {
                        "platform": "whatsapp",
                        "label": "WhatsApp",
                        "delivery_kind": "direct_message",
                        "default_format": "message",
                        "formats": [
                            {"ref": "message", "label": "Mensagem", "provider_fields": ["template_name"], "required_provider_fields": [], "media_required": False},
                        ],
                    },
                ],
                "provider_capability_schema_version": 2,
                "provider_capabilities": [
                    provider_capability("instagram", "Instagram", [
                        provider_format("feed", "Feed", "partial", variants=("image",)),
                        provider_format("story", "Story", "partial", variants=("image",)),
                        provider_format("reel", "Reel", "planned"),
                        provider_format("carousel", "Carrossel", "planned"),
                    ]),
                    provider_capability("facebook", "Facebook", [
                        provider_format("feed", "Feed da Página", "partial", variants=("text", "link", "image")),
                        provider_format("reel", "Reel", "planned"),
                    ]),
                    provider_capability("google_business", "Google", [
                        provider_format("standard", "Atualização", "ready", variants=("standard",)),
                        provider_format("event", "Evento", "ready", variants=("event",)),
                        provider_format("offer", "Oferta", "partial", variants=("offer",)),
                    ]),
                    provider_capability("whatsapp", "WhatsApp", [
                        provider_format(
                            "template",
                            "Template aprovado",
                            "partial",
                            delivery_kind="direct_message",
                            variants=("manychat_flow",),
                            operational_refs=("message",),
                        ),
                    ]),
                    provider_capability(
                        "tiktok",
                        "TikTok",
                        [
                            provider_format(
                                "photo_draft",
                                "Rascunho de fotos",
                                "planned",
                                delivery_kind="creator_handoff",
                            ),
                            provider_format(
                                "video_draft",
                                "Rascunho de vídeo",
                                "planned",
                                delivery_kind="creator_handoff",
                            ),
                            provider_format("photo", "Publicação direta de fotos", "gated"),
                            provider_format("video", "Publicação direta de vídeo", "gated"),
                        ],
                        connector_state="dormant",
                        notes=["Connector dormente: oferecer primeiro o handoff de rascunho, não Direct Post."],
                    ),
                ],
                "templates": [template(requires_product=scenario == "fire-product")],
                "variables": ["product_name", "link"],
                # ⚠️ Catálogo LONGO de propósito neste cenário: o `UiSelect` só abre o
                # campo de busca acima de doze opções, e é justamente a busca que o
                # retrato existe para provar. Com a lista curta de sempre ele degradaria
                # para lista simples e o retrato não mostraria nada de novo.
                "products": (
                    [
                        {"value": f"PAO-{index:03d}", "label": f"Pão artesanal {index:02d}"}
                        for index in range(1, 15)
                    ]
                    if scenario == "fire-product"
                    else [{"value": "PAO-001", "label": "Pão artesanal"}]
                ),
                "price_tiers": [{"value": "varejo", "label": "Varejo"}],
                "tags": [{"value": "clientes-da-casa", "label": "clientes da casa (1.999)"}],
                "rfm_segments": [{"value": "champion", "label": "Campeões"}],
                "offers": [
                    {
                        "value": "hibisco-primavera",
                        "label": "Hibisco Primavera · 15% OFF · PRIMAVERA15",
                    }
                ],
                "shop_timezone": "America/Sao_Paulo",
            }})
            return
        if path == "/api/v1/backstage/marketing/offers/":
            self._send(200, {
                "offers": [
                    {
                        "ref": "hibisco-primavera",
                        "name": "Hibisco Primavera",
                        "type": "percent",
                        "type_label": "Percentual",
                        "value": 15,
                        "valid_from": "2026-09-01T08:00:00-03:00",
                        "valid_until": "2026-10-31T20:00:00-03:00",
                        "skus": ["PAO-001"],
                        "collections": [],
                        "min_order_q": 0,
                        "fulfillment_types": [],
                        "customer_segments": [],
                        "birthday_only": False,
                        "channels": [],
                        "is_active": True,
                        "status": "live",
                        "available_for_campaign": True,
                        "coupons": [],
                    }
                ],
                "options": {
                    "types": [
                        {"value": "percent", "label": "Percentual"},
                        {"value": "fixed", "label": "Valor fixo"},
                        {"value": "free_delivery", "label": "Entrega grátis"},
                    ],
                    "products": [
                        {"value": "PAO-001", "label": "Pão artesanal (PAO-001)"}
                    ],
                    "collections": [],
                    "channels": [{"value": "web", "label": "Loja on-line"}],
                    "customer_segments": [
                        {"value": "champion", "label": "Campeões"}
                    ],
                    "fulfillment_types": [
                        {"value": "delivery", "label": "Entrega"},
                        {"value": "pickup", "label": "Retirada"},
                    ],
                    "shop_timezone": "America/Sao_Paulo",
                },
            })
            return
        if path == "/api/v1/backstage/marketing/templates/":
            if scenario == "templates-outage":
                self._send(503, {"detail": "Modelos indisponíveis."})
                return
            if scenario == "templates-empty":
                self._send(200, {"templates": []})
                return
            self._send(200, {"templates": [template(dependency=scenario == "templates-dependency"), template(2)]})
            return
        if path == "/api/v1/backstage/marketing/platforms/":
            if scenario == "platforms-outage":
                self._send(503, {"detail": "Plataformas indisponíveis."})
                return
            states = {
                "platforms-blocked": ["blocked", "ready", "ready", "degraded"],
                "platforms-unknown": ["unknown", "ready", "ready", "degraded"],
            }.get(scenario, ["ready", "ready", "ready", "degraded"])
            refs = ["instagram", "facebook", "google_business", "whatsapp"]
            self._send(200, {"platforms": [platform(ref, state) for ref, state in zip(refs, states, strict=True)]})
            return
        if path == "/api/v1/backstage/marketing/whatsapp-template/":
            self._send(200, {
                "current": "visual_flow",
                "current_name": "Aviso de fornada",
                "version": 2,
                "available": [
                    {"ns": "visual_flow", "name": "Aviso de fornada"},
                    {"ns": "visual_flow_v2", "name": "Aviso de fornada — versão revisada"},
                ],
                "test_targets": [{"ref": "device:visual", "label": "Dispositivo verificado de teste"}],
                "can_send_test": True,
                "can_list": True,
                "command_available": True,
                "catalog_state": "fresh",
                "catalog_checked_at": FIXED_NOW,
                "catalog_as_of": FIXED_NOW,
            })
            return
        if path == "/api/v1/backstage/notifications/v2/":
            rows = [] if scenario == "notifications-empty" else [notification(1, stale=scenario == "notifications-stale")]
            if scenario == "notifications-dedupe":
                rows = [notification(1, "acknowledged"), notification(2, "seen")]
            self._send(200, {
                "schema_version": 2,
                "shop_timezone": "America/Sao_Paulo",
                "as_of": FIXED_NOW,
                "notifications": rows,
                "page": {"limit": 100, "has_more": False, "next_cursor": ""},
                "counts": {
                    "unseen": sum(row["lifecycle"] == "unseen" for row in rows),
                    "unresolved": sum(row["lifecycle"] not in {"resolved", "expired"} for row in rows),
                },
            })
            return
        detail_match = re.fullmatch(r"/api/v1/backstage/marketing/announcements/(\d+)/", path)
        if detail_match:
            if scenario == "detail-403":
                self._send(403, {"detail": "Seu perfil não pode ver este anúncio."})
                return
            if scenario == "detail-404":
                self._send(404, {"detail": "Anúncio não encontrado."})
                return
            status = {
                "detail-expired": "expired",
                "detail-partial": "settled",
                "detail-unknown": "settled",
                "detail-cancelled": "cancelled",
            }.get(scenario, "pending_review")
            self._send(200, {
                "announcement": legacy_announcement(int(detail_match.group(1)), status=status),
                "shop_timezone": "America/Sao_Paulo",
                "quiet_hours_suspended_for_local_simulation": False,
            })
            return
        detail_v2_match = re.fullmatch(r"/api/v1/backstage/marketing/v2/announcements/(\d+)/", path)
        if detail_v2_match:
            if scenario == "detail-403":
                self._send(403, {"detail": "Seu perfil não pode ver este anúncio."})
                return
            if scenario == "detail-404":
                self._send(404, {"detail": "Anúncio não encontrado."})
                return
            delivery = {
                "detail-partial": "completed_with_failures",
                "detail-unknown": "unknown",
                "detail-cancelled": "cancelled",
                "detail-expired": "expired",
            }.get(scenario, "not_started")
            state = {
                "detail-partial": "settled",
                "detail-unknown": "settled",
                "detail-cancelled": "cancelled",
                "detail-expired": "expired",
            }.get(scenario, "pending_review")
            item = v2_announcement(int(detail_v2_match.group(1)), state=state, delivery=delivery)
            actions = []
            if scenario == "detail-unknown":
                actions = [action(item["ref"], "reconcile_unknown_delivery", f"{path}reconcile-deliveries/", method="POST", count=3)]
            self._send(200, envelope({"kind": "announcement_detail", "announcement": item}, actions=actions))
            return
        if path == "/api/v1/backstage/marketing/v2/history/":
            if scenario == "history-outage":
                self._send(503, {"detail": "Auditoria indisponível.", "request_id": REQUEST_REF})
                return
            delivery = "succeeded"
            if scenario == "history-partial":
                delivery = "completed_with_failures"
            elif scenario == "history-unknown":
                delivery = "unknown"
            items = [] if scenario == "history-empty" else [v2_announcement(41, delivery=delivery)]
            if scenario == "history-pagination":
                start = 26 if query.get("cursor") else 1
                end = 28 if query.get("cursor") else 26
                items = [v2_announcement(pk) for pk in range(start, end)]
            self._send(200, envelope({
                "kind": "history",
                "items": items,
                "page": {
                    "as_of": FIXED_NOW,
                    "limit": 25,
                    "has_more": scenario == "history-pagination" and not query.get("cursor"),
                    "next_cursor": "visual-next" if scenario == "history-pagination" and not query.get("cursor") else "",
                },
            }))
            return
        if path == "/api/v1/backstage/eventstream/user/":
            self._send(503, "", content_type="text/event-stream")
            return
        self._send(404, {"detail": f"Fixture visual ausente para {path}", "request_id": REQUEST_REF})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        scenario = self._scenario()
        body = self._body()
        if path == "/api/v1/backstage/operator/login/":
            if scenario == "login-rate-limited":
                self._send(429, {"detail": "Muitas tentativas. Aguarde um minuto e tente novamente."}, headers={"Retry-After": "60"})
            elif scenario == "login-anonymous":
                self._send(
                    200,
                    {"detail": "Entrada sintética concluída."},
                    headers={"Set-Cookie": "visual_scenario=board-normal; Path=/; SameSite=Lax"},
                )
            else:
                self._send(403, {"detail": "Usuário ou senha incorretos."})
            return
        if path == "/api/v1/backstage/marketing/audience/count/":
            if scenario == "fire-degraded":
                self._send(503, {"detail": "Contagem indisponível."})
                return
            if scenario == "fire-loading":
                time.sleep(0.8)
            total = 0 if scenario == "fire-zero" else 1_999 if scenario == "fire-large" else 48
            self._send(200, {
                "total": total,
                "match": "any",
                "match_label": "Somando as regras",
                "parts": [{"label": "Clientes da casa", "count": total}],
                "vip_count": 0,
                "empty_selection": False,
                "alerts_pending": -1,
                "alerts_notified": -1,
                "excluded_by_reason": {},
                "can_approve": True,
                "blocked_reason": "",
                "degraded_sources": [],
            })
            return
        if path == "/api/v1/backstage/marketing/preview/":
            platforms = [str(value) for value in body.get("platforms", [])]
            source_body = str(body.get("body") or "")
            platform_content = body.get("platform_content", {})
            if not isinstance(platform_content, dict):
                platform_content = {}
            # Prévia da REVISÃO (#1157): o servidor lê o anúncio gravado e aplica as
            # edições do card; o corpo não carrega mais `platform_content`.
            if body.get("announcement"):
                stored = (
                    all_formats_announcement()
                    if scenario == "board-all-formats"
                    else legacy_announcement(int(body["announcement"]))
                )
                platform_content = {
                    key: dict(value) for key, value in stored["platform_content"].items()
                }
                google = body.get("google_business")
                if isinstance(google, dict):
                    platform_content["google_business"] = {
                        **{
                            key: value
                            for key, value in platform_content.get("google_business", {}).items()
                            if key == "image_url"
                        },
                        **{key: value for key, value in google.items() if value},
                    }
            previews = {}
            for platform in platforms:
                rendered = source_body.replace("{{ product_name }}", "Pão artesanal")
                variant = platform_content.get(platform, {})
                if not isinstance(variant, dict):
                    variant = {}
                publication_format = str(variant.get("publication_format") or "")
                previews[platform] = {
                    "artifact": {
                        "platform": platform,
                        "body": rendered,
                        "hashtags": ["padaria", "fornada"],
                        "link": "/produtos/pao-artesanal/",
                        "image_url": str(
                            variant.get("image_url")
                            or (
                                VISUAL_STORY_IMAGE
                                if platform == "instagram"
                                and publication_format == "story"
                                else ""
                            )
                        ),
                        "provider_fields": {
                            key: value
                            for key, value in variant.items()
                            if key != "image_url"
                        },
                        "content_version": 1,
                        "facts_as_of": FIXED_NOW,
                        "facts_hash": "facts-visual-mkt046",
                    },
                    "artifact_hash": ("c" if platform == "instagram" else "d") * 64,
                }
            self._send(200, {
                "sku": "PAO-VISUAL-001",
                "sample": True,
                "product_name": "Pão artesanal",
                "fields": {"product_name": "Pão artesanal"},
                "ai_writes": False,
                "facts": {
                    "schema_version": 1,
                    "as_of": FIXED_NOW,
                    "fresh_until": "2026-09-10T10:35:00-03:00",
                    "source_hash": "source-visual-mkt046",
                    "sku": "PAO-VISUAL-001",
                    "promotion_ref": "",
                    "referenced_variables": ["product_name"],
                    "variables": {"product_name": "Pão artesanal"},
                    "product": {},
                    "price": {},
                    "availability": {},
                    "promotion": {},
                    "link": {},
                },
                "previews": previews,
            })
            return
        if re.fullmatch(r"/api/v1/backstage/marketing/rules/\d+/fire/", path):
            if scenario == "fire-throttled":
                self._send(429, {
                    "code": "throttled",
                    "detail": "Muitas tentativas em pouco tempo. Aguarde antes de tentar novamente.",
                    "retry_after_seconds": 1200,
                }, headers={"Retry-After": "1200"})
                return
            if not body.get("confirmation_token"):
                count = 1_999 if scenario == "fire-large" else 48
                # Disparar não publica e não envia: o servidor emite o token para
                # congelar versão, permissão e público, e declara `none` — nenhuma
                # cerimônia humana. O navegador consome o token na sequência, sem
                # abrir caixa. Ver ADR-031.
                self._send(428, {
                    "code": "confirmation_required",
                    "detail": "Confirme o público antes de criar o anúncio.",
                    "confirmation": {
                        "token": "visual-fire-confirmation-token",
                        "ref": "visual-fire-confirmation-ref",
                        "expires_at": _anda("2026-09-10T10:35:00-03:00"),
                        "mode": "none",
                        "step_up": "none",
                        "dual_control": False,
                        "typed_phrase": "",
                        "consequence": "creates_review_announcement",
                        "resource_ref": "campaign:1",
                        "base_version": 1,
                        "audience_count": count,
                        "platforms": ["instagram", "whatsapp"],
                        "scheduled_for": None,
                    },
                })
                return
            if scenario == "fire-conflict":
                self._send(409, {
                    "code": "version_conflict",
                    "detail": "A campanha mudou enquanto você conferia o público.",
                    "current_version": 2,
                    "receipt_ref": "visual-fire-conflict-receipt",
                })
                return
            self._send(200, {
                "ok": True,
                "replayed": False,
                "receipt": {
                    "ref": "visual-fire-receipt-20260910",
                    "kind": "fire",
                    "state": "completed",
                    "base_version": 1,
                    "resulting_version": 2,
                    "resource_ref": "campaign:1",
                    "outcome": {
                        "announcement_ref": "announcement:77",
                        "audience_count": 48,
                        "snapshot_ref": "visual-audience-snapshot",
                        "status": "pending_review",
                    },
                    "created_at": FIXED_NOW,
                    "completed_at": FIXED_NOW,
                },
                "announcement": legacy_announcement(77),
            })
            return
        if path == "/api/v1/backstage/marketing/security/step-up/":
            self._send(200, {"ok": True, "step_up": {"level": "password"}})
            return
        if re.fullmatch(r"/api/v1/backstage/marketing/announcements/\d+/approve/", path) and scenario == "seal-dual":
            # V6-MKT: acima do limiar, o selo pede a segunda pessoa por push; sem digital
            # cadastrada neste navegador, a frase e a senha seguem como caminho.
            self._send(428, {
                "code": "confirmation_required",
                "detail": "Confirme a consequência antes de publicar.",
                "confirmation": {
                    "token": "visual-confirmation-token",
                    "ref": "00000000-0000-4000-8000-000000000041",
                    "expires_at": _anda("2026-09-10T10:35:00-03:00"),
                    "mode": "typed",
                    "step_up": "password",
                    "dual_control": True,
                    "dual_control_threshold": 500,
                    "device_available": False,
                    "typed_phrase": "ENVIAR 642",
                    "consequence": "publishes_now_to_eligible_audience",
                    "resource_ref": "announcement:41",
                    "base_version": 3,
                    "audience_count": 642,
                    "platforms": ["instagram", "whatsapp"],
                    "scheduled_for": None,
                },
            })
            return
        if re.fullmatch(r"/api/v1/backstage/marketing/announcements/\d+/approve/", path):
            self._send(428, {
                "code": "confirmation_required",
                "detail": "Confirme a consequência antes de publicar.",
                "confirmation": {
                    "token": "visual-confirmation-token",
                    "ref": "visual-confirmation-ref",
                    "expires_at": _anda("2026-09-10T10:35:00-03:00"),
                    "mode": "summary",
                    "step_up": "none",
                    "dual_control": False,
                    "typed_phrase": "",
                    "consequence": "Disparar agora para 12 pessoas elegíveis.",
                    "resource_ref": "announcement:41",
                    "base_version": 3,
                    "audience_count": 12,
                    "platforms": ["instagram", "whatsapp"],
                    "scheduled_for": None,
                },
            })
            return
        if path == "/api/v1/backstage/marketing/whatsapp-template/":
            if scenario == "platforms-conflict":
                self._send(409, {
                    "code": "version_conflict",
                    "detail": "A configuração mudou em outra sessão. A lista atual foi recarregada.",
                    "current_version": 3,
                })
                return
            self._send(200, {
                "ok": True,
                "replayed": False,
                "receipt": {"ref": "visual-platform-receipt", "resulting_version": 3},
            })
            return
        if path.endswith("/seen/") or path.endswith("/acknowledge/"):
            self._send(200, {"ok": True})
            return
        if path.endswith("/test/"):
            self._send(200, {
                "ok": True,
                "receipt_ref": "visual-test-receipt",
                "state": "accepted_unconfirmed",
                "sandbox": True,
                "max_targets": 1,
                "replayed": False,
                "detail": "Aceito pelo simulador local; ainda sem confirmação de entrega.",
                "fields": {"produto": "Pão visual"},
            })
            return
        self._send(404, {"detail": f"Fixture visual POST ausente para {path}", "request_id": REQUEST_REF})

    def do_PATCH(self) -> None:
        path = urlparse(self.path).path
        body = self._body()
        if re.fullmatch(r"/api/v1/backstage/marketing/rules/\d+/", path):
            if body.get("base_updated_at") != campaign(1)["updated_at"]:
                self._send(422, {
                    "code": "invalid_base_version",
                    "detail": "A versão de leitura é obrigatória.",
                })
                return
            self._send(409, {
                "code": "version_conflict",
                "detail": "A campanha mudou em outra sessão.",
                "current": campaign(1),
            })
            return
        self._send(404, {"detail": f"Fixture visual PATCH ausente para {path}", "request_id": REQUEST_REF})


def main() -> None:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 9011
    server = QuietServer(("127.0.0.1", port), Handler)
    print(f"marketing visual mock listening on {port}", flush=True)
    # ⚠️ A matriz visual crava a hora da PÁGINA em VISUAL_NOW e conta com o backend
    # declarando o MESMO instante em FIXED_NOW — o aviso de throttle desenha hora de
    # parede DENTRO da imagem. Com o relógio vivo os dois discordam e retratos
    # reprovam sem que o diff tenha nada a ver. Quem ligou tem que ver isto.
    if _DESLOCAMENTO is not None:
        print(
            "⚠️  relógio VIVO (MARKETING_MOCK_LIVE_CLOCK=1): serve para o preview local. "
            "NÃO rode a matriz visual contra este processo — ela espera o relógio fixo.",
            flush=True,
        )
    server.serve_forever()


if __name__ == "__main__":
    main()
