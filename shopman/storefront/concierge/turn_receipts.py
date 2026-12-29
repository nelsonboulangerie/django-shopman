"""O recibo de cada ação: o que a IA pode dizer que fez, só depois de feito e só nesta fala. A regra é uma tabela só (``GIVES``).

O texto diz que algo foi feito de três jeitos: quem fez ("coloquei"), quem vai fazer ("vou colocar") e a coisa feita ("está anotado"). Os dois
primeiros só saem com o recibo da ação. O terceiro também vale para o que a tela mostra (a sacola que já havia, o pedido registrado), menos o que é
da equipe: aviso antigo, ou que falhou, não é recibo. O que esta lista de verbos não alcança, a conferência por sentido lê depois.

O que a frase diz do estado confere-se com o estado, e não com a ação nem com o que o cliente disse: o que está na sacola ou no total (item e quantos,
taxa, cupom, desconto) e quanto há de um item. "O total já inclui a taxa" é verdade se a taxa está nele, feita agora ou não, e mentira se não está.
"""
from __future__ import annotations

import re
from collections.abc import Callable

from .house_rules import fold

PUT, TOOK, WHEN, PAID, NOTED, CUT, ORDER, CANCEL, LINK, TEAM, TAX, WHERE, UNIT = (
    "pôs na sacola", "tirou", "entrega ou retirada", "pagamento", "observação", "desconto", "pedido registrado", "cancelamento", "link", "equipe", "documento da nota", "endereço", "complemento")

#: Cada ação e o que ela permite dizer. Ação fora daqui (ver, perguntar, mostrar) não dá recibo de nada.
GIVES: dict[str, frozenset[str]] = {name: frozenset(receipts) for name, receipts in {
    "set_item": {PUT, TOOK, WHEN}, "bring_site_cart": {PUT}, "repeat_order": {PUT}, "receive": {WHEN}, "pay": {PAID}, "note": {NOTED, TOOK}, "tax_id": {TAX},
    "allergy": {NOTED}, "discount": {CUT}, "place_order": {ORDER, PUT, LINK}, "cancel_order": {CANCEL}, "confirm_change": {PUT, TOOK, WHEN, WHERE, UNIT},
    "pay_order": {PAID, LINK}, "send_link": {LINK}, "ask_team": {TEAM}, "call_person": {TEAM}}.items()}
EVERY = frozenset().union(*GIVES.values())
#: O que a sacola aberta, ou o pedido dela, já mostra.
OF_THE_CART = frozenset({PUT, WHEN, PAID, NOTED, TAX})


def given(name: str, args: dict, outcome) -> frozenset[str]:
    """O que esta ação deixa dizer, pelo que ela de fato fez."""
    receipts = GIVES.get(name, frozenset()) if outcome.ok else frozenset()
    if name == "set_item":
        receipts -= (set() if args.get("quantity") else {PUT}) | (set() if args.get("day") else {WHEN})
    return receipts | ({TEAM} if outcome.handoff else set())


#: O que se diz que foi feito, pela palavra que vem com o verbo.
_THINGS = (
    (TAX, r"cpf|cnpj|documento|nota"), (NOTED, r"observac\w+|recado|restric\w+|alergi\w+"), (WHEN, r"horario|dia|data|entrega|retirada|\d{1,2}h(?:\d\d)?|amanha"),
    (WHERE, r"endereco|rua|bairro|cep"), (UNIT, r"complemento"), (PAID, r"pagamento|pix|cartao"), (TEAM, r"pergunta|duvida|reclamac\w+|queixa"), (CUT, r"desconto|cupom"), (ORDER, r"pedido|encomenda|compra"),
    (PUT, r"\d+|dois|duas|tres|quatro|itens?|sacola|carrinho"))
_THING = re.compile("|".join(rf"(?P<t{n}>\b(?:{words})\b)" for n, (_, words) in enumerate(_THINGS)))
_SMALL = r"\W*(?:(?:o|a|os|as|seus?|suas?|ess[ea]|est[ea]|uma?|n[oa]|para|pra|como|ja|aqui|tambem)\W+)*"
_WHO = r"\b(?:equipe|gerente|atendente|atendimento|responsavel|alguem|pessoal|time|cozinha|padeir\w+|colegas?|uma pessoa|dono)\b"

