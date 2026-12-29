"""O que é endereço na resposta de quem a casa espera um pedaço dele: um lugar só separa.

Dois lados leem a mesma separação. A IA (``turn_veil``) não vê o que é endereço nem o que talvez seja, e vê o resto da fala como ele
escreveu. A sacola (``turn_cart``) só grava o que é endereço: a sobra da fala nunca vira complemento.
"""
from __future__ import annotations

import re
from itertools import groupby

from shopman.storefront.concierge import observation_privacy as privacy

#: ``ADDRESS``: a loja reconhece. ``DOUBT``: pode ser. ``SAID``: é de outro assunto, e a IA lê.
ADDRESS, DOUBT, SAID = "endereço", "dúvida", ""

# Todas as expressões leem o texto dobrado: sem acento, em minúsculas, letra por letra.
_STREET = re.compile(r"(?:\be\s+)?(?:\bn[ao]\s+)?\b(?:rua|r\.|av(?:enida)?\.?|alameda|travessa|rodovia|estrada|praca|largo)\s+[^,;.!?\n]+(?:,\s*(?:n\S{0,6}\s*)?\d{1,6}[a-z]?(?![\w:/-]))?")
_SURE = (_STREET,
         re.compile(r"(?:\bo\s+)?(?:\b(?:meu\s+)?cep\b\W*(?:e\s+|eh\s+)?)?(?<!\d)\d{5}-?\d{3}(?!\d|-\d)"),
         re.compile(r"(?:\be\s+)?(?:\bo\s+)?\bn(?:umero|[º°.o])?(?!\s*d[eo]\s+pedido)(?:\s*d[ae]\s+casa)?\W{0,3}(?:e\s+|eh\s+)?(?:o\s+)?\d{1,6}[a-z]?(?![\w/-])"),
         re.compile(r"(?:\be\s+(?:[oa]\s+)?)?\b(?:(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra|loja|conj(?:unto)?)\.?\s*(?:n\S{0,2}\s*)?\d+\w?|(?:bl(?:oco)?|torre|quadra)\.?\s*[a-z])\b"),
         re.compile(r"\bs/n\b|\bsem\s+(?:numero|complemento)\b"),
         re.compile(r"\b(?:no|na|ao|pro)\s+\d{1,6}[a-z]?(?![\w:/-]|\s*(?:h|horas?)\b)"))
#: O que o endereço corrido não leva junto: o dia, a hora e o pagamento que ele escreveu na mesma frase.
_ELSE = re.compile(r"[\s,]+(?:(?:para\s+|pra\s+)?(?:hoje|(?:depois\s+de\s+)?amanha)\b|(?:as|a\s+partir\s+d\w+|pelas|por\s+volta\s+d\w+|depois\s+d\w+|antes\s+d\w+|ate)\s+(?:as\s+)?\d"
                   r"|\d{1,2}(?:h|:\d)|(?:e\s+)?(?:pag\w+\s+)?(?:n[oa]\s+|em\s+|com\s+|por\s+)?(?:pix|cartao|dinheiro|credito|debito)\b)"
                   r"|(?<=\d)[\s,]+(?:n[ao]\s+)?(?:segunda|terca|quarta|quinta|sexta|sabado|domingo)\b")
#: Palavra que só se diz de um lugar: do trecho em que ela está, o que vem com ela é endereço.
_PLACE = re.compile(r"(?:\b(?:e|eh|fica|n[ao]s?|em|[oa]s?|ao|d[aoe]s?|um|uma|meu|minha)\s+)*\b(?:casa|fundos|frente|portao|portaria|porta|condominio|cond|edificio|ed|predio|esquina|perto|proximo|lado|atras|bairro|"
                    r"jardim|jd|vila|parque|pq|residencial|chacara|sitio|galpao|terreo|andar|cobertura|sobrado|kitnet|interfone|campainha|referencia|centro|zona|apto|apt|apartamento|bloco|torre|quadra|lote)\b.*", re.S)
