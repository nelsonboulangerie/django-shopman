"""O sigilo do turno (DEV-2026-1811): o segredo se conta, o resto sai em pedaços, e na dúvida a loja pergunta."""
import random
import re
from importlib.util import find_spec
from itertools import product

import pytest

E, T, M, A, G, N = "[endereço omitido]", "[telefone omitido]", "[e-mail omitido]", "[alergia: detalhe omitido]", "[pedido omitido]", "[nome omitido]"
D, F = "[documento omitido]", "[dado financeiro ou segredo omitido]"
S = "[mensagem não lida: falava de senha, número de cartão ou código]"


@pytest.fixture
def veil(monkeypatch):
    def build(*args, **kwargs):
        assert find_spec("shopman.storefront.concierge.turn_veil"), "o sigilo do turno ainda não mora no repositório"
        from shopman.storefront.concierge import effect_site, turn_veil
        monkeypatch.setattr(effect_site, "_product_words", lambda: frozenset({"croissant", "baguete"}))  # o cardápio, sem o banco
        return turn_veil.Veil(*args, **kwargs)
    return build


SEPARATORS = [" ", "-", ".", ",", ", ", " / ", "/", " – ", "  ", "_", ") ", "(", ":", "·", "\u00a0", " . ", "- "]
CARDS = ["4111 1111 1111 1111", "3782 822463 10005", "5555 5555 5555 4444", "5555 555555 554444", "41 11 11 11 11 11 11 11", "4111111111111111", "36 1489 0064 7913", " ".join("4111111111111111")]
SPLIT = ["43 99912 3456", "43 9 9912 3456", "43 3324 5678", "55 43 99912 3456", "43 999123456", "123 456 789 09"]
#: O dado, inteiro, e o que dele não pode aparecer.
WHOLE = {**dict.fromkeys(("(43) 99912-3456", "+55 (43) 99912-3456", "43999123456", "999123456", "99912-3456", "86020-060", "86020060", "12345678909", "11.222.333/0001-81"), r"\d{2,}"),
         **dict.fromkeys(("ana.b@x.com", "pix@gmail.com", "ana2026-12-29@exemplo.com.br", "rua.10@x.com"), r"\w+"),
         "Rua Piauí 900": "Piauí|900", "Rua Piauí, 900": "Piauí|900", "av. Brasil, 12b": "Brasil|12b", "Avenida Higienópolis nº 1340": "Higi.+|1340", "Rua 10 de Dezembro 45": "Dez.+|45", "R. Sete, 71": "Sete|71",
         "Ana Souza": r"\w+", "ana souza": r"\w+", "meu nome é Lucila Prado": "Lucila|Prado", "aqui é a Marta": "Marta"}
#: O vizinho e o que dele a IA tem de continuar lendo.
BESIDE = {"10,50": "", "2 croissants": "2 croissants", "quero 3 baguetes": "3 baguetes", "às 10h": "10h", "10:30": "10:30", "dia 30/12": "30/12", "29/12/2026": "29/12/2026", "200": "", "R$ 12,00": "",
          "zé@y.com": "", "Rua Goiás 710": "", "43 98888-0000": "", "pago no pix": "pix", "no cartão": "cartão", "obrigada": "obrigada"}
GLUE = [" ", ", ", ",", ". ", " e ", "\n", " - ", " ("]


def test_doze_algarismos_sem_letra_no_meio_sao_segredo_com_qualquer_separador_e_qualquer_vizinho(veil):
    one, seen = veil(), 0
    for card, sep, glue, beside in product(CARDS, SEPARATORS, GLUE, BESIDE):
        number = card.replace(" ", sep)
        for said in (f"{number}{glue}{beside}", f"{beside}{glue}{number}"):
            seen += 1
            assert one.said([said]) == [S], said
    assert seen > 25000


def test_nenhum_dado_escapa_colado_a_nada_e_o_item_o_dia_e_o_pagamento_continuam_lidos(veil):
    one, seen = veil(house=[("nome", "Ana Souza")]), 0
    parts = {**WHOLE, **{each.replace(" ", sep): r"\d{2,}" for each in SPLIT for sep in SEPARATORS}}
    for (kept, private), (beside, visible), glue in product(parts.items(), BESIDE.items(), GLUE):
        for said in (f"{kept}{glue}{beside}", f"{beside}{glue}{kept}"):
            seen += 1
            [read] = one.hide_talk([said])
            shown = set(re.findall(r"\w+", re.sub(r"\[[^]]*omitido\]", " ", read)))
            assert read != S and visible in read, (said, read)
            assert not {word for word in re.findall(r"\w+", kept) if re.fullmatch(private, word)} & shown - set(re.findall(r"\w+", beside)), (said, read)
            for mark, value in one.marks[0]:  # o que a loja recebe é um dado, inteiro, ou nada
                digits = re.sub(r"\D", "", value or "")
                assert not digits or digits in (re.sub(r"\D", "", kept), re.sub(r"\D", "", beside)), (said, mark, value)
    assert seen > 25000


