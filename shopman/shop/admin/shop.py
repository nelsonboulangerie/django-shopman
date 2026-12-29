"""Shop admin — singleton with branding, colors, typography."""

from __future__ import annotations

import logging
from datetime import date, time, timedelta
from decimal import Decimal

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.utils import flatten_fieldsets
from django.core.validators import RegexValidator
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from shopman.utils import unfold_component
from shopman.utils.formatting import format_local
from shopman.utils.monetary import format_money
from unfold.admin import ModelAdmin
from unfold.contrib.forms.widgets import ArrayWidget
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.widgets import (
    UnfoldAdminColorInputWidget,
    UnfoldAdminDateWidget,
    UnfoldAdminDecimalFieldWidget,
    UnfoldAdminIntegerFieldWidget,
    UnfoldAdminSelect2MultipleWidget,
    UnfoldAdminSelectWidget,
    UnfoldAdminTextInputWidget,
    UnfoldAdminTimeWidget,
    UnfoldBooleanSwitchWidget,
)

from shopman.shop import dynamic_collections
from shopman.shop.address_location_config import (
    ADDRESS_LOCATION_DIVERGENCE_MODES,
    DEFAULT_MAX_ACCURACY_M,
    DEFAULT_MAXIMUM_AGE_MS,
    DEFAULT_POLICY_VERSION,
    DEFAULT_THRESHOLD_M,
)
from shopman.shop.admin import ai_routes
from shopman.shop.admin.history_reason import REASON_FIELD, HistoryReasonAdminMixin
from shopman.shop.admin.widgets import FontPreviewWidget
from shopman.shop.colors import oklch_to_hex
from shopman.shop.loyalty_config import (
    DEFAULT_POINTS_PER_REAL,
    DEFAULT_STAMPS_TARGET,
    TIER_LABELS,
    LoyaltyConfig,
)
from shopman.shop.marketing_policy import (
    DEFAULT_CEREMONY_AUDIENCE_PERCENT,
    DEFAULT_CEREMONY_DUAL_CONTROL_MULTIPLE,
    DEFAULT_CEREMONY_RECIPIENT_FLOOR,
    DEFAULT_CEREMONY_SPEND_LIMIT_Q,
    DEFAULT_WHATSAPP_MINIMUM_AUDIENCE,
    WHATSAPP_MINIMUM_AUDIENCE_FLOOR,
)
from shopman.shop.models import (
    NotificationTemplate,
    Shop,
    ShopAppearance,
    ShopIntegrations,
    ShopLoyalty,
    ShopMenu,
    ShopOperation,
    ShopOrdering,
    ShopPos,
    ShopProduction,
    ShopPurchase,
    ShopSearch,
)
from shopman.shop.models.shop import OFFLINE_SALE_WITHOUT_EMITTER
from shopman.shop.operator_capacity_policy import (
    DEFAULT_ATTENTION_PERCENT,
    DEFAULT_CRITICAL_PERCENT,
    DEFAULT_SUSTAIN_MINUTES,
    PERCENT_CEILING,
    PERCENT_FLOOR,
    SUSTAIN_MINUTES_CEILING,
    SUSTAIN_MINUTES_FLOOR,
)
from shopman.shop.policies import pickup_window_in_use
from shopman.shop.policies.no_show_policy import (
    DEFAULT_CUTOFF_MINUTES_BEFORE_CLOSE,
    DEFAULT_TOLERANCE_MINUTES,
    NoShowPolicy,
)
from shopman.shop.policies.preorder_kitchen_policy import (
    DEFAULT_LEAD_MINUTES,
    DEFAULT_PREP_MINUTES,
    PreorderKitchenPolicy,
)
from shopman.shop.policies.preorder_kitchen_policy import (
    MAX_MINUTES as PREORDER_KITCHEN_MAX_MINUTES,
)
from shopman.shop.production_config import ProductionConfig
from shopman.shop.purchase_policy import POLICY_MINIMUMS, PurchasePolicy
from shopman.shop.resale_markup import DEFAULT_RESALE_MARKUP_PCT, MAX_RESALE_MARKUP_PCT, ResaleMarkup
from shopman.shop.services.holiday_calendar import decision_for_day, upcoming_holidays

logger = logging.getLogger(__name__)

OPENING_HOUR_DAYS = (
    ("monday", "Segunda"),
    ("tuesday", "Terça"),
    ("wednesday", "Quarta"),
    ("thursday", "Quinta"),
    ("friday", "Sexta"),
    ("saturday", "Sábado"),
    ("sunday", "Domingo"),
)

OPENING_STATUS_CHOICES = (
    ("open", "Aberto"),
    ("closed", "Fechado"),
)

NOTIFICATION_BACKEND_CHOICES = (
    ("console", "Console"),
    ("manychat", "Manychat"),
    ("email", "E-mail"),
    ("sms", "SMS"),
    ("webhook", "Webhook"),
    ("none", "Nenhum"),
)

ADDRESS_LOCATION_DIVERGENCE_MODE_CHOICES = (
    ("off", "Desligado"),
    ("measure", "Medir sem mostrar aviso"),
    ("visible", "Mostrar confirmação ao cliente"),
)

DEFAULTS_PICKUP_SLOT_ROWS = 5
DEFAULTS_CLOSED_DATE_ROWS = 8

# Tiers editáveis no admin (bronze é o piso, sempre em 0 — não editável).
DEFAULTS_LOYALTY_TIERS = ("silver", "gold", "platinum")

MONTH_CHOICES = (
    ("1", "Janeiro"),
    ("2", "Fevereiro"),
    ("3", "Março"),
    ("4", "Abril"),
    ("5", "Maio"),
    ("6", "Junho"),
    ("7", "Julho"),
    ("8", "Agosto"),
    ("9", "Setembro"),
    ("10", "Outubro"),
    ("11", "Novembro"),
    ("12", "Dezembro"),
)

PRODUCTION_NOTIFICATION_STATE_CHOICES = (
    ("", "Herdar (desligadas)"),
    ("enabled", "Ativar"),
    ("disabled", "Desativar explicitamente"),
)

PRODUCTION_NOTIFICATION_SEVERITY_CHOICES = (
    ("info", "Informativa"),
    ("warning", "Atenção"),
    ("error", "Erro"),
    ("critical", "Crítica"),
)

PRODUCTION_ORDER_MATCH_CHOICES = (
    ("", "Herdar (primeiro planejado)"),
    ("first_planned", "Primeiro planejado"),
    ("earliest_target", "Menor data-alvo"),
    ("manual", "Associação manual"),
)


CALENDAR_DECISION_CHOICES = (
    ("closed", "Fechado"),
    ("open", "Aberto no horário semanal"),
    ("special", "Aberto em horário especial"),
)


class CalendarDecisionForm(BaseDialogForm):
    """One explicit operator decision for a date or closure range."""

    starts_on = forms.DateField(
        label="Data inicial",
        input_formats=["%Y-%m-%d"],
        widget=UnfoldAdminDateWidget(format="%Y-%m-%d"),
    )
    ends_on = forms.DateField(
        label="Data final",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=UnfoldAdminDateWidget(format="%Y-%m-%d"),
        help_text="Preencha somente para um intervalo de fechamento, como férias coletivas.",
    )
    label = forms.CharField(
        label="Motivo ou nome",
        max_length=120,
        widget=UnfoldAdminTextInputWidget,
    )
    decision = forms.ChoiceField(
        label="Decisão",
        choices=CALENDAR_DECISION_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opens_at = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    closes_at = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )

    def clean(self):
        cleaned = super().clean()
        starts_on = cleaned.get("starts_on")
        ends_on = cleaned.get("ends_on")
        decision = cleaned.get("decision")
        opens_at = cleaned.get("opens_at")
        closes_at = cleaned.get("closes_at")

        if starts_on and ends_on and ends_on < starts_on:
            self.add_error("ends_on", "A data final precisa ser igual ou posterior à inicial.")
        if ends_on and decision != "closed":
            self.add_error("ends_on", "Intervalos só podem ser marcados como fechados.")
        if decision == "open" and starts_on:
            shop = Shop.objects.filter(pk=self.object_id).first() if self.object_id else None
            weekly = getattr(shop, "opening_hours", None) or {}
            weekday = OPENING_HOUR_DAYS[starts_on.weekday()][0]
            regular = weekly.get(weekday) if isinstance(weekly, dict) else None
            if not (isinstance(regular, dict) and regular.get("open") and regular.get("close")):
                self.add_error(
                    "decision",
                    "Esse dia da semana não tem expediente regular. Informe um horário especial.",
                )
        if decision == "special":
            if not opens_at:
                self.add_error("opens_at", "Informe o horário de abertura.")
            if not closes_at:
                self.add_error("closes_at", "Informe o horário de fechamento.")
            if opens_at and closes_at and opens_at >= closes_at:
                self.add_error("closes_at", "O fechamento precisa ser posterior à abertura.")
        return cleaned


class CalendarRemovalForm(BaseDialogForm):
    """Identify one existing decision without exposing raw JSON in the Admin."""

    starts_on = forms.DateField(
        label="Data inicial da decisão",
        input_formats=["%Y-%m-%d"],
        widget=UnfoldAdminDateWidget(format="%Y-%m-%d"),
    )
    ends_on = forms.DateField(
        label="Data final do intervalo",
        required=False,
        input_formats=["%Y-%m-%d"],
        widget=UnfoldAdminDateWidget(format="%Y-%m-%d"),
        help_text="Deixe em branco para uma decisão de data avulsa.",
    )


#: Chave de ``Shop.defaults`` com a conta do envio do catálogo ao Google (Merchant API).
GOOGLE_MERCHANT_KEY = "google_merchant"
GOOGLE_MERCHANT_DEFAULT_LANGUAGE = "pt"
GOOGLE_MERCHANT_DEFAULT_FEED_LABEL = "BR"


class GoogleMerchantForm(BaseDialogForm):
    """Conta e fonte de dados do Merchant Center, gravadas em ``Shop.defaults``.

    São dado da loja (ADR-042): o segredo da service account fica no deployment.
    O formulário abre com o que já está gravado.
    """

    account_id = forms.CharField(
        label="Conta do Merchant Center",
        max_length=20,
        widget=UnfoldAdminTextInputWidget,
        help_text="O número da conta, no canto superior direito do Merchant Center.",
    )
    data_source_id = forms.CharField(
        label="Fonte de dados (API)",
        max_length=20,
        widget=UnfoldAdminTextInputWidget,
        help_text="O número da fonte de dados do tipo API, em Configurações, Fontes de dados.",
    )
    content_language = forms.CharField(
        label="Idioma dos produtos",
        max_length=2,
        initial=GOOGLE_MERCHANT_DEFAULT_LANGUAGE,
        widget=UnfoldAdminTextInputWidget,
        help_text="Código de duas letras. Para o Brasil, pt.",
    )
    feed_label = forms.CharField(
        label="Rótulo do feed",
        max_length=20,
        initial=GOOGLE_MERCHANT_DEFAULT_FEED_LABEL,
        widget=UnfoldAdminTextInputWidget,
        help_text="O mesmo rótulo da fonte de dados. Para o Brasil, BR.",
    )
    store_code = forms.CharField(
        label="Código da loja (retirada)",
        max_length=64,
        required=False,
        widget=UnfoldAdminTextInputWidget,
        help_text=(
            "O código da loja no Gerenciador de Perfis de Empresas. Com ele, o Google mostra "
            "retirada grátis na loja no mesmo dia. Em branco, só a venda online."
        ),
    )

    def __init__(self, request, object_id=None, *args, **kwargs):
        super().__init__(request, object_id, *args, **kwargs)
        shop = Shop.objects.filter(pk=object_id).first() if object_id else None
        current = _shop_defaults(shop).get(GOOGLE_MERCHANT_KEY) if shop else None
        if isinstance(current, dict):
            for name in ("account_id", "data_source_id", "content_language", "feed_label", "store_code"):
                if current.get(name):
                    self.fields[name].initial = str(current[name])

    def _digits(self, name: str) -> str:
        value = (self.cleaned_data.get(name) or "").strip()
        if not value.isdigit():
            raise forms.ValidationError("Use só os números, sem espaço nem traço.")
        return value

    def clean_account_id(self) -> str:
        return self._digits("account_id")

    def clean_data_source_id(self) -> str:
        return self._digits("data_source_id")

    def clean_content_language(self) -> str:
        value = (self.cleaned_data.get("content_language") or "").strip().lower()
        if len(value) != 2 or not value.isalpha():
            raise forms.ValidationError("Use o código de duas letras do idioma, por exemplo pt.")
        return value

    def clean_feed_label(self) -> str:
        value = (self.cleaned_data.get("feed_label") or "").strip().upper()
        if not value or not all(char.isalnum() or char in "-_" for char in value):
            raise forms.ValidationError("Use letras, números, hífen ou sublinhado, por exemplo BR.")
        return value


class GoogleMerchantRegistrationForm(BaseDialogForm):
    """Confirmação do registro do envio no Google: não pede nada além do clique."""


def _opening_field(day: str, suffix: str) -> str:
    return f"opening_hours_{day}_{suffix}"


def _defaults_pickup_field(index: int, suffix: str) -> str:
    return f"defaults_pickup_slot_{index}_{suffix}"


def _defaults_closed_date_field(index: int, suffix: str) -> str:
    return f"defaults_closed_date_{index}_{suffix}"


def _defaults_loyalty_tier_field(name: str) -> str:
    return f"defaults_loyalty_tier_{name}_threshold"


def _dynamic_collection_choices() -> tuple[tuple[str, str], ...]:
    choices = []
    for ref in dynamic_collections.all_refs():
        resolver = dynamic_collections.get(ref)
        label = resolver.meta.label if resolver else ref
        choices.append((ref, label))
    return tuple(choices)


OPENING_BREAKS_HELP = (
    "Intervalos dentro do horário, separados por vírgula (ex.: 12:00-13:00, 16:00-17:00). "
    "Cada intervalo divide o dia em turnos; a loja, o checkout e o iFood ficam fechados nele."
)


def _format_breaks(entry) -> str:
    breaks = entry.get("breaks") if isinstance(entry, dict) else None
    if not isinstance(breaks, list):
        return ""
    return ", ".join(
        f"{_format_admin_time(item.get('start'))}-{_format_admin_time(item.get('end'))}"
        for item in breaks
        if isinstance(item, dict)
    )


def _parse_breaks(raw: str, *, opens_at, closes_at, label: str) -> list[dict]:
    """``"12:00-13:00, 16:00-17:00"`` → ``[{"start": "12:00", "end": "13:00"}, ...]``.

    Recusa o que o iFood recusaria (turno sobreposto) e o que não forma turno:
    pausa fora do horário do dia, que encosta na abertura ou no fechamento, ou
    que se sobrepõe a outra.
    """
    from datetime import time as time_type

    parsed: list[tuple] = []
    for chunk in [part.strip() for part in (raw or "").split(",") if part.strip()]:
        try:
            start_raw, end_raw = (piece.strip() for piece in chunk.split("-"))
            start, end = time_type.fromisoformat(start_raw), time_type.fromisoformat(end_raw)
        except ValueError:
            raise forms.ValidationError(
                f"Em {label}, o intervalo “{chunk}” não está no formato 12:00-13:00."
            ) from None
        if start >= end:
            raise forms.ValidationError(f"Em {label}, o intervalo “{chunk}” termina antes de começar.")
        if opens_at and closes_at and not (opens_at < start and end < closes_at):
            raise forms.ValidationError(
                f"Em {label}, o intervalo “{chunk}” precisa ficar dentro do horário, "
                "sem encostar na abertura nem no fechamento."
            )
        parsed.append((start, end))
    parsed.sort()
    for (_, previous_end), (start, _) in zip(parsed, parsed[1:], strict=False):
        if start < previous_end:
            raise forms.ValidationError(f"Em {label}, dois intervalos se sobrepõem.")
    return [{"start": _format_admin_time(start), "end": _format_admin_time(end)} for start, end in parsed]


def _format_admin_time(value) -> str:
    if isinstance(value, time):
        return value.strftime("%H:%M")  # hora-ok: valor de campo de formulário e do JSON salvo
    raw = str(value or "").strip()
    if not raw:
        return ""
    return raw[:5]


def _format_admin_date(value) -> str:
    if isinstance(value, date):
        return value.isoformat()
    raw = str(value or "").strip()
    return raw[:10] if raw else ""


def _shop_defaults(instance: Shop) -> dict:
    defaults = getattr(instance, "defaults", None) or {}
    return defaults if isinstance(defaults, dict) else {}


def _calendar_entry_key(entry: dict) -> tuple[str, str]:
    """Stable identity for one date decision or closure range."""

    if entry.get("date"):
        return str(entry["date"]), ""
    return str(entry.get("from") or ""), str(entry.get("to") or "")


def _calendar_decision_entry(cleaned_data: dict) -> dict:
    starts_on = cleaned_data["starts_on"]
    ends_on = cleaned_data.get("ends_on")
    decision = cleaned_data["decision"]
    entry: dict[str, object]
    if ends_on:
        entry = {"from": starts_on.isoformat(), "to": ends_on.isoformat()}
    else:
        entry = {"date": starts_on.isoformat()}
    entry["label"] = str(cleaned_data.get("label") or "").strip()
    if decision in {"open", "special"}:
        entry["closed"] = False
    if decision == "special":
        entry["open"] = _format_admin_time(cleaned_data.get("opens_at"))
        entry["close"] = _format_admin_time(cleaned_data.get("closes_at"))
    return entry


def _replace_calendar_decision(closed_dates: list, entry: dict) -> list[dict]:
    key = _calendar_entry_key(entry)
    kept = [
        current
        for current in closed_dates
        if isinstance(current, dict) and _calendar_entry_key(current) != key
    ]
    return [*kept, entry]


def _remove_calendar_decision(closed_dates: list, *, starts_on: date, ends_on: date | None) -> list[dict]:
    key = (starts_on.isoformat(), ends_on.isoformat() if ends_on else "")
    return [
        current
        for current in closed_dates
        if isinstance(current, dict) and _calendar_entry_key(current) != key
    ]


def _q_to_reais(value_q) -> Decimal | None:
    """Cents → Reais for the admin field initial (``0``/empty → blank)."""
    try:
        cents = int(value_q)
    except (TypeError, ValueError):  # silêncio-deliberado: centavos ausentes ou ilegíveis deixam o campo em branco
        return None
    return (Decimal(cents) / 100) if cents else None


def _reais_to_q(value) -> int:
    """Reais → cents for persistence (``None``/blank → ``0`` = policy off)."""
    if value is None:
        return 0
    return int((Decimal(value) * 100).to_integral_value())


# Shop.defaults["purchase"] — política de reposição editada como campos tipados
# (dias inteiros; a dataclass PurchasePolicy é a fonte dos defaults).
DEFAULTS_PURCHASE_FIELDS = (
    ("defaults_purchase_consumption_window_days", "consumption_window_days"),
    ("defaults_purchase_review_period_days", "review_period_days"),
    ("defaults_purchase_safety_days", "safety_days"),
    ("defaults_purchase_min_lead_time_days", "min_lead_time_days"),
    ("defaults_purchase_lead_time_history_days", "lead_time_history_days"),
    ("defaults_purchase_lead_time_max_days", "lead_time_max_days"),
)

# Shop.defaults["rules"] policies edited as typed Reais fields → stored as cents.
DEFAULTS_RULE_Q_FIELDS = (
    ("defaults_rules_minimum_order_q", "minimum_order_q"),
    ("defaults_rules_delivery_minimum_q", "delivery_minimum_q"),
    ("defaults_rules_free_delivery_above_q", "free_delivery_above_q"),
)


def _parse_markup_by_collection(raw: str) -> dict[str, int]:
    """``"mercearia: 60; frios: 80"`` → ``{"mercearia": 60, "frios": 80}``, conferindo cada código."""
    from shopman.offerman.models import Collection

    result: dict[str, int] = {}
    errors: list[str] = []
    for chunk in (part.strip() for part in raw.replace("\n", ";").split(";")):
        if not chunk:
            continue
        ref, sep, value = (piece.strip() for piece in chunk.partition(":"))
        try:
            pct = int(value) if sep else None
        except ValueError:
            pct = None
        if not ref or pct is None or pct < 0 or pct > MAX_RESALE_MARKUP_PCT:
            errors.append(f"\"{chunk}\": escreva código: markup, como mercearia: 60.")
            continue
        result[ref] = pct
    unknown = sorted(set(result) - set(Collection.objects.filter(ref__in=result).values_list("ref", flat=True)))
    if unknown:
        errors.append(f"Categoria desconhecida: {', '.join(unknown)}. Use o código da coleção.")
    if errors:
        raise forms.ValidationError(errors)
    return result


