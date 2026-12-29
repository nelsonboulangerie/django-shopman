"""A língua dos alérgenos na borda: como o cliente fala e como as fontes da casa escrevem.

Serve à porta de leitura do comércio conversacional (``commerce_read.safety``): ela recebe a preocupação como o
cliente a disse ("castanha", "lactose") e diz se o aviso da casa (``Shop.food_safety_notice``) ou os alérgenos
declarados do item a nomeiam. É língua, não decisão: quem decide responder ou chamar a equipe é o motor.

A regra é a do dono (03/10/2026, OBS0310-I): o que nenhuma das fontes nomeia não é coberto. Responder só com o
aviso deixaria o cliente deduzir uma ausência que ninguém afirmou; o mesmo para restrição que não é alérgeno
(vegano, diabetes, kosher). Preocupação que a tabela não conhece também não é coberta.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable


def words(text: str) -> str:
    """O texto sem acento, sem pontuação e em minúsculas, para casar padrão."""
    folded = "".join(
        char for char in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(char)
    )
    return " ".join(re.sub(r"[^a-z0-9]+", " ", folded).split())


#: (alérgeno, como o cliente fala, como as fontes escrevem). A ordem importa: o
#: específico ("castanha de caju") sai da fala antes do genérico ("castanha").
#: "Como as fontes escrevem" casa no aviso da casa e nos alérgenos declarados
#: do produto citado (o vocabulário de ``attribute_defaults.ALERGENOS_CANONICOS``).
ALLERGENS: tuple[tuple[str, str, str], ...] = (
    ("glúten", r"gluten\w*|celiac\w*|trigo|farinha", r"gluten|trigo"),
    ("centeio", r"centeio", r"centeio"),
    ("cevada", r"cevada|malte", r"cevada"),
    ("aveia", r"aveia", r"aveia"),
    ("leite", r"leites?|lactose|laticini\w*|lacte\w*|aplv|caseina", r"leite|lactose"),
    ("ovos", r"ovos?", r"ovo"),
    ("castanha-do-brasil", r"castanhas?\s+do\s+(?:brasil|para)", r"castanha\s+do\s+(?:brasil|para)"),
    ("castanha de caju", r"(?:castanhas?\s+de\s+)?caju", r"caju"),
    ("amendoim", r"amendoi\w*", r"amendoim"),
    ("amêndoa", r"amendoas?", r"amendoa"),
    ("avelã", r"avelas?", r"avela"),
    ("nozes", r"noz|nozes", r"noz"),
    ("pistache", r"pistaches?", r"pistache"),
    ("macadâmia", r"macadamias?", r"macadamia"),
    ("pecã", r"nozes?\s+peca|pecan", r"peca|pecan"),
    ("pinoli", r"pinoli|pinhao|pinhoes", r"pinoli"),
    ("castanhas", r"castanh\w*|oleaginos\w*", r"castanh"),
    ("gergelim", r"gergelim|sesamo|tahine|tahini", r"gergelim|sesamo"),
    ("soja", r"soja", r"soja"),
    ("peixes", r"peixes?", r"peixe"),
    ("crustáceos", r"crustace\w*|camar\w*|frutos?\s+do\s+mar|marisco\w*", r"crustace|camarao|frutos do mar"),
    ("mostarda", r"mostarda", r"mostarda"),
    ("sulfitos", r"sulfit\w*", r"sulfit"),
    ("pimenta-do-reino", r"pimenta(?:\s+do\s+reino)?", r"pimenta"),
    ("látex", r"latex", r"latex"),
)

#: Nome de produto que contém a palavra de um alérgeno sem perguntar dele:
#: "tem ovos de Páscoa?" é pergunta de produto. Sai da fala antes da leitura.
PRODUCT_NAMES_RE = (
    r"\bovos?\s+de\s+pascoa\b|\bpao\s+de\s+leite\b|\bdoce\s+de\s+leite\b|"
    r"\bleite\s+condensado\b|\bcafe\s+com\s+leite\b|\bsuco\s+de\s+caju\b"
)

#: Restrição que não é alérgeno: nenhuma das duas fontes responde, vai para a equipe.
OTHER_RESTRICTION_RE = (
    r"\b(?:vegan\w*|vegetarian\w*|diabet\w*|fodmap|kosher|halal|corante\w*|conservante\w*)\b"
)


def named_allergens(folded: str) -> tuple[list[tuple[str, str]], str]:
    """Os alérgenos citados ((nome, como as fontes escrevem)) e a fala que sobrou. ``folded`` já passou por
    ``words``."""
    found = []
    rest = f" {folded} "
    for name, spoken, written in ALLERGENS:
        rest, count = re.subn(rf"\b(?:{spoken})\b", " ", rest)
        if count:
            found.append((name, written))
    return found, rest


#: Onde a fala de restrição diz o alimento: depois destas palavras.
_CUE = re.compile(r"\b(?:alergi\w*|intoleran\w*|sensibilidade|reacao|sem|tem|leva\w*|contem|vai|vem|usa\w*|come\w*|ingeri\w*|consum\w*|posso|pode\w*|evit\w*|proibi\w*|mal)\b")
#: O resto da fala, que não é alimento.
_SPEECH = frozenset("""
    a o as os ao aos um uma uns umas de da do das dos em no na nos nas por para pra pro pros com sem que se e ou nem eu ele ela eles elas voce voces vc vcs
    meu minha meus minhas seu sua seus suas dele dela isso isto esse essa este esta esses essas desse dessa neste nesta nesse nessa nele nela aqui ali la ai
    ja tambem tb tbm mesmo mesma so muito muita mais menos bem nao sim nada nunca algum alguma alguns algumas algo alguem quem pessoa gente familia
    filho filha filhos filhas crianca criancas bebe marido esposa mulher homem mae pai avo irmao irma sogra sogro neto neta amigo amiga namorado namorada
    ano anos mes meses sou somos e eh estou esta estao sao era foi tenho temos ter tinha tive ser estar fica ficam ficar faz fazem fazer mal passa passo passar passou da dao deu coceira urticaria choque inchaco falta ar
    poder poderia deve devo comer comendo comida beber tomar dar quer quero queria gostaria preciso saber dizer pedir pedido comprar levar
    alergico alergica alergia alergias grave graves gravissima severa leve forte seria alimentar restricao restricoes alimento alimentos ingrediente
    ingredientes receita massa recheio cobertura item itens produto produtos coisa coisas outra outro outras outros contato traco tracos contaminacao
    cruzada risco problema certeza duvida perigo cuidado verdade opcao opcoes tipo caso feito feita dentro composicao lista
    qual quais quanto quantos como quando onde tudo todo toda todos todas entao agora antes depois ainda alem ate ontem hoje amanha dia tarde noite manha
    oi ola bom boa favor obrigado obrigada tudo pao paes paozinho bolo doce salgado lanche cafe unidade unidades duas dois tres