def test_em_conversa_montada_ao_acaso_nada_do_que_e_dele_aparece(veil):
    draw, one = random.Random(1811), veil(house=[("nome", "Ana Souza")])
    other = ["tenho alergia a amendoim", "meu pix é joana silva", "pix chave zeca", "https://x.com/abacate?b=1", "tenho diabetes", "sou católica", "meu filho de 4 anos", "cep: 86020-060", "meu endereço: Rua Piauí 900"]
    hidden = {"piauí", "900", "brasil", "12b", "higienópolis", "1340", "dezembro", "souza", "lucila", "prado", "marta", "amendoim", "joana", "zeca", "abacate", "diabetes", "católica", "anos", "gmail", "exemplo",
              "99912", "3456", "86020", "060", "86020060", "43999123456", "999123456", "12345678909"}
    for _ in range(12000):
        said = "".join(draw.choice([*WHOLE, *other, *BESIDE, "não chegou"]) + draw.choice(GLUE) for _ in range(draw.randint(1, 5)))
        [read] = one.hide_talk([said])
        assert not hidden & set(re.findall(r"\w+", read.lower())), (said, read)
        assert read == S or read.count("2 croissants") == said.count("2 croissants"), (said, read)


@pytest.mark.parametrize(("said", "read", "back"), [
    # As nove leituras do #6150, com este contrato.
    ("Rua Piauí, 900\nmeu filho de 4 anos, ana@x.com", f"{E} [referência a menor omitida], {M}", {E: "Rua Piauí, 900", M: "ana@x.com"}),
    ("Rua Piauí 900 (29/12/2026)", f"{E} (29/12/2026)", {E: "Rua Piauí 900"}), ("Rua X 12 [fundos]", E, {E: "Rua X 12 [fundos]"}), ("Rua Jardim Meio Dia 20", E, {E: "Rua Jardim Meio Dia 20"}),
    ("Rua X 123, 10:30", f"{E}, 10:30", {E: "Rua X 123"}), ("Rua X 123, 10h30", f"{E}, 10h30", {E: "Rua X 123"}), ("Rua Belo Horizonte amanhã às 10h", f"{E} 10h", {E: None}),
    ("rua pernambuco 310 amanhã às 10h e 2 croissants", f"{E} amanhã às 10h e 2 croissants", {E: "rua pernambuco 310"}), ("Rua X 12:", f"{E}:", {E: "Rua X 12"}),
    ("Rua A 1, 11 98765-4321", f"{E}, {T}", {E: "Rua A 1", T: "11 98765-4321"}), ("Rua X 1, 10,50 reais", f"{E} reais", {E: None}), ("Rua 7, 120", E, {E: None}), ("Rua X 9 e 12", E, {E: None}),
    ("boa! entrega amanhã 2 croissants na rua pernambuco 310?", f"boa! entrega amanhã 2 croissants na {E}?", {E: "rua pernambuco 310"}),
    ("meu endereço: Rua Piauí 900", f"meu endereço: {E}", {E: "Rua Piauí 900"}), ("endereço: Pernambuco 310", f"endereço: {E}", {E: "Pernambuco 310"}), ("me liga às 11 99912-3456", f"me liga às {T}", {T: "11 99912-3456"}),
    ("sou católica e meu email é ana.souza@exemplo.com", f"[dado sensível omitido] {M}", {"[dado sensível omitido]": None}), ("Rua Piauí 900,maria@x.com", f"{E},{M}", {E: "Rua Piauí 900", M: "maria@x.com"}),
    ("cadê o pedido WHA-281226-M50?", f"cadê o {G}?", {G: "pedido WHA-281226-M50"}), ("cadê o pedido, chegou?", "cadê o pedido, chegou?", {}), ("cep 86020-060", f"cep {T}", {T: "86020-060"}),
    ("CNPJ 11.222.333/0001-81", f"CNPJ {D}", {D: "11.222.333/0001-81"}), ("12, 99912-3456", T, {T: None}), ("Rua Goiás 71 999123456", f"{E} {T}", {E: "Rua Goiás", T: None}), ("quero 200, 100, 50 e 30", "quero 200, 100, 50 e 30", {}), ("2 pães, 10,50, dia 30/12", "2 pães, 10,50, dia 30/12", {}),
    # A forma de pagamento a IA lê; some só a chave.
    ("pago com pix hoje, manda o link do cardápio", "pago com pix hoje, manda o link do cardápio", {}), ("pago no cartão agora, ok?", "pago no cartão agora, ok?", {}), ("pix ou cartão, tanto faz", "pix ou cartão, tanto faz", {}),
    ("pago no pix e entrega na Rua Piauí 900", f"pago no pix e entrega na {E}", {E: "Rua Piauí 900"}), ("meu pix e joana silva", f"meu pix e {F}", {}), ("meu email é pix@exemplo.com", f"meu email é {M}", {M: "pix@exemplo.com"}),
    # A alergia chega à cozinha, de quem for; com a crença dentro, não volta, e a loja pergunta.
    ("meu filho de 4 anos é alérgico a leite", f"[referência a menor omitida] é {A}", {A: "alérgico a leite"}), ("tenho alergia a leite e sou católica", f"tenho {A}", {A: None}),
    ("sou católica e tenho alergia a leite", f"[dado sensível omitido] {A}", {A: "alergia a leite"}), ("Souza, aqui", "Souza, aqui", {}),
    # Duas marcas iguais não valem nada: a loja pergunta.
    ("Rua Piauí 900, ou Rua Goiás 12", f"{E}, ou {E}", {E: None}), ("cep 86020-060, me liga 43 99912-3456", f"cep {T}, me liga {T}", {T: None}),
    ("[endereço omitido]", E, {E: None}), ("[endereço omitido] Rua Piauí 900", f"{E} {E}", {E: None})])
