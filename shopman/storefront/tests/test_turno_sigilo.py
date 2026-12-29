"""O sigilo do turno (DEV-2026-1811): a IA lê a fala como a redação de hoje a deixa, e a marca vale o trecho exato que ela escondeu."""
import random
import re
from importlib.util import find_spec

import pytest

E, T, M, A, G = "[endereço omitido]", "[telefone omitido]", "[e-mail omitido]", "[alergia: detalhe omitido]", "[pedido omitido]"
S = "[mensagem não lida: falava de senha, número de cartão ou código]"


@pytest.fixture
def veil(monkeypatch):
    def build(*args, **kwargs):
        assert find_spec("shopman.storefront.concierge.turn_veil"), "o sigilo do turno ainda não mora no repositório"
        from shopman.storefront.concierge import effect_site, turn_veil
        monkeypatch.setattr(effect_site, "_product_words", lambda: frozenset({"croissant"}))  # o cardápio, sem o banco
        return turn_veil.Veil(*args, **kwargs)
    return build


#: O que ele escreve, e o miolo que a IA nunca pode ver.
DATA = [("meu nome é Lucila Prado", "Prado"), ("aqui é a Marta", "Marta"), ("Rua Piauí 900", "Piauí"), ("av. Brasil, 12", "Brasil"), ("Rua 10 de Dezembro 45", "Dezembro"),
        ("rua sexta 45", "rua sexta"), ("Rua Bela Quinta 45", "45"), ("(43) 99912-3456", "3456"), ("43 99912 3456", "3456"), ("ana.b@x.com", "ana.b"), ("pix@gmail.com", "gmail"),
        ("cpf 123.456.789-09", "456"), ("cpf: 12345678909", "456"), ("cep: 86020-060", "86020"), ("meu endereço: Rua Piauí 900", "Piauí"), ("tenho alergia a amendoim", "amendoim"),
        ("meu pix é joana silva", "joana"), ("pix joana silva", "joana"), ("pix chave ana@x.com", "ana@"), ("https://x.com/a?b=1 ", "x.com"), ("pedido 48291", "48291"), ("para Ana Souza", "Souza")]
GONE = [("tenho diabetes", "diabetes"), ("sou católica", "católica"), ("meu filho de 4 anos", "filho")]  # some sem volta
PLAIN = ["oi", "quero 2 croissants", "pago no pix", "no cartão", "amanhã às 10h", "dia 20", "29/12", "sexta-feira", "quero 200", "o pão Ana", "não chegou", "WHA-281226-M50"]
GLUE = [" ", " ", ", ", " e ", "\n", ". ", "  ", " - ", "? ", "; ", ",", " (", ") "]


@pytest.mark.parametrize("answering", [False, True])
def test_por_sorteio_a_marca_vale_letra_por_letra_o_que_a_redacao_escondeu(veil, answering):
    draw = random.Random(1811)
    for _ in range(6000):
        parts = [draw.choice(DATA * 2 + GONE + [(plain, "") for plain in PLAIN * 3]) for _ in range(draw.randint(1, 5))]
        said = "".join(part + draw.choice(GLUE) for part, _ in parts).strip()
        one = veil(house=[("nome", "Ana Souza")], visible_orders=["WHA-281226-M50"])
        from shopman.storefront.concierge.observation_privacy import redact_observation_text
        from shopman.storefront.concierge.turn_veil import MARK
        read = one.hide_talk([said], awaiting_address=answering)[0]
        if read == S:  # "no cartão, cpf 123...": o número vem depois da palavra
            continue
        marks, today = one.marks[-1], redact_observation_text(said, names=["Ana Souza"]).text
        in_sight = lambda core, text: re.search(rf"(?<!\w){re.escape(core)}(?!\w)", MARK.sub(" ", text))  # noqa: E731
        assert not [core for _, core in parts if core and in_sight(core, read) and not in_sight(core, today)], (said, read, today)
        assert MARK.findall(read) == [mark for mark, _ in marks], (said, read, marks)
        values, form = iter(marks), ""
        for piece in re.split(f"({MARK.pattern})", read):  # cada trecho de volta no lugar da marca dele refaz a fala dele
            value = next(values)[1] if MARK.fullmatch(piece) else piece.replace("=", ":")
            form += ".*?" if value is None else r"\s*".join(map(re.escape, "".join(value.replace("=", ":").split()))) + r"\s*"
        assert re.fullmatch(r"\s*" + form, said.replace("=", ":"), re.S), (said, read, marks)
        assert not re.search("diabetes|católica|filho", " ".join(value or "" for _, value in marks)), (said, marks)


