"""O trecho dito contra o catálogo da casa: a língua da porta de leitura (``resolve_reference``, O2).

O leitor devolve o que o cliente disse ("baguetes", "pão de campanha", "folhado de maçã"); aqui ele vira os
itens que pode ser. Quem decide qual é o motor do framework (``conversational_commerce.engine.reference``),
com a conversa, a sacola e o padrão da casa. Aqui só se lê:

- **como se ouve:** sem acento, sem plural e, de cinco letras para cima, pela chave do som ("baguete" e
  "baguette" são a mesma; "campanha" e "campagne" também);
- **o que o trecho nomeia:** os itens publicados que levam cada palavra dita, no nome ou nas palavras-chave;
- **o nome por inteiro:** o item cujo nome é o que foi dito ("pain de campagne") fica sozinho; e, entre os que
  levam a palavra, o único sem palavra a mais no nome (o Pain de Campagne diante do Campagne Redondo) é ele;
- **a descrição:** quando nome e palavras-chave não acham nada, a descrição do cadastro ("folhado de maçã" é o
  item cuja descrição diz folhado e maçã). Pedido pela descrição É o item (dono, 02/12/2026);
- **o nome quase igual** (``corrected``): cada palavra a uma letra do som ("champagne" e "campagne"), ou partida
  ("melon pan"); um item só vira sugestão ("quis dizer?"), vários seguem como a palavra certa;
- **a sugestão, sem candidato** (``suggestion``): o nome quase igual ou, se nada se parece, UM item da mesma
  espécie (a primeira palavra dita: "folhado de banana" e o folhado da casa; "pão de queijo", espécie genérica,
  nenhum). Só se sugere; quem pergunta é o motor.

Palavra aqui é língua da borda, nunca decisão de turno: nenhuma lista diz o que o cliente quis.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

#: Como se escreve → como se diz, para a chave do som.
_SOUND_RULES = (("tion", "sao"), ("cao", "sao"), ("gn", "nh"), ("ph", "f"), ("th", "t"), ("ch", "x"), ("sh", "x"),
                ("y", "i"), ("w", "v"), ("qu", "k"), ("c", "k"))
#: A palavra francesa do cardápio que o cliente diz em português: "pão de campagne" é o "Pain de Campagne".
_SPOKEN_AS = {"pain": "pao"}
#: O fim que o singular e o plural irregular dividem depois de cair o "s", já sem acento. Vale para as duas formas,
#: então nenhuma se perde da outra: "pãe" e "mãe" acabam igual a "pão" e "mão", "integrai" é "integral", "francese"
#: é "france" (o "francês" sem o "s"), "noze" é "noz".
_ENDINGS = (("oe", "ao"), ("ae", "ao"), ("ai", "al"), ("ei", "el"), ("oi", "ol"), ("ese", "e"), ("ze", "z"))
#: Quantidade não tem singular: "seis" não é "sel", "mais" não é "mal".
_COUNTS = frozenset({"mais", "dois", "seis", "tres", "demais"})
#: A palavra que diz o gênero, não o item: no nome, não faz do item uma variante ("campagne" é o Pain de
#: Campagne, não o Campagne Redondo).
_GENERIC = frozenset({"pao"})
#: Palavras de ligação de três letras ou mais (as de duas, como "de" e "da", já não contam).
_LINKS = frozenset({"com"})
#: A marca do catálogo com o nome curto que o item é por padrão ("baguete" sozinha é a Tradition; dono,
#: 30/11/2026), gravada pelo ``concierge_keywords --write`` a partir da proposta aprovada.
DEFAULT_FOR_KEY = "concierge_default_for"


def fold(text: str) -> str:
    normalized = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(char for char in normalized if not unicodedata.combining(char))


def heard(word: str) -> str:
    """A palavra como se ouve: sem o plural e, de cinco letras para cima, pela chave do som. Palavra curta fica no
    radical: no som, "pão" e "pá" seriam uma só."""
    stem = word[:-1] if len(word) > 3 and word.endswith("s") else word
    stem = _SPOKEN_AS.get(stem, stem)
    for ending, shared in _ENDINGS:
        if len(stem) >= 3 and word not in _COUNTS and stem.endswith(ending):
            stem = stem[:-len(ending)] + shared
            break
    if len(stem) < 5:
        return stem
    key = stem
    for written, spoken in _SOUND_RULES:
        key = key.replace(written, spoken)
    key = re.sub(r"(.)\1+", r"\1", key)
    key = re.sub(r"s$", "", key)
    return re.sub(r"[eao]$", "", key)


def terms(text: str) -> tuple[str, ...]:
    """As palavras que distinguem, como se ouvem, na ordem em que vieram."""
    found = (heard(word) for word in re.findall(r"[a-z0-9]+", fold(text))
             if len(word) >= 3 and not word.isdigit() and word not in _LINKS)
    return tuple(dict.fromkeys(found))


def mention_key(text: str) -> str:
    """O trecho na forma em que a casa guarda o padrão dela (``ReferenceReading.key``)."""
    return " ".join(terms(text))


@dataclass(frozen=True, slots=True)
class Entry:
    ref: str
    name: str
    keywords: tuple[str, ...] = ()
    description: str = ""
    #: À venda agora (publicado e vendável). O oculto ou pausado da casa segue sendo o item (o cliente fala dele, e
    #: ouve "não está disponível agora"), mas nunca é a alternativa oferecida.
    offered: bool = True

    @property
    def name_terms(self) -> frozenset[str]:
        return frozenset(terms(self.name))

    @property
    def all_terms(self) -> frozenset[str]:
        return self.name_terms | frozenset(term for keyword in self.keywords for term in terms(keyword))

    @property
    def described_terms(self) -> frozenset[str]:
        return self.all_terms | frozenset(terms(self.description))


def _narrowed(said: frozenset[str], found: list[Entry]) -> tuple[str, ...]:
    """Entre os achados, o nome dito por inteiro; senão o único sem palavra a mais no nome; senão todos."""
    exact = [entry for entry in found if entry.name_terms == said]
    if exact:
        return tuple(entry.ref for entry in exact)
    plain = [entry for entry in found if not (entry.name_terms - said - _GENERIC)]
    if len(plain) == 1:
        return (plain[0].ref,)
    return tuple(entry.ref for entry in found)


def candidates(mention: str, entries: Iterable[Entry]) -> tuple[str, ...]:
    """Os itens que o trecho nomeia (vazio: nenhum), já sem o que o nome dito por inteiro afasta. Pelo nome e pelas
    palavras-chave; sem nenhum, pela descrição do cadastro."""
    said = frozenset(terms(mention))
    if not said:
        return ()
    entries = list(entries)
    found = [entry for entry in entries if said <= entry.all_terms]
    if not found:
        found = [entry for entry in entries if said <= entry.described_terms]
    return _narrowed(said, found)


def _one_apart(said: str, known: str) -> bool:
    """Uma letra de som de diferença (troca, falta ou sobra), só em palavra de cinco letras para cima."""
    if said == known or min(len(said), len(known)) < 5 or abs(len(said) - len(known)) > 1:
        return False
    if len(said) == len(known):
        return sum(a != b for a, b in zip(said, known, strict=True)) == 1
    shorter, longer = sorted((said, known), key=len)
    return any(longer[:i] + longer[i + 1:] == shorter for i in range(len(longer)))


#: O tamanho, que vem antes da espécie e não a diz ("mini croissant" é croissant), como se ouve.
_SIZES = frozenset(heard(word) for word in ("mini", "grande", "pequeno", "pequena", "medio", "media", "meio", "meia"))


def _hearings(mention: str) -> list[tuple[str, ...]]:
    """O que foi dito e o que pode ter sido dito com uma palavra partida ou colada ("melon pan" é "melonpan")."""
    words = [word for word in re.findall(r"[a-z0-9]+", fold(mention)) if not word.isdigit() and word not in _LINKS]
    found = [terms(mention)]
    for at in range(len(words) - 1):
        found.append(terms(" ".join((*words[:at], words[at] + words[at + 1], *words[at + 2:]))))
    return [said for said in dict.fromkeys(found) if said]


def corrected(mention: str, entries: Iterable[Entry]) -> tuple[str, tuple[str, ...]] | None:
    """O trecho que o catálogo não acha, ouvido como o cliente quis dizer: ``(chave, itens)``. ``None``: nada perto.

    Cada palavra dita é a do catálogo igual ou a uma letra de som (troca, falta ou sobra), ou duas palavras são uma
    só partida. A palavra do NOME do item vale antes da que só está nas palavras-chave ("crosant" é o Croissant, não
    o "crocante" de outro pão). Só vale UMA correção: se os itens perto pedem correções diferentes, nada. Os itens
    saem pelo mesmo estreitamento do nome dito (``_narrowed``): um só é "quis dizer?"; vários são o mesmo caminho da
    palavra certa (o padrão da casa, ou "qual deles?").
    """
    entries = list(entries)
    original = frozenset(terms(mention))
    for said in _hearings(mention):
        for known_terms in (lambda entry: entry.name_terms, lambda entry: entry.all_terms):
            near: dict[str, frozenset[str]] = {}
            for entry in entries:
                heard_as = {next((known for known in known_terms(entry) if known == word or _one_apart(word, known)),
                                 None) for word in said}
                if None not in heard_as and frozenset(heard_as) != original:
                    near[entry.ref] = frozenset(heard_as)
            if len(set(near.values())) == 1:
                heard_as = next(iter(near.values()))
                found = [entry for entry in entries if heard_as <= entry.all_terms]
                return " ".join(sorted(heard_as)), _narrowed(heard_as, found)
            if near:
                return None  # correções diferentes: não se adivinha qual
    return None


def suggestion(mention: str, entries: Iterable[Entry]) -> tuple[str, str] | None:
    """Sem candidato, o que sugerir: ``("spelling", ref)`` (o nome quase igual, um item só: ``corrected``) ou
    ``("alternative", ref)`` (UM da mesma espécie). ``None``: nada parecido, e a casa só diz que não tem.

    Mesma espécie: a espécie é a PRIMEIRA palavra dita, a que diz o que a coisa é ("folhado" em "folhado de banana",
    "croissant" em "croissant de amêndoas"); o resto diz de quê. Espécie genérica ("pão de queijo") ou que nenhum
    item à venda leva no nome ou nas palavras-chave ("bolo de cenoura", "torta de limão") não tem alternativa boa,
    e nenhuma se oferece. A descrição não conta aqui: ela acha o item pedido, mas é larga demais para dizer espécie.
    """
    said = terms(mention)
    if not said:
        return None
    entries = list(entries)
    near = corrected(mention, entries)
    if near is not None and len(near[1]) == 1:
        return ("spelling", near[1][0])
    head = next((word for word in said if word not in _SIZES), None)
    if head is None or head in _GENERIC:
        return None
    kind = [entry for entry in entries if entry.offered and head in entry.all_terms]
    if not kind:
        return None
    best = min(kind, key=lambda entry: (-len(set(said) & entry.all_terms), fold(entry.name)))
    return ("alternative", best.ref)


def alike_only_in_size(item: Entry, other: Entry) -> bool:
    """``other`` se parece com ``item`` só pelo tamanho: as palavras que dividem, no nome ou nas palavras-chave, são
    todas de tamanho ("mini", "grande"). Isso não faz da geleia "mini" alternativa ao croissant mini (bateria,
    02/12). O gênero vale ("pão" por pão: o Levain no lugar do Campagne), e sem palavra em comum também não é isto:
    o Core acha pela coleção, e lá a espécie é a mesma."""
    shared = item.all_terms & other.all_terms
    return bool(shared) and not (shared - _SIZES)


def _entry(p) -> Entry:
    return Entry(ref=p.sku, name=p.name, keywords=tuple(tag.name for tag in p.keywords.all()),
                 description=" ".join(filter(None, (p.short_description, p.long_description))),
                 offered=bool(p.is_published and p.is_sellable))


def catalog_entries(refs: Iterable[str] | None = None) -> list[Entry]:
    """Os itens da casa (ativos: ocultos e pausados também, o cliente fala deles), com as palavras-chave, por nome;
    ``refs``: só esses.

    O arquivado não é da casa: o que o cliente diz dele é "não temos". O oculto ou pausado é o item, e a resposta é
    "não está disponível agora" (dono, 02/12/2026: o motivo nunca aparece ao cliente)."""
    from shopman.offerman.models import Product

    products = Product.objects.active()
    if refs is not None:
        products = products.filter(sku__in=list(refs))
    return [_entry(p) for p in products.prefetch_related("keywords").order_by("name", "sku")]


def house_defaults() -> dict[str, str]:
    """O padrão da casa por trecho, para a linha ``reference.house_defaults`` do perfil: ``{chave: SKU}``.

    Sai da marca do catálogo (``Product.metadata["concierge_default_for"]``); dois itens marcados com o mesmo nome
    curto se anulam (a casa não tem padrão, e o motor pergunta)."""
    from shopman.offerman.models import Product

    found: dict[str, str] = {}
    clash: set[str] = set()
    for sku, metadata in Product.objects.filter(is_published=True).values_list("sku", "metadata"):
        marked = metadata.get(DEFAULT_FOR_KEY) if isinstance(metadata, dict) else None
        for word in marked or ():
            key = mention_key(str(word))
            if key and found.setdefault(key, sku) != sku:
                clash.add(key)
    return {key: sku for key, sku in found.items() if key not in clash}
