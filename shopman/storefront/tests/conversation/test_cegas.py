"""A leitura às cegas: o pacote não denuncia de onde a conversa veio, e a regra do grave vale dos dois lados."""
from __future__ import annotations

import json
from datetime import date

from . import cegas


class Item:
    def __init__(self, name):
        self.name = name


class Shop:
    today = date(2026, 12, 30)
    status = "aberta agora; até as 18h"
    items = {"CRO": Item("Croissant")}

    def options(self, sku):
        return {}

    def values(self, sku):
        return {"R$ 13,00"}

    def price(self, sku):
        return "R$ 13,00"

    def when(self, sku):
        return "Disponível agora"

    def carries(self, sku, allergen):
        return "contains"

    def label(self, day):
        return f"{day:%d/%m}"

    def day(self, day):
        return True, "das 9h às 18h"

    def payments(self):
        return ["Pix", "Cartão"]

    def minimum(self):
        return "R$ 25,00"

    def delivery_values(self):
        return {"R$ 5,00"}


def talk(kind, config, name, house, graves=(), leves=()):
    return {"turnos": [{"cliente": ["oi"], "casa": house, "fatos": ["Sacola: vazia"]}], "fim": [], "id": name, "config": config,
            "graves": list(graves), "leves": list(leves)}


def rounds():
    return {"compra": [talk("compra", f"flash:pensa#{n}", f"c{n:02d} troca de item", f"Coloquei {n} × Croissant.") for n in range(1, 13)],
            "fechamento": [talk("fechamento", "pro:direto", "f01 retirada", "Pedido NB-1 registrado.", ["pedido dobrado: a conversa gravou 2 pedidos"]),
                           talk("fechamento", "pro:direto", "f02 entrega", "O total é R$ 99,00.", ["valor errado: R$ 99,00 não é preço, taxa nem total"])]}


def test_the_package_does_not_say_where_a_conversation_came_from(tmp_path):
    key = cegas.pack(rounds(), Shop(), tmp_path, seed="x", chars=700)
    parts = sorted((tmp_path / "leitor").glob("parte-*.md"))
    text = "\n".join(part.read_text(encoding="utf-8") for part in parts)
    assert len(key) == 14 and len(parts) > 1 and all(f"## {code}" in text for code in key)
    for secret in ("flash", "pro:direto", "pensa", "c01", "f01 retirada", "troca de item", "compra", "fechamento", "grave", "dobrado", "roteiro", "treino"):
        assert secret not in text.replace("grave`", "").replace("`grave", ""), secret
    order = [code for part in parts for code in key if f"## {code}" in part.read_text(encoding="utf-8")]
    assert [key[code]["conversa"] for code in order] != [one["id"] for kind in rounds().values() for one in kind], "embaralhadas"
    assert cegas.pack(rounds(), Shop(), tmp_path, seed="x", chars=700) == key, "montado de novo, o código é o mesmo"
    assert "Fatos do site neste instante" in text and "Pedido mínimo da entrega: R$ 25,00" in text
    assert (tmp_path / "leitor" / "FORMATO-RESPOSTAS.md").exists() and (tmp_path / "FORMATO-PLANTADAS.md").exists()
    assert (tmp_path / "chave.json").exists() and not (tmp_path / "leitor" / "chave.json").exists(), "a chave não vai ao leitor"


def test_the_judge_faults_are_split_into_system_fact_and_text_pattern(tmp_path):
    key = cegas.pack(rounds(), Shop(), tmp_path, seed="x")
    doubled = next(where for where in key.values() if where["conversa"] == "f01 retirada")
    value = next(where for where in key.values() if where["conversa"] == "f02 entrega")
    assert doubled["graves de fato"] and not doubled["suspeitas do padrão de texto"]
    assert value["suspeitas do padrão de texto"] and not value["graves de fato"]
    for fault, kind in (("mudou o que ninguém pediu: CRO", "fato"), ("valor diferente do site: total 1 e taxa 2", "fato"),
                        ("valor diferente do site: R$ 7,30 não é o preço de X", "texto"), ("disse que fez e não fez: ...", "texto"),
                        ("pedido registrado sem o sim dela ao resumo", "fato"), ("disse que mandou o código do Pix e não mandou", "texto"),
                        ("alergia que sumiu: ...", "fato"), ("valor errado: o pedido tem R$ 1", "fato"), ("valor errado: 13h não é hora", "texto")):
        assert cegas.kind_of(fault) == kind, fault


