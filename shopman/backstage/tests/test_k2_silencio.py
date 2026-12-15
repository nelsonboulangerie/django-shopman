"""K2 (#3918): as partes do backstage já zeradas não engolem falha em silêncio.

A base do K2 (`scripts/silent_swallow_base.json`) guarda a dívida que já existia e
só encolhe. Cada onda do backstage zera um pedaço (a falha que muda o que alguém vê
grita com evento nomeado; o silêncio certo ganha o marcador com o motivo) e o
pedaço entra aqui: daí em diante, nele, nenhum silêncio sem marcador, nem na base.

O gate mora fora da árvore do pacote, então o módulo é carregado por caminho, como
em `shopman/shop/tests/test_silent_swallow_gate.py`.
"""

from __future__ import annotations

import ast
import importlib.util
import json
import sys
from pathlib import Path

_RAIZ = Path(__file__).resolve().parents[3]
_SCRIPT = _RAIZ / "scripts" / "check_silent_swallow.py"
_BASE = _RAIZ / "scripts" / "silent_swallow_base.json"

if "check_silent_swallow" in sys.modules:
    check_silent_swallow = sys.modules["check_silent_swallow"]
else:
    _spec = importlib.util.spec_from_file_location("check_silent_swallow", _SCRIPT)
    check_silent_swallow = importlib.util.module_from_spec(_spec)
    # Registro antes do exec: `@dataclass` resolve as anotações por `sys.modules`.
    sys.modules["check_silent_swallow"] = check_silent_swallow
    _spec.loader.exec_module(check_silent_swallow)

#: Pedaços do backstage já zerados na régua do K2. Entra o pedaço cuja onda zerou.
K2_BACKSTAGE_ZERADOS = (
    "shopman/backstage/services/",  # DEV-2026-1217
    "shopman/backstage/models/",  # DEV-2026-1217
    "shopman/backstage/permissions.py",  # DEV-2026-1217
    "shopman/backstage/api/",  # DEV-2026-1223
    "shopman/backstage/admin/",  # DEV-2026-1223
    "shopman/backstage/data_readiness/",  # DEV-2026-1223
    "shopman/backstage/projections/order_queue.py",  # DEV-2026-1226
    "shopman/backstage/projections/pos.py",  # DEV-2026-1226
    "shopman/backstage/projections/production.py",  # DEV-2026-1226
    "shopman/backstage/projections/purchase.py",  # DEV-2026-1226
)


def _zerado(caminho: str) -> bool:
    return caminho.startswith(K2_BACKSTAGE_ZERADOS)


def test_backstage_zerado_sem_silencio_sem_marcador():
    """Nos pedaços zerados, toda falha engolida grita ou diz por que se cala."""
    mudos = []
    for arquivo in sorted((_RAIZ / "shopman/backstage").rglob("*.py")):
        caminho = arquivo.relative_to(_RAIZ).as_posix()
        if not _zerado(caminho) or not check_silent_swallow.is_production_python(caminho):
            continue
        veredito = check_silent_swallow.scan_file(_RAIZ, caminho)
        if veredito is not None:
            mudos.extend(f"{s.path}:{s.line} ({s.kind}) {s.snippet}" for s in veredito.mute)
    assert mudos == [], "silêncio sem `silêncio-deliberado:` num pedaço zerado\n" + "\n".join(mudos)