_TIME = re.compile(r"\b(?:as|a\s+partir\s+d\w+|pelas|por\s+volta\s+d\w+|depois\s+d\w+|antes\s+d\w+|ate)\s+(?:as\s+)?\d{1,2}(?:\s*(?:h(?:oras?)?|:)\s*(?:\d{2})?)?\b|\b\d{1,2}\s*(?:h(?:oras?)?|:)\s*(?:\d{2})?\b"
                   r"|\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b|\bdia\s+\d{1,2}\b|r\$\s*[\d.,]+|\b\d+\s+reais\b")
_NUMBER = re.compile(r"\d")
#: O separador de trechos. O ponto só separa com espaço depois.
_SEP = re.compile(r"(\s*[,;!?\n]\s*|\.(?:\s+|$)|\s+(?:e|mas)\s+(?!meia\b))")
#: Palavras de qualquer conversa: o trecho feito só delas não diz lugar nenhum. A que falta aqui faz o trecho ser dúvida, e a dúvida se esconde.
_TALK = frozenset("""
feira a ai agora ah ainda algum alguma alo amanha antes ao aos aqui as assim ate atendente bem boa bom cada cade certo claro com como complemento consegue conseguem consigo contigo da das de demora demorando
demorou depois desculpa desculpe deu devagar dia dias disse do dois dos duas e eh ela ele em endereco entao entendeu entendi entrega era errado escolhi esperando espero essa esse esta estava estou eu expliquei
faco falando falar falei falo faz favor fazer fica ficou foi gente ha hein hoje hora horario horas informei isso ja juntas junto la leu ler li lista mais mandei manha me mensagem mesma mesmo meu meia minha
muito na nada nao nem nice ninguem no noite nos nossa novamente novo num numero o obrigada obrigado oi ok ola opa opcao ops os ou outra outro para pela pelo pessoa pois por porque posso pq pra
preciso primeira primeiro problema pronto prontos qual qualquer quando quantas quantos quanto que quer quero quinta quarta repete repeti repetindo repeti resposta responde responder respondi robo sabado sao se segunda
sem sera seria sexta sim so sobre sou ta tah tambem tanto tao tarde taxa tem tenho terca terceira terceiro tinha to toda todo tudo ultima ultimo um uma valor vc vcs ver vez vezes viu voce voces vou horrivel absurdo pessimo
paciencia te teu tua nesse nessa neste nesta desse dessa liga ligar avisa avisar avise fone telefone celular whats zap whatsapp chegar chega chegou perguntou pergunta perguntando sistema chato chata lerdo lerda serio senhora deus caramba
paciencia dificil complicado cansei meio domingo faltou falta faltando
loja mas ne fico pode beleza partir aguardo pedido pao paes vai alergia confirma confirmar confirmado ovo ovos leite total equipe coisa mim otimo leva levar levo vem receber umas dar cedo kkk real passo registrar registra
sabe pago pagar pagando paguei pagamento paga pro reais dela dele encomenda aquele resto fala melhor fazem certinho passa si queijo quente cliente deixar deixa espera esperar ontem anota continua congelar pena aceito aceita
verdade ser lanche precisa documento cupom recheio falou nota sacola quem medo ano calma feito disso olha ter acerto valendo desconto descontinho cafe fiz vale fechou fechar perfeito embalado tentei tiver alguem saco atrasar dizer sai
acabou pouco semana passada forma garantir logo vi receita promocao pedi ficam tranquilo pensando tbm algo app lugar aviso puder passar embalagem disponiveis disponivel acho muda mudar trocar troca cancelar troco ligou vieram veio
""".split())


#: O verbo que liga o endereço ao resto da fala.
_IS = re.compile(r"^\s*(?:é|eh|fica|seria|será)\s+(?:[oa]\s+)?", re.I)


def fold(text: str) -> str:
    from .turn_veil import _fold

    return _fold(text)


