"""A versão velha lê a config que a nova gravou, e a gravação segue estrita (#5331).

Caso real (alerta 2984, 10/11): a migração 0114 do #2254 gravou ``confirmation.preorder_timeout_minutes``
no PRE_DEPLOY; a instância velha ainda servia, o ``_section`` estrito levantou ``ValueError`` e a loja
devolveu 500 em ``/api/v1/storefront/public/shell/`` até a versão nova subir. Qualquer escritor faz isso
(migração, Admin da versão nova, descritor no release): a trava mora no leitor.

- Em execução (``ChannelConfig.for_channel``, ``ProductionConfig.load``): a chave que a versão não
  conhece fica de fora, e o log diz qual.
- Na gravação (Admin, ``clean``) e no check de deploy: estrito, como sempre. O erro de digitação que
  entrou por fora do Admin é barrado no release pela versão nova (SHOPMAN_E030, SHOPMAN_E019).
- ``display.pause_audit``, que a pausa em lote do Catálogo grava desde 13/09, é chave declarada: o canal
  do Google Shopping do alpha a tem, e a leitura estrita dele levantava.
"""

from __future__ import annotations

import logging

import pytest
from django.core.exceptions import ValidationError

from shopman.shop.config import ChannelConfig
from shopman.shop.production_config import ProductionConfig

pytestmark = pytest.mark.django_db

#: Nome que só este arquivo usa: o log da chave ignorada sai uma vez por processo.
CHAVE_DA_VERSAO_NOVA = "chave_da_versao_nova"


def _canal(config: dict):
    from shopman.shop.models import Channel

    channel, _ = Channel.objects.update_or_create(ref="web", defaults={"name": "Loja online", "config": config})
    return channel


def _ler(callable_):
    """O que a leitura em execução devolve, ou a recusa dela (o 500 da janela de deploy)."""
    try:
        return callable_()
    except ValueError as exc:
        return exc


def test_canal_com_chave_da_versao_nova_ainda_se_le_em_execucao(caplog):
    _canal({"confirmation": {"timeout_minutes": 7, CHAVE_DA_VERSAO_NOVA: 60}})

    config_logger = logging.getLogger("shopman.shop.config")
    config_logger.addHandler(caplog.handler)  # o logger da casa não propaga até a raiz
    try:
        resolved = _ler(lambda: ChannelConfig.for_channel("web"))
    finally:
        config_logger.removeHandler(caplog.handler)

    assert isinstance(resolved, ChannelConfig), f"a versão velha não leu o canal: {resolved}"
    assert resolved.confirmation.timeout_minutes == 7, "a chave conhecida do mesmo bloco se perdeu"
    assert CHAVE_DA_VERSAO_NOVA in caplog.text, "a chave ignorada não ficou no log"


def test_loja_com_chave_da_versao_nova_ainda_se_le_em_execucao():
    from shopman.shop.models import Shop

    Shop.objects.create(name="Nelson", defaults={"stock": {CHAVE_DA_VERSAO_NOVA: 1}})
    _canal({})

    resolved = _ler(lambda: ChannelConfig.for_channel("web"))

    assert isinstance(resolved, ChannelConfig), f"a versão velha não leu a loja: {resolved}"


def test_producao_com_chave_da_versao_nova_ainda_se_le_em_execucao():
    from shopman.shop.models import Shop

    Shop.objects.create(
        name="Nelson",
        defaults={"production": {CHAVE_DA_VERSAO_NOVA: 1, "alerts": {"low_yield_threshold": "0.70", "nova": 1}}},
    )

    resolved = _ler(ProductionConfig.load)

    assert isinstance(resolved, ProductionConfig), f"a versão velha não leu a produção: {resolved}"
    assert str(resolved.alerts.low_yield_threshold) == "0.70"


def test_a_pausa_em_lote_do_catalogo_grava_chave_que_o_canal_le_estrito():
    channel = _canal({"display": {"paused_skus": ["BOLO"], "pause_audit": {"BOLO": "Pausado por ana em 13/09/2026 10h"}}})

    resolved = _ler(channel.get_config)  # a leitura estrita, a mesma do Admin

    assert isinstance(resolved, ChannelConfig), f"a chave que o Catálogo grava é recusada: {resolved}"
    assert resolved.display.pause_audit == {"BOLO": "Pausado por ana em 13/09/2026 10h"}


def _deploy_errors(error_id: str) -> list:
    from django.core.checks import run_checks

    return [error for error in run_checks(include_deployment_checks=True) if error.id == error_id]


def test_a_gravacao_e_o_check_de_deploy_seguem_estritos():
    from shopman.shop.models import Shop

    # A loja sem canal nenhum também é lida estrita no release.
    shop = Shop.objects.create(name="Nelson", defaults={"stock": {"safty_marjin": 1}})
    errors = _deploy_errors("SHOPMAN_E030")
    assert len(errors) == 1, "o check de deploy não barra a loja com chave errada"
    assert "safty_marjin" in errors[0].msg

    shop.defaults = {"production": {"panel": {"delay_tolerance": 5}}}
    shop.save()
    channel = _canal({"stock": {"safty_margin": 9}})
    with pytest.raises(ValidationError, match="safty_margin"):
        channel.full_clean()
    errors = _deploy_errors("SHOPMAN_E030")
    assert len(errors) == 1, "o check de deploy não barra o canal com chave errada"
    assert "web" in errors[0].msg and "safty_margin" in errors[0].msg

    assert len(_deploy_errors("SHOPMAN_E019")) == 1


def test_pause_audit_que_nao_e_objeto_de_texto_e_recusado():
    with pytest.raises(ValueError, match="display.pause_audit deve ser um objeto"):
        ChannelConfig.from_dict({"display": {"pause_audit": ["BOLO"]}}).validate()