#: O evento nomeado de cada falha que grita, por arquivo (o contrato das DEV-2026-1217, 1223 e 1226).
K2_BACKSTAGE_EVENTOS = {
    "shopman/backstage/projections/order_queue.py": (
        "orders.ifood_prepaid_unreadable",
        "orders.courier_block_failed",
        "orders.kitchen_note_tags_read_failed",
        "order_queue.customer_profile_read_failed",
        "order_queue.customer_registry_read_failed",
        "order_queue.previous_order_read_failed",
        "order_queue.elapsed_label_failed",
        "order_queue.segment_label_failed",
        "order_queue.timestamp_unreadable",
        "order_queue.waitlist_badge_failed",
        "orders.awaiting_work_orders_import_failed",
        "order_queue.history_date_unreadable",
    ),
    "shopman/backstage/projections/pos.py": (
        "pos_seating_spots_lookup_failed",
        "pos_kitchen_stations_lookup_failed",
        "pos_terminal_cash_shift_lookup_failed",
        "pos_station_devices_lookup_failed",
        "pos.default_float_unreadable",
        "pos_address_map_flag_lookup_failed",
        "pos_shop_name_lookup_failed",
        "pos_shop_coordinates_lookup_failed",
        "pos_delivery_minimum_lookup_failed",
        "pos.amount_q_unreadable",
    ),
    "shopman/backstage/projections/production.py": (
        "production.mise_en_place_conversions_failed",
        "production.mise_en_place_availability_failed",
        "production.order_due_time_failed",
        "production.suggested_qty_unreadable",
        "production.formula_version_ref_unreadable",
        "production.linked_order_refs_failed",
        "production.lot_deviation_unreadable",
        "production.default_max_started_minutes_failed",
        "decimal_meta_parse_failed",
        "production.suggestion_day_unreadable",
        "production.suggestion_date_unreadable",
        "production_decimal_value_parse_failed",
    ),
    "shopman/backstage/projections/purchase.py": (
        "purchase.internal_request_unreadable",
        "purchase.approximate_stock_failed",
        "purchase.stock_availability_failed",
        "purchase.policy_load_failed",
        "purchase.daily_use_failed",
        "purchase.weighted_usable_factor_failed",
        "purchase.recipes_failed",
        "purchase.last_delivery_expiry_failed",
        "purchase.last_delivery_failed",
        "purchase.supplier_meta_unreadable",
    ),
    "shopman/backstage/api/feeds.py": ("feeds.switch_date_unreadable",),
    "shopman/backstage/permissions.py": ("cash_difference_audience_lookup_failed",),
    "shopman/backstage/services/blind_prep_codes.py": ("blind_window.calendar_failed",),
    "shopman/backstage/services/cash_tolerance.py": ("cash_tolerance.shop_lookup_failed",),
    "shopman/backstage/services/courier_reminder.py": ("courier_reminder.stamp_unreadable",),
    "shopman/backstage/services/day_similarity.py": (
        "day_similarity.seasons_unavailable",
        "day_similarity.calendar_unavailable",
        "day_similarity.episodes_unavailable",
    ),
    "shopman/backstage/services/episodes.py": ("episodes.config_unavailable",),
    "shopman/backstage/services/integration_readiness.py": (
        "integration_readiness.ncm_scan_failed",
        "integration_readiness.shop_document_failed",
    ),
    "shopman/backstage/services/order_board_layout.py": ("order_board_layout.stored_columns_invalid",),
    "shopman/backstage/services/pos.py": ("pos.drawer_duration_unreadable",),
    "shopman/backstage/services/pos_hardware.py": (
        "pos_drawer_idle_lookup_failed",
        "pos_hardware.config_int_unreadable",
    ),
    "shopman/backstage/services/pos_terminal.py": ("pos_terminal.config_int_unreadable",),
    "shopman/backstage/services/purchase.py": (
        "purchase.shop_name_failed",
        "purchase.invoice_total_unreadable",
        "purchase.receipt_moment_unreadable",
        "purchase.receipt_volume_count_unreadable",
        "purchase.supplier_lead_time_unreadable",
    ),
    "shopman/backstage/services/recipe_matching.py": (
        "recipe_matching.materials_unavailable",
        "recipe_matching.usage_unavailable",
    ),
    "shopman/backstage/services/refund_retry.py": ("refund_retry.late_payment_intent_unreadable",),
}


def _eventos_altos(caminho: str) -> set[str]:
    """O evento (primeira palavra da mensagem) de cada `logger.warning`/`error` do arquivo."""
    arvore = ast.parse((_RAIZ / caminho).read_text(encoding="utf-8"))
    eventos = set()
    for no in ast.walk(arvore):
        if (
            isinstance(no, ast.Call)
            and isinstance(no.func, ast.Attribute)
            and no.func.attr in ("warning", "error", "exception")
            and no.args
            and isinstance(no.args[0], ast.Constant)
            and isinstance(no.args[0].value, str)
        ):
            eventos.add(no.args[0].value.split(" ", 1)[0])
    return eventos


def test_falha_que_grita_tem_o_evento_nomeado():
    """Cada falha promovida grita com o evento do contrato, em `warning` ou acima."""
    faltam = [
        f"{caminho}: {evento}"
        for caminho, eventos in sorted(K2_BACKSTAGE_EVENTOS.items())
        for evento in eventos
        if evento not in _eventos_altos(caminho)
    ]
    assert faltam == [], "evento nomeado ausente ou abaixo de warning\n" + "\n".join(faltam)


def test_base_do_k2_sem_divida_dos_pedacos_zerados():
    """A base do K2 não guarda mais nenhum sítio dos pedaços zerados."""
    base = json.loads(_BASE.read_text(encoding="utf-8")).get("shopman/backstage", {})
    restos = sorted(caminho for caminho in base if _zerado(caminho))
    assert restos == [], "a base do K2 ainda guarda dívida de pedaço zerado\n" + "\n".join(restos)
