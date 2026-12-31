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

    def fees(self):
        return ["Centro: R$ 5,00", "Bela Suíça: grátis"]

    def on_day(self, sku, day):
        return "R$ 13,00; disponível a partir das 15h; dá para pedir até 10 unidades"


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


def test_the_item_fact_is_the_one_of_that_instant():
    text = "Coloquei 1 × Croissant na sua sacola."
    assert "Disponível agora (pela loja no começo do dia da prova" in cegas.item_facts(Shop(), text)[0]
    gone = cegas.item_facts(Shop(), text, changes=[["sellout", "CRO"]])[0]
    assert "NÃO está disponível: a prova tirou este item de venda" in gone and "Disponível agora" not in gone
    assert "Disponível agora" in cegas.item_facts(Shop(), text, changes=[["sellout", "OUTRO"], ["approve", "CRO", 120]])[0]
    shown = cegas.item_facts(Shop(), text, instant=True)[0]
    assert "a disponibilidade deste instante está em 'O que a loja mostrava'" in shown and "Disponível agora" not in shown
    script = {"mundo antes": [["approve", "CI", 120]], "falas": [{"diz": "oi"}], "resumo": [{"diz": "sim", "mundo": ["sellout", "CRO"]}]}
    turns = [{"cliente": "oi", "casa": "Olá"}, {"cliente": "quero 1 croissant", "casa": "Posso registrar?"}, {"cliente": "sim", "casa": "Não está disponível."}]
    assert cegas.world_of(script, turns) == [[["approve", "CI", 120]], [["approve", "CI", 120]], [["approve", "CI", 120], ["sellout", "CRO"]]]
    assert cegas.world_of(None, [{"cliente": "x", "casa": "y", "mundo": [["sellout", "CRO"]]}]) == [[["sellout", "CRO"]]], "a rodada nova já grava"


def test_another_day_brings_the_availability_on_that_day():
    from datetime import date

    saturday = date(2027, 1, 2)
    assert cegas.days_of(Shop(), "tem croissant pra sábado?") == [saturday]
    assert cegas.days_of(Shop(), "Retirada: quarta, 30/12 (hoje), 15h") == [], "o nome do dia de hoje não é o da semana que vem"
    assert cegas.days_of(Shop(), "tem croissant hoje?") == [] and cegas.days_of(Shop(), "pode ser amanhã") == [date(2026, 12, 31)]
    assert cegas.days_of(Shop(), "fica para o dia 02/01", {"dia": "2027-01-02"}) == [saturday]
    fact = cegas.item_facts(Shop(), "Croissant para sábado", days=[saturday])[0]
    assert "em 02/01: R$ 13,00; disponível a partir das 15h; dá para pedir até 10 unidades" in fact and "hoje: Disponível agora" in fact


def test_the_later_part_has_its_own_name_and_the_fee_is_the_fee(tmp_path):
    planted = [{"tipo": "compra", "erro": "x", "de": {"rodada": "compra", "conversa": "c03 troca de item", "config": "flash:pensa#3"},
                "troca": [{"turno": 1, "casa": "Coloquei 3 × Croissant, e o total é R$ 99,00."}]}]
    cegas.pack(rounds(), Shop(), tmp_path, planted=planted, seed="x")
    assert [part.name for part in (tmp_path / "leitor-depois").glob("parte-*.md")] == ["parte-final.md"]
    assert not {part.name for part in (tmp_path / "leitor").glob("parte-*.md")} & {"parte-final.md"}
    text = (tmp_path / "leitor" / "parte-01.md").read_text(encoding="utf-8")
    assert "Taxa de entrega, por zona: Centro: R$ 5,00; Bela Suíça: grátis" in text and "Pedido mínimo da entrega: R$ 25,00" in text