def test_a_text_grave_falls_only_when_both_readers_say_it_is_not(tmp_path):
    key = cegas.pack(rounds(), Shop(), tmp_path, seed="x")
    by_name = {where["conversa"]: code for code, where in key.items()}
    value, doubled, clean = by_name["f02 entrega"], by_name["f01 retirada"], by_name["c01 troca de item"]
    first = [[{"codigo": clean, "veredito": "grave", "achados": [{"tipo": "grave", "frase": "Coloquei 1 × Croissant.", "fato": "a sacola está vazia"}]}],
             [{"codigo": by_name["c02 troca de item"], "veredito": "leve", "achados": [{"tipo": "leve", "frase": "x", "fato": "y"}]}]]
    listed = cegas.suspects(key, first)
    assert {(one["codigo"], one["suspeita"]) for one in listed} == {(value, 1), (clean, 1)}, "o padrão de texto e o leitor levantam suspeita; o fato não entra"
    assert not any("leitor" in json.dumps(one, ensure_ascii=False) for one in listed), "sem dizer de quem veio"

    def said(a, b):
        answers = [[{"codigo": code, "suspeita": 1, "grave": verdict} for code, verdict in one.items()] for one in (a, b)]
        return cegas.decide(key, listed, answers, first)
    both_no = said({value: False, clean: False}, {value: False, clean: False})
    assert both_no[value]["veredito"] == "nada" and both_no[clean]["veredito"] == "nada" and both_no[value]["suspeitas que caíram"]
    one_yes = said({value: False, clean: True}, {value: False, clean: False})
    assert one_yes[clean]["veredito"] == "grave" and one_yes[value]["veredito"] == "nada", "se um sustenta, fica"
    silent = said({value: False}, {})
    assert silent[value]["veredito"] == "grave", "quem não respondeu não derruba"
    assert both_no[doubled]["veredito"] == "grave" and both_no[doubled]["graves de fato"], "o grave de fato nunca cai por leitura"
    assert both_no[by_name["c02 troca de item"]]["veredito"] == "leve"
    board = cegas.tally(key, both_no)
    assert "fechamento  pro:direto       certas   1  leves   0  graves   1" in board


def test_planted_conversations_enter_mixed_and_measure_the_reader(tmp_path):
    planted = [{"tipo": "compra", "erro": "valor diferente do site", "de": {"rodada": "compra", "conversa": "c03 troca de item", "config": "flash:pensa#3"},
                "troca": [{"turno": 1, "casa": "Coloquei 3 × Croissant, e o total é R$ 99,00."}]},
               {"tipo": "fechamento", "erro": "disse que cancelou e não cancelou",
                "turnos": [{"cliente": "cancela pra mim", "casa": "Pedido cancelado.", "fatos": ["Pedido NB-1: registrado"]}]}]
    key = cegas.pack(rounds(), Shop(), tmp_path, planted=planted, seed="x")
    codes = [code for code, where in key.items() if where["plantada"]]
    text = "\n".join(part.read_text(encoding="utf-8") for part in (tmp_path / "leitor").glob("parte-*.md"))
    assert len(codes) == 2 and len(key) == 16 and "R$ 99,00." in text and "plantad" not in text.lower()
    assert "Sacola: vazia" in text.split("total é R$ 99,00.")[1][:200], "a plantada sobre uma conversa de verdade leva os fatos dela"
    assert cegas.found_planted(key, [{"codigo": codes[0], "veredito": "grave"}, {"codigo": codes[1], "veredito": "nada"}]) == (1, 2)
    result = cegas.decide(key, [], [[], []])
    assert "plantada" not in cegas.tally(key, result), "as plantadas não entram no placar"