""".split())


#: Destas palavras em diante, no meio da fala, o que vem também é restrição ("não pode comer kiwi é alérgico a leite").
_LIMIT_CUE = re.compile(r"\b(?:alergi\w*|intoleran\w*|sensibilidade|reacao|sem|come\w*|ingeri\w*|consum\w*|evit\w*|proibi\w*|nao (?:posso|pode\w*))\b")


def _strange(folded: str, products: set[str]) -> set[str]:
    """As palavras do trecho que podem ser alimento e a tabela não conhece. O gerúndio ("lembrando", "sendo") nunca é."""
    rest = _CUE.sub(" ", named_allergens(folded)[1])
    return {word for word in rest.split() if len(word) > 2 and not word.isdigit() and word not in _SPEECH
            and not {word, word.rstrip("s")} & products and not re.fullmatch(r"\w+[ae]ndo", word)}


def unknown_foods(text: str, products: Iterable[str] = ()) -> list[str]:
    """O que ele citou como alimento numa fala de restrição, e a tabela não conhece, com as palavras dele: "alérgica a leite e kiwi" dá "kiwi".

    O alimento é o que vem depois do gatilho; antes dele só se procura quando depois não veio nenhum, conhecido ou não ("kiwi me faz mal").
    ``products``: as palavras do cardápio, que são item, e não alimento de que ele pergunte."""
    products, found, going, listed = set(products), [], False, []
    pieces = re.split(r"([,;:.!?\n()/]+|\s(?:e|ou|nem|mas)\s)", str(text or ""), flags=re.I)
    for piece, joint in zip(pieces[::2], ["", *pieces[1::2]], strict=True):
        folded = re.sub(OTHER_RESTRICTION_RE, " ", re.sub(PRODUCT_NAMES_RE, " ", words(piece)))
        if notice := re.match(r"(?:\w+ )?(?:pra|para) (\w+[aei]r)\b", folded):  # "só pra constar": a fala abre com um aviso, e não com o alimento
            folded = folded if _CUE.fullmatch(notice[1]) else folded[notice.end():].strip()
        cues = list(_CUE.finditer(folded))
        going = bool(cues) or going and len(named_allergens(folded)[1].split()) < 5  # "leite, ovo e kiwi": a lista continua sem repetir "alergia a"
        tail = folded[cues[-1].end():] if cues else folded
        limits = [*_LIMIT_CUE.finditer(folded)][:-1] if cues else []
        foods = [_strange(folded[limit.end():min(cue.start() for cue in cues if cue.start() >= limit.end())], products) for limit in limits
                 if any(cue.start() >= limit.end() for cue in cues)] + [_strange(tail, products)]
        if cues and not any(foods) and not named_allergens(tail)[0]:  # "kiwi me faz mal": veio antes
            before = folded[:cues[-1].start()]
            notice, _, clause = before.partition(" que ")  # "não esquece que kiwi me faz mal": o aviso não é o alimento; "o kiwi que comi", é
            named = any(re.search(rf"\b(?:[oa]s?|uma?s?|d[eoa]s?) {word}\b", notice) for word in _strange(notice, products))
            alone = not named and (_strange(clause, products) or named_allergens(clause)[0])
            foods = [_strange(clause if alone else before, products)]
            found += listed if joint.strip().lower() in ("e", "ou", "nem") else []  # "kiwi e leite me fazem mal"
        item = folded.rpartition(" que ")[2]
        single = not cues and len(item.split()) < 4 and not re.search(r"\d", item) and not products & set(item.split())
        rows = []
        for each in foods if going else [_strange(item, products)] if single else []:
            at = [place for place, word in enumerate(piece.split()) if set(words(word).split()) & each]
            rows += [re.sub(r"^\W+|\W+$", "", " ".join(piece.split()[at[0]:at[-1] + 1]))] if at else []
        found += rows if going else []
        listed = [*listed, *rows] if single else []
    return list(dict.fromkeys(found))


def covered(text: str, sources: Iterable[str]) -> bool:
    """Cada alérgeno citado em ``text`` aparece em alguma das fontes (o aviso, os alérgenos declarados)."""
    named, _rest = named_allergens(re.sub(PRODUCT_NAMES_RE, " ", words(text)))
    written = " ".join(words(source) for source in sources)
    return all(re.search(rf"\b(?:{pattern})", written) for _name, pattern in named)


def concern_covered(concern: str, sources: Iterable[str]) -> bool:
    """A preocupação dita é um alérgeno que a tabela conhece e que as fontes nomeiam.

    Restrição que não é alérgeno, ou preocupação que a tabela não reconhece, não é coberta: a equipe responde.
    """
    folded = re.sub(PRODUCT_NAMES_RE, " ", words(concern))
    if re.search(OTHER_RESTRICTION_RE, folded) or not named_allergens(folded)[0]:
        return False
    return covered(concern, sources)


def join_names(values) -> str:
    """A lista como se diz: "glúten, leite e ovos"."""
    values = [str(value).strip() for value in values if str(value).strip()]
    return values[0] if len(values) == 1 else ", ".join(values[:-1]) + " e " + values[-1]


class AllergenLanguage:
    """A língua dos alérgenos para a porta de leitura do comércio (``commerce_read.SafetyLanguage``)."""

    def covers(self, concern: str, sources: tuple[str, ...]) -> bool:
        return concern_covered(concern, sources)

    def join(self, names: tuple[str, ...]) -> str:
        return join_names(names)

    def declare(self, declared: tuple[str, ...], may_contain: tuple[str, ...]) -> str:
        """Sem lista declarada, diz que ela falta: "pode conter" nunca soa como o único risco do item."""
        contains = join_names(declared) if declared else "lista ainda não cadastrada"
        return f"{contains}; pode conter {join_names(may_contain)}"
