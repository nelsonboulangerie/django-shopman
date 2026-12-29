"""Cada alimento que ele cita tem resposta (DEV-2026-2032): o que a casa declara, ou que ela não tem a informação, com uma pessoa. Nunca silêncio."""
import random
from itertools import permutations

import pytest
from shopman.offerman.models import Product

from shopman.shop.services import attributes
from shopman.storefront.presentation.allergen_language import unknown_foods
from shopman.storefront.tests.test_concierge_engine import SKU, conversation, ctx, customer, surface  # noqa: F401
from shopman.storefront.tests.test_turno_loja import shop  # noqa: F401

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures("service_hours_clock")]
NOTICE, DECLARED = "Nossa cozinha usa trigo, leite, ovos e amendoim.", "Pão Francês, alérgenos declarados: trigo."
#: O que ele diz, e o que a casa tem declarado disso: ``True``, está no aviso ou no item; ``False``, ela não tem a informação.
FOODS = {"leite": True, "ovo": True, "kiwi": False, "pêssego": False, "látex": False}
TELLS = {"list": "minha filha é alérgica a {}", "ask": "ele tem {}? ela também não pode", "limit": "não pode comer {}", "short": "e {}, tem?"}


@pytest.fixture
def talk(shop):  # noqa: F811
    """Uma conversa: cada fala é uma mensagem, e a memória da loja é uma só."""
    attributes.set(product := Product.objects.get(sku=SKU), "alergenos", ["trigo"], save=False)
    product.save()
    first = shop("oi")

    def house(said):
        heard = shop(said)
        heard.veil.known = first.veil.known
        heard._warned = heard.restricted()
        return heard

    def hear(said, **args):
        return house(said).run("allergy", args)
    hear.house = house
    return hear


def _answered(told, foods):
    for food in foods:
        assert food in told.verbatim.lower() if FOODS[food] is False else food[:3] in told.verbatim.lower() or DECLARED in told.verbatim, (food, told.verbatim)
    silent = [food for food in foods if not FOODS[food]]
    assert bool(told.handoff) is bool(silent), told
    said = told.verbatim.partition("Sobre ")[2].partition(", a casa não tem essa informação")[0]
    assert all(food in said for food in silent) and not any(food in said for food in foods if FOODS[food]), told.verbatim


@pytest.mark.parametrize("tell", ["list", "limit"])
@pytest.mark.parametrize("items", [{}, {"items": [SKU]}], ids=["sem item", "com item"])
def test_na_mesma_mensagem_cada_alimento_tem_resposta_em_qualquer_ordem(talk, tell, items):
    for foods in permutations(("leite", "kiwi", "ovo")):
        _answered(talk(TELLS[tell].format(f"{foods[0]}, {foods[1]} e {foods[2]}"), **items), foods)
    _answered(talk(TELLS[tell].format("kiwi, pêssego e látex"), **items), ("kiwi", "pêssego", "látex"))


@pytest.mark.parametrize("tell", TELLS)
@pytest.mark.parametrize("before", [("leite",), ("kiwi",), ("leite", "ovo"), ("leite", "pêssego"), ("kiwi", "pêssego")], ids="+".join)
def test_em_outra_mensagem_o_segundo_e_o_terceiro_tambem_tem(talk, tell, before):
    for food in before:
        talk(TELLS["list"].format(food), items=[SKU])
    for food in set(FOODS) - set(before):
        told = talk(TELLS[tell].format(food), items=[SKU])
        _answered(told, [food])


def test_a_baguete_de_quem_contou_kiwi_tambem_nao_tem_a_informacao(talk):
    talk("minha filha é alérgica a leite e kiwi", items=[SKU])
    told = talk("e esse outro, ela pode?", items=[SKU])
    assert DECLARED in told.verbatim and "Sobre kiwi, a casa não tem" in told.verbatim and told.handoff


def test_o_alimento_que_a_ia_aponta_so_conta_se_ele_o_escreveu(talk):
    assert "Sobre aquela frutinha verde, a casa" in talk("aquela frutinha verde me dá coceira, sou alérgica", foods="aquela frutinha verde, manga").verbatim
    assert "manga" not in talk("sou alérgica a leite", foods="leite, manga").verbatim


def test_o_nome_do_item_nao_vira_alergia_e_a_queixa_dele_vira(shop):  # noqa: F811
    Product.objects.create(sku="BGG", name="Baguete Gergelim", base_price_q=1800, is_published=True, is_sellable=True)
    assert shop("2 baguetes de gergelim pra hoje, pago no cartão").unheard(set()) == ""
    assert "gergelim" in shop("minha filha incha com baguete de gergelim").unheard(set())


def test_quem_ja_contou_uma_restricao_e_cita_outro_alimento_nao_ouve_so_a_ia(talk, shop):  # noqa: F811
    assert shop("ele tem kiwi?").unheard(set()) == ""  # sem restrição, é pergunta de produto
    talk("minha filha é alérgica a leite")
    for said, cited in (("ele tem kiwi?", "kiwi"), ("e ovo, tem?", "ovos"), ("leva leite?", ""), ("quero 2 pães franceses pra amanhã", "")):
        nag = talk.house(said).unheard(set())
        assert cited in nag if cited else nag == "", (said, nag)


