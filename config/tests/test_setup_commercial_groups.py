from __future__ import annotations

from django.core.management import call_command
from shopman.guestman.models import PriceTier

from shopman.shop.models import Promotion, Shop


def test_setup_commercial_groups_installs_the_promised_defaults(db):
    call_command("setup_commercial_groups", verbosity=0)

    staff = PriceTier.objects.get(ref="staff")
    alliance = PriceTier.objects.get(ref="alianca-francesa")
    assert staff.name == "Equipe"
    assert staff.metadata == {
        "discount_kind": "equipe",
        "rounding": 50,
        "savings_message": "Hoje você economizou {amount} por ser da Equipe",
    }
    assert alliance.metadata["discount_kind"] == "parceiro"

    staff_discount = Promotion.objects.get(ref="grupo-staff")
    alliance_discount = Promotion.objects.get(ref="grupo-alianca-francesa")
    assert (staff_discount.type, staff_discount.value) == (Promotion.PERCENT, 30)
    assert staff_discount.customer_segments == ["staff"]
    assert staff_discount.fulfillment_types == ["pickup"]
    assert (alliance_discount.type, alliance_discount.value) == (Promotion.PERCENT, 15)
    assert alliance_discount.customer_segments == ["alianca-francesa"]
    assert alliance_discount.fulfillment_types == []


def test_setup_commercial_groups_repairs_row_without_discount_and_keeps_metadata(db):
    PriceTier.objects.create(
        ref="staff",
        name="Equipe",
        metadata={"custom": "keep", "discount_kind": "time"},
    )

    call_command("setup_commercial_groups", verbosity=0)

    tier = PriceTier.objects.get(ref="staff")
    assert tier.name == "Equipe"
    assert tier.metadata["custom"] == "keep"
    assert tier.metadata["discount_kind"] == "time"
    assert tier.metadata["rounding"] == 50
    assert Promotion.objects.filter(ref="grupo-staff", value=30, is_active=True).exists()


def test_instancia_sem_grupos_declarados_nao_ganha_os_da_nelson(db, settings):
    """Os grupos são dado da Instância (descritor), não do produto (A7-1)."""
    from pathlib import Path

    settings.SHOPMAN_INSTANCE_DESCRIPTOR = str(
        Path(__file__).resolve().parents[1] / "instances/counter-minimal.json"
    )

    call_command("setup_commercial_groups", verbosity=0)

    assert not PriceTier.objects.exists()
    assert not Promotion.objects.filter(ref__startswith="grupo-").exists()


def test_setup_commercial_groups_never_reverts_operator_edits(db):
    call_command("setup_commercial_groups", verbosity=0)
    tier = PriceTier.objects.get(ref="staff")
    tier.name = "Time da casa"
    tier.metadata = {"discount_kind": "beneficio-manual", "rounding": 0}
    tier.save()
    promo = Promotion.objects.get(ref="grupo-staff")
    promo.value = 12
    promo.is_active = False
    promo.save()

    call_command("setup_commercial_groups", verbosity=0)

    tier.refresh_from_db()
    promo.refresh_from_db()
    assert tier.name == "Time da casa"
    assert tier.metadata == {"discount_kind": "beneficio-manual", "rounding": 0}
    assert (promo.value, promo.is_active) == (12, False)


def test_setup_commercial_groups_does_not_grant_discount_to_unknown_legacy_group(db):
    PriceTier.objects.create(ref="staff", name="Convênio antigo", metadata={"owner": "manual"})

    call_command("setup_commercial_groups", verbosity=0)

    tier = PriceTier.objects.get(ref="staff")
    assert tier.name == "Convênio antigo"
    assert tier.metadata == {"owner": "manual"}
    assert not Promotion.objects.filter(ref="grupo-staff").exists()


def test_deploy_nao_recria_desconto_que_o_gestor_apagou(db):
    call_command("setup_commercial_groups", verbosity=0)
    Promotion.objects.filter(ref="grupo-staff").delete()
    PriceTier.objects.filter(ref="alianca-francesa").delete()
    Promotion.objects.filter(ref="grupo-alianca-francesa").delete()

    call_command("setup_commercial_groups", verbosity=0)

    assert not Promotion.objects.filter(ref__in=["grupo-staff", "grupo-alianca-francesa"]).exists()
    assert not PriceTier.objects.filter(ref="alianca-francesa").exists()


def test_deploy_nao_recria_grupo_apagado_quando_o_desconto_ficou(db):
    call_command("setup_commercial_groups", verbosity=0)
    PriceTier.objects.filter(ref="staff").delete()

    call_command("setup_commercial_groups", verbosity=0)

    assert not PriceTier.objects.filter(ref="staff").exists()
    assert Promotion.objects.filter(ref="grupo-staff").exists()


def test_grupo_antigo_sem_desconto_apagado_nao_volta_com_desconto(db):
    Shop.objects.create(name="Loja")
    PriceTier.objects.create(ref="staff", name="Convênio antigo", metadata={"owner": "manual"})
    call_command("setup_commercial_groups", verbosity=0)
    PriceTier.objects.filter(ref="staff").delete()

    call_command("setup_commercial_groups", verbosity=0)

    assert not PriceTier.objects.filter(ref="staff").exists()
    assert not Promotion.objects.filter(ref="grupo-staff").exists()
