"""Permission parity regression — guards the "bug-semente" (SEED-DATA-QUALITY Fase 0).

A runtime gate is dead code the moment it checks a permission that no group
grants: ``user.has_perm("cashman.adjust_shift")`` returns ``False`` for
every non-superuser, so the feature silently works only for superusers. That is
exactly what happened before Fase 0 (Gerente lacked ``adjust_cashshift`` and
``manage_operators``, the pre-cashman names of these grants).

This module canonizes the fix in two layers:

1. An explicit, readable ``(permission -> expected group)`` table asserted
   against the groups ``setup_groups`` actually builds. This documents intent and
   fails loudly if a specific grant is dropped.
2. A self-maintaining discovery pass that scrapes the real gate modules for the
   permission strings they require and asserts every one is granted to *some*
   group — so a newly added gate whose permission nobody grants fails here, even
   if we forget to update the table above. Perms that are intentionally not on an
   operator group live in an explicit, justified allow-list.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from django.contrib.auth.models import Group
from django.core.management import call_command

# Repo root: this file is <root>/shopman/shop/tests/test_group_permission_parity.py
_REPO_ROOT = Path(__file__).resolve().parents[3]

# Every module that contains a runtime RBAC gate (``user.has_perm(...)`` or an
# equivalent predicate). Kept in sync with the gate inventory in the plan.
GATE_FILES = [
    "shopman/backstage/permissions.py",
    "shopman/shop/services/pos.py",
    "shopman/backstage/admin/operators.py",
    "shopman/backstage/admin/pos.py",
    "shopman/backstage/admin/kds.py",
    "shopman/backstage/admin/closing.py",
    "shopman/backstage/admin/merges.py",
    "shopman/backstage/admin/terminal.py",
    "shopman/backstage/admin_console/cash_receipt.py",
    "shopman/backstage/admin/navigation.py",
    "shopman/backstage/api/operations.py",
    "shopman/backstage/api/operation_checklists.py",
    "shopman/backstage/api/ifood_store.py",
    "shopman/backstage/projections/production.py",
]

# Matches a permission literal like "cashman.adjust_shift" or
# "shop.manage_orders". f-strings that interpolate a column
# (f"shop.view_production_{column}") contain a brace before the closing quote and
# therefore do NOT match here — they are covered explicitly in the parity table.
_PERM_LITERAL = re.compile(r'"((?:shop|backstage|cashman)\.[a-z_]+)"')

# ---------------------------------------------------------------------------
# Explicit parity table: (permission, {groups that MUST grant it}).
# Derived by reading the gates; each row names the gate it protects.
# ---------------------------------------------------------------------------
PARITY_TABLE: list[tuple[str, set[str]]] = [
    # pos.py::_verify_manager_pin (POS manager approval) + cash adjust
    ("cashman.adjust_shift", {"Gerente"}),
    # admin/operators.py::PinCredentialAdmin (reset / provision operator PIN)
    ("cashman.manage_operators", {"Gerente"}),
    # permissions.can_close_day + admin/closing.py + admin_console/closing.py
    ("backstage.perform_closing", {"Gerente"}),
    # permissions.can_operate_pos + admin/pos.py + cashman.contrib.admin_unfold
    ("cashman.operate_pos", {"Caixa", "Gerente"}),
    # permissions.can_operate_kds + admin/kds.py
    ("backstage.operate_kds", {"Cozinha", "Caixa", "Gerente"}),
    # permissions.can_operate_production (dedicated floor app gate)
    # Produção (lote, ficha, estoque) e Cozinha (KDS) são grupos distintos (dono,
    # 21/12/2026, #5579): a Produção não abre o KDS e a Cozinha não opera o lote.
    ("backstage.operate_production", {"Produção", "Gerente"}),
    # permissions.can_operate_purchase (dedicated purchase/receipt app gate)
    ("backstage.operate_purchase", {"Gerente"}),
    # Abertura/rotina/fechamento operacional acontece no Gestor; a gerente pode
    # executar e fazer a segunda conferência sem entrar no Admin.
    ("backstage.perform_operation_task", {"Caixa", "Cozinha", "Produção", "Gerente"}),
    ("backstage.supervise_operation_task", {"Gerente"}),
    # api/purchase.py::PURCHASE_COUNT_PERMISSIONS (stock count = audit, same
    # ruler as cashman.audit_shift: it belongs to Dono, never to Gerente)
    ("backstage.audit_stock", {"Dono"}),
    # payman.contrib.admin_unfold.PaymentIntentAdmin (refund_row, refund_detail):
    # estornar é dinheiro, mesma régua do audit_shift. Do Dono, nunca do Gerente.
    ("payman.refund_paymentintent", {"Dono"}),
    # permissions.can_view_bi (o app do B.I., o tile da Central): só do Dono
    # (dono, 21/11/2026). Gerente fora, e a trava é test_gerente_sem_permissao_financeira.
    ("backstage.view_bi", {"Dono"}),
    # permissions.can_manage_orders (orders API + sidebar)
    ("shop.manage_orders", {"Caixa", "Gerente"}),
    # api/operations.py::OrderCancelView.ADVANCED_PERMISSION — cancelar depois de
    # PRONTO/FECHADO. Deliberadamente FORA do Caixa: ele cancela a esteira normal
    # com `manage_orders`; o degrau de depois é do gerente.
    ("shop.cancel_advanced_order", {"Gerente"}),
    # admin/merges.py::MergeAuditAdmin.undo_merge_row — desfazer a unificação de
    # dois cadastros. Fora do Caixa de propósito: ele UNIFICA no balcão (é a
    # saída do conflito de contato no meio da venda), e desfazer é revisão.
    ("shop.manage_customers", {"Gerente"}),
    # permissions.can_access_production / can_view_production_reports (full
    # access shortcut). Only Produção holds it: Gerente reaches the board through
    # its full set of fine-grained column perms (can_access_board), so it does
    # NOT need the coarse manage_production grant.
    ("shop.manage_production", {"Produção"}),
    # permissions.can_view_production_reports (OR com shop.manage_production).
    #
    # ⚠️ Isto VIVIA na allowlist de "não concedida de propósito", com a justificativa
    # de que `shop.manage_production` já cobria "Cozinha/Gerente". Só que essa
    # permissão é da Produção apenas — a linha logo acima diz isso —, e a Gerente chega
    # ao quadro pelas colunas finas, não por ela. Resultado: quem decide o que assar
    # não conseguia ler o histórico do que foi assado, e o teste que existe para pegar
    # esse buraco o escondia com uma frase.
    #
    # A lição não é sobre esta permissão: uma isenção que cita OUTRO grant precisa ser
    # verificada contra a tabela, senão ela envelhece sozinha e vira álibi.
    ("backstage.view_production_reports", {"Gerente"}),
    # resolve_production_access fine-grained columns (f-string perms, not
    # discoverable by the literal scan). Produção runs the floor
    # (planned/started/finished); Gerente also plans (suggested) and reconciles
    # (unsold).
    ("shop.view_production_planned", {"Produção", "Gerente"}),
    ("shop.edit_production_planned", {"Produção", "Gerente"}),
    ("shop.view_production_started", {"Produção", "Gerente"}),
    ("shop.edit_production_started", {"Produção", "Gerente"}),
    ("shop.view_production_finished", {"Produção", "Gerente"}),
    ("shop.edit_production_finished", {"Produção", "Gerente"}),
    ("shop.view_production_suggested", {"Gerente"}),
    ("shop.edit_production_suggested", {"Gerente"}),
    ("shop.view_production_unsold", {"Gerente"}),
    ("shop.edit_production_unsold", {"Gerente"}),
    # projections/production.py::can_void (Cancelar lote). Decisão do dono,
    # 05/11/2026: produção aberta impede selar o dia, e Gerente e Dono resolvem
    # dali cancelando o lote. Sem o grant, o lote de 4.200 do beta ficava preso:
    # só o superusuário cancelava. A Produção segue sem ele.
    ("backstage.void_production", {"Gerente", "Dono"}),
    # Fechar um lote com falta de insumo (decisão 3 do dono, D-042, WP-F11): a Gerente
    # e o Dono, escolhidos da lista, cada um com o próprio PIN. A Produção segue sem ele:
    # ela lê a falta e chama quem assina.
    ("backstage.override_production_shortage", {"Gerente", "Dono"}),
]

# ---------------------------------------------------------------------------
# Discovery allow-list: gate permissions that are intentionally NOT granted to
# any operator group. Each MUST be justified — an unjustified entry here would
# hide the very bug this test exists to catch.
# ---------------------------------------------------------------------------
UNGRANTED_BY_DESIGN: dict[str, str] = {
    # O Kitchen Sink é preview técnico, fora dos grupos de operação e do roteador
    # implantado. Só superusuário recebe esta permissão até existir um serviço de
    # preview isolado com público explicitamente escolhido.
    "backstage.view_operator_kitchen_sink": (
        "Protected technical preview; intentionally exclusive to superusers."
    ),
    # Compatibilidade temporária MKT-007: a permissão ampla ainda é consultada
    # somente para fallback auditado de view/edit/preview. `setup_groups` não a
    # concede mais; publish/fire/test/config continuam deny-safe.
    "shop.manage_campaigns": (
        "Legacy audit fallback only; intentionally absent from deployment groups."
    ),
    # High-risk production actions were split out before D1.  Their gates fail
    # closed until the business chooses which role receives each grant.
    "backstage.quick_finish_production": ("D1 pending: quick finish requires an explicit high-risk grant."),
    "backstage.reveal_production_blind_map": ("D1 pending: revealing blind weighing codes requires an explicit grant."),
    # `cashman.audit_shift` VIVIA AQUI e saiu — vale dizer por quê, para ninguém
    # a trazer de volta achando que corrige algo.
    #
    # A justificativa antiga era "grant do dono, dado à mão a quem audita, não
    # persona". Foi exatamente isso que fez a permissão não ser administrada por
    # ninguém: sem grupo, ela só chegava a um superusuário ou a quem alguém
    # lembrasse de marcar na mão, e some da tela onde se administra papel. O
    # resultado prático é que nada no sistema a consultava — as telas mostravam
    # apuração para qualquer um com `operate_pos`.
    #
    # Agora existe o grupo "Dono", que é um PORTÃO e não uma persona, no mesmo
    # espírito do "Rules Managers": um lugar único, visível no Admin, onde se
    # concede o financeiro. O `Gerente` segue de fora de propósito.
}


def _granted_by_group() -> dict[str, set[str]]:
    """group_name -> set of 'app_label.codename' after setup_groups runs."""
    call_command("setup_groups")
    result: dict[str, set[str]] = {}
    for group in Group.objects.prefetch_related("permissions__content_type"):
        result[group.name] = {f"{p.content_type.app_label}.{p.codename}" for p in group.permissions.all()}
    return result


def _discover_gate_perms() -> set[str]:
    """Scrape gate modules for the permission literals they require."""
    found: set[str] = set()
    for rel in GATE_FILES:
        path = _REPO_ROOT / rel
        assert path.exists(), f"gate file missing: {rel} (update GATE_FILES?)"
        found.update(_PERM_LITERAL.findall(path.read_text(encoding="utf-8")))
    return found


@pytest.mark.django_db
def test_parity_table_every_gate_perm_is_granted_to_expected_group():
    """Each gate permission is granted to at least its intended group(s)."""
    granted = _granted_by_group()

    for perm, expected_groups in PARITY_TABLE:
        for group_name in expected_groups:
            assert group_name in granted, f"expected group {group_name!r} does not exist (needed to grant {perm!r})"
            assert perm in granted[group_name], (
                f"RBAC parity broken: gate requires {perm!r} but group "
                f"{group_name!r} does not grant it. A user in {group_name!r} "
                f"would hit a dead gate. Add it in setup_groups.py."
            )


@pytest.mark.django_db
def test_discovered_gate_perms_are_covered_by_some_group():
    """Self-maintaining: any gate perm scraped from source must be grantable.

    Guards against adding a new ``has_perm(...)`` gate without wiring the
    permission into any group. Perms intentionally off the operator groups must
    be justified in UNGRANTED_BY_DESIGN.
    """
    granted = _granted_by_group()
    all_granted: set[str] = set().union(*granted.values()) if granted else set()

    discovered = _discover_gate_perms()
    # Sanity: the scan actually found the gates (not a silent no-op).
    assert "cashman.adjust_shift" in discovered, "discovery regex found no adjust_shift gate — the scan is broken"
    assert "cashman.operate_pos" in discovered

    dead_gates = {perm for perm in discovered if perm not in all_granted and perm not in UNGRANTED_BY_DESIGN}
    assert not dead_gates, (
        "Dead RBAC gate(s) found: these permissions are required by a runtime "
        f"gate but granted to NO group: {sorted(dead_gates)}. Either grant them "
        "in setup_groups.py or add a justified entry to UNGRANTED_BY_DESIGN."
    )

    # Keep the allow-list honest: an exception that is actually granted (or no
    # longer a real gate) should be removed so the list stays meaningful.
    for perm in UNGRANTED_BY_DESIGN:
        assert perm not in all_granted, (
            f"{perm!r} is in UNGRANTED_BY_DESIGN but IS granted to a group — remove the stale exception."
        )
        assert perm in discovered, (
            f"{perm!r} is in UNGRANTED_BY_DESIGN but no gate references it — remove the stale exception."
        )
