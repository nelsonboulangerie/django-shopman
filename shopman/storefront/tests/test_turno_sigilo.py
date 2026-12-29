"""O sigilo do turno (DEV-2026-1811): a IA lê a fala como a redação de hoje a deixa, e a marca manda a loja ler a mensagem original."""
import ast
import random
import re
from importlib.util import find_spec
from pathlib import Path

import pytest

E, T, M, A, G, N = "[endereço omitido]", "[telefone omitido]", "[e-mail omitido]", "[alergia: detalhe omitido]", "[pedido omitido]", "[nome omitido]"
F, R = "[dado financeiro ou segredo omitido]", "[redacted]"
S = "[mensagem não lida: falava de senha, número de cartão ou código]"


@pytest.fixture
def veil(monkeypatch):
    def build(*args, **kwargs):
        assert find_spec("shopman.storefront.concierge.turn_veil"), "o sigilo do turno ainda não mora no repositório"
        from shopman.storefront.concierge import effect_site, turn_veil
        monkeypatch.setattr(effect_site, "_product_words", lambda: frozenset({"croissant"}))  # o cardápio, sem o banco
        return turn_veil.Veil(*args, **kwargs)
    return build


DATA = ["meu nome é Lucila Prado", "aqui é a Marta", "Rua Piauí 900", "av. Brasil, 12", "Rua 10 de Dezembro 45", "rua sexta 45", "Rua Bela Quinta 45", "(43) 99912-3456", "43 99912 3456", "ana.b@x.com",
        "pix@gmail.com", "cpf 123.456.789-09", "cpf: 12345678909", "cep: 86020-060", "meu endereço: Rua Piauí 900", "tenho alergia a amendoim", "meu pix é joana silva", "pix joana silva",
        "pix chave ana@x.com", "https://x.com/a?b=1 ", "pedido 48291", "para Ana Souza", "sexta.silva@x.com", "Rua Piauí 900 (10:30h)", "pix 100 reais"]
GONE = ["tenho diabetes", "sou católica", "meu filho de 4 anos"]  # some sem volta
PLAIN = ["oi", "quero 2 croissants", "pago no pix", "no cartão", "amanhã às 10h", "dia 20", "29/12", "sexta-feira", "quero 200", "o pão Ana", "não chegou", "WHA-281226-M50"]
GLUE = [" ", " ", ", ", " e ", "\n", ". ", "  ", " - ", "? ", "; ", ",", " (", ") "]
OURS = {"nome": "Ana Souza"}


def _messages() -> list[str]:
    """Doze mil falas montadas e todos os textos das perguntas de ouro e dos testes da Concierge deste repositório."""
    draw, here = random.Random(1811), Path(__file__).parent
    made = ["".join(draw.choice(DATA * 2 + GONE + PLAIN * 3) + draw.choice(GLUE) for _ in range(draw.randint(1, 5))).strip() for _ in range(12000)]
    files = [*here.glob("test_concierge*.py"), *here.glob("test_turno*.py")]
    kept = [node.value for file in files for node in ast.walk(ast.parse(file.read_text())) if isinstance(node, ast.Constant) and isinstance(node.value, str)]
    return [text.replace("\0", " ") for text in dict.fromkeys([*made, *kept, *re.findall(r'"([^"]{3,})"', (here.parent / "concierge/golden_faq.json").read_text())]) if len(text) < 2000]


