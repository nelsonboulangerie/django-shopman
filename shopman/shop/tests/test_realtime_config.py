"""Cadência das telas do cliente: config, não número mágico.

Antes: uma constante lida no import (exigia restart), um `8000` cravado no Vue e
um piso de 15s no front. O gestor não alcançava nenhum dos três.
"""
from __future__ import annotations

import inspect
import re
from dataclasses import fields

import pytest
from django.test import override_settings

from shopman.shop.realtime import ABSOLUTE_FLOOR_SECONDS, RealtimeConfig

pytestmark = pytest.mark.django_db


@pytest.fixture
def shop():
    """Shop singleton — `Shop.load()` devolve None sem ele, e a config cai no default."""
    from shopman.shop.models import Shop

    return Shop.objects.create(name="Nelson")


class TestCascata:
    def test_default_quando_nada_configurado(self):
        cfg = RealtimeConfig.load()

        assert cfg.tracking_poll_seconds == 30

    @override_settings(STOREFRONT_TRACKING_POLL_SECONDS=12)
    def test_settings_sobrescreve_o_default(self):
        assert RealtimeConfig.load().tracking_poll_seconds == 12

    @override_settings(STOREFRONT_TRACKING_POLL_SECONDS=12)
    def test_shop_sobrescreve_settings(self, shop):
        """O gestor manda mais que o deploy — é ele que sente a tela."""
        shop = shop
        shop.realtime = {"tracking_poll_seconds": 7}
        shop.save(update_fields=["realtime"])

        assert RealtimeConfig.load().tracking_poll_seconds == 7


class TestGuardaDeServidor:
    def test_piso_absoluto_vence_config_afobada(self, shop):
        shop = shop
        shop.realtime = {"tracking_poll_seconds": 0, "min_poll_seconds": 0}
        shop.save(update_fields=["realtime"])

        cfg = RealtimeConfig.load()

        assert cfg.tracking_seconds() >= ABSOLUTE_FLOOR_SECONDS

    def test_min_poll_seconds_eleva_o_acompanhamento(self, shop):
        shop = shop
        shop.realtime = {"tracking_poll_seconds": 5, "min_poll_seconds": 20}
        shop.save(update_fields=["realtime"])

        assert RealtimeConfig.load().tracking_seconds() == 20

    def test_lixo_no_json_cai_no_default_em_vez_de_explodir(self, shop):
        shop = shop
        shop.realtime = {"tracking_poll_seconds": "meia dúzia"}
        shop.save(update_fields=["realtime"])

        assert RealtimeConfig.load().tracking_poll_seconds == 30


class TestAjudaDoCampo:
    """O help do `Shop.realtime` só promete chave que alguém lê (#4390)."""

    def test_a_ajuda_so_promete_chave_que_alguem_le(self):
        from shopman.shop.models import Shop

        ajuda = Shop._meta.get_field("realtime").help_text
        prometidas = set(re.findall(r'"(\w+)"', ajuda))

        assert prometidas == {f.name for f in fields(RealtimeConfig)}
        assert "—" not in ajuda

    def test_chave_da_tela_de_pagamento_gravada_nao_quebra(self, shop):
        """Loja que ainda tem a chave antiga no JSON segue nos padrões."""
        shop = shop
        shop.realtime = {"payment_poll_seconds": 5}
        shop.save(update_fields=["realtime"])

        cfg = RealtimeConfig.load()

        assert cfg.tracking_seconds() == 30
        assert not hasattr(cfg, "payment_poll_seconds")

    def test_a_cascata_nao_le_mais_a_chave_da_tela_de_pagamento(self):
        import shopman.shop.realtime as realtime

        fonte = inspect.getsource(realtime)

        assert not hasattr(RealtimeConfig, "payment_seconds")
        for resto in ("STOREFRONT_PAYMENT_POLL_SECONDS", "payment_poll_seconds", "tela de pagamento", "duas telas"):
            assert resto not in fonte


class TestChegaNasProjecoes:
    def test_acompanhamento_carrega_a_cadencia_viva(self, shop):
        """Mudar no Admin vale na próxima carga, sem reiniciar o processo."""
        from shopman.shop.projections.order_tracking import _stale_after_seconds

        shop = shop
        shop.realtime = {"tracking_poll_seconds": 17}
        shop.save(update_fields=["realtime"])

        assert _stale_after_seconds() == 17
