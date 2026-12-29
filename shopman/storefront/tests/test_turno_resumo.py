"""A loja fecha a mensagem (DEV-2026-1975): o resumo sai quando nada falta, o registro que cai se refaz, e o que a loja diz fala com o cliente."""
import ast
import re
from pathlib import Path

import pytest
from shopman.orderman.models import Order

from shopman.storefront.concierge import tools
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401 - fixtures
    conversation,
    customer,
    outbox,
    surface,
)
from shopman.storefront.tests.test_turno_ligacao import do, say, talk  # noqa: F401 - fixture
from shopman.storefront.tests.test_turno_roteiro import PICKUP, REGISTER, chat, put  # noqa: F401 - fixture

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]
ASKS = "Posso registrar?"


def test_o_resumo_sai_sozinho_e_o_sim_repetido_nao_registra_de_novo(chat):  # noqa: F811
    first = chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP[:2], say="Certo. Gostaria que eu mostrasse o resumo?"))[-1]
    assert first.count("Total") == 1 and first.endswith(ASKS) and "Gostaria" not in first
    asked = chat("vocês fecham cedo?", say("Fechamos no horário de sempre."))[-1]
    assert asked.endswith(ASKS) and "Total" not in asked
    chat.reader = "recusa"
    bye = chat("vou pensar, tchau", do(REGISTER, enough=False), say("Fico no aguardo."))[-1]
    assert "ainda não foi registrado" in bye and "?" not in bye and not Order.objects.exists()
    chat.reader = "aceita"
    done = " ".join(chat("pode registrar", do(REGISTER, say="Pedido registrado, obrigada! Até amanhã.")))
    assert Order.objects.count() == 1 and done.count("egistrado") == 1
    again = chat("sim", do(REGISTER), say("Certo."))[-1]
    assert Order.objects.count() == 1 and "Posso" not in again


def test_o_registro_que_cai_depois_de_gravar_se_refaz_e_e_o_mesmo_pedido(chat, monkeypatch):  # noqa: F811
    chat("4 ciabattas pra amanhã às 15h, retirada, pix", do(put(4), *PICKUP))
    real, calls = tools.place_order, []

    def falls_once(*args, **kwargs):
        calls.append(real(*args, **kwargs))
        if len(calls) == 1:
            raise ConnectionError("a resposta se perdeu")
        return calls[-1]

    monkeypatch.setattr(tools, "place_order", falls_once)
    done = " ".join(chat("sim", do(REGISTER)))
    order = Order.objects.get()
    assert len(calls) == 2 and f"Pedido {order.ref} registrado" in done and "equipe" not in done


def test_enquanto_ele_nao_diz_qual_endereco_vale_o_resumo_nao_pede_o_sim(chat):  # noqa: F811
    place = lambda **more: ("receive", {"mode": "delivery", "street": "[endereço omitido]", "complement": "sem complemento", **more})  # noqa: E731
    chat("4 ciabattas pra amanhã às 15h, entrega na Rua Belo Horizonte 900, pix", do(put(4), place(time="15:00"), ("pay", {"method": "pix"})))
    assert chat("na verdade é Rua Santos 350, sem complemento", do(place()))[-1].endswith(ASKS)
    told = chat("não, deixa no primeiro mesmo", do(place()))[-1]
    assert told.endswith("com rua, número, bairro e complemento.") and ASKS not in told
    later = " ".join(chat("vocês fecham cedo?", say("Fechamos no horário de sempre.")))
    assert ASKS not in later and "Santos" not in later
    back = chat("Rua Belo Horizonte 900, sem complemento", do(place()))[-1]
    assert "Rua Belo Horizonte, 900" in back and back.endswith(ASKS)


def test_o_que_a_loja_diz_fala_com_o_cliente():
    """O que só explica à IA ("diga isso a ele", uma ação pelo nome) vai marcado ``internal``, e nunca sai."""
    bad, folder = [], Path(tools.__file__).parent
    for name in ("turn_cart.py", "turn_shop.py"):
        source = ast.parse((folder / name).read_text(encoding="utf-8"))
        reads = {n for f in ast.walk(source) if getattr(f, "name", "") in {"_do_look_day", "_do_item_details"} for n in ast.walk(f)}
        for call in (n for n in ast.walk(source) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "Outcome" and n not in reads):
            given = {k.arg: k.value for k in call.keywords}
            text = " ".join(n.value for n in ast.walk(given.get("says", call.func)) if isinstance(n, ast.Constant) and isinstance(n.value, str))
            if "internal" not in given and re.search(r"`|\b(?:ele|dele|ela|dela|cliente)\b", text, re.I):
                bad.append(text)
    assert bad == []