@pytest.mark.parametrize("answering", [False, True])
def test_em_toda_mensagem_a_ia_le_o_de_hoje_e_a_loja_le_o_que_o_leitor_de_hoje_le_ou_pergunta(veil, monkeypatch, answering):
    one = veil(house=OURS.items())
    from types import SimpleNamespace

    from shopman.storefront.concierge import model_reader, turn_address
    from shopman.storefront.concierge import observation_privacy as privacy
    from shopman.storefront.concierge.turn_veil import _GONE, _READERS, HELD, MARK
    monkeypatch.setattr(model_reader, "address_detail_pending", lambda conversation: answering)
    readers = {mark: [form for kind, form in _READERS if kind == mark] for mark, _ in _READERS}
    compared = 0
    for said in _messages():
        one.known.clear()
        read = one.hide_talk([said], awaiting_address=answering)[0]
        if read == S:
            continue
        with privacy.known_names(*OURS.values()):
            today = model_reader.reading_text(SimpleNamespace(), said)  # o que a IA de hoje lê
            shown, doubt = turn_address.shown(said, E)
            if answering:  # some só o que é endereço, ou talvez seja; o resto passa pela mesma redação
                today = privacy.redact_observation_text(shown, names=OURS.values()).text
                assert not re.search(r"(?i)(?:piau|brasil|dezembro|bela quinta)", read), (said, read)
        paid = [name for name, word in (("Pix", "pix"), ("Cartão", "cart[aã]o|cr[eé]dito|d[eé]bito|link")) if re.search(rf"(?i)\b(?:{word})\b", said)]
        assert read == today + HELD * (answering and doubt) + (f" (a loja leu: forma de pagamento {paid[0]})" if F in today and len(paid) == 1 else ""), (said, read, today)
        assert answering or one.hide(said) == today, said  # sem o fato: só a redação
        assert [mark for mark, _ in one.marks[-1]] == MARK.findall(today), (said, one.marks)
        for mark, value in ((mark, value) for mark, value in one.marks[-1] if value is not None):
            compared += 1
            if answering and mark == E and shown != said:
                assert value == turn_address.told(said, doubt=True), (said, value)
            else:
                assert value in said and (mark == N or any(value in m[0] for form in readers[mark] for m in form.finditer(said))), (said, mark, value)
            assert mark not in _GONE and not any(form.search(value) for form in _GONE.values()), (said, value)
    assert compared > 10000


@pytest.mark.parametrize(("said", "read", "back"), [
    # As leituras do #6150, com este contrato.
    ("Rua Piauí, 900\nmeu filho de 4 anos, ana@x.com", f"{E} [referência a menor omitida], {M}", {E: "Rua Piauí, 900", M: "ana@x.com"}),
    ("Rua Piauí 900 (29/12/2026)", E, {E: "Rua Piauí 900 (29/12/2026)"}), ("Rua X 12 [fundos]", E, {E: "Rua X 12 [fundos]"}), ("Rua Jardim Meio Dia 20", E, {E: "Rua Jardim Meio Dia 20"}),
    ("Rua X 123, 10:30", f"{E}:30", {E: None}), ("Rua X 123, 10h30", E, {E: "Rua X 123, 10h30"}), ("Rua Belo Horizonte amanhã às 10h", E, {E: "Rua Belo Horizonte amanhã às 10h"}),  # a hora escondida, a Concierge pergunta
    ("boa! entrega amanhã 2 croissants na rua pernambuco 310?", f"boa! entrega amanhã 2 croissants na {E}?", {E: "rua pernambuco 310"}),
    ("meu endereço: Rua Piauí 900", f"meu endereço={R}", {R: "Rua Piauí 900"}), ("me liga às 11 99912-3456", f"me liga às {T}", {T: "11 99912-3456"}),
    ("sou católica e meu email é ana.souza@exemplo.com", f"[dado sensível omitido]{M}", {"[dado sensível omitido]": None}), ("Rua Piauí 900,maria@x.com", f"{E},{M}", {E: "Rua Piauí 900", M: "maria@x.com"}),
    ("cadê o pedido WHA-281226-M50?", f"cadê o {G}?", {G: "pedido WHA-281226-M50"}), ("cep 86020-060", f"cep {T}", {T: "86020-060"}),
    # A forma de pagamento que a redação leva junto volta como fato da loja, só com o nome dela.
    ("pago no pix", "pago no pix", {}), ("Pix então", f"{F} (a loja leu: forma de pagamento Pix)", {}), ("pago no cartão agora, ok?", f"pago no {F}, ok? (a loja leu: forma de pagamento Cartão)", {}),
    ("pix ou cartão, tanto faz", f"{F}, tanto faz", {}), ("meu pix é joana@x.com", f"meu {F}.com (a loja leu: forma de pagamento Pix)", {}), ("vocês aceitam pix?", "vocês aceitam pix?", {}),
    # A alergia chega à cozinha, de quem for; encostada na crença, não volta, e a loja pergunta.
    ("meu filho de 4 anos é alérgico a leite", f"[referência a menor omitida] é {A}", {A: "alérgico a leite"}), ("tenho alergia a leite e sou católica", f"tenho {A}", {A: None}),
    # Duas marcas iguais, ou mais achados que marcas, não valem nada: a loja pergunta.
    ("Rua Piauí 900, ou Rua Goiás 12", f"{E}, ou {E}", {E: None}), ("cep 86020-060, me liga 43 99912-3456", f"cep {T}, me liga {T}", {T: None}),
    ("[endereço omitido]", E, {E: None}), ("[endereço omitido] Rua Piauí 900", f"{E} {E}", {E: None})])