#: Teto de cada tempo da encomenda na Cozinha: o da política, que o painel do
#: produto do Gestor também usa.
MAX_PREORDER_KITCHEN_MINUTES = PREORDER_KITCHEN_MAX_MINUTES
MAX_NO_SHOW_MINUTES = 1440


def _parse_prep_minutes_by_sku(raw: str) -> dict[str, int]:
    """``"BAGUETE: 20; BOLO-CHOC: 90"`` → ``{"BAGUETE": 20, "BOLO-CHOC": 90}``, conferindo cada SKU."""
    from shopman.offerman.models import Product

    result: dict[str, int] = {}
    errors: list[str] = []
    for chunk in (part.strip() for part in raw.replace("\n", ";").split(";")):
        if not chunk:
            continue
        sku, sep, value = (piece.strip() for piece in chunk.partition(":"))
        try:
            minutes = int(value) if sep else None
        except ValueError:
            minutes = None
        if not sku or minutes is None or minutes < 0 or minutes > MAX_PREORDER_KITCHEN_MINUTES:
            errors.append(
                f"\"{chunk}\": escreva SKU: minutos, como BAGUETE: 20 "
                f"(de 0 a {MAX_PREORDER_KITCHEN_MINUTES} minutos)."
            )
            continue
        result[sku] = minutes
    unknown = sorted(set(result) - set(Product.objects.filter(sku__in=result).values_list("sku", flat=True)))
    if unknown:
        errors.append(f"SKU desconhecido: {', '.join(unknown)}. Use o SKU do produto no catálogo.")
    if errors:
        raise forms.ValidationError(errors)
    return result


_QUIET_HOURS_FIELDS = (
    ("start", "Silêncio: começa às", "Em branco = 20h."),
    ("end", "Silêncio: termina às", "Em branco = 8h."),
    ("reservation_until", "Reserva da sacola: vale até as", "Em branco = uma hora depois do fim do silêncio."),
)


def _defaults_form_fields() -> dict[str, forms.Field]:
    fields: dict[str, forms.Field] = {
        "defaults_notifications_backend": forms.ChoiceField(
            label="Canal padrão de notificações",
            required=False,
            choices=NOTIFICATION_BACKEND_CHOICES,
            widget=UnfoldAdminSelectWidget,
        ),
        "defaults_max_preorder_days": forms.IntegerField(
            label="Máximo de dias para encomenda",
            required=False,
            min_value=0,
            max_value=365,
            widget=UnfoldAdminIntegerFieldWidget,
        ),
        "defaults_rules_minimum_order_q": forms.DecimalField(
            label="Pedido mínimo geral (R$)",
            required=False,
            min_value=Decimal("0"),
            max_digits=8,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Mínimo para finalizar qualquer pedido. 0 ou vazio = sem mínimo.",
        ),
        "defaults_rules_delivery_minimum_q": forms.DecimalField(
            label="Pedido mínimo para entrega (R$)",
            required=False,
            min_value=Decimal("0"),
            max_digits=8,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Mínimo só para entrega (retirada nunca tem mínimo). 0 ou vazio = sem mínimo.",
        ),
        "defaults_rules_free_delivery_above_q": forms.DecimalField(
            label="Frete grátis acima de (R$)",
            required=False,
            min_value=Decimal("0"),
            max_digits=8,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Taxa de entrega zera a partir deste valor. 0 ou vazio = desligado.",
        ),
        "defaults_storefront_hide_unavailable_by_default": forms.BooleanField(
            label="Esconder indisponíveis no cardápio",
            required=False,
            widget=UnfoldBooleanSwitchWidget,
            help_text=(
                "Ligado, o cliente abre o cardápio e as coleções vendo só o que pode "
                "pedir agora. Ele ainda pode mostrar tudo pela chave \"Mostrar só "
                "disponíveis\". Desligado, os indisponíveis aparecem com o selo "
                "Indisponível e o \"Me avise\". Não muda a disponibilidade, só o que "
                "aparece."
            ),
        ),
        "defaults_storefront_address_map_confirmation_enabled": forms.BooleanField(
            label="Confirmar o ponto de entrega no mapa",
            required=False,
            widget=UnfoldBooleanSwitchWidget,
            help_text=(
                "Libera a confirmação visual do ponto de entrega no checkout da loja "
                "online e no endereço de entrega do PDV. "
                "Começa desligado: ligue primeiro para um canário e, se houver "
                "regressão, desligue este controle para o rollback imediato."
            ),
        ),
        "defaults_storefront_address_location_divergence_mode": forms.ChoiceField(
            label="Conferir endereço com a localização atual",
            required=False,
            choices=ADDRESS_LOCATION_DIVERGENCE_MODE_CHOICES,
            widget=UnfoldAdminSelectWidget,
            help_text=(
                "A localização só é consultada depois do toque do cliente. "
                "Desligado é o rollback imediato; medir registra apenas eventos agregados."
            ),
        ),
        "defaults_storefront_address_location_divergence_threshold_m": forms.IntegerField(
            label="Distância mínima para sugerir revisão (m)",
            required=True,
            min_value=100,
            max_value=10_000,
            initial=DEFAULT_THRESHOLD_M,
            widget=UnfoldAdminIntegerFieldWidget,
        ),
        "defaults_storefront_address_location_divergence_max_accuracy_m": forms.IntegerField(
            label="Imprecisão máxima aceita (m)",
            required=True,
            min_value=20,
            max_value=2_000,
            initial=DEFAULT_MAX_ACCURACY_M,
            widget=UnfoldAdminIntegerFieldWidget,
        ),
        "defaults_storefront_address_location_divergence_maximum_age_ms": forms.IntegerField(
            label="Idade máxima da localização (ms)",
            required=True,
            min_value=0,
            max_value=300_000,
            initial=DEFAULT_MAXIMUM_AGE_MS,
            widget=UnfoldAdminIntegerFieldWidget,
        ),
        "defaults_pickup_rounding_minutes": forms.IntegerField(
            label="Arredondamento dos horários",
            required=False,
            min_value=1,
            max_value=240,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=(
                "Em minutos. A hora em que cada produto costuma ficar pronto é arredondada "
                "para cima nesse passo. Ex.: com 30, 11h07 vira 11h30."
            ),
        ),
        "defaults_pickup_history_days": forms.IntegerField(
            label="Histórico usado para sugestão",
            required=False,
            min_value=0,
            max_value=365,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text="Dias de produção considerados para saber a que horas cada produto fica pronto.",
        ),
        "defaults_season_hot_months": forms.MultipleChoiceField(
            label="Meses quentes",
            required=False,
            choices=MONTH_CHOICES,
            widget=UnfoldAdminSelect2MultipleWidget,
            help_text="Em branco = sem sazonalidade quente configurada nesta loja.",
        ),
        "defaults_season_mild_months": forms.MultipleChoiceField(
            label="Meses amenos",
            required=False,
            choices=MONTH_CHOICES,
            widget=UnfoldAdminSelect2MultipleWidget,
            help_text="Em branco = sem sazonalidade amena configurada nesta loja.",
        ),
        "defaults_season_cold_months": forms.MultipleChoiceField(
            label="Meses frios",
            required=False,
            choices=MONTH_CHOICES,
            widget=UnfoldAdminSelect2MultipleWidget,
            help_text="Em branco = sem sazonalidade fria configurada nesta loja.",
        ),
        "defaults_high_demand_multiplier": forms.DecimalField(
            label="Multiplicador de alta demanda",
            required=False,
            min_value=Decimal("0"),
            max_digits=5,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Fator adimensional. Em branco = herda 1,00 (sem aumento).",
        ),
        "defaults_sales_silence_minutes": forms.IntegerField(
            label="Silêncio de vendas (minutos)",
            required=False,
            min_value=0,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=(
                "Quanto tempo sem nenhuma venda, dentro do expediente, faz o "
                "fechamento perguntar o que houve. Depende do movimento da casa: "
                "num dia de jogo grande a rua some por mais tempo e isso é normal. "
                "0 desliga a pergunta. Em branco = herda 120 minutos."
            ),
        ),
        "defaults_safety_stock_percent": forms.DecimalField(
            label="Estoque de segurança",
            required=False,
            min_value=Decimal("0"),
            max_value=Decimal("1"),
            max_digits=4,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Percentual em decimal. Ex.: 0,20 para 20%. Em branco = herda 0%.",
        ),
        "defaults_production_low_yield_threshold": forms.DecimalField(
            label="Limiar de aproveitamento baixo",
            required=False,
            min_value=Decimal("0"),
            max_value=Decimal("1"),
            max_digits=4,
            decimal_places=2,
            widget=UnfoldAdminDecimalFieldWidget,
            help_text="Proporção realizado ÷ previsto. Em branco = herda 0,80.",
        ),
        "defaults_production_default_max_started_minutes": forms.IntegerField(
            label="Tempo máximo em produção (minutos)",
            required=False,
            min_value=1,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=("Idade para uma fornada em produção ser considerada atrasada. Em branco = herda 240 minutos."),
        ),
        "defaults_production_late_check_cadence_minutes": forms.IntegerField(
            label="Cadência de nova checagem (minutos)",
            required=False,
            min_value=0,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=("Intervalo entre alertas de atraso. 0 desliga a repetição; em branco = herda 15 minutos."),
        ),
        "defaults_production_notifications_enabled": forms.ChoiceField(
            label="Notificações de produção",
            required=False,
            choices=PRODUCTION_NOTIFICATION_STATE_CHOICES,
            widget=UnfoldAdminSelectWidget,
            help_text="Em branco herda o padrão seguro: notificações desligadas.",
        ),
        "defaults_production_notification_severities": forms.MultipleChoiceField(
            label="Severidades notificadas",
            required=False,
            choices=PRODUCTION_NOTIFICATION_SEVERITY_CHOICES,
            widget=UnfoldAdminSelect2MultipleWidget,
            help_text="Em branco = herda somente Erro. Só tem efeito com notificações ativas.",
        ),
        "defaults_production_panel_delay_tolerance_minutes": forms.IntegerField(
            label="Tolerância de atraso no painel (minutos)",
            required=False,
            min_value=0,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text="Margem antes de marcar uma fornada como atrasada. Em branco = herda 15 minutos.",
        ),
        "defaults_production_panel_confirmed_ttl_minutes": forms.IntegerField(
            label="Permanência de confirmação no painel (minutos)",
            required=False,
            min_value=0,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text="Tempo de exibição de uma confirmação. Em branco = herda 30 minutos.",
        ),
        "defaults_production_order_match": forms.ChoiceField(
            label="Associação de fornada a pedido",
            required=False,
            choices=PRODUCTION_ORDER_MATCH_CHOICES,
            widget=UnfoldAdminSelectWidget,
            help_text="Em branco = herda a associação ao primeiro pedido planejado.",
        ),
    }
    fields["defaults_dynamic_collections"] = forms.Field(
        required=False,
        label="Coleções dinâmicas",
        widget=ArrayWidget(choices=(("", "—"),) + _dynamic_collection_choices()),
        help_text="Adicione as coleções na ordem em que devem aparecer no cardápio.",
    )
    for index in range(1, DEFAULTS_PICKUP_SLOT_ROWS + 1):
        fields[_defaults_pickup_field(index, "ref")] = forms.CharField(
            label=f"Slot {index} ref",
            required=False,
            widget=UnfoldAdminTextInputWidget,
        )
        fields[_defaults_pickup_field(index, "label")] = forms.CharField(
            label=f"Slot {index} rótulo",
            required=False,
            widget=UnfoldAdminTextInputWidget,
        )
        fields[_defaults_pickup_field(index, "starts_at")] = forms.TimeField(
            label=f"Slot {index} início",
            required=False,
            input_formats=["%H:%M"],
            widget=UnfoldAdminTimeWidget(format="%H:%M"),
        )
    for index in range(1, DEFAULTS_CLOSED_DATE_ROWS + 1):
        fields[_defaults_closed_date_field(index, "date")] = forms.DateField(
            label=f"Feriado {index} data",
            required=False,
            input_formats=["%Y-%m-%d"],
            widget=UnfoldAdminDateWidget(format="%Y-%m-%d"),
        )
        fields[_defaults_closed_date_field(index, "label")] = forms.CharField(
            label=f"Feriado {index} rótulo",
            required=False,
            widget=UnfoldAdminTextInputWidget,
        )
    fields["defaults_loyalty_points_per_real"] = forms.IntegerField(
        label="Pontos por R$ 1,00",
        required=False,
        min_value=0,
        max_value=1000,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text="Pontos que o cliente ganha a cada R$ 1,00 gasto. Ex.: 1 = 1 ponto por real. 0 desliga o acúmulo.",
    )
    fields["defaults_loyalty_stamps_target"] = forms.IntegerField(
        label="Carimbos para o prêmio",
        required=False,
        min_value=1,
        max_value=100,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text="Quantos carimbos completam uma cartela. Aplica-se às novas contas de fidelidade.",
    )
    fields["defaults_delivery_courier_reminder_enabled"] = forms.BooleanField(
        label="Lembrar de chamar o entregador",
        required=False,
        initial=True,
        widget=UnfoldBooleanSwitchWidget,
        help_text=(
            "Temporário, até o sistema ter histórico para chamar sozinho. No Gestor de pedidos, "
            "a entrega da casa em preparo sem entregador chamado ganha um aviso com o botão "
            "Chamar entregador. Nunca vale para entrega do iFood."
        ),
    )
    fields["defaults_delivery_courier_reminder_minutes"] = forms.IntegerField(
        label="Minutos de preparo antes do lembrete",
        required=False,
        min_value=1,
        max_value=240,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text=(
            "Conta do início do preparo (o primeiro Iniciar da Cozinha). Em branco = 10."
        ),
    )
    fields["defaults_delivery_ride_detour_km"] = forms.DecimalField(
        label="Desvio máximo para juntar (km)",
        required=False,
        min_value=0,
        max_value=20,
        decimal_places=1,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text="Quanto a corrida junta pode andar a mais que a entrega mais longe sozinha. Em branco = 2,5.",
    )
    fields["defaults_delivery_ride_saving_min_q"] = forms.DecimalField(
        label="Economia mínima para sugerir (R$)",
        required=False,
        min_value=0,
        max_value=1000,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text="A sugestão só vem marcada quando juntar economiza pelo menos isto. Em branco = R$ 3,00.",
    )
    fields["defaults_delivery_ride_saving_min_percent"] = forms.IntegerField(
        label="Economia mínima para sugerir (%)",
        required=False,
        min_value=0,
        max_value=100,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text="Vale junto com o valor em reais: as duas precisam passar. Em branco = 15%.",
    )
    fields["defaults_delivery_ride_extra_wait_minutes"] = forms.IntegerField(
        label="Espera a mais do último cliente (min)",
        required=False,
        min_value=1,
        max_value=60,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text="Quanto o cliente que fica por último pode esperar a mais por ir junto. Em branco = 10.",
    )
    fields["defaults_stock_alert_cooldown_minutes"] = forms.IntegerField(
        label="Intervalo entre avisos do mesmo alerta (min)",
        required=False,
        min_value=1,
        max_value=10080,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text=(
            "Tempo mínimo entre dois avisos do mesmo alerta de estoque baixo, "
            "para não receber uma notificação a cada venda. Em branco = padrão do sistema (60)."
        ),
    )
    fields["defaults_pos_discount_approval_threshold_q"] = forms.DecimalField(
        label="Aprovação do gerente para descontos acima de (R$)",
        required=False,
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text=(
            "No PDV, descontos acima deste valor exigem PIN do gerente. "
            "0 = todo desconto exige aprovação. Em branco = usa o padrão do sistema."
        ),
    )
    fields["defaults_pos_fiscal_toggle"] = forms.BooleanField(
        label="Oferecer emissão de NFC-e no PDV",
        required=False,
        widget=UnfoldBooleanSwitchWidget,
        help_text=(
            "Mostra o bloco 'Nota e comprovante' (CPF na nota, impressa, por e-mail) no PDV. "
            "NÃO decide se a NFC-e sai: quem decide é a regra fiscal configurada no ambiente "
            "(SHOPMAN_FISCAL_EMISSION_RESOLVER), que pode emitir mesmo com isto desligado. "
            "Também depende do adapter fiscal estar pronto."
        ),
    )
    fields["defaults_pos_cash_tolerance_percent"] = forms.DecimalField(
        label="Tolerância do caixa (% do dinheiro do dia)",
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        max_digits=5,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text=(
            "Diferença no fechamento que o gerente aceita sem alerta, em % do dinheiro que "
            "entrou na gaveta no dia, preso entre a mínima e a máxima. Em branco = padrão (0,5%). "
            "Cada terminal pode ter a sua."
        ),
    )
    fields["defaults_pos_cash_tolerance_min"] = forms.DecimalField(
        label="Tolerância mínima do caixa (R$)",
        required=False,
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text="Piso da tolerância, para dia de pouco dinheiro. Em branco = padrão (R$ 2,00).",
    )
    fields["defaults_pos_cash_tolerance_max"] = forms.DecimalField(
        label="Tolerância máxima do caixa (R$)",
        required=False,
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget,
        help_text="Teto da tolerância, para dia de muito dinheiro. Em branco = padrão (R$ 10,00).",
    )
    fields["defaults_pos_cash_difference_audience"] = forms.ChoiceField(
        label="Quem vê a diferença do caixa",
        required=False,
        choices=(
            ("owner", "Só o dono"),
            ("owner_and_closers", "O dono e quem fecha o dia (gerência)"),
        ),
        initial="owner",
        widget=UnfoldAdminSelectWidget,
        help_text=(
            "A diferença de cada turno fechado (contado menos esperado) e o veredito da "
            "tolerância, no Fim do dia do PDV. O padrão é só o dono (decisão de 30/11/2026): "
            "a gerência fecha às cegas e não confere. Soma de turnos, período e ranking "
            "seguem só com o dono, qualquer que seja a escolha."
        ),
    )
    fields["defaults_pos_scale_code_digits"] = forms.TypedChoiceField(
        label="Algarismos do código do produto na etiqueta",
        required=False,
        coerce=int,
        empty_value=None,
        choices=((4, "4"), (5, "5"), (6, "6")),
        initial=4,
        widget=UnfoldAdminSelectWidget,
        help_text=(
            "Quantos algarismos a balança imprime para o código do produto, logo depois do 2 "
            "do começo da etiqueta. O padrão das balanças de padaria (Toledo, Filizola) é 4."
        ),
    )
    fields["defaults_pos_scale_value_digits"] = forms.TypedChoiceField(
        label="Algarismos do valor na etiqueta",
        required=False,
        coerce=int,
        empty_value=None,
        choices=((5, "5"), (6, "6")),
        initial=6,
        widget=UnfoldAdminSelectWidget,
        help_text=(
            "Quantos algarismos tem o valor da peça, em centavos, logo antes do último "
            "algarismo da etiqueta (o verificador). O padrão é 6."
        ),
    )
    fields["defaults_running_low_percent"] = forms.IntegerField(
        label="Avisar que está acabando (%)",
        required=False,
        min_value=0,
        max_value=100,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text=(
            "Quando restar esta parte do que o dia teve, o PDV mostra o saldo no botão do produto "
            "e a Cozinha avisa as últimas unidades. Ex.: 20% de 30 pães avisa a partir de 6; de 6 "
            "pães, a partir de 2 (arredonda para cima). Vale para todo produto sem porcentagem "
            "própria no Catálogo. 0 desliga. Em branco = 20%."
        ),
    )
    fields["defaults_pos_late_fiscal_emission_days"] = forms.IntegerField(
        label="Emissão avulsa de NFC-e: dias depois da venda",
        required=False,
        min_value=0,
        max_value=30,
        widget=UnfoldAdminIntegerFieldWidget,
        help_text=(
            "Até quando o gerente pode mandar emitir, pelas Últimas vendas do PDV, a nota de uma "
            "venda que não a pediu. 0 = só no mesmo dia da venda; 1 = até o dia seguinte; e assim "
            "por diante. Em branco = mesmo dia. A nota sai com a data e a hora da emissão."
        ),
    )
    tier_help = {
        "silver": "Pontos acumulados (na vida toda) para o cliente chegar ao nível Prata.",
        "gold": "Pontos acumulados para chegar ao nível Ouro.",
        "platinum": "Pontos acumulados para chegar ao nível Platina.",
    }
    for name in DEFAULTS_LOYALTY_TIERS:
        fields[_defaults_loyalty_tier_field(name)] = forms.IntegerField(
            label=f"Nível {TIER_LABELS[name]} a partir de",
            required=False,
            min_value=1,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=tier_help[name],
        )
    purchase_labels = {
        "consumption_window_days": "Janela de consumo (dias)",
        "review_period_days": "Período de revisão (dias)",
        "safety_days": "Margem de segurança (dias)",
        "min_lead_time_days": "Prazo mínimo de entrega (dias)",
        "lead_time_history_days": "Histórico de prazo de entrega (dias)",
        "lead_time_max_days": "Teto do prazo de entrega (dias)",
    }
    purchase_help = {
        "consumption_window_days": (
            "Dias de movimento do estoque usados para calcular o consumo médio diário de cada insumo."
        ),
        "review_period_days": (
            "De quantos em quantos dias as compras são revisadas. Entra no limiar "
            "de reposição e na quantidade sugerida."
        ),
        "safety_days": (
            "Dias extras de consumo cobertos pela sugestão, como folga contra atraso e pico. 0 desliga a folga."
        ),
        "min_lead_time_days": (
            "Piso do prazo quando o insumo não tem histórico de entrega nem prazo cadastrado no fornecedor."
        ),
        "lead_time_history_days": (
            "Janela do histórico pedido → entrega usada para calcular o prazo real de cada insumo (mediana)."
        ),
        "lead_time_max_days": ("Entregas que demoraram mais que isso são descartadas como ruído no cálculo do prazo."),
    }
    for field_name, key in DEFAULTS_PURCHASE_FIELDS:
        fields[field_name] = forms.IntegerField(
            label=purchase_labels[key],
            required=False,
            min_value=POLICY_MINIMUMS[key],
            max_value=365,
            widget=UnfoldAdminIntegerFieldWidget,
            help_text=purchase_help[key] + " Em branco = padrão do sistema.",
        )
    fields["defaults_purchase_receive_position_resale"] = forms.ChoiceField(
        label="Onde a revenda é recebida",
        required=False,
        choices=[("", "Padrão: a loja (vitrine)")],
        widget=UnfoldAdminSelectWidget,
        help_text="Posição que conta para a venda. A geleia recebida já aparece na loja e no PDV.",
    )
    fields["defaults_purchase_receive_position_material"] = forms.ChoiceField(
        label="Onde o insumo é recebido",
        required=False,
        choices=[("", "Padrão: o depósito")],
        widget=UnfoldAdminSelectWidget,
        help_text="Posição de estoque que não vende, de onde a Produção consome. A massa e o creme feitos aqui também vão para lá.",
    )
    fields["defaults_purchase_resale_markup_pct"] = forms.IntegerField(
        label="Markup padrão da revenda (%)",
        required=False,
        min_value=0,
        max_value=MAX_RESALE_MARKUP_PCT,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_RESALE_MARKUP_PCT)}),
        help_text=(
            "Sugere o preço ao ligar \"Permitir revenda\" no Compras: preço = custo × (1 + markup). "
            "50% vira custo × 1,5; 150% vira custo × 2,5. A sugestão sobe até o real inteiro "
            f"e o operador pode mudar. Em branco = {DEFAULT_RESALE_MARKUP_PCT}%."
        ),
    )
    fields["defaults_purchase_resale_markup_by_collection"] = forms.CharField(
        label="Markup por categoria (%)",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "mercearia: 60; frios: 80"}),
        help_text=(
            "Categoria é a coleção principal do produto (use o código da coleção). "
            "Separe por ponto e vírgula. Categoria fora da lista usa o markup padrão."
        ),
    )
    fields["defaults_preorder_kitchen_lead_minutes"] = forms.IntegerField(
        label="Antecedência da encomenda na Cozinha (min)",
        required=False,
        min_value=0,
        max_value=MAX_PREORDER_KITCHEN_MINUTES,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_LEAD_MINUTES)}),
        help_text=(
            "Folga somada ao preparo. Com 15 min de antecedência e 30 min de preparo, a encomenda "
            "combinada para as 17h chega à Cozinha às 16h15. "
            f"Em branco = {DEFAULT_LEAD_MINUTES} min."
        ),
    )
    fields["defaults_preorder_kitchen_default_prep_minutes"] = forms.IntegerField(
        label="Preparo padrão da encomenda (min)",
        required=False,
        min_value=0,
        max_value=MAX_PREORDER_KITCHEN_MINUTES,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_PREP_MINUTES)}),
        help_text=(
            "Vale para todo produto que não tem preparo próprio na lista ao lado. "
            f"Em branco = {DEFAULT_PREP_MINUTES} min."
        ),
    )
    fields["defaults_preorder_kitchen_prep_minutes_by_sku"] = forms.CharField(
        label="Preparo por produto (min)",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "BAGUETE: 20; BOLO-CHOC: 90"}),
        help_text=(
            "SKU e minutos de preparo, separados por ponto e vírgula. Encomenda com vários produtos "
            "usa o maior preparo entre eles. Produto fora da lista usa o preparo padrão."
        ),
    )
    fields["defaults_no_show_tolerance_minutes"] = forms.IntegerField(
        label="Tolerância depois da hora combinada (min)",
        required=False,
        min_value=0,
        max_value=MAX_NO_SHOW_MINUTES,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_TOLERANCE_MINUTES)}),
        help_text=(
            "Quanto a casa espera antes de poder marcar um pedido como não retirado. Com 60 min, a "
            "retirada combinada para as 17h libera às 18h. Pedido sem hora combinada conta a partir "
            f"de quando ficou pronto. Em branco = {DEFAULT_TOLERANCE_MINUTES} min."
        ),
    )
    fields["defaults_no_show_cutoff_minutes_before_close"] = forms.IntegerField(
        label="Corte do pedido pago: minutos antes de fechar",
        required=False,
        min_value=0,
        max_value=MAX_NO_SHOW_MINUTES,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_CUTOFF_MINUTES_BEFORE_CLOSE)}),
        help_text=(
            "Pedido pago só pode ser marcado como não retirado a partir do corte do dia combinado: "
            "o fechamento da loja menos estes minutos. "
            f"Em branco = {DEFAULT_CUTOFF_MINUTES_BEFORE_CLOSE} (o corte é o fechamento)."
        ),
    )
    fields["defaults_no_show_paid_waits_cutoff"] = forms.BooleanField(
        label="Pedido pago espera o corte do dia",
        required=False,
        widget=UnfoldBooleanSwitchWidget,
        help_text=(
            "Ligado, o pedido pago só libera no corte do dia combinado, conforme os Termos do serviço "
            "(\"até o fim do expediente\"). Desligado, o pago segue a mesma tolerância do não pago."
        ),
    )
    fields["defaults_cest_reader_url"] = forms.CharField(
        label="Endereço do leitor do CEST",
        required=False,
        max_length=200,
        widget=UnfoldAdminTextInputWidget,
        help_text=(
            "O serviço nosso em São Paulo que lê a tabela no site do CONFAZ. Em branco, os avisos do Catálogo seguem "
            "a última tabela que chegou."
        ),
    )
    for key, label, help_text in _QUIET_HOURS_FIELDS:
        fields[f"defaults_quiet_hours_{key}"] = forms.TimeField(
            label=label,
            required=False,
            input_formats=["%H:%M"],
            widget=UnfoldAdminTimeWidget(format="%H:%M"),
            help_text=help_text,
        )
    fields["defaults_marketing_whatsapp_minimum_audience"] = forms.IntegerField(
        label="Mínimo de pessoas elegíveis numa campanha de WhatsApp",
        required=False,
        min_value=WHATSAPP_MINIMUM_AUDIENCE_FLOOR,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_WHATSAPP_MINIMUM_AUDIENCE)}),
        error_messages={
            "invalid": "Informe um número inteiro de pessoas (1 ou mais).",
            "min_value": "O mínimo aceito é 1 pessoa: uma campanha precisa ter para quem ir.",
        },
        help_text=(
            "A campanha geral por WhatsApp só é aprovada com pelo menos este número de "
            "pessoas elegíveis. Aumentar impede que uma campanha “geral” mire uma pessoa "
            "só. Começa em 1 de propósito, para o início da operação. Não vale no ensaio "
            f"(canário). Em branco = {DEFAULT_WHATSAPP_MINIMUM_AUDIENCE}."
        ),
    )
    fields["defaults_marketing_ceremony_audience_percent"] = forms.DecimalField(
        label="Cerimônia a partir de (% da base)",
        required=False,
        min_value=Decimal("0"),
        max_value=Decimal("100"),
        max_digits=5,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget(
            attrs={"placeholder": str(DEFAULT_CEREMONY_AUDIENCE_PERCENT)}
        ),
        help_text=(
            "Um disparo de mensagem pede frase digitada e senha quando alcança esta "
            "fatia da base de clientes. Proporção em vez de número fixo porque um "
            "número fixo só está certo para um tamanho de base. Em branco = "
            f"{DEFAULT_CEREMONY_AUDIENCE_PERCENT}%."
        ),
    )
    fields["defaults_marketing_ceremony_spend_limit_q"] = forms.DecimalField(
        label="Cerimônia a partir de (R$ de gasto)",
        required=False,
        min_value=Decimal("0"),
        max_digits=8,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget(
            attrs={"placeholder": str(DEFAULT_CEREMONY_SPEND_LIMIT_Q // 100)}
        ),
        help_text=(
            "O outro lado da mesma pergunta: quanto o disparo pode custar antes de pedir "
            "senha. Vale o que chegar primeiro, este teto ou a fatia acima. Em branco = "
            f"R$ {DEFAULT_CEREMONY_SPEND_LIMIT_Q // 100},00. ⚠️ Palpite: confirme com o "
            "que a casa aceita gastar num disparo."
        ),
    )
    fields["defaults_marketing_direct_message_cost_q"] = forms.DecimalField(
        label="Custo de uma mensagem (R$)",
        required=False,
        min_value=Decimal("0"),
        max_digits=6,
        decimal_places=2,
        widget=UnfoldAdminDecimalFieldWidget(attrs={"placeholder": "0,07"}),
        help_text=(
            "Quanto o provedor cobra por mensagem de campanha entregue. Só mensagem "
            "custa; postagem em Instagram, Facebook ou Google não tem custo por pessoa. "
            "⚠️ Palpite: o preço real está no contrato com a Meta/ManyChat e muda por "
            "categoria de modelo. Deixe arredondado para cima: custo superestimado faz o "
            "teto de gasto morder antes, nunca depois."
        ),
    )
    fields["defaults_marketing_ceremony_recipient_floor"] = forms.IntegerField(
        label="Piso da cerimônia (pessoas)",
        required=False,
        min_value=1,
        widget=UnfoldAdminIntegerFieldWidget(
            attrs={"placeholder": str(DEFAULT_CEREMONY_RECIPIENT_FLOOR)}
        ),
        help_text=(
            "O limiar nunca fica abaixo deste número, e é ele que responde enquanto a "
            "base for pequena ou desconhecida: o cálculo falha fechado, pedindo mais "
            f"cerimônia, nunca menos. Em branco = {DEFAULT_CEREMONY_RECIPIENT_FLOOR} "
            "pessoas. ⚠️ Palpite."
        ),
    )
    fields["defaults_marketing_ceremony_dual_control_multiple"] = forms.IntegerField(
        label="Duas pessoas a partir de (× o limiar)",
        required=False,
        min_value=1,
        widget=UnfoldAdminIntegerFieldWidget(
            attrs={"placeholder": str(DEFAULT_CEREMONY_DUAL_CONTROL_MULTIPLE)}
        ),
        help_text=(
            "Quantas vezes o limiar acima para o disparo exigir também o aplicativo "
            "autenticador e a confirmação de uma segunda pessoa. Em branco = "
            f"{DEFAULT_CEREMONY_DUAL_CONTROL_MULTIPLE}×."
        ),
    )
    percent_errors = {
        "invalid": "Informe um percentual inteiro, de 1 a 100.",
        # ``%%``: a mensagem de min/max passa por ``%`` com os parâmetros do Django.
        "min_value": "O menor percentual aceito é 1%%.",
        "max_value": "O maior percentual aceito é 100%%.",
    }
    fields["defaults_operator_capacity_attention_percent"] = forms.IntegerField(
        label="Atenção a partir de (% da capacidade)",
        required=False,
        min_value=PERCENT_FLOOR,
        max_value=PERCENT_CEILING,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_ATTENTION_PERCENT)}),
        error_messages=percent_errors,
        help_text=(
            "Acima deste uso de memória ou CPU, o indicador de capacidade no rail dos apps "
            f"fica âmbar. Não gera aviso. Em branco = {DEFAULT_ATTENTION_PERCENT}%."
        ),
    )
    fields["defaults_operator_capacity_critical_percent"] = forms.IntegerField(
        label="Crítico a partir de (% da capacidade)",
        required=False,
        min_value=PERCENT_FLOOR,
        max_value=PERCENT_CEILING,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_CRITICAL_PERCENT)}),
        error_messages=percent_errors,
        help_text=(
            "Acima deste uso o indicador fica vermelho e, se continuar pelo tempo abaixo, "
            f"o gestor recebe um alerta crítico. Em branco = {DEFAULT_CRITICAL_PERCENT}%."
        ),
    )
    fields["defaults_operator_capacity_sustain_minutes"] = forms.IntegerField(
        label="Avisar depois de quantos minutos acima do crítico",
        required=False,
        min_value=SUSTAIN_MINUTES_FLOOR,
        max_value=SUSTAIN_MINUTES_CEILING,
        widget=UnfoldAdminIntegerFieldWidget(attrs={"placeholder": str(DEFAULT_SUSTAIN_MINUTES)}),
        error_messages={
            "invalid": "Informe um número inteiro de minutos, de 1 a 60.",
            "min_value": "O mínimo é 1 minuto.",
            "max_value": "O máximo é 60 minutos: mais que isso, o aviso chega depois do movimento.",
        },
        help_text=(
            "Um pico curto (abrir o caixa, um relatório pesado) não vira alarme: o uso "
            "precisa ficar acima do crítico por este tempo. O alerta se resolve sozinho "
            "quando o uso volta a ficar abaixo da atenção pelo mesmo tempo. "
            f"Em branco = {DEFAULT_SUSTAIN_MINUTES} min."
        ),
    )
    return fields