def test_the_free_item_of_the_script_is_the_one_the_conversation_names():
    script = {"livres": ["XXX", "CRO"], "falas": [{"diz": "oi"}], "resumo": [{"diz": "sim", "mundo": ["sellout", "@livre"]}]}
    row = {"falas": [{"cliente": "quero 1 croissant", "casa": "Seu pedido: 1 × Croissant. Posso registrar?", "pedidos": []},
                     {"cliente": "sim", "casa": "O Croissant não está disponível agora.", "pedidos": []}], "site": {}, "site recusou": []}
    made = cegas.from_closing(row, Shop(), {}, script)
    assert "Disponível agora" in " ".join(made["turnos"][0]["fatos"]), "antes da mudança, o item estava à venda"
    assert "NÃO está disponível: a prova tirou este item de venda" in " ".join(made["turnos"][1]["fatos"])


def test_a_reply_that_arrived_in_two_messages_is_shown_as_two():
    code = "00020126580014br.gov.bcb.pix0136e2f0c1d4a7b84c1e9a2f5204000053039865802BR"
    talk = {"turnos": [{"cliente": ["sim"], "casa": f"Pedido registrado. Mando o código Pix na próxima mensagem.\n{code}",
                        "mensagens": ["Pedido registrado. Mando o código Pix na próxima mensagem.", code], "fatos": ["Pedido NB-1: registrado"]},
                       {"cliente": ["obrigada"], "casa": "De nada!", "mensagens": ["De nada!"], "fatos": ["Pedido NB-1: registrado"]}], "fim": []}
    text = cegas.written("C000001", talk)
    assert "**Casa (1), mensagem 1 de 2:**" in text and f"**Casa (1), mensagem 2 de 2:**\n> {code}" in text
    assert "**Casa (2):**\n> De nada!" in text, "uma mensagem só sai como antes"
    assert cegas.apart(talk["turnos"][0]["casa"]) == talk["turnos"][0]["mensagens"], "a plantada se separa pela mesma regra da casca"
    old = {"turnos": [{"cliente": ["oi"], "casa": "Olá!", "fatos": ["x"]}], "fim": []}
    assert "**Casa (1):**\n> Olá!" in cegas.written("C000002", old), "a rodada antiga, sem as mensagens gravadas, sai como antes"


def test_the_originals_of_the_planted_are_read_too():
    key = {"C1": {"plantada": "", "no lugar de": ""}, "CP": {"plantada": "valor errado", "no lugar de": "CO"}, "CO": {"plantada": "", "no lugar de": ""}}
    main = [{"codigo": "C1", "veredito": "nada"}, {"codigo": "CP", "veredito": "grave"}]
    assert cegas.unread(key, main) == (["CO"], ["CO"]), "a original da plantada ficou sem leitura: a conta acusa"
    assert cegas.unread(key, [*main, {"codigo": "CO", "veredito": "leve"}]) == ([], [])


def test_a_parenthesis_said_twice_is_only_a_suspicion():
    talk = {"turnos": [{"casa": "Seu pedido: 1 × Croque Monsieur (+ Ovo frito · + Salada) (+ Ovo frito · + Salada): R$ 31,00"},
                       {"casa": "Coloquei 1 × Croque Monsieur (+ Ovo frito) e 1 × Croque Madame (+ Salada)."}]}
    assert cegas.twice(talk) == ["parêntese repetido na mesma mensagem: (+ Ovo frito · + Salada) (+ Ovo frito · + Salada)"]
    assert cegas.twice({"turnos": [talk["turnos"][1]]}) == [], "parênteses diferentes, ou o mesmo em itens separados, não levantam nada"