def test_o_que_a_ia_le_e_o_que_a_marca_devolve(veil, said, read, back):
    one = veil()
    assert one.hide_talk([said])[0] == read and one.said([said]) == [said]
    assert {mark: one.restore(mark) for mark in back} == {mark: value or mark for mark, value in back.items()}


@pytest.mark.parametrize(("said", "read"), [
    ("apto 71", E), ("é na pernambuco", E), ("1340, apartamento 902, Higienópolis, o cep é 86015-010", E), ("sem complemento", E), ("apto 12 amanhã às 10h", f"{E} amanhã às 10h"),
    ("apto 12, e põe mais um croissant", f"{E}, e põe mais um croissant"), ("apto 12,  bloco b e pago no pix", f"{E} e pago no pix")])
def test_a_resposta_do_endereco_some_como_hoje_e_segue_sumida_na_mensagem_seguinte(veil, said, read):
    from types import SimpleNamespace

    from shopman.storefront.concierge import model_reader
    first = veil()
    from shopman.storefront.concierge.turn_veil import awaited
    with pytest.MonkeyPatch.context() as house:
        house.setattr(model_reader, "address_detail_pending", lambda conversation: True)
        assert first.hide_talk([said], awaiting_address=awaited(SimpleNamespace()))[0] == read
        assert model_reader.reading_text(SimpleNamespace(), said).startswith(E)  # o atendimento de hoje também o esconde
    assert first.restore(E) == re.split(", e | e pago| amanhã", said)[0].replace("  ", " ").removeprefix("é ")  # só o que se grava perde o verbo; a fala segue escondida inteira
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
    (["passa no cartão 4111 1111 1111 1111"], [0]), (["A" * 40], [0]), (["código 482913"], [0]), (["quero 4000", "3000"], []), (["código ABCDEFGHIJKLMNOP1234."], [0]), (["cartão 4111, 1111, 1111, 1111"], [0]), (["https://x.com/" + "a" * 40], [])], ids=str)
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
    assert "99912-3456" not in one.cover("43 99912-3456 2026-12-29") and one.cover("Contato: ana2026-12-29@exemplo.com") == "Contato: [dado omitido]"
    for answer, seen in (("casa", "Casa: entrega no portão azul do apto 12"), ("portão azul.", "Casa: entrega no [dado omitido] do apto 12"), ("apto 12", "Casa: entrega no portão azul do [dado omitido]")):
        (told := veil()).hide_talk([answer], awaiting_address=True)
        told.fixed = "A casa faz pães."  # o que o texto fixo da casa já diz não é segredo dele
        assert told.cover("Casa: entrega no portão azul do apto 12") == seen
    from shopman.storefront.concierge.turn_veil import for_team
    assert for_team("me liga no (43) 99812-3456, são 200 pães") == "me liga no [telefone], são 200 pães"
