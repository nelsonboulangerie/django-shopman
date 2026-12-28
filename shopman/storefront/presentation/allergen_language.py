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
    r"(?:(?:o|a|os|as|algum|alguma|muit[oa]|pouc[oa]|bastante|nada\s+de|sementes?\s+de|creme\s+de|um\s+pouco\s+de|tracos?\s+de|derivad[oa]s?\s+d[eoa]|"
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
#: Ingrediente que a tabela não conhece, pelo jeito de perguntar: "tem X no pão?", "o pão tem X?", "contém X?".
_UNKNOWN_RE = re.compile(
    rf"\btem\s+(?!como\b|que\b|mesas?\b|lugar\b|vagas?\b|entregas?\b|retirada\b|wifi\b)\w+(?:\s+\w+)?\s+{_IN}\s+(?!{_PLACES})\w+|\b(?:contem|conter|possui|possuem|inclui)\s+"
    r"(?!estacionamento|entrega|frete|taxa|wifi|mesa|banheiro|embalagem)\w+|\b(?:o|a|os|as|esse|essa|este|esta)\s+(?!senhor|entrega|pedido|loja|casa|padaria|conta|vitrine|cardapio|mercado|preco)\w+(?:\s+\w+){0,3}?\s+"
    r"(?:tem|leva|usa)\s+(?!desconto|promocao|estoque|hoje|ainda|dispon|pront|fresc|quente|preco|tamanho|opc|entrega|foto|"
    r"mais|outr|qual|quant|grama|quilo|fatia|unidade|agora|amanha|validade|peso|embalagem|para|pra|que|de|em)\w+\s*$"
)
#: As formas de perguntar o que vai no produto. "Vocês têm leite?" pergunta o que a casa vende, e fica de fora.
_ASKS_INGREDIENT_RE = re.compile(
    r"\b(?:glut[ei][nm]\w*|lactose|celiac\w*|alergen\w*|contaminac\w+|contatos?\s+cruzados?|origem\s+animal|tracos\s+de|"
    r"ingredientes?|composicao|low\s+carb|plant\s+based|tracos)\b|\b(?:do|de|com|no)\s+que\s+(?:e|sao)\b|"
    r"\bfeit\w+\s+(?:com|de)\s+(?:o\s+)?que\b|\bo\s+que\s+levam?\b(?!\s+para)|\brecheio\s+(?:e\s+)?de\s+que\b|"
    r"\b(?:qual|que)\s+(?:e\s+)?(?:o\s+)?recheio\b|\bleva\s+(?:vinho|rum|licor|conhaque|cerveja)\b|"
    rf"\bo\s+que\s+(?:tem|vai|leva)\s+(?:dentro|{_IN})\b(?!\s+{_PLACES})|"
    rf"{OTHER_RESTRICTION_RE}|"
    rf"\b(?:contem|conter|possui|possuem|inclui|leva|levam|usa|usam|usaram|vai|vao|vem|entra|colocam?|poem|ha)\s+{_INGREDIENT}|"
    rf"\btem\s+{_INGREDIENT}\s+(?:no|na|nos|nas|em|nele|nela|nisso|nesse|nessa|neste|nesta|dentro|ai\s+dentro)\b|"
    r"(?<!\bvoces )(?<!\bvoce )(?<!\bvcs )(?<!\bvc )(?<!\bcasa )(?<!\bloja )(?<!\bai )(?<!\baqui )(?<!\bpadaria )(?<!\bpadarias )(?<!\bcardapio )(?<!\bmercado )(?<!\bhoje )(?<!\bainda )(?<!\bque )"
    rf"\btem\s+{_INGREDIENT}(?=\s*$|\s+(?:e|ou|nem|tambem|mesmo|ne|sim)\b)|"
    rf"\b(?:feit|preparad|produzid|recheio|massa)\w*\s+(?:e\s+)?(?:com|de|no|na)\s+{_INGREDIENT}|"
    rf"\bbase\s+de\s+{_INGREDIENT}|\b(?:e|sao)\s+com\s+{_INGREDIENT}|"
    rf"\b(?:livres?|isent[oa]s?)\s+de\s+{_INGREDIENT}|\bzero\s+{_INGREDIENT}|\b(?:e|sao)\s+sem\s+{_INGREDIENT}|"
    rf"\b(?:tem|teria|ha|existe)\b.{{0,40}}\bsem\s+{_INGREDIENT}"
)
#: O ingrediente dito como coisa que se vende ou se pede: "vocês têm leite?", "pão de queijo", "café sem leite".
_SOLD_RE = re.compile(
    r"\b(?:voces?|vcs?|casa|loja|ai|aqui|padarias?|cardapio|mercado|hoje|ainda|que)\s+(?:tem|vendem?)\s+"
    rf"{_INGREDIENT}|\bvendem?\s+{_INGREDIENT}|\bsem\s+{_INGREDIENT}|\bleite\s+(?:quente|gelado)\b|"
    r"\b(?!(?:e|sao|feit\w+|preparad\w+|recheio|massa|base|vem|trabalh\w+|contato|risco|tem|leva|ou|livre)\b)\w+\s+"
    rf"(?:de|com)\s+{_INGREDIENT}"
)
_ORDERS_RE = re.compile(r"\b(?:quero|queria|mais|menos|poe|coloca|adiciona|acrescenta|tira|troca|\d+)\b")
_WITHOUT_RE = re.compile(rf"\bsem\s+{_INGREDIENT}")


def _speech(text: str) -> str:
    return " ".join(re.sub(PRODUCT_NAMES_RE, " ", words(text)).split())


def asks_ingredient(text: str) -> bool:
    """A fala pergunta o que vai no produto ("vai leite?", "é vegano?"), em qualquer das formas de dizer."""
    speech = _speech(text)
    if _ASKS_INGREDIENT_RE.search(speech) or _UNKNOWN_RE.search(speech):
        return True
    # Pergunta que cita ingrediente é de ingrediente, diga como disser, salvo o que se vende ou se pede.
    return "?" in text and not _ORDERS_RE.search(speech) and bool(re.search(rf"\b{_INGREDIENT}", _SOLD_RE.sub(" ", speech)))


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
