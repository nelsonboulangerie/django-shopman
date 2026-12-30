"""O que falta para fechar: a mesma resposta para o site e para a conversa."""

from __future__ import annotations

from datetime import datetime, time, timedelta
from types import SimpleNamespace

import pytest
from django.utils import timezone

from shopman.shop.models import Channel, Shop
from shopman.shop.policies import checkout_requirements, slot_choice
from shopman.shop.policies.checkout_requirements import CLOSED, INVALID, MISSING
from shopman.shop.services import delivery_fiscal_identity, fulfillment_window

pytestmark = pytest.mark.django_db

EVERY_DAY = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
SLOTS = [
    {"ref": f"slot-{hour}", "label": f"A partir das {hour}h", "starts_at": f"{hour}:00"} for hour in ("09", "12", "15")
]
LINES = [{"sku": "PAO", "qty": 1, "name": "Pão"}]


@pytest.fixture(autouse=True)
def house(monkeypatch):
    opened = timezone.make_aware(datetime.combine(timezone.localdate(), time(10, 0)))
    monkeypatch.setattr("django.utils.timezone.now", lambda: opened)
    Shop.objects.create(
        name="Casa", defaults={"pickup_slots": SLOTS},
        opening_hours={d: {"open": "07:00", "close": "19:00"} for d in EVERY_DAY},
    )
    Channel.objects.create(ref="web", name="Loja")


def _day(days: int) -> str:
    return (timezone.localdate() + timedelta(days=days)).isoformat()


def _draft(**over) -> dict:
    return {
        "fulfillment_type": "delivery", "delivery_date": _day(1), "delivery_time_slot": "slot-12",
        "delivery_address": "Rua das Flores, 1", "payment": {"method": "pix"}, **over,
    }


def _pending(draft: dict, lines=LINES, methods=("pix", "card")) -> list[tuple[str, str]]:
    found = checkout_requirements.pending(draft, lines, channel_ref="web", payment_methods=methods)
    assert all(requirement.message for requirement in found)
    return [(requirement.field, requirement.code) for requirement in found]


def test_rascunho_completo_nao_tem_pendencia():
    assert _pending(_draft()) == []
    assert _pending(_draft(fulfillment_type="pickup", delivery_address="")) == []


def test_rascunho_vazio_diz_tudo_o_que_falta_de_uma_vez():
    assert _pending({}) == [
        ("fulfillment_type", MISSING), ("delivery_date", MISSING), ("delivery_time_slot", MISSING),
        ("payment_method", MISSING),
    ]


@pytest.mark.parametrize("receiving", ["pickup", "delivery"])
@pytest.mark.parametrize(
    ("over", "expected"),
    [
        ({"delivery_date": ""}, ("delivery_date", MISSING)),
        ({"delivery_date": "amanha"}, ("delivery_date", INVALID)),
        ({"delivery_date": -1}, ("delivery_date", INVALID)),
        ({"delivery_date": 60}, ("delivery_date", INVALID)),
        ({"delivery_time_slot": ""}, ("delivery_time_slot", MISSING)),
        ({"delivery_time_slot": "03:00-03:30"}, ("delivery_time_slot", INVALID)),
        ({"payment": {}}, ("payment_method", MISSING)),
        ({"payment": {"method": "cash"}}, ("payment_method", INVALID)),
        ({"fiscal": {"tax_id": "12345678900"}}, ("fiscal_tax_id", INVALID)),
    ],
)
def test_cada_pendencia_sai_no_campo_que_a_conserta(receiving, over, expected):
    if isinstance(over.get("delivery_date"), int):
        over = {"delivery_date": _day(over["delivery_date"])}
    assert _pending(_draft(fulfillment_type=receiving, **over)) == [expected]


def test_entrega_sem_endereco():
    assert _pending(_draft(delivery_address=" ")) == [("delivery_address", MISSING)]


def test_canal_que_nao_oferece_entrega_recusa_a_entrega():
    Channel.objects.filter(ref="web").update(config={"surface_policy": {"fulfillment_types": ["pickup"]}})
    assert _pending(_draft()) == [("fulfillment_type", INVALID)]
    assert _pending(_draft(fulfillment_type="pickup")) == []


def test_dia_sem_atendimento_se_distingue_para_a_tela_sugerir_outro():
    shop = Shop.objects.get()
    shop.defaults = {"closed_dates": [{"date": _day(2), "label": "Feriado"}]}
    shop.save()
    assert _pending(_draft(delivery_date=_day(2))) == [("delivery_date", CLOSED)]


def test_hoje_depois_de_fechar():
    shop = Shop.objects.get()
    shop.opening_hours = {d: {"open": "07:00", "close": "09:00"} for d in EVERY_DAY}
    shop.save()
    assert _pending(_draft(delivery_date=_day(0), delivery_time_slot="08:00-08:30")) == [("delivery_date", CLOSED)]


