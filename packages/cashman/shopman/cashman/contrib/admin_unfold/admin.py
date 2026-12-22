"""Cashman Admin (Unfold): terminal editável, turno e livro só leitura.

O turno e o livro são mutados exclusivamente pelos services do pacote; o Admin
mostra e não corrige. A linha do tempo do turno é o inline de lançamentos, em
ordem cronológica de propósito: a pergunta que ela responde é "o que houve
neste turno", e isso se lê de cima para baixo como aconteceu.

⚠️ Esperado, contado e diferença aparecem AQUI (retaguarda, ``audit_shift``) e
nunca numa projection de terminal: é o fechamento cego (ADR-011 §4).

⚠️ E "aqui" quer dizer **só para quem audita**. Até 20/08/2026 esta tela também
abria para ``operate_pos`` — a permissão do caixa —, e o balcão lia o esperado
antes de contar. Um gabarito na tela ao lado transforma o fechamento cego em
digitação: era o único controle que pega falta, e ele saía anulado sem deixar
rastro. O gate agora é ``audit_shift``, e mais nada.
"""

from __future__ import annotations

from django.contrib import admin
from django.db.models import Count, Q, Sum
from django.utils.translation import gettext_lazy as _
from shopman.cashman.models import Entry, Shift, Terminal
from shopman.cashman.services import ledger
from shopman.utils.contrib.admin_unfold.badges import unfold_badge, unfold_badge_numeric
from shopman.utils.contrib.admin_unfold.base import BaseModelAdmin, BaseTabularInline
from shopman.utils.formatting import format_local
from shopman.utils.monetary import format_money
from unfold.decorators import display

_KIND_COLORS = {
    Entry.Kind.FLOAT_IN: "base",
    Entry.Kind.SALE: "green",
    Entry.Kind.COD_SETTLED: "green",
    Entry.Kind.ACCOUNT_SETTLED: "green",
    Entry.Kind.CASH_IN: "green",
    Entry.Kind.REFUND: "orange",
    Entry.Kind.CASH_OUT: "orange",
    Entry.Kind.COURIER_OUT: "orange",
    Entry.Kind.COURIER_IN: "green",
    Entry.Kind.COUNT: "blue",
    Entry.Kind.COUNT_CORRECTION: "blue",
    Entry.Kind.DRAWER_UNLOCK: "yellow",
    Entry.Kind.DRAWER_OPEN: "yellow",
}

#: Como a abertura chegou à gaveta (``drawer_open.payload["via"]``).
_DRAWER_VIA_LABELS = {
    "relay": "pelo relay do balcão",
    "local": "no próprio balcão",
}

#: O que o agente do balcão respondeu ao pulso (nota ``drawer_pulse_result``).
_PULSE_RESULT_LABELS = {
    "sent": "pulso entregue à impressora da gaveta",
    "failed": "pulso recusado pelo agente do balcão",
    "expired": "pulso não chegou ao balcão (agente sem resposta)",
    "uncertain": "pulso sem confirmação do agente",
}

#: O meio da venda, como o gestor fala. O payload guarda o código (``cash``,
#: ``mixed``…); a tela mostrava o código cru (beta test 05/11/2026, ADM-11).
_SALE_METHOD_LABELS = {
    "cash": "dinheiro",
    "credit": "crédito",
    "debit": "débito",
    "card": "cartão",
    "pix": "Pix",
    "mixed": "pagamento misto",
    "account": "na conta do cliente",
    "external": "pago fora do caixa",
}

#: O resultado da impressão do comprovante (mesmo vocabulário do comprovante do
#: caixa, ``backstage/projections/cash_receipt.py``).
_RECEIPT_STATUS_LABELS = {
    "pending": "comprovante sem confirmação",
    "printed": "comprovante impresso",
    "sent": "comprovante enviado, sem confirmação",
    "failed": "comprovante falhou",
    "skipped": "sem impressora",
}

