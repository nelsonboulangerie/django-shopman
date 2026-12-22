"""O aviso dos parâmetros legais precisa chegar ANTES do vencimento (#4491).

Em 08/12/2026 os oito parâmetros passaram juntos e um teste que lia a data de hoje
derrubou a fila por cerca de 2h30: ele era o único alarme. Esse teste saiu da fila
(#5663); o aviso daqui é o alarme, e a ponte de incidentes o leva à Engenharia.

Este aceite mede o aviso ao gestor com 14 dias de antecedência, e a mensagem que
diz qual norma conferir e onde lê-la.
"""

from __future__ import annotations

from datetime import timedelta
from io import StringIO

import pytest
from django.core.management import call_command
from django.utils import timezone

from shopman.shop import legal_parameters as lp
from shopman.shop.legal_parameters import JANELA_DE_REVISAO_DIAS, ParametroLegal

ALERTA = "legal_parameter_stale"


def _quase_vencido(monkeypatch, dias_para_vencer: int) -> ParametroLegal:
    """Um parâmetro que vence exatamente em `dias_para_vencer` dias."""
    p = ParametroLegal(
        chave="teste_a_vencer",
        norma="RDC 999/1999",
        valor="v",
        conferido_em=timezone.localdate() - timedelta(days=JANELA_DE_REVISAO_DIAS - dias_para_vencer),
        conferido_por="ninguém",
        fonte="https://exemplo.gov.br/norma",
    )
    import shopman.backstage.management.commands.conferir_parametros_legais as cmd

    # O comando importa os nomes no topo; os dois lados precisam do patch, como
    # no teste vizinho do parâmetro já vencido.
    monkeypatch.setattr(lp, "PARAMETROS", (p,))
    monkeypatch.setattr(cmd, "PARAMETROS", (p,))
    return p


def _conferido_hoje(monkeypatch) -> ParametroLegal:
    """O mesmo parâmetro, agora conferido: a causa do aviso deixou de existir."""
    p = ParametroLegal(
        chave="teste_a_vencer",
        norma="RDC 999/1999",
        valor="v",
        conferido_em=timezone.localdate(),
        conferido_por="alguém",
        fonte="https://exemplo.gov.br/norma",
    )
    import shopman.backstage.management.commands.conferir_parametros_legais as cmd

    monkeypatch.setattr(lp, "PARAMETROS", (p,))
    monkeypatch.setattr(cmd, "PARAMETROS", (p,))
    return p


def _rodar(*args):
    out = StringIO()
    call_command("conferir_parametros_legais", *args, stdout=out, stderr=out)
    return out.getvalue()


@pytest.mark.django_db
def test_o_aviso_chega_14_dias_antes_do_vencimento(monkeypatch):
    from shopman.backstage.models import OperatorAlert

    _quase_vencido(monkeypatch, 14)
    _rodar("--vencidos", "--alertar")

    alerta = OperatorAlert.objects.filter(type=ALERTA).first()
    assert alerta is not None, (
        "a 14 dias do vencimento ninguém foi avisado; o vermelho da fila vira o alarme"
    )
    assert "teste_a_vencer" in alerta.message
    assert "RDC 999/1999" in alerta.message, "o aviso não diz qual norma conferir"
    assert "docs/reference/normas/" in alerta.message, "o aviso não diz onde ler"
    assert alerta.severity == "critical", "só crítico sai no e-mail do canal, além do sino"


@pytest.mark.django_db
def test_o_aviso_aparece_no_sino_do_gerente(monkeypatch):
    from django.contrib.auth.models import Permission, User

    from shopman.backstage.services import alerts

    _quase_vencido(monkeypatch, 7)
    _rodar("--vencidos", "--alertar")

    gerente = User.objects.create_user("gerente-aviso-legal", is_staff=True)
    gerente.user_permissions.add(
        Permission.objects.get(content_type__app_label="shop", codename="manage_orders")
    )
    no_sino = alerts.list_active_alerts(user=gerente, scope="orders")
    assert [a for a in no_sino if a.type == ALERTA], "o gerente não vê o aviso antes do vencimento"


@pytest.mark.django_db
def test_15_dias_antes_ainda_nao_avisa(monkeypatch):
    from shopman.backstage.models import OperatorAlert

    _quase_vencido(monkeypatch, 15)
    _rodar("--vencidos", "--alertar")

    assert not OperatorAlert.objects.filter(type=ALERTA).exists(), (
        "o aviso de 14 dias não pode virar ruído mais cedo"
    )


@pytest.mark.django_db
def test_conferido_o_aviso_fecha(monkeypatch):
    from shopman.backstage.models import OperatorAlert

    _quase_vencido(monkeypatch, 14)
    _rodar("--vencidos", "--alertar")
    assert OperatorAlert.objects.filter(type=ALERTA, resolved_at__isnull=True).exists()

    _conferido_hoje(monkeypatch)
    _rodar("--vencidos", "--alertar")

    assert not OperatorAlert.objects.filter(type=ALERTA, resolved_at__isnull=True).exists(), (
        "a causa acabou na conferência; o aviso aberto não pode silenciar o trimestre seguinte"
    )


@pytest.mark.django_db
def test_o_aviso_critico_sai_no_email_do_canal(monkeypatch, settings):
    from shopman.orderman.models import Directive

    from shopman.shop.directives import NOTIFICATION_SEND

    settings.SHOPMAN_ALERT_EMAIL = "dono@example.com"
    _quase_vencido(monkeypatch, 14)
    _rodar("--vencidos", "--alertar")

    assert Directive.objects.filter(
        topic=NOTIFICATION_SEND, payload__event="operator_critical"
    ).exists(), "o aviso crítico não virou Directive de e-mail"


@pytest.mark.django_db
def test_o_mesmo_alerta_e_atualizado_quando_vence(monkeypatch):
    from shopman.backstage.models import OperatorAlert

    _quase_vencido(monkeypatch, 14)
    _rodar("--vencidos", "--alertar")
    alerta = OperatorAlert.objects.filter(type=ALERTA).first()
    assert alerta is not None
    pk = alerta.pk

    _quase_vencido(monkeypatch, -1)
    _rodar("--vencidos", "--alertar")

    assert OperatorAlert.objects.filter(type=ALERTA).count() == 1, (
        "o vencimento não pode multiplicar o aviso já aberto"
    )
    alerta.refresh_from_db()
    assert alerta.pk == pk
    assert "passaram da conferência" in alerta.message
