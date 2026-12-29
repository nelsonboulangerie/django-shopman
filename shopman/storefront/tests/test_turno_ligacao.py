"""O atendimento pelo turno novo (DEV-2026-1815): da mensagem que chega à resposta que sai, com a IA roteirizada."""
import json
from copy import deepcopy
from datetime import timedelta
from importlib.util import find_spec
from types import SimpleNamespace

import pytest
from django.utils import timezone
from shopman.orderman.models import Order, Session
from shopman.stockman.models import Quant

from shopman.backstage.models import OperatorAlert
from shopman.backstage.projections.alerts import handoff_cards
from shopman.shop import ai
from shopman.shop.models import Conversation, Shop
from shopman.shop.models import ConversationMessage as Message
from shopman.storefront.concierge import service
from shopman.storefront.concierge.tools import public_site_url
from shopman.storefront.tests.test_concierge_engine import (  # noqa: F401
    SKU,
    _binding,
    _create_inbound,
    _tomorrow,
    conversation,
    customer,
    outbox,
    surface,
)

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("service_hours_clock")]


def _turn_run():
    assert find_spec("shopman.storefront.concierge.turn_run"), "o atendimento ainda não passa pelo turno novo"
    from shopman.storefront.concierge import turn_run

    return turn_run


def do(*actions, **more):
    return json.dumps({"actions": [{"do": name, **args} for name, args in actions], "enough": True, **more})


def say(text, **more):
    return json.dumps({"say": text, **more})


@pytest.fixture
def talk(conversation, outbox, monkeypatch):  # noqa: F811
    """``talk(fala, respostas da IA)``: a mensagem chega como chega do WhatsApp, sem identificador, e o turno roda."""
    from shopman.storefront.concierge import turn_truth

    store = Shop.load()
    store.opening_hours = {day: {"open": "07:00", "close": "19:00"} for day in ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")}
    store.conversational_live_inform = store.conversational_live_handoff = store.conversational_live_order = True
    store.save()
    Quant.objects.update(target_date=None)
    script, asked, reads, checks = [], [], [], []

    def create(**request):
        if request["system"][0]["text"].startswith("Uma loja mostrou"):  # quem lê o aceite não é quem age
            reads.append(request)
            return SimpleNamespace(stop_reason="end_turn", usage=None, content=[SimpleNamespace(type="text", text=talk.reader)])
        if request["system"][0]["text"].startswith("Uma loja vai mandar"):  # quem lê o que o texto afirma também não é quem age
            checks.append(request)
            found = talk.claims.pop(0) if talk.claims else {}
            if isinstance(found, Exception):
                raise found
            text = json.dumps(dict.fromkeys(turn_truth.TOPICS, "nada") | found) if isinstance(found, dict) else found
            return SimpleNamespace(stop_reason="end_turn", usage=None, content=[SimpleNamespace(type="text", text=text)])
        asked.append(request)
        answer = script.pop(0)() if script and callable(script[0]) else script.pop(0)
        if isinstance(answer, Exception):
            raise answer
        text, stop = answer if isinstance(answer, tuple) else (answer, "end_turn")
        return SimpleNamespace(stop_reason=stop, usage=None, content=[SimpleNamespace(type="text", text=text)])

    monkeypatch.setattr(ai, "anthropic_client", lambda purpose, **how: (SimpleNamespace(messages=SimpleNamespace(create=create)), "ia-de-teste"))

    def talk(said, *answers, proven=False, late=0):
        _turn_run()
        script[:] = answers
        message = _create_inbound(conversation, said, f"e{Message.objects.count()}", occurred_at=timezone.now() - timedelta(minutes=late))
        if not proven:
            Message.objects.filter(pk=message.pk).update(envelope={**message.envelope, "input_assurance": "payload_only"})
        before = len(outbox.sent)
        Conversation.objects.filter(pk=conversation.pk).update(claim_until=None)
        talk.result = service.run_turn(conversation.pk, _binding(conversation).pk)
        conversation.refresh_from_db()
        return outbox.sent[before:]

    talk.asked, talk.conversation, talk.reads, talk.reader = asked, conversation, reads, "aceita"
    talk.checks, talk.claims = checks, []
    return talk


def _ready():
    """Para amanhã: a retirada de hoje se combina de meia em meia hora, e os turnos (às 15h) valem de amanhã em diante."""
    day = _tomorrow()
    return do(("set_item", {"item": SKU, "quantity": 4, "day": day}), ("receive", {"mode": "pickup", "day": day, "time": "15:00"}),
              ("pay", {"method": "pix"}), ("review", {}))


def test_do_primeiro_oi_ao_pedido_registrado_como_chega_do_whatsapp(talk):
    assert talk("oi, bom dia", say("Bom dia! Como posso ajudar?")) == ["Bom dia! Como posso ajudar?"]
    [summary] = talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    assert "4 Pão Francês" in summary and summary.endswith("Posso registrar?") and not Order.objects.exists()
    receipt, code = talk("sim", do(("place_order", {})))
    order = Order.objects.get()
    assert order.ref in receipt and code == order.data["payment"]["copy_paste"] and talk.reads == []  # o sim puro não paga leitura
    assert talk.conversation.last_order_ref == order.ref and talk.conversation.state == "active"
    # O que a IA relê do turno anterior é o texto sem o código, e o texto fixo é sempre o mesmo, para o cache valer.
    talk("obrigado", say("Nós que agradecemos!"))
    assert code not in talk.asked[-1]["messages"][0]["content"] and order.ref in talk.asked[-1]["messages"][0]["content"]
    assert talk.asked[0]["system"][0]["text"] == talk.asked[1]["system"][0]["text"]
    assert talk.asked[0]["system"][0]["cache_control"] and talk.asked[0]["output_config"] == {"effort": "low"}


def test_o_que_e_pessoal_nao_chega_a_ia_nem_na_fala_seguinte(talk):
    said = "meu cpf é 529.982.247-25, moro na Rua Belo Horizonte 900, cep 86020-060, fone 43 99999-1234"
    talk(said, say("Certo."))
    talk("isso", say("Certo."))
    sent = json.dumps([r["messages"] for r in talk.asked], ensure_ascii=False)
    assert not [x for x in ("529.982", "Belo Horizonte", "86020", "99999") if x in sent] and "[endereço omitido]" in sent


def test_o_telefone_da_observacao_nao_chega_a_ia(talk):
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    talk("se eu não estiver, liga no 43 99912-3456", do(("note", {"text": "avisar [telefone omitido]"}), enough=False), say("Anotei."))
    [shown] = talk("pode fechar", do(("review", {})))
    sent = json.dumps([r["messages"] for r in talk.asked], ensure_ascii=False)
    assert "99912" not in sent and "avisar [telefone omitido]" in sent and "avisar 43 99912-3456" in shown


def test_contato_nao_liberado_e_concierge_desligada_seguem_sem_resposta(talk, settings):
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "enabled": False}
    assert talk("oi", say("Oi!")) == []
    others = deepcopy({**settings.SHOPMAN_CONCIERGE, "enabled": True})
    for connection in others["connections"].values():
        connection["options"]["allowed_subjects"] = ["outra-pessoa"]
    settings.SHOPMAN_CONCIERGE = others
    assert talk("oi", say("Oi!")) == [] and talk.asked == []


