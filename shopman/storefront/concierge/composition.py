"""A pergunta sobre o que vai num produto, decidida só pelo texto e antes da IA (#6113).

Sobre composição, só o cadastro da casa ou a equipe respondem; "Tem, sim" e "Não temos" são respostas de cardápio, e
nenhuma pergunta dessas mexe na sacola. Decidir pela leitura da IA, com exceções, falhou quatro vezes no #6088: cada
leitura diferente da mesma fala abria um caminho. Aqui a fala decide, e a IA nem é consultada.

Na dúvida, equipe. A palavra sozinha que não é alérgeno é pergunta de produto ("tem café?", "tem fubá?"); alérgeno,
nunca. Quem já falou de alergia vai à equipe de qualquer jeito.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace

from shopman.storefront.presentation.allergen_language import (
    ALLERGENS,
    OTHER_RESTRICTION_RE,
    PRODUCT_NAMES_RE,
    named_allergens,
    words,
)

#: A preocupação que nenhuma fonte da casa cobre: com ela, o motor chama a equipe.
ONLY_THE_TEAM = "composição que o cadastro não responde"
_ITEM, _ALLERGEN = "xitemx", "xalergx"
_SKIP = r"(?:(?:o|a|os|as|um|uma|algum|alguma|de|muito|muita|mais|ainda|ai|hoje)\s+)*"
_HAS = r"(?:vai\s+ter|tem|teem|leva|levam|vai|vao|contem|vem)"
_WITH = rf"(?:{_HAS}|com|sem|usa|usam|eh|sao|feit[ao]s?\s+(?:de|com))"
_ADDRESS_RE = re.compile(r"\b(?:rua|r\.|av\.?|avenida|travessa|alameda|praca|praça|rodovia|estrada|jardim|jd\.?|bairro|vila|"
                         r"condominio|condomínio|edificio|edifício|residencial)\s+[^,;?!\n]+", re.IGNORECASE)
#: Preço e disponibilidade ditos com todas as letras. "Vocês têm leite?" não está aqui: é ambígua.
_SALE_RE = re.compile(
    r"\b(?:quanto\s+(?:que\s+)?(?:custa\w*|eh?|sao|esta|estao|sai|saem|fica|ficam)|(?:sai|saem|fica|ficam)\s+(?:por\s+)?quanto|"
    r"(?:qual\s+(?:eh?\s+)?)?o?\s*(?:preco|valor)|vende|vendem|(?:esta|estao|tem)?\s*disponive(?:l|is)|"
    r"(?:lojas?|mercados?|sites?|apps?|aplicativos?|vitrines?|estoques?|cardapios?|menus?)\s+tem)\b")
#: O que acompanha o nome do produto sem dizer nada dele.
_FILLER = frozenset("eh sao o a os as um uma do da dos das de no na e voces voce vcs vc ai hoje agora ainda amanha por favor oi "
                    "ola bom boa dia tarde noite gostaria queria quero saber me diz qual algum alguma".split())
_CONTENT_RE = re.compile(
    r"\bingredientes?\b|\bcomposicao\b|\bcontaminac\w+|\bcruzad[ao]s?\b|\btracos?\b|\balergen\w*|"
    r"\brecheios?\b|\bdo\s+que\s+(?:eh?|sao)\s+feit\w+|\bfeit[ao]s?\s+(?:de|com|do)\s+(?:o\s+)?que\b|\b(?:faz|fazer|fara)\s+mal\b|"
    r"\b(?:eh?|sao)\s+segur[ao]s?\b|"
    r"\b(?:posso|podemos|pode|da\s+pra|da\s+para)\s+(?:eu\s+)?(?:comer|consumir|ingerir)\b(?!\s+(?:ai|la|aqui|no|na)\b)|"
    rf"\b{_ITEM}\s+{_HAS}\s+o\s+que\b|\b(?:leva|vem|vai)\s+o\s+que\s+n[ao]s?\b|\b(?:que|qual|quais)\s+(?:eh\s+)?(?:[ao]s?\s+)?{_ALLERGEN}\b|"
    rf"\bo\s+que\s+{_HAS}\s+(?:dentro|em|n[ao]s?|ness[ea]s?|nest[ea]s?|{_ITEM})\b")
_DECLARED_RE = re.compile(r"\b(?:sou|tenho|tem|temos|e|com)?\s*(?:muito\s+)?(?:alergic[ao]s?|alergias?|intoleran\w+)\b"
                          r"(?:\s+(?:a|ao|de)\s+\w+(?:\s+e\s+(?:a\s+)?\w+)*)?|\b(?:sou|somos|tenho|temos)\s+(?:celiac\w+|diabet\w+)")
#: Depois de "o pão tem...", o que fala de venda, dia ou entrega, e não do que vai nele.
_ABOUT_SALE = frozenset(
    "hoje amanha agora ainda ja estoque disponivel pronto pronta prontos quentinho quentinhos quente fresco frescos "
    "fresquinho preco valor desconto promocao entrega retirada foto fotos tamanho tamanhos mini grande pequeno peso "
    "unidade unidades quanto quantos quantas quantidade quando que qual quais como para pra ate por mais menos so tudo "
    "caro cara bom boa bons gostoso gostosa novo nova feito feita feitos feitas bem ai la aqui loja site cardapio sabor sabores opcao opcoes vaga no na em xalergx".split())
#: O que cabe na pergunta de um alérgeno sem trazer outro assunto. Palavra de fora disto: a equipe lê a fala inteira.
_SAME_QUESTION = _FILLER | _ABOUT_SALE | frozenset(
    "ou nos nas nesse nessa nesses nessas neste nesta esse essa esses essas dele dela massa receita produto produtos "
    "coisa item itens casa cozinha feito feita feitos feitas sao se voces trabalham trabalha usam usa usado usada tem "
    "teem leva levam vai vao contem vem ter com sem dentro alergenos alergeno obrigado obrigada xitemx".split())
_NOT_CONTENT = frozenset("entrega retirada nota frete taxa desconto pressa urgencia cartao pix dinheiro voces voce "
                         "antecedencia duvida certeza licenca prazo".split())
_CLAUSE_RE = re.compile(r"[?!.,;\n]+|\s+e\s+|\s+mas\s+", re.IGNORECASE)
_ASKING_RE = re.compile(r"\b(?:quero|queria|gostaria\s+de|gostaria)\s+(?:de\s+)?(?:saber|perguntar|confirmar|entender)\b")
_REQUEST_RE = re.compile(r"\b(?:quero|queria|gostaria|vou\s+querer|pedir|encomendar|reserva\w*|separa\w*|manda|coloca|"
                         r"poe|bota|me\s+ve|por|favor|para|pra|hoje|amanha|\d{1,2}|uma?|dois|duas|tres|quatro|cinco|seis|"
                         r"sete|oito|nove|dez|doze|meia|duzia|unidades?|de)\b")
_COUNT_RE = re.compile(r"\b(?:\d{1,2}|uma?|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|doze|duzia)\b")


@dataclass(frozen=True)
class Menu:
    """O que a decisão lê da casa: os itens e as palavras dos ingredientes cadastrados."""

    entries: tuple = ()
    ingredients: frozenset[str] = frozenset()


def ingredient_words(texts: Iterable[str]) -> frozenset[str]:
    """A palavra que abre cada ingrediente cadastrado ("Água filtrada" é água). O aviso "CONTÉM" não é ingrediente."""
    from shopman.shop.conversational.reference import heard

    found = set()
    for text in texts:
        listed = re.split(r"\bcont[eé]m\b|\bpode conter\b", str(text or ""), flags=re.IGNORECASE)[0]
        for part in re.split(r"[,;.()]|\s+e\s+", listed):
            first = next((word for word in words(part).split() if len(word) > 2 and word != "com"), "")
            if first:
                found.add(heard(first))
    return frozenset(found)


def load_menu() -> Menu:
    from shopman.offerman.models import Product

    from shopman.shop.conversational.reference import catalog_entries

    return Menu(entries=tuple(catalog_entries()),
                ingredients=ingredient_words(Product.objects.active().values_list("ingredients_text", flat=True)))


def _without_names(text: str, entries, *, bare: bool) -> tuple[str, list[str]]:
    """A fala com cada nome INTEIRO de item trocado por uma marca, e os nomes, do maior para o menor.

    ``bare``: também o item que se chama só pelo ingrediente ("Leite"), que fora do preço e da venda é ambíguo.
    """
    from shopman.shop.conversational.reference import heard

    said, names = text.split(), []
    for entry in sorted(entries, key=lambda e: -len(words(e.name).split())):
        name = words(re.sub(r"\(.*?\)|\b\d+\s*(?:g|kg|ml|l)\b", " ", entry.name)).split()
        if not name or (not bare and len(name) == 1 and named_allergens(name[0])[0]):
            continue
        key = [heard(word) for word in name if word != "de"]
        at = 0
        while at < len(said):
            # O nome dito com um "de" a mais é o nome inteiro: "baguete de gergelim" é a Baguete Gergelim.
            end, matched = at, 0
            while end < len(said) and matched < len(key) and (heard(said[end]) == key[matched] or (matched and said[end] == "de")):
                matched += said[end] != "de"
                end += 1
            if matched == len(key):
                said[at:end] = [_ITEM]
                names.append(entry.name)
            at += 1
    return " ".join(said), list(dict.fromkeys(names))


def _mark_allergens(text: str) -> str:
    """A fala com cada alérgeno trocado por uma marca: dele quem fala é a tabela, e não os ingredientes."""
    for _name, spoken, _written in ALLERGENS:
        text = re.sub(rf"\b(?:{spoken})\b", _ALLERGEN, text)
    return text


def _is_order(clause: str) -> bool:
    from .local_reader import _ORDER_VERB_RE, _QTY_LEAD_RE

    return bool(re.search(_ORDER_VERB_RE, clause) or re.search(_QTY_LEAD_RE, clause))


def _one_item(clause: str, entries) -> bool:
    """O pedido com quantidade cujo nome, mesmo em parte, é de um item só ("2 croissants de queijo"). "Sem X" nunca."""
    from shopman.shop.conversational.reference import candidates

    if not _COUNT_RE.search(clause) or re.search(r"\bsem\b", clause):
        return False
    by_name = [replace(entry, keywords=(), description="") for entry in entries]
    return len(candidates(_REQUEST_RE.sub(" ", clause), by_name)) == 1


def _just_the_name(rest: str, menu: Menu) -> bool:
    """"Tem água?", "tem café?", "tem pão de queijo?": uma palavra sozinha, ou o nome de um item, e nada mais.

    Só com "tem": "leva sal?" pergunta do que vai no produto. Alérgeno nunca chega aqui.
    """
    from shopman.shop.conversational.reference import heard

    # "Pão de queijo" é um nome inteiro, que a casa tenha ou não: vale a palavra que o abre.
    rest = re.sub(r"\b(\w+)\s+de\s+\w+$", r"\1", rest)
    left = {heard(word) for word in rest.split()
            if word not in _FILLER | _ABOUT_SALE | {"tem", "teem", "ter"}}
    return len(left) == 1 or bool(left) and any(left <= entry.name_terms for entry in menu.entries if entry.offered)


def _speaks_of(before: str, named: set[str]) -> bool:
    """O que antecede o verbo termina no nome (inteiro ou em parte) de um produto."""
    from shopman.shop.conversational.reference import heard

    last = before.split()[-1:]
    return bool(last) and (last[0] == _ITEM or heard(last[0]) in named)


def _says_what_is_in(rest: str, menu: Menu) -> bool:
    """A fala, já sem os nomes, pergunta de um ingrediente que não é alérgeno, ou da composição inteira."""
    from shopman.shop.conversational.reference import heard

    if _CONTENT_RE.search(rest):
        return True
    named = {term for entry in menu.entries for term in entry.name_terms} - {"para"}
    said = rest.split()
    declared = bool(named and _DECLARED_RE.search(rest))  # sem cardápio, não se sabe o que é item
    for match in re.finditer(rf"\b({_WITH})\s+{_SKIP}(\w+)", rest):
        verb, word = match.group(1), match.group(2)
        if verb in {"eh", "sao"} and rest[:match.start()].endswith("o que "):
            continue  # "O que é levain?" é pergunta da casa, não do produto
        subject = _speaks_of(re.sub(r"(?:\s+(?:e|nao|ele|ela|ja|tambem|tudo))+$", "", rest[:match.start()].rstrip()), named)
        within = re.match(r"(?:\s+de\s+\w+)?\s+(?:dentro\s+)?(?:n[ao]s?|d[ao]s?|em|ness[ea]s?|nest[ea]s?)\s+(?:\w+\s+)??(\w+)", rest[match.end():])
        subject = subject or bool(within and _speaks_of(within.group(1), named))
        if word == _ITEM:
            # "O croque tem Shokupan?" ou "tem Shokupan no croque?": um item dentro do outro.
            if (subject and re.fullmatch(_HAS, verb)) or re.search(rf"{_ITEM}\s+n\w+\s+(?:\w+\s+)?{_ITEM}\b", rest):
                return True
        elif heard(word) in menu.ingredients:
            if not _just_the_name(rest, menu):
                return True
        elif declared and re.fullmatch(_HAS, verb) and heard(word) not in named and word not in _ABOUT_SALE | _NOT_CONTENT:
            return True  # quem declara alergia e pergunta de algo que não é item da casa: equipe
        elif subject and verb not in {"com", "sem"}:
            if word not in _ABOUT_SALE and not word.isdigit() and not re.search(r"[aei]r$", word):
                return True
        elif subject and word not in _NOT_CONTENT and word not in _ABOUT_SALE:
            return True
    # "Fubá, vai?" / "o pão francês tem?": a pergunta termina no verbo.
    return bool(re.search(rf"\b{_HAS}$", rest)) and len(said) > 1 and (
        said[-2] == _ITEM and bool(_DECLARED_RE.search(rest)) or heard(said[-2]) in menu.ingredients)


def read(text: str, menu: Menu, *, failed: bool = False) -> list[dict]:
    """Os atos que a fala decide sozinha, ou vazio: quem lê é a IA.

    - pergunta de composição: ``ask_allergen`` com o que foi perguntado. O motor responde pelo cadastro se ele nomeia
      TUDO o que se perguntou; senão chama a equipe. Com um pedido junto, só a equipe: o pedido não some calado;
    - preço ou disponibilidade de um item, com todas as letras: ``ask_item``.

    ``failed``: o cardápio não se leu. Sem saber o que é item e o que é ingrediente, toda pergunta de "tem" é da equipe.
    """
    from shopman.shop.conversational.reference import heard

    from .handoff import classify_handoff_request

    raw = re.sub(r"\bé\b", "eh", _ADDRESS_RE.sub(" ", str(text or "")), flags=re.IGNORECASE)  # "é" não é o "e" que soma
    plain = re.sub(r"\bcafe da manha\b", " ", re.sub(PRODUCT_NAMES_RE, f" {_ITEM} ", words(raw)))
    if not plain:
        return []
    if _SALE_RE.search(plain):
        rest, names = _without_names(plain, menu.entries, bare=True)
        if names and not [w for w in _SALE_RE.sub(" ", rest).split() if w not in _FILLER and w != _ITEM]:
            return [{"act": "ask_item", "fields": {"mention": name}} for name in names]
    clauses = []
    for clause in _CLAUSE_RE.split(raw):
        folded = _ASKING_RE.sub(" ", words(clause))
        if folded:
            clauses.append((folded, _is_order(folded)))
    whole = [clause for clause, order in clauses if order and named_allergens(clause)[0] and _one_item(clause, menu.entries)]
    for clause in whole:
        plain = plain.replace(clause, _ITEM)
    rest, names = _without_names(plain, menu.entries, bare=False)
    asked = _DECLARED_RE.sub(" ", rest)
    allergens = [name for name, _written in named_allergens(asked)[0]]
    rest = " ".join(_mark_allergens(rest).split())
    beyond = bool(re.search(OTHER_RESTRICTION_RE, asked)) or _says_what_is_in(rest, menu) or (
        failed and bool(re.search(rf"\b{_WITH}\b", asked)))
    if not allergens and not beyond:
        return []
    category = classify_handoff_request(text)
    if category in {"customer_request", "complaint"}:
        return [{"act": "request_human" if category == "customer_request" else "complain", "fields": {}}]
    only_the_list = beyond and not allergens and bool(re.search(r"\balergen\w*", asked)) and not _DECLARED_RE.search(rest)
    known = {term for entry in menu.entries for term in entry.name_terms}
    alone = not beyond and not category.startswith(("order", "special")) and all(
        word in _SAME_QUESTION or heard(word) in known for word in rest.split())
    concern = ", ".join(allergens) if alone else ONLY_THE_TEAM
    if any(order for _clause, order in clauses) or len(names) > 1:
        concern, only_the_list = ONLY_THE_TEAM, False
    return [{"act": "ask_allergen", "fields": {**({} if only_the_list else {"concern": concern}),
                                               **({"mention": names[0]} if len(names) == 1 else {})}}]
