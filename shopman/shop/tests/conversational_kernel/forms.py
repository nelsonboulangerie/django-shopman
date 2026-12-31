"""As duas formas de pôr um valor na frase, sobre a vista de qualquer loja, e a contagem da escrita.

    A (id enxuto)  o `{id}` continua, mas fato é só valor que cabe numa frase ("R$ 13,00", "9h às 18h", "6"), e a
                   vista mostra o valor ao lado do id. Frase inteira da casa vira texto comum da vista.
    B (sem id)     a vista mostra o valor escrito e não tem fato: a IA escreve o valor, e o código o confere.
    hoje           a vista como a loja a escreve.

A troca é feita na vista pronta, sem mexer em loja nenhuma: `World.form` é chamado em toda leitura. A escrita das
lojas hoje: a de verdade escreve `{id} = valor`; as falsas, só `{id}`.

As lojas das provas escrevem a vista com os fatos à parte (`Sight`), e `kernel_view` a entrega ao núcleo desta
árvore: com `facts`, se o contrato dele os tem; sem, se não tem (e aí a forma só pode ser a B).
"""
from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, fields, replace

from shopman.shop.conversational.kernel import contracts
from shopman.shop.conversational.kernel.contracts import Ask, View

WITH_FACTS = any(spot.name == "facts" for spot in fields(View))      # o núcleo desta árvore ainda preenche `{id}`?
WITH_REASONS = hasattr(contracts, "NOTE")      # o `Check` desta árvore devolve {índice: motivo}, e não só os índices?


def cut(indexes) -> object:
    """As frases a tirar, no feitio do `Check` desta árvore."""
    return dict.fromkeys(sorted(indexes), "a prova mandou tirar") if WITH_REASONS else frozenset(indexes)


#: A voz da casa, para quem ESCREVE, em toda prova com IA. Quem revisa não a recebe: medido em 30/12, com a voz a revisora
#: não deixou passar motivo inventado, mas passou a barrar frase correta (`arena/leitura/EXPERIMENTO-REVISAO.md`).
VOICE = ('Fale curto, com gentileza, na primeira pessoa do plural ("nós", nunca "a gente"), sem travessão e sem emoji, a '
         'não ser um 💛 ao agradecer ou se despedir. Ao perguntar ou oferecer algo, dizemos "gostaria". Para saber como a '
         'pessoa recebe o pedido, dizemos "Seria para entrega ou retirada?". Ao agradecer, dizemos "obrigada". Quando um '
         'item não está disponível, dizemos só isso e, se a casa mostra, quando volta; nunca o motivo.')


def house_review(think, voice: str = ""):
    """A revisão do núcleo desta árvore, sem a voz da casa. Se o núcleo ainda exige uma voz, ela vai vazia; `voice` só
    serve à prova de que a voz não vale como fato."""
    import inspect

    from shopman.shop.conversational.kernel.ears import reviewer

    return reviewer(think, voice) if len(inspect.signature(reviewer).parameters) > 1 else reviewer(think)


def approve_all(instruction: str, material: str, shape) -> dict:
    """Uma IA de revisão que aprova tudo, respondendo na forma que a revisão desta árvore pede. Sobra o que o código confere."""
    import json

    lines = json.loads(material)["lines"]
    if "approved" in shape["properties"]:
        return {"approved": [int(index) for index in lines]}
    item = shape["properties"]["lines"]["items"]["properties"]
    return {"lines": [{name: int(index) if name == "line" else True if name == "approved" else "" for name in item} for index in lines]}


@dataclass(frozen=True)
class Sight:
    """A vista como a loja das provas a escreve: os campos da vista do núcleo, com os fatos à parte."""

    read: str
    facts: Mapping[str, str]
    blocks: tuple
    offers: tuple
    ask: Ask | None
    missing: str
    whole: bool = False             # só a loja de verdade pede a fala inteira; as lojas das provas deixam sair o que foi aprovado


def kernel_view(sight) -> View:
    """A vista no contrato do núcleo desta árvore."""
    if isinstance(sight, View):
        return sight
    assert WITH_FACTS or not sight.facts, "este núcleo não tem fatos: a vista tem de chegar na forma B"
    return View(**{spot.name: getattr(sight, spot.name) for spot in fields(View)})

VALUE = re.compile(r"\d")
LEADS = ("das ", "de ", "às ", "até ", "a partir das ")
WORDS = 4                       # um valor cabe numa frase: tem número e poucas palavras
BY_ID = " Responda só pelo id, que sai como a frase inteira"      # a ordem da loja de verdade que só vale na escrita de hoje
HAS = "has."                    # na loja de verdade, o fato do alérgeno é a frase inteira; o que cabe é o nome


