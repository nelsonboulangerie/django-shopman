"""O leitor local da Nice: a queda quando o modelo cai e o portão do Jev (sem modelo de texto).

Veio do caminho antigo (``intents``, apagado no corte O7, D-045). Aqui mora só o que o motor do
framework usa: a leitura local das partes (``local_acts``, a queda quando a IA da rota não responde,
regra 2 da reconstrução), o portão do Jev (``gate``) e a autoridade de sacola da conversa."""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

GREET, THANKS = "greet", "thanks"


PRODUCT, ORDER, HOURS, HOUSE, STATUS = "product_question", "order", "hours_delivery", "house_info", "order_status"


ALLERGY, NEGOTIATION = "allergy", "negotiation"


COMPLAINT, CANCEL, HUMAN, SPECIAL = "complaint", "cancel_order", "human", "special_order"


JOB, PARTNERSHIP, SUPPLIER = "job", "partnership", "supplier_offer"


UNKNOWN = "unknown"


#: (ato, descrição para a leitura). A ordem é a do prompt.
ACTS = (
    (GREET, "cumprimento (bom dia, oi, tudo bem?)"),
    (THANKS, "agradecimento ou despedida"),
    (PRODUCT, "pergunta sobre produto: se tem, preço, sabor, tamanho, o que tem hoje, cardápio"),
    (ORDER, "quer comprar, reservar, separar ou mudar quantidade de um produto"),
    (HOURS, "horário de funcionamento, endereço, retirada, entrega, taxa ou prazo de entrega"),
    (HOUSE, "como funciona a casa: formas de pagamento, pet, mesa, estacionamento, wi-fi, se dá para pedir por aqui"),
    (STATUS, "pergunta sobre um pedido já feito: se saiu, se está pronto, quanto falta pagar"),
    (ALLERGY, "alergia, intolerância ou ingrediente que é alérgeno (glúten, lactose, castanha...)"),
    (NEGOTIATION, "pede desconto, tirar taxa, preço especial ou exceção"),
    (COMPLAINT, "reclamação sobre produto, pedido, atraso, cobrança ou atendimento; pagamento que não funcionou"),
    (CANCEL, "quer cancelar um pedido já feito"),
    (HUMAN, "pede para falar com uma pessoa, atendente ou gerente"),
    (SPECIAL, "encomenda grande, personalizada ou para evento"),
    (JOB, "vaga de emprego ou currículo"),
    (PARTNERSHIP, "parceria, divulgação, imprensa"),
    (SUPPLIER, "fornecedor oferecendo produto ou serviço"),
    (UNKNOWN, "parte que não se encaixa em nenhuma das outras"),
)


ACT_NAMES = tuple(name for name, _ in ACTS)


COURTESY = frozenset({GREET, THANKS})


#: A equipe conduz; com uma destas no turno, nada muda a sacola (decisão do dono).
TEAM_ACTS = frozenset({COMPLAINT, CANCEL, HUMAN, SPECIAL})


OTHER_DESK_ACTS = frozenset({JOB, PARTNERSHIP, SUPPLIER})


#: As 12 intenções da triagem que são também atos (o mesmo nome).
TRIAGE_INTENT_ACTS = frozenset({PRODUCT, ORDER, HOURS, HOUSE, STATUS, ALLERGY, COMPLAINT, HUMAN, SPECIAL,
                                JOB, PARTNERSHIP, SUPPLIER})


#: Duas intenções do Jev que andam juntas na MESMA parte ("tem croissant?" dispara as duas).
COMPATIBLE = frozenset({frozenset({PRODUCT, ORDER})})


#: Jev: a partir de quanto ele "tem certeza" de uma intenção sozinha, e a pergunta extra.
JEV_CERTAIN = 0.8


JEV_PRESENT = 0.5


MULTIPLE_PARTS = "multiple_parts"


#: A confiança do Jev na escolha da intenção (``choice.confidence``), junto das notas.
JEV_CONFIDENCE = "jev_confidence"


MULTIPLE_PARTS_DESCRIPTION = (
    "duas ou mais coisas diferentes, por exemplo uma pergunta e um pedido, ou perguntas sobre assuntos "
    "diferentes (cumprimento e agradecimento não contam)"
)


MAX_ACTS = 6


def _fold(text: str) -> str:
    return "".join(
        char for char in unicodedata.normalize("NFKD", str(text or "").casefold())
        if not unicodedata.combining(char)
    )


@dataclass
class Act:
    act: str
    span: str = ""
    product: str = ""
    qty: int = 0

    @property
    def is_team(self) -> bool:
        return self.act in TEAM_ACTS or self.act in OTHER_DESK_ACTS

    def as_dict(self) -> dict:
        return asdict(self)


#: Onde uma fala se divide em partes: fim de pergunta, quebra de linha, ponto, ";" e o
#: "e" que abre outra pergunta ("..., e vocês abrem domingo?").
_NEXT_PART = (
    r"(?:voces?|vcs?|qual|quais|quanto|quantos|que\s+horas|ate\s+que|aceita\w*|entrega\w*|abre\w*|fecha\w*|"
    r"tira|cancela\w*|da\s+pra|da\s+para)"
)