#: As notas que o backstage escreve no livro com evento conhecido. A chave
#: ``event`` é o schema (docs/reference/data-schemas.md); o pacote só lê.
TOLERANCE_EVENT = "cash_tolerance"
PULSE_RESULT_EVENT = "drawer_pulse_result"


def _money(amount_q: int) -> str:
    sign = "+" if amount_q > 0 else ("" if amount_q == 0 else "−")
    return f"{sign}R$ {format_money(abs(amount_q))}"


def entry_detail(entry: Entry) -> str:
    """Uma frase por lançamento, a partir do payload de cada tipo."""
    payload = entry.payload or {}
    kind = entry.kind
    parts: list[str] = []
    if kind == Entry.Kind.SALE:
        received, change = payload.get("received_q"), payload.get("change_q")
        if payload.get("method"):
            method = str(payload["method"])
            parts.append(_SALE_METHOD_LABELS.get(method, method))
        if received:
            parts.append(f"recebido R$ {format_money(int(received))}")
        if change:
            parts.append(f"troco R$ {format_money(int(change))}")
    elif kind == Entry.Kind.COUNT:
        parts.append(f"contado R$ {format_money(int(payload.get('counted_q') or 0))}")
        # ``supervisory`` saiu com a custódia da gaveta (turno sem dono não tem
        # substituto). Lançamentos ANTIGOS ainda trazem a chave, e o livro é
        # imutável: por isso ela continua sendo lida aqui, e só aqui.
        if payload.get("supervisory"):
            parts.append("fechamento supervisório")
        if payload.get("notes"):
            parts.append(str(payload["notes"]))
    elif kind == Entry.Kind.CHANGE_REQUESTED:
        if payload.get("amount_q"):
            parts.append(f"R$ {format_money(int(payload['amount_q']))}")
        # As denominações saem em dinheiro, não por rótulo: a tabela de rótulos
        # é política do PDV e vive no `backstage` — o pacote não a importa, e
        # `format_money` diz a mesma coisa sem atravessar a fronteira.
        pedidas = payload.get("denominations") or []
        if pedidas:
            parts.append("em " + ", ".join(format_money(int(v)) for v in pedidas))
        if payload.get("note"):
            parts.append(str(payload["note"]))
    elif kind == Entry.Kind.DRAWER_OPEN:
        purpose = payload.get("purpose") or "no_sale"
        parts.append("venda" if purpose == "sale" else "sem venda")
        via = _DRAWER_VIA_LABELS.get(str(payload.get("via") or ""))
        if via:
            parts.append(via)
        if payload.get("station_device_id"):
            parts.append(f"dispositivo {payload['station_device_id']}")
    elif kind == Entry.Kind.NOTE and payload.get("event") == PULSE_RESULT_EVENT:
        parts.append(_PULSE_RESULT_LABELS.get(str(payload.get("status") or ""), "pulso"))
        if payload.get("detail"):
            parts.append(str(payload["detail"]))
    elif kind == Entry.Kind.NOTE and payload.get("event") == TOLERANCE_EVENT:
        parts.append(tolerance_sentence(payload))
    elif kind == Entry.Kind.DRAWER_UNLOCK and payload.get("drawer_raw"):
        parts.append(f"sensor {payload['drawer_raw']}")
    elif kind == Entry.Kind.RECEIPT_RESULT:
        status = str(payload.get("status") or "")
        parts.append(_RECEIPT_STATUS_LABELS.get(status, status))
        if payload.get("detail"):
            parts.append(str(payload["detail"]))
    elif kind == Entry.Kind.NOTE and payload.get("text"):
        parts.append(str(payload["text"]))
    if entry.reason:
        parts.append(entry.reason)
    if entry.approved_by_id:
        parts.append(f"autorizado por {entry.approved_by.get_username()}")
    if entry.order_ref:
        parts.append(f"pedido {entry.order_ref}")
    return " · ".join(p for p in parts if p)