def _is_value(value: str) -> bool:
    return bool(VALUE.search(value)) and len(value.split()) <= WORDS and value[-1:] not in ".!?"


def _put(read: str, ref: str, value: str, new: str) -> str:
    """Troca o id na vista, apareça ele com o valor ao lado (`{id} = valor`) ou sozinho (`{id}`)."""
    mark = "\x00"
    return read.replace(f"{{{ref}}} = {value}", mark).replace(f"{{{ref}}}", mark).replace(mark, new)


def lean(view: Sight) -> Sight:
    """Forma A: o id fica só para o valor que cabe numa frase, com o valor à vista; o resto vira texto da vista."""
    read, facts = view.read.replace(BY_ID, ""), {}
    for ref, value in sorted(view.facts.items(), key=lambda item: -len(item[0])):
        lead = next((lead for lead in LEADS if value.startswith(lead)), "")
        short = value[len(lead):]
        if ref.startswith(HAS):
            read = _put(read, ref, value, ref.rsplit(".", 1)[-1])
        elif _is_value(short):
            facts[ref] = short
            read = _put(read, ref, value, f"{lead}{{{ref}}} = {short}")
        else:
            read = _put(read, ref, value, value)
    return replace(view, read=read, facts=facts)


def written(view: Sight) -> Sight:
    """Forma B: o valor escrito na vista, e nenhum fato."""
    read = view.read.replace(BY_ID, "")
    for ref, value in sorted(view.facts.items(), key=lambda item: -len(item[0])):
        read = _put(read, ref, value, ref.rsplit(".", 1)[-1] if ref.startswith(HAS) else value)
    return replace(view, read=read, facts={})


FORMS = {"hoje": lambda view: view, "A": lean, "B": written}


class Form:
    """Uma forma ligada a um mundo (`world.form = Form("A")`): troca cada vista e lembra os fatos, para o gabarito."""

    def __init__(self, name: str):
        self.name, self.make, self.raw, self.kept = name, FORMS[name], {}, {}

    def __call__(self, view: Sight) -> Sight:
        if not hasattr(view, "facts"):          # a loja já escreve a vista do núcleo sem id: não há o que trocar
            return view
        out = self.make(view)
        self.raw.update(view.facts)
        for ref in view.facts:
            self.kept.pop(ref, None)
        self.kept.update(out.facts)
        return out

    def spell(self, line: str) -> str:
        """Como a IA de gabarito escreve nesta forma: o id que deixou de ser fato vira o valor que a vista mostra."""
        for ref, value in self.raw.items():
            if ref not in self.kept:
                line = line.replace(f"{{{ref}}}", value)
        return line


# ── a escrita, contada por código ────────────────────────────────────────────
SENTENCE_END = ".!?:\n"
PUNCTUATION = re.compile(r"([.,;:!?])\s*[.,;:!?]")
RAW_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")        # "2027-01-02": a data como a máquina a escreve
ELLIPSIS = re.compile(r"\.\.\.|…")


def flaws(text: str, proper: frozenset[str] = frozenset()) -> Counter:
    """Defeitos de escrita de uma mensagem: palavra dobrada, pontuação dobrada e maiúscula no meio da frase.

    `proper` são as palavras que a casa escreve com maiúscula (nome de item, da casa, de dia): não contam.
    """
    found = Counter()
    for line in text.split("\n"):
        clean = ELLIPSIS.sub(" ", line)
        found["pontuação dobrada"] += len(PUNCTUATION.findall(clean))
        found["data crua"] += len(RAW_DATE.findall(clean))
        words = clean.split()
        bare = [word.strip(".,;:!?()\"'").lower() for word in words]
        found["palavra dobrada"] += sum(1 for a, b in zip(bare, bare[1:], strict=False) if a and a == b and not a.isdigit())
        for size in (2, 3, 4):              # "Você paga com Você paga com"
            found["palavra dobrada"] += sum(1 for n in range(len(bare) - 2 * size + 1)
                                            if bare[n:n + size] == bare[n + size:n + 2 * size] and len(set(bare[n:n + size])) > 1)
        for before, word in zip(words, words[1:], strict=False):
            name = word.strip(".,;:!?()\"'")
            if (name[:1].isupper() and name[1:2].islower() and before[-1] not in SENTENCE_END and before not in ("-", "—", "•")
                    and name.lower() not in proper and not before.strip("(\"'")[:1].isupper()):
                found["maiúscula no meio"] += 1
    return +found
