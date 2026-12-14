"""Ouvinte de sinal ligado a um modelo ouve também a gravação feita por proxy dele.

O Django manda ``post_save``/``post_delete`` com a classe de quem gravou. As páginas
de Loja do Admin gravam por proxies (``ShopOperation``, ``ShopIntegrations`` e irmãos),
e o ouvinte ligado só em ``sender=Shop`` não recebe essa gravação.
"""

from __future__ import annotations

import weakref

import pytest
from django.apps import apps
from django.db.models import signals

from shopman.shop.models import Shop
from shopman.shop.models.settings_proxies import ShopIntegrations, ShopOperation
from shopman.shop.request_memo import request_memo_scope

pytestmark = pytest.mark.django_db

WRITE_SIGNALS = {
    "pre_save": signals.pre_save,
    "post_save": signals.post_save,
    "pre_delete": signals.pre_delete,
    "post_delete": signals.post_delete,
}
RELAY = "shopman.shop.proxy_signals._relay_to.<locals>.relay"


def _proxies() -> list[type]:
    return [model for model in apps.get_models() if model._meta.proxy]


def _name(receiver) -> str:
    return f"{getattr(receiver, '__module__', '?')}.{getattr(receiver, '__qualname__', repr(receiver))}"


def _connected_to(signal, sender) -> set[str]:
    """Os ouvintes ligados com este ``sender`` exato (não conta os sem ``sender``)."""
    found = set()
    for (_uid, sender_id), receiver, *_rest in signal.receivers:
        if sender_id != id(sender):
            continue
        live = receiver() if isinstance(receiver, weakref.ReferenceType) else receiver
        if live is not None:
            found.add(_name(live))
    return found


def test_o_projeto_tem_proxy_para_a_trava_olhar():
    assert ShopIntegrations in _proxies()


def test_todo_proxy_repassa_a_gravacao_ao_modelo_dele():
    """A regra vale para todo proxy do projeto, sem lista: proxy novo já nasce repassando."""
    silent = [
        f"{name} de {proxy.__name__}"
        for proxy in _proxies()
        for name, signal in WRITE_SIGNALS.items()
        if RELAY not in _connected_to(signal, proxy)
    ]

    assert silent == []


def test_nenhum_ouvinte_fica_ligado_direto_num_proxy():
    """A trava: ouvinte se liga no modelo, nunca no proxy nem num laço pelos proxies.

    Ligado nos dois, ele rodaria duas vezes por gravação (a do proxy e a repassada).
    Reprovou? Ligue em ``sender=<modelo>``: ``shopman/shop/proxy_signals.py`` repassa.
    """
    direct = []
    for proxy in _proxies():
        for name, signal in WRITE_SIGNALS.items():
            for receiver in sorted(_connected_to(signal, proxy) - {RELAY}):
                direct.append(f"{name}: {receiver} ligado direto em {proxy.__name__}")

    assert direct == []


def test_a_trava_enxerga_o_ouvinte_ligado_direto_no_proxy():
    def on_proxy(**_kwargs):
        pass

    signals.post_save.connect(on_proxy, sender=ShopOperation, dispatch_uid="teste.direto_no_proxy")
    try:
        found = _connected_to(signals.post_save, ShopOperation)
    finally:
        signals.post_save.disconnect(sender=ShopOperation, dispatch_uid="teste.direto_no_proxy")

    assert any(name.endswith("on_proxy") for name in found)


@pytest.mark.parametrize("name", ["pre_save", "post_save"])
def test_quem_ouve_a_loja_ouve_uma_vez_cada_gravacao_do_proxy(name):
    Shop.objects.create(name="Nelson")
    signal = WRITE_SIGNALS[name]
    calls = []

    def listener(sender, instance, **_kwargs):
        calls.append((sender, type(instance)))

    signal.connect(listener, sender=Shop, dispatch_uid="teste.uma_vez")
    try:
        ShopOperation.objects.get().save()
        Shop.objects.get().save()
    finally:
        signal.disconnect(sender=Shop, dispatch_uid="teste.uma_vez")

    assert calls == [(Shop, ShopOperation), (Shop, Shop)]


