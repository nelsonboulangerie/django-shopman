"""Quem, de onde e por causa de quê: o carimbo que todo fato ganha ao nascer (D-038).

Pedido, estoque, produção e fila já guardam um JSON por fato. Pôr o carimbo nele pelos
chamadores dependeria de cada um lembrar. Aqui quem conhece a requisição declara o contexto
(:class:`FactContextMiddleware`) e um ``pre_save`` o grava na criação, para todo escritor,
inclusive os do Core, que não sabem disto. O pagamento não tem JSON: o carimbo dele mora
numa linha ao lado (``PaymentTransactionContext``), na mesma transação do dinheiro.

O efeito que sai pela fila não tem pessoa nem dispositivo: tem causa. A ``Directive`` nasce
com o carimbo do gesto, e o que o handler gravar aponta para ela e herda a correlação.

Comando, seed e rotina não declaram contexto, e o fato sai sem carimbo. Os nomes dos campos
são os do envelope da ADR-045.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4

from django.db.models.signals import post_save, pre_save
from shopman.utils.acting_device import current_device_id

#: A chave do carimbo no JSON do fato. ``context`` já é de outros donos.
KEY = "fact_context"

_resolver: ContextVar[Callable[[], dict] | None] = ContextVar("shopman_fact_context", default=None)


@contextmanager
def fact_context(resolver: Callable[[], dict]) -> Iterator[None]:
    """Declara, para o bloco, como descobrir o contexto. Só roda se algum fato for gravado."""
    token = _resolver.set(resolver)
    try:
        yield
    finally:
        _resolver.reset(token)


def current() -> dict[str, str]:
    """O carimbo de agora, só com o que se sabe; vazio quando ninguém declarou contexto."""
    resolver = _resolver.get()
    return {key: value for key, value in resolver().items() if value} if resolver else {}


class FactContextMiddleware:
    """Declara o contexto do pedido HTTP: a pessoa da equipe, o dispositivo e a correlação.

    Do cliente fica só que foi um cliente: o carimbo sobrevive à exclusão da conta, e o
    pedido já diz de quem é.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        correlation_id = uuid4().hex

        def resolve() -> dict:
            user = getattr(request, "user", None)
            if getattr(request, "customer", None):
                actor = "customer"
            else:
                actor = f"user:{user.pk}" if user is not None and user.is_authenticated else ""
            return {"actor_ref": actor, "device_ref": current_device_id(), "correlation_id": correlation_id}

        with fact_context(resolve):
            return self.get_response(request)


def follow_directives() -> None:
    """Faz todo handler registrado rodar com a ``Directive`` como causa. Chamar de novo não dobra."""
    from shopman.orderman import registry

    for handler in registry.get_directive_handlers().values():
        if "handle" not in vars(handler):
            handler.handle = _caused_by_directive(handler)


def _caused_by_directive(handler):
    def handle(*, message, ctx):
        born = (getattr(message, "payload", None) or {}).get(KEY) or {}
        caused = {
            "correlation_id": born.get("correlation_id") or uuid4().hex,
            "causation_ref": f"directive:{getattr(message, 'pk', None) or ''}",
        }
        with fact_context(lambda: caused):
            return type(handler).handle(handler, message=message, ctx=ctx)

    return handle


def connect() -> None:
    """Liga o carimbo aos cinco fatos. Vale para todo escritor que cria a linha com ``save``."""
    from shopman.craftsman.models import WorkOrderEvent
    from shopman.orderman.models import Directive, OrderEvent
    from shopman.payman.models import PaymentTransaction
    from shopman.stockman.models import Move

    for model, field in ((OrderEvent, "payload"), (Directive, "payload"), (WorkOrderEvent, "payload"), (Move, "metadata")):
        pre_save.connect(_stamper(field), sender=model, weak=False, dispatch_uid=f"shop.fact_context.{model.__name__}")
    post_save.connect(_stamp_payment, sender=PaymentTransaction, weak=False, dispatch_uid="shop.fact_context.payment")


def _stamper(field: str):
    def stamp(sender, instance, raw=False, **kwargs) -> None:
        value = getattr(instance, field)
        if raw or not instance._state.adding or not (value is None or isinstance(value, dict)):
            return
        # O que o chamador tenha posto na chave é descartado: quem diz é o contexto.
        clean = {key: item for key, item in (value or {}).items() if key != KEY}
        if stamped := current():
            clean[KEY] = stamped
        if clean != (value or {}):
            setattr(instance, field, clean)

    return stamp


def _stamp_payment(sender, instance, created, raw=False, **kwargs) -> None:
    if created and not raw and (stamped := current()):
        from shopman.shop.models import PaymentTransactionContext

        PaymentTransactionContext.objects.create(transaction=instance, **stamped)