OPERATOR_CAPACITY_FIELDS = (
    ("defaults_operator_capacity_attention_percent", "attention_percent", DEFAULT_ATTENTION_PERCENT),
    ("defaults_operator_capacity_critical_percent", "critical_percent", DEFAULT_CRITICAL_PERCENT),
    ("defaults_operator_capacity_sustain_minutes", "sustain_minutes", DEFAULT_SUSTAIN_MINUTES),
)


# ── Integrações (seleção de adapters tipada com dropdowns) ──────────────────

# Módulos em shopman.shop.adapters que não são adapters selecionáveis por tipo.
_ADAPTER_EXCLUDE = {"payment_types", "catalog_projection_ifood", "otp_manychat", "kds", "pos", "alert"}


def _adapter_choices(prefix: str) -> list[tuple[str, str]]:
    """Descobre os adapters disponíveis por prefixo (ex.: 'payment_')."""
    import pkgutil

    import shopman.shop.adapters as adapters_pkg

    choices: list[tuple[str, str]] = []
    for info in pkgutil.iter_modules(adapters_pkg.__path__):
        name = info.name
        if name.startswith("_") or name in _ADAPTER_EXCLUDE:
            continue
        if name.startswith(prefix):
            label = name[len(prefix) :].replace("_", " ").title() or name
            choices.append((f"shopman.shop.adapters.{name}", label))
    return sorted(choices)


def _integrations_form_fields() -> dict[str, forms.Field]:
    blank = [("", "Herda do sistema")]
    return {
        "integrations_payment_pix": forms.ChoiceField(
            label="Provedor de PIX",
            required=False,
            choices=blank + _adapter_choices("payment_"),
            widget=UnfoldAdminSelectWidget,
            help_text="Gateway que processa cobranças PIX. Em branco = padrão do sistema.",
        ),
        "integrations_payment_card": forms.ChoiceField(
            label="Provedor de cartão",
            required=False,
            choices=blank + _adapter_choices("payment_"),
            widget=UnfoldAdminSelectWidget,
            help_text="Gateway que processa cartão. Em branco = padrão do sistema.",
        ),
        "integrations_notification_default": forms.ChoiceField(
            label="Provedor de notificação",
            required=False,
            choices=blank + _adapter_choices("notification_"),
            widget=UnfoldAdminSelectWidget,
            help_text="Canal padrão de envio de notificações. Em branco = padrão do sistema.",
        ),
        "integrations_fiscal": forms.ChoiceField(
            label="Provedor fiscal",
            required=False,
            choices=blank + _adapter_choices("fiscal_"),
            widget=UnfoldAdminSelectWidget,
            help_text="Emissor fiscal (NFC-e). Em branco = desligado/padrão do sistema.",
        ),
        "integrations_manychat_live_chat_account": forms.CharField(
            label="Conta do ManyChat (Live Chat)",
            required=False,
            max_length=64,
            validators=[RegexValidator(r"^[A-Za-z0-9_-]+$", "Só letras, números, - e _ (ex.: fb486126).")],
            widget=UnfoldAdminTextInputWidget,
            help_text=(
                "O trecho do endereço da Caixa de Entrada do ManyChat logo depois de app.manychat.com/ "
                "(ex.: fb486126). Com ele, o aviso de atendimento traz o botão Responder no Live Chat, "
                "que abre a conversa do cliente. Em branco, o aviso traz só Abrir conversa."
            ),
        ),
    }


def _production_suggestion_defaults(defaults: dict) -> dict:
    """Leitura de ``defaults["production"]["suggestion"]`` (dict vazio se ausente)."""
    production_cfg = defaults.get("production")
    if not isinstance(production_cfg, dict):
        return {}
    suggestion = production_cfg.get("suggestion")
    return suggestion if isinstance(suggestion, dict) else {}


def _months_to_choice(months) -> list[str]:
    """Stored ``list[int]`` → ``list[str]`` para o MultipleChoiceField."""
    if not isinstance(months, (list, tuple)):
        return []
    return [str(month) for month in months]


def _choice_to_months(values) -> list[int]:
    """Selecionados (``list[str]``) → ``list[int]`` ordenados para persistir."""
    if not values:
        return []
    months: list[int] = []
    for value in values:
        try:
            month = int(value)
        except (TypeError, ValueError):  # silêncio-deliberado: o campo de escolha só oferece meses; o resto não é mês
            continue
        if 1 <= month <= 12 and month not in months:
            months.append(month)
    return sorted(months)


def _defaults_pickup_admin_rows() -> tuple[tuple[str, str, str], ...]:
    return tuple(
        (
            _defaults_pickup_field(index, "ref"),
            _defaults_pickup_field(index, "label"),
            _defaults_pickup_field(index, "starts_at"),
        )
        for index in range(1, DEFAULTS_PICKUP_SLOT_ROWS + 1)
    )


