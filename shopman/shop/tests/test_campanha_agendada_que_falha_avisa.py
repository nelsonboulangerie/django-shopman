"""A campanha agendada que não cria o anúncio avisa uma vez, com o motivo, e o aviso fecha pela causa (#5901).

Medido no alpha em 24/12/2026: 24 tentativas seguidas da "Relâmpago de fim de tarde", oferta vencida desde 01/10, e
nenhum aviso. Aqui a ocasião passa pela fila de verdade (``process_directives``), que é onde a falha morria calada.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from django.core.management import call_command
from django.utils import timezone
from shopman.orderman.models import Directive

from shopman.backstage.models import OperatorAlert
from shopman.shop.directives import CAMPAIGN_OCCUR
from shopman.shop.models import Announcement, AnnouncementTemplate, Campaign, Trigger

pytestmark = pytest.mark.django_db

TIPO = "marketing_campaign_not_firing"


@pytest.fixture
def campanha():
    modelo = AnnouncementTemplate.objects.create(name="Relâmpago", body="Promoção agora!")
    return Campaign.objects.create(
        name="Relâmpago de fim de tarde", trigger=Trigger.SCHEDULE, template=modelo, platforms=["whatsapp"],
        schedule={"type": "recurring", "windows": [["17:30", "18:30"]], "weekdays": [4, 5]},
        promotion_ref="oferta-vencida",
    )


def _ocasiao(campanha, *, ha_dias: int) -> Directive:
    """Uma ocasião na última tentativa, rodada pela fila como em produção."""
    at = timezone.localtime().replace(hour=17, minute=30, second=0, microsecond=0) - timedelta(days=ha_dias)
    directive = Directive.objects.create(
        topic=CAMPAIGN_OCCUR, attempts=4, available_at=timezone.now() - timedelta(minutes=1),
        payload={"campaign_id": campanha.pk, "occurrence_key": f"campaign:{campanha.pk}:{ha_dias}", "at": at.isoformat()},
    )
    call_command("process_directives", topics=[CAMPAIGN_OCCUR])
    directive.refresh_from_db()
    return directive


def _abertos():
    return list(OperatorAlert.objects.filter(type=TIPO, resolved_at__isnull=True))


def test_a_primeira_falha_avisa_uma_vez_com_motivo_e_gesto(campanha):
    falhou = _ocasiao(campanha, ha_dias=8)
    assert falhou.status == "failed", falhou.last_error
    abertos = _abertos()
    assert len(abertos) == 1, "a campanha não criou o anúncio e ninguém foi avisado"
    texto = abertos[0].message
    assert "Relâmpago de fim de tarde" in texto and "17h30" in texto
    assert "A oferta não está vigente no canal da loja." in texto
    assert "O que fazer:" in texto and "desligar" in texto

    _ocasiao(campanha, ha_dias=1)  # a semana seguinte, pelo mesmo motivo
    assert [a.pk for a in _abertos()] == [abertos[0].pk]


def test_o_motivo_novo_troca_o_texto_do_mesmo_aviso(campanha, monkeypatch):
    from shopman.shop.services import campaign

    _ocasiao(campanha, ha_dias=8)
    [aviso] = _abertos() or [None]
    assert aviso is not None, "sem aviso na primeira falha"

    def _quebra(*args, **kwargs):
        raise RuntimeError("relation shop_x does not exist")

    monkeypatch.setattr(campaign, "create_for_occurrence", _quebra)
    _ocasiao(campanha, ha_dias=1)
    [mesmo] = _abertos()
    assert mesmo.pk == aviso.pk and "erro interno" in mesmo.message
    assert "relation" not in mesmo.message and "relation" in mesmo.technical_detail


def test_so_a_causa_resolvida_fecha_o_aviso(campanha):
    _ocasiao(campanha, ha_dias=8)
    call_command("arm_scheduled_campaigns")
    assert len(_abertos()) == 1, "a campanha segue falhando: o aviso tem de estar aberto depois da ronda"

    Campaign.objects.filter(pk=campanha.pk).update(promotion_ref="")  # a oferta foi trocada, e ela volta a criar
    call_command("arm_scheduled_campaigns")
    assert len(_abertos()) == 1, "trocar a oferta ainda não é anúncio criado"
    assert _ocasiao(campanha, ha_dias=0).status == "done"
    assert Announcement.objects.filter(rule=campanha).count() == 1
    call_command("arm_scheduled_campaigns")
    assert _abertos() == []


@pytest.mark.parametrize("gesto", ["desligar", "apagar", "deixar de agendar"])
def test_a_campanha_que_nao_vai_mais_falhar_fecha_o_aviso(campanha, gesto):
    _ocasiao(campanha, ha_dias=8)
    assert len(_abertos()) == 1, "sem aviso na primeira falha"
    linha = Campaign.objects.filter(pk=campanha.pk)
    if gesto == "desligar":
        linha.update(is_active=False)
    elif gesto == "apagar":
        linha.delete()
    else:
        linha.update(trigger=Trigger.PRODUCTION_FINISHED)
    call_command("arm_scheduled_campaigns")
    assert _abertos() == []
    assert OperatorAlert.objects.get(type=TIPO).resolved_by.startswith("sistema: a campanha")
