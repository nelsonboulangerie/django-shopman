"""O recibo do que se fez e a pergunta à equipe (DEV-2026-2014): só se diz o que se fez, e nada do que o cliente perguntou se perde."""
import inspect
from importlib.util import find_spec

import pytest

from shopman.backstage.models import OperatorAlert
from shopman.shop.conversational.turn import Outcome
from shopman.shop.models import Shop
from shopman.storefront.concierge import order_amendment, service, verification
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    _claim_conversation,
    _create_inbound,
    conversation,
    ctx,
    customer,
    surface,
)

BAG, OUT, HOW, PAY, NOTE, OFF, MADE, OVER, LINK, TEAM, WHERE, UNIT = (
    "pôs na sacola", "tirou", "entrega ou retirada", "pagamento", "observação", "desconto", "pedido registrado", "cancelamento", "link", "equipe", "endereço", "complemento")

#: A frase e os recibos que a deixam sair (um basta).
SAYS = {
    "Coloquei na sua sacola.": {BAG}, "Pus dois pães para você.": {BAG}, "Pronto, adicionei 4 pães!": {BAG}, "Incluí mais um croissant para retirada.": {BAG},
    "Já guardei para você.": {BAG}, "Vou colocar 4 pães na sua sacola.": {BAG}, "Os pães foram adicionados à sacola.": {BAG}, "Separamos 2 ciabattas.": {BAG},
    "Os 4 pães já estão na sua sacola.": {BAG}, "Deixei 2 croissants na sacola.": {BAG}, "Sacola atualizada!": {BAG},
    "Tirei o pão da sacola.": {OUT}, "O croissant foi removido.": {OUT},
    "Mudei a retirada para as 10h.": {HOW}, "Anotei o seu endereço.": {WHERE}, "Anotei o complemento.": {UNIT}, "Entrega anotada, falta o endereço.": {HOW}, "Coloquei para entrega.": {HOW}, "Horário anotado.": {HOW},
    "Mudei o pagamento para Pix.": {PAY}, "Coloquei a observação de não fatiar.": {NOTE}, "Anotei a sua restrição.": {NOTE},
    "Apliquei o desconto.": {OFF}, "Consegui um preço melhor: apliquei 5%.": {OFF},
    "Registrei o seu pedido.": {MADE}, "Seu pedido foi registrado!": {MADE}, "Prontinho, pedido confirmado.": {MADE}, "Já fechei a sua encomenda.": {MADE},
    "Cancelei o seu pedido.": {OVER}, "Seu pedido foi cancelado.": {OVER}, "Te enviei o link da página.": {LINK},
    "Já perguntei à equipe.": {TEAM}, "Avisei a equipe.": {TEAM}, "Avisamos a equipe.": {TEAM}, "Acabei de falar com o gerente.": {TEAM}, "Pedi à cozinha para ver isso.": {TEAM},
    "Encaminhei a sua dúvida.": {TEAM}, "Vou perguntar ao pessoal.": {TEAM}, "Já repassei.": {TEAM}, "Levei a sua reclamação ao responsável.": {TEAM},
    "A equipe já está sabendo.": {TEAM}, "Sua pergunta já foi enviada.": {TEAM}, "Uma pessoa já foi avisada.": {TEAM}, "Mandei mensagem para o atendente.": {TEAM},
}
#: Cada ação que fez alguma coisa, com o que ela fez; as outras não dão recibo de nada.
DOES = {
    ("set_item", 4, ""): {BAG, OUT}, ("set_item", 0, ""): {OUT}, ("set_item", 4, "2030-01-02"): {BAG, OUT, HOW}, ("bring_site_cart", 0, ""): {BAG}, ("repeat_order", 0, ""): {BAG},
    ("receive", 0, ""): {HOW}, ("pay", 0, ""): {PAY}, ("note", 0, ""): {NOTE, OUT}, ("allergy", 0, ""): {NOTE}, ("discount", 0, ""): {OFF},
    ("place_order", 0, ""): {BAG, MADE, LINK}, ("cancel_order", 0, ""): {OVER}, ("confirm_change", 0, ""): {BAG, OUT, HOW, WHERE, UNIT}, ("pay_order", 0, ""): {PAY, LINK},
    ("send_link", 0, ""): {LINK}, ("ask_team", 0, ""): {TEAM}, ("call_person", 0, ""): {TEAM},
    ("look_day", 0, ""): set(), ("item_details", 0, ""): set(), ("review", 0, ""): set(), ("ask_cancel", 0, ""): set(), ("change_order", 0, ""): set()}