class ShopForm(forms.ModelForm):
    opening_hours_monday_status = forms.ChoiceField(
        label="Segunda",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_monday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_monday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_tuesday_status = forms.ChoiceField(
        label="Terça",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_tuesday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_tuesday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_wednesday_status = forms.ChoiceField(
        label="Quarta",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_wednesday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_wednesday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_thursday_status = forms.ChoiceField(
        label="Quinta",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_thursday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_thursday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_friday_status = forms.ChoiceField(
        label="Sexta",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_friday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_friday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_saturday_status = forms.ChoiceField(
        label="Sábado",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_saturday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_saturday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_sunday_status = forms.ChoiceField(
        label="Domingo",
        choices=OPENING_STATUS_CHOICES,
        widget=UnfoldAdminSelectWidget,
    )
    opening_hours_sunday_open = forms.TimeField(
        label="Abre",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_sunday_close = forms.TimeField(
        label="Fecha",
        required=False,
        input_formats=["%H:%M"],
        widget=UnfoldAdminTimeWidget(format="%H:%M"),
    )
    opening_hours_monday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_tuesday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_wednesday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_thursday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_friday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_saturday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )
    opening_hours_sunday_breaks = forms.CharField(
        label="Intervalos",
        required=False,
        widget=UnfoldAdminTextInputWidget(attrs={"placeholder": "Nenhum"}),
        help_text=OPENING_BREAKS_HELP,
    )

    # Lista de URLs editada como inputs add/remove (ArrayWidget). Declarado
    # explicitamente para entregar a lista crua ao widget — o JSONField default
    # serializaria para string e o ArrayWidget quebraria no split por vírgula.
    social_links = forms.Field(label="Redes sociais", required=False, widget=ArrayWidget())

    # Justificativas de cancelamento/recusa — mesma edição add/remove (ArrayWidget).

    locals().update(_defaults_form_fields())
    locals().update(_integrations_form_fields())
    locals().update(ai_routes.form_fields())

    class Meta:
        model = Shop
        fields = "__all__"
        # A ajuda do modelo ainda fala de ligar; a chave não liga (``clean_pos_offline_sale_enabled``).
        help_texts = {"pos_offline_sale_enabled": OFFLINE_SALE_WITHOUT_EMITTER}
        widgets = {
            "primary_color": UnfoldAdminColorInputWidget,
            "secondary_color": UnfoldAdminColorInputWidget,
            "accent_color": UnfoldAdminColorInputWidget,
            "neutral_color": UnfoldAdminColorInputWidget,
            "neutral_dark_color": UnfoldAdminColorInputWidget,
            "heading_font": FontPreviewWidget(sample_text="Aa Bb Cc. O sabor que encanta"),
            "body_font": FontPreviewWidget(
                sample_text="O p\u00e3o fresco de cada dia, feito com amor e tradi\u00e7\u00e3o."
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields.pop("opening_hours", None)
        self.fields.pop("defaults", None)
        self.fields.pop("integrations", None)

        if "incident_remedies_mode" in self.fields:
            # Opcional no form: salvar a página sem mexer nele (ou um POST antigo, sem
            # o campo) mantém o modo gravado. Ver ``clean_incident_remedies_mode``.
            self.fields["incident_remedies_mode"].required = False

        if "social_links" in self.fields:
            self.fields["social_links"].required = False
            self.fields["social_links"].help_text = (
                "Adicione uma rede por vez (URL completa, ex.: https://instagram.com/sualoja). "
                "O ícone é detectado automaticamente."
            )

        opening_hours = getattr(self.instance, "opening_hours", None) or {}
        if not isinstance(opening_hours, dict):
            opening_hours = {}

        if _opening_field("monday", "status") in self.fields:
            for day, _label in OPENING_HOUR_DAYS:
                entry = opening_hours.get(day) if isinstance(opening_hours.get(day), dict) else {}
                opens_at = _format_admin_time(entry.get("open"))
                closes_at = _format_admin_time(entry.get("close"))
                self.fields[_opening_field(day, "status")].initial = "open" if opens_at and closes_at else "closed"
                self.fields[_opening_field(day, "open")].initial = opens_at
                self.fields[_opening_field(day, "close")].initial = closes_at
                self.fields[_opening_field(day, "breaks")].initial = _format_breaks(entry)

        self._set_defaults_initial(_shop_defaults(self.instance))
        self._set_integrations_initial(getattr(self.instance, "integrations", None) or {})
        ai_routes.set_initial(self)

    def clean_pos_offline_sale_enabled(self):
        """A página do PDV não salva com a venda sem conexão ligada, nem a ligada antes da trava."""
        value = self.cleaned_data.get("pos_offline_sale_enabled")
        if value:
            raise forms.ValidationError(OFFLINE_SALE_WITHOUT_EMITTER)
        return value

    def clean_defaults_cest_reader_url(self) -> str:
        from shopman.shop.services.fiscal_sources import reader_url

        try:
            return reader_url(self.cleaned_data.get("defaults_cest_reader_url"))
        except ValueError as error:
            raise forms.ValidationError(
                "Use o endereço que o Google deu ao serviço, como https://nome-123.southamerica-east1.run.app."
            ) from error

    def clean_incident_remedies_mode(self):
        """Vazio ou ausente mantém o modo da loja; sem modo gravado, o padrão do modelo ("on")."""
        value = self.cleaned_data.get("incident_remedies_mode")
        if value:
            return value
        current = getattr(self.instance, "incident_remedies_mode", "") if self.instance.pk else ""
        return current or Shop._meta.get_field("incident_remedies_mode").default

    def _set_integrations_initial(self, integrations: dict) -> None:
        if not isinstance(integrations, dict):
            integrations = {}
        if self._has("integrations_manychat_live_chat_account"):
            manychat = integrations.get("manychat") if isinstance(integrations.get("manychat"), dict) else {}
            self.fields["integrations_manychat_live_chat_account"].initial = manychat.get("live_chat_account") or ""
        if not self._has("integrations_payment_pix"):
            return
        payment = integrations.get("payment") if isinstance(integrations.get("payment"), dict) else {}
        notif = integrations.get("notification") if isinstance(integrations.get("notification"), dict) else {}
        mapping = {
            "integrations_payment_pix": payment.get("pix"),
            "integrations_payment_card": payment.get("card"),
            "integrations_notification_default": notif.get("default"),
            "integrations_fiscal": integrations.get("fiscal"),
        }
        for field_name, value in mapping.items():
            value = value or ""
            field = self.fields[field_name]
            # Preserva caminho custom (vindo de settings/JSON) que não esteja na
            # lista descoberta, para o select não perdê-lo silenciosamente.
            if value and value not in {choice[0] for choice in field.choices}:
                field.choices = list(field.choices) + [(value, value)]
            field.initial = value

    def _set_defaults_initial(self, defaults: dict) -> None:
        menu = defaults.get("menu") if isinstance(defaults.get("menu"), dict) else {}
        notifications = defaults.get("notifications") if isinstance(defaults.get("notifications"), dict) else {}
        pickup_config = (
            defaults.get("pickup_slot_config") if isinstance(defaults.get("pickup_slot_config"), dict) else {}
        )
        production_suggestion = _production_suggestion_defaults(defaults)
        seasons = production_suggestion.get("seasons") if isinstance(production_suggestion.get("seasons"), dict) else {}

        if self._has("defaults_dynamic_collections"):
            self.fields["defaults_dynamic_collections"].initial = list(menu.get("dynamic_collections") or [])
        if self._has("defaults_notifications_backend"):
            self.fields["defaults_notifications_backend"].initial = notifications.get("backend") or "console"
        if self._has("defaults_max_preorder_days"):
            self.fields["defaults_max_preorder_days"].initial = defaults.get("max_preorder_days", 30)
        if self._has("defaults_pickup_rounding_minutes"):
            self.fields["defaults_pickup_rounding_minutes"].initial = pickup_config.get("rounding_minutes", 30)
            self.fields["defaults_pickup_history_days"].initial = pickup_config.get("history_days", 30)
        if self._has("defaults_season_hot_months"):
            self.fields["defaults_season_hot_months"].initial = _months_to_choice(seasons.get("hot"))
            self.fields["defaults_season_mild_months"].initial = _months_to_choice(seasons.get("mild"))
            self.fields["defaults_season_cold_months"].initial = _months_to_choice(seasons.get("cold"))
        if self._has("defaults_high_demand_multiplier"):
            self.fields["defaults_high_demand_multiplier"].initial = production_suggestion.get("high_demand_multiplier")
            self.fields["defaults_safety_stock_percent"].initial = production_suggestion.get("safety_stock_percent")

        if self._has("defaults_sales_silence_minutes"):
            production = defaults.get("production") if isinstance(defaults.get("production"), dict) else {}
            episodes_cfg = production.get("episodes") if isinstance(production.get("episodes"), dict) else {}
            self.fields["defaults_sales_silence_minutes"].initial = episodes_cfg.get("sales_silence_minutes")

        if self._has("defaults_production_low_yield_threshold"):
            production = defaults.get("production") if isinstance(defaults.get("production"), dict) else {}
            alerts_cfg = production.get("alerts") if isinstance(production.get("alerts"), dict) else {}
            notifications_cfg = (
                production.get("notifications") if isinstance(production.get("notifications"), dict) else {}
            )
            panel_cfg = production.get("panel") if isinstance(production.get("panel"), dict) else {}
            self.fields["defaults_production_low_yield_threshold"].initial = alerts_cfg.get("low_yield_threshold")
            self.fields["defaults_production_default_max_started_minutes"].initial = alerts_cfg.get(
                "default_max_started_minutes"
            )
            self.fields["defaults_production_late_check_cadence_minutes"].initial = alerts_cfg.get(
                "late_check_cadence_minutes"
            )
            if "enabled" in notifications_cfg:
                self.fields["defaults_production_notifications_enabled"].initial = (
                    "enabled" if notifications_cfg["enabled"] else "disabled"
                )
            self.fields["defaults_production_notification_severities"].initial = list(
                notifications_cfg.get("severities") or []
            )
            self.fields["defaults_production_panel_delay_tolerance_minutes"].initial = panel_cfg.get(
                "delay_tolerance_minutes"
            )
            self.fields["defaults_production_panel_confirmed_ttl_minutes"].initial = panel_cfg.get(
                "confirmed_ttl_minutes"
            )
            self.fields["defaults_production_order_match"].initial = production.get("order_match") or ""

        if self._has(DEFAULTS_RULE_Q_FIELDS[0][0]):
            rules = defaults.get("rules") if isinstance(defaults.get("rules"), dict) else {}
            for field_name, key in DEFAULTS_RULE_Q_FIELDS:
                self.fields[field_name].initial = _q_to_reais(rules.get(key))

        if self._has("defaults_storefront_hide_unavailable_by_default"):
            storefront = defaults.get("storefront") if isinstance(defaults.get("storefront"), dict) else {}
            self.fields["defaults_storefront_hide_unavailable_by_default"].initial = bool(
                storefront.get("hide_unavailable_by_default", False)
            )

        if self._has("defaults_storefront_address_map_confirmation_enabled"):
            storefront = defaults.get("storefront") if isinstance(defaults.get("storefront"), dict) else {}
            self.fields["defaults_storefront_address_map_confirmation_enabled"].initial = bool(
                storefront.get("address_map_confirmation_enabled", False)
            )
            divergence = (
                storefront.get("address_location_divergence")
                if isinstance(storefront.get("address_location_divergence"), dict)
                else {}
            )
            mode = divergence.get("mode")
            self.fields["defaults_storefront_address_location_divergence_mode"].initial = (
                mode if mode in ADDRESS_LOCATION_DIVERGENCE_MODES else "off"
            )
            self.fields["defaults_storefront_address_location_divergence_threshold_m"].initial = (
                divergence.get("threshold_m", DEFAULT_THRESHOLD_M)
            )
            self.fields["defaults_storefront_address_location_divergence_max_accuracy_m"].initial = (
                divergence.get("max_accuracy_m", DEFAULT_MAX_ACCURACY_M)
            )
            self.fields["defaults_storefront_address_location_divergence_maximum_age_ms"].initial = (
                divergence.get("maximum_age_ms", DEFAULT_MAXIMUM_AGE_MS)
            )

        if self._has("defaults_pos_discount_approval_threshold_q"):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            threshold_q = pos_cfg.get("discount_approval_threshold_q")
            if threshold_q is not None:
                self.fields["defaults_pos_discount_approval_threshold_q"].initial = Decimal(int(threshold_q)) / 100

        if self._has("defaults_pos_fiscal_toggle"):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            self.fields["defaults_pos_fiscal_toggle"].initial = bool(pos_cfg.get("fiscal_toggle", False))

        if self._has("defaults_pos_cash_tolerance_percent"):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            tolerance = pos_cfg.get("cash_tolerance") if isinstance(pos_cfg.get("cash_tolerance"), dict) else {}
            if tolerance.get("percent") not in (None, ""):
                self.fields["defaults_pos_cash_tolerance_percent"].initial = Decimal(str(tolerance["percent"]))
            for field_name, key in (
                ("defaults_pos_cash_tolerance_min", "min_q"),
                ("defaults_pos_cash_tolerance_max", "max_q"),
            ):
                if isinstance(tolerance.get(key), int):
                    self.fields[field_name].initial = Decimal(int(tolerance[key])) / 100

        if self._has("defaults_pos_cash_difference_audience"):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            audience = pos_cfg.get("cash_difference_audience")
            self.fields["defaults_pos_cash_difference_audience"].initial = (
                audience if audience in ("owner", "owner_and_closers") else "owner"
            )

        if self._has("defaults_pos_scale_code_digits"):
            from shopman.shop.services import weighed_sale

            scale_label = weighed_sale.parse_scale_label(defaults)
            self.fields["defaults_pos_scale_code_digits"].initial = scale_label["code_digits"]
            self.fields["defaults_pos_scale_value_digits"].initial = scale_label["value_digits"]

        if self._has("defaults_running_low_percent"):
            from shopman.shop.services import running_low

            block = defaults.get(running_low.BLOCK) if isinstance(defaults.get(running_low.BLOCK), dict) else {}
            # Mostra o GRAVADO; ausente fica em branco (= 20%, dito na ajuda).
            self.fields["defaults_running_low_percent"].initial = running_low.coerce_percent(block.get("percent"))

        if self._has("defaults_pos_late_fiscal_emission_days"):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            # Mostra o GRAVADO; ausente fica em branco (= mesmo dia, dito na ajuda).
            self.fields["defaults_pos_late_fiscal_emission_days"].initial = pos_cfg.get("late_fiscal_emission_days")

        if self._has("defaults_cest_reader_url"):
            self.fields["defaults_cest_reader_url"].initial = (defaults.get("fiscal_sources") or {}).get("cest_reader_url")

        if self._has("defaults_quiet_hours_start"):
            quiet = defaults.get("quiet_hours") if isinstance(defaults.get("quiet_hours"), dict) else {}
            for key, _label, _help in _QUIET_HOURS_FIELDS:
                self.fields[f"defaults_quiet_hours_{key}"].initial = quiet.get(key)

        if self._has("defaults_marketing_whatsapp_minimum_audience"):
            marketing = defaults.get("marketing") if isinstance(defaults.get("marketing"), dict) else {}
            # Mostra o que está GRAVADO; ausente fica em branco com o padrão no
            # placeholder — salvar a página por outro motivo não congela o padrão.
            self.fields["defaults_marketing_whatsapp_minimum_audience"].initial = marketing.get(
                "whatsapp_minimum_audience"
            )

        if self._has("defaults_marketing_ceremony_audience_percent"):
            marketing = defaults.get("marketing") if isinstance(defaults.get("marketing"), dict) else {}
            stored_percent = marketing.get("ceremony_audience_percent")
            self.fields["defaults_marketing_ceremony_audience_percent"].initial = (
                Decimal(str(stored_percent)) if stored_percent is not None else None
            )
            self.fields["defaults_marketing_ceremony_recipient_floor"].initial = marketing.get(
                "ceremony_recipient_floor"
            )
            self.fields["defaults_marketing_ceremony_dual_control_multiple"].initial = marketing.get(
                "ceremony_dual_control_multiple"
            )
            self.fields["defaults_marketing_ceremony_spend_limit_q"].initial = _q_to_reais(
                marketing.get("ceremony_spend_limit_q")
            )
            self.fields["defaults_marketing_direct_message_cost_q"].initial = _q_to_reais(
                marketing.get("direct_message_cost_q")
            )

        if self._has(OPERATOR_CAPACITY_FIELDS[0][0]):
            capacity = (
                defaults.get("operator_capacity") if isinstance(defaults.get("operator_capacity"), dict) else {}
            )
            # Mostra o GRAVADO; ausente fica em branco com o padrão no placeholder.
            for field, key, _default in OPERATOR_CAPACITY_FIELDS:
                self.fields[field].initial = capacity.get(key)

        if self._has("defaults_delivery_courier_reminder_enabled"):
            delivery = defaults.get("delivery") if isinstance(defaults.get("delivery"), dict) else {}
            reminder = (
                delivery.get("courier_reminder") if isinstance(delivery.get("courier_reminder"), dict) else {}
            )
            self.fields["defaults_delivery_courier_reminder_enabled"].initial = reminder.get("enabled", True) is not False
            # Mostra o GRAVADO; ausente fica em branco (= 10, dito na ajuda).
            self.fields["defaults_delivery_courier_reminder_minutes"].initial = reminder.get("minutes")

        if self._has("defaults_delivery_ride_detour_km"):
            delivery = defaults.get("delivery") if isinstance(defaults.get("delivery"), dict) else {}
            ride = delivery.get("ride_suggestion") if isinstance(delivery.get("ride_suggestion"), dict) else {}
            # Mostra o GRAVADO; ausente fica em branco (o padrão está na ajuda).
            self.fields["defaults_delivery_ride_detour_km"].initial = ride.get("detour_km")
            saving_q = ride.get("saving_min_q")
            self.fields["defaults_delivery_ride_saving_min_q"].initial = (
                Decimal(saving_q) / 100 if isinstance(saving_q, int) else None
            )
            self.fields["defaults_delivery_ride_saving_min_percent"].initial = ride.get("saving_min_percent")
            self.fields["defaults_delivery_ride_extra_wait_minutes"].initial = ride.get("extra_wait_minutes")

        if self._has("defaults_stock_alert_cooldown_minutes"):
            stock_alerts = defaults.get("stock_alerts") if isinstance(defaults.get("stock_alerts"), dict) else {}
            cooldown = stock_alerts.get("cooldown_minutes")
            if cooldown is not None:
                self.fields["defaults_stock_alert_cooldown_minutes"].initial = cooldown

        if self._has("defaults_loyalty_points_per_real"):
            loyalty = LoyaltyConfig.from_defaults(defaults)
            self.fields["defaults_loyalty_points_per_real"].initial = loyalty.points_per_real
            self.fields["defaults_loyalty_stamps_target"].initial = loyalty.stamps_target
            tier_by_name = {tier["name"]: tier["threshold"] for tier in loyalty.tiers}
            for name in DEFAULTS_LOYALTY_TIERS:
                self.fields[_defaults_loyalty_tier_field(name)].initial = tier_by_name.get(name)

        if self._has(DEFAULTS_PURCHASE_FIELDS[0][0]):
            purchase_policy = PurchasePolicy.from_defaults(defaults)
            for field_name, key in DEFAULTS_PURCHASE_FIELDS:
                self.fields[field_name].initial = getattr(purchase_policy, key)

        if self._has("defaults_purchase_receive_position_resale"):
            from shopman.stockman import Position

            purchase_block = defaults.get("purchase") if isinstance(defaults.get("purchase"), dict) else {}
            for key, saleable in (("resale", True), ("material", False)):
                field = self.fields[f"defaults_purchase_receive_position_{key}"]
                field.choices = [field.choices[0], *(
                    (position.ref, position.name)
                    for position in Position.objects.filter(kind="physical", is_saleable=saleable).order_by("name")
                )]
                field.initial = str(purchase_block.get(f"receive_position_{key}") or "")

        if self._has("defaults_preorder_kitchen_lead_minutes"):
            kitchen = PreorderKitchenPolicy.from_defaults(defaults)
            self.fields["defaults_preorder_kitchen_lead_minutes"].initial = kitchen.lead_minutes
            self.fields["defaults_preorder_kitchen_default_prep_minutes"].initial = kitchen.default_prep_minutes
            self.fields["defaults_preorder_kitchen_prep_minutes_by_sku"].initial = "; ".join(
                f"{sku}: {minutes}" for sku, minutes in sorted(kitchen.prep_minutes_by_sku.items())
            )

        if self._has("defaults_no_show_tolerance_minutes"):
            no_show = NoShowPolicy.from_defaults(defaults)
            self.fields["defaults_no_show_tolerance_minutes"].initial = no_show.tolerance_minutes
            self.fields["defaults_no_show_cutoff_minutes_before_close"].initial = no_show.cutoff_minutes_before_close
            self.fields["defaults_no_show_paid_waits_cutoff"].initial = no_show.paid_waits_cutoff

        if self._has("defaults_purchase_resale_markup_pct"):
            markup = ResaleMarkup.from_defaults(defaults)
            self.fields["defaults_purchase_resale_markup_pct"].initial = markup.default_pct
            self.fields["defaults_purchase_resale_markup_by_collection"].initial = "; ".join(
                f"{ref}: {pct}" for ref, pct in sorted(markup.by_collection.items())
            )

        pickup_slots = defaults.get("pickup_slots") if isinstance(defaults.get("pickup_slots"), list) else []
        for index, slot in enumerate(pickup_slots[:DEFAULTS_PICKUP_SLOT_ROWS], start=1):
            if not isinstance(slot, dict):
                continue
            self.fields[_defaults_pickup_field(index, "ref")].initial = slot.get("ref", "")
            self.fields[_defaults_pickup_field(index, "label")].initial = slot.get("label", "")
            self.fields[_defaults_pickup_field(index, "starts_at")].initial = _format_admin_time(slot.get("starts_at"))

        closed_dates = defaults.get("closed_dates") if isinstance(defaults.get("closed_dates"), list) else []
        dated_entries = [entry for entry in closed_dates if isinstance(entry, dict) and entry.get("date")]
        for index, closed_date in enumerate(dated_entries[:DEFAULTS_CLOSED_DATE_ROWS], start=1):
            self.fields[_defaults_closed_date_field(index, "date")].initial = _format_admin_date(
                closed_date.get("date")
            )
            self.fields[_defaults_closed_date_field(index, "label")].initial = closed_date.get("label", "")

    def clean(self):
        cleaned_data = super().clean()
        # ArrayWidget vazio → None; o campo é NOT NULL (default lista).
        if self._has("social_links") and not cleaned_data.get("social_links"):
            cleaned_data["social_links"] = []
        if self._has(_opening_field("monday", "status")):
            for day, label in OPENING_HOUR_DAYS:
                status = cleaned_data.get(_opening_field(day, "status"))
                opens_at = cleaned_data.get(_opening_field(day, "open"))
                closes_at = cleaned_data.get(_opening_field(day, "close"))
                if status != "open":
                    continue
                if not opens_at or not closes_at:
                    raise forms.ValidationError(f"Informe abertura e fechamento para {label}, ou marque como fechado.")
                if opens_at >= closes_at:
                    raise forms.ValidationError(
                        f"Em {label}, o horário de abertura precisa ser anterior ao fechamento."
                    )
                cleaned_data[_opening_field(day, "breaks")] = _parse_breaks(
                    cleaned_data.get(_opening_field(day, "breaks")) or "",
                    opens_at=opens_at,
                    closes_at=closes_at,
                    label=label,
                )
        self._clean_defaults(cleaned_data)
        ai_routes.clean(self, cleaned_data)
        return cleaned_data

    def _typed_quiet_hours(self) -> dict[str, str]:
        typed = {key: self.cleaned_data.get(f"defaults_quiet_hours_{key}") for key, _l, _h in _QUIET_HOURS_FIELDS}
        return {key: _format_admin_time(value) for key, value in typed.items() if value is not None}

    def _clean_defaults(self, cleaned_data: dict) -> None:
        if self._has("defaults_quiet_hours_start"):
            from shopman.shop.services.marketing_time import parse_quiet_hours

            try:
                parse_quiet_hours(self._typed_quiet_hours())
            except ValueError:
                self.add_error(
                    "defaults_quiet_hours_start",
                    "O silêncio começa à noite e termina de manhã, e a reserva vale até depois do fim. Ex.: 20h, 8h e 9h.",
                )

        if self._has("defaults_dynamic_collections"):
            refs = cleaned_data.get("defaults_dynamic_collections") or []
            if len(refs) != len(set(refs)):
                self.add_error(
                    "defaults_dynamic_collections",
                    "Há coleções repetidas. Cada coleção só pode aparecer uma vez.",
                )

        if self._has(_defaults_pickup_field(1, "ref")):
            slot_refs: set[str] = set()
            for index in range(1, DEFAULTS_PICKUP_SLOT_ROWS + 1):
                ref_field = _defaults_pickup_field(index, "ref")
                label_field = _defaults_pickup_field(index, "label")
                starts_at_field = _defaults_pickup_field(index, "starts_at")
                ref = (cleaned_data.get(ref_field) or "").strip()
                label = (cleaned_data.get(label_field) or "").strip()
                starts_at = cleaned_data.get(starts_at_field)
                has_any_value = bool(ref or label or starts_at)
                if not has_any_value:
                    continue
                if not ref:
                    self.add_error(ref_field, "Informe o ref do slot.")
                elif ref in slot_refs:
                    self.add_error(ref_field, "Este ref já foi usado em outro slot.")
                else:
                    slot_refs.add(ref)
                if not label:
                    self.add_error(label_field, "Informe o rótulo do slot.")
                if not starts_at:
                    self.add_error(starts_at_field, "Informe o horário inicial do slot.")
            # Janela em uso não sai da grade (#2644): a decisão é da política.
            refusal = pickup_window_in_use.removal_refusal(
                previous=_shop_defaults(self.instance).get("pickup_slots"),
                kept=slot_refs | {str(slot.get("ref") or "") for slot in self._existing_extra_pickup_slots()},
            )
            if refusal:
                self.add_error(None, refusal)

        if self._has(_defaults_closed_date_field(1, "date")):
            for index in range(1, DEFAULTS_CLOSED_DATE_ROWS + 1):
                date_field = _defaults_closed_date_field(index, "date")
                label_field = _defaults_closed_date_field(index, "label")
                closed_date = cleaned_data.get(date_field)
                label = (cleaned_data.get(label_field) or "").strip()
                if label and not closed_date:
                    self.add_error(date_field, "Informe a data deste feriado ou remova o rótulo.")

        if self._has("defaults_loyalty_points_per_real"):
            # Limiares dos níveis devem subir: bronze(0) < prata < ouro < platina.
            previous_threshold = 0
            previous_label = TIER_LABELS["bronze"]
            for name in DEFAULTS_LOYALTY_TIERS:
                field = _defaults_loyalty_tier_field(name)
                threshold = cleaned_data.get(field)
                if threshold is None:
                    continue
                if threshold <= previous_threshold:
                    self.add_error(
                        field,
                        f"O nível {TIER_LABELS[name]} precisa exigir mais pontos que {previous_label}.",
                    )
                else:
                    previous_threshold = threshold
                    previous_label = TIER_LABELS[name]

        if self._has("defaults_pos_scale_code_digits"):
            self._clean_scale_label(cleaned_data)

        if self._has("defaults_preorder_kitchen_prep_minutes_by_sku"):
            try:
                cleaned_data["defaults_preorder_kitchen_prep_minutes_by_sku"] = _parse_prep_minutes_by_sku(
                    cleaned_data.get("defaults_preorder_kitchen_prep_minutes_by_sku") or ""
                )
            except forms.ValidationError as exc:
                self.add_error("defaults_preorder_kitchen_prep_minutes_by_sku", exc)

        if self._has("defaults_purchase_resale_markup_by_collection"):
            try:
                cleaned_data["defaults_purchase_resale_markup_by_collection"] = _parse_markup_by_collection(
                    cleaned_data.get("defaults_purchase_resale_markup_by_collection") or ""
                )
            except forms.ValidationError as exc:
                self.add_error("defaults_purchase_resale_markup_by_collection", exc)

        if self._has("defaults_purchase_lead_time_max_days"):
            floor = cleaned_data.get("defaults_purchase_min_lead_time_days")
            ceiling = cleaned_data.get("defaults_purchase_lead_time_max_days")
            if floor is not None and ceiling is not None and ceiling < floor:
                self.add_error(
                    "defaults_purchase_lead_time_max_days",
                    "O teto do prazo de entrega precisa ser maior ou igual ao prazo mínimo.",
                )

        if self._has("defaults_operator_capacity_critical_percent"):
            # Em branco vale o padrão — a comparação é entre os valores que VÃO valer.
            attention = cleaned_data.get("defaults_operator_capacity_attention_percent")
            critical = cleaned_data.get("defaults_operator_capacity_critical_percent")
            effective_attention = DEFAULT_ATTENTION_PERCENT if attention is None else attention
            effective_critical = DEFAULT_CRITICAL_PERCENT if critical is None else critical
            if effective_attention >= effective_critical and "defaults_operator_capacity_critical_percent" not in self.errors:
                self.add_error(
                    "defaults_operator_capacity_critical_percent",
                    f"O crítico ({effective_critical}%) precisa ser maior que a atenção ({effective_attention}%).",
                )

        if self._has("defaults_production_low_yield_threshold"):
            candidate = dict(_shop_defaults(self.instance))
            self._apply_production_defaults(candidate, cleaned_data)
            try:
                ProductionConfig.from_dict(candidate.get("production") or {}).validate()
            except (TypeError, ValueError) as exc:
                self.add_error(None, f"Configuração de produção inválida: {exc}")

    def _clean_scale_label(self, cleaned_data: dict) -> None:
        """Os dois campos cabem nos 11 algarismos da etiqueta, e todo código ligado cabe no novo tamanho."""
        from shopman.shop.services import weighed_sale

        code_digits = cleaned_data.get("defaults_pos_scale_code_digits") or weighed_sale.SCALE_LABEL_DEFAULTS["code_digits"]
        value_digits = (
            cleaned_data.get("defaults_pos_scale_value_digits") or weighed_sale.SCALE_LABEL_DEFAULTS["value_digits"]
        )
        if code_digits + value_digits > 11:
            self.add_error(
                "defaults_pos_scale_value_digits",
                f"Código com {code_digits} e valor com {value_digits} algarismos não cabem na etiqueta: "
                "os dois somam no máximo 11. Diminua um dos dois.",
            )
            return
        too_long = weighed_sale.scale_codes_that_do_not_fit(_shop_defaults(self.instance), code_digits)
        if too_long:
            self.add_error(
                "defaults_pos_scale_code_digits",
                f"Estes códigos da balança não cabem em {code_digits} algarismos: {'; '.join(too_long)}. "
                "Mude o código na ficha de cada produto, ou escolha um tamanho maior.",
            )

    def _existing_extra_pickup_slots(self) -> list[dict]:
        pickup_slots = _shop_defaults(self.instance).get("pickup_slots")
        if not isinstance(pickup_slots, list):
            return []
        return [slot for slot in pickup_slots[DEFAULTS_PICKUP_SLOT_ROWS:] if isinstance(slot, dict)]

    def _existing_extra_closed_dates(self) -> list[dict]:
        closed_dates = _shop_defaults(self.instance).get("closed_dates")
        if not isinstance(closed_dates, list):
            return []
        dated_entries_seen = 0
        extra_entries = []
        for entry in closed_dates:
            if not isinstance(entry, dict):
                continue
            if entry.get("date"):
                dated_entries_seen += 1
                if dated_entries_seen <= DEFAULTS_CLOSED_DATE_ROWS:
                    continue
            extra_entries.append(entry)
        return extra_entries

    def _has(self, name: str) -> bool:
        """True se o campo está neste form (páginas focadas podam o resto)."""
        return name in self.fields

    def save(self, commit=True):
        instance = super().save(commit=False)
        if self._has(_opening_field("monday", "status")):
            # Os sete dias entram sempre; o fechado vale None. Assim a semana toda
            # fechada (férias, reforma) não vira {}, que é "horário não configurado".
            instance.opening_hours = {
                day: (
                    {
                        "open": _format_admin_time(self.cleaned_data.get(_opening_field(day, "open"))),
                        "close": _format_admin_time(self.cleaned_data.get(_opening_field(day, "close"))),
                        **(
                            {"breaks": self.cleaned_data[_opening_field(day, "breaks")]}
                            if self.cleaned_data.get(_opening_field(day, "breaks"))
                            else {}
                        ),
                    }
                    if self.cleaned_data.get(_opening_field(day, "status")) == "open"
                    else None
                )
                for day, _label in OPENING_HOUR_DAYS
            }
        instance.defaults = self._build_defaults()
        instance.integrations = self._build_integrations()
        instance.ai_routes = ai_routes.build(self)
        if commit:
            instance.save()
            self.save_m2m()
        return instance

    def _build_integrations(self) -> dict:
        integrations = dict(getattr(self.instance, "integrations", None) or {})
        if self._has("integrations_manychat_live_chat_account"):
            manychat = dict(integrations.get("manychat") or {})
            account = (self.cleaned_data.get("integrations_manychat_live_chat_account") or "").strip()
            if account:
                manychat["live_chat_account"] = account
            else:
                manychat.pop("live_chat_account", None)
            if manychat:
                integrations["manychat"] = manychat
            else:
                integrations.pop("manychat", None)
        if not self._has("integrations_payment_pix"):
            return integrations

        payment = dict(integrations.get("payment") or {})
        for key, field_name in (("pix", "integrations_payment_pix"), ("card", "integrations_payment_card")):
            value = self.cleaned_data.get(field_name) or None
            if value:
                payment[key] = value
            else:
                payment.pop(key, None)
        if payment:
            integrations["payment"] = payment
        else:
            integrations.pop("payment", None)

        notif = dict(integrations.get("notification") or {})
        default = self.cleaned_data.get("integrations_notification_default") or None
        if default:
            notif["default"] = default
        else:
            notif.pop("default", None)
        if notif:
            integrations["notification"] = notif
        else:
            integrations.pop("notification", None)

        fiscal = self.cleaned_data.get("integrations_fiscal") or None
        if fiscal:
            integrations["fiscal"] = fiscal
        else:
            integrations.pop("fiscal", None)

        return integrations

    def _apply_production_defaults(self, defaults: dict, cleaned_data: dict) -> None:
        """Aplica só os overrides estruturados presentes neste form."""
        raw_production = defaults.get("production")
        production = dict(raw_production) if isinstance(raw_production, dict) else {}

        def block(name: str) -> dict:
            value = production.get(name)
            return dict(value) if isinstance(value, dict) else {}

        def store_block(name: str, value: dict) -> None:
            if value:
                production[name] = value
            else:
                production.pop(name, None)

        if self._has("defaults_season_hot_months"):
            suggestion = block("suggestion")
            seasons_value = suggestion.get("seasons")
            seasons = dict(seasons_value) if isinstance(seasons_value, dict) else {}
            for field_name, key in (
                ("defaults_season_hot_months", "hot"),
                ("defaults_season_mild_months", "mild"),
                ("defaults_season_cold_months", "cold"),
            ):
                months = _choice_to_months(cleaned_data.get(field_name))
                if months:
                    seasons[key] = months
                else:
                    seasons.pop(key, None)
            if seasons:
                suggestion["seasons"] = seasons
            else:
                suggestion.pop("seasons", None)

            for field_name, key in (
                ("defaults_high_demand_multiplier", "high_demand_multiplier"),
                ("defaults_safety_stock_percent", "safety_stock_percent"),
            ):
                value = cleaned_data.get(field_name)
                if value is None:
                    suggestion.pop(key, None)
                else:
                    suggestion[key] = str(value)
            store_block("suggestion", suggestion)

        if self._has("defaults_sales_silence_minutes"):
            episodes = block("episodes")
            value = cleaned_data.get("defaults_sales_silence_minutes")
            if value is None:
                episodes.pop("sales_silence_minutes", None)
            else:
                episodes["sales_silence_minutes"] = int(value)
            store_block("episodes", episodes)

        if self._has("defaults_production_low_yield_threshold"):
            alerts = block("alerts")
            for field_name, key, serializer in (
                ("defaults_production_low_yield_threshold", "low_yield_threshold", str),
                (
                    "defaults_production_default_max_started_minutes",
                    "default_max_started_minutes",
                    int,
                ),
                (
                    "defaults_production_late_check_cadence_minutes",
                    "late_check_cadence_minutes",
                    int,
                ),
            ):
                value = cleaned_data.get(field_name)
                if value is None:
                    alerts.pop(key, None)
                else:
                    alerts[key] = serializer(value)
            store_block("alerts", alerts)

            notifications = block("notifications")
            notification_state = cleaned_data.get("defaults_production_notifications_enabled") or ""
            if notification_state:
                notifications["enabled"] = notification_state == "enabled"
            else:
                notifications.pop("enabled", None)
            severities = list(cleaned_data.get("defaults_production_notification_severities") or [])
            if severities:
                notifications["severities"] = severities
            else:
                notifications.pop("severities", None)
            store_block("notifications", notifications)

            panel = block("panel")
            for field_name, key in (
                (
                    "defaults_production_panel_delay_tolerance_minutes",
                    "delay_tolerance_minutes",
                ),
                (
                    "defaults_production_panel_confirmed_ttl_minutes",
                    "confirmed_ttl_minutes",
                ),
            ):
                value = cleaned_data.get(field_name)
                if value is None:
                    panel.pop(key, None)
                else:
                    panel[key] = int(value)
            store_block("panel", panel)

            order_match = cleaned_data.get("defaults_production_order_match") or ""
            if order_match:
                production["order_match"] = order_match
            else:
                production.pop("order_match", None)

        if production:
            defaults["production"] = production
        else:
            defaults.pop("production", None)

    def _build_defaults(self) -> dict:
        defaults = dict(_shop_defaults(self.instance))

        if self._has("defaults_dynamic_collections"):
            menu = defaults.get("menu") if isinstance(defaults.get("menu"), dict) else {}
            menu = dict(menu)
            menu["dynamic_collections"] = list(self.cleaned_data.get("defaults_dynamic_collections") or [])
            defaults["menu"] = menu

        if self._has("defaults_notifications_backend"):
            notifications = defaults.get("notifications") if isinstance(defaults.get("notifications"), dict) else {}
            notifications = dict(notifications)
            backend = self.cleaned_data.get("defaults_notifications_backend") or "console"
            notifications["backend"] = backend
            defaults["notifications"] = notifications

        if self._has(_defaults_pickup_field(1, "ref")):
            pickup_slots = []
            for index in range(1, DEFAULTS_PICKUP_SLOT_ROWS + 1):
                ref = (self.cleaned_data.get(_defaults_pickup_field(index, "ref")) or "").strip()
                label = (self.cleaned_data.get(_defaults_pickup_field(index, "label")) or "").strip()
                starts_at = self.cleaned_data.get(_defaults_pickup_field(index, "starts_at"))
                if not (ref and label and starts_at):
                    continue
                pickup_slots.append(
                    {
                        "ref": ref,
                        "label": label,
                        "starts_at": _format_admin_time(starts_at),
                    }
                )
            pickup_slots.extend(self._existing_extra_pickup_slots())
            defaults["pickup_slots"] = pickup_slots

            pickup_config = (
                defaults.get("pickup_slot_config") if isinstance(defaults.get("pickup_slot_config"), dict) else {}
            )
            pickup_config = dict(pickup_config)
            pickup_config["rounding_minutes"] = self.cleaned_data.get("defaults_pickup_rounding_minutes") or 30
            pickup_config["history_days"] = self.cleaned_data.get("defaults_pickup_history_days") or 30
            defaults["pickup_slot_config"] = pickup_config

        if self._has("defaults_max_preorder_days"):
            defaults["max_preorder_days"] = self.cleaned_data.get("defaults_max_preorder_days")
            if defaults["max_preorder_days"] is None:
                defaults["max_preorder_days"] = 30

        if self._has(_defaults_closed_date_field(1, "date")):
            closed_dates = []
            for index in range(1, DEFAULTS_CLOSED_DATE_ROWS + 1):
                closed_date = self.cleaned_data.get(_defaults_closed_date_field(index, "date"))
                label = (self.cleaned_data.get(_defaults_closed_date_field(index, "label")) or "").strip()
                if not closed_date:
                    continue
                entry = {"date": _format_admin_date(closed_date)}
                if label:
                    entry["label"] = label
                closed_dates.append(entry)
            closed_dates.extend(self._existing_extra_closed_dates())
            defaults["closed_dates"] = closed_dates

        self._apply_production_defaults(defaults, self.cleaned_data)

        if self._has(DEFAULTS_RULE_Q_FIELDS[0][0]):
            rules = defaults.get("rules") if isinstance(defaults.get("rules"), dict) else {}
            rules = dict(rules)
            for field_name, key in DEFAULTS_RULE_Q_FIELDS:
                rules[key] = _reais_to_q(self.cleaned_data.get(field_name))
            defaults["rules"] = rules

        if self._has("defaults_storefront_hide_unavailable_by_default"):
            storefront = dict(defaults.get("storefront") if isinstance(defaults.get("storefront"), dict) else {})
            if self.cleaned_data.get("defaults_storefront_hide_unavailable_by_default"):
                storefront["hide_unavailable_by_default"] = True
            else:
                storefront.pop("hide_unavailable_by_default", None)
            if storefront:
                defaults["storefront"] = storefront
            else:
                defaults.pop("storefront", None)

        if self._has("defaults_storefront_address_map_confirmation_enabled"):
            storefront = defaults.get("storefront") if isinstance(defaults.get("storefront"), dict) else {}
            storefront = dict(storefront)
            if self.cleaned_data.get("defaults_storefront_address_map_confirmation_enabled"):
                storefront["address_map_confirmation_enabled"] = True
            else:
                storefront.pop("address_map_confirmation_enabled", None)
            mode = self.cleaned_data.get("defaults_storefront_address_location_divergence_mode")
            if mode in {"measure", "visible"}:
                storefront["address_location_divergence"] = {
                    "mode": mode,
                    "threshold_m": self.cleaned_data[
                        "defaults_storefront_address_location_divergence_threshold_m"
                    ],
                    "max_accuracy_m": self.cleaned_data[
                        "defaults_storefront_address_location_divergence_max_accuracy_m"
                    ],
                    "maximum_age_ms": self.cleaned_data[
                        "defaults_storefront_address_location_divergence_maximum_age_ms"
                    ],
                    "policy_version": DEFAULT_POLICY_VERSION,
                }
            else:
                storefront.pop("address_location_divergence", None)
            if storefront:
                defaults["storefront"] = storefront
            else:
                defaults.pop("storefront", None)

        if (
            self._has("defaults_pos_discount_approval_threshold_q")
            or self._has("defaults_pos_fiscal_toggle")
            or self._has("defaults_pos_late_fiscal_emission_days")
            or self._has("defaults_pos_cash_tolerance_percent")
            or self._has("defaults_pos_cash_difference_audience")
            or self._has("defaults_pos_scale_code_digits")
        ):
            pos_cfg = defaults.get("pos") if isinstance(defaults.get("pos"), dict) else {}
            pos_cfg = dict(pos_cfg)
            if self._has("defaults_pos_scale_code_digits"):
                from shopman.shop.services import weighed_sale

                # Só grava o tamanho que foge do padrão; a tabela de códigos (``codes``)
                # é da ficha do produto e passa intacta.
                scale_label = pos_cfg.get("scale_label") if isinstance(pos_cfg.get("scale_label"), dict) else {}
                scale_label = dict(scale_label)
                for field_name, key in (
                    ("defaults_pos_scale_code_digits", "code_digits"),
                    ("defaults_pos_scale_value_digits", "value_digits"),
                ):
                    value = self.cleaned_data.get(field_name)
                    if value is None or value == weighed_sale.SCALE_LABEL_DEFAULTS[key]:
                        scale_label.pop(key, None)
                    else:
                        scale_label[key] = int(value)
                if scale_label:
                    pos_cfg["scale_label"] = scale_label
                else:
                    pos_cfg.pop("scale_label", None)
            if self._has("defaults_pos_cash_tolerance_percent"):
                # Campo vazio = vale o padrão do dono (0,5%, R$ 2, R$ 10; D-044), lido em
                # ``backstage/services/cash_tolerance.py``. Só grava o que foi dito.
                tolerance = {}
                percent = self.cleaned_data.get("defaults_pos_cash_tolerance_percent")
                if percent is not None:
                    tolerance["percent"] = format(Decimal(percent).normalize(), "f")
                for field_name, key in (
                    ("defaults_pos_cash_tolerance_min", "min_q"),
                    ("defaults_pos_cash_tolerance_max", "max_q"),
                ):
                    value = self.cleaned_data.get(field_name)
                    if value is not None:
                        tolerance[key] = int((Decimal(value) * 100).to_integral_value())
                if tolerance:
                    pos_cfg["cash_tolerance"] = tolerance
                else:
                    pos_cfg.pop("cash_tolerance", None)
            if self._has("defaults_pos_cash_difference_audience"):
                # Ausente = só o dono (o padrão); só grava a escolha que o abre.
                audience = self.cleaned_data.get("defaults_pos_cash_difference_audience") or "owner"
                if audience == "owner":
                    pos_cfg.pop("cash_difference_audience", None)
                else:
                    pos_cfg["cash_difference_audience"] = audience
            if self._has("defaults_pos_discount_approval_threshold_q"):
                threshold = self.cleaned_data.get("defaults_pos_discount_approval_threshold_q")
                if threshold is None:
                    pos_cfg.pop("discount_approval_threshold_q", None)
                else:
                    pos_cfg["discount_approval_threshold_q"] = int((Decimal(threshold) * 100).to_integral_value())
            if self._has("defaults_pos_fiscal_toggle"):
                if self.cleaned_data.get("defaults_pos_fiscal_toggle"):
                    pos_cfg["fiscal_toggle"] = True
                else:
                    # Desligado = ausente (mesma semântica de _pos_fiscal_toggle_enabled,
                    # que trata a chave faltando como False) — mantém defaults compactos.
                    pos_cfg.pop("fiscal_toggle", None)
            if self._has("defaults_pos_late_fiscal_emission_days"):
                late_days = self.cleaned_data.get("defaults_pos_late_fiscal_emission_days")
                if late_days is None:
                    pos_cfg.pop("late_fiscal_emission_days", None)
                else:
                    pos_cfg["late_fiscal_emission_days"] = int(late_days)
            if pos_cfg:
                defaults["pos"] = pos_cfg
            else:
                defaults.pop("pos", None)

        if self._has("defaults_running_low_percent"):
            from shopman.shop.services import running_low

            block = dict(defaults.get(running_low.BLOCK) if isinstance(defaults.get(running_low.BLOCK), dict) else {})
            percent = self.cleaned_data.get("defaults_running_low_percent")
            if percent is None:
                block.pop("percent", None)
            else:
                block["percent"] = int(percent)
            if block:
                defaults[running_low.BLOCK] = block
            else:
                defaults.pop(running_low.BLOCK, None)

        if self._has("defaults_cest_reader_url"):
            if url := self.cleaned_data.get("defaults_cest_reader_url"):
                defaults["fiscal_sources"] = {"cest_reader_url": url}
            else:
                defaults.pop("fiscal_sources", None)

        if self._has("defaults_quiet_hours_start"):
            if quiet := self._typed_quiet_hours():
                defaults["quiet_hours"] = quiet
            else:
                defaults.pop("quiet_hours", None)

        if self._has("defaults_marketing_whatsapp_minimum_audience"):
            marketing = defaults.get("marketing") if isinstance(defaults.get("marketing"), dict) else {}
            marketing = dict(marketing)
            minimum = self.cleaned_data.get("defaults_marketing_whatsapp_minimum_audience")
            if minimum is None:
                marketing.pop("whatsapp_minimum_audience", None)
            else:
                marketing["whatsapp_minimum_audience"] = int(minimum)
            if self._has("defaults_marketing_ceremony_audience_percent"):
                percent = self.cleaned_data.get("defaults_marketing_ceremony_audience_percent")
                if percent is None:
                    marketing.pop("ceremony_audience_percent", None)
                else:
                    # String no JSON: Decimal não serializa e float não guarda 2,5% sem
                    # sobra. Mesmo padrão do ``production_config``.
                    marketing["ceremony_audience_percent"] = str(percent)
                for field_name, key in (
                    ("defaults_marketing_ceremony_recipient_floor", "ceremony_recipient_floor"),
                    (
                        "defaults_marketing_ceremony_dual_control_multiple",
                        "ceremony_dual_control_multiple",
                    ),
                ):
                    value = self.cleaned_data.get(field_name)
                    if value is None:
                        marketing.pop(key, None)
                    else:
                        marketing[key] = int(value)
                for field_name, key in (
                    ("defaults_marketing_ceremony_spend_limit_q", "ceremony_spend_limit_q"),
                    ("defaults_marketing_direct_message_cost_q", "direct_message_cost_q"),
                ):
                    value = self.cleaned_data.get(field_name)
                    if value is None:
                        marketing.pop(key, None)
                    else:
                        marketing[key] = _reais_to_q(value)
            if marketing:
                defaults["marketing"] = marketing
            else:
                defaults.pop("marketing", None)

        if self._has(OPERATOR_CAPACITY_FIELDS[0][0]):
            capacity = (
                defaults.get("operator_capacity") if isinstance(defaults.get("operator_capacity"), dict) else {}
            )
            capacity = dict(capacity)
            for field, key, _default in OPERATOR_CAPACITY_FIELDS:
                value = self.cleaned_data.get(field)
                if value is None:
                    capacity.pop(key, None)
                else:
                    capacity[key] = int(value)
            if capacity:
                defaults["operator_capacity"] = capacity
            else:
                defaults.pop("operator_capacity", None)

        if self._has("defaults_delivery_courier_reminder_enabled"):
            delivery = dict(defaults.get("delivery") if isinstance(defaults.get("delivery"), dict) else {})
            reminder = {}
            if not self.cleaned_data.get("defaults_delivery_courier_reminder_enabled"):
                reminder["enabled"] = False
            minutes = self.cleaned_data.get("defaults_delivery_courier_reminder_minutes")
            if minutes is not None:
                reminder["minutes"] = int(minutes)
            # Ligado e sem minutos é o padrão: não grava nada (ausente = ligado, 10).
            if reminder:
                delivery["courier_reminder"] = reminder
            else:
                delivery.pop("courier_reminder", None)
            if delivery:
                defaults["delivery"] = delivery
            else:
                defaults.pop("delivery", None)

        if self._has("defaults_delivery_ride_detour_km"):
            delivery = dict(defaults.get("delivery") if isinstance(defaults.get("delivery"), dict) else {})
            ride = {}
            detour = self.cleaned_data.get("defaults_delivery_ride_detour_km")
            if detour is not None:
                ride["detour_km"] = float(detour)
            saving = self.cleaned_data.get("defaults_delivery_ride_saving_min_q")
            if saving is not None:
                ride["saving_min_q"] = int((saving * 100).to_integral_value())
            for field, key in (("defaults_delivery_ride_saving_min_percent", "saving_min_percent"),
                               ("defaults_delivery_ride_extra_wait_minutes", "extra_wait_minutes")):
                value = self.cleaned_data.get(field)
                if value is not None:
                    ride[key] = int(value)
            # Tudo em branco é o padrão do dono: não grava nada.
            if ride:
                delivery["ride_suggestion"] = ride
            else:
                delivery.pop("ride_suggestion", None)
            if delivery:
                defaults["delivery"] = delivery
            else:
                defaults.pop("delivery", None)

        if self._has("defaults_stock_alert_cooldown_minutes"):
            stock_alerts = defaults.get("stock_alerts") if isinstance(defaults.get("stock_alerts"), dict) else {}
            stock_alerts = dict(stock_alerts)
            cooldown = self.cleaned_data.get("defaults_stock_alert_cooldown_minutes")
            if cooldown is None:
                stock_alerts.pop("cooldown_minutes", None)
            else:
                stock_alerts["cooldown_minutes"] = int(cooldown)
            if stock_alerts:
                defaults["stock_alerts"] = stock_alerts
            else:
                defaults.pop("stock_alerts", None)

        if self._has("defaults_loyalty_points_per_real"):
            loyalty = defaults.get("loyalty") if isinstance(defaults.get("loyalty"), dict) else {}
            loyalty = dict(loyalty)
            points_per_real = self.cleaned_data.get("defaults_loyalty_points_per_real")
            loyalty["points_per_real"] = points_per_real if points_per_real is not None else DEFAULT_POINTS_PER_REAL
            loyalty["stamps_target"] = self.cleaned_data.get("defaults_loyalty_stamps_target") or DEFAULT_STAMPS_TARGET
            tiers = [{"name": "bronze", "threshold": 0}]
            for name in DEFAULTS_LOYALTY_TIERS:
                threshold = self.cleaned_data.get(_defaults_loyalty_tier_field(name))
                if threshold is not None:
                    tiers.append({"name": name, "threshold": int(threshold)})
            loyalty["tiers"] = tiers
            defaults["loyalty"] = loyalty

        if self._has(DEFAULTS_PURCHASE_FIELDS[0][0]):
            purchase_cfg = defaults.get("purchase") if isinstance(defaults.get("purchase"), dict) else {}
            purchase_cfg = dict(purchase_cfg)
            fallback = PurchasePolicy()
            for field_name, key in DEFAULTS_PURCHASE_FIELDS:
                value = self.cleaned_data.get(field_name)
                purchase_cfg[key] = int(value) if value is not None else getattr(fallback, key)
            defaults["purchase"] = purchase_cfg

        if self._has("defaults_purchase_receive_position_resale"):
            purchase_cfg = dict(defaults.get("purchase") if isinstance(defaults.get("purchase"), dict) else {})
            for key in ("resale", "material"):
                ref = (self.cleaned_data.get(f"defaults_purchase_receive_position_{key}") or "").strip()
                if ref:
                    purchase_cfg[f"receive_position_{key}"] = ref
                else:
                    purchase_cfg.pop(f"receive_position_{key}", None)
            defaults["purchase"] = purchase_cfg

        if self._has("defaults_purchase_resale_markup_pct"):
            purchase_cfg = dict(defaults.get("purchase") if isinstance(defaults.get("purchase"), dict) else {})
            pct = self.cleaned_data.get("defaults_purchase_resale_markup_pct")
            purchase_cfg["resale_markup_pct"] = int(pct) if pct is not None else DEFAULT_RESALE_MARKUP_PCT
            purchase_cfg["resale_markup_by_collection"] = self.cleaned_data.get(
                "defaults_purchase_resale_markup_by_collection"
            ) or {}
            defaults["purchase"] = purchase_cfg

        if self._has("defaults_preorder_kitchen_lead_minutes"):
            kitchen_cfg = dict(
                defaults.get("preorder_kitchen") if isinstance(defaults.get("preorder_kitchen"), dict) else {}
            )
            lead = self.cleaned_data.get("defaults_preorder_kitchen_lead_minutes")
            prep = self.cleaned_data.get("defaults_preorder_kitchen_default_prep_minutes")
            kitchen_cfg["lead_minutes"] = int(lead) if lead is not None else DEFAULT_LEAD_MINUTES
            kitchen_cfg["default_prep_minutes"] = int(prep) if prep is not None else DEFAULT_PREP_MINUTES
            kitchen_cfg["prep_minutes_by_sku"] = self.cleaned_data.get(
                "defaults_preorder_kitchen_prep_minutes_by_sku"
            ) or {}
            defaults["preorder_kitchen"] = kitchen_cfg

        if self._has("defaults_no_show_tolerance_minutes"):
            no_show_cfg = dict(defaults.get("no_show") if isinstance(defaults.get("no_show"), dict) else {})
            tolerance = self.cleaned_data.get("defaults_no_show_tolerance_minutes")
            cutoff = self.cleaned_data.get("defaults_no_show_cutoff_minutes_before_close")
            no_show_cfg["tolerance_minutes"] = int(tolerance) if tolerance is not None else DEFAULT_TOLERANCE_MINUTES
            no_show_cfg["cutoff_minutes_before_close"] = (
                int(cutoff) if cutoff is not None else DEFAULT_CUTOFF_MINUTES_BEFORE_CLOSE
            )
            no_show_cfg["paid_waits_cutoff"] = bool(self.cleaned_data.get("defaults_no_show_paid_waits_cutoff"))
            defaults["no_show"] = no_show_cfg

        return defaults


def _oklch_raw_to_hex(raw: str) -> str:
    """Convert OKLCH raw string '0.550 0.150 85.0' to hex color."""
    parts = raw.split()
    if len(parts) == 3:
        return oklch_to_hex(float(parts[0]), float(parts[1]), float(parts[2]))
    return "#888888"


def _token_value_to_hex(val: str) -> str:
    """design_tokens: 'R G B' (0–255) ou legado OKLCH tripla → hex."""
    parts = val.split()
    if len(parts) == 3:
        try:
            r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
            if 0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255:
                return f"#{r:02x}{g:02x}{b:02x}"
        except ValueError:  # silêncio-deliberado: token legado cai no parser OKLCH/fallback abaixo
            pass
        if "." in parts[0]:
            return _oklch_raw_to_hex(val)
    return "#888888"


# ── Fieldsets por domínio (uma página focada cada, estilo Shopify Settings) ──

_IDENTITY_FIELDSETS = (
    (
        "Identidade",
        {
            "fields": ("name", "legal_name", "document"),
        },
    ),
    (
        "Endereço",
        {
            "fields": (
                "formatted_address",
                "route",
                "street_number",
                "complement",
                "neighborhood",
                "city",
                "state_code",
                "postal_code",
                "country",
                "country_code",
                "latitude",
                "longitude",
                "place_id",
            ),
            "description": "Endereço no padrão Google Places. Preencha 'endereço completo' OU os campos individuais.",
        },
    ),
    (
        "Contato",
        {
            "fields": ("phone", "email", "default_ddd", "storefront_host"),
        },
    ),
)

_SEARCH_FIELDSETS = (
    (
        "Como a loja aparece no Google",
        {
            "fields": (
                "seo_home_title",
                "seo_home_description",
                "seo_menu_description",
                "seo_faq_description",
            ),
            "description": (
                "Campo vazio não é buraco: a loja usa o texto que deriva da marca, do slogan "
                "e da cidade. O Google pode levar dias para refletir uma mudança. Produtos e "
                "coleções usam a descrição do próprio catálogo."
            ),
        },
    ),
    (
        "Cartão de compartilhamento",
        {"fields": ("seo_share_image_url",)},
    ),
    (
        "Dados do negócio para o Google",
        {
            "fields": ("business_type", "price_range", "founding_year"),
            "description": (
                "Somam-se ao endereço, telefone, horários e redes sociais já cadastrados. "
                "Para o mapa apontar para a sua ficha, preencha o Google Place ID em Loja e contato."
            ),
        },
    ),
    (
        "Verificação de propriedade",
        {
            "fields": (
                "google_site_verification",
                "bing_site_verification",
                "facebook_domain_verification",
                "pinterest_domain_verification",
            ),
            "description": "Códigos que as plataformas pedem para provar que o site é seu.",
        },
    ),
)

_APPEARANCE_FIELDSETS = (
    (
        "Marca",
        {
            "fields": ("brand_name", "short_name", "tagline", "description", "logo"),
        },
    ),
    (
        "Voz da marca (IA)",
        {
            "fields": ("brand_voice",),
            "description": (
                "Como a IA escreve quando o gestor pede uma sugestão, no catálogo e nos "
                "anúncios, com a mesma voz. Antes isto era um texto fixo no código, "
                "invisível para quem opera. Vazio = a IA usa a voz padrão do sistema."
            ),
        },
    ),
    (
        "Conteúdo padrão do PDP",
        {
            "fields": ("conservation_tips_default", "food_safety_notice"),
            "description": (
                "Texto exibido na seção de conservação do PDP quando o produto "
                "não tiver dica específica. O aviso de produção compartilhada "
                "aparece na seção de ingredientes."
            ),
        },
    ),
    (
        "Paleta de Cores",
        {
            "fields": (
                "primary_color",
                "secondary_color",
                "accent_color",
                "neutral_color",
                "neutral_dark_color",
                "color_mode",
                "color_preview",
            ),
            "description": (
                "Seletor de cor (Unfold) para primária, secundária, destaque e neutros. "
                "Cores derivadas automaticamente da primária se deixadas em branco. "
                "Neutra claro: fundo no modo claro; neutra escuro: fundo no modo escuro. "
                "Use 'Automático' para seguir o tema do sistema. "
                "Abaixo, prévia da paleta gerada (claro + escuro)."
            ),
        },
    ),
    (
        "Tipografia & Forma",
        {
            "fields": ("heading_font", "body_font", "border_radius"),
            "description": ("Fontes com prévia ao vivo (Google Fonts). Raio dos cantos aplica-se a cards e botões."),
        },
    ),
    (
        "Prévia da loja",
        {
            "fields": ("storefront_preview",),
            "description": (
                "Salve as alterações antes de abrir a loja em nova aba para conferir cores e tipografia."
            ),
        },
    ),
    (
        "Redes Sociais",
        {
            "fields": ("social_links",),
            "description": "Cole as URLs completas das redes sociais. Ícones são detectados automaticamente.",
        },
    ),
)

_OPERATION_FIELDSETS = (
    (
        "Operação",
        {
            "fields": (
                "currency",
                "timezone",
                ("opening_hours_monday_status", "opening_hours_monday_open", "opening_hours_monday_close", "opening_hours_monday_breaks"),
                ("opening_hours_tuesday_status", "opening_hours_tuesday_open", "opening_hours_tuesday_close", "opening_hours_tuesday_breaks"),
                ("opening_hours_wednesday_status", "opening_hours_wednesday_open", "opening_hours_wednesday_close", "opening_hours_wednesday_breaks"),
                ("opening_hours_thursday_status", "opening_hours_thursday_open", "opening_hours_thursday_close", "opening_hours_thursday_breaks"),
                ("opening_hours_friday_status", "opening_hours_friday_open", "opening_hours_friday_close", "opening_hours_friday_breaks"),
                ("opening_hours_saturday_status", "opening_hours_saturday_open", "opening_hours_saturday_close", "opening_hours_saturday_breaks"),
                ("opening_hours_sunday_status", "opening_hours_sunday_open", "opening_hours_sunday_close", "opening_hours_sunday_breaks"),
                ("staff_hours_start", "staff_hours_end"),
            ),
            "description": (
                "Moeda, fuso, horários de funcionamento por dia e o expediente da equipe. "
                "Acesso de operador fora do expediente aparece destacado no aviso."
            ),
        },
    ),
    (
        "PIN da equipe",
        {
            "fields": ("operator_pin_forced_change",),
            "description": (
                "O PIN temporário nasce quando o gerente redefine o PIN de alguém (Credenciais PIN). "
                "Ligada, a pessoa escolhe o próprio PIN no primeiro destrave. Desligada, o "
                "temporário funciona até ela trocar. Na véspera do go-live, esta opção fica ligada."
            ),
        },
    ),
    (
        "Calendário de funcionamento",
        {
            "fields": (
                "holiday_suggestions_display",
                "calendar_entries_display",
            ),
            "description": (
                "Use as ações da página para confirmar feriados, cadastrar férias coletivas "
                "ou informar um horário especial. O checkout lê esta mesma fonte canônica."
            ),
        },
    ),
)

_MENU_FIELDSETS = (
    (
        "Cardápio",
        {
            "fields": (
                "defaults_storefront_hide_unavailable_by_default",
                "defaults_dynamic_collections",
                "defaults_notifications_backend",
            ),
            "description": (
                "Se os indisponíveis aparecem no cardápio, as coleções dinâmicas (a "
                "ordem da lista define a ordem no cardápio) e o canal padrão de "
                "notificações. As coleções vêm do registry canônico do core."
            ),
        },
    ),
    (
        "Horário de silêncio",
        {
            "fields": (
                ("defaults_quiet_hours_start", "defaults_quiet_hours_end"), "defaults_quiet_hours_reservation_until",
            ),
            "description": (
                "Nesse horário nenhuma campanha, aviso de fornada da sacola ou “Me avise” sai: tudo espera "
                "o fim do silêncio, e a reserva da sacola espera junto. Avisos do pedido já feito saem na hora."
            ),
        },
    ),
)

_ORDERING_FIELDSETS = (
    (
        "Pedido e entrega",
        {
            "fields": (
                "defaults_storefront_address_map_confirmation_enabled",
                "defaults_storefront_address_location_divergence_mode",
                "defaults_storefront_address_location_divergence_threshold_m",
                "defaults_storefront_address_location_divergence_max_accuracy_m",
                "defaults_storefront_address_location_divergence_maximum_age_ms",
                "defaults_rules_minimum_order_q",
                "defaults_rules_delivery_minimum_q",
                "defaults_rules_free_delivery_above_q",
            ),
            "description": (
                "Liberação controlada da confirmação de endereço no mapa e políticas "
                "em Reais gravadas em Shop.defaults.rules (centavos). "
                "0 ou vazio desliga a regra. O mínimo de entrega e o frete grátis "
                "valem só para entrega; a taxa por região fica nas Zonas de Entrega."
            ),
        },
    ),
    (
        "Retirada e encomendas",
        {
            "fields": (
                ("defaults_max_preorder_days", "defaults_pickup_rounding_minutes", "defaults_pickup_history_days"),
            )
            + _defaults_pickup_admin_rows(),
            "description": (
                "Turnos de retirada das encomendas e janela máxima para encomendar. "
                "Para hoje, a loja oferece as meias horas do expediente que ainda dão."
            ),
        },
    ),
    (
        "Encomenda na Cozinha",
        {
            "fields": (
                ("defaults_preorder_kitchen_lead_minutes", "defaults_preorder_kitchen_default_prep_minutes"),
                "defaults_preorder_kitchen_prep_minutes_by_sku",
            ),
            "description": (
                "No dia da encomenda, o card chega à Cozinha na hora combinada menos o preparo e a "
                "antecedência. Chegar não é começar: o posto ainda toca em Iniciar. Encomenda sem "
                "hora combinada chega na abertura da loja."
            ),
        },
    ),
    (
        "Pedido não retirado",
        {
            "fields": (
                ("defaults_no_show_tolerance_minutes", "defaults_no_show_cutoff_minutes_before_close"),
                "defaults_no_show_paid_waits_cutoff",
            ),
            "description": (
                "Quando o Gestor passa a oferecer Não retirado num pedido de retirada que ficou pronto. "
                "O que ainda pode voltar à venda é devolvido ao cliente; o que se perdeu fica com a loja."
            ),
        },
    ),
    (
        "Lembrete de chamar o entregador (temporário)",
        {
            "fields": (("defaults_delivery_courier_reminder_enabled", "defaults_delivery_courier_reminder_minutes"),),
            "description": (
                "Vale até o sistema ter histórico de preparo e de chegada do entregador para chamar "
                "sozinho, durante o preparo. Depois disso este lembrete sai."
            ),
        },
    ),
    (
        "Sugestão de juntar corridas",
        {
            "fields": (
                ("defaults_delivery_ride_detour_km", "defaults_delivery_ride_extra_wait_minutes"),
                ("defaults_delivery_ride_saving_min_q", "defaults_delivery_ride_saving_min_percent"),
            ),
            "description": (
                "Na página Entregas e no Chamar entregador, a casa sugere juntar pedidos prontos "
                "que ficam perto. A sugestão só vem marcada quando a central cotou e juntar sai "
                "mais barato pelos dois mínimos. Palpites iniciais, até o B.I. medir."
            ),
        },
    ),
)

_PRODUCTION_FIELDSETS = (
    (
        "Sugestão e sazonalidade",
        {
            "fields": (
                ("defaults_season_hot_months", "defaults_season_mild_months", "defaults_season_cold_months"),
                ("defaults_high_demand_multiplier", "defaults_safety_stock_percent"),
            ),
            "description": (
                "Overrides da loja usados por sugestões operacionais e estoque de segurança. "
                "Campos em branco herdam o padrão indicado em cada ajuda."
            ),
        },
    ),
    (
        "Alertas e episódios",
        {
            "fields": (
                (
                    "defaults_production_low_yield_threshold",
                    "defaults_production_default_max_started_minutes",
                    "defaults_production_late_check_cadence_minutes",
                ),
                ("defaults_sales_silence_minutes",),
            ),
            "description": (
                "Limiares operacionais para aproveitamento, lotes atrasados e investigação de períodos sem vendas."
            ),
        },
    ),
    (
        "Notificações e painel",
        {
            "fields": (
                (
                    "defaults_production_notifications_enabled",
                    "defaults_production_notification_severities",
                ),
                (
                    "defaults_production_panel_delay_tolerance_minutes",
                    "defaults_production_panel_confirmed_ttl_minutes",
                ),
            ),
            "description": (
                "Entrega de alertas e tolerâncias visuais do painel de produção. "
                "Ativar notificações exige uma decisão explícita."
            ),
        },
    ),
    (
        "Associação a pedidos",
        {
            "fields": ("defaults_production_order_match",),
            "description": "Regra usada para associar a fornada a pedidos planejados.",
        },
    ),
)

_LOYALTY_FIELDSETS = (
    (
        "Fidelidade",
        {
            "fields": (
                ("defaults_loyalty_points_per_real", "defaults_loyalty_stamps_target"),
                (
                    "defaults_loyalty_tier_silver_threshold",
                    "defaults_loyalty_tier_gold_threshold",
                    "defaults_loyalty_tier_platinum_threshold",
                ),
            ),
            "description": (
                "Programa de fidelidade da loja. A taxa de acúmulo vale para todos os pedidos. "
                "Os limiares definem quando o cliente sobe de nível. Bronze é o nível inicial "
                "(a partir de 0 pontos) e cada nível seguinte exige mais pontos acumulados. "
                "A meta de carimbos vale para novas contas."
            ),
        },
    ),
)

_PURCHASE_FIELDSETS = (
    (
        "Compras",
        {
            "fields": (
                ("defaults_purchase_consumption_window_days", "defaults_purchase_review_period_days"),
                ("defaults_purchase_safety_days", "defaults_purchase_min_lead_time_days"),
                ("defaults_purchase_lead_time_history_days", "defaults_purchase_lead_time_max_days"),
                ("defaults_purchase_resale_markup_pct", "defaults_purchase_resale_markup_by_collection"),
                ("defaults_purchase_receive_position_resale", "defaults_purchase_receive_position_material"),
            ),
            "description": (
                "Política de reposição do app Compras. A sugestão de compra cobre o "
                "ciclo prazo de entrega + revisão + segurança, com o consumo médio "
                "lido do estoque. O prazo por insumo vem da mediana das entregas "
                "reais; sem histórico, vale o prazo cadastrado no fornecedor "
                "preferencial e, sem ambos, o prazo mínimo."
            ),
        },
    ),
)

_POS_FIELDSETS = (
    (
        "Ponto de venda (PDV)",
        {
            "fields": (
                "defaults_pos_discount_approval_threshold_q",
                "defaults_pos_fiscal_toggle",
                "defaults_pos_late_fiscal_emission_days",
                "defaults_running_low_percent",
                "defaults_pos_cash_tolerance_percent",
                ("defaults_pos_cash_tolerance_min", "defaults_pos_cash_tolerance_max"),
                "defaults_pos_cash_difference_audience",
            ),
            "description": (
                "Políticas do balcão. O limite de aprovação vale para descontos "
                "manuais aplicados no PDV: acima dele, é preciso o PIN do gerente. "
                "A emissão de NFC-e só aparece se ligada aqui E com o Focus configurado. "
                "A emissão avulsa (nota de venda que não a pediu) sempre exige o gerente. "
                "A tolerância do caixa decide o que vira alerta no fechamento; o operador nunca "
                "vê o veredito (fechamento cego). Quem vê a diferença e o veredito de cada "
                "turno fechado é escolha daqui; o padrão é só o dono."
            ),
        },
    ),
    (
        "Balança etiquetadora",
        {
            "fields": (
                ("defaults_pos_scale_code_digits", "defaults_pos_scale_value_digits"),
                "scale_codes_display",
            ),
            "description": (
                "Como o PDV lê a etiqueta da balança: o 2 do começo, o código do produto na balança, "
                "o valor da peça em centavos e o verificador. O código de cada produto se liga na ficha "
                "do produto vendido por peso: Catálogo, Produtos, aba Configuração, Código na balança."
            ),
        },
    ),
    (
        "Venda sem conexão",
        {
            "fields": ("pos_offline_sale_enabled",),
            "description": (
                "Desligada, o PDV sem rede não cobra nem guarda venda, e o servidor recusa a "
                "venda guardada de um dispositivo antigo. Não pode ser ligada: a loja não tem "
                "emissor de NFC-e em contingência offline, e sem ele o PDV venderia sem nota."
            ),
        },
    ),
    (
        "Alertas de estoque",
        {
            "fields": ("defaults_stock_alert_cooldown_minutes",),
            "description": (
                "O limite de cada alerta (quantidade mínima por produto) fica em "
                "“Alertas de estoque”. Aqui você ajusta só a frequência de aviso."
            ),
        },
    ),
)

_INTEGRATIONS_FIELDSETS = (
    (
        "Pagamentos",
        {
            "fields": ("integrations_payment_pix", "integrations_payment_card"),
            "description": (
                "Escolha o gateway de cada meio de pagamento. Sobrescreve o padrão do "
                "sistema. Em branco, vale o do sistema."
            ),
        },
    ),
    (
        "Inteligência artificial: qual IA cada função usa",
        {
            "fields": tuple(
                name for key in ai_routes.ROUTE_KEYS
                for name in (ai_routes.connection_field(key), ai_routes.model_field(key))
            ),
            "description": (
                "Para cada função, a conexão de IA e o modelo. A lista mostra só as conexões "
                "ativas; provedor, endereço e chave ficam em Conexões de IA. “O modelo da "
                "conexão” usa o modelo cadastrado nela. Embaixo de cada função, se ela está "
                "pronta e, se não estiver, o motivo e o botão que resolve."
            ),
        },
    ),
    (
        "Freio de IA",
        {
            "fields": ("ai_limits",),
            "description": "Quanto a IA pode gastar por dia. O gasto de cada dia fica em Gasto de IA.",
        },
    ),
    (
        "Concierge pelo motor do framework",
        {
            "fields": ("conversational_live_inform", "conversational_live_handoff", "conversational_live_order"),
            "description": (
                "O que a Concierge pode fazer, por classe. Com a classe desligada, ela não faz aquilo e chama a "
                "equipe. Desligar \"pedido na conversa\" é o freio da escrita."
            ),
        },
    ),
    (
        "Remédios automáticos de incidente",
        {
            "fields": ("incident_remedies_mode",),
        },
    ),
    (
        "Notificações e fiscal",
        {
            "fields": ("integrations_notification_default", "integrations_fiscal"),
            "description": ("Canal padrão de notificação ao cliente e emissor fiscal. Em branco = herda do sistema."),
        },
    ),
    (
        "Atendimento no WhatsApp (ManyChat)",
        {
            "fields": ("integrations_manychat_live_chat_account",),
            "description": (
                "Onde a equipe responde quando a Concierge chama: a conversa do cliente na Caixa de "
                "Entrada do ManyChat."
            ),
        },
    ),
    (
        "Chat do iFood",
        {
            "fields": ("ifood_widget_id",),
            "description": (
                "O widget oficial do iFood no Gestor de pedidos: chat com o cliente, "
                "notificações e rastreio. Vazio, o Gestor não mostra o botão do iFood."
            ),
        },
    ),
    (
        "Campanhas de WhatsApp",
        {
            "fields": ("defaults_marketing_whatsapp_minimum_audience",),
            "description": (
                "Política da loja para campanhas gerais de Marketing enviadas por WhatsApp. "
                "Quem mudou e quando fica no histórico desta página."
            ),
        },
    ),
    (
        "Cerimônia do disparo",
        {
            "fields": (
                "marketing_ceremony_display",
                (
                    "defaults_marketing_ceremony_audience_percent",
                    "defaults_marketing_ceremony_spend_limit_q",
                ),
                (
                    "defaults_marketing_direct_message_cost_q",
                    "defaults_marketing_ceremony_recipient_floor",
                ),
                "defaults_marketing_ceremony_dual_control_multiple",
            ),
            "description": (
                "A partir de quantas PESSOAS um disparo de mensagem deixa de ser “leia o "
                "resumo e toque” e passa a pedir frase digitada e senha. Vale o que chegar "
                "primeiro: a fatia da base ou o teto de gasto. Postagem pública fica de "
                "fora: ela se apaga, não custa por pessoa, e o número de plataformas não "
                "mede risco. Quem mudou e quando fica no histórico desta página."
            ),
        },
    ),
    (
        "Capacidade dos apps de operação",
        {
            "fields": (
                ("defaults_operator_capacity_attention_percent", "defaults_operator_capacity_critical_percent"),
                "defaults_operator_capacity_sustain_minutes",
            ),
            "description": (
                "Cada app de operação (PDV, Cozinha, Pedidos, Produção, Marketing, "
                "B.I., Compras) mede a memória e a CPU do serviço em que roda e mostra no "
                "indicador de capacidade do rail. Estes limites decidem quando o indicador "
                "muda de cor e quando o gestor é avisado. Quem mudou e quando fica no "
                "histórico desta página."
            ),
        },
    ),
    (
        "Tabela oficial de CEST",
        {
            "fields": ("defaults_cest_reader_url",),
            "description": "A tabela chega sozinha toda semana. As versões ficam em Fiscal, Tabelas oficiais.",
        },
    ),
    (
        "Google Merchant Center",
        {
            "fields": ("google_merchant_display",),
            "description": (
                "A conta para onde o catálogo do canal do Google é enviado. Para mudar, use "
                "o botão “Google Merchant Center” no alto da página. A chave de acesso "
                "do Google fica na instalação do sistema, não aqui."
            ),
        },
    ),
    (
        "Canais do sistema",
        {
            "fields": ("channel_refs_display",),
            "description": (
                "Quais canais respondem pela Loja online e pelo PDV. Definidos na "
                "instalação do sistema e exibidos aqui só para conferência."
            ),
        },
    ),
)


def _section_form(fieldsets) -> type[ShopForm]:
    """Form de uma página focada: poda os campos fora deste domínio.

    Reusa toda a lógica (presence-aware) do ShopForm; só mantém os campos que
    aparecem nos ``fieldsets`` desta página, preservando os demais no save.
    """
    keep = set(flatten_fieldsets(fieldsets)) | {REASON_FIELD}

    class _SectionForm(ShopForm):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            for name in list(self.fields):
                if name not in keep:
                    self.fields.pop(name)

    return _SectionForm


class _ShopSingletonAdmin(HistoryReasonAdminMixin, ModelAdmin):
    """Base das páginas de configuração: singleton (sem add/delete; a lista
    redireciona direto para a edição do único registro)."""

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def changelist_view(self, request, extra_context=None):
        obj = self.model.objects.first()
        if obj:
            return self.changeform_view(request, str(obj.pk), extra_context=extra_context)
        return super().changelist_view(request, extra_context=extra_context)

    # ── Modo só leitura (quem vê sem poder editar, como a Gerente) ─────────
    #
    # Sem permissão de editar, o Django troca cada campo por um
    # ``AdminReadonlyField``. Os campos que só existem no form (as chaves de
    # ``Shop.defaults``/``integrations``) não são campo do modelo nem atributo do
    # admin: o rótulo caía no ``pretty_name`` do nome ("Integrations payment
    # pix") e o valor em branco (beta test 05/11/2026, ADM-08). Aqui cada um
    # desses ganha um leitor com o rótulo do form e o valor que o form mostraria.

    def _form_only_fields(self) -> frozenset[str]:
        cached = type(self).__dict__.get("_form_only_cache")
        if cached is not None:
            return cached
        names = set()
        form_class = getattr(type(self), "form", None)
        base_fields = getattr(form_class, "base_fields", {}) or {}
        model_fields = {f.name for f in self.model._meta.get_fields()}
        for name in flatten_fieldsets(getattr(type(self), "fieldsets", None) or ()):
            if name in base_fields and name not in model_fields:
                names.add(name)
        result = frozenset(names)
        type(self)._form_only_cache = result
        return result

    def __getattr__(self, name):
        if name.startswith("_") or name not in self._form_only_fields():
            raise AttributeError(name)
        field = type(self).form.base_fields[name]

        def reader(obj):
            return _readonly_form_value(type(self).form, obj, name)

        reader.short_description = field.label or name
        return reader


def _people(count) -> str:
    """"1 pessoa", "2 pessoas": a tela dizia "Pela fatia 1 pessoas"."""
    return f"{count} pessoa" if count == 1 else f"{count} pessoas"


def _readonly_form_value(form_class, obj, name: str) -> str:
    """O valor de um campo só do form, como o form o desenharia, em texto."""
    if obj is None:
        return "—"
    cache = getattr(obj, "_readonly_form_cache", None)
    if cache is None:
        cache = form_class(instance=obj)
        obj._readonly_form_cache = cache
    if name not in cache.fields:
        return "—"
    field = cache.fields[name]
    value = cache[name].value()
    if value in (None, "", [], ()):
        return "—"
    if isinstance(field, forms.BooleanField):
        return "Sim" if value else "Não"
    choices = {str(k): v for k, v in getattr(field, "choices", ()) or () if not isinstance(v, (list, tuple))}
    if choices:
        values = value if isinstance(value, (list, tuple)) else [value]
        return ", ".join(str(choices.get(str(v), v)) for v in values)
    if isinstance(value, (list, tuple)):
        return ", ".join(str(v) for v in value)
    return str(value)


@admin.register(Shop)
class ShopAdmin(_ShopSingletonAdmin):
    """Loja & contato — identidade, endereço e contato. Demais domínios têm
    páginas próprias (proxies de Shop)."""

    form = _section_form(_IDENTITY_FIELDSETS)
    fieldsets = _IDENTITY_FIELDSETS

    def has_add_permission(self, request):
        return not Shop.objects.exists()


@admin.register(ShopAppearance)
class ShopAppearanceAdmin(_ShopSingletonAdmin):
    form = _section_form(_APPEARANCE_FIELDSETS)
    fieldsets = _APPEARANCE_FIELDSETS
    readonly_fields = ("color_preview", "storefront_preview")

    @admin.display(description="Prévia da paleta (marca → RGB)")
    def color_preview(self, obj):
        """Swatches dos tokens (canais RGB no storefront)."""
        if not obj or not obj.pk:
            return "Salve a loja para ver a paleta."

        tokens = obj.design_tokens
        dark = tokens.get("dark", {})

        # Token groups to preview
        groups = [
            (
                "Primária",
                [
                    ("primary", "Primary"),
                    ("primary_hover", "Hover"),
                    ("secondary", "Secondary"),
                    ("accent", "Accent"),
                ],
            ),
            (
                "Superfícies",
                [
                    ("background", "Background"),
                    ("surface", "Surface"),
                    ("muted", "Muted"),
                    ("border", "Border"),
                ],
            ),
            (
                "Texto",
                [
                    ("foreground", "Foreground"),
                    ("foreground_muted", "Muted"),
                ],
            ),
            (
                "Status",
                [
                    ("success", "Success"),
                    ("warning", "Warning"),
                    ("error", "Error"),
                    ("info", "Info"),
                ],
            ),
        ]

        # Texto e layout saem dos componentes do Unfold. O ÚNICO estilo inline é a
        # cor do próprio swatch: ele existe para mostrar o hex que a pessoa
        # escolheu, e cor de marca arbitrária não vira classe utilitária.
        groups_html = []

        for group_label, items in groups:
            swatches = []
            for token_key, label in items:
                raw = tokens.get(token_key, "128 128 128")
                hex_color = _token_value_to_hex(raw)
                dark_raw = dark.get(token_key, raw)
                dark_hex = _token_value_to_hex(dark_raw)

                chips = format_html(
                    '<div class="flex rounded-default overflow-hidden border '
                    'border-base-200 dark:border-base-700">'
                    '<div class="w-9 h-9" style="background:{}" title="Claro: {}"></div>'
                    '<div class="w-9 h-9" style="background:{}" title="Escuro: {}"></div>'
                    "</div>",
                    hex_color,
                    hex_color,
                    dark_hex,
                    dark_hex,
                )
                caption = unfold_component(
                    "unfold/components/text.html",
                    children=label,
                    **{"class": "text-xs text-base-400 mt-0.5"},
                )
                value = unfold_component(
                    "unfold/components/text.html",
                    children=hex_color,
                    **{"class": "text-xs font-mono text-base-400 uppercase"},
                )
                swatches.append(
                    unfold_component(
                        "unfold/components/flex.html",
                        children=f"{chips}{caption}{value}",
                        col=1,
                        **{"class": "text-center"},
                    )
                )

            heading = unfold_component(
                "unfold/components/text.html",
                children=group_label,
                **{"class": "text-xs uppercase tracking-wide text-base-500 dark:text-base-400"},
            )
            row = unfold_component(
                "unfold/components/flex.html",
                children="".join(swatches),
                **{"class": "gap-1.5 mt-1"},
            )
            groups_html.append(
                unfold_component(
                    "unfold/components/flex.html",
                    children=f"{heading}{row}",
                    col=1,
                )
            )

        return unfold_component(
            "unfold/components/flex.html",
            children="".join(groups_html),
            col=1,
            **{"class": "gap-3 mt-1"},
        )

    @admin.display(description="Prévia da loja")
    def storefront_preview(self, obj):
        """A loja Nuxt abre na própria origem, sem depender de iframe no Admin."""
        if not obj or not obj.pk:
            return unfold_component(
                "unfold/components/text.html",
                children="Salve a loja para carregar a prévia da loja.",
            )

        from shopman.shop.services.storefront_links import home_url

        return unfold_component(
            "unfold/components/button.html",
            children="Abrir loja em nova aba",
            href=home_url() or "/",
            variant="default",
            size="sm",
            icon="open_in_new",
            attrs={"target": "_blank", "rel": "noopener noreferrer"},
        )



@admin.register(ShopSearch)
class ShopSearchAdmin(_ShopSingletonAdmin):
    form = _section_form(_SEARCH_FIELDSETS)
    fieldsets = _SEARCH_FIELDSETS


@admin.register(ShopOperation)
class ShopOperationAdmin(_ShopSingletonAdmin):
    form = _section_form(_OPERATION_FIELDSETS)
    fieldsets = _OPERATION_FIELDSETS
    readonly_fields = ("holiday_suggestions_display", "calendar_entries_display")
    actions_detail = ("record_calendar_decision", "remove_calendar_decision")

    @admin.display(description="Próximos feriados para confirmar")
    def holiday_suggestions_display(self, obj):
        if not obj or not obj.pk:
            return "Salve a loja para ver as sugestões."
        defaults = _shop_defaults(obj)
        closed_dates = defaults.get("closed_dates")
        if not isinstance(closed_dates, list):
            closed_dates = []
        start = timezone.localdate()
        suggestions = upcoming_holidays(
            start=start,
            end=start + timedelta(days=365),
            defaults=defaults,
        )
        state_labels = {
            "pending": "Pendente",
            "closed": "Fechado",
            "open": "Aberto",
            "special": "Horário especial",
        }
        scope_labels = {
            "national": "Nacional",
            "state": "Estadual",
            "city": "Municipal",
            "regional": "Regional",
        }
        rows = [
            [
                suggestion.day.strftime("%d/%m/%Y"),
                suggestion.label,
                scope_labels.get(suggestion.scope, "Regional"),
                state_labels[decision_for_day(suggestion.day, closed_dates)],
            ]
            for suggestion in suggestions
        ]
        return unfold_component(
            "unfold/components/table.html",
            table={"headers": ["Data", "Feriado", "Abrangência", "Decisão"], "rows": rows},
        )

    @admin.display(description="Decisões e fechamentos cadastrados")
    def calendar_entries_display(self, obj):
        if not obj or not obj.pk:
            return "Salve a loja para editar o calendário."
        entries = _shop_defaults(obj).get("closed_dates")
        if not isinstance(entries, list):
            entries = []
        rows = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            if entry.get("date"):
                period = str(entry["date"])
            else:
                period = f"{entry.get('from', '—')} → {entry.get('to', '—')}"
            if entry.get("closed") is False and entry.get("open") and entry.get("close"):
                decision = f"Aberto {entry['open']}–{entry['close']}"
            elif entry.get("closed") is False:
                decision = "Aberto no horário semanal"
            else:
                decision = "Fechado"
            rows.append([period, str(entry.get("label") or "—"), decision])
        return unfold_component(
            "unfold/components/table.html",
            table={"headers": ["Período", "Motivo", "Decisão"], "rows": rows},
        )

    @action(
        description="Registrar decisão no calendário",
        url_path="calendar-decision",
        icon="event_available",
        permissions=["change"],
        dialog={
            "title": "Registrar funcionamento",
            "description": (
                "Confirme um feriado, um fechamento ou um horário especial. "
                "Uma data já existente será atualizada, sem duplicar a decisão."
            ),
            "form_class": CalendarDecisionForm,
            "form_submit_text": "Salvar decisão",
        },
    )
    def record_calendar_decision(self, request, form, object_id):
        obj = self.get_object(request, object_id)
        if obj is None:
            self.message_user(request, "Loja não encontrada.", level=messages.ERROR)
            return HttpResponseRedirect(reverse("admin:shop_shopoperation_changelist"))
        defaults = dict(_shop_defaults(obj))
        closed_dates = defaults.get("closed_dates")
        if not isinstance(closed_dates, list):
            closed_dates = []
        entry = _calendar_decision_entry(form.cleaned_data)
        defaults["closed_dates"] = _replace_calendar_decision(closed_dates, entry)
        obj.defaults = defaults
        obj.save(update_fields=["defaults"])
        self.message_user(request, "Calendário atualizado.", level=messages.SUCCESS)
        if form.cleaned_data["decision"] == "closed":
            self._warn_orders_on_closed_days(request, form.cleaned_data)
        return HttpResponseRedirect(reverse("admin:shop_shopoperation_change", args=[obj.pk]))

    def _warn_orders_on_closed_days(self, request, cleaned_data):
        """Fechar um dia não mexe nos pedidos: avisa quem precisa remarcar."""
        from shopman.shop.services.closed_day_orders import (
            alert_orders_on_closed_day,
            open_orders_committed_between,
        )

        orders = open_orders_committed_between(cleaned_data["starts_on"], cleaned_data.get("ends_on"))
        if not orders:
            return
        alert_orders_on_closed_day(orders, reason=str(cleaned_data.get("label") or "").strip())
        refs = ", ".join(order.ref for order in orders)
        count = len(orders)
        noun = "pedido em aberto está marcado" if count == 1 else "pedidos em aberto estão marcados"
        self.message_user(
            request,
            f"Atenção: {count} {noun} para o período fechado ({refs}). "
            "Nenhum foi cancelado nem remarcado. O Gestor de pedidos recebeu um aviso "
            "por pedido para remarcar ou falar com o cliente.",
            level=messages.WARNING,
        )

    @action(
        description="Remover decisão do calendário",
        url_path="calendar-remove",
        icon="event_busy",
        variant=ActionVariant.DANGER,
        permissions=["change"],
        dialog={
            "title": "Remover esta decisão?",
            "description": (
                "Informe a mesma data inicial e, se houver, a data final mostrada na tabela. "
                "A grade semanal não será alterada."
            ),
            "form_class": CalendarRemovalForm,
            "form_submit_text": "Remover",
        },
    )
    def remove_calendar_decision(self, request, form, object_id):
        obj = self.get_object(request, object_id)
        if obj is None:
            self.message_user(request, "Loja não encontrada.", level=messages.ERROR)
            return HttpResponseRedirect(reverse("admin:shop_shopoperation_changelist"))
        defaults = dict(_shop_defaults(obj))
        closed_dates = defaults.get("closed_dates")
        if not isinstance(closed_dates, list):
            closed_dates = []
        updated = _remove_calendar_decision(
            closed_dates,
            starts_on=form.cleaned_data["starts_on"],
            ends_on=form.cleaned_data.get("ends_on"),
        )
        if len(updated) == len(closed_dates):
            self.message_user(request, "Nenhuma decisão corresponde a esse período.", level=messages.WARNING)
        else:
            defaults["closed_dates"] = updated
            obj.defaults = defaults
            obj.save(update_fields=["defaults"])
            self.message_user(request, "Decisão removida.", level=messages.SUCCESS)
        return HttpResponseRedirect(reverse("admin:shop_shopoperation_change", args=[obj.pk]))


@admin.register(ShopMenu)
class ShopMenuAdmin(_ShopSingletonAdmin):
    form = _section_form(_MENU_FIELDSETS)
    fieldsets = _MENU_FIELDSETS


@admin.register(ShopOrdering)
class ShopOrderingAdmin(_ShopSingletonAdmin):
    form = _section_form(_ORDERING_FIELDSETS)
    fieldsets = _ORDERING_FIELDSETS


@admin.register(ShopProduction)
class ShopProductionAdmin(_ShopSingletonAdmin):
    form = _section_form(_PRODUCTION_FIELDSETS)
    fieldsets = _PRODUCTION_FIELDSETS


@admin.register(ShopLoyalty)
class ShopLoyaltyAdmin(_ShopSingletonAdmin):
    form = _section_form(_LOYALTY_FIELDSETS)
    fieldsets = _LOYALTY_FIELDSETS


@admin.register(ShopPurchase)
class ShopPurchaseAdmin(_ShopSingletonAdmin):
    form = _section_form(_PURCHASE_FIELDSETS)
    fieldsets = _PURCHASE_FIELDSETS


@admin.register(ShopPos)
class ShopPosAdmin(_ShopSingletonAdmin):
    form = _section_form(_POS_FIELDSETS)
    fieldsets = _POS_FIELDSETS
    readonly_fields = ("scale_codes_display",)

    @admin.display(description="Códigos ligados")
    def scale_codes_display(self, obj):
        from shopman.shop.services import weighed_sale

        lines = weighed_sale.describe_scale_codes()
        if not lines:
            return (
                "Nenhum código ligado: o PDV recusa toda etiqueta da balança. Ligue o código "
                "na ficha de cada produto vendido por peso."
            )
        return "\n".join(lines)


@admin.register(ShopIntegrations)
class ShopIntegrationsAdmin(_ShopSingletonAdmin):
    form = _section_form(_INTEGRATIONS_FIELDSETS)
    fieldsets = _INTEGRATIONS_FIELDSETS
    readonly_fields = (
        "channel_refs_display",
        "marketing_ceremony_display",
        "google_merchant_display",
    )
    actions_detail = ("set_google_merchant", "register_google_merchant")
    # Rota de IA parada vira aviso no topo, com o botão que resolve (#2843).
    change_form_before_template = "admin/shop/ai_route_warnings.html"

    def changeform_view(self, request, object_id=None, form_url="", extra_context=None):
        extra_context = {**(extra_context or {}), "ai_route_warnings": ai_routes.warnings()}
        return super().changeform_view(request, object_id, form_url, extra_context)

    @admin.display(description="Conta gravada")
    def google_merchant_display(self, obj):
        current = _shop_defaults(obj).get(GOOGLE_MERCHANT_KEY) if obj else None
        if not isinstance(current, dict) or not current.get("account_id"):
            return "Nenhuma conta gravada. O envio ao Google fica parado até ela existir."
        registration = current.get("registration") if isinstance(current.get("registration"), dict) else {}
        if registration.get("gcp_ids"):
            registered = (
                f"Registrado em {registration.get('at', '')}, projeto "
                f"{', '.join(str(gcp) for gcp in registration['gcp_ids'])}"
            )
        else:
            registered = "Ainda não registrado neste Admin. Use “Registrar o envio no Google”."
        rows = [
            ["Conta do Merchant Center", str(current.get("account_id") or "")],
            ["Fonte de dados (API)", str(current.get("data_source_id") or "")],
            ["Idioma dos produtos", str(current.get("content_language") or GOOGLE_MERCHANT_DEFAULT_LANGUAGE)],
            ["Rótulo do feed", str(current.get("feed_label") or GOOGLE_MERCHANT_DEFAULT_FEED_LABEL)],
            ["Código da loja (retirada)", str(current.get("store_code") or "Sem retirada na loja")],
            ["Registro do envio", registered],
        ]
        return unfold_component(
            "unfold/components/table.html",
            table={"headers": ["Campo", "Valor"], "rows": rows},
        )

    @action(
        description="Google Merchant Center",
        url_path="google-merchant",
        icon="storefront",
        permissions=["change"],
        dialog={
            "title": "Google Merchant Center",
            "description": (
                "A conta e a fonte de dados para onde o catálogo do canal do Google é enviado. "
                "O que já está gravado aparece preenchido."
            ),
            "form_class": GoogleMerchantForm,
            "form_submit_text": "Salvar conta",
        },
    )
    def set_google_merchant(self, request, form, object_id):
        obj = self.get_object(request, object_id)
        if obj is None:
            self.message_user(request, "Loja não encontrada.", level=messages.ERROR)
            return HttpResponseRedirect(reverse("admin:shop_shopintegrations_changelist"))
        defaults = dict(_shop_defaults(obj))
        current = defaults.get(GOOGLE_MERCHANT_KEY)
        merged = dict(current) if isinstance(current, dict) else {}
        merged.update({
            name: form.cleaned_data[name]
            for name in ("account_id", "data_source_id", "content_language", "feed_label")
        })
        # Em branco tira a retirada na loja; não grava código vazio.
        if form.cleaned_data.get("store_code"):
            merged["store_code"] = form.cleaned_data["store_code"]
        else:
            merged.pop("store_code", None)
        defaults[GOOGLE_MERCHANT_KEY] = merged
        obj.defaults = defaults
        obj.save(update_fields=["defaults"])
        self.message_user(request, "Conta do Google Merchant Center salva.", level=messages.SUCCESS)
        return HttpResponseRedirect(reverse("admin:shop_shopintegrations_change", args=[obj.pk]))

    @action(
        description="Registrar o envio no Google",
        url_path="google-merchant-register",
        icon="how_to_reg",
        permissions=["change"],
        dialog={
            "title": "Registrar o envio no Google",
            "description": (
                "Liga, uma vez, o projeto do Google Cloud da chave do sistema à conta do "
                "Merchant Center. Sem isso, o Google recusa todo envio do catálogo. A chave "
                "precisa estar em Pessoas e acesso do Merchant Center com acesso de "
                "Administrador. Registrar de novo não desfaz nada."
            ),
            "form_class": GoogleMerchantRegistrationForm,
            "form_submit_text": "Registrar",
        },
    )
    def register_google_merchant(self, request, form, object_id):
        from shopman.shop.adapters import catalog_projection_google

        obj = self.get_object(request, object_id)
        if obj is None:
            self.message_user(request, "Loja não encontrada.", level=messages.ERROR)
            return HttpResponseRedirect(reverse("admin:shop_shopintegrations_changelist"))
        result = catalog_projection_google.register_gcp()
        if not result.ok:
            self.message_user(request, f"O Google não registrou o envio: {result.error}", level=messages.ERROR)
            return HttpResponseRedirect(reverse("admin:shop_shopintegrations_change", args=[obj.pk]))
        defaults = dict(_shop_defaults(obj))
        current = defaults.get(GOOGLE_MERCHANT_KEY)
        merged = dict(current) if isinstance(current, dict) else {}
        merged["registration"] = {
            "gcp_ids": list(result.gcp_ids),
            "at": format_local(timezone.localtime(), "%d/%m/%Y {clock}"),
        }
        defaults[GOOGLE_MERCHANT_KEY] = merged
        obj.defaults = defaults
        obj.save(update_fields=["defaults"])
        projects = ", ".join(result.gcp_ids) or "sem número informado"
        self.message_user(
            request, f"Envio registrado no Google. Projeto vinculado: {projects}.", level=messages.SUCCESS,
        )
        return HttpResponseRedirect(reverse("admin:shop_shopintegrations_change", args=[obj.pk]))

    @admin.display(description="A conta, com os números de hoje")
    def marketing_ceremony_display(self, obj):
        """O limiar vivo ao lado do ajuste — para o gestor conferir contra a realidade.

        Mostrar a base é o ponto: “2% da base” não quer dizer nada até alguém ver de que
        base se trata. O número é lido na hora, sem cache, porque é ele que o gestor usa
        para decidir se o limiar faz sentido.
        """
        from shopman.shop.marketing_policy import MarketingPolicy
        from shopman.shop.services.marketing_ceremony import (
            customer_base_size,
            invalidate_customer_base_size,
        )

        invalidate_customer_base_size()
        base = customer_base_size(refresh=True)
        policy = MarketingPolicy.from_defaults(_shop_defaults(obj) if obj else None)
        threshold = policy.ceremony_threshold(base)
        binding = {
            "percent": "a fatia da base",
            "spend": "o teto de gasto",
            "floor": "o piso (a base ainda é pequena para a fatia)",
        }[threshold.binding]
        spend_row = (
            _people(threshold.from_spend)
            if threshold.from_spend is not None
            else "sem teto (custo por mensagem em branco ou zero)"
        )
        rows = (
            ("Base de clientes", f"{_people(base)} no cadastro ativo"),
            ("Pela fatia", _people(threshold.from_percent)),
            ("Pelo gasto", spend_row),
            ("Vale", binding),
            (
                "Frase digitada + senha",
                f"a partir de {_people(threshold.typed)} "
                f"(≈ R$ {format_money(policy.estimated_cost_q(threshold.typed))} de mensagens)",
            ),
            (
                "Autenticador + segunda pessoa",
                f"a partir de {_people(threshold.dual_control)}",
            ),
        )
        body = format_html_join(
            "",
            '<div class="flex gap-3 py-1 border-b border-base-100 dark:border-base-800">'
            '<dt class="font-medium text-base-500 dark:text-base-400 w-56 shrink-0">{}</dt>'
            '<dd class="text-sm">{}</dd></div>',
            rows,
        )
        return format_html(
            '<dl class="flex flex-col">{}</dl>'
            '<p class="text-xs text-base-500 dark:text-base-400 mt-2">{}</p>',
            body,
            "Base de clientes = pessoas no cadastro ativo da casa (quem pediu para ser "
            "esquecido sai da conta). O histórico importado do Yooga vive no B.I. e não "
            "cria cadastro: quem só comprou no sistema antigo ainda não entra aqui.",
        )

    @admin.display(description="Canais do sistema")
    def channel_refs_display(self, obj):
        """Read-only: which Channel answers as Loja online / PDV (deployment config).

        Source of truth is settings/env (SHOPMAN_STOREFRONT/POS_CHANNEL_REF) — these
        are deployment identity, intentionally not editable by operators. Lê de
        settings (não importa storefront, respeitando a camada shop←storefront).
        """
        from django.conf import settings as dj_settings

        from shopman.shop.models import Channel

        pairs = (
            ("Loja online", dj_settings.SHOPMAN_STOREFRONT_CHANNEL_REF),
            ("PDV", dj_settings.SHOPMAN_POS_CHANNEL_REF),
        )
        rows = []
        for label, ref in pairs:
            channel = Channel.objects.filter(ref=ref).first()
            name = channel.name if channel else "(canal não encontrado)"
            rows.append((label, f"{ref} · {name}"))
        body = format_html_join(
            "",
            '<div class="flex gap-3 py-1 border-b border-base-100 dark:border-base-800">'
            '<dt class="font-medium text-base-500 dark:text-base-400 w-40 shrink-0">{}</dt>'
            '<dd class="text-sm">{}</dd></div>',
            rows,
        )
        return format_html('<dl class="flex flex-col">{}</dl>', body)


class NotificationTemplateForm(forms.ModelForm):
    """Legacy form kept read-only for the CAS-owned platform reference."""

    class Meta:
        model = NotificationTemplate
        fields = "__all__"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get("whatsapp_flow_ns")
        if field is not None:
            field.disabled = True
            field.help_text = (
                "Somente leitura. Altere em Marketing → Plataformas; esse comando "
                "revalida o flow ativo e exige versão, confirmação, TOTP e auditoria."
            )


@admin.register(NotificationTemplate)
class NotificationTemplateAdmin(ModelAdmin):
    form = NotificationTemplateForm
    # whatsapp_flow_ns é namespace técnico (fica no fieldset "WhatsApp", com ajuda);
    # não polui a lista, que fala evento → assunto → ativo.
    list_display = ("event", "subject", "is_active")
    list_filter = ("is_active", "event")
    search_fields = ("event", "subject", "body")
    readonly_fields = ("event", "is_active", "whatsapp_flow_ns")
    fieldsets = (
        (None, {
            "fields": ("event", "is_active"),
            "description": (
                "Modelo de mensagem enviado quando este evento acontece. "
                "Desative para silenciar o evento sem apagar o texto."
            ),
        }),
        ("Conteúdo", {
            "fields": ("subject", "body"),
            "description": "Assunto e corpo da mensagem (e-mail e canais de texto).",
        }),
        ("WhatsApp", {
            "fields": ("whatsapp_flow_ns",),
            "description": (
                "Somente leitura neste Admin. Use Marketing → Plataformas para mudar "
                "com verificação do flow ativo, CAS, confirmação, TOTP e auditoria."
            ),
        }),
    )