_SPLIT_RE = re.compile(
    r"[?\n;]+|(?<=[.!])\s+"
    r"|,?\s+(?:e|mas|ah|alias|tambem)\s+(?=(?:o|a|os|as|tem|teria|meu|minha|quero|queria|pode|"
    + _NEXT_PART[3:-1] + r")\b)"
    r"|,\s*(?=" + _NEXT_PART + r"\b)"
    r"|,?\s+mas\s+antes\b:?|:\s+(?=(?:voces?|vcs?|qual|quanto|que\s+horas|tem|quero)\b)",
)


def split_local(text: str) -> list[tuple[str, str]]:
    """[(trecho, intenção da regra local)], sem os trechos que são só cortesia.

    A intenção vem da regra local (``triage.classify_rules``); trecho que ela não
    reconhece fica com ``unknown``.
    """
    from .small_talk import small_talk_kind
    from .triage import classify_rules

    folded = _fold(text)
    pieces = [piece.strip(" ,.!-") for piece in _SPLIT_RE.split(folded)]
    found = []
    for piece in pieces:
        if not piece or small_talk_kind(piece):
            continue
        intent, source = classify_rules(piece)
        found.append((piece, intent if source != "default" else UNKNOWN))
    return found


def local_acts(text: str) -> list[Act]:
    """Os atos pela divisão local: o caminho sem modelo, e a queda segura da leitura."""
    from .small_talk import opening_salutation, small_talk_kind

    acts: list[Act] = []
    if opening_salutation(text) or re.match(r"^\s*(?:oi+|ola+|opa)\b", _fold(text)):
        acts.append(Act(GREET, span=""))
    for piece, intent in split_local(text):
        acts.append(_act_for_text(piece, intent))
    if not [act for act in acts if act.act not in COURTESY] and small_talk_kind(text) not in ("", "greeting"):
        acts.append(Act(THANKS))
    return acts[:MAX_ACTS]


#: "Tira a taxa", "sem a taxa de serviço": pedido de exceção (R7), dito sem a palavra desconto.
_WAIVE_FEE_RE = r"\b(?:tira\w*|tirar|sem|isenta\w*|retira\w*|dispensa\w*)\s+(?:a\s+|essa\s+)?(?:taxa|frete)\b"


_ORDER_VERB_RE = (
    r"\b(?:quero|queria|gostaria de|vou querer|pedir|encomendar|reservar|reserva|separar|separa|guardar|"
    r"me (?:ve|manda|separa)|sao \d+|serao \d+)\b"
)


#: "Dois pães italianos pra pegar à tarde", "mais 4 croissant": a quantidade abre a fala e um nome a
#: segue. É pedido, mesmo sem o verbo. Fica fora o que conta outra coisa (hora, dia, gente, dinheiro) e o
#: "uma dúvida" de quem vai perguntar.
_QTY_LEAD_RE = (
    r"^(?:(?:e\s+)?mais\s+|e\s+)?(?:\d{1,4}|um|uma|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|doze|meia duzia|uma duzia)\s+"
    r"(?!(?:h|hs|hr|hrs|horas?|minutos?|min|dias?|semanas?|vez|vezes|pessoas?|reais|real|r\$|duvida\w*|"
    r"pergunta\w*|questao|questoes|coisa\w*|informac\w*|momento|segundo|minutinho)\b)[a-z]"
)


def _act_for_text(piece: str, intent: str) -> Act:
    from .house_rules import asks_negotiation

    if asks_negotiation(piece) or re.search(_WAIVE_FEE_RE, piece):
        return Act(NEGOTIATION, span=piece)
    if re.search(r"\bcancel\w*\b", piece) and intent in {ORDER, UNKNOWN, STATUS}:
        return Act(CANCEL, span=piece)
    if intent in {HOURS, UNKNOWN} and re.search(_ORDER_VERB_RE, piece):
        # "quero 2 italianos pra retirar amanhã": é pedido; a retirada é detalhe dele.
        intent = ORDER
    elif intent == UNKNOWN and "?" not in piece and re.search(_QTY_LEAD_RE, _fold(piece)):
        intent = ORDER
    return Act(intent if intent in ACT_NAMES else UNKNOWN, span=piece, qty=_qty(piece))


_NUMBER_WORDS = {"um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6,
                 "sete": 7, "oito": 8, "nove": 9, "dez": 10, "doze": 12, "meia duzia": 6, "uma duzia": 12}


