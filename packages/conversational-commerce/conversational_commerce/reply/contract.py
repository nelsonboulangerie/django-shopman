"""O contrato estrutural da resposta: o que torna uma resposta **útil**, sem olhar a língua.

Regras do dono (30/11/2026, cláusulas pétreas): responder só o perguntado, nenhuma oferta não
pedida, nada repetido. O contrato as escreve como propriedades que TODA resposta cumpre, sobre
a estrutura que a compôs, nunca sobre palavras:

- ``need_without_part``: toda necessidade lida no turno tem ao menos uma parte que a atende
  (respondeu tudo o que foi perguntado);
- ``unsolicited_initiative``: parte de iniciativa comercial (o movimento ``recommend``, ou uma
  parte marcada ``initiative``: substituto, próxima fornada, complemento) só sai quando
  ``recommend`` foi elegível para a necessidade que ela atende (nada além do perguntado; a
  elegibilidade é a do catálogo de movimentos, com a restrição de conselheiro);
- ``repeated_part``: nenhuma parte repete outra, seja afirmando o mesmo lastro (o mesmo fato
  dito duas vezes, a linha do Pain de Campagne no replay de 30/11), seja com o mesmo texto.

O que a resposta NÃO precisa ter: próximo passo. "“Pain de Campagne” não está disponível agora."
sozinho é útil (v2 11.5, e o dono em 02/12/2026: "para o cliente é SEMPRE 'não está disponível agora'").

Função pura sobre (necessidades, partes, elegibilidade): nenhuma porta, nenhum modelo.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable
from dataclasses import dataclass
from typing import Literal

ContractCode = Literal["need_without_part", "unsolicited_initiative", "repeated_part"]

#: O movimento que É iniciativa comercial por definição (catálogo de movimentos).
INITIATIVE_MOVES = frozenset({"recommend"})
#: Lastro que não é fato: a cortesia não conta como afirmação repetida.
NOT_A_CLAIM = frozenset({"courtesy"})


@dataclass(frozen=True, slots=True)
class ReplyPart:
    """Uma parte composta. ``need_id``: a necessidade que ela atende (``None``: nenhuma).

    ``claims``: o lastro que ela afirma, como pares ``(backing, ref)``. ``initiative``: a parte
    oferece algo que o cliente não pediu (substituto, próxima fornada), mesmo sob outro movimento.
    ``text``: o texto da parte, só para achar a repetição literal.
    """

    move: str
    need_id: str | None = None
    claims: tuple[tuple[str, str | None], ...] = ()
    initiative: bool = False
    text: str = ""

    @property
    def is_initiative(self) -> bool:
        return self.initiative or self.move in INITIATIVE_MOVES


@dataclass(frozen=True, slots=True)
class ContractFinding:
    code: ContractCode
    #: A necessidade sem parte, ou o índice da parte achada (e, na repetição, a que ela repete).
    need_id: str | None = None
    part: int | None = None
    repeats: int | None = None


@dataclass(frozen=True, slots=True)
class ReplyContract:
    findings: tuple[ContractFinding, ...] = ()

    @property
    def holds(self) -> bool:
        return not self.findings

    @property
    def codes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(f.code for f in self.findings))

    def as_record(self) -> list[dict]:
        return [{k: v for k, v in (("code", f.code), ("need_id", f.need_id), ("part", f.part),
                                   ("repeats", f.repeats)) if v is not None} for f in self.findings]


def _normalized(text: str) -> str:
    return " ".join(text.split()).casefold()


def check_reply(needs: Iterable[str], parts: Iterable[ReplyPart], *,
                recommend_eligible: Collection[str] = ()) -> ReplyContract:
    """Confere o contrato. ``needs``: as necessidades lidas no turno. ``recommend_eligible``: as
    necessidades para as quais ``recommend`` foi elegível. Nunca levanta."""
    parts = tuple(parts)
    findings: list[ContractFinding] = []
    answered = {part.need_id for part in parts if part.need_id is not None}
    for need_id in dict.fromkeys(needs):
        if need_id not in answered:
            findings.append(ContractFinding("need_without_part", need_id=need_id))
    eligible = set(recommend_eligible)
    for index, part in enumerate(parts):
        if part.is_initiative and (part.need_id is None or part.need_id not in eligible):
            findings.append(ContractFinding("unsolicited_initiative", need_id=part.need_id, part=index))
    seen_claims: dict[tuple[str, str | None], int] = {}
    seen_texts: dict[str, int] = {}
    for index, part in enumerate(parts):
        repeats = None
        for claim in dict.fromkeys(part.claims):
            if claim[0] in NOT_A_CLAIM:
                continue
            if claim in seen_claims and repeats is None:
                repeats = seen_claims[claim]
            seen_claims.setdefault(claim, index)
        text = _normalized(part.text)
        if text:
            if repeats is None and text in seen_texts:
                repeats = seen_texts[text]
            seen_texts.setdefault(text, index)
        if repeats is not None:
            findings.append(ContractFinding("repeated_part", need_id=part.need_id, part=index, repeats=repeats))
    return ReplyContract(tuple(findings))


def text_only(text: str) -> ReplyContract:
    """O contrato de um texto sem estrutura (redigido, ou do caminho sem partes): só a repetição
    literal entre blocos se pode conferir. Necessidade e iniciativa ficam sem como medir."""
    blocks = [block for block in text.split("\n\n") if block.strip()]
    return check_reply((), (ReplyPart("unstructured", text=block) for block in blocks))


__all__ = ["INITIATIVE_MOVES", "ContractFinding", "ReplyContract", "ReplyPart", "check_reply", "text_only"]