def _cut(text: str, read: str, start: int, end: int, words: int = 2) -> tuple[int, int]:
    """O trecho reconhecido, sem o "e" que o liga ao de antes, nem o dia, a hora e o pagamento que vêm depois. As primeiras palavras (o tipo e o nome) ficam."""
    start += 2 * text[start:start + 2].lower().startswith("e ")
    first = re.compile(rf"\s*\S+(?:\s+\S+){{{words - 1}}}").match(read, start)
    other = _ELSE.search(read, min(first.end(), end)) if first else None
    return start, min(end, other.start()) if other else end


def _loose(text: str, products: frozenset[str], listed: int) -> list[tuple[str, str]]:
    """Um trecho entre separadores, sem endereço corrido: o lugar que ele nomeia, o que talvez nomeie, e o que é de outro assunto."""
    from . import effect_site

    read = fold(text)
    around = lambda part: _loose(part, products, listed) if re.search(r"\w", part) else [(part, SAID)]  # noqa: E731
    if place := _PLACE.search(read):
        start, end = _cut(text, read, *place.span(), words=1)
        return [*around(text[:start]), (text[start:end], ADDRESS), *around(text[end:])]
    known = lambda word: word in _TALK or word in products or word.rstrip("s") in products  # noqa: E731
    left = _TIME.sub(" ", read)
    if re.fullmatch(r"\W*\d{1,2}\W*", left) and left == read and 0 < int(re.sub(r"\D", "", left)) <= listed:
        return [(text, SAID)]  # a opção da lista que a casa acabou de mostrar
    other = effect_site._other_clause(text, products)
    if other:  # "manda na pernambuco": o que vem depois de "na" e a casa não conhece pode ser o lugar; e "não, 12", o número da casa
        asks = effect_site._OTHER_CUE.search(read) or any(known(word) and word not in _TALK for word in re.findall(r"\w+", read))
        for lead in re.finditer(r"\b(?:n[ao]s?|em)\s+([^\W\d]\w*)" if asks else r"\b(?:n[ao]s?|em)\s+([^\W\d]\w*)|\d+[a-z]?\b", _TIME.sub(lambda m: "." * len(m[0]), read)):
            if not lead[1] or not known(lead[1]) and not effect_site._other_clause(lead[0], products):
                start, end = _cut(text, read, *((lead.start(), len(text)) if lead[1] else lead.span()))
                return [*around(text[:start]), (text[start:end], DOUBT), *around(text[end:])]
        return [(text, SAID)]
    if not _NUMBER.search(left) and all(known(word) for word in re.findall(r"\w+", left)):
        return [(text, SAID)]
    return [(text, DOUBT)]


def pieces(text: str, listed: int = 0) -> list[tuple[str, str]]:
    """A fala inteira em trechos, na ordem, cada um com o que é; juntos, são a fala letra por letra.

    ``listed``: quantas opções a última mensagem da casa trazia numeradas; o número solto que cabe nela é a escolha dele, e não a casa.
    """
    from shopman.shop import telemetry_redaction as telemetry

    from . import effect_site

    text, products = str(text or ""), effect_site._product_words()
    read = fold(text)
    contact = [m.span() for form in (*(form for category, form, _ in privacy._DOMAIN_PATTERNS if category == "phone"), telemetry._EMAIL_RE, telemetry._DOCUMENT_RE, telemetry._PHONE_RE, privacy._URL_RE)
               for m in form.finditer(text) if not re.search(r"(?<!\d)\d{5}-\d{3}(?!\d)|^\D*\d{8}\D*$", m[0])]  # a redação cuida deles; o CEP é do endereço
    found = [m.span() for form in _SURE for m in form.finditer(read)]
    found += [m.span() for category, form, _ in privacy._DOMAIN_PATTERNS if category == "address" for m in form.finditer(text)]
    sure = []
    for start, end in (_cut(text, read, *span) for span in found):  # "rua das flores e qual a taxa?": o "e" que abre outro assunto fecha a rua
        ends = (m.start() for m in re.finditer(r"\s+(?:e|mas)\s+", read[:end]) if m.start() > start and not any(what for _, what in _loose(re.split(r"(?i)\s(?:e|mas)\s", text[m.end():end])[0], products, listed)))
        sure.append((start, next(ends, end)))
    letters: list[str | None] = [None] * len(text)  # de cada letra: o que é; ``None``, ainda não se sabe
    for spans, what in ((sure, ADDRESS), (contact, SAID)):
        for start, end in spans:
            letters[start:end] = [what] * (end - start)
    out: list[tuple[str, str]] = []
    for what, run in groupby(range(len(text)), letters.__getitem__):
        at = list(run)
        part = text[at[0]:at[-1] + 1]
        if what is not None:
            out.append((part, what))
            continue
        for piece in filter(None, _SEP.split(part)):
            out += _loose(piece, products, listed) if re.search(r"\w", piece) and not _SEP.fullmatch(piece) else [(piece, SAID)]
    return _joined(out)


