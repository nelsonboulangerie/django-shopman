"""Os contratos da conversa: o que entra, o que muda e o que espera resposta. Python puro, só stdlib."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol

Json = str | int | bool | None | list["Json"] | dict[str, "Json"]

# ── Loja: 2 operações ────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Party:
    conversation: str            # nunca nasce de texto do cliente
    assurance: str               # "anonymous" | "transported" | "verified"
    rev: int                     # a revisão da conversa que este turno leu

@dataclass(frozen=True, slots=True)
class Block:                     # texto da loja; sai como está
    text: str                    # o que o cliente lê
    read: str                    # o que a IA e os conferentes leem. Obrigatório, sem padrão
    sole: bool = False           # com ele na mensagem, nenhuma frase da IA sai

@dataclass(frozen=True, slots=True)
class Offer:                     # espelha shop.projections.types.Action
    ref: str; kind: str          # "look" | "act"
    what: str                    # para que serve, na frase da loja
    args: Mapping[str, Json]     # {"enum": [...]} | {"int": [min, max]} | {"text": max}. Todos são obrigatórios:
                                 # o que pode faltar é outra oferta, ou um valor de "enum" que diz isso
    enabled: bool; reason: str   # reason: por que não, na frase da loja; sai ao cliente se a IA a pedir, enquanto valer.
    asks: bool                   # True: pedir não executa, abre a pergunta de consentimento. Sem padrão. Se não vale agora e vem
                                 # com uma mudança, espera por ela: a mudança se faz, e só depois se diz o que ainda falta
    sets: tuple[str, ...] = field(default=(), repr=False)       # quais de `args` são o resultado; os outros dizem de quê.
                                 # O que foi feito não se refaz no mesmo turno com outro resultado. A IA não o lê

@dataclass(frozen=True, slots=True)
class Ask:                       # a pergunta da loja que está de pé: no máximo uma por cliente
    id: str                      # fechado: o que a resposta faz, com que argumentos, sobre qual estado.
                                 # Muda se qualquer coisa mudar. Vale uma vez: toda pergunta respondida
                                 # (aceita, recusada ou com o dado entregue) volta com outro id, mesmo que seja igual
    kind: str                    # "consent" | "sealed:<tipo>"
    block: Block                 # a pergunta como o cliente a lê. A última linha é a pergunta curta, que se entende
                                 # sozinha: com ela a de sim ou não volta, se a IA respondeu outra coisa e nada mudou
    options: tuple[tuple[str, str], ...]    # (valor, rótulo) para canal com botão; () se não há
    topic: str = ""              # o assunto que ela conta por inteiro; recibo do mesmo assunto não sai ao lado dela

@dataclass(frozen=True, slots=True)
class View:
    read: str                    # a vista como a IA a lê, com os valores escritos como a casa os escreve. Só muda se
                                 # algo mudou: a hora que corre não entra, ou toda fala conferida envelhece
    blocks: tuple[Block, ...]    # os da raiz são o retrato: saem quando algo aconteceu fora da conversa ou quando uma
                                 # pergunta deixou de estar de pé. Os `sole` saem sempre; os de consulta, ao consultar
    offers: tuple[Offer, ...]
    ask: Ask | None              # só a raiz a traz
    missing: str                 # onde a conversa está, na frase da loja: o que falta, ou que nada foi registrado.
                                 # Fecha a mensagem em que ninguém perguntou, ou a que perguntou no lugar do resumo
    whole: bool = False          # só na raiz: a fala só sai inteira. Se a vez acaba com frase recusada ou sem ler, sai só
                                 # a da casa, com os recibos

@dataclass(frozen=True, slots=True)
class Call:
    offer: str; args: Mapping[str, Json]

@dataclass(frozen=True, slots=True)
class Answer:
    ask: str                     # Ask.id
    value: Json                  # o valor do botão, o conteúdo lacrado, ou, por escrito, True: aceita, False: recusa
                                 # ou deixa para depois. Aí a loja só tira a pergunta de pé: não faz o que ela
                                 # perguntava nem desfaz o que a pessoa já montou, e o recibo diz isso
    evidence: tuple[str, ...]    # ids das entradas, nunca o texto

@dataclass(frozen=True, slots=True)
class Receipt:
    state: str                   # "applied" | "refused" | "unknown"
    block: Block                 # o que a loja diz do que foi pedido: feito, ou por que não. É a única notícia da
                                 # mudança: leva tudo o que o cliente precisa saber dela
    topic: str = ""              # o assunto, se a pergunta com o mesmo `topic` já diz tudo o que está em `block`;
                                 # "" se ele traz algo a mais (recusa, aviso, recado à equipe): aí sai sempre
    moved: bool = True           # falso se o que se pediu já estava assim: feito, e nada mudou

class Store(Protocol):
    def look(self, who: Party, ref: str, args: Mapping[str, Json]) -> View: ...
    def act(self, who: Party, change: tuple[Call, ...] | Answer, *, slot: str) -> Receipt: ...
        # a mudança declara o resultado ("ficam 2"), nunca o acréscimo ("mais 2"): pedida outra vez, dá no mesmo;
        # tudo ou nada; confere who.rev sob a trava da conversa, na transação;
        # a mesma vaga (slot) devolve sempre o primeiro recibo aplicado nela, peça o que pedir. A do sim, do não e do
        # botão é a pergunta; a do dado em sigilo é a entrada que o trouxe: dois dados nunca dividem um recibo;
        # pedido em oferta com `asks` não executa: a loja abre a pergunta. Só Answer que aceita autoriza

# ── IA: 1 operação ───────────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Say:
    lines: tuple[str, ...]       # uma frase por item; número e link só copiados da mesa. (): calar de
                                 # propósito, e só vale se a casa tem o que dizer

Step = tuple[Call, ...] | Say    # pedidos OU fala

NOTE = "só você lê: "            # o recado é para quem escreve: não é fato da casa, e nenhuma frase se prova com ele

@dataclass(frozen=True, slots=True)
class Table:                     # só texto: nenhum Block chega aqui
    said: tuple[str, ...]        # as falas do lote
    before: tuple[str, ...]      # o fim da conversa
    views: tuple[str, ...]       # View.read e Block.read das vistas na mesa
    results: tuple[str, ...]     # Receipt.block.read deste turno, e os recados do núcleo, que começam com ``NOTE``
    offers: tuple[Offer, ...]
    ask: str                     # a pergunta da loja que existe agora, como se lê; "" se não há
    asked: tuple[tuple[Call, ...], ...] = field(default=(), repr=False)      # ao lado de cada `results`, os pedidos da IA que
                                 # o geraram; () se não veio de pedido. Só quem escreve os lê: pedido não prova nada

class Model(Protocol):
    def step(self, table: Table) -> Step: ...

# ── Casca: 2 operações ───────────────────────────────────────────────────────
@dataclass(frozen=True, slots=True)
class Inbound:
    id: str; at: datetime        # id local e hora de chegada, dados pela casca
    kind: str                    # "text" | "choice" | "sealed:<tipo>" | "event" | "took" | "returned"
    text: str = ""
    ask: str = ""; value: Json = None       # "choice" e "sealed": a pergunta e o conteúdo

@dataclass(frozen=True, slots=True)
class Conversation:
    rev: int
    owner: str                   # "auto" | "person"
    pending: tuple[Inbound, ...] # o lote: o que chegou e ainda não foi respondido, em ordem
    armed: str                   # id da pergunta que fechou a última mensagem entregue; "" se nenhuma
    armed_at: datetime | None    # quando a última parte foi aceita pelo canal
    shown: str                   # a última mensagem entregue, inteira, como a IA pode ler; "" se ela não chegou
    tail: tuple[str, ...]        # o fim da conversa, só como a IA pode ler
    assurance: str               # Party.assurance: quem sabe da identidade é a casca
    done: tuple[tuple[str, Receipt], ...]   # (vaga, recibo) já aplicados por conta deste lote, em ordem. Só não é vazio
                                 # quando um turno caiu depois do efeito; some quando o lote é consumido

@dataclass(frozen=True, slots=True)
class Out:
    parts: tuple[str, ...]; read: str       # o que o cliente lê; e a mesma mensagem como a IA a lê
    ask: Ask | None              # a pergunta que fecha a mensagem: é sempre a última parte, sozinha nela

@dataclass(frozen=True, slots=True)
class TurnRecord:                # o que fica para quem audita; nunca leva conteúdo lacrado nem texto de bloco
    at: datetime
    steps: tuple[Step, ...] = ()               # o que a IA pediu e disse, como veio
    acts: tuple[tuple[str, str], ...] = ()     # (vaga, estado do recibo), em ordem
    cut: tuple[str, ...] = ()                  # as frases que a conferência tirou
    reasons: tuple[str, ...] = ()              # por que a frase da casa entrou
    failures: tuple[str, ...] = ()             # quem falhou fora da loja, só o tipo do erro

class Shelf(Protocol):
    def load(self, key: str) -> Conversation: ...
    def save(self, expected_rev: int, consumed: tuple[str, ...], out: Out | None, record: TurnRecord) -> bool: ...
        # grava junto: lote consumido, saída e registro. A casca entrega a saída por partes,
        # com repetição; só arma quando a última parte foi aceita e rev não mudou; qualquer outra
        # mensagem entregue desarma. É a casca que grava `took` e `returned`, muda `owner` e desarma

# ── Núcleo: 1 função ─────────────────────────────────────────────────────────
Check = Callable[[tuple[str, ...], Table], Mapping[int, str]]  # frases a tirar -> por quê, para quem escreve corrigir;
                                 # o motivo só a IA lê. A IA que revisa pensa antes de responder, escreva quem escrever:
                                 # a direta confere valor, não sentido. Em 29/12/2026 a que pensa deixou passar 0 de 60
                                 # valores trocados, 0 de 20 frases falsas e 2 de 9 dias trocados; a direta, mesmo
                                 # escrevendo a prova antes, 1, 2 e 4 (branch concierge/revisao-2, só registro)
UNREAD = "não deu para conferir"    # o motivo da frase que ninguém leu. Não é recusa: escrever de novo não a conserta, e quem
                                 # confere já repetiu a leitura. A pessoa ouve da casa que faltou algo
Reader = Callable[[str, tuple[str, ...]], tuple[bool, bool] | None]    # (última mensagem entregue, falas do lote) ->
                                 # (aceitou ou recusou, disse mais alguma coisa) | None: não respondeu à pergunta

@dataclass(frozen=True, slots=True)
class Profile:
    max_steps: int; deadline_s: float
    settle_s: float              # resposta sem id que chegou antes disto, contado da pergunta, não vale
    fallback: str                # a frase da casa; não termina em pergunta