@pytest.mark.parametrize("name", ["pre_delete", "post_delete"])
def test_quem_ouve_a_loja_ouve_o_apagar_pelo_proxy(name):
    Shop.objects.create(name="Nelson")
    signal = WRITE_SIGNALS[name]
    calls = []

    def listener(sender, instance, **_kwargs):
        calls.append((sender, type(instance)))

    signal.connect(listener, sender=Shop, dispatch_uid="teste.apagar")
    try:
        ShopOperation.objects.get().delete()
    finally:
        signal.disconnect(sender=Shop, dispatch_uid="teste.apagar")

    assert calls == [(Shop, ShopOperation)]


@pytest.mark.parametrize("proxy", [ShopIntegrations, ShopOperation])
def test_gravar_a_loja_pelo_proxy_esvazia_o_memo_do_request(proxy):
    Shop.objects.create(name="Nelson")

    with request_memo_scope():
        assert Shop.load().name == "Nelson"
        page = proxy.objects.get()
        page.name = "Nelson Boulangerie"
        page.save()

        assert Shop.load().name == "Nelson Boulangerie"


def test_gravar_a_loja_pela_propria_loja_segue_esvaziando_o_memo():
    shop = Shop.objects.create(name="Nelson")

    with request_memo_scope():
        assert Shop.load().name == "Nelson"
        shop.name = "Nelson Boulangerie"
        shop.save()

        assert Shop.load().name == "Nelson Boulangerie"


@pytest.mark.parametrize("proxy", [ShopIntegrations, ShopOperation])
def test_gravar_a_loja_pelo_proxy_fica_no_historico(proxy):
    shop = Shop.objects.create(name="Nelson")
    before = shop.history.count()

    page = proxy.objects.get()
    page.name = "Nelson Boulangerie"
    page.save()

    assert shop.history.count() == before + 1
    assert shop.history.first().name == "Nelson Boulangerie"


def test_apagar_a_loja_pelo_proxy_fica_no_historico():
    shop = Shop.objects.create(name="Nelson")
    history = type(shop.history.first())

    ShopOperation.objects.get().delete()

    assert list(history.objects.filter(id=shop.pk).values_list("history_type", flat=True)) == ["-", "+"]


def test_o_historico_da_gravacao_pelo_proxy_diz_quem_e_quando(django_user_model, rf):
    """Quem: o operador do request, pela mesma via do Admin (``HistoryRequestMiddleware``)."""
    from simple_history.models import HistoricalRecords

    operator = django_user_model.objects.create_user("gerente", is_staff=True)
    shop = Shop.objects.create(name="Nelson")
    request = rf.post("/admin/shop/shopoperation/")
    request.user = operator

    HistoricalRecords.context.request = request
    try:
        page = ShopOperation.objects.get()
        page.name = "Nelson Boulangerie"
        page.save()
    finally:
        del HistoricalRecords.context.request

    row = shop.history.first()
    assert (row.history_type, row.history_user, row.name) == ("~", operator, "Nelson Boulangerie")
    assert row.history_date is not None


def test_update_em_lote_nao_anuncia_nem_pelo_modelo_nem_pelo_proxy():
    """O limite da regra: o repasse cobre o que o Django anuncia (``save`` e ``delete``).

    ``QuerySet.update`` não manda sinal em modelo nenhum; pelo proxy fica igual ao modelo.
    """
    Shop.objects.create(name="Nelson")
    calls = []

    def listener(sender, **_kwargs):
        calls.append(sender)

    signals.post_save.connect(listener, sender=Shop, dispatch_uid="teste.update")
    try:
        Shop.objects.update(name="Pelo modelo")
        ShopOperation.objects.update(name="Pelo proxy")
    finally:
        signals.post_save.disconnect(sender=Shop, dispatch_uid="teste.update")

    assert calls == []
