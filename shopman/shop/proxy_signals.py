"""Gravação feita por proxy é anunciada também como gravação do modelo dele.

O Django manda ``pre_save``/``post_save``/``pre_delete``/``post_delete`` com a classe
de quem gravou. As páginas de Loja do Admin gravam a ``Shop`` por proxies
(``ShopOperation``, ``ShopIntegrations`` e irmãos), e o ouvinte ligado em
``sender=Shop`` não recebia essa gravação: o memo do request seguia com a loja de
antes e o histórico (``simple_history``) não ganhava a linha de quem mudou e quando.

A regra é uma só, para todo modelo e todo ouvinte, inclusive o de biblioteca: cada
proxy repassa os quatro sinais com o modelo concreto como ``sender`` e a mesma
instância. Quem quer ouvir a loja liga o ouvinte em ``sender=Shop`` e ouve todo
``save`` e todo ``delete``, por qualquer página. O que o Django não anuncia em modelo
nenhum (``QuerySet.update``, ``bulk_create``, SQL cru) segue sem sinal, igual no
modelo e no proxy.

Por isso ninguém liga ouvinte direto num proxy nem faz laço pelos proxies: ligado
nos dois, o ouvinte rodaria duas vezes. A trava é
``shopman/shop/tests/test_ouvinte_de_modelo_ouve_os_proxies.py``.

``pre_init``/``post_init`` não são repassados: rodam a cada instância lida e ninguém
os ouve por modelo.
"""

from __future__ import annotations

from django.apps import apps
from django.db.models.signals import post_delete, post_save, pre_delete, pre_save

RELAYED = {
    "pre_save": pre_save,
    "post_save": post_save,
    "pre_delete": pre_delete,
    "post_delete": post_delete,
}


def _relay_to(signal, concrete):
    def relay(sender, **kwargs):
        kwargs.pop("signal", None)
        # ADR-025: escrita acoplada: o repasse roda no ponto e na transação do sinal do Django,
        # e a linha do histórico da gravação se desfaz junto com ela.
        signal.send(sender=concrete, **kwargs)

    return relay


def connect() -> None:
    """Liga o repasse em todo proxy carregado. Chamado no ``ready()`` do app."""
    for model in apps.get_models():
        if not model._meta.proxy:
            continue
        concrete = model._meta.concrete_model
        for name, signal in RELAYED.items():
            signal.connect(
                _relay_to(signal, concrete),
                sender=model,
                weak=False,
                dispatch_uid=f"shopman.shop.proxy_signals.{name}.{model._meta.label_lower}",
            )
