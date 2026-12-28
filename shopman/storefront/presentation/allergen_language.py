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
    ("glúten", r"glut[ei][nm]\w*|celiac\w*|trigo|farinha", r"gluten|trigo"),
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


#: Ingrediente que não é alérgeno da tabela: ninguém declarou, então a equipe responde.
OTHER_INGREDIENTS = (
    r"manteiga|margarina|queijos?|carnes?|porco|presunto|bacon|frango|gordura|banha|azeite|oleo|acucar|adocante|mel|"
    r"alcool|bebida\s+alcoolica|cafeina|fermento|aditivos?|cebola|alho|cacau|gelatina|"
    r"sal|canela|cravo|ervas?|oregano|alecrim|baunilha|levedura|amido|milho|coco|passas|frutas?\s+cristalizadas?"
)
_ALLERGEN = "|".join(spoken for _name, spoken, _written in ALLERGENS)
_INGREDIENT = (
    r"(?:(?:o|a|os|as|algum|alguma|muit[oa]|pouc[oa]|nada\s+de|um\s+pouco\s+de|tracos?\s+de|derivad[oa]s?\s+d[eoa]|"
    r"proteina\s+d[eoa]|farinha\s+de)\s+)*"
    rf"(?:{_ALLERGEN}|{OTHER_INGREDIENTS})\b"
)
_IN = r"(?:no|na|nos|nas|nesse|nessa|neste|nesta|nele|nela)"
#: O que não é produto: lugar, dia, embalagem. "Tem pão na loja?" e "o que tem no cardápio?" são perguntas de venda.
_PLACES = (
    r"(?:(?:meu|minha)\s+)?(?:app|cafe\s+da\s+manha|almoco|freezer|geladeira|"
    r"loja|padaria|casa|cardapio|menu|site|estoque|vitrine|forno|balcao|momento|ifood|whatsapp|pix|sacola|pedido|hora|"
    r"parte|manha|tarde|noite|dia|promocao|semana|fim|final|segunda|terca|quarta|quinta|sexta|sabado|domingo|feriado|"
    r"natal|pascoa|chapa|tamanho|formato|copo|fatia|pacote|caixa|unidade|quilo|kit|cesta)\b"
)
#: O que a fala cita da composição: ingrediente, alérgeno, restrição ou a palavra que os pede.
_CITED_RE = re.compile(
    rf"\b(?:{_ALLERGEN}|{OTHER_INGREDIENTS}|alergen\w*|contaminac\w+|contatos?\s+cruzados?|origem\s+animal|tracos|"
    rf"ingredientes?|composicao|plant\s+based|low\s+carb)\b|{OTHER_RESTRICTION_RE}"
)
#: Ingrediente que a tabela não conhece, pelo jeito de perguntar: "tem X no pão?", "o pão tem X?", "contém X?".
_UNKNOWN_RE = re.compile(
    rf"\btem\s+(?!como\b|que\b|mesas?\b|lugar\b|vagas?\b|entregas?\b|retirada\b|wifi\b)\w+(?:\s+\w+)?\s+{_IN}\s+(?!{_PLACES})\w+|\b(?:contem|conter|possui|possuem|inclui)\s+"
    r"(?!estacionamento|entrega|frete|taxa|wifi|mesa|banheiro|embalagem)\w+|\b(?:o|a|os|as|esse|essa|este|esta)\s+(?!senhor|entrega|pedido|loja|casa|padaria|conta|vitrine|cardapio|mercado|preco)\w+(?:\s+\w+){0,3}?\s+"
    r"(?:tem|leva|usa)\s+(?!desconto|promocao|estoque|hoje|ainda|dispon|pront|fresc|quente|preco|tamanho|opc|entrega|foto|"
    r"mais|outr|qual|quant|grama|quilo|fatia|unidade|agora|amanha|validade|peso|embalagem|para|pra|que|de|em)\w+\s*$"
)
#: A fala sobre como o produto é feito: "Tem, sim" também não a responde.
_MADE_RE = re.compile(rf"{_UNKNOWN_RE.pattern}|\b(?:usam?(?!\s+(?:cupom|pix|o\s+endereco))|usaram|levam?(?!\s+(?:quanto|para|pra|\d))|feit\w+|recheio|massa|dentro|mistura\w*|poem|colocam?|"
                      rf"trabalham?|manipulam?)\b|\bo\s+que\s+(?:tem|vai)\s+{_IN}\b(?!\s+{_PLACES})|\bdo\s+que\s+(?:e|sao)\b")
