"""O turno cujo processo caiu no meio roda de novo sem refazer o efeito, sem calar e sem chamar a equipe à toa.

Quem sabe até onde ele foi são os livros, não a memória do processo: a entrada é gravada antes da leitura; o comando,
antes do efeito; o recibo, na transação do efeito; a resposta, antes do envio; e o aceite do envio, ao voltar do
provedor. Os turnos de uma conversa andam um por vez, então o que foi gravado depois da mensagem é do turno dela.

| Caiu | O que os livros dizem | O que acontece |
|---|---|---|
| antes do efeito | nenhum comando com sucesso | a mensagem se lê de novo, e o turno anda inteiro |
| no "sim", antes do efeito | o comando do registro sem recibo | os termos voltam, com a pergunta: o "sim" já se gastou |
| depois do efeito, antes da fala | recibo, e nenhuma resposta aceita | a situação da sacola ou do pedido, sem mexer nela |
| com o envio em curso | envio sem retorno do provedor | fala de novo: ouvir duas vezes é melhor que nenhuma |
| no meio de uma fala em partes | resposta aceita, e falta a parte do Pix | a situação do pedido, que traz o Pix |
| depois da fala | resposta aceita | fecha calado |
| com a equipe prometida ou decidida | a decisão de passar a conversa | a equipe vem, e o aviso sai se não tinha saído |
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from conversational_commerce.contracts import ActionCommand, DecisionRecord

from .ports import MESSAGE_PREFIX, UNAVAILABLE, LocalReader

READ, TELL, CLOSE, TEAM, LOST = "read", "tell", "close", "team", "lost"
#: As ações que entregam alguma coisa numa mensagem à parte, depois da resposta (o copia-e-cola do Pix).
SPEAKS_IN_PARTS = frozenset({"commit_order", "repay_order"})
#: O "sim" que não chegou a valer se pergunta de novo; o ato que refaz a pergunta de cada ação.
ASKS_AGAIN = {"commit_order": "place_order", "cancel_order": "cancel_order"}
HEARD = frozenset({"accepted", "delivered", "read"})


@dataclass(frozen=True)
class Fallen:
    """Até onde foi o turno que caiu (``step``), as mensagens dele e o que falta fazer."""

    step: str = READ
    refs: tuple[int, ...] = ()
    act: str = "ask_order"
    handoff_reason: str = ""
    told: bool = True  # o cliente já ouviu que a equipe vem
    text: str = ""  # o turno que fecha calado não diz nada (``service.run_turn``)


def look(engine, episode_ids, conversation, bubbles) -> Fallen:
    """Lê nos livros até onde foi o turno destas mensagens. Sem turno anterior, elas se leem pela primeira vez."""
    ctx, store = engine.ports.clock.ctx, engine.ports.store
    pending = [bubble["message_ref"] for bubble in bubbles]
    received = store.received(ctx, [f"{MESSAGE_PREFIX}{ref}" for ref in pending])
    if not received:
        return Fallen()
    refs, since = tuple(ref for ref in pending if f"{MESSAGE_PREFIX}{ref}" in received), min(received.values())
    done, undone = set(), set()
    for command in store.written_since(ctx, since, episode_ids, ActionCommand.SCHEMA):
        receipt = engine.reconcile(ctx, command["command_id"]).receipt  # nunca executa: diz o que aconteceu, ou sela
        if receipt is None or receipt.status not in ("success", "failure"):
            return Fallen(LOST, refs)
        (done if receipt.status == "success" else undone).add(command["action"])
    decisions = {doc["decision_id"]: doc for doc in store.written_since(ctx, since, episode_ids, DecisionRecord.SCHEMA)}
    heard = {key.split(":")[0] for key in conversation.messages.filter(
        kind="reply", envelope__has_key="send_key", transport_state__in=HEARD).values_list("envelope__send_key", flat=True)
        if key.split(":")[1] in decisions}
    told = bool(heard & {"send", "voiced", "held"})
    if any(doc["candidates"][index]["move"] == "handoff" for doc in decisions.values() for index in doc["chosen"]):
        return Fallen(TEAM, refs, handoff_reason=_why(engine, episode_ids), told=told)
    if told:
        return Fallen(TELL if done & SPEAKS_IN_PARTS and "extra" not in heard else CLOSE, refs)
    again = next((act for action, act in ASKS_AGAIN.items() if action in undone), None)
    if done or again:
        return Fallen(TELL, refs, act=again or "ask_order")
    return Fallen(READ, refs)


def _why(engine, episode_ids) -> str:
    """O motivo da promessa de equipe, da necessidade que a abriu: é o que põe o cartão no lugar certo."""
    needs = [entry.need for entry in engine.commitments.entries.values()
             if entry.move == "handoff" and entry.commitment.episode_id in episode_ids]
    if not needs or needs[-1].act == "business_inquiry":
        desk = "_".join(str(needs[-1].readings[0].get("desk") or "").split()) if needs else ""
        return f"desk_{desk}" if desk else "rule"
    return "risk" if needs[-1].act == "ask_allergen" else "customer_request"


@dataclass
class Situation(LocalReader):
    """O leitor do turno que caiu: pergunta pela sacola, pelo pedido ou pelos termos no lugar do cliente. A fala dele não
    se lê de novo, e por isso nada muda outra vez."""

    act: str = "ask_order"

    def interpret(self, ctx, request):
        read, consumption = super().interpret(ctx, request)
        return replace(read, acts=[{"act": self.act, "fields": {}, "confidence": UNAVAILABLE}]), consumption