def _qty(piece: str) -> int:
    """O número dito, inteiro: quem diz se cabe é a loja. "1.200" é mil e duzentos. De três dígitos em diante só conta
    com o nome logo depois ("150 croissants") ou sozinho ("150"): o resto é número de casa, de pedido, peso ou preço."""
    folded = re.sub(r"(?<=\d)\.(?=\d{3}\b)", "", _fold(piece)).strip()
    digits = re.search(r"^\d{3}$|\b\d{1,2}\b(?!\s*(?:h|hs|horas|:|/))"
                       r"|\b\d{3,4}\b(?=\s+(?!(?:g|gr|gramas?|ml|reais)\b)[a-z])", folded)
    if digits:
        return int(digits.group())
    for word, value in sorted(_NUMBER_WORDS.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{word}\b", folded):
            return value
    return 0


@dataclass(frozen=True)
class GateDecision:
    """Seguir direto (uma parte, com certeza) ou chamar a leitura."""

    direct: bool
    reason: str
    intent: str = ""


def gate(text: str, *, rules_intent: str, rules_source: str, jev_scores: dict | None = None) -> GateDecision:
    """O Jev decide primeiro; a divisão local confere se há mais de uma parte.

    - Mais de uma parte pela divisão local, ou o Jev dizendo que há (``multiple_parts``):
      leitura.
    - Jev disponível: certeza é a mais provável acima de ``JEV_CERTAIN``, ou acima de
      ``JEV_PRESENT`` e igual à regra local; duas intenções acima do corte só passam
      quando andam juntas na mesma parte (produto e pedido). Sem certeza: leitura.
    - Sem Jev: a regra local que reconheceu a fala decide; o que ela não reconhece vai
      para a leitura.
    """
    pieces = split_local(text)
    distinct = {intent for _piece, intent in pieces if intent != UNKNOWN}
    if len(pieces) >= 2 and (len(distinct) >= 2 or (distinct and UNKNOWN in {i for _p, i in pieces})):
        return GateDecision(False, "local_multiple")
    scores = {ref: float(p) for ref, p in (jev_scores or {}).items() if isinstance(p, (int, float))}
    if scores:
        if scores.get(MULTIPLE_PARTS, 0.0) >= JEV_PRESENT:
            return GateDecision(False, "jev_multiple")
        ranked = sorted(
            ((p, ref) for ref, p in scores.items() if ref in TRIAGE_INTENT_ACTS), reverse=True
        )
        if not ranked or ranked[0][0] < JEV_PRESENT:
            return GateDecision(False, "jev_unsure")
        top_p, top = ranked[0]
        present = {ref for p, ref in ranked if p >= JEV_PRESENT}
        if len(present) >= 2 and frozenset(present) not in COMPATIBLE:
            return GateDecision(False, "jev_two_intents")
        confidence = scores.get(JEV_CONFIDENCE)
        if confidence is not None and confidence < JEV_PRESENT and top != rules_intent:
            # O próprio Jev diz que não tem certeza da escolha, e a regra local não confirma.
            return GateDecision(False, "jev_unsure")
        sure = top_p >= JEV_CERTAIN or (confidence is not None and confidence >= JEV_CERTAIN)
        if sure or top == rules_intent or (rules_intent in present):
            return GateDecision(True, "jev_certain", rules_intent if rules_intent in present else top)
        return GateDecision(False, "jev_unsure")
    if rules_source == "rules" and rules_intent in TRIAGE_INTENT_ACTS:
        return GateDecision(True, "rules_single", rules_intent)
    return GateDecision(False, "rules_unsure")


#: "tira", "retira": a mudança é tirar o item (quantidade 0).
_REMOVE_WORDS = frozenset({"tira", "tirar", "tire", "retira", "retirar", "remove", "remover", "exclui", "excluir"})


_ORDER_FILLER = frozenset({
    "quero", "queria", "vou", "querer", "manda", "mande", "coloca", "coloque", "poe", "bota", "pode", "por", "favor",
    "me", "mais", "um", "uma", "uns", "umas", "o", "a", "os", "as", "de", "do", "da", "dos", "das", "e", "pra", "para",
    "na", "no", "sacola", "carrinho", "entao", "ai", "tambem", "so", "tira", "tirar", "tire", "retira", "retirar",
    "remove", "remover", "exclui", "excluir", "isso", "esse", "essa",
})


#: O dia e o recebimento dito junto com o pedido ("para retirar amanhã às 16h"): não são
#: produto, e quem os lê é o fechamento (``order_closing.prefill``).
_FULFILLMENT_WORDS = frozenset({
    "hoje", "amanha", "depois", "retirada", "buscar", "busco", "busca", "pegar", "pego", "passo", "la", "loja",
    "balcao", "entrega", "entregar", "horario", "hora", "horas", "manha", "tarde", "noite", "eu", "vou", "ir",
})


def _cart_authorized(conversation) -> bool:
    return bool(getattr(conversation, "_cart_authority", False) or getattr(conversation, "_commercial_authority", False))


def _order_qty(act: Act) -> tuple[int, bool]:
    """(quantidade, relativa) da parte: o que a leitura deu, ou o número da fala."""
    from . import answer_reading

    tokens = answer_reading.words(act.span)
    relative = "mais" in tokens
    if act.qty:
        return int(act.qty), relative
    for token in tokens:
        if token.isdigit() and len(token) <= 3:
            return int(token), relative
        if token in answer_reading._NUMBER_WORDS:
            return answer_reading._NUMBER_WORDS[token], relative
    return 0, relative