def test_o_que_a_sacola_nao_alcanca_na_data_e_recusa_da_data(monkeypatch):
    """A antecedência do produto só aparecia no fechamento, sem campo."""
    monkeypatch.setattr("shopman.shop.services.lead_time.effective_lead_time_hours", lambda *a, **k: 96)
    monkeypatch.setattr("shopman.shop.services.lead_time.earliest_allowed_date", lambda *a, **k: timezone.localdate() + timedelta(days=4))
    monkeypatch.setattr("shopman.shop.services.availability.check", lambda *a, **k: {"ok": False})
    line = SimpleNamespace(sku="PAO", qty=1, name="Pão", meta={})
    assert _pending(_draft(), lines=[line]) == [("delivery_date", INVALID)]


@pytest.mark.parametrize("receiving", ["pickup", "delivery"])
def test_horario_antes_de_o_item_ficar_pronto_e_recusado_nos_dois_recebimentos(monkeypatch, receiving):
    ready = timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=1), time(15, 0)))
    monkeypatch.setattr(fulfillment_window, "readiness_for", lambda *a, **k: (ready, "PAO", "Pão"))
    assert _pending(_draft(fulfillment_type=receiving)) == [("delivery_time_slot", INVALID)]
    assert _pending(_draft(fulfillment_type=receiving, delivery_time_slot="slot-15")) == []


@pytest.mark.parametrize("receiving", ["pickup", "delivery"])
def test_sem_horario_marcado_e_resposta_so_do_pedido_grande(monkeypatch, receiving):
    without = _draft(fulfillment_type=receiving, delivery_time_slot="no-set-time")
    assert _pending(without) == [("delivery_time_slot", INVALID)]
    monkeypatch.setattr("shopman.shop.services.stock.beyond_suggestion", lambda *a, **k: True)
    assert _pending(without) == []
    assert _pending(_draft(fulfillment_type=receiving)) == [("delivery_time_slot", INVALID)]


@pytest.mark.parametrize("receiving", ["pickup", "delivery"])
def test_horario_antes_do_prazo_de_aceite(monkeypatch, receiving):
    late = timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=1), time(14, 0)))
    monkeypatch.setattr(slot_choice, "acceptance_deadline", lambda *a, **k: (late, "A loja confirma até as 14h."))
    assert _pending(_draft(fulfillment_type=receiving)) == [("delivery_time_slot", INVALID)]


def test_entrega_com_nota_pede_o_endereco_inteiro(monkeypatch):
    monkeypatch.setattr(delivery_fiscal_identity, "requires_delivery_fiscal_identity", lambda order: True)
    assert _pending(_draft()) == [("delivery_address", INVALID)]
    whole = {
        "route": "Rua das Flores", "street_number": "1", "neighborhood": "Centro", "city": "Londrina",
        "state_code": "PR", "postal_code": "86050-270",
    }
    assert _pending(_draft(delivery_address_structured=whole)) == []


def test_as_varias_pendencias_saem_juntas():
    found = _pending(_draft(delivery_date="amanha", delivery_time_slot="", delivery_address="", payment={}))
    assert [field for field, _code in found] == [
        "delivery_date", "delivery_time_slot", "delivery_address", "payment_method",
    ]


def _shop(**fields) -> None:
    shop = Shop.objects.get()
    for name, value in fields.items():
        setattr(shop, name, value)
    shop.save()


def _message(draft: dict) -> str:
    return checkout_requirements.pending(draft, LINES, channel_ref="web", payment_methods=("pix", "card"))[0].message


def test_vespera_com_horario_especial_nao_e_dia_fechado():
    """31/12, das 9h às 13h: o cardápio oferecia o dia e o fechamento respondia "Fechado: Véspera"."""
    eve = {"date": _day(2), "label": "Véspera", "closed": False, "open": "09:00", "close": "13:00"}
    _shop(defaults={"pickup_slots": SLOTS, "closed_dates": [eve]})
    assert _pending(_draft(delivery_date=_day(2))) == []
    assert _pending(_draft(delivery_date=_day(2), delivery_time_slot="slot-15")) == [("delivery_time_slot", INVALID)]


def test_o_que_o_canal_nao_aceita_sai_antes_do_que_da_para_corrigir():
    late = _draft(delivery_time_slot="03:00-03:30", delivery_address="", payment={"method": "cash"})
    assert [field for field, _code in _pending(late)] == ["payment_method", "delivery_time_slot", "delivery_address"]
    Channel.objects.filter(ref="web").update(config={"surface_policy": {"fulfillment_types": ["pickup"]}})
    assert [field for field, _code in _pending(late)][:2] == ["fulfillment_type", "payment_method"]