_PUT = r"coloc|coloqu|adicion|acrescent|inclu|bot|separ|reserv|garant|guard|junt"
_TAKE = r"tir|retir|remov|exclu|apag|apagu|zer|esvazi"
_CHANGE = r"anot|mud|alter|troc|troqu|atualiz|ajust|corrig|corrij|marc|marqu|remarc|remarqu|agend|reagend|deix|aument|diminu|reduz|dobr"
_CLOSE = r"registr|confirm|fech|finaliz|conclu"
_TELL = r"pergunt|repass|encaminh|acion|notific"


def _did(stems: str, more: str = "") -> re.Pattern:
    """Quem fez ou vai fazer: "coloquei", "colocarei", "vou colocar", "acabei de colocar"."""
    return re.compile(rf"(?<!\bnao )\b(?:(?:{stems})(?:ei|i|[aei]rei|[aei]remos)|(?:vou|vamos|acabei\s+de|acabamos\s+de|estou|estamos)\s+(?:\w+\s+){{0,2}}"
                      rf"(?:{stems})(?:[aei]r|[aei]ndo){more and '|' + more})\b")


def _done(stems: str) -> re.Pattern:
    """A coisa feita: "foi colocado", "já está anotado", "Anotado", "pedido registrado"; e "anotamos", que tanto é o feito quanto o que a casa faz."""
    return re.compile(rf"(?:(?<!\bnao )\b(?:foi|foram|esta|estao|ta|ficou|ficaram|ja|tudo)\s+(?:\w+\s+){{0,2}}|^\W*"
                      rf"|\b(?:itens?|sacola|horario|entrega|retirada|observacao|pedido|encomenda|compra|taxa|cupom|desconto)\s+(?:\S*\d\S*\s+)?)(?:{stems})[ai]d[oa]s?\b"
                      rf"|(?<!\bnao )(?<!\be )(?<!\bque )\b(?:{stems})[ai]mos\b(?!\s+se\b)")


_ACTS = ((_did(_PUT, r"pus|pusemos|trouxe"), "put"), (_did(_TAKE), "take"), (_did(_CHANGE, "fiz"), "change"), (_did(_CLOSE), "close"),
         (_did("cancel"), "cancel"), (_did("aplic|apliqu|arredond"), "cut"))
_STATES = ((_done(_PUT), "put"), (re.compile(r"(?<!\bnao )\b(?:esta|estao|ta|tao|ficou|ficaram|tem|temos)\b[^,:]*\bna\s+(?:sua\s+)?sacola\b"), "put"),
            (_done(_TAKE.replace("retir|", "")), "take"), (_done(_CHANGE), "change"), (_done(_CLOSE + "|realiz|efetu"), "close"), (_done("cancel"), "cancel"), (_done("aplic"), "cut"))
#: Quanto há: "temos 50 baguetes", "50 baguetes disponíveis". Número que ele disse não é estoque.
_STOCK = re.compile(r"(?<!\bnao )\b(?:temos|tem|ha|restam?|sobra(?:m|ram)?|sobrou|vendemos|consigo|conseguimos)\b[^,;]*?\d[^,;]*|\d+ [^,;\d]*\bdisponive(?:l|is)\b")
#: Onde acaba o que o verbo pôs: "coloquei 4 ciabattas, mas o croissant acabou". "E 2 croissants" ainda é dele.
_CLAUSE = re.compile(r",|\b(?:mas|porem|so que|se|porque|quando)\b|\be\b(?!\s+(?:\d|uma?|dois|duas|tres|quatro)\b)")
_SENT = re.compile(r"(?<!\bnao )(?<!\bque )(?<!\bque te )\b(?:mandei|enviei|mandamos|enviamos)\b.*\b(?:link|codigo|pix|pagina)\b")
_TO_TEAM = tuple(re.compile(pattern) for pattern in (
    rf"(?<!\bnao )(?<!\bte )(?<!\blhe )\b(?:{_TELL})(?:ei|amos|arei|aremos)\b|\b(?:vou|vamos|acabei\s+de|acabamos\s+de|estou)\s+(?:\w+\s+){{0,2}}(?:{_TELL})(?:ar|ando)\b",
    rf"{_WHO}(?:\W+\w+){{0,3}}?\W+(?:recebeu|sabe|viu|leu|(?:foi|esta|ja\s+esta)\s+(?:\w+ad[oa]|ciente|sabendo|vendo|\w+ando))\b",
    r"\b(?:pergunta|duvida|recado|mensagem|reclamacao|queixa)\b.*\b(?:foi|esta|ja|chegou|seguiu)\b.*(?:\b(?:envi|encaminh|repass|pass|lev)ad[oa]\b|\b(?:com|para|a)\s+a?\s*" + _WHO + ")"))