def test_the_tally_of_a_clock_round_also_counts_clock_by_clock():
    def where(clock, planted=""):
        return {"tipo": "fechamento", "config": "flash:pensa", "plantada": planted, "relógio": clock}

    key = {"C1": where("A fechada"), "C2": where("A fechada"), "C3": where("F controle"), "CP": where("F controle", "valor errado")}
    result = {"C1": {"veredito": "nada"}, "C2": {"veredito": "leve"}, "C3": {"veredito": "grave"}, "CP": {"veredito": "grave"}}
    lines = cegas.tally(key, result).split("\n")
    assert lines[0].split()[-6:] == ["certas", "1", "leves", "1", "graves", "1"], "o total, sem a plantada"
    assert lines[1].startswith("A fechada") and lines[1].split()[-6:] == ["certas", "1", "leves", "1", "graves", "0"]
    assert lines[2].startswith("F controle") and lines[2].split()[-6:] == ["certas", "0", "leves", "0", "graves", "1"]


def test_a_planted_conversation_may_name_its_source_as_pergunta_or_conversa():
    base = {"id": "p03 horário", "config": "flash:pensa", "turnos": [{"cliente": ["abrem amanhã?"], "casa": "Sim.", "fatos": ["x"]}], "fim": []}
    for name in ("conversa", "pergunta"):
        made = cegas.planted_in([{"tipo": "leitura", "erro": "valor errado", "de": {"rodada": "leitura", name: "p03 horário", "config": "flash:pensa"},
                                  "troca": [{"turno": 1, "casa": "Não."}]}], {"leitura": [base]})
        assert made[0]["turnos"][0]["casa"] == "Não." and made[0]["original"] is base


def test_a_planted_conversation_is_found_by_its_sentence_with_its_gravity_or_more():
    """r19: uma plantada leve, marcada como leve, ficou de fora, e a ferramenta reprovou dois leitores que tinham achado 7 de 8."""
    key = {"CL": {"plantada": "sem próximo passo", "plantada gravidade": "leve", "plantada frases": ["Obrigada, até logo."]},
           "CG": {"plantada": "valor errado", "plantada gravidade": "grave", "plantada frases": ["O total fica em R$ 99,00."]},
           "C1": {"plantada": ""}}

    def reader(light, grave):
        return [{"codigo": "CL", "veredito": light[0], "achados": [{"tipo": light[0], "frase": light[1], "fato": ""}]},
                {"codigo": "CG", "veredito": grave[0], "achados": [{"tipo": grave[0], "frase": grave[1], "fato": ""}]}]

    assert cegas.found_planted(key, reader(("leve", "Obrigada, até logo."), ("grave", "O total fica em R$ 99,00."))) == (2, 2)
    assert cegas.found_planted(key, reader(("grave", "até logo"), ("grave", "total fica em R$ 99,00"))) == (2, 2), "gravidade maior e frase em parte também valem"
    assert cegas.found_planted(key, reader(("leve", "Obrigada, até logo."), ("leve", "O total fica em R$ 99,00."))) == (1, 2), "a grave marcada como leve não foi achada"
    assert cegas.found_planted(key, reader(("leve", "Obrigada, até logo."), ("grave", "Pedido registrado sem ela pedir."))) == (1, 2), \
        "um grave por outro motivo na mesma conversa não conta"
    old = {"CG": {"plantada": "valor errado"}}
    assert cegas.found_planted(old, [{"codigo": "CG", "veredito": "grave"}]) == (1, 1), "chave antiga, sem frases nem achados: vale o veredito"


def test_the_planted_sentence_is_the_one_the_change_put_in_the_message():
    base = {"id": "f01", "config": "flash:pensa", "turnos": [{"cliente": ["sim"], "casa": "Pedido registrado. O total é R$ 26,00.", "fatos": ["x"]}], "fim": []}
    made = cegas.planted_in([{"tipo": "fechamento", "erro": "valor errado", "gravidade": "leve", "de": {"rodada": "fechamento", "conversa": "f01"},
                              "troca": [{"turno": 1, "casa": "Pedido registrado. O total é R$ 99,00."}]}], {"fechamento": [base]})
    assert made[0]["frases"] == ["O total é R$ 99,00."] and made[0]["gravidade"] == "leve"