def test_o_que_a_ia_le_e_o_que_a_marca_devolve(veil, said, read, back):
    one = veil()
    assert one.hide_talk([said])[0] == read and one.said([said]) == [said]
    assert {mark: one.restore(mark) for mark in back} == {mark: value or mark for mark, value in back.items()}


@pytest.mark.parametrize(("said", "read"), [
    ("apto 71", E), ("é na pernambuco", E), ("1340, apartamento 902, Higienópolis, o cep é 86015-010", E), ("sem complemento", E), ("apto 12 amanhã às 10h", E),
    ("apto 12, e põe mais um croissant", f"{E}, e põe mais um croissant"), ("apto 12,  bloco b e pago no pix", f"{E} e pago no pix")])
def test_a_resposta_do_endereco_some_como_hoje_e_segue_sumida_na_mensagem_seguinte(veil, said, read):
    from types import SimpleNamespace

    from shopman.storefront.concierge import model_reader
    first = veil()
    with pytest.MonkeyPatch.context() as house:
        house.setattr(model_reader, "address_detail_pending", lambda conversation: True)
        assert first.hide_talk([said], awaiting_address=model_reader.address_detail_pending(SimpleNamespace()))[0] == read
        assert model_reader.reading_text(SimpleNamespace(), said).startswith(E)  # a mesma máscara do atendimento de hoje
    assert first.restore(E) == re.split(", e | e pago", said)[0].replace("  ", " ")
    then = veil(first.known)
    assert then.hide_talk([said, "obrigada"]) == [read, "obrigada"] and then.restore(E) == first.restore(E)


def test_a_marca_de_outra_mensagem_nao_escolhe_entre_dois_trechos_diferentes(veil):
    one = veil()
    for talk, back in ((["Rua Piauí 900, me liga 43 99912-3456", "ou melhor, Rua Goiás 12", "não, deixa no primeiro mesmo"], f"{E} / 43 99912-3456"),
                       (["Rua Piauí 900, me liga 43 99912-3456", "ou melhor, Rua Goiás 12"], "Rua Goiás 12 / 43 99912-3456"),  # a desta mensagem vale
                       (["43 99912-3456", "Rua Piauí 900", "43 98888-0000, Rua  Piauí 900", "às 10h"], f"Rua  Piauí 900 / {T}"), (["Ana@x.com", "ana@x.com", "Rua Acre 3", "ok"], f"Rua Acre 3 / {T}"), ([], f"{E} / {T}"),
                       (["Rua Piauí 900", "Rua Goiás 12 ou, Rua Acre 3"], f"{E} / {T}")):  # a última tem duas: nem a de antes serve
        one.hide_talk(talk)
        assert one.restore(f"{E} / {T}") == back
    one.hide_talk(["Rua Piauí 900"])
    assert one.hide("sou a Marta, Rua Acre 3") == f"sou a [nome omitido], {E}" and one.restore(E) == "Rua Piauí 900"  # um texto avulso não troca as marcas


