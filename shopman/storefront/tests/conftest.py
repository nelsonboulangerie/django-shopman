import pytest
from django.utils import timezone as _timezone

# O relógio de parede do Django, guardado antes de qualquer teste trocá-lo: é a
# função que os campos ``default=timezone.now`` dos modelos capturaram.
_RELOGIO_DOS_MODELOS = _timezone.now


@pytest.fixture(autouse=True)
def clear_omotenashi_cache():
    from shopman.shop.omotenashi.copy import invalidate_cache

    invalidate_cache()
    yield
    invalidate_cache()


@pytest.fixture(autouse=True)
def pickup_grid_clock(monkeypatch):
    """A grade de HOJE lida às 08:00, quando quem chama não passa o relógio.

    A meia hora de hoje corta pelo agora; sem isto, um teste de checkout que
    escolhe "uma retirada de hoje" passaria de dia e quebraria à noite. Quem
    prova o corte pelo relógio passa o ``now`` explícito e não é tocado.
    """
    from datetime import datetime, time

    from django.utils import timezone

    from shopman.shop.services import business_calendar

    original = business_calendar.delivery_slots_for

    def pinned(day, *, now=None, shop=None):
        if now is None:
            now = timezone.make_aware(datetime.combine(timezone.localdate(), time(8, 0)))
        return original(day, now=now, shop=shop)

    monkeypatch.setattr(business_calendar, "delivery_slots_for", pinned)


@pytest.fixture
def service_hours_clock(monkeypatch):
    """O relógio do atendimento: o dia de hoje, a hora começa às 10:00 e anda.

    O checkout de hoje lê o relógio para saber se a loja já fechou; com o de
    parede, das 23:59 à meia-noite a loja de teste (aberta das 00:00 às 23:59)
    está fechada e recusa o pedido que o teste monta (#4177). Às 10:00 todo
    expediente que estes testes montam está aberto. Quem pede a retirada de hoje
    (``_pickup_today``) usa este relógio.
    """
    from datetime import datetime, time

    from django.utils import timezone

    wall = timezone.now
    started = wall()
    opened = timezone.make_aware(datetime.combine(timezone.localdate(started), time(10, 0)))

    def now():
        return opened + (wall() - started)

    now.service_hours = True
    monkeypatch.setattr("django.utils.timezone.now", now)
    # Quem capturou o relógio (``default=timezone.now``) anda junto: sem isto, a
    # Directive nasce na hora da parede, à frente deste relógio, e o despacho a
    # adia (#4199).
    from django.apps import apps

    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if field.default is _RELOGIO_DOS_MODELOS:
                monkeypatch.setattr(field, "default", now)
                # O Django guarda o callable no cached_property ``_get_default``.
                monkeypatch.setitem(field.__dict__, "_get_default", now)


@pytest.fixture(autouse=True)
def concierge_reading_without_network(request, monkeypatch):
    """A leitura da Concierge nunca abre conexão em teste.

    Sem leitor injetado, ``model_reader.build_client`` criaria o cliente de verdade com a chave de
    teste e chamaria a rede. Aqui ele não existe: a leitura segue pela regra local, como quando a
    loja não tem conexão de IA. Quem mede a leitura injeta o leitor; quem prova o freio troca
    ``ai.anthropic_client``. A conversa (``turn_mind``) também não: quem a prova troca a mesma porta.
    """
    from shopman.shop import ai
    from shopman.storefront.concierge.turn_mind import PURPOSE

    real = ai.anthropic_client

    def without_network(purpose, *args, **kwargs):
        if purpose == PURPOSE:
            raise ai.AINotConfigured("teste sem IA", code="no_connection")
        return real(purpose, *args, **kwargs)

    monkeypatch.setattr(ai, "anthropic_client", without_network)
    if not request.node.module.__name__.rsplit(".", 1)[-1].startswith("test_concierge"):
        return
    from shopman.storefront.concierge import model_reader

    monkeypatch.setattr(model_reader, "build_client", lambda: (None, ""))
