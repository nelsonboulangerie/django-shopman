"""Trocar de Concierge: encerra a conversa e começa outra com o mesmo contato, já marcada.

As duas nunca dividem marcas, sacola nem histórico: quem volta atrás não encontra nada que a outra tenha regravado. O pedido
feito é da conta e continua à vista. A fala que ainda não teve resposta vai junto, e é respondida do outro lado.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from shopman.shop.models import Conversation, ConversationBinding
from shopman.storefront.concierge import service
from shopman.storefront.conversation import minds, shell


class CannotSwitch(Exception):
    """Por que a conversa ficou como estava, na frase que o Admin mostra."""


@transaction.atomic
def start_over(conversation: Conversation, *, kernel: bool) -> Conversation:
    was = Conversation.objects.select_for_update().get(pk=conversation.pk)
    old = was.transport_bindings.select_for_update().filter(status=ConversationBinding.Status.ACTIVE).first()
    if was.state != Conversation.State.ACTIVE:
        raise CannotSwitch("a conversa está com a equipe ou já foi encerrada")
    if old is None or not service.is_allowed(old):
        raise CannotSwitch("o contato não está na lista de quem a Concierge atende")
    if service.is_kernel(was) == kernel:
        raise CannotSwitch("a conversa já é atendida por essa Concierge")
    if kernel:
        try:
            shell._minds(old, None)
        except minds.NotReady as error:
            raise CannotSwitch(str(error)) from error
    waiting = [message.pk for message in service.unanswered_inbound(was, old)]
    address = {name: getattr(old, name) for name in ("connection_key", "provider", "account", "transport_channel", "subject")}
    service._let_go(old)
    Conversation.objects.filter(pk=was.pk).update(state=Conversation.State.CLOSED, turn_fence=was.turn_fence + 1, claim_until=None)
    # Quem é a pessoa se descobre de novo, como em toda conversa que começa (``service.identify``).
    now = Conversation.objects.create(channel_ref=was.channel_ref, last_inbound_at=was.last_inbound_at,
                                      flags={service.ENGINE_FLAG: service.KERNEL} if kernel else {})
    binding = ConversationBinding.objects.create(
        conversation=now, status=ConversationBinding.Status.ACTIVE, activated_at=timezone.now(),
        identity_assurance=ConversationBinding.IdentityAssurance.TRANSPORT_SUBJECT, **address)
    if was.messages.filter(pk__in=waiting).update(conversation=now, binding=binding):
        service._enqueue_turn(now, binding)
    return now
