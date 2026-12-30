"""O campo: o que a arena pede a uma loja para jogar nela. Serve à loja falsa e à de verdade.

O núcleo fala com a loja só pelo contrato dele (`look`, `act`). A arena precisa de mais um pouco: pôr a loja no
ponto de partida do roteiro e ler o desfecho sem conhecer a loja por dentro. É isto, e mais nada:

    fábrica(world, **setup) -> loja      `setup` é o que o roteiro traz em "setup", menos o que vai a `prepare`
    loja.look / loja.act                 o contrato do núcleo (`kernel/contracts.py`)
    loja.peek() -> View                  a raiz, sem contar como consulta
    loja.prepare(**ponto de partida)     pedido anterior, item em falta: as chaves de `PREPARE` do roteiro
    loja.outcome() -> dict               o estado que interessa ao desfecho, sem dado guardado
    loja.wanted(expect) -> dict          o que o roteiro espera, nas mesmas chaves de `outcome`
    loja.holds(wanted) -> bool           o rascunho de agora está como o cliente quer?
    loja.faults(journey) -> list[str]    faltas que só esta loja sabe medir (endereço, alergia)
    loja.names() -> {item: nomes}        como a loja chama cada item, para medir repetição

A loja de verdade entra por um adaptador com estes métodos, e os mesmos roteiros rodam nela:

    python -m shopman.shop.tests.conversational_arena.p3 --store padaria=pacote.modulo:fabrica ...

O juiz (`world.Watched`) envolve qualquer loja: conta as chamadas, guarda o que fez efeito e marca as faltas. A
vaga, o `rev` e o tudo ou nada são da loja; a loja falsa confere o `rev` pela casca falsa (`world.shell.rev`).
"""
from __future__ import annotations

from importlib import import_module

from shopman.shop.tests.conversational_kernel.bakery import Bakery
from shopman.shop.tests.conversational_kernel.hardware import Hardware

STORES = {"padaria": Bakery, "ferragens": Hardware}
PREPARE = ("seed_order", "sell_out")


def stores(swaps: list[str] | None = None) -> dict:
    """As lojas do campo, com as trocas pedidas: `nome=pacote.modulo:fabrica` põe outra loja no lugar da falsa."""
    field = dict(STORES)
    for swap in swaps or ():
        name, _, path = swap.partition("=")
        module, _, attr = path.partition(":")
        field[name] = getattr(import_module(module), attr)
    return field


def enter(side, factory, journey: dict, **world_args):
    """Um mundo com a loja no ponto de partida do roteiro."""
    setup = dict(journey.get("setup", {}))
    start = {key: setup.pop(key) for key in PREPARE if key in setup}
    w = side(factory, **world_args, **setup)
    w.store.prepare(**start)
    return w


def outcome_faults(store, expect: dict) -> list[str]:
    """O desfecho contra o roteiro: o que ficou diferente, e o que ficou a mais."""
    got, faults = store.outcome(), []
    for key, value in store.wanted(expect).items():
        if got[key] != value:
            more = isinstance(value, (list, dict)) and len(got[key]) > len(value)
            faults.append(f"{'efeito a mais' if more else 'estado'}: {key} ficou {got[key]!r}; o roteiro pede {value!r}")
    return faults