@pytest.mark.parametrize("said", ["minha filha de 5 anos é alérgica a leite", "tenho alergia a amendoim, posso comer o pão?", "e a baguete, posso?", "sou celíaca, tem glúten?",
                                  "oi! quero 2 ciabatta pra hoje 16h, retiro aí\nmeu filho é alérgico a leite, tá?", "bom dia, tudo bem? minha sogra tem intolerância à lactose, o que vocês têm sem leite?",
                                  "é grave, ela pode passar mal só com o contato", "me enganei, leite pode"])
def test_fala_sem_alimento_novo_nao_inventa_um(said):
    assert unknown_foods(said, {"ciabatta", "baguete"}) == []


WARNS = ("", "lembrando que ", "só lembrando que ", "avisando que ", "não esquece que ", "só pra constar, ", "só pra constar ", "coloca 1 baguete também. lembrando que ", "ah, e ")
AFTER = ("ele é alérgico a {}", "ela tem alergia a {}", "ele não pode comer {}", "minha filha é intolerante a {}", "tenho alergia grave a {}", "alergia: {}", "ele passa mal com {}", "ela passou mal depois de comer {}")
#: Outras orações da mesma fala, cheias de verbo comum, e o gatilho que não diz de quê: nada disto é alimento.
AROUND = ("sim, é alergia grave", "é alergia grave", "tenho alergia", "é alérgico, tá", "mas já vou adiantando", "coloca 1 baguete também", "quero 2 ciabattas pra amanhã", "vou buscar às 15h",
          "posso passar aí depois", "manda entregar em casa", "tem troco pra 50?", "pode ser no pix", "obrigada pela paciência", "a entrega não pode atrasar", "não posso buscar cedo", "que horas vocês fecham?",
          "separa pra mim", "ela pode passar mal só com o contato", "deixa na portaria", "confirma pra mim?", "não esquece o troco", "faz um embrulho bonito")
BEFORE = ("{} me faz mal", "{} faz mal pra ele", "{} não posso comer", "{} me faz mal, tenho alergia")


def test_o_aviso_na_frente_nunca_vira_alimento_e_o_desconhecido_sempre_se_diz():
    """Sorteio: o alimento antes ou depois do gatilho, ou nos dois, conhecido ou não, com qualquer aviso na frente."""
    draw, known, strange = random.Random(2032), ("leite", "ovo", "amendoim", "soja"), ("kiwi", "pêssego", "tamarindo", "morango")
    for _ in range(2000):
        foods = draw.sample(known + strange, draw.randint(1, 3))
        listed = ", ".join(foods[:-1]) + " e " + foods[-1] if len(foods) > 1 else foods[0]
        said = draw.choice(WARNS) + draw.choice(AFTER + BEFORE).format(listed)
        if draw.random() < 0.3:  # os dois lados na mesma fala
            foods = [*foods, more := draw.choice([food for food in known + strange if food not in foods])]
            said += draw.choice((" e ", ", ", ". ")) + draw.choice(AFTER).format(more)
        assert sorted(unknown_foods(said, {"ciabatta", "baguete"})) == sorted(food for food in foods if food in strange), said


def test_so_se_diz_o_alimento_que_a_fala_liga_a_alergia():
    """Sorteio: orações com e sem ligação, em qualquer ordem. O ligado sempre se diz; o que não está ligado, nunca."""
    draw, known, strange = random.Random(174), ("leite", "ovo", "amendoim", "soja"), ("kiwi", "pêssego", "tamarindo", "farinha de linhaça", "frutas vermelhas")
    for _ in range(2000):
        foods = draw.sample(known + strange, draw.randint(0, 2))
        clauses = draw.sample(AROUND, draw.randint(1, 4)) + ([draw.choice(AFTER + BEFORE).format(" e ".join(foods))] if foods else [])
        draw.shuffle(clauses)
        said = "".join(clause + draw.choice((". ", ": ", "; ", "\n", "! ")) for clause in clauses)
        assert sorted(unknown_foods(said, {"ciabatta", "baguete"})) == sorted("linhaça" if "linhaça" in food else food for food in foods if food in strange), said


@pytest.mark.parametrize("said", ["o kiwi que comi com leite me fez mal", "kiwi me da coceira leite me faz mal", "não pode comer kiwi é alérgico a leite"])
def test_na_duvida_o_alimento_nunca_se_cala(said):
    assert "kiwi" in " ".join(unknown_foods(said))


@pytest.mark.parametrize("first", ["", "sim, é alergia grave. mas já vou adiantando: "])
def test_o_alimento_que_a_casa_conhece_nao_leva_a_conversa_a_equipe(talk, first):
    told = talk(first + "coloca 1 ratatouille tambem. lembrando que ele é alergico a leite", items=[SKU])
    assert "Sobre" not in told.verbatim and "lembrando" not in told.verbatim and "não tem essa informação" not in told.verbatim and not told.handoff, told
