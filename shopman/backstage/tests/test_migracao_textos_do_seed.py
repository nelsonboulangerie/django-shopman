"""Os textos e o grupo padrão do seed chegam ao banco vivo, sem pisar no que a casa editou (DEV-2026-1631)."""

import json
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

from django.apps import apps
from shopman.guestman.models import Customer, PriceTier

from shopman.backstage.models import ConsumptionRole, OperationChecklistTemplate
from shopman.shop.models import AnnouncementTemplate, Campaign, QualityDefect

NAME = "shopman.backstage.migrations.0128_textos_que_o_seed_ja_trocou"
ROOT = Path(__file__).resolve().parents[3]


def _migration():
    assert find_spec(NAME) is not None, "falta a migração que leva os textos do seed ao banco vivo"
    return import_module(NAME)


def _before():
    migration = _migration()
    QualityDefect.objects.update_or_create(
        ref="underbaked", defaults={"label": "Assou pouco", "hint": migration.UNDERBAKED[0]},
    )
    for ref, (old, _new) in migration.ROLE_HINTS.items():
        ConsumptionRole.objects.update_or_create(ref=ref, defaults={"label": ref, "hint": old})
    for ref in migration.CHECKLISTS:
        OperationChecklistTemplate.objects.update_or_create(
            ref=ref, defaults={"title": ref, "description": migration.CHECKLIST_BEFORE},
        )
    PriceTier.objects.all().delete()
    PriceTier.objects.create(ref="varejo", name="Varejo")
    PriceTier.objects.create(ref="staff", name="Equipe")
    AnnouncementTemplate.objects.all().delete()
    name, body = migration.TEMPLATE_BEFORE
    return AnnouncementTemplate.objects.create(name=name, body=body)


def test_cada_texto_antigo_vira_o_do_seed(db):
    before, migration = _before(), _migration()
    campaign = Campaign.objects.create(name="Lote pronto", trigger="production_finished", template=before)

    migration.forwards(apps, None)

    assert QualityDefect.objects.get(ref="underbaked").hint == "Pálido, mas próprio para consumo"
    hints = dict(ConsumptionRole.objects.filter(ref__in=migration.ROLE_HINTS).values_list("ref", "hint"))
    assert hints == {ref: new for ref, (_old, new) in migration.ROLE_HINTS.items()}
    assert not any("—" in hint for hint in hints.values())
    descriptions = OperationChecklistTemplate.objects.filter(ref__in=migration.CHECKLISTS)
    assert {item.ref: item.description for item in descriptions} == migration.CHECKLISTS
    campaign.refresh_from_db()
    assert (campaign.template.name, campaign.template.body) == migration.TEMPLATE_AFTER
    assert AnnouncementTemplate.objects.count() == 1


def test_cliente_novo_nasce_no_varejo(db):
    _before()
    migration = _migration()
    migration.forwards(apps, None)

    assert list(PriceTier.objects.filter(is_default=True).values_list("ref", flat=True)) == ["varejo"]
    customer = Customer.objects.create(ref="CLI-1631", first_name="Ana")
    assert list(customer.price_tiers.values_list("ref", flat=True)) == ["varejo"]


def test_o_anuncio_de_apresentacao_perde_so_o_horario(db):
    migration = _migration()
    intro = AnnouncementTemplate.objects.create(name="Apresentação", body=migration.INTRO)
    edited = AnnouncementTemplate.objects.create(name="Editado", body=migration.INTRO + "\nVenha!")

    migration.forwards(apps, None)

    intro.refresh_from_db()
    edited.refresh_from_db()
    assert intro.body.split("\n") == [line for line in migration.INTRO.split("\n") if line != "Segunda a sábado, das 9h às 18h."]
    assert edited.body == migration.INTRO + "\nVenha!"


def test_o_que_a_casa_editou_fica(db):
    _before()
    migration = _migration()
    QualityDefect.objects.filter(ref="underbaked").update(hint="Do jeito da casa")
    ConsumptionRole.objects.filter(ref="leva").update(hint="Do jeito da casa")
    OperationChecklistTemplate.objects.filter(ref="nelson-opening").update(description="Do jeito da casa")
    AnnouncementTemplate.objects.update(body="Do jeito da casa")
    PriceTier.objects.filter(ref="staff").update(is_default=True)

    migration.forwards(apps, None)

    assert QualityDefect.objects.get(ref="underbaked").hint == "Do jeito da casa"
    assert ConsumptionRole.objects.get(ref="leva").hint == "Do jeito da casa"
    assert OperationChecklistTemplate.objects.get(ref="nelson-opening").description == "Do jeito da casa"
    assert AnnouncementTemplate.objects.get().name == _migration().TEMPLATE_BEFORE[0]
    assert list(PriceTier.objects.filter(is_default=True).values_list("ref", flat=True)) == ["staff"]


def test_os_textos_novos_sao_os_do_seed():
    migration = _migration()
    seed = (ROOT / "config/management/commands/seed.py").read_text(encoding="utf-8")
    nelson = json.dumps(
        json.loads((ROOT / "config/instances/nelson.json").read_text(encoding="utf-8")), ensure_ascii=False,
    )
    template = [migration.TEMPLATE_AFTER[0], migration.TEMPLATE_AFTER[1].replace("\n", "\\n")]
    for text in (migration.UNDERBAKED[1], *(new for _old, new in migration.ROLE_HINTS.values()), *template):
        assert text in seed or text in nelson, text
    for text in migration.CHECKLISTS.values():
        assert text in nelson, text
