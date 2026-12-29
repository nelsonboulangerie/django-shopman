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
from itertools import takewhile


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
    vou vai vamos vem coloca coloque bota põe poe manda mande mando traz traga separa inclui adiciona acrescenta tira troca muda fecha confirma anota avisa entrega retirada pago pagar pix cartao dinheiro taxa troco
    posso pode podem podemos consigo tem leva levam contem usa usam come comem evita evitar proibido proibida intolerante intolerancia sensivel sensibilidade reacao
    comi comeu comemos provei tomei tomou bebi ne ok certo valeu beleza tchau abraco beijo beijos pressa jeito nenhum nenhuma seria seja lembra esquece esqueca esqueci dai pronto logo sempre pedi passei peguei
    oi ola bom boa favor obrigado obrigada tudo pao paes paozinho bolo doce salgado lanche cafe unidade unidades duas dois tres
""".split())


_EAT = r"(?:comer|ingerir|consumir|tomar|beber|provar|encostar|tocar|chegar)"
_TRIGGER = r"(?:alergi\w*|restri\w*|intoleran\w*|sensibilidade|sensivel|reacao)"
#: A fala LIGA o alimento à restrição, e ele vem depois: "alergia a X", "não posso comer X", "sem X".
_BINDS_NEXT = re.compile(rf"\b{_TRIGGER}(?P<gap>(?: (?!e\b|ou\b|que\b)\w+){{0,2}}?) (?:a|ao|aos|as|de|do|da|dos|das|com|por)\b|\bnao (?:come|como|comem|ingere|consome|toma|tolera|digere)\b"
                         rf"|\bnao (?:posso|podem?|podemos|consigo|devo|devem?)\b(?: (?:nem )?{_EAT}\b)?|\b(?:evit|proibi)\w*|\bsem\b"
                         rf"|\b(?:pass|fic|sent)\w* mal (?:so )?(?:com|(?:(?:quando|se|depois de|apos|ao) )?(?:come\w*|{_EAT}))\b")
#: E aqui ele vem antes: "X me faz mal", "X me dá alergia", "X não posso comer".
_BINDS_LAST = re.compile(rf"\b(?:(?:me|lhe|nos|te) )?(?:faz\w*|fez|fizeram|da|dao|deu|causa\w*|provoca\w*) (?:\w+ ){{0,3}}?(?:mal|{_TRIGGER}|coceira|urticaria|inchaco|choque|falta de ar)\b"
                         rf"|\bnao (?:posso|podem?|podemos)\b(?: (?:nem )?{_EAT}\b)?(?= *(?:,|$|e\b|ou\b|nem\b))|\b(?:eh|sao) proibid\w*")
_ATE = re.compile(r"((?:\w+ )?\w+) que (?:eu |ele |ela )?(?:comi|comeu|comemos|provei|tomei|tomou|bebi)\b")
_ASKS = re.compile(r"\b(?:tem|leva|contem|vai|vem|usa\w*)\b")
_KNOWN, _JOINS, _OF = "0", frozenset({",", "e", "ou", "nem"}), frozenset({"de", "do", "da", "com"})


def unknown_foods(text: str, products: Iterable[str] = ()) -> list[str]:
    """O alimento que a fala liga à restrição e a tabela não conhece, com as palavras dele: "alérgica a leite e kiwi" dá "kiwi".

    Só vale o que está na ligação, na mesma oração, e a lista que segue dela. O gatilho sozinho ("é alergia grave") não nomeia alimento, e a palavra
    solta em volta também não. ``products``: as palavras do cardápio, que são item, e não alimento de que ele pergunte."""
    products, found, asks = set(products), [], []
    text = re.sub(r"(?i)(?<!\btenho )(?<!\btem )(?<!\bé )(?<!\bsou )\b((?:alergi|intoler|restri)\w*)\s*:", r"\1 a", str(text or ""))  # "Alergia: kiwi"
    for clause in re.findall(r"[^.:;!?\n()/]+\??", re.sub(r"(?i)\b(?:mas|porém|porem)\b", ".", text)):
        said = re.findall(r"\w+|,", clause)
        read = ["eh" if word.lower() == "é" else words(word) or word for word in said]
        plain = " ".join(read)
        for pattern in (PRODUCT_NAMES_RE, OTHER_RESTRICTION_RE, *(rf"\b(?:{spoken})\b" for _, spoken, _ in ALLERGENS)):
            plain = re.sub(pattern, lambda m: " ".join(_KNOWN for _ in m[0].split()), plain)  # a tabela o conhece: marca o lugar, e a conta das palavras fica
        read = plain.split()
        place = lambda at, plain=plain: len(plain[:at].split())  # noqa: E731
        for link in _BINDS_NEXT.finditer(plain):
            if set((link["gap"] or "").split()) <= _SPEECH:
                found += _listed(said, read, range(place(link.end()), len(read)), products)[0]
        for link in _BINDS_LAST.finditer(plain):
            before = _listed(said, read, range(place(link.start()) - 1, -1, -1), products)[0]
            for ate in _ATE.finditer(plain[:link.start()]):
                before += _listed(said, read, range(place(ate.end(1)) - 1, place(ate.start(1)) - 1, -1), products)[0]
            found += before
        for link in _ASKS.finditer(plain) if clause.endswith("?") else ():
            ahead, seen = _listed(said, read, range(place(link.end()), len(read)), products)
            asks += ahead if ahead or seen else _listed(said, read, range(place(link.start()) - 1, -1, -1), products)[0]
    # "Ele tem kiwi? ela também não pode": sem o alimento ligado, a pergunta diz qual é. Com o gatilho dito, "tem troco?" é outro assunto.
    return list(dict.fromkeys(found or ([] if re.search(rf"\b{_TRIGGER}\b", words(text)) else asks)))


def _listed(said: list[str], read: list[str], order: range, products: set[str]) -> tuple[list[str], bool]:
    """Os alimentos da lista que começa na ligação e segue por ``order`` (para a frente ou para trás), e se nela há algum que a casa conhece."""
    def food(at: int) -> bool:
        word = read[at]
        verb = re.fullmatch(r"\w+(?:[aei]r|[ae]ndo)", word) and word not in ("acucar", "caviar")
        return word != _KNOWN and len(word) > 2 and not word.isdigit() and word not in _SPEECH and not verb and not {word, word.rstrip("s")} & products

    out, seen, group, groups = [], False, [], []
    for at in order:
        if read[at] in _JOINS:
            groups.append(group)
            group = []
        else:
            group.append(at)
    groups.append(group)
    for n, group in enumerate(groups):
        while group and read[group[0]] in _SPEECH:  # "a", "o", "nada com"; de trás para a frente, "me", "ele"
            group = group[1:]
        if not group:
            if n and len(groups[n]) > 1:
                break
            continue
        taken = list(takewhile(lambda at: food(at) or read[at] == _KNOWN or read[at] in _OF, group))
        rest = [at for at in group[len(taken):] if read[at] not in _SPEECH]
        other = [at for at in rest if order.step > 0 or read[at].isdigit() or {read[at], read[at].rstrip("s")} & products]
        if not taken or n and (other or len(taken) > 3):  # depois da primeira, a lista só tem nome de alimento: outra coisa é outro assunto
            break
        seen |= any(read[at] == _KNOWN for at in taken)
        if new := sorted(at for at in taken if food(at)):
            out.append(" ".join(said[new[0]:new[-1] + 1]))
        if rest:
            break
    return out, seen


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


_GRAVE = r"(?:grav\w*|sever\w*|anafila\w*)"
_BETWEEN = r"(?:(?:uma?|a|o|caso|de|da|do|nenhuma?|por|causa|nada|tipo|questao|problema|com|ess[ea]|noss[ao]|minha|qualquer|alguma?|historico|pessoa|ninguem|alguem|aqui|em|n?[ao]|casa|la|tao|muito|bem|assim) ){0,6}"
_NO = r"\b(?:(?:nao|nem|nunca)(?: (?:me|te|se|ninguem|aqui|la|mais|tambem|ja))? (?:e|eh|foi|era|seria|tenho|temos|tem|ha|existe|sou|somos|estou|falei de|se trata de|tivemos|tive|teve) |ninguem (?:aqui |la |em casa )?(?:tem|e) |(?:sem|nada de|nada|nenhuma?|zero) )"
#: O que faz da negativa outra coisa: "não é só alergia", "não é alergia leve", "não sei se é alergia".
_BUT = re.compile(r"\b(?:so|somente|apenas|leve|simples|sei|certeza|lembro|se(?! trata)|porque|pq|pois)\b")
#: Quem tem é outra pessoa, ou outro alimento: "minha filha tem", "é a ovo".
_ANOTHER = re.compile(r"\b(?:tem|temos|tenho|sou|e|eh|sim)\s*$|\b(?:e|eh) (?:a|ao|aos|as) \w")


def undenied(text: str, told: bool = False) -> str:
    """A fala sem as orações que negam a alergia ("não tenho alergia, pode seguir" fica " pode seguir"); inteira, se a negativa não é clara.

    ``told``: ele já contou uma restrição e leu o aviso, e então vale também negar que seja grave ("não é grave", "não é caso de alergia grave")."""
    text, kept, denied = str(text or ""), [], False
    trigger = rf"(?:{_TRIGGER}|celiac\w*{'|' + _GRAVE if told else ''})"
    for clause in re.findall(r"[^.,;:!?\n]+[.,;:!?\n]*", re.sub(r"(?i)\s+(?=(?:mas|porém|porem|só que|so que)\b)", ", ", text)):
        said = words(clause)
        hit = re.search(rf"{_NO}{_BETWEEN}{trigger}\b|\b{trigger} (?:nao|nenhuma?|zero)$", said)
        clear = hit and "?" not in clause and not _BUT.search(said) and (told or not re.search(_GRAVE, said))
        after = said[hit.end():] if hit else ""
        if not clear or re.search(rf"\b{trigger}\b", re.sub(rf"^(?: {_GRAVE})+", "", after)) or _ANOTHER.search(after):
            kept.append(clause)
        else:
            denied = True
    if not denied or any(_ANOTHER.search(words(re.sub(r"\?.*", "", clause))) for clause in kept if "?" not in clause):
        return text
    return "".join(kept)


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
