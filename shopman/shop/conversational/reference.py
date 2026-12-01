"""O trecho dito contra o catálogo da casa: a língua da porta de leitura (``resolve_reference``, O2).

O leitor devolve o que o cliente disse ("baguetes", "pão de campanha", "folhado de maçã"); aqui ele vira os
itens que pode ser. Quem decide qual é o motor do framework (``conversational_commerce.engine.reference``),
com a conversa, a sacola e o padrão da casa. Aqui só se lê:

- **como se ouve:** sem acento, sem plural e, de cinco letras para cima, pela chave do som ("baguete" e
  "baguette" são a mesma; "campanha" e "campagne" também);
- **o que o trecho nomeia:** os itens publicados que levam cada palavra dita, no nome ou nas palavras-chave;
- **o nome por inteiro:** o item cujo nome é o que foi dito ("pain de campagne") fica sozinho; e, entre os que
  levam a palavra, o único sem palavra a mais no nome (o Pain de Campagne diante do Campagne Redondo) é ele.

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
    word = _SPOKEN_AS.get(word, word)
    stem = word[:-1] if len(word) > 3 and word.endswith("s") else word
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

    @property
    def name_terms(self) -> frozenset[str]:
        return frozenset(terms(self.name))

    @property
    def all_terms(self) -> frozenset[str]:
        return self.name_terms | frozenset(term for keyword in self.keywords for term in terms(keyword))


def candidates(mention: str, entries: Iterable[Entry]) -> tuple[str, ...]:
    """Os itens que o trecho nomeia (vazio: nenhum), já sem o que o nome dito por inteiro afasta."""
    said = frozenset(terms(mention))
    if not said:
        return ()
    found = [entry for entry in entries if said <= entry.all_terms]
    exact = [entry for entry in found if entry.name_terms == said]
    if exact:
        return tuple(entry.ref for entry in exact)
    plain = [entry for entry in found if not (entry.name_terms - said - _GENERIC)]
    if len(plain) == 1:
        return (plain[0].ref,)
    return tuple(entry.ref for entry in found)


def catalog_entries() -> list[Entry]:
    """Os itens publicados (vendáveis ou não: o cliente fala dos dois), com as palavras-chave, por nome."""
    from shopman.offerman.models import Product

    products = Product.objects.filter(is_published=True).prefetch_related("keywords").order_by("name", "sku")
    return [Entry(ref=p.sku, name=p.name, keywords=tuple(tag.name for tag in p.keywords.all())) for p in products]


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