def tolerance_sentence(payload: dict) -> str:
    """O veredito da tolerância, como o gerente lê: dentro ou fora, e de quanto."""
    within = bool(payload.get("within"))
    tolerance = int(payload.get("tolerance_q") or 0)
    difference = int(payload.get("difference_q") or 0)
    verdict = "dentro da tolerância" if within else "fora da tolerância"
    return f"{verdict} (diferença {_money(difference)}, tolerância R$ {format_money(tolerance)})"


def latest_tolerance(shift) -> dict | None:
    """O último veredito de tolerância do turno (a correção da contagem refaz)."""
    note = (
        Entry.objects.filter(shift=shift, kind=Entry.Kind.NOTE, payload__event=TOLERANCE_EVENT)
        .order_by("-at", "-id")
        .first()
    )
    return dict(note.payload) if note is not None else None


class EntryInline(BaseTabularInline):
    """A linha do tempo do turno. Só leitura, em ordem cronológica."""

    model = Entry
    fk_name = "shift"
    extra = 0
    can_delete = False
    verbose_name = _("lançamento")
    verbose_name_plural = _("linha do tempo do turno")
    fields = ("at_display", "kind_badge", "amount_display", "operator", "detail_display")
    readonly_fields = fields
    ordering = ("at", "id")

    def has_add_permission(self, request, obj=None):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @display(description=_("Quando"))
    def at_display(self, obj):
        return format_local(obj.at, "%d/%m {clock}")

    @display(description=_("Tipo"))
    def kind_badge(self, obj):
        return unfold_badge(obj.get_kind_display(), _KIND_COLORS.get(obj.kind, "base"))

    @display(description=_("Efeito"))
    def amount_display(self, obj):
        if obj.amount_q == 0:
            return "—"
        return unfold_badge_numeric(_money(obj.amount_q), "green" if obj.amount_q > 0 else "orange")

    @display(description=_("Detalhe"))
    def detail_display(self, obj):
        return entry_detail(obj)


@admin.register(Terminal)
class TerminalAdmin(BaseModelAdmin):
    list_display = ("ref", "label", "channel_ref", "location_ref", "active_badge")
    list_filter = ("is_active", "channel_ref")
    search_fields = ("ref", "label", "location_ref")
    ordering = ("ref",)
    compressed_fields = True

    @display(description=_("Ativo"))
    def active_badge(self, obj):
        return unfold_badge("ativo" if obj.is_active else "inativo", "green" if obj.is_active else "base")