def _joined(found: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Entre dois trechos escondidos, o separador some com eles; e o espaço das pontas fica de fora."""
    bare = lambda piece: not re.search(r"\w", piece) or _SEP.fullmatch(piece)  # noqa: E731
    out: list[tuple[str, str]] = []
    for n, (piece, what) in enumerate(found):
        if what == SAID and bare(piece) and out and out[-1][1]:
            after = next((w for p, w in found[n + 1:] if w or not bare(p)), SAID)
            what = out[-1][1] if after else SAID
        out.append((piece, what))
    return out


def shown(text: str, mark: str, listed: int = 0) -> tuple[str, bool]:
    """A fala como a IA a lê, com ``mark`` em cada trecho escondido, e se algum deles é dúvida no meio de outra coisa."""
    found, out = pieces(text, listed), ""
    for n, (piece, what) in enumerate(found):
        if not what:
            out += piece
        elif not n or not found[n - 1][1]:
            out += re.match(r"\s*", piece)[0] + mark
        if what and (n + 1 == len(found) or not found[n + 1][1]):
            out += re.search(r"\s*$", piece)[0]
    return out, any(what == DOUBT for _, what in found) and _talks(found)


def _talks(found: list[tuple[str, str]]) -> bool:
    return any(what == SAID and re.search(r"\w", piece) and not _SEP.fullmatch(piece) for piece, what in found)


def told(text: str, doubt: bool | None = None) -> str:
    """O endereço que ele escreveu, sem o resto. ``doubt``: se o trecho em dúvida entra; sem dizer, só quando a fala inteira é a resposta."""
    found = pieces(text)
    kept = (ADDRESS, DOUBT) if doubt or doubt is None and not _talks(found) else (ADDRESS,)
    out, last = "", None
    for n, (piece, what) in enumerate(found):
        if what in kept and re.search(r"\w", piece) or what and out and last == n - 1:
            opens = not out or last != n - 1  # "o complemento é apto 12": o verbo que apresenta o endereço não é dele
            out += (", " if out and opens else "") + (_IS.sub("", piece) if opens else piece)
            last = n
    return " ".join(re.sub(r"(?<=\w)\s*\n\s*", ", ", out.strip()).split()).strip(" ,;")


_NOUN = r"(?:ap(?:to?|artamento)?|bl(?:oco)?|sala|casa|torre|lote|quadra|qd|loja|conj(?:unto)?|box|vila|fundos)"
#: O complemento que se reconhece: o que tem número ou letra ("apto 12", "bloco b", "3º andar"), e o lugar dito pelo nome ("portão azul", "perto da igreja").
_UNIT = re.compile(rf"\b{_NOUN}\.?\s*(?:n\S{{0,2}}\s*)?\d+\s?[a-z]?\b|\b(?:bl(?:oco)?|torre|quadra|casa|ap(?:to)?)\.?\s*[a-z]\b|\b\d+\s?\S?\s*andar\b|\bandar\s+\d+")
_NAMED = re.compile(r"\b(?:(?:n[ao]s?|em|ao|pel[ao])\s+)?(?:casa|fundos|frente|portao|portaria|porta|condominio|cond|edificio|ed|predio|esquina|perto|proximo|lado|atras|jardim|jd|vila|parque|pq|residencial|"
                    r"chacara|sitio|galpao|terreo|cobertura|sobrado|kitnet|interfone|campainha|referencia)\b|\b(?:torre|bloco)\s+(?:d[aoe]s?\s+)?(?P<name>[^\W\d_]{3,})")
_NONE = re.compile(r"\b(?:sem|nao tem|nao ha|nenhum)\s+complemento\b")
_SPOKEN = re.compile(r"\b(?:\w+[zh]?entos|\w+enta|trinta|vinte|cem|cento|mil|dez|onze|doze|treze|quatorze|quinze|dezess\w+|dezoito|dezenove)\b")
_GLUE = frozenset("a o as os e de da do das dos na no nas nos em com ao aos um uma".split())


def complement(text: str, place: dict, whole: bool = False) -> str:
    """O que o texto traz além da rua, do número, do bairro, da cidade e do CEP de ``place``, e só o que se reconhece como complemento, como ele escreveu.

    ``whole``: a casa perguntou o complemento e a fala é só a resposta; aí vale também o nome que ela não conhece ("Itália"), menos número por extenso."""
    if _NONE.search(fold(text)):
        return "sem complemento"
    known = {word for part in ("route", "street_number", "neighborhood", "city", "state_code", "postal_code") for word in re.findall(r"\w+", fold(str(place.get(part) or "")))} | {"bairro", "cep", "numero"}
    kept, last = "", ""
    seen: set[str] = set()
    for piece in re.split(r"(\s*[,;!?\n]\s*|\.(?:\s+|$)|\s+[-–/]\s+|\s+(?:e|mas)\s+(?!meia\b))", str(text or "")):
        read = fold(piece)
        if not re.search(r"\w", read) or _SEP.fullmatch(piece):
            last = piece
            continue
        part = _recognized(piece, read, known) or (piece.strip() if re.fullmatch(r"\W*\d{1,6}[a-z]?\W*", read) and piece.strip() == str(text).strip() else "")
        if whole and not part and not _SPOKEN.search(read) and set(re.findall(r"\w+", read)) - known - _GLUE - _TALK:
            part = piece.strip()
        if part and fold(part) not in seen:
            seen.add(fold(part))
            kept += (last if kept and last else ", " if kept else "") + part
            last = ""
        else:
            last = ""
    return kept.strip(" ,;-")


def only_doubt(text: str) -> bool:
    """A fala é só um nome que a casa não conhece ("Itália"): nenhum endereço que se reconheça, e nenhum outro assunto."""
    found = [what for piece, what in pieces(text) if re.search(r"\w", piece)]
    return bool(found) and set(found) == {DOUBT}


def _recognized(piece: str, read: str, known: set[str]) -> str:
    """O trecho do primeiro sinal de complemento em diante, sem a conversa nem o bairro que vêm atrás dele."""
    if not set(re.findall(r"\w+", read)) - known - _GLUE:
        return ""
    units, names = list(_UNIT.finditer(read)), [m for m in _NAMED.finditer(read) if (m["name"] or "") not in _TALK]
    if not units and not names:
        return ""
    start, end = min(m.start() for m in units + names), max(m.end() for m in units + names)
    tail = [(m.start(), m.end(), m[0]) for m in re.finditer(r"\w+", read) if m.start() >= end]
    talk = [at for at, _, word in tail if word in _TALK - _GLUE]
    if any(m.end() == end for m in units):  # depois do número do apartamento, o que é conversa ou é o bairro não entra
        while tail and tail[-1][2] in known | _GLUE:
            tail.pop()
        return piece[start:tail[-1][1] if tail and not talk else end]
    return piece[start:talk[0] if len(talk) > 1 else len(piece)].strip()