@pytest.mark.parametrize("broken,cause", [(TimeoutError("demorou"), "TimeoutError"), (('{"say": [{"te', "max_tokens"), "max_tokens"),
                                          ("isto não é JSON", "")])
def test_a_ia_que_falha_vira_registro_a_equipe_assume_e_o_cliente_e_avisado(talk, broken, cause):
    [told] = talk("vocês fazem bolo de casamento?", broken, broken, broken)
    assert told == "Chamei uma pessoa da equipe, que continua com você por aqui."
    read = Message.objects.filter(kind="inbound").latest("pk").envelope["reader"]
    assert read["path"] == f"regra_local:{cause or 'resposta_ilegivel'}" and read["moves"] == ["person"]
    assert read["fallbacks"][:3] == [cause] * 3 or not cause
    assert talk.conversation.state == "handoff" and talk.conversation.handoff_reason.startswith("A Concierge parou: ")
    card = OperatorAlert.objects.filter(type="concierge_handoff").latest("pk")
    assert "não recebeu resposta da Concierge" in handoff_cards([card.pk])[card.pk]["subject"]


def test_uma_falha_so_se_refaz_e_o_cliente_nao_percebe(talk):
    assert talk("oi", ConnectionError("caiu"), say("Oi! Como posso ajudar?")) == ["Oi! Como posso ajudar?"]


def test_quem_pede_uma_pessoa_ouve_a_casa_e_a_equipe_ganha_o_cartao(talk, monkeypatch):
    send, cards = service._dispatch_reply, OperatorAlert.objects.filter(type="concierge_handoff")
    monkeypatch.setattr(service, "_dispatch_reply", lambda *args: before.append(cards.count()) or send(*args))
    before = []
    [told] = talk("quero falar com alguém", do(("call_person", {"reason": "pediu uma pessoa"})))
    assert "Chamei uma pessoa da equipe" in told
    assert (talk.conversation.state, talk.conversation.handoff_reason) == ("handoff", "pediu uma pessoa")
    assert before == [1] == [cards.count()]  # o cartão já existia quando a frase saiu, e é um só