@pytest.mark.parametrize(("said", "read", "back"), [
    # As leituras do #6150, com este contrato.
    ("Rua Piauí, 900\nmeu filho de 4 anos, ana@x.com", f"{E} [referência a menor omitida], {M}", {E: "Rua Piauí, 900", M: "ana@x.com"}),
    ("meu filho de 4 anos\nRua Piauí, 900, ana@x.com", f"[referência a menor omitida] {E}, {M}", {E: "Rua Piauí, 900", M: "ana@x.com"}),
    ("Rua Piauí 900 (29/12/2026)", f"{E} (29/12/2026)", {}), ("Rua Piauí 900 (10 horas)", f"{E} (10 horas)", {}), ("Rua Piauí 900 (dia 20)", f"{E} (dia 20)", {}),
    ("ana@pix.com e pix é pix@gmail.com", f"{M} e [dado financeiro ou segredo omitido].com", {M: "ana@pix.com", "[dado financeiro ou segredo omitido]": None}),
    ("sou católica e meu email é ana.souza@exemplo.com", f"[dado sensível omitido]{M}", {"[dado sensível omitido]": None, M: None}),
    ("quero 200 29/12", "quero 200 29/12", {}), ("Rua Piauí 900,maria@x.com", f"{E},{M}", {E: "Rua Piauí 900", M: "maria@x.com"}),
    ("passa no cartão 1000 pães", "passa no [dado financeiro ou segredo omitido]", {}),
    ("Rua Belo Horizonte amanhã às 10h", f"{E} amanhã às 10h", {E: "Rua Belo Horizonte"}), ("Rua Sexta 45", E, {E: "Rua Sexta 45"}),
    # Pix e cartão sem valor ficam, e a redação recomeça depois.
    ("pago no pix hoje, Rua Piauí 900", f"pago no pix hoje, {E}", {}), ("no cartão de crédito quero 2 croissants", "no cartão de crédito quero 2 croissants", {}),
    # O número do próprio pedido, à vista; o de outro, não.
    ("cadê o pedido WHA-281226-M50?", "cadê o pedido WHA-281226-M50?", {}), ("cadê o pedido WHA-281226-X99?", f"cadê o {G}?", {G: "pedido WHA-281226-X99"}),
    # A alergia chega à cozinha, de quem for; encostada na crença, não volta, e a loja pergunta.
    ("meu filho de 4 anos é alérgico a leite", f"[referência a menor omitida] é {A}", {A: "alérgico a leite"}), ("tenho alergia a leite e sou católica", f"tenho {A}", {A: None}),
    # Duas marcas iguais na mesma mensagem não valem nada.
    ("Rua Piauí 900, ou Rua Goiás 12", f"{E}, ou {E}", {E: None}), ("cep 86020-060, me liga 43 99912-3456", f"cep {T}, me liga {T}", {T: None}),
    ("[endereço omitido]", "endereço omitido", {E: None}), ("quero:\n - Baguete\n - Croissant hoje", "quero: - Baguete - Croissant hoje", {})])
def test_o_que_a_ia_le_e_o_que_a_marca_devolve(veil, said, read, back):
    one = veil(visible_orders=["WHA-281226-M50"])
    assert one.hide_talk([said])[0] == read and one.said([said]) == [said]
    assert {mark: one.restore(mark) for mark in back} == {mark: value or mark for mark, value in back.items()}


@pytest.mark.parametrize(("said", "read"), [
    ("apto 71", E), ("é na pernambuco", E), ("1340, apartamento 902, Higienópolis, o cep é 86015-010", E), ("sem complemento", E), ("apto 12 amanhã às 10h", E),
    ("apto 12, e põe mais um croissant", f"{E}, e põe mais um croissant"), ("apto 12,  bloco b e pago no pix", f"{E} e pago no pix")])
def test_a_resposta_do_endereco_some_como_hoje_e_segue_sumida_na_mensagem_seguinte(veil, said, read):
    from types import SimpleNamespace

    from shopman.storefront.concierge import model_reader
    first = veil()
    from shopman.storefront.concierge.turn_veil import awaited
    with pytest.MonkeyPatch.context() as house:
        house.setattr(model_reader, "address_detail_pending", lambda conversation: True)
        assert first.hide_talk([said], awaiting_address=awaited(SimpleNamespace()))[0] == read
        assert model_reader.reading_text(SimpleNamespace(), said).startswith(E)  # a mesma máscara do atendimento de hoje
    assert first.restore(E) == re.split(", e | e pago", said)[0]
    then = veil(first.known)
    assert then.hide_talk([said, "obrigada"]) == [read, "obrigada"] and then.restore(E) == first.restore(E)


def test_a_marca_de_outra_mensagem_nao_escolhe_entre_dois_trechos_diferentes(veil):
    one = veil()
    for talk, back in ((["Rua Piauí 900, me liga 43 99912-3456", "ou melhor, Rua Goiás 12", "não, deixa no primeiro mesmo"], f"{E} / 43 99912-3456"),
                       (["Rua Piauí 900, me liga 43 99912-3456", "ou melhor, Rua Goiás 12"], "Rua Goiás 12 / 43 99912-3456"),  # a desta mensagem vale
                       (["43 99912-3456", "Rua Piauí 900", "43 98888-0000, rua  piaui 900", "às 10h"], f"rua  piaui 900 / {T}"), ([], f"{E} / {T}"),
                       (["Rua Piauí 900", "Rua Goiás 12 ou, Rua Acre 3"], f"{E} / {T}")):  # a última tem duas: nem a de antes serve
        one.hide_talk(talk)
        assert one.restore(f"{E} / {T}") == back
    one.hide_talk(["Rua Piauí 900"])
    assert one.hide("sou a Marta, Rua Acre 3") == f"sou a [nome omitido], {E}" and one.restore(E) == "Rua Piauí 900"  # um texto avulso não troca as marcas


@pytest.mark.parametrize(("said", "gone"), [
    (["esqueci a senha quero 200 pães"], [0]), (["1111222233334444", "2 pães"], [0]), (["3782 822463 10005"], [0]), (["3782 8224 6310 005"], [0]), (["cartão é 1 2 3", "cartão 1234  5678"], [0, 1]),
    (["passa no cartão 4111 1111 1111 1111"], [0]), (["A" * 40], [0]), (["código 482913"], [0]), (["quero 4000", "3000"], []), (["https://x.com/" + "a" * 40], [])], ids=str)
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
    for answer, seen in (("casa", "A casa entrega no apto 12"), ("apto 12", "A casa entrega no [dado omitido]")):  # a palavra comum não apaga o texto fixo
        (told := veil()).hide_talk([answer], awaiting_address=True)
        assert told.cover("A casa entrega no apto 12") == seen
    from shopman.storefront.concierge.turn_veil import for_team
    assert for_team("me liga no (43) 99812-3456, são 200 pães") == "me liga no [telefone], são 200 pães"
