"""De qual pedido o cliente fala: um lugar só responde (#6040).

Alterar, cancelar, acrescentar e o efeito depois do "sim" perguntam aqui, e nenhum deles tem corte
próprio. A busca é sempre dentro dos pedidos do cliente da conversa, todos eles:

1. **Citou um número**: vale o pedido dele com esse número, por mais antigo que seja. Número que não
   é de pedido dele não acha nada, igual para inexistente e de outra pessoa, e nunca outro no lugar.
2. **Não citou**: vale o que está em andamento. Mais de um, pergunta qual.
3. **Nada em andamento** entre os candidatos: o mais novo, já encerrado, para dizer por que não muda.

O que conta como número (decisão do Chefe, 27/12/2026). Na dúvida, "é número": errar para "não achei"
é seguro, errar para o pedido em andamento não é.

- com hífen ("NB-261003-M63", "BIV-260813-0"): o formato do ``ORDER_REF`` do Orderman, com final livre;
- com espaço ("ifood 260919 4994"): prefixo que existe em algum pedido, seis dígitos e código com algarismo;
- sem prefixo que exista ("261003-M63", "meu pedido 261003 m63"): seis dígitos, uma letra e dois dígitos.

O código curto ("M63") cita o pedido dele que termina assim, o que está em andamento primeiro. Se não
é de pedido dele, não cita nada: pode ser número de casa ("n123").
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import reduce
from operator import or_

from django.db.models import Case, IntegerField, Q, Value, When

_HYPHENATED = re.compile(r"(?<![0-9A-Za-z])[0-9A-Za-z][0-9A-Za-z_-]{1,63}-[0-9]{6}-[0-9A-Za-z]+")
_WORD = re.compile(r"[0-9A-Za-z]+")
#: A palavra que traz os seis dígitos: sozinhos, com o prefixo colado ("NB261003"), com o código colado
#: ("261003M63") ou com os dois. Prefixo colado tem letra: telefone corrido não entra.
_DAY_WORD = re.compile(
    r"(?P<glued>(?:[0-9A-Za-z]*[A-Za-z][0-9A-Za-z]*)?)(?P<day>[0-9]{6})(?P<code>(?:[A-Za-z][0-9]{2})?)")
_CODE_WORD = re.compile(r"[A-Za-z]*[0-9][0-9A-Za-z]*")
_OFFICIAL_CODE = re.compile(r"[A-Za-z][0-9]{2}")
_SHORT_CODE = re.compile(r"[A-Za-z][0-9]{2,3}")
#: Os travessões e hífens que o teclado põe no lugar do hífen comum.
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"), "-")
#: O prefixo pode ter mais de uma palavra ("LOJA 2").
_PREFIX_WORDS = 4


@dataclass(frozen=True)
class SubjectOrder:
    """O pedido de que se fala, ou por que não há um só."""

    order: object | None = None
    #: Mais de um serve: os números, para perguntar qual.
    options: tuple[str, ...] = ()
    #: O cliente disse o número (ou a ref já veio pronta).
    cited: bool = False
    #: O pedido achado já se encerrou para o cliente.
    closed: bool = False


def own_orders(conversation):
    """Os pedidos DESTE cliente, pela identidade da conversa, o mais novo primeiro."""
    from shopman.orderman.models import Order

    from shopman.shop.services.customer_orders import customer_identity_filter

    identity = customer_identity_filter(
        customer_ref=conversation.customer_ref or None, phone=conversation.phone or None
    )
    if identity is None:
        return Order.objects.none()
    return Order.objects.filter(identity).distinct().order_by("-created_at", "-pk")


def subject_order(conversation, said: str = "", *, order_ref: str = "") -> SubjectOrder:
    """O pedido de que o cliente fala em ``said``, ou o de ``order_ref`` (inteira ou só o código), quando já se sabe.

    "Em andamento" é o do cliente (``ACTIVE_STATUSES``): o entregue que ainda espera o entregador já se
    encerrou para ele (#6028).
    """
    from shopman.shop.services.customer_orders import ACTIVE_STATUSES

    own = own_orders(conversation)
    cited = _ready(own, order_ref) if str(order_ref or "").strip() else _cited(own, said)
    candidates = own if cited is None else cited
    in_progress = list(candidates.filter(status__in=ACTIVE_STATUSES))
    if len(in_progress) > 1:
        return SubjectOrder(options=tuple(order.ref for order in in_progress), cited=cited is not None)
    if in_progress:
        return SubjectOrder(in_progress[0], cited=cited is not None)
    latest = candidates.first()
    return SubjectOrder(latest, cited=cited is not None, closed=latest is not None)


def _ready(own, order_ref: str):
    ref = str(order_ref).strip()
    exact = own.filter(ref__iexact=ref)
    return exact if exact.exists() else own.filter(ref__iendswith=f"-{ref}")


def _cited(own, said: str):
    """Os pedidos do cliente que ele citou; ``None`` quando não citou nenhum número."""
    numbers, codes = _numbers(said)
    short = _any(Q(ref__iendswith=f"-{code}") for code in codes)
    if numbers is None:
        return own.filter(short) if short is not None and own.filter(short).exists() else None
    found = own.filter(numbers)
    return own.filter(numbers | short) if short is not None and found.exists() else found


def _any(filters) -> Q | None:
    every = list(filters)
    return reduce(or_, every) if every else None


def _numbers(said: str) -> tuple[Q | None, set[str]]:
    """Os números completos ditos, como filtro (``None`` sem nenhum), e os códigos curtos que sobram."""
    text = str(said or "").translate(_DASHES)
    filters = [Q(ref__iexact=ref) for ref in _HYPHENATED.findall(text)]
    loose: list[tuple[str, str, tuple[str, ...]]] = []
    codes: set[str] = set()
    for segment in _HYPHENATED.split(text):
        words = _WORD.findall(segment)
        taken = set()
        for index, word in enumerate(words):
            day = _DAY_WORD.fullmatch(word)
            if day is None:
                continue
            following = words[index + 1] if index + 1 < len(words) else ""
            code = day["code"] or (following if _CODE_WORD.fullmatch(following) else "")
            if code:
                loose.append((day["day"], code, _prefixes(words[:index], day["glued"])))
                # O fim de um número não é um código curto à parte.
                taken |= set() if day["code"] else {index + 1}
        codes |= {word.upper() for index, word in enumerate(words)
                  if index not in taken and _SHORT_CODE.fullmatch(word)}
    known = _known_prefixes({prefix for _day, _code, prefixes in loose for prefix in prefixes})
    for day, code, prefixes in loose:
        spoken = [prefix for prefix in prefixes if prefix in known]
        filters += [Q(ref__iregex=rf"^{prefix}[-_]+{day}-{code}$") for prefix in spoken]
        if not spoken and _OFFICIAL_CODE.fullmatch(code):
            # A palavra antes da data não é prefixo de pedido nenhum ("meu pedido 261003 M63").
            filters.append(Q(ref__iendswith=f"-{day}-{code}"))
    return _any(filters), codes


def _prefixes(before: list[str], glued: str) -> tuple[str, ...]:
    """Os prefixos possíveis de um número sem hífen: a palavra colada e as que vêm antes, como padrão."""
    tail = [glued] if glued else []
    longest = min(_PREFIX_WORDS - len(tail), len(before))
    options = [[*before[len(before) - size:], *tail] for size in range(longest + 1)]
    return tuple("[-_]+".join(option).upper() for option in options if option)


def _known_prefixes(prefixes: set[str]) -> set[str]:
    """Os prefixos que existem em algum pedido gravado, de quem for: uma consulta só, e nenhuma sem candidato."""
    from shopman.orderman.models import Order

    if not prefixes:
        return set()
    ordered = sorted(prefixes)
    whens = [When(ref__iregex=rf"^{prefix}[-_]+[0-9]{{6}}-", then=Value(index))
             for index, prefix in enumerate(ordered)]
    rows = (Order.objects.annotate(prefix_index=Case(*whens, default=Value(-1), output_field=IntegerField()))
            .exclude(prefix_index=-1).order_by().values_list("prefix_index", flat=True).distinct())
    return {ordered[index] for index in rows}