def test_o_que_a_mensagem_do_whatsapp_nao_pode_mudar_vai_para_a_equipe_com_frase_clara(talk):
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    talk("sim", do(("place_order", {})))
    order = Order.objects.get()
    [told] = talk("cancela o pedido", do(("cancel_order", {"order": order.ref}), enough=False), say("Vou ver isso."))
    assert "quem resolve é a equipe" in told and "Chamei uma pessoa da equipe" in told and "Vou ver isso" not in told
    order.refresh_from_db()
    assert talk.conversation.state == "handoff" and order.status != "cancelled"


def test_promessa_sem_lastro_nao_sai(talk):
    assert talk("e aí?", say("Já avisei a equipe, pode deixar."), say("Como posso ajudar?")) == ["Como posso ajudar?"] and "não pode sair" in talk.asked[-1]["messages"][0]["content"]


def test_quem_escreve_no_meio_do_registro_recebe_o_recibo_uma_vez(talk):
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())

    def writes_again():
        _create_inbound(talk.conversation, "e coloca mais 2", "no-meio")
        Conversation.objects.filter(pk=talk.conversation.pk).update(turn_fence=99, claim_until=None)
        return say("Registrado.")

    # O registro sai na primeira resposta; a IA ainda ia falar quando chegou outra mensagem.
    receipt, code = talk("sim", do(("place_order", {}), enough=False), writes_again)
    order = Order.objects.get()
    assert order.ref in receipt and code == order.data["payment"]["copy_paste"] and talk.result.pending_more
    waiting = Message.objects.filter(kind="inbound", consumed_by__isnull=True)
    assert [m.text for m in waiting] == ["e coloca mais 2"]


def _lost(chat):
    Message.objects.filter(pk=Message.objects.filter(kind="reply").latest("pk").pk).update(transport_state="unknown")


def _team_and_back(chat):
    service.mark_handoff(chat.conversation, _binding(chat.conversation), "a equipe assumiu")
    chat.conversation.refresh_from_db()
    assert service.return_to_concierge(chat.conversation)


def _refused_and_lost(chat):
    """Pediu 900, não cabe, e a resposta que dizia isso se perdeu: o sim de antes já não é o que ele quer."""
    chat("muda pra 900", do(("set_item", {"item": SKU, "quantity": 900}), enough=False), say("Não há 900."), say("Não há tantos."))
    _lost(chat)


@pytest.mark.parametrize("happened,late", [(_lost, 0), (_team_and_back, 0), (_refused_and_lost, 0), (None, 5)],
                         ids=["não chegou", "a equipe assumiu e devolveu", "a recusa se perdeu", "o sim foi escrito antes"])
def test_o_sim_so_vale_para_o_resumo_que_chegou_e_ainda_e_o_ultimo(talk, settings, happened, late):
    settings.SHOPMAN_CONCIERGE = {**settings.SHOPMAN_CONCIERGE, "human_return_enabled": True}
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    if happened:
        happened(talk)
    again = do(("review", {}))
    told = talk("sim", do(("place_order", {})), again, again, late=late)
    assert not Order.objects.exists() and told[-1].endswith("Posso registrar?")
    talk("sim", do(("place_order", {})))
    assert Order.objects.count() == 1


def test_o_resumo_que_chegou_segue_valendo_se_a_resposta_seguinte_se_perdeu(talk):
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    talk("vocês abrem sábado?", say("Já te digo."))
    _lost(talk)
    talk("tá, pode registrar", do(("place_order", {})))
    assert Order.objects.count() == 1


def test_quem_so_disse_que_vai_ver_nao_registra_mesmo_que_a_ia_peca(talk):
    talk("4 pães franceses, retiro amanhã às 15h, pix", _ready())
    talk.reader = "recusa"
    assert talk("vou ver com meu marido", do(("place_order", {})), say("Claro, fico por aqui.")) == ["Claro, fico por aqui.\n\nO seu pedido ainda não foi registrado."]
    assert "R6" not in str(Message.objects.filter(kind="reply").latest("pk").envelope["house_rules"])  # a frase é da casa: a tabela dela não a estranha
    assert not Order.objects.exists()


def test_numero_nao_provado_nao_ve_nem_mexe(talk):
    _binding(talk.conversation).__class__.objects.update(identity_assurance="unverified")
    [told] = talk("quero 4 pães", do(("set_item", {"item": SKU, "quantity": 4}), enough=False), say("Peça pelo site: {site.link}"))
    assert told == f"Peça pelo site: {public_site_url()}" and not Session.objects.exists()
    assert "Ana" not in talk.asked[0]["messages"][0]["content"]


def test_a_queda_no_turno_chama_a_equipe(talk, monkeypatch):
    monkeypatch.setattr(_turn_run(), "turn", lambda *a, **k: 1 / 0)
    assert talk("oi", say("Oi!")) and talk.conversation.handoff_reason == service.ENGINE_ABSTAINED_REASON