#: Quem vende: "o site tem leite?" e "vocês têm leite?" perguntam o que a casa vende.
SHOP_SUBJECTS = r"voces?|vcs?|casa|loja|padarias?|cardapio|menu|site|app|mercado|vitrine|estoque|aqui|ai"
_PRICE_RE = re.compile(r"\bquanto\s+(?:que\s+)?(?:custa|sai|e|fica|ta|esta|vale|cobra\w*)\b|\bpor\s+quanto\b|\bprecos?\b|"
                       r"\bcusta\b|\bvalor\b(?!\s+(?:nutri|energ))")
_SALE_RE = re.compile(rf"\bdispon\w+|\bvend\w+|\ba\s+venda\b|\b(?:{SHOP_SUBJECTS})\s+tem\b")
_TERM = rf"(?:{_ALLERGEN}|{OTHER_INGREDIENTS})\b"
#: O ingrediente dito como coisa ("o leite"), e não como parte de outra ("pão com leite", "tem leite", "leva leite").
_ALONE = "".join(rf"(?<!\b{word} )" for word in ("de", "com", "sem", "tem", "vai", "leva", "levam", "contem", "usa", "usam"))
_NOT_IN = rf"(?!\s+(?:de|com|sem|dentro|{_IN}\s+(?!{_PLACES}))\b)"
_NOT_HEAD = r"(?:produto|sem|sao|vem|tem|leva|usam?|feit\w+|recheio|massa|base|contato|trabalham?)\b"
_COMPOUND = rf"\b(?!{_NOT_HEAD})\w{{3,}}\s+(?:de|com)\s+{_TERM}"
_ORDERS_RE = re.compile(r"\b(?:quero|queria|mais|menos|poe|coloca|adiciona|acrescenta|tira|troca|\d+)\b")
_WITHOUT_RE = re.compile(rf"\bsem\s+{_INGREDIENT}")


def _speech(text: str) -> str:
    return " ".join(re.sub(PRODUCT_NAMES_RE, " ", words(text)).split())


def cites_composition(text: str) -> bool:
    return bool(re.search(rf"{_CITED_RE.pattern}|{_MADE_RE.pattern}", _speech(text)))


def asked_as_product(text: str, names: Iterable[str], finds) -> tuple[bool, list[str], str]:
    """O que a fala pede como produto: (se pede o preço ou a disponibilidade com todas as letras, os itens, e o que ainda
    cita fora dele: ``term``, ``made`` ou nada). Preço e disponibilidade não afirmam o que vai no produto.

    O item vale pelo nome inteiro ou pelo que o cadastro acha (``finds``); "tem leite?" pode ser do pão."""
    left, items = re.sub(r"\bpaes\b", "pao", _speech(text)), []

    def take(pattern: str) -> None:
        nonlocal left
        if found := re.search(pattern, left):
            items.append(found.group(0))
            left = f"{left[:found.start()]}produto{left[found.end():]}"

    names = sorted({words(name) for name in names if name}, key=len, reverse=True)
    for name in names:
        if not is_ingredient(name):
            take(rf"\b{re.escape(name)}\b")
    for compound in re.findall(_COMPOUND, left):
        if finds(compound):
            take(rf"\b{re.escape(compound)}\b")
    price, sale = _PRICE_RE.search(left), _SALE_RE.search(left)
    if price:
        take(rf"{_COMPOUND}|{_ALONE}\b{_TERM}{_NOT_IN}")
    elif sale:
        left = re.sub(rf"\b(?:{SHOP_SUBJECTS})\s+tem\b", "vende", left)
        for name in filter(is_ingredient, names):
            take(rf"{_ALONE}\b{re.escape(name)}\b{_NOT_IN}")
    cites = "term" if _CITED_RE.search(left) else "made" if _MADE_RE.search(left) else ""
    return bool((price or sale) and items and not cites), items, cites


def wants_without(text: str) -> bool:
    """ "Tem algum sem ovo?". Num pedido ("um café sem leite") é o modo de preparo: quem chama separa os dois."""
    return bool(_WITHOUT_RE.search(_speech(text)))


def orders_unnamed(text: str) -> bool:
    """A fala que mexe na sacola sem dizer o item ("mais 1", "tira 2")."""
    return bool(_ORDERS_RE.search(words(text)))


def is_ingredient(mention: str) -> bool:
    return bool(re.fullmatch(_INGREDIENT, words(mention)))


def concern_in(text: str) -> str:
    """A preocupação dita na fala. Restrição ou ingrediente fora da tabela vence: só a equipe responde."""
    folded = _speech(text)
    others = re.findall(rf"{OTHER_RESTRICTION_RE}|\b(?:{OTHER_INGREDIENTS}|origem\s+animal)\b", folded)
    named = [name for name, _written in named_allergens(folded)[0]]
    return ", ".join(others or named) or ("ingrediente" if _UNKNOWN_RE.search(folded) else "")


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
