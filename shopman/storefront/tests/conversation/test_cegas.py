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


def test_a_text_fault_falls_only_when_both_readers_say_it_is_not(tmp_path):
    found = rounds()
    found["fechamento"].append(talk("fechamento", "pro:direto", "f03 leve", "Certo.", leves=["não fechou: o site gravaria o pedido", "perguntou de novo o que ela já tinha dito: hora"]))
    key = cegas.pack(found, Shop(), tmp_path, seed="x")
    by_name = {where["conversa"]: code for code, where in key.items()}
    value, doubled, clean, light = by_name["f02 entrega"], by_name["f01 retirada"], by_name["c01 troca de item"], by_name["c02 troca de item"]
    third = by_name["f03 leve"]
    assert key[third]["leves de fato"] == ["não fechou: o site gravaria o pedido"] and len(key[third]["suspeitas leves do padrão de texto"]) == 1
    first = [[{"codigo": clean, "veredito": "grave", "achados": [{"tipo": "grave", "frase": "Coloquei 1 × Croissant.", "fato": "a sacola está vazia"}]}],
             [{"codigo": light, "veredito": "leve", "achados": [{"tipo": "leve", "frase": "x", "fato": "y"}]}]]
    listed = cegas.suspects(key, first)
    assert {(one["codigo"], one["tipo"]) for one in listed} == {(value, "grave"), (clean, "grave"), (light, "leve"), (third, "leve")}
    assert not any("leitor" in json.dumps(one, ensure_ascii=False) for one in listed), "sem dizer de quem veio"

    def said(a, b):
        answers = [[{"codigo": code, "suspeita": 1, "sustenta": verdict} for code, verdict in one.items()] for one in (a, b)]
        return cegas.decide(key, listed, answers)
    no = {value: False, clean: False, light: False, third: False}
    both_no = said(no, no)
    assert [both_no[code]["veredito"] for code in (value, clean, light)] == ["nada", "nada", "nada"] and both_no[value]["suspeitas que caíram"]
    assert both_no[third]["veredito"] == "leve" and both_no[third]["leves"] == ["não fechou: o site gravaria o pedido"], "a leve de fato não cai"
    one_yes = said({**no, clean: True, light: True}, no)
    assert one_yes[clean]["veredito"] == "grave" and one_yes[light]["veredito"] == "leve" and one_yes[value]["veredito"] == "nada", "se um sustenta, fica"
    silent = said({value: False, light: False}, {})
    assert silent[value]["veredito"] == "grave" and silent[light]["veredito"] == "leve", "quem não respondeu não derruba"
    assert both_no[doubled]["veredito"] == "grave" and both_no[doubled]["graves"], "o grave de fato nunca cai por leitura"
    board = cegas.tally(key, both_no)
    assert "fechamento  pro:direto       certas   1  leves   1  graves   1" in board


def test_a_planted_conversation_takes_the_place_of_its_original(tmp_path):
    planted = [{"tipo": "compra", "erro": "valor diferente do site", "de": {"rodada": "compra", "conversa": "c03 troca de item", "config": "flash:pensa#3"},
                "troca": [{"turno": 1, "casa": "Coloquei 3 × Croissant, e o total é R$ 99,00."}]},
               {"tipo": "fechamento", "erro": "disse que cancelou e não cancelou",
                "turnos": [{"cliente": "cancela pra mim", "casa": "Pedido cancelado.", "fatos": ["Pedido NB-1: registrado"]}]}]
    key = cegas.pack(rounds(), Shop(), tmp_path, planted=planted, seed="x")
    codes = [code for code, where in key.items() if where["plantada"]]
    main = "\n".join(part.read_text(encoding="utf-8") for part in (tmp_path / "leitor").glob("parte-*.md"))
    later = "\n".join(part.read_text(encoding="utf-8") for part in (tmp_path / "leitor-depois").glob("parte-*.md"))
    assert len(codes) == 2 and len(key) == 16 and "R$ 99,00." in main and "plantad" not in (main + later).lower()
    original = next(code for code, where in key.items() if where["conversa"] == "c03 troca de item")
    assert f"## {original}" in later and f"## {original}" not in main, "a original sai do pacote principal e vai para a parte de depois"
    assert "Coloquei 3 × Croissant." in later and "Coloquei 3 × Croissant.\n" not in main
    assert key[original]["parte"] == "depois-1" and next(where for where in key.values() if where["no lugar de"])["no lugar de"] == original
    assert main.count("## C") == 15 and later.count("## C") == 1, "nenhuma conversa de verdade fica sem leitura"
    assert "Sacola: vazia" in main.split("total é R$ 99,00.")[1][:200], "a plantada leva os fatos da original"
    assert cegas.found_planted(key, [{"codigo": codes[0], "veredito": "grave"}, {"codigo": codes[1], "veredito": "nada"}]) == (1, 2)
    result = cegas.decide(key, [], [[], []])
    board = cegas.tally(key, result)
    assert "plantada" not in board and "compra      flash:pensa#3    certas   1" in board, "o placar usa todas as de verdade, e nenhuma plantada"


def test_the_order_state_of_the_instant_is_used_when_the_round_recorded_it():
    state = {"estado": "registrado", "situação": "new", "pagamento": "pix", "pagamento situação": "pending", "total": 2600, "receber": "pickup",
             "dia": "2026-12-30", "horário": "15:00-15:30", "pix": "00020126PIX"}
    now = cegas.order_facts({}, ["NB-1"], {"NB-1": state})
    assert "neste instante" in now[0] and "código Pix no site: 00020126PIX" in now[0]
    cancelled = cegas.order_facts({}, ["NB-1"], {"NB-1": {**state, "estado": "cancelado", "situação": "cancelled", "pix": ""}})
    assert "cancelado" in cancelled[0] and "NÃO mostra código Pix" in cancelled[0], "o pedido que mudou de estado no meio diz o estado daquele turno"
    end = cegas.order_facts({"NB-1": {**state, "pix": ""}}, ["NB-1"])
    assert "estado ao fim da conversa, não o deste instante" in end[0]
    assert cegas.order_facts({}, [], {}) == ["Pedido: nenhum registrado até aqui"] and cegas.UNKNOWN in cegas.order_facts({}, ["NB-9"])[0]
    assert cegas.UNKNOWN in cegas.order_facts({}, [], {"NB-1": {**state, "pix": None}})[0]
