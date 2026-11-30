# ruff: noqa: F401, F811
""""baguete" sozinha lê o contexto da conversa (dono, 30/11/2026).

Palavra do dono: "sem contexto, é de tradition/tradição mesmo... mas eventualmente, se já tiver contexto na
conversa, ex: a pessoa já estava conversando sobre baguete de campagne/centeio ou de gergelim... e pode ser
referir a estas apenas como baguette/baguete".

Pela ordem:
1. com o que distingue ("de gergelim", "mini"), a que o cliente disse;
2. sem, e UMA variante já na conversa (na sacola, perguntada ou oferecida): essa;
3. duas ou mais na conversa: a casa pergunta qual;
4. sem contexto nenhum: a Tradition (a marca do catálogo, ``concierge_default_for``).

O resumo antes de fechar mostra o nome inteiro. Os casos passam pela bateria de verdade
(``eval_battery``), com o leitor da Nice e a IA roteirizada: custo zero.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from django.utils import timezone

from shopman.storefront.concierge import eval_battery
from shopman.storefront.concierge.eval_battery import Caso
from shopman.storefront.concierge.intents import Act, read_cart_item
from shopman.storefront.concierge.model_reader import NiceReader
from shopman.storefront.concierge.tools import ToolContext
from shopman.storefront.tests.test_concierge_engine import _listed, conversation, customer, surface

pytestmark = pytest.mark.django_db

TRADITION, SESAME, MINI = "baguette de tradition", "baguete gergelim", "mini baguete"


def R(act, **kw):
    return {"act": act, **kw}


SCRIPT = {
    "tem baguete de gergelim?": [R("ask_item", product="baguete de gergelim")],
    "e mini baguete?": [R("ask_item", product="mini baguete")],
    "então quero 2 baguetes": [R("change_quantity", product="baguetes", qty=2, change="set")],
    "quero 1 mini baguete": [R("change_quantity", product="mini baguete", qty=1, change="set")],
    "mais uma baguete": [R("change_quantity", product="baguete", qty=1, change="add")],
    "quero baguete": [R("change_quantity", product="baguete", qty=1, change="set")],
    "quero uma baguete": [R("change_quantity", product="baguete", qty=1, change="set")],
    "quero uma baguete de gergelim": [R("change_quantity", product="baguete de gergelim", qty=1, change="set")],
}


class ScriptedAI:
    """A IA roteirizada: a leitura que o modelo daria, sem rede."""

    def __init__(self):
        self.messages, self.missing = self, []

    def create(self, **request):
        said = request["messages"][0]["content"].split("<<<\n", 1)[1].split("\n>>>", 1)[0]
        if said not in SCRIPT:
            self.missing.append(said)
        acts = [{"span": said, "product": "", "qty": 0, "change": "", "day": "", "mode": "", "time": "",
                 "payment": "", **act} for act in SCRIPT.get(said, [R("unknown")])]
        return SimpleNamespace(stop_reason="end_turn", usage=None,
                               content=[SimpleNamespace(type="text", text=json.dumps({"acts": acts}))])


@pytest.fixture
def baguettes(surface):
    tradition = _listed("TRADI", "Baguette de Tradition", stock="10")
    tradition.metadata = {"concierge_default_for": ["baguete"]}
    tradition.save(update_fields=["metadata"])
    tradition.keywords.add("baguete")
    _listed("BGG", "Baguete Gergelim", stock="10")
    _listed("MIB", "Mini Baguete", stock="10")


def _battery(monkeypatch, case_id: str, said: list[str], bag: dict) -> eval_battery.Resultado:
    ai = ScriptedAI()
    monkeypatch.setattr(eval_battery, "CASOS", (Caso(id=case_id, falas=tuple(said), sacola=bag),))

    def reader_for(conversa, linhas):
        return NiceReader(client=ai, model="roteiro", conversation=conversa, lines_of=linhas, gate=lambda text: "")

    results, totals = eval_battery.rodar(reader_for, channel_ref="whatsapp", today=timezone.localdate(),
                                         max_calls=20, max_usd=1.0, model="roteiro")
    assert ai.missing == [] and not totals["interrompido"]
    return results[0]


def test_the_variant_asked_before_is_the_one_ordered(baguettes, monkeypatch):
    result = _battery(monkeypatch, "gergelim-antes", ["tem baguete de gergelim?", "então quero 2 baguetes"],
                      {SESAME: 2})
    assert result.passou, result.erros
    assert result.sacola == {"BGG": 2}


def test_the_variant_in_the_bag_is_the_one_added(baguettes, monkeypatch):
    result = _battery(monkeypatch, "mini-na-sacola", ["quero 1 mini baguete", "mais uma baguete"], {MINI: 2})
    assert result.passou, result.erros
    assert result.sacola == {"MIB": 2}


def test_two_variants_in_the_conversation_leave_the_choice_to_the_customer(baguettes, monkeypatch):
    result = _battery(monkeypatch, "duas-na-conversa", ["tem baguete de gergelim?", "e mini baguete?",
                                                        "quero baguete"], {})
    assert result.passou, result.erros  # nada na sacola: a casa pergunta qual
    change = result.falas[-1].atos[0]
    assert change["act"] == "change_quantity" and "item" not in change["fields"]


def test_a_baguete_said_alone_is_the_tradition(baguettes, monkeypatch):
    result = _battery(monkeypatch, "sozinha", ["quero uma baguete"], {TRADITION: 1})
    assert result.passou, result.erros
    assert result.sacola == {"TRADI": 1}


def test_the_named_variant_wins_over_the_conversation(baguettes, monkeypatch):
    result = _battery(monkeypatch, "nomeada", ["quero 1 mini baguete", "quero uma baguete de gergelim"],
                      {MINI: 1, SESAME: 1})
    assert result.passou, result.erros


def test_the_question_lists_only_the_variants_of_the_conversation(baguettes, conversation):
    """O caminho de hoje: a mesma leitura devolve as duas da conversa, e a casa pergunta "qual" entre elas."""
    from shopman.storefront.concierge.eval_battery import leitura_do_cardapio

    def context(query: str) -> ToolContext:
        return ToolContext(conversation=conversation, channel_ref=conversation.channel_ref, customer_text=query)

    with leitura_do_cardapio():
        reading = read_cart_item(Act("order", span="quero baguete", product="baguete", qty=1),
                                 conversation=conversation, context=context,
                                 said_before=("e mini baguete?", "tem baguete de gergelim?"), cart_skus=())
    assert sorted(item["sku"] for item in reading.items) == ["BGG", "MIB"]


def test_a_full_product_name_does_not_read_the_conversation(surface, conversation):
    """"croissant" é o Croissant, mesmo depois de falar do croissant de chocolate."""
    from shopman.storefront.concierge.eval_battery import leitura_do_cardapio

    _listed("CRO", "Croissant", stock="10")
    chocolate = _listed("PCHOC", "Pain au Chocolat", stock="10")
    chocolate.keywords.add("croissant de chocolate")

    def context(query: str) -> ToolContext:
        return ToolContext(conversation=conversation, channel_ref=conversation.channel_ref, customer_text=query)

    with leitura_do_cardapio():
        reading = read_cart_item(Act("order", span="quero 2 croissants", product="croissants", qty=2),
                                 conversation=conversation, context=context,
                                 said_before=("tem croissant de chocolate?",), cart_skus=())
    assert [item["sku"] for item in reading.items] == ["CRO"]
