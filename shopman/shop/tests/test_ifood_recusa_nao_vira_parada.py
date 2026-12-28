"""Três recusas seguidas da borda do iFood não viram "pedidos pararam de entrar" (#6121, DEV-2026-1833).

Medido no alpha em 28/12/2026, 4 h 45 de log do ``ifood-poll-worker``: 565 voltas, 32 recusadas pela borda (Akamai) nas
três tentativas. Cada recusa esperava os 30 s da cadência inteira: três seguidas deixavam a quarta consulta depois dos
2 min, e o aviso crítico abria e fechava em até 1 min (23, 27 e 28/12). Aqui o worker de verdade roda num relógio
simulado, e o estado que o aviso lê é conferido a cada segundo.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from django.core.cache import cache
from django.utils import timezone

from shopman.shop.management.commands import ifood_poll
from shopman.shop.services import ifood_auth, ifood_poll_health

pytestmark = pytest.mark.django_db
INICIO = datetime(2026, 12, 28, 3, 21, 10, tzinfo=timezone.get_fixed_timezone(0))


class _Resposta:
    def __init__(self, status: int):
        self.status_code, self.headers = status, {"Content-Type": "text/html"}
        self.text = "<HTML>Access Denied Reference #18.x</HTML>" if status == 403 else ""


@pytest.fixture
def worker(monkeypatch, settings):
    import signal
    import time

    import requests

    settings.SHOPMAN_IFOOD = {"client_id": "c", "client_secret": "s", "merchant_id": "m"}
    relogio = {"agora": INICIO}
    comando = ifood_poll.Command()

    def rodar(*, recusa_de: int, recusa_ate: int, por: int):
        """Roda ``por`` segundos; a borda recusa entre os dois instantes. Devolve (consultas, estados)."""
        consultas, estados = [], []
        passou = lambda: (relogio["agora"] - INICIO).total_seconds()  # noqa: E731

        def dormir(segundos):
            relogio["agora"] += timedelta(seconds=segundos)
            estados.append(ifood_poll_health.current().state)
            if passou() >= por:
                comando._stop = True

        def consultar(url, **kwargs):
            if not consultas or passou() - consultas[-1] > 5:  # as tentativas de uma mesma volta contam uma vez
                consultas.append(passou())
            return _Resposta(403 if recusa_de <= passou() < recusa_ate else 204)

        monkeypatch.setattr(time, "sleep", dormir)
        monkeypatch.setattr(requests, "get", consultar)
        comando.handle(watch=True, interval=30)
        return consultas, estados

    monkeypatch.setattr(timezone, "now", lambda: relogio["agora"])
    monkeypatch.setattr(signal, "signal", lambda *a: None)
    monkeypatch.setattr(ifood_poll, "close_old_connections", lambda: None)
    monkeypatch.setattr(ifood_auth, "headers_with_reason", lambda extra=None: ({"Authorization": "x"}, ""))
    cache.clear()
    yield rodar
    cache.clear()


def test_tres_recusas_seguidas_nao_deixam_o_polling_velho(worker):
    _, estados = worker(recusa_de=20, recusa_ate=100, por=240)
    assert ifood_poll_health.STALE not in estados, "a borda voltou a responder em 80 s e o aviso crítico abriria"


def test_parada_de_verdade_continua_velha_depois_de_dois_minutos(worker):
    _, estados = worker(recusa_de=20, recusa_ate=10_000, por=240)
    assert estados[-1] == ifood_poll_health.STALE


def test_com_resposta_a_cadencia_do_ifood_nao_muda(worker):
    consultas, _ = worker(recusa_de=10_000, recusa_ate=10_000, por=300)
    assert [b - a for a, b in zip(consultas, consultas[1:], strict=False)] == [30] * (len(consultas) - 1)


def test_ifood_fora_do_ar_volta_a_cadencia_e_nao_e_martelado(worker):
    consultas, _ = worker(recusa_de=0, recusa_ate=10_000, por=1200)
    tarde = [t for t in consultas if t >= 600]
    assert min(b - a for a, b in zip(tarde, tarde[1:], strict=False)) >= 30
