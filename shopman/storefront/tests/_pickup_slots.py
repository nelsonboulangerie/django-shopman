"""Os três turnos de encomenda que o seed grava, para a loja dos testes.

Sem ``Shop.defaults["pickup_slots"]`` a grade de encomenda fica vazia, que é o
comportamento correto de uma casa que não configurou turno. Testes que exercem
encomenda precisam da mesma configuração que o deployment real recebe.
"""

PICKUP_SLOTS = [
    {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
    {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
    {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
]
