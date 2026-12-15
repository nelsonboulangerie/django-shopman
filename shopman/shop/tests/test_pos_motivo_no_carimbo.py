"""O carimbo do gerente só leva motivo na liberação acima do plano (#3688).

Texto longo é cortado (o motivo é opcional e não barra a liberação), e o que não
é texto vira vazio: nunca um porquê que ninguém escreveu.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model

pytestmark = pytest.mark.django_db


def test_motivo_sem_linha_acima_do_plano_nao_entra_no_carimbo():
    """Só a liberação acima do plano leva motivo; texto longo é cortado e o que não é texto some."""
    from django.core import signing

    from shopman.shop.services import pos as pos_service

    gerente = get_user_model().objects.create_user(username="ana", password="x", is_staff=True)
    so_desconto = pos_service.issue_sale_approval(
        gerente, operator_username="marina", scope=pos_service.SaleApprovalScope(discount_q=600), note="Cortesia",
    )
    assert pos_service.sale_approval_note({"manager_approval": {"token": so_desconto}}) == ""

    linha = (("2026-12-16", "CR", "30", "22", "22"),)
    longo = pos_service.issue_sale_approval(
        gerente, operator_username="marina", scope=pos_service.SaleApprovalScope(over_plan=linha), note="x" * 250,
    )
    assert pos_service.sale_approval_note({"manager_approval": {"token": longo}}) == "x" * 200

    objeto = pos_service.issue_sale_approval(
        gerente, operator_username="marina", scope=pos_service.SaleApprovalScope(over_plan=linha),
        note={"motivo": "festa"},
    )
    assert signing.loads(objeto, salt=pos_service._SALE_APPROVAL_SALT)["m"] == ""
