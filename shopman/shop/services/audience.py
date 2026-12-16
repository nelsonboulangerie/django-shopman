"""AudienceResolver — quem merece saber, e antes de quem.

Cruza um evento operacional (fornada, reposição) com o que já sabemos do
cliente para achar a audiência quente de um SKU: quem favoritou, quem pediu
para ser avisado, quem compra sempre. Nunca a lista toda.

Três invariantes:

1. **Consentimento é lei, e tem um dono só.** Sem ``CommunicationConsent`` com
   status ``opted_in`` no canal de entrega, ninguém recebe. Sem exceção (LGPD e,
   antes disso, confiança). A única porta lateral é a assinatura de alerta por
   SKU, que já É um consentimento explícito daquele produto.

   O dono é o ``CommunicationConsent`` do guestman — o mesmo registro que o
   cliente escreve ao mexer nos canais na tela da conta, e que carrega base
   legal, IP e data de revogação. Consultado pela API pública
   (``ConsentService``), nunca por model interno de contrib.
2. **Um destinatário por telefone.** As três regras se sobrepõem muito; o
   telefone normalizado é a chave de dedupe, então ninguém recebe em dobro.
3. **Sem prova de maioridade não há marketing direto.** Vale a declaração
   feita ao ENTRAR na loja (``Customer.metadata.adult_declaration``, carimbada
   em toda autenticação), a data de nascimento que comprove 18+ ou o aceite
   específico do “Avise-me”. Sem nenhuma delas falha fechado; data que prova
   menor vence qualquer declaração; consentimento de canal sozinho não
   substitui a prova de maioridade.
4. **VIP primeiro é vantagem, não exclusão.** O atraso do grupo geral é uma
   janela de privilégio, e todo mundo acaba recebendo.

O envio sai em **ondas** (``AudienceResult.waves()``): o VIP abre, o geral vem
depois do atraso configurado, e quem tem hora habitual conhecida
(``CustomerInsight.preferred_hour``) pode ser adiado até ela — nunca além da
janela da regra, porque fornada quente não espera o dia inteiro.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.conf import settings
from django.utils import timezone
from shopman.utils.phone import normalize_phone

from shopman.shop.services.marketing_age import is_known_minor, is_proved_adult

logger = logging.getLogger(__name__)

#: Canal de entrega cujo consentimento é exigido. A audiência existe para ser
#: alcançada, e hoje o alcance é a onda de WhatsApp (``handlers.campaign._send_to``).
#: Consentir WhatsApp não é consentir SMS: quando outro canal de entrega entrar,
#: ele passa a exigir o consentimento do próprio canal, não deste.
DELIVERY_CONSENT_CHANNEL = "whatsapp"
AUDIENCE_DB_ITERATOR_CHUNK_SIZE = 1_000
AUDIENCE_LOOKUP_BATCH_SIZE = 20_000
POSTGRES_JSON_SKU_FILTER_LIMIT = 50
_E164_PHONE_RE = re.compile(r"^\+[1-9][0-9]{9,14}$")

#: RFM + tier que valem tratamento VIP (mesma régua do ``CustomerInsight.is_vip``).
VIP_RFM_SEGMENTS = ("champion", "loyal_customer")
VIP_LOYALTY_TIERS = ("gold", "platinum")

#: Como as regras se combinam. ``any`` = união (somar regra ALARGA o alcance);
#: ``all`` = interseção (somar regra ESTREITA).
#:
#: A união era o único comportamento, e ela não consegue dizer "leais QUE são atacado":
#: pedir as duas coisas devolvia a soma das duas, 5 pessoas em vez de 2. Recorte é
#: exatamente o que faz uma campanha valer a pena, então faltava o essencial.
#:
#: É um interruptor, não uma árvore booleana: continua sem AND/OR aninhado e sem
#: construtor de expressão (ADR-020 §7). Quem precisar de árvore está construindo um CDP,
#: e a resposta continua sendo não.
MATCH_ANY = "any"
MATCH_ALL = "all"
MATCH_MODES = (MATCH_ANY, MATCH_ALL)
RULE_KEYS = frozenset({
    "alerts",
    "birthday_today",
    "bought_collections",
    "bought_skus",
    "bought_within_days",
    "churn_risk_min",
    "customer_refs",
    "favorites",
    "match",
    "preferred_hour_window_hours",
    "price_tiers",
    "rfm_segments",
    "tags",
    "vip_first_minutes",
})
# Customer refs identify cohort members and never belong in a browser Projection.
# Existing server-side rows retain them during a patch, but the CRUD API cannot
# create or replace that private selector.
PUBLIC_RULE_KEYS = RULE_KEYS - {"customer_refs"}
#: Regras que o resolvedor lê com ``int()``. Valor que não converte ("sete") derrubava
#: contagem, disparo, aprovação e o anúncio do evento com ``ValueError`` cru — e a
#: regra já estava SALVA, então todo caminho estourava até alguém editar a campanha.
#: A porta de entrada (CRUD) recusa antes de salvar; o resolvedor recusa de novo,
#: gritando no dialeto do contrato, porque linha antiga ou escrita por fora existe.
INTEGER_RULE_KEYS = ("bought_within_days", "vip_first_minutes", "preferred_hour_window_hours")
AUDIENCE_POLICY_VERSION = "marketing-audience-v1"
AUDIENCE_PREVIEW_TTL = timedelta(minutes=15)


def invalid_integer_rules(rules: dict | None) -> list[str]:
    """Chaves de ``INTEGER_RULE_KEYS`` cujo valor ``int()`` não converte.

    Mesma régua que o resolvedor sempre aplicou (``int(valor or 0)``): ausente,
    ``None``, vazio e zero valem 0; inteiro, float e string numérica convertem.
    Só o que estourava vira recusa — regra válida continua com a mesma semântica.
    """
    rules = rules if isinstance(rules, dict) else {}
    invalid: list[str] = []
    for key in INTEGER_RULE_KEYS:
        try:
            int(rules.get(key) or 0)
        except (TypeError, ValueError):
            invalid.append(key)
    return invalid


def _require_integer_rules(rules: dict) -> None:
    from shopman.shop.services.marketing_contracts import MarketingContractError

    invalid = invalid_integer_rules(rules)
    if invalid:
        raise MarketingContractError(
            code="invalid_audience_rules",
            detail="O público tem um valor que não é número inteiro.",
            field_errors={"audience_rules": tuple(invalid)},
        )


class AudienceSourceUnavailable(RuntimeError):
    """A required source failed; callers must not present the result as zero."""

    def __init__(self, source: str):
        self.source = source
        super().__init__(source)


@dataclass(frozen=True, slots=True)
class Recipient:
    """Um destinatário resolvido. ``phone`` é a identidade (e a chave de dedupe)."""

    phone: str
    customer_ref: str = ""
    #: UUID do cliente, quando conhecido. É o que o `AccessLink` exige para cunhar um link
    #: pessoal (`customer_id`), e vem de graça: quem resolve o destinatário já carregou o
    #: `Customer`. Vazio para assinante ANÔNIMO de alerta (só telefone) — e esse é o caso
    #: que legitimamente recebe link sem identidade, porque não há identidade a pôr nele.
    customer_uuid: str = ""
    #: Primeiro nome, para o template poder cumprimentar. Vazio quando o
    #: destinatário veio de assinatura anônima (só telefone) — é por isso que o
    #: template de alerta NÃO tem variável de nome: a Meta exige toda variável
    #: preenchida, e "Olá, !" seria pior do que não cumprimentar.
    first_name: str = ""
    reasons: frozenset = frozenset()  # favorites | alerts | bought
    is_vip: bool = False
    #: Data conhecida prova idade inferior a 18 anos. Nunca sai no summary/browser.
    is_known_minor: bool = False
    #: Prova de maioridade: declaração feita ao entrar na loja, data de
    #: nascimento adulta ou declaração específica do alerta.
    has_adult_declaration: bool = False
    #: Hora habitual de compra (0-23), de ``CustomerInsight.preferred_hour``.
    #: ``None`` para quem ainda não tem padrão — esse recebe na hora.
    preferred_hour: int | None = None
    #: Safe late-binding pointer for an anonymous/known stock-alert subscription.
    source_subscription_ref: str = ""


@dataclass(frozen=True)
class Wave:
    """Uma leva de envio: quem recebe, e daqui a quantos minutos.

    ``key`` é o identificador estável que viaja na Directive. O handler de
    despacho volta com ele em ``select_wave`` para reconstruir a lista, porque
    entre a criação do post e o envio a audiência muda.
    """

    key: str
    recipients: tuple[Recipient, ...] = ()
    delay_minutes: int = 0


@dataclass(frozen=True)
class AudienceResult:
    """Audiência resolvida, já dividida em ondas."""

    general: tuple[Recipient, ...] = ()
    vip: tuple[Recipient, ...] = ()
    vip_delay_minutes: int = 0
    preferred_hour_window_hours: int = 0
    counts: dict = field(default_factory=dict)
    #: Como as regras foram combinadas (``any`` união, ``all`` interseção). Viaja no
    #: resumo porque um "2 destinatários" sem isto é indecifrável depois: o gestor não
    #: tem como saber se a lista era pequena ou se ele mesmo a estreitou.
    match: str = MATCH_ANY
    excluded_by_reason: dict[str, int] = field(default_factory=dict)
    deduplicated_count: int = 0
    degraded_sources: tuple[str, ...] = ()
    calculated_at: datetime | None = None
    expires_at: datetime | None = None
    policy_version: str = AUDIENCE_POLICY_VERSION
    cohort_hash: str = ""

    @property
    def total(self) -> int:
        return len(self.general) + len(self.vip)

    def all_recipients(self) -> tuple[Recipient, ...]:
        return tuple(self.vip) + tuple(self.general)

    def waves(self, *, now=None) -> tuple[Wave, ...]:
        """Planejar as levas de envio. Determinístico para um dado ``now``.

        Duas dimensões se combinam: o grupo (VIP abre, geral espera
        ``vip_delay_minutes``) e a hora habitual de cada pessoa. Quem não tem
        hora habitual utilizável fica na leva-base do seu grupo; quem tem sai
        numa leva própria daquela hora.

        A **estrutura** das ondas vem da config; a **participação**, da
        resolução no envio. Por isso a onda-base de cada grupo sai sempre,
        mesmo vazia agora: entre este planejamento e o disparo a fila do "me
        avise" cresce, e um VIP que só se qualifica depois ainda encontra a
        onda VIP esperando por ele. Colapsar o split porque a lista está vazia
        neste instante jogaria fora justamente o privilégio que a regra pede.

        Só as ondas de hora habitual dependem de gente existir, porque elas
        nascem das pessoas que já estão na lista.
        """
        now = now or timezone.localtime()
        groups = (
            [("vip", self.vip, 0), ("general", self.general, self.vip_delay_minutes)]
            if self.vip_delay_minutes > 0
            else [("all", self.all_recipients(), 0)]
        )

        waves: list[Wave] = []
        for name, recipients, base_delay in groups:
            # A chave None (onda-base) existe sempre; as de hora, só com gente.
            buckets: dict[int | None, list[Recipient]] = {None: []}
            for recipient in recipients:
                deferral = _defer_minutes(
                    recipient.preferred_hour,
                    now=now,
                    window_hours=self.preferred_hour_window_hours,
                )
                # A hora habitual só adia; nunca antecipa o que o grupo já deve.
                key = recipient.preferred_hour if deferral > base_delay else None
                buckets.setdefault(key, []).append(recipient)

            for hour, members in sorted(buckets.items(), key=lambda kv: (kv[0] is not None, kv[0])):
                if hour is None:
                    waves.append(Wave(key=name, recipients=tuple(members), delay_minutes=base_delay))
                    continue
                if not members:
                    continue
                delay = _defer_minutes(
                    hour, now=now, window_hours=self.preferred_hour_window_hours
                )
                waves.append(
                    Wave(key=f"{name}@{hour}", recipients=tuple(members), delay_minutes=delay)
                )
        return tuple(waves)

    def summary(self) -> dict:
        """Resumo persistível em ``Announcement.audience`` (só números, sem PII).

        ⚠️ As contagens por regra são de ANTES da combinação: elas dizem quanta gente
        cada regra achou por si. Com ``match="all"``, o ``total`` é menor que qualquer
        uma delas, e é assim que se lê o recorte — "leais 5, atacado 2, total 2" conta a
        história inteira num relance.
        """
        return {
            **self.counts,
            "eligible_count": self.total,
            "excluded_by_reason": dict(self.excluded_by_reason),
            "deduplicated_count": self.deduplicated_count,
            "degraded_sources": list(self.degraded_sources),
            "calculated_at": self.calculated_at.isoformat() if self.calculated_at else None,
            "expires_at": self.expires_at.isoformat() if self.expires_at else None,
            "policy_version": self.policy_version,
            "cohort_hash": self.cohort_hash,
            "match": self.match,
            "vip_count": len(self.vip),
            "general_count": len(self.general),
            "vip_delay_minutes": self.vip_delay_minutes,
            "wave_count": len(self.waves()),
            "total": self.total,
        }


def resolve(
    rules: dict | None = None,
    *,
    sku: str = "",
    now: datetime | None = None,
    campaign_id: int | None = None,
    announcement=None,
) -> AudienceResult:
    """Resolver a audiência segundo as regras da Campaign.

    ``sku`` é OPCIONAL porque campanha manual não tem evento nem SKU: o gestor decide
    agora e escolhe para quem. As regras que dependem do evento (``favorites``,
    ``alerts``, ``bought_within_days`` sem SKU escolhido) simplesmente não resolvem
    ninguém sem ele, e isso é resposta normal — não erro.

    Args:
        rules: ``Campaign.audience_rules``. Vocabulário FECHADO e PLANO:

            Por evento (exigem ``sku``): ``favorites`` (bool), ``alerts`` (bool),
            ``bought_within_days`` (int).

            Escolhidos pelo gestor: ``customer_refs``, ``price_tiers``, ``tags``,
            ``rfm_segments``,
            ``churn_risk_min``, ``bought_skus``/``bought_collections`` (com
            ``bought_within_days``), ``birthday_today``.

            Combinação: ``match`` — ``any`` (união, padrão) ou ``all`` (interseção).

            Entrega: ``vip_first_minutes``, ``preferred_hour_window_hours``.
        sku: SKU do evento, quando houver.
        campaign_id: a campanha que vai enviar. Campanha EXCLUSIVA de grupo
            (``services/campaign_exclusivity``) só alcança membros dos grupos que a
            declaram, qualquer que seja o público das regras; quem fica de fora conta em
            ``excluded_by_reason["outside_exclusive_groups"]``. Sem campanha (contagem
            avulsa) nada é restringido.
        announcement: o anúncio que vai enviar (aprovação, planejamento e ondas). A
            exclusividade é a dele (``campaign_exclusivity.for_announcement``): a da
            campanha viva ou, se a campanha foi apagada, a que o anúncio HERDOU dela.
            Anúncio de campanha exclusiva apagada nunca vira envio para todos.

    Returns:
        ``AudienceResult`` vazio quando nenhuma regra está ligada ou ninguém passa no
        consentimento. Audiência vazia é resposta normal, não erro.

    Raises:
        MarketingContractError: ``invalid_audience_rules`` quando uma regra inteira
        (``INTEGER_RULE_KEYS``) guarda valor que não converte. Regra salva quebrada
        é defeito de configuração, não audiência vazia — e nunca ``ValueError`` cru.
    """
    started_at = time.perf_counter()
    rules = rules or {}
    _require_integer_rules(rules)
    calculated_at = now or timezone.now()
    by_phone: dict[str, Recipient] = {}
    counts: dict[str, int] = {}
    degraded: set[str] = set()
    deduplicated_count = 0
    invalid_contact_count = 0
    #: Os motivos que REALMENTE rodaram. É por eles que a interseção se define, não pelas
    #: chaves pedidas: regra ligada que não pôde rodar (``favorites`` sem SKU) não vira
    #: exigência, senão o disparo manual de uma campanha de evento zeraria calado.
    applied: list[str] = []

    def apply(loader, *, reason: str, count_key: str, source: str) -> None:
        nonlocal deduplicated_count, invalid_contact_count
        try:
            found = loader()
        except AudienceSourceUnavailable as exc:
            logger.warning("audience.source_degraded source=%s", exc.source, exc_info=True)
            degraded.add(exc.source)
            counts[count_key] = 0
            applied.append(reason)
            return
        except Exception:
            logger.warning("audience.source_degraded source=%s", source, exc_info=True)
            degraded.add(source)
            counts[count_key] = 0
            applied.append(reason)
            return
        counts[count_key] = len(found)
        applied.append(reason)
        duplicates, invalid = _merge(by_phone, found, reason=reason)
        deduplicated_count += duplicates
        invalid_contact_count += invalid

    if sku and rules.get("favorites"):
        apply(lambda: _favorites(sku), reason="favorites", count_key="favorites_count", source="favorites")

    if sku and rules.get("alerts"):
        apply(lambda: _pending_alerts(sku), reason="alerts", count_key="alerts_count", source="stock_alerts")
        # Fica ao lado do ``alerts_count`` sempre que a regra roda, porque é o
        # que faz o ZERO dizer o que é. "Ninguém para avisar" tem duas causas
        # que a tela mostrava igual: ninguém pediu, ou pediram e a fila já foi
        # servida (assinatura consumida por uma chegada de estoque, por
        # exemplo). Sem este número o gestor precisa do banco para entender.
        counts["alerts_notified_count"] = _notified_alerts_count(sku)

    days = int(rules.get("bought_within_days") or 0)
    if sku and days > 0:
        apply(lambda: _bought_within_days(sku, days), reason="bought", count_key="bought_count", source="customer_insights")

    # ── Públicos escolhidos pelo gestor ──────────────────────────────
    if rules.get("customer_refs"):
        apply(
            lambda: _chosen_customers(rules.get("customer_refs")),
            reason="chosen", count_key="chosen_count",
            source="customers",
        )

    if rules.get("price_tiers"):
        apply(
            lambda: _by_price_tiers(rules.get("price_tiers")),
            reason="price_tiers", count_key="price_tiers_count",
            source="price_tiers",
        )

    if rules.get("tags"):
        apply(lambda: _by_tags(rules.get("tags")), reason="tags", count_key="tags_count", source="customer_tags")

    if rules.get("rfm_segments"):
        apply(lambda: _by_rfm_segments(rules.get("rfm_segments")), reason="rfm", count_key="rfm_count", source="customer_insights")

    if rules.get("churn_risk_min"):
        apply(
            lambda: _by_churn_risk(rules.get("churn_risk_min")),
            reason="churn_risk", count_key="churn_risk_count",
            source="customer_insights",
        )

    chosen_skus = rules.get("bought_skus") or []
    chosen_collections = rules.get("bought_collections") or []
    if (chosen_skus or chosen_collections) and days > 0:
        # ⚠️ Motivo PRÓPRIO, distinto do ``bought`` do evento. Compartilhar o motivo
        # faria a interseção aceitar "comprou o SKU da fornada" como se fosse "comprou o
        # SKU que o gestor escolheu" — duas perguntas satisfeitas por uma resposta.
        apply(
            lambda: _bought(skus=chosen_skus, collections=chosen_collections, days=days),
            reason="bought_chosen", count_key="bought_chosen_count",
            source="purchase_insights",
        )

    if rules.get("birthday_today"):
        apply(lambda: _birthday_today(), reason="birthday", count_key="birthday_count", source="customers")

    mode = _match_mode(rules)
    before_intersection = len(by_phone)
    if mode == MATCH_ALL:
        by_phone = _narrow_to_all(by_phone, applied)
    rule_mismatch = before_intersection - len(by_phone)

    outside_exclusive = 0
    exclusive_groups = 0
    if campaign_id or announcement is not None:
        try:
            by_phone, outside_exclusive, exclusive_groups = _keep_exclusive_members(
                by_phone, campaign_id=campaign_id, announcement=announcement
            )
        except Exception:
            # Falha fechada: sem saber quem é membro, ninguém recebe, e a fonte
            # degradada bloqueia disparo e aprovação como qualquer outra.
            logger.warning("audience.source_degraded source=exclusive_groups", exc_info=True)
            degraded.add("exclusive_groups")
            outside_exclusive = len(by_phone)
            by_phone = {}
    if exclusive_groups:
        counts["exclusive_groups_count"] = exclusive_groups

    eligible_recipients, age_exclusions = _exclude_without_adult_declaration(
        by_phone.values()
    )

    recipients, consent_exclusions, consent_degraded = _filter_opted_in(eligible_recipients)
    degraded.update(consent_degraded)
    excluded_by_reason = dict(consent_exclusions)
    if rule_mismatch:
        excluded_by_reason["rule_mismatch"] = rule_mismatch
    if invalid_contact_count:
        excluded_by_reason["invalid_contact"] = invalid_contact_count
    if outside_exclusive:
        excluded_by_reason["outside_exclusive_groups"] = outside_exclusive
    excluded_by_reason.update(age_exclusions)
    window = max(int(rules.get("preferred_hour_window_hours") or 0), 0)
    common = {
        "counts": counts,
        "match": mode,
        "excluded_by_reason": excluded_by_reason,
        "deduplicated_count": deduplicated_count,
        "degraded_sources": tuple(sorted(degraded)),
        "calculated_at": calculated_at,
        "expires_at": calculated_at + AUDIENCE_PREVIEW_TTL,
        "cohort_hash": _cohort_hash(recipients),
    }

    vip_delay = int(rules.get("vip_first_minutes") or 0)
    if vip_delay <= 0:
        result = AudienceResult(
            general=tuple(recipients),
            preferred_hour_window_hours=window,
            **common,
        )
    else:
        vips = tuple(r for r in recipients if r.is_vip)
        general = tuple(r for r in recipients if not r.is_vip)
        result = AudienceResult(
            general=general,
            vip=vips,
            vip_delay_minutes=vip_delay,
            preferred_hour_window_hours=window,
            **common,
        )

    from shopman.shop.services.marketing_observability import (
        record_audience_resolution,
    )

    record_audience_resolution(
        seconds=time.perf_counter() - started_at,
        degraded=bool(result.degraded_sources),
        size=result.total,
    )
    return result


def _match_mode(rules: dict) -> str:
    """Modo de combinação, com o padrão de sempre quando a chave não está lá.

    Valor desconhecido cai na UNIÃO e registra o aviso: alargar demais é visível na
    contagem antes de enviar; estreitar por engano viraria "0 destinatários", que o
    gestor leria como "não tem ninguém" em vez de "escrevi errado".
    """
    mode = str(rules.get("match") or MATCH_ANY).strip().lower()
    if mode not in MATCH_MODES:
        logger.warning("audience.match_mode_unknown value=%r", rules.get("match"))
        return MATCH_ANY
    return mode


def _keep_exclusive_members(
    by_phone: dict[str, Recipient], *, campaign_id: int | None = None, announcement=None
) -> tuple[dict[str, Recipient], int, int]:
    """Campanha exclusiva: manter só membros ativos dos grupos que a declaram.

    Devolve ``(mantidos, quantos saíram, quantos grupos declaram)``. Campanha que nenhum
    grupo declara volta intacta. Assinante anônimo de alerta (sem cadastro) não é membro
    de grupo nenhum e sai. Cliente em vários grupos continua sendo um destinatário só,
    porque a chave é o telefone.

    Em lote: uma consulta para a exclusividade e uma por fatia de
    ``AUDIENCE_LOOKUP_BATCH_SIZE`` clientes para a filiação, nunca uma por pessoa.
    """
    from shopman.shop.services import campaign_exclusivity

    exclusivity = (
        campaign_exclusivity.for_announcement(announcement)
        if announcement is not None
        else campaign_exclusivity.for_campaign(campaign_id)
    )
    if not exclusivity.is_exclusive:
        return by_phone, 0, 0
    refs = sorted({r.customer_ref for r in by_phone.values() if r.customer_ref})
    members: set[str] = set()
    if refs and exclusivity.reachable:
        from shopman.guestman.models import Customer

        for batch in _batches(refs, AUDIENCE_LOOKUP_BATCH_SIZE):
            members.update(
                Customer.objects.filter(
                    ref__in=batch,
                    is_active=True,
                    price_tiers__ref__in=exclusivity.reachable,
                )
                .values_list("ref", flat=True)
                .distinct()
            )
    kept = {phone: r for phone, r in by_phone.items() if r.customer_ref in members}
    return kept, len(by_phone) - len(kept), len(exclusivity.declared)


def _narrow_to_all(by_phone: dict[str, Recipient], applied: list[str]) -> dict[str, Recipient]:
    """Interseção: manter só quem satisfaz TODAS as regras que rodaram.

    Uma regra só (ou nenhuma) torna a interseção idêntica à união, e devolver o mesmo
    dicionário evita fingir que houve recorte.
    """
    required = set(applied)
    if len(required) <= 1:
        return by_phone
    return {phone: r for phone, r in by_phone.items() if required <= r.reasons}


def select_wave(
    rules: dict | None,
    wave_key: str,
    *,
    sku: str = "",
    now=None,
    available_wave_keys=None,
    campaign_id: int | None = None,
    announcement=None,
) -> tuple[Recipient, ...]:
    """Os destinatários de uma onda, resolvidos agora.

    Contrato de despacho: a Directive carrega ``wave_key`` e, nas directives
    novas, o conjunto inteiro aprovado em ``available_wave_keys``. Isso mantém
    ``all@H`` estável quando H chega. Onda legada que sumiu devolve tupla vazia.
    """
    result = resolve(rules, sku=sku, campaign_id=campaign_id, announcement=announcement)
    if available_wave_keys is None and "@" not in str(wave_key or ""):
        return {
            "vip": result.vip,
            "general": result.general,
            "all": result.all_recipients(),
        }.get(wave_key, ())
    keys = available_wave_keys or tuple(
        wave.key for wave in result.waves(now=now)
    )
    from shopman.shop.services.marketing_contracts import MarketingContractError
    from shopman.shop.services.marketing_wave_selector import select_partition

    try:
        return select_partition(
            result.all_recipients(),
            wave_key=wave_key,
            available_wave_keys=keys,
        )
    except MarketingContractError:
        if available_wave_keys is not None:
            raise
        logger.warning("audience.wave_selection_invalid wave=%r", wave_key)
        return ()


def _defer_minutes(preferred_hour, *, now, window_hours: int) -> int:
    """Minutos até a hora habitual do cliente, ou 0 para enviar já.

    Adia só para frente e só dentro da janela: hora que já passou hoje não
    empurra a mensagem para amanhã (a novidade teria envelhecido), e hora
    distante demais também não. Fora desses limites, enviar agora é melhor
    que enviar tarde.
    """
    if preferred_hour is None or window_hours <= 0:
        return 0
    try:
        hour = int(preferred_hour)
    except (TypeError, ValueError):  # silêncio-deliberado: hora preferida ilegível é sem preferência; sai na janela padrão
        return 0
    if not 0 <= hour <= 23:
        return 0

    target = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    minutes = int((target - now).total_seconds() // 60)
    if minutes <= 0 or minutes > window_hours * 60:
        return 0
    return minutes


# ── Regras de audiência ──────────────────────────────────────────────


def _favorites(sku: str) -> list[Recipient]:
    """F8 — quem marcou este produto como favorito."""
    try:
        from shopman.shop.adapters import audience_sources

        refs = audience_sources.favorite_customer_refs(sku)
    except Exception:
        logger.warning("audience.favorites_failed sku=%s", sku, exc_info=True)
        raise AudienceSourceUnavailable("favorites") from None
    return _recipients_for_refs(refs)


def _pending_alerts(sku: str) -> list[Recipient]:
    """F9 — quem pediu explicitamente para ser avisado sobre este SKU.

    A assinatura é opt-in limitado àquele produto, mas nunca revoga um opt-out
    global já registrado no mesmo canal. Anônimo entra só com telefone, sem
    ``customer_ref``; não existe identidade global para consultar nesse caso.
    """
    try:
        from shopman.shop.adapters import audience_sources

        rows = audience_sources.pending_alert_contacts(sku)
    except Exception:
        logger.warning("audience.alerts_failed sku=%s", sku, exc_info=True)
        raise AudienceSourceUnavailable("stock_alerts") from None

    profiles = _profiles_for_refs(
        [str(row[1] or "").strip() for row in rows]
    )
    out = []
    for row in rows:
        phone, customer_ref = row[:2]
        source_subscription_ref = str(row[2]) if len(row) > 2 and row[2] else ""
        adult_declared = bool(row[3]) if len(row) > 3 else False
        phone = (phone or "").strip()
        if not phone:
            continue
        customer_ref = (customer_ref or "").strip()
        profile = profiles.get(customer_ref, {})
        out.append(
            Recipient(
                phone=phone,
                customer_ref=customer_ref,
                customer_uuid=profile.get("customer_uuid", ""),
                first_name=profile.get("first_name", ""),
                is_vip=bool(profile.get("is_vip", False)),
                is_known_minor=bool(profile.get("is_known_minor", False)),
                # A assinatura prova por si; a declaração do login do cliente
                # conhecido também vale, e cobre linha antiga sem o aceite.
                has_adult_declaration=adult_declared
                or bool(profile.get("has_adult_declaration", False)),
                preferred_hour=profile.get("preferred_hour"),
                source_subscription_ref=source_subscription_ref,
            )
        )
    return out


def _notified_alerts_count(sku: str) -> int:
    """Quantos assinantes deste SKU já foram avisados — o contexto do zero.

    Falha para 0: número que não veio não se inventa, e 0 aqui só apaga a
    explicação extra, nunca inventa audiência.
    """
    try:
        from shopman.shop.adapters import audience_sources

        return max(int(audience_sources.notified_alert_count(sku)), 0)
    except Exception:
        logger.warning("audience.alerts_notified_failed sku=%s", sku, exc_info=True)
        return 0


def _bought_within_days(sku: str, days: int) -> list[Recipient]:
    """F10 — quem comprou este SKU dentro da janela de ``days``.

    Lê ``CustomerInsight.favorite_products`` (já agregado pelo Guestman) em vez
    de varrer o histórico de pedidos: o insight é o índice desse cruzamento.
    """
    return _bought_skus_within_days({sku}, days)


def _bought_skus_within_days(skus, days: int) -> list[Recipient]:
    """Resolve several SKUs with one indexed, streamed insight query.

    ``last_order_at`` is a safe coarse filter: a customer cannot have bought a
    particular SKU after their latest order. PostgreSQL can additionally use
    JSON containment to discard rows whose top-five product summary has none of
    the requested SKUs. The final date/SKU decision remains in Python so both
    database paths have exactly the same semantics.
    """

    wanted = frozenset(str(value).strip() for value in skus if str(value).strip())
    if not wanted:
        return []
    cutoff = timezone.localdate() - timedelta(days=days)
    cutoff_at = timezone.make_aware(
        datetime.combine(cutoff, datetime.min.time()),
        timezone.get_current_timezone(),
    )
    try:
        from django.db import connection
        from django.db.models import Q
        from shopman.guestman.contrib.insights.models import CustomerInsight

        insights = (
            CustomerInsight.objects.filter(
                # The JSON writer preserves the order timestamp's own date,
                # while this coarse bound is local. One day covers every UTC
                # offset; the exact JSON date check below remains authoritative.
                last_order_at__gte=cutoff_at - timedelta(days=1),
                favorite_products__isnull=False,
                # Cadastro absorvido numa unificação fica inativo; o insight
                # dele sobrevive, mas a pessoa já mora no cadastro que ficou.
                customer__is_active=True,
            )
            .select_related("customer")
            .only(
                "favorite_products",
                "preferred_hour",
                "rfm_segment",
                "customer__ref",
                "customer__uuid",
                "customer__first_name",
                "customer__phone",
                "customer__birthday",
                "customer__metadata",
            )
        )
        if (
            connection.vendor == "postgresql"
            and len(wanted) <= POSTGRES_JSON_SKU_FILTER_LIMIT
        ):
            sku_filter = Q()
            for wanted_sku in sorted(wanted):
                sku_filter |= Q(favorite_products__contains=[{"sku": wanted_sku}])
            insights = insights.filter(sku_filter)

        out = []
        for insight in insights.iterator(chunk_size=AUDIENCE_DB_ITERATOR_CHUNK_SIZE):
            if not _bought_any_recently(insight, skus=wanted, cutoff=cutoff):
                continue
            customer = insight.customer
            phone = (getattr(customer, "phone", "") or "").strip()
            if not phone:
                continue
            out.append(
                Recipient(
                    phone=phone,
                    customer_ref=getattr(customer, "ref", "") or "",
                    customer_uuid=str(getattr(customer, "uuid", "") or ""),
                    first_name=(getattr(customer, "first_name", "") or "").strip(),
                    is_vip=bool(getattr(insight, "is_vip", False)),
                    is_known_minor=is_known_minor(getattr(customer, "birthday", None)),
                    has_adult_declaration=is_proved_adult(
                        getattr(customer, "birthday", None),
                        getattr(customer, "metadata", None),
                    ),
                    preferred_hour=getattr(insight, "preferred_hour", None),
                )
            )
        return out
    except Exception:
        logger.warning("audience.bought_lookup_failed", exc_info=True)
        raise AudienceSourceUnavailable("customer_insights") from None


# ── Públicos escolhidos pelo gestor (disparo manual) ─────────────────
#
# Estes resolvedores são IRMÃOS dos de evento acima: devolvem `Recipient`, passam pelo
# mesmo `_merge` e pelo mesmo filtro de consentimento. Nenhum model novo — o
# `CustomerInsight` já é o motor de segmentação, e construir um segundo seria criar o
# terceiro dono de um fato que já tem dois.
#
# `audience_rules` é vocabulário FECHADO e PLANO: sem AND/OR aninhado, sem construtor
# de segmento arbitrário. No dia em que alguém precisar de árvore booleana, o que está
# sendo construído é um CDP, e a resposta é não.


def _chosen_customers(refs) -> list[Recipient]:
    """"Estes clientes" — o gestor escolheu um por um na tela."""
    cleaned = [str(r).strip() for r in (refs or []) if str(r).strip()]
    return _recipients_for_refs(cleaned)


def _by_price_tiers(tier_refs) -> list[Recipient]:
    """"Só o atacado" — por ``PriceTier.ref``."""
    cleaned = [str(r).strip() for r in (tier_refs or []) if str(r).strip()]
    if not cleaned:
        return []
    try:
        from shopman.guestman.models import Customer

        customers = (
            Customer.objects.filter(price_tiers__ref__in=cleaned, is_active=True).distinct()
            .exclude(phone="")
        )
    except Exception:
        logger.warning("audience.price_tiers_failed", exc_info=True)
        raise AudienceSourceUnavailable("price_tiers") from None
    return _recipients_from_customers(customers, reason="price_tiers")


def _by_tags(tag_slugs) -> list[Recipient]:
    """"Os corredores" — por ``CustomerTag.slug``.

    A etiqueta é o único público que o operador cria SOZINHO, sem esperar cálculo nem
    deploy: RFM e churn são derivados, faixa de preço é comercial, aniversário é dado
    cadastral. Etiqueta é o que ele sabe da pessoa e o sistema não tem como saber.

    Casa por ``slug`` (que é como a etiqueta viaja na regra) ou por ``name``, porque o
    operador digita "Sem glúten" e o slug é "sem-gluten": exigir o slug faria a regra
    salvar limpa e alcançar ninguém.
    """
    cleaned = [str(t).strip() for t in (tag_slugs or []) if str(t).strip()]
    if not cleaned:
        return []
    try:
        from django.db.models import Q
        from shopman.guestman.models import Customer

        customers = (
            Customer.objects.filter(
                Q(tags__slug__in=cleaned) | Q(tags__name__in=cleaned), is_active=True
            )
            .exclude(phone="")
            .distinct()
        )
    except Exception:
        logger.warning("audience.tags_failed", exc_info=True)
        raise AudienceSourceUnavailable("customer_tags") from None
    return _recipients_from_customers(customers, reason="tags")


def _by_rfm_segments(segments) -> list[Recipient]:
    """"Champions e loyal" — por ``CustomerInsight.rfm_segment``."""
    cleaned = [str(s).strip() for s in (segments or []) if str(s).strip()]
    if not cleaned:
        return []
    try:
        from shopman.guestman.models import Customer

        customers = (
            Customer.objects.filter(
                insight__rfm_segment__in=cleaned,
                is_active=True,
            )
            .exclude(phone="")
        )
    except Exception:
        logger.warning("audience.rfm_failed", exc_info=True)
        raise AudienceSourceUnavailable("customer_insights") from None
    return _recipients_from_customers(customers, reason="rfm")


def _by_churn_risk(minimum) -> list[Recipient]:
    """Win-back: quem está com risco de evasão acima do piso (0..1)."""
    try:
        floor = Decimal(str(minimum))
    except (InvalidOperation, TypeError, ValueError):
        logger.warning("audience.churn_risk_invalid value=%r", minimum)
        return []
    if floor <= 0:
        return []
    try:
        from shopman.guestman.models import Customer

        customers = (
            Customer.objects.filter(
                insight__churn_risk__gte=floor,
                is_active=True,
            )
            .exclude(phone="")
        )
    except Exception:
        logger.warning("audience.churn_risk_failed", exc_info=True)
        raise AudienceSourceUnavailable("customer_insights") from None
    return _recipients_from_customers(customers, reason="churn_risk")


def _birthday_today() -> list[Recipient]:
    """Aniversariantes de hoje — espelha ``Promotion.birthday_only``.

    Compara dia e mês, nunca o ano: 29 de fevereiro em ano comum simplesmente não cai
    hoje, e é isso que se espera.
    """
    today = timezone.localdate()
    try:
        from shopman.guestman.models import Customer

        customers = (
            Customer.objects.filter(
                birthday__month=today.month, birthday__day=today.day, is_active=True
            )
            .exclude(phone="")
        )
    except Exception:
        logger.warning("audience.birthday_failed", exc_info=True)
        raise AudienceSourceUnavailable("customers") from None
    return _recipients_from_customers(customers, reason="birthday")


def _bought(*, skus, collections, days: int) -> list[Recipient]:
    """"Interesse genuíno de consumo específico": quem comprou X na janela.

    Generaliza o ``_bought_within_days`` do disparo por evento, que estava preso ao SKU
    do evento. Aqui o gestor escolhe os SKUs, ou coleções — que resolvem para SKUs pelo
    offerman, porque coleção inteligente é regra e não lista.
    """
    wanted = {str(s).strip() for s in (skus or []) if str(s).strip()}
    coll_refs = [str(c).strip() for c in (collections or []) if str(c).strip()]
    if coll_refs:
        try:
            from shopman.offerman.models import Collection

            for coll in Collection.objects.filter(ref__in=coll_refs):
                wanted.update(coll.product_queryset().values_list("sku", flat=True))
        except Exception:
            logger.warning("audience.bought_collections_failed", exc_info=True)
            raise AudienceSourceUnavailable("collections") from None
    if not wanted:
        return []

    return _bought_skus_within_days(wanted, days)


def _bought_recently(insight, *, sku: str, cutoff) -> bool:
    """A entrada do insight é recente o bastante para entrar na janela?

    ⚠️ Aqui vivia um defeito de produção. Esta função lia ``ultimo_pedido``, uma
    chave que **nenhum escritor grava**: o Guestman monta a entrada com
    ``last_order_at`` (ver ``insights/service.py::_calculate_favorite_products``).
    O ``.get()`` devolvia ``None`` sempre, e o fallback tratava ``None`` como
    "conta" — então a janela **nunca filtrou ninguém**. Uma campanha configurada
    para "quem comprou nos últimos 7 dias" alcançava todo mundo que já comprou
    algum dia, com custo por mensagem de WhatsApp e desgaste de audiência.

    O teste não pegava porque fabricava ``ultimo_pedido`` à mão — espelhava a
    suposição do LEITOR em vez da saída do ESCRITOR. Mesma família do
    ``broadcast_optin`` sem escritor que a F1 consertou: chave sem dono.

    E o fallback mudou de sinal. Entrada sem data agora fica **fora** da janela:
    o sentido de "comprou nos últimos N dias" é uma janela, e contar o que não
    tem data como dentro dela desmancha justamente o que o operador pediu. O
    escritor sempre grava a data, então isto só alcança lixo.
    """
    return _bought_any_recently(insight, skus={sku}, cutoff=cutoff)


def _bought_any_recently(insight, *, skus: frozenset[str] | set[str], cutoff) -> bool:
    """Whether one summarized SKU matches the requested purchase window."""

    for entry in insight.favorite_products or []:
        if not isinstance(entry, dict) or entry.get("sku") not in skus:
            continue
        last = _as_date(entry.get("last_order_at"))
        if last is not None and last >= cutoff:
            return True
    return False


# ── Opt-in ───────────────────────────────────────────────────────────


def _filter_opted_in(
    recipients, *, channel: str = DELIVERY_CONSENT_CHANNEL
) -> tuple[list[Recipient], dict[str, int], set[str]]:
    """Aplicar precedência: opt-out global > assinatura específica > opt-in geral."""
    recipients = list(recipients)
    refs = {r.customer_ref for r in recipients if r.customer_ref}
    statuses = _consent_statuses(refs, channel=channel)
    if statuses is None:
        # Falha de leitura é fail-closed para identidades conhecidas. Assinatura
        # anônima continua limitada ao SKU e não tem consent global consultável.
        kept = [r for r in recipients if "alerts" in r.reasons and not r.customer_ref]
        return kept, {"consent_unavailable": len(recipients) - len(kept)}, {"consent"}

    kept = []
    excluded = {"global_optout": 0, "missing_consent": 0}
    for recipient in recipients:
        status = statuses.get(recipient.customer_ref, "")
        if status == "opted_out":
            excluded["global_optout"] += 1
            continue
        if "alerts" in recipient.reasons:
            kept.append(recipient)
            continue
        if recipient.customer_ref and status == "opted_in":
            kept.append(recipient)
            continue
        excluded["missing_consent"] += 1
    return kept, {key: count for key, count in excluded.items() if count}, set()


def _consent_statuses(
    customer_refs: set[str], *, channel: str
) -> dict[str, str] | None:
    """Estados explícitos no canal; ``None`` significa fonte indisponível.

    Uma consulta limitada ao cohort, pela API pública do Guestman. Ausência continua
    distinguível de opt-out para que uma assinatura específica legítima funcione sem
    fabricar um opt-in geral.
    """
    if not customer_refs:
        return {}
    try:
        from shopman.guestman import ConsentService

        return ConsentService.get_customer_statuses(channel, customer_refs)
    except Exception:
        logger.warning("audience.consent_lookup_failed channel=%s", channel, exc_info=True)
        return None


# ── Helpers ──────────────────────────────────────────────────────────


def _recipients_for_refs(customer_refs: list[str]) -> list[Recipient]:
    refs = [ref for ref in customer_refs if ref]
    if not refs:
        return []
    profiles = _profiles_for_refs(refs)
    out = []
    for ref in dict.fromkeys(refs):
        profile = profiles.get(ref)
        if not profile or not profile["phone"]:
            continue
        out.append(
            Recipient(
                phone=profile["phone"],
                customer_ref=ref,
                customer_uuid=profile["customer_uuid"],
                first_name=profile["first_name"],
                is_vip=profile["is_vip"],
                is_known_minor=profile["is_known_minor"],
                has_adult_declaration=profile["has_adult_declaration"],
                preferred_hour=profile["preferred_hour"],
            )
        )
    return out


def _profiles_for_refs(customer_refs: list[str]) -> dict[str, dict]:
    """Load profiles in parameter-safe batches without per-customer queries."""

    refs = list(dict.fromkeys(ref for ref in customer_refs if ref))
    if not refs:
        return {}
    try:
        from shopman.guestman.models import Customer

        profiles = {}
        for batch in _batches(refs, AUDIENCE_LOOKUP_BATCH_SIZE):
            rows = (
                Customer.objects.filter(ref__in=batch, is_active=True)
                .exclude(phone="")
                .values_list(
                    "phone",
                    "ref",
                    "uuid",
                    "first_name",
                    "birthday",
                    "metadata",
                    "insight__rfm_segment",
                    "insight__preferred_hour",
                    "loyalty_account__tier",
                )
            )
            for (
                phone,
                ref,
                customer_uuid,
                first_name,
                birthday,
                metadata,
                rfm_segment,
                preferred_hour,
                loyalty_tier,
            ) in rows.iterator(chunk_size=AUDIENCE_DB_ITERATOR_CHUNK_SIZE):
                profiles[ref] = {
                    "phone": phone,
                    "customer_uuid": str(customer_uuid or ""),
                    "first_name": (first_name or "").strip(),
                    "is_known_minor": is_known_minor(birthday),
                    "has_adult_declaration": is_proved_adult(birthday, metadata),
                    "is_vip": bool(
                        rfm_segment in VIP_RFM_SEGMENTS
                        or loyalty_tier in VIP_LOYALTY_TIERS
                    ),
                    "preferred_hour": preferred_hour,
                }
    except Exception:
        logger.warning("audience.customer_lookup_failed", exc_info=True)
        raise AudienceSourceUnavailable("customers") from None
    return profiles


def _recipients_from_customers(customers, *, reason: str) -> list[Recipient]:
    """Project a customer queryset to compact tuples in one streamed query."""

    rows = customers.values_list(
        "phone",
        "ref",
        "uuid",
        "first_name",
        "birthday",
        "metadata",
        "insight__rfm_segment",
        "insight__preferred_hour",
        "loyalty_account__tier",
    )
    recipients = []
    for (
        phone,
        ref,
        customer_uuid,
        first_name,
        birthday,
        metadata,
        rfm_segment,
        preferred_hour,
        loyalty_tier,
    ) in rows.iterator(chunk_size=AUDIENCE_DB_ITERATOR_CHUNK_SIZE):
        phone = _canonical_phone(phone)
        if not phone:
            continue
        recipients.append(
            Recipient(
                phone=phone,
                customer_ref=ref or "",
                customer_uuid=str(customer_uuid or ""),
                first_name=(first_name or "").strip(),
                reasons=frozenset({reason}),
                is_vip=bool(
                    rfm_segment in VIP_RFM_SEGMENTS
                    or loyalty_tier in VIP_LOYALTY_TIERS
                ),
                is_known_minor=is_known_minor(birthday),
                has_adult_declaration=is_proved_adult(birthday, metadata),
                preferred_hour=preferred_hour,
            )
        )
    return recipients


def _exclude_without_adult_declaration(
    recipients,
) -> tuple[list[Recipient], dict[str, int]]:
    """Fail closed unless adulthood is proved, retaining non-PII reason counts.

    ``age_not_declared`` = nem declaração no login, nem data adulta, nem aceite
    do alerta. A tela do Marketing lê a chave; o cliente resolve entrando na
    loja de novo (a entrada carimba).
    """

    eligible: list[Recipient] = []
    excluded: dict[str, int] = {}
    for recipient in recipients:
        if recipient.is_known_minor:
            excluded["known_minor"] = excluded.get("known_minor", 0) + 1
        elif not recipient.has_adult_declaration:
            excluded["age_not_declared"] = excluded.get("age_not_declared", 0) + 1
        else:
            eligible.append(recipient)
    return eligible, excluded


def _batches(values: list[str], size: int):
    """Yield bounded SQL parameter groups while preserving caller order."""

    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


def _merge(by_phone: dict, found: list, *, reason: str) -> tuple[int, int]:
    """Somar destinatários deduplicando por telefone e acumulando os motivos."""
    duplicates = 0
    invalid = 0
    for recipient in found:
        phone = _canonical_phone(recipient.phone)
        if not phone:
            invalid += 1
            continue
        existing = by_phone.get(phone)
        if existing is None:
            if phone == recipient.phone and recipient.reasons == frozenset({reason}):
                by_phone[phone] = recipient
                continue
            by_phone[phone] = Recipient(
                phone=phone,
                customer_ref=recipient.customer_ref,
                customer_uuid=recipient.customer_uuid,
                first_name=recipient.first_name,
                reasons=frozenset({reason}),
                is_vip=recipient.is_vip,
                is_known_minor=recipient.is_known_minor,
                has_adult_declaration=recipient.has_adult_declaration,
                preferred_hour=recipient.preferred_hour,
                source_subscription_ref=recipient.source_subscription_ref,
            )
            continue
        duplicates += 1
        by_phone[phone] = Recipient(
            phone=existing.phone,
            # Um match anônimo (só telefone) não apaga o vínculo já conhecido.
            customer_ref=existing.customer_ref or recipient.customer_ref,
            customer_uuid=existing.customer_uuid or recipient.customer_uuid,
            first_name=existing.first_name or recipient.first_name,
            reasons=existing.reasons | {reason},
            is_vip=existing.is_vip or recipient.is_vip,
            is_known_minor=existing.is_known_minor or recipient.is_known_minor,
            has_adult_declaration=(
                existing.has_adult_declaration or recipient.has_adult_declaration
            ),
            # Idem para a hora habitual: a primeira conhecida vale.
            preferred_hour=(
                existing.preferred_hour
                if existing.preferred_hour is not None
                else recipient.preferred_hour
            ),
            source_subscription_ref=(
                existing.source_subscription_ref or recipient.source_subscription_ref
            ),
        )
    return duplicates, invalid


def _canonical_phone(value: str) -> str:
    """Keep stored E.164 identities on the zero-allocation fast path."""

    value = (value or "").strip()
    if _E164_PHONE_RE.fullmatch(value):
        return value
    return normalize_phone(value)


def _cohort_hash(recipients: list[Recipient]) -> str:
    """Hash do conjunto elegível sem publicar telefone ou customer ref."""

    secret = settings.SECRET_KEY.encode()
    protected = []
    for recipient in recipients:
        identity = (
            f"customer:{recipient.customer_ref}"
            if recipient.customer_ref
            else f"subscription:{recipient.source_subscription_ref}"
            if recipient.source_subscription_ref
            else f"phone:{_canonical_phone(recipient.phone)}"
        )
        protected.append(
            hmac.new(secret, identity.encode(), hashlib.sha256).hexdigest()
        )
    material = ":".join(sorted(protected))
    return hashlib.sha256(material.encode()).hexdigest()


def _as_date(value):
    from datetime import date, datetime

    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value)[:19]).date()
    except ValueError:
        # A data da última compra não se lê: o cliente sai do público de quem comprou.
        logger.warning("audience.date_unreadable raw=%r", value)
        return None
