"""O que o cliente digita e a casca não entrega à IA: o número do cartão, reconhecido pela forma.

Limite, dito: senha não tem forma, e uma senha solta passa. A loja nunca pede senha na conversa. Também passam o
cartão de 14 dígitos (tamanho de CNPJ), a validade e o código de segurança soltos.
"""

from __future__ import annotations

from itertools import groupby

#: O que a casa responde no lugar da IA (``etapa-3/frases.md``; o dono aprova antes de ir ao ar).
CARD_TYPED = (
    "Para a sua segurança, o número do cartão não passa pela conversa. "
    "Se o pedido for pago com cartão, você digita os dados só na página segura de pagamento."
)
#: 13 dígitos é telefone com o 55, 14 é CNPJ, e a partir de 20 é código de boleto ou de nota.
_LENGTHS = range(15, 20)
_BETWEEN = " .-\u00a0\n"
_MOST_GROUPS = 5        # 4 4 4 4 3, o cartão de 19 dígitos


def typed_card(text: str) -> bool:
    """O texto traz um número de cartão, junto ou em grupos ("4111 1111 1111 1111"), mesmo com a validade logo depois."""
    groups: list[str] = []
    for digits, marks in groupby(text, str.isdecimal):
        part = "".join(marks)
        if not digits:
            groups = [] if part.strip(_BETWEEN) else groups
            continue
        groups = [*groups, part][-_MOST_GROUPS:]
        if any(_is_card(groups[start:]) for start in range(len(groups))):
            return True
    return False


def _is_card(groups: list[str]) -> bool:
    """A forma de um cartão (o tamanho, o primeiro dígito e os grupos, que não são os de CEP e telefone) e a conta."""
    number, sizes = "".join(groups), [len(group) for group in groups]
    grouped = sizes[0] in (4, 8) and max(sizes) <= 8 and min(sizes[:-1], default=4) >= 4
    if len(number) not in _LENGTHS or int(number[0]) not in range(2, 7) or not (len(groups) == 1 or grouped):
        return False
    doubled = [int(digit) * (1 + place % 2) for place, digit in enumerate(reversed(number))]
    return sum(value - 9 if value > 9 else value for value in doubled) % 10 == 0        # Luhn, o dígito verificador
