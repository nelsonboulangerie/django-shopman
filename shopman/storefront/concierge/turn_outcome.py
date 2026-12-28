"""O desfecho de um turno da Concierge, e os auxiliares que as partes usam.

Quem lê o turno (``intents.run``) devolve um ``TurnOutcome``; quem grava e responde
(``service.run_turn``) lê dele a resposta, o handoff, a memória e o que vai à régua.
Não fala com o transporte nem com modelo nenhum.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .metrics import LAYER_CONTEXT


@dataclass
class TurnOutcome:
    reply_text: str
    handoff: bool = False
    handoff_reason: str = ""
    #: O aviso do handoff quando quem chamou a equipe tem o que dizer (o motivo
    #: verdadeiro e "já chamei a equipe"); vazio = o aviso padrão da casa.
    handoff_ack: str = ""
    extra_replies: list[str] = field(default_factory=list)
    tool_events: list[dict] = field(default_factory=list)
    order_ref: str = ""
    quote_token: str = ""
    disclosure: dict = field(default_factory=dict)
    #: Quem respondeu (``metrics.LAYER_*``): a régua grava em ``usage["layer"]``.
    layer: str = LAYER_CONTEXT
    #: Intenções no plural (``intents.Plan.as_dict``): as partes do turno e quem as leu.
    intents: dict = field(default_factory=dict)
    #: Intenções no plural: a triagem do cartão da equipe (parte sensível no turno) e a
    #: que a conversa guarda quando a alergia foi respondida pelo aviso da casa.
    team_triage: object | None = None
    triage_update: object | None = None
    #: Memória da conversa (``dialogue``): o estado que valia no começo do turno e
    #: o que a resolução quer gravar. ``None`` quando o turno não passou por ela
    #: (mídia, teto diário): aí o estado fica como estava.
    memory: object | None = None
    memory_memos: list[dict] = field(default_factory=list)
    #: O turno (``turn_run``): os recibos do que é verdade agora, o que a IA escreveu, como ela relê cada mensagem, o que
    #: fica guardado na última e o cartão da equipe quando a conversa passou para uma pessoa.
    receipts: frozenset = frozenset()
    own_words: str | None = None
    as_read: list[str] = field(default_factory=list)
    kept: dict = field(default_factory=dict)
    team: object | None = None
    #: O turno disse "não entendi": a conversa guarda, e a segunda vez vai para a equipe.
    unclear: bool = False


def collapse_repeats(items, *, limited: bool, text=None) -> list:
    """As falas do turno, com a repetição idêntica seguida contada uma vez (ADR-050).

    Sem identificador de mensagem (ingresso "pelo menos uma vez"), um reenvio técnico do
    provedor é indistinguível de o cliente repetir a frase. As duas ficam na transcrição
    (nada é descartado), mas no mesmo lote valem como UM comando: "mais 2" reenviado não
    vira "mais 4". Com identificador verificado, cada mensagem conta.

    ``text``: o texto de cada item, quando os itens são mensagens (o motor recebe as bolhas, não o
    texto); aí o item sem texto (a localização, por exemplo) fica, e só se compara texto com texto.
    """
    if text is None:
        items, text = [item for item in items if item], (lambda item: item)
    if not limited:
        return list(items)
    out: list = []
    for item in items:
        said, before = text(item), (text(out[-1]) if out else "")
        if not said or not before or " ".join(said.split()).casefold() != " ".join(before.split()).casefold():
            out.append(item)
    return out


