"""FOMO badges — urgência real derivada da operação da padaria.

Cada badge nasce de um fato verificável (estoque restante, fornada que acabou de
sair, lote de ontem, promoção com prazo). Urgência inventada destrói confiança:
se o dado não sustenta o badge, o badge não existe.

Puro e testável: recebe dicts já resolvidos pelo chamador (``api/fomo.py``),
não toca banco, não tem side effect. O relógio entra por ``now`` para o teste
não depender do horário da máquina.

Mecânicas cobertas (FOMO-MARKETING-SPECS §1): F1 (últimas unidades),
F5 (saiu do forno), F13 (promoção expirando), F16 (quanta
gente quer) e F17 (quantos saíram hoje).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from django.utils import timezone

# Quantos badges cabem num card sem virar poluição visual.
MAX_BADGES = 2

# "Saiu do forno" é efêmero por definição: passa de uma hora, não é mais notícia.
FRESH_WINDOW_MINUTES = 60

# Promoção só vira contagem regressiva quando o prazo aperta.
PROMO_COUNTDOWN_HOURS = 4

# Prova social precisa de massa para ser prova. Uma pessoa querendo, ou uma
# unidade vendida, não diz nada sobre o produto: diz sobre o acaso.
MIN_DEMAND = 2
MIN_SOLD_TODAY = 3

# Prioridade: 1 = mais urgente. Empate mantém a ordem de derivação.
PRIORITY_FRESH = 1
PRIORITY_LOW_STOCK = 1
PRIORITY_DEMAND = 2
PRIORITY_PROMO = 3
PRIORITY_SOLD_TODAY = 4


@dataclass(frozen=True)
class FomoBadge:
    """Um badge de urgência pronto para exibição.

    ``expires_at`` é ISO-8601 (ou ``None`` quando o badge não caduca sozinho):
    o cliente pode sumir com o badge sem refetch quando o prazo passa.
    """

    type: str
    label: str
    priority: int
    expires_at: str | None = None
    meta: dict = field(default_factory=dict)


def badges_for_product(
    sku: str,
    *,
    availability: dict | None = None,
    production: dict | None = None,
    promotions: list | tuple = (),
    social_proof: dict | None = None,
    low_stock_threshold: int = 0,
    now: datetime | None = None,
) -> tuple[FomoBadge, ...]:
    """Derivar os badges FOMO de um produto.

    Args:
        sku: SKU do produto (entra no ``meta`` para o cliente correlacionar).
        availability: estado de estoque — ``available_qty``. A Hora da Xepa não
            vira selo aqui: ela vale só no balcão (decisão do dono, 14/10/2026).
        production: última fornada concluída — ``finished_at`` (datetime ou ISO)
            e, opcionalmente, ``quantity``. ``None`` quando não houve fornada.
        promotions: promoções ativas do SKU, cada uma com ``valid_until`` e ``name``.
        social_proof: prova social do dia — ``demand_count`` e ``sold_today``.
        low_stock_threshold: o limiar de "acabando" do SKU, em unidades (a % do
            SKU sobre o dia dele, #3376); ``0`` = nunca.
        now: relógio injetável (default: agora, timezone-aware).

    Returns:
        Até ``MAX_BADGES`` badges, do mais urgente para o menos.
    """
    now = now or timezone.now()
    availability = availability or {}
    social_proof = social_proof or {}

    badges: list[FomoBadge] = []
    badges.extend(_fresh(sku, production, now))
    badges.extend(_low_stock(sku, availability, low_stock_threshold))
    badges.extend(_demand(sku, availability, social_proof))
    badges.extend(_promo_countdown(sku, promotions, now))
    badges.extend(_sold_today(sku, social_proof))

    ordered = sorted(badges, key=lambda badge: badge.priority)
    return tuple(ordered[:MAX_BADGES])


def showcase_badges(
    sku: str,
    *,
    available_qty,
    finished_at,
    promotions,
    sku_collections,
    low_stock_threshold,
    ready_now: bool = True,
    now: datetime | None = None,
) -> tuple[FomoBadge, ...]:
    """Os selos do card do cardápio e da página do produto (#2807), de fatos em lote.

    A mesma derivação de ``badges_for_product``, sem prova social (que custa duas
    queries por SKU e só fala de produto esgotado). As promoções chegam já
    carregadas para o cardápio inteiro e são filtradas aqui, em memória, pela régua
    da vitrine: só a que vale para qualquer visitante vira contagem regressiva.

    ``ready_now``: o produto se compra agora (disponível ou acabando). Fornada pronta
    e últimas unidades só valem assim: "Fornada pronta há 12 min" ao lado de
    "Encomendar para amanhã" (a fornada que já acabou) é promessa que a loja não
    cumpre hoje.
    """
    from shopman.shop.policies.promotion import PromotionContext, promotion_matches

    showcase = PromotionContext(sku=sku, sku_collections=tuple(sku_collections or ()), promise_to_any_visitor=True)
    return badges_for_product(
        sku,
        availability={"available_qty": (available_qty or 0) if ready_now else 0},
        production={"finished_at": finished_at} if finished_at and ready_now else None,
        promotions=[
            {"name": promo.name, "valid_until": promo.valid_until}
            for promo in promotions or ()
            if promotion_matches(promo, showcase)
        ],
        low_stock_threshold=low_stock_threshold,
        now=now,
    )


# ── Mecânicas ────────────────────────────────────────────────────────


def _low_stock(sku: str, availability: dict, threshold: int) -> list[FomoBadge]:
    """F1 — "Últimas X unidades". Só entre 1 e o limiar do SKU.

    Esgotado não gera badge: o card já vira "Esgotado" + "Me avise".
    """
    available = _int(availability.get("available_qty"))
    threshold = _int(threshold)
    if not (0 < available <= threshold):
        return []
    label = "Última unidade" if available == 1 else f"Últimas {available} unidades"
    return [
        FomoBadge(
            type="low_stock",
            label=label,
            priority=PRIORITY_LOW_STOCK,
            meta={"sku": sku, "available": available, "threshold": threshold},
        )
    ]


def _fresh(sku: str, production: dict | None, now: datetime) -> list[FomoBadge]:
    """F5 — "Fornada pronta há X min", válido por ``FRESH_WINDOW_MINUTES``.

    "Fornada pronta", e não "ficou pronto": o selo vale para qualquer produto, e o
    nome dele pode ser feminino. A casa diz "ficar pronto", nunca "sair do forno".
    """
    if not production:
        return []
    finished_at = _parse_dt(production.get("finished_at"))
    if finished_at is None or finished_at > now:
        return []

    minutes_ago = int((now - finished_at).total_seconds() // 60)
    if minutes_ago > FRESH_WINDOW_MINUTES:
        return []

    label = "Fornada pronta agora" if minutes_ago < 1 else f"Fornada pronta há {minutes_ago} min"
    expires_at = finished_at + timedelta(minutes=FRESH_WINDOW_MINUTES)
    return [
        FomoBadge(
            type="fresh",
            label=label,
            priority=PRIORITY_FRESH,
            expires_at=expires_at.isoformat(),
            meta={
                "sku": sku,
                "minutes_ago": minutes_ago,
                "finished_at": finished_at.isoformat(),
            },
        )
    ]


def _demand(sku: str, availability: dict, social_proof: dict) -> list[FomoBadge]:
    """F16 — "X pessoas querem", só quando o produto está esgotado.

    Com estoque na prateleira, o número seria ruído: quem quer, compra. Sem
    estoque, ele vira o argumento do "Me avise" (a fila já existe, entre nela)
    e informa a produção sem prometer fornada que talvez não venha.
    """
    if _int(availability.get("available_qty")) > 0:
        return []
    count = _int(social_proof.get("demand_count"))
    if count < MIN_DEMAND:
        return []
    return [
        FomoBadge(
            type="demand",
            label=f"{count} pessoas querem",
            priority=PRIORITY_DEMAND,
            meta={"sku": sku, "count": count},
        )
    ]


def _sold_today(sku: str, social_proof: dict) -> list[FomoBadge]:
    """F17 — "X vendidos hoje". Prova social pura, sem urgência embutida.

    Prioridade mais baixa de todas de propósito: é o badge que cede a vez
    quando existe qualquer escassez ou frescor real para contar.
    """
    count = _int(social_proof.get("sold_today"))
    if count < MIN_SOLD_TODAY:
        return []
    return [
        FomoBadge(
            type="sold_today",
            label=f"{count} vendidos hoje",
            priority=PRIORITY_SOLD_TODAY,
            meta={"sku": sku, "count": count},
        )
    ]


def _promo_countdown(sku: str, promotions, now: datetime) -> list[FomoBadge]:
    """F13 — contagem regressiva quando faltam poucas horas para a promoção fechar."""
    badges: list[FomoBadge] = []
    for promo in promotions or ():
        valid_until = _parse_dt((promo or {}).get("valid_until"))
        if valid_until is None or valid_until <= now:
            continue
        hours_left = int((valid_until - now).total_seconds() // 3600)
        if hours_left > PROMO_COUNTDOWN_HOURS:
            continue
        label = (
            "Promoção acaba em menos de 1h"
            if hours_left < 1
            else f"Promoção acaba em {hours_left}h"
        )
        badges.append(
            FomoBadge(
                type="promo_countdown",
                label=label,
                priority=PRIORITY_PROMO,
                expires_at=valid_until.isoformat(),
                meta={"sku": sku, "hours_left": hours_left, "name": promo.get("name", "")},
            )
        )
    return badges


# ── Helpers ──────────────────────────────────────────────────────────


def _int(value, *, default: int = 0) -> int:
    """Coerção tolerante: Decimal, str e None chegam aqui vindos do estoque."""
    if value is None or value == "":
        return default
    try:
        return int(float(value))
    except (TypeError, ValueError):  # silêncio-deliberado: coerção tolerante, valor ilegível do estoque vale o padrão
        return default


def _parse_dt(value) -> datetime | None:
    """Aceitar datetime ou ISO-8601 e devolver sempre timezone-aware."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:  # silêncio-deliberado: data ilegível vale como sem data, e o selo não sai
            return None
    if timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed, timezone.get_current_timezone())
    return parsed
