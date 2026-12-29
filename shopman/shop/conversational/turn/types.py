"""Os tipos neutros do turno: o que entra (falas, loja) e o que sai (partes, opções, recibo)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Line:
    who: str  # "customer" ou "house"
    text: str


@dataclass(frozen=True)
class Option:
    ref: str
    label: str


@dataclass(frozen=True)
class Choices:
    """Uma lista da loja (horários, pagamento, "qual deles?"). O canal decide se vira botão ou texto."""

    id: str
    title: str
    options: tuple[Option, ...]
    more: str = ""  # o convite a dizer outra, quando a lista não cabe na mensagem: com ele, só a primeira sai


@dataclass(frozen=True)
class Block:
    """Texto do código, nunca da IA: recibo da sacola, resumo do pedido, código para copiar."""

    kind: str
    text: str
    alone: bool = False  # numa mensagem só dele, depois desta (código para copiar)
    asks: bool = False  # termina em pergunta (resumo, prévia de mudança): vai por último
    read: str = ""  # como a IA o lê, quando o texto tem algo que não é para ela (endereço, link de acesso, código)

    def __post_init__(self) -> None:
        """O código para pagar vai sempre sozinho, e a IA nunca o lê, mesmo que quem o cria não o diga."""
        if self.kind == "payment_code":
            object.__setattr__(self, "alone", True)
            object.__setattr__(self, "read", self.read or "(código para copiar)")


@dataclass(frozen=True)
class Arg:
    kind: str  # item, order, quantity, day, choice, items, text
    what: str = ""
    required: bool = True
    values: tuple[str, ...] = ()  # os valores aceitos, quando kind == "choice"


@dataclass(frozen=True)
class Action:
    name: str
    what: str
    args: dict[str, Arg] = field(default_factory=dict)
    #: Só roda depois do sim do cliente ao que ele viu; os argumentos são os do que ele viu.
    confirm: bool = False
    #: A ação que mostra ao cliente, com o texto da casa, o que esta confirma. Sem nada mostrado, ou se mudou, é ela que roda no lugar.
    preview: str = ""
    #: Pedidas na mesma resposta, estas vêm antes desta; e se uma delas não deu, esta espera.
    after: tuple[str, ...] = ()
    #: Só consulta: nada muda na loja, e o que ela diz é para a IA, nunca para o cliente.
    reads: bool = False


@dataclass
class Outcome:
    ok: bool
    facts: dict = field(default_factory=dict)
    says: str = ""  # o fato seco, nas palavras do domínio (serve à IA e, se ela cair, ao cliente)
    verbatim: str = ""  # texto da casa que sai como está (alergia, aviso de equipe)
    blocks: tuple[Block, ...] = ()
    offer: dict | None = None  # o que um "sim" à próxima mensagem aceita (o resumo propõe registrar)
    again: dict | None = None  # como a loja mostra de novo esta prévia, quando ela junta mais de uma chamada
    handoff: str = ""
    internal: bool = False  # `says` explica à IA e nunca chega ao cliente


@dataclass
class Scene:
    """A tela da loja agora."""

    text: str  # como a IA a lê
    facts: dict[str, dict[str, str]]  # referência → campo → valor já escrito como a casa escreve
    choices: dict[str, Choices] = field(default_factory=dict)
    about: dict[str, set[str]] = field(default_factory=dict)  # citar isto cita também aquilo (o dia, os horários dele)


@dataclass(frozen=True)
class Request:
    system: str
    user: str
    purpose: str = "turn"  # "accept" (ele aceitou?) e "confer" (o que o texto afirma?): leituras curtas, cabe um modelo menor


@dataclass
class Reply:
    parts: list[str] = field(default_factory=list)  # o texto da IA, conferido
    house: list[str] = field(default_factory=list)  # o texto fixo da casa, antes dele
    choices: Choices | None = None
    blocks: list[Block] = field(default_factory=list)
    handoff: str = ""
    unfinished: str = ""  # a loja já agiu e a IA não terminou: o cliente leu o fato seco, e a equipe precisa saber
    memory: dict = field(default_factory=dict)  # volta no próximo turno, se esta resposta chegou ao cliente
    trace: dict = field(default_factory=dict)


class Shop(Protocol):
    def voice(self) -> str: ...  # quem fala e as regras de fala da casa (dado)
    def shelf(self) -> str: ...  # cardápio e respostas da casa: igual para todas as conversas, fica no começo do pedido
    def scene(self) -> Scene: ...
    def actions(self) -> tuple[Action, ...]: ...
    def always(self) -> tuple[dict, ...]: ...  # o que a casa faz por esta fala mesmo que a IA não peça (segurança)
    def promised(self) -> tuple[str, dict, bool] | None: ...  # a oferta que a casa escreveu na última mensagem (vazia, se já se sabe que ele aceitou), a ação que a cumpre, e se a dúvida também a pede
    def as_read(self, text: str) -> str: ...  # o texto como a IA pode ler: o que é pessoal vira marca ("[endereço omitido]")
    def as_written(self, text: str) -> str: ...  # o original de volta no lugar das marcas; a que a loja não sabe qual é fica como está
    def edited(self, text: str, done: set[str]) -> tuple[str, list[str]]: ...  # a frase da IA pelas regras de saída da casa: como sai, e o que não pode sair pelo que se fez
    def answer(self, text: str) -> str: ...  # "yes" ou "no", se a fala é só isso; vazio, se diz mais ou deixa dúvida
    def unheard(self, asked: set[str]) -> str: ...  # o que ele disse e as ações pedidas não trataram, para a IA reler uma vez; vazio, se nada
    topics: dict  # o que a IA pode afirmar sem número: assunto -> {"ask", "labels": {rótulo: o que quer dizer}, "free": os que não prometem nada}
    def truth(self, done: set[str], items: set[str], days: set[str], text: str) -> dict[str, tuple[set[str], str]]: ...  # por assunto, os rótulos que a loja sustenta agora e a frase dela, vazia se não há fato que responda
    def unread(self, truth: dict[str, tuple[set[str], str]]) -> list[str]: ...  # as frases da casa, no lugar do texto que ninguém pôde conferir
    def refuses(self, name: str, args: dict, scene: Scene) -> str: ...  # por que uma proposta não vale agora
    def run(self, name: str, args: dict) -> Outcome: ...
    def unclear(self, name: str, args: dict) -> Outcome | None: ...  # sobrou marca nestes argumentos: a pergunta da loja a ele, que a IA não refaz; ``None``, se ali não atrapalha
    def due(self) -> dict | None: ...  # a prévia que a casa mostra sozinha, porque não falta nada
    def still_open(self, name: str) -> str: ...  # a pergunta da casa sobre a ação que ele viu e não fechou; sem nome, o que ficou por fechar, dito sem perguntar


Mind = Callable[[Request], str]