def test_hoje_e_o_dia_da_loja(monkeypatch):
    """00h15 em Brasília são 23h15 em Manaus: a loja de lá ainda está no dia anterior."""
    today = timezone.localdate()
    just_after = timezone.make_aware(datetime.combine(today + timedelta(days=1), time(0, 15)))
    monkeypatch.setattr("django.utils.timezone.now", lambda: just_after)
    _shop(timezone="America/Manaus", opening_hours={d: {"open": "07:00", "close": "24:00"} for d in EVERY_DAY})
    today_over = [("delivery_date", CLOSED)]  # aberta até a meia-noite, mas sem meia hora sobrando
    assert _pending(_draft(delivery_date=today.isoformat())) == today_over
    assert _message(_draft(delivery_date=today.isoformat())) == "Não há mais horário para hoje. Escolha outra data."
    assert _pending(_draft(delivery_date=(today + timedelta(days=1)).isoformat())) == []


def test_o_prazo_de_aceite_se_compara_na_hora_da_loja(monkeypatch):
    """O turno das 12h de Manaus são 13h em Brasília: prazo às 12h30 de Brasília ainda o alcança."""
    _shop(timezone="America/Manaus")
    deadline = timezone.make_aware(datetime.combine(timezone.localdate() + timedelta(days=1), time(12, 30)))
    monkeypatch.setattr(slot_choice, "acceptance_deadline", lambda *a, **k: (deadline, "A loja confirma até as 11h30."))
    assert _pending(_draft()) == []


@pytest.mark.parametrize(
    ("days", "defaults", "phrase"),
    [
        (31, {}, "Aceitamos encomendas com até 30 dias de antecedência. Data máxima: {max}."),
        (2, {"max_preorder_days": 1}, "Aceitamos encomendas com até 1 dia de antecedência. Data máxima: {max}."),
        (2, {"closed_dates": [{"days": 2, "label": "Feriado"}]}, "Estamos fechados nesse dia (Feriado). Escolha outra data."),
        (2, {"closed_dates": [{"days": 2}]}, "Estamos fechados nesse dia. Escolha outra data."),
    ],
)
def test_a_recusa_do_dia_diz_a_frase_do_site(days, defaults, phrase):
    closed = [{**entry, "date": _day(entry["days"])} for entry in defaults.get("closed_dates", [])]
    _shop(defaults={"pickup_slots": SLOTS, **defaults, "closed_dates": closed})
    last = timezone.localdate() + timedelta(days=defaults.get("max_preorder_days", 30))
    assert _message(_draft(delivery_date=_day(days))) == phrase.format(max=last.strftime("%d/%m/%Y"))


def test_dia_da_semana_sem_expediente_nao_tem_motivo_a_dizer():
    closed = EVERY_DAY[(timezone.localdate() + timedelta(days=2)).weekday()]
    _shop(opening_hours={d: {"open": "07:00", "close": "19:00"} for d in EVERY_DAY if d != closed})
    assert _message(_draft(delivery_date=_day(2))) == "Estamos fechados nesse dia. Escolha outra data."


def test_hoje_fechada_e_hoje_sem_horario_sao_frases_diferentes():
    over = _draft(delivery_date=_day(0))
    _shop(opening_hours={d: {"open": "07:00", "close": "10:20"} for d in EVERY_DAY})
    assert _message(over) == "Não há mais horário para hoje. Escolha outra data."
    _shop(opening_hours={d: {"open": "07:00", "close": "09:00"} for d in EVERY_DAY})
    assert _message(over) == "Já encerramos o atendimento de hoje. Escolha outra data."


def test_data_ilegivel_e_canal_sem_entrega_dizem_o_que_fazer():
    assert _message(_draft(delivery_date="amanha")) == "Não entendi a data. Escolha de novo."
    Channel.objects.filter(ref="web").update(config={"surface_policy": {"fulfillment_types": ["pickup"]}})
    assert _message(_draft()) == "Por aqui não fazemos entrega. Você pode retirar na loja."


@pytest.mark.parametrize(
    ("recipient", "expected"),
    [
        (None, [("recipient_name", MISSING), ("recipient_phone", MISSING)]),
        ({"name": "Maria", "phone": ""}, [("recipient_phone", MISSING)]),
        ({"name": " ", "phone": "+5543999990000"}, [("recipient_name", MISSING)]),
        ({"name": "Maria", "phone": "123"}, [("recipient_phone", INVALID)]),
        ({"name": "Maria", "phone": "+5543999990000"}, []),
    ],
)
def test_presente_na_entrega_precisa_de_quem_recebe(recipient, expected):
    """Retirada trocada por entrega: o presente ficava sem destinatário e ninguém avisava."""
    gift = {"is_gift": True, "recipient": recipient}
    assert _pending(_draft(fulfillment_type="pickup", **gift)) == []
    assert _pending(_draft(**gift)) == expected
    assert _pending(_draft(**{**gift, "is_gift": False})) == []