def _receipts():
    assert find_spec("shopman.storefront.concierge.turn_receipts"), "a tabela dos recibos ainda não mora no repositório"
    from shopman.storefront.concierge import turn_receipts

    return turn_receipts


def _open(conversation, text):  # noqa: F811
    assert "redact" in inspect.signature(verification.open_for).parameters, "a pergunta ainda se resume antes de ir à equipe"
    return verification.open_for(conversation, text, actor="concierge", redact=str)


@pytest.mark.parametrize("ok", [True, False])
@pytest.mark.parametrize("action", DOES)
def test_cada_frase_so_sai_com_o_recibo_da_acao_que_a_fez(action, ok):
    table, (name, quantity, day) = _receipts(), action
    did = table.given(name, {"quantity": quantity, "day": day}, Outcome(ok))
    assert did == (DOES[action] if ok else set())
    wrong = {said: table.unbacked(said, did, set()) for said, needs in SAYS.items() if bool(table.unbacked(said, did, set())) == bool(needs & did)}
    assert not wrong


def test_a_tela_sustenta_a_coisa_feita_mas_nunca_o_aviso_a_equipe():
    table = _receipts()
    assert table.unbacked("Seu pedido está registrado.", set(), {MADE}) == []
    for said in ("Registrei o seu pedido.", "Já perguntei à equipe.", "Sua pergunta já está com a equipe."):
        assert table.unbacked(said, set(), set(DOES[("place_order", 0, "")]) | {HOW, PAY, NOTE}), said


@pytest.mark.parametrize("said", [
    "Temos ciabatta hoje.", "Gostaria que eu chamasse a equipe?", "Ainda não avisei a equipe.", "Não coloquei nada na sacola.", "Seria para entrega ou retirada?",
    "Quem pode decidir diferente é a equipe.", "Encontrei dois pães com esse nome.", "Posso colocar 4 pães na sacola?", "Retirada hoje, então. Qual horário?",
    "O pedido só fica confirmado depois do pagamento.", "Nossa equipe prepara os pães de madrugada."])
def test_o_que_nao_diz_que_se_fez_sai_sem_recibo(said):
    assert _receipts().unbacked(said, set(), set()) == []


@pytest.fixture
def opened(db, surface, service_hours_clock):  # noqa: F811
    store = Shop.load()
    store.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
    store.save(update_fields=["opening_hours"])


def test_a_pergunta_comprida_chega_inteira_ou_ninguem_a_recebeu(opened, conversation):  # noqa: F811
    asked = "Vocês fazem bolo de aniversário com recheio de frutas e cobertura de chantilly para o salão da minha filha na próxima quinta-feira depois do almoço, e conseguem fazer sem açúcar?"
    assert _open(conversation, asked) and asked in OperatorAlert.objects.get().message
    assert _open(conversation, "pão " * 200) is None and "pão pão" not in OperatorAlert.objects.get().message


def test_a_sexta_pergunta_nao_some_calada(opened, conversation):  # noqa: F811
    for n in range(verification.MAX_QUESTIONS):
        assert _open(conversation, f"Vocês fazem bolo com {n + 1} andares?")
    assert _open(conversation, "E com vela?") is None
    assert _open(conversation, "Vocês fazem bolo com 2 andares?")  # a que a equipe já tem continua recebida
    assert verification.open_for(conversation, "E com vela?") is None  # também para quem não limpa a pergunta antes


def test_sem_o_cartao_ninguem_recebeu(opened, conversation, monkeypatch):  # noqa: F811
    monkeypatch.setattr("shopman.shop.adapters.alert.create", lambda *args, **kwargs: 1 / 0)
    assert _open(conversation, "Tem estacionamento?") is None and not OperatorAlert.objects.exists()


@pytest.mark.django_db
def test_a_previa_de_uma_mudanca_nao_se_grava_depois_que_a_equipe_assumiu(conversation):  # noqa: F811
    _create_inbound(conversation, "muda para as 10h", "previa-1")
    claimed = _claim_conversation(conversation)
    type(conversation).objects.filter(pk=conversation.pk).update(turn_fence=99)
    try:
        order_amendment._set_pending(claimed, {"order_ref": "X"})
    except service.TurnRevoked:
        pass
    conversation.refresh_from_db()
    assert order_amendment.PENDING_FLAG not in (conversation.flags or {})