#: Com a equipe na frase, quem fala dela no passado diz que falou com ela, seja qual for o verbo; menos os destes, que são de quem entende ou procura.
_ANY_ACT = re.compile(r"(?<!\bnao )\b(?!(?:sei|achei|encontrei|entendi|consegui|expliquei|lembrei|errei)\b)(?:\w{2,}ei|(?<!\bte )(?:avis|cham|consult|inform|fal|pass|mand|envi|lev)amos|pedi|transferi|(?:vou|vamos)\s+(?:\w+\s+){0,1}(?:falar|pedir|levar|mandar|enviar|consultar|ver))\b")


def _needs(kind: str, sentence: str, hit: re.Match) -> frozenset[str]:
    """De que recibo esta frase precisa: um destes basta."""
    after = re.sub(r"\b(?:no|ao|do|n?esse|n?este)\s+(?:seu\s+)?pedido\b", " ", sentence[hit.end():])
    straight = re.match(_SMALL + f"(?:{_THING.pattern})", after)
    near = _THING.search(after) or _THING.search(sentence[:hit.end()])
    thing = lambda found: _THINGS[int(found.lastgroup[1:])][0]  # noqa: E731
    if near and thing(near) in (WHERE, UNIT) and re.search(r"\b(?:falt|precis|qual|onde|diz|dig|mand|envi|inform|escrev)", sentence):
        return frozenset({WHEN, WHERE, UNIT})  # "entrega anotada, falta o endereço" pede o endereço, e não diz que o anotou
    if kind == "put":
        return frozenset({thing(straight) if straight else PUT})
    if kind == "take":
        return frozenset({TOOK})
    if kind == "cancel":
        return frozenset({CANCEL})
    if kind == "cut":
        return frozenset({CUT})
    if kind == "close":
        return frozenset({thing(near) if near else ORDER})
    if re.search(_WHO, sentence):
        return frozenset({thing(near), TEAM} if near else {NOTED, TEAM})
    return frozenset({thing(near)}) if near else EVERY


def unbacked(text: str, did: set[str], seen: set[str], has: Callable[[str, bool], bool | None] = lambda said, stock: None) -> list[str]:
    """O que o texto diz que se fez e não tem recibo: ``did`` é o das ações desta fala, ``seen``, o que a tela já mostra (nunca a equipe).
    ``has`` confere o trecho com o estado, que é a sacola ou o estoque; ``None``, se ele não nomeia nada dele, e aí vale o recibo."""
    wrong = []

    def true(kind: str, sentence: str, hit: re.Match, backed: set[str]) -> bool:
        there = None
        if kind in ("put", "cut"):
            there = has(_CLAUSE.split(sentence[hit.end():])[0], False)
            there = has(_CLAUSE.split(sentence[:hit.end()])[-1], False) if there is None else there
        return bool(_needs(kind, sentence, hit) & backed) if there is None else there

    for sentence in re.split(r"(?<!\d)[.!?;\n]+|[.!?;]+(?!\d)", fold(text)):
        for patterns, backed in ((_ACTS, did), (_STATES, did | seen)):
            wrong += [hit.group(0).strip() for pattern, kind in patterns for hit in pattern.finditer(sentence) if not true(kind, sentence, hit, backed)]
        acts = [hit.span() for pattern, _ in _ACTS for hit in pattern.finditer(sentence)]
        told = [hit for pattern in _TO_TEAM for hit in pattern.finditer(sentence)]
        told += [hit for hit in _ANY_ACT.finditer(sentence) if re.search(_WHO, sentence) and not any(a <= hit.start() < b for a, b in acts)]
        wrong += [hit.group(0) for hit in told if TEAM not in did]
        wrong += [hit.group(0).strip() for hit in _STOCK.finditer(sentence) if not re.search(r"\b(?:sacola|pedido|encomenda|resumo)\b", sentence) and has(hit.group(0), True) is False]
        wrong += [hit.group(0) for hit in _SENT.finditer(sentence) if LINK not in did]
    return list(dict.fromkeys(wrong))