@admin.register(Shift)
class ShiftAdmin(BaseModelAdmin):
    """Só leitura: o turno nasce e fecha pelo PDV; aqui se confere."""

    list_display = (
        # A GAVETA primeiro: a custódia é dela, e é assim que se procura um turno.
        "terminal",
        "opened_by",
        "opened_at",
        "status_badge",
        "expected_display",
        "counted_display",
        "difference_display",
        "tolerance_display",
    )
    list_filter = ("status", "terminal", "opened_at")
    # ``opened_by`` é FK para User: buscar nele direto vira ``opened_by__icontains``,
    # que o Django recusa em relação e derruba a busca global inteira.
    #
    # ⚠️ Buscar por operador aqui acha só quem ABRIU a gaveta. Quem trabalhou no
    # turno se procura no LIVRO (``Entry.operator``), porque é lá que a resposta
    # existe: várias pessoas dividem o mesmo turno.
    search_fields = (
        "opened_by__username", "opened_by__first_name", "opened_by__last_name",
        "terminal__ref", "terminal__label",
    )
    readonly_fields = (
        "terminal",
        "opened_by",
        "opened_at",
        "closed_at",
        "status",
        "expected_display",
        "counted_display",
        "difference_display",
        "tolerance_display",
        "drawer_openings_display",
    )
    inlines = [EntryInline]
    ordering = ("-opened_at",)
    list_fullwidth = True
    compressed_fields = True

    def get_queryset(self, request):
        # Esperado, diferença e "houve contagem?" são somas do livro. Anotar
        # aqui evita um `Σ` por linha na lista sem criar coluna no turno (não
        # ter a coluna é o que garante o fechamento cego por construção).
        counting = Q(entries__kind__in=[Entry.Kind.COUNT, Entry.Kind.COUNT_CORRECTION])
        return (
            super()
            .get_queryset(request)
            .select_related("opened_by", "terminal")
            .annotate(
                _expected_q=Sum("entries__amount_q", filter=~counting),
                _difference_q=Sum("entries__amount_q", filter=counting),
                _counts=Count("entries", filter=Q(entries__kind=Entry.Kind.COUNT)),
            )
        )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def has_view_permission(self, request, obj=None):
        # Só ``audit_shift``. Quem OPERA o caixa não vê esperado, contado nem
        # diferença: se visse, contaria conferindo um gabarito e o fechamento
        # cego não pegaria mais nada. O gerente também não tem a permissão
        # (``setup_groups`` dá a ele ``operate_pos``/``adjust_shift``), e é de
        # propósito — ele opera e autoriza exceção; quem audita é outra pessoa.
        # Uma identidade só (D1-B): quem está logado É quem opera.
        return request.user.has_perm("cashman.audit_shift")

    @display(description=_("Status"))
    def status_badge(self, obj):
        return unfold_badge(obj.get_status_display().lower(), "yellow" if obj.is_open else "green")

    @display(description=_("Esperado"))
    def expected_display(self, obj):
        return f"R$ {format_money(int(_annotated(obj, '_expected_q', lambda: ledger.expected_before_count(obj)) or 0))}"

    @display(description=_("Contado"))
    def counted_display(self, obj):
        if not _has_count(obj):
            return "—"
        expected = int(_annotated(obj, "_expected_q", lambda: ledger.expected_before_count(obj)) or 0)
        difference = int(_annotated(obj, "_difference_q", lambda: ledger.difference(obj)) or 0)
        return f"R$ {format_money(expected + difference)}"

    @display(description=_("Diferença"))
    def difference_display(self, obj):
        if not _has_count(obj):
            return "—"
        difference = int(_annotated(obj, "_difference_q", lambda: ledger.difference(obj)) or 0)
        return unfold_badge_numeric(_money(difference), "green" if difference == 0 else "yellow")


    @display(description=_("Tolerância"))
    def tolerance_display(self, obj):
        verdict = latest_tolerance(obj)
        if verdict is None:
            return "—"
        within = bool(verdict.get("within"))
        return unfold_badge("dentro" if within else "fora", "green" if within else "red")

    @display(description=_("Aberturas da gaveta"))
    def drawer_openings_display(self, obj):
        """Quantas vezes a gaveta abriu, por quê e de onde: o rastro da diferença."""
        openings = list(obj.entries.filter(kind=Entry.Kind.DRAWER_OPEN).values_list("payload", flat=True))
        if not openings:
            return "nenhuma"
        sales = sum(1 for p in openings if (p or {}).get("purpose") == "sale")
        relay = sum(1 for p in openings if (p or {}).get("via") == "relay")
        no_sale = len(openings) - sales
        return (
            f"{len(openings)} no total · {sales} por venda · {no_sale} sem venda · "
            f"{relay} pelo tablet (relay). Cada uma está na linha do tempo, com quem, de onde e por quê."
        )


def _annotated(obj, name: str, fallback):
    """Usa a anotação da lista quando existe; na tela de detalhe, calcula do livro."""
    value = getattr(obj, name, None)
    return fallback() if value is None and not hasattr(obj, name) else value


def _has_count(obj) -> bool:
    if hasattr(obj, "_counts"):
        return bool(obj._counts)
    return obj.entries.filter(kind=Entry.Kind.COUNT).exists()