@pytest.mark.parametrize(("said", "gone"), [
    (["esqueci a senha quero 200 pães"], [0]), (["1111222233334444", "2 pães"], [0]), (["3782 822463 10005"], [0]), (["3782 8224 6310 005"], [0]), (["cartão é 1 2 3", "cartão 1234  5678"], [0, 1]),
    (["passa no cartão 4111 1111 1111 1111"], [0]), (["A" * 40], [0]), (["código 482913"], [0]), (["quero 4000", "3000"], []), (["código ABCDEFGHIJKLMNOP1234."], [0]), (["cartão 4111, 1111, 1111, 1111"], [0]), (["3782, 822463, 10005"], [0]), (["código (ABCDEFGHIJKLMNOP1234)."], [0]), (["cartão final 1234"], [0]), (["CNPJ 11.222.333/0001-82"], [0]),
    (["no cartão, 200 pães", "no cartão e quero 200", "cartão dia 30/12", "cartão 1200 reais", "cartão, 43 99912-3456", "Rua Piauí 900, 86020-060, 43 99912-3456", "29/12, 30/12, 31/12", "código postal 86020-060"], []), (["https://x.com/" + "a" * 40], [])], ids=str)
def test_a_mensagem_que_fala_de_segredo_sai_inteira_da_ia_e_da_loja(veil, said, gone):
    one = veil()
    from shopman.storefront.concierge.turn_veil import for_team
    read, shop = one.hide_talk(said, awaiting_address=True), one.said(said)
    assert [n for n, text in enumerate(read) if text == S] == [n for n, text in enumerate(shop) if text == S] == gone
    assert gone != [0] or for_team(said[0]) == S and not one.marks[0]


def test_o_texto_da_casa_sai_sem_o_que_ela_sabe_dele_e_a_marca_dela_nao_devolve_nada(veil):
    one = veil(house=[("nome", "Ana Souza"), ("endereço", "Rua Belo Horizonte, 900"), ("complemento", "apto 31")])
    one.hide_talk(["meu nome é Lucila, Rua Goiás 12"])
    screen = "Pão Ana: R$ 1.061,20 (avisar (43) 99912-3456)\nWHATSAPP-261228-V52, rua belo horizonte, 900, Apto 31, 2026-12-29 09:00-12:00, CPF 123.456.789-09, falar com lucila"
    read = one.cover(screen)
    assert read == "Pão Ana: R$ 1.061,20 (avisar [dado omitido])\nWHATSAPP-261228-V52, [dado omitido], [dado omitido], 2026-12-29 09:00-12:00, CPF [dado omitido], falar com [dado omitido]"
    assert one.restore(read) == read
    assert "99912-3456" not in one.cover("43 99912-3456 2026-12-29") and one.cover("Contato: ana2026-12-29@exemplo.com") == one.cover("Contato: ana@exemplo.com") == "Contato: [dado omitido]"
    for answer, seen in (("casa", "Casa: entrega no portão azul do apto 12"), ("portão azul…", "Casa: entrega no [dado omitido] do apto 12"), ("portão azul.", "Casa: entrega no [dado omitido] do apto 12"), ("apto 12", "Casa: entrega no portão azul do [dado omitido]")):
        (told := veil()).hide_talk([answer], awaiting_address=True)
        told.fixed = "A casa faz pães."  # o que o texto fixo da casa já diz não é segredo dele
        assert told.cover("Casa: entrega no portão azul do apto 12") == seen
    from shopman.storefront.concierge.turn_veil import for_team
    assert for_team("me liga no (43) 99812-3456, são 200 pães") == "me liga no [telefone], são 200 pães"
    one.hide_talk(["Rua Acre 1, 10,50"])
    assert one.restore(E) == E and "Acre" not in one.cover("Entrega: Rua Acre 1")  # em dúvida, a loja não lê; e o texto da casa também não mostra
