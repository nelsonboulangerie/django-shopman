"""A massa registrada depois do pão pergunta, na hora, se é a mesma massa (DEV-2026-1674).

O pão que fecha sem a massa tira os insumos dela pela ficha e marca a linha de consumo com
``from_preparos``. Aqui a marca é posta à mão: quem a grava é o PR da conta única (DEV-2026-1667).
As três entradas passam pela API de verdade: abertura, fechamento e lote avulso, que nasce fechado.
"""

from datetime import timedelta
from decimal import Decimal as D
from itertools import combinations

import pytest
from django.contrib.auth.models import Permission, User
from django.urls import reverse
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder
from shopman.doorman.models import PinCredential
from shopman.orderman.models import Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Position
from shopman.utils.formatting import format_clock

from shopman.backstage.models import OperatorAlert
from shopman.backstage.services import production
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

FARINHA, MASSA = "FARINHA", "MASSA-CAMPAGNE"
ENTRADAS = ("start", "finish", "quick_finish")


@pytest.fixture(autouse=True)
def dez_da_manha(monkeypatch):
    """O relógio do Django parado às 10h de hoje: a rodada que cruza a meia-noite não muda de dia no meio do teste."""
    momento = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
    monkeypatch.setattr(timezone, "now", lambda: momento)


@pytest.fixture
def casa(client):
    Shop.objects.create(name="Casa")
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    producao = Position.objects.create(ref="producao", name="Produção", is_default=True)
    stock.receive(D(10000), FARINHA, position=producao, reason="compra")
    for ref, nome, sku in (("massa", "Massa Campagne", MASSA), ("pao", "Campagne", "CPG")):
        ficha = Recipe.objects.create(ref=ref, name=nome, output_sku=sku, batch_size=D(1), meta={"output_unit": "g"})
        RecipeItem.objects.create(recipe=ficha, input_sku=FARINHA, quantity=D(1), unit="g")
    gerente = User.objects.create_user("joyce", password="pw", is_staff=True, first_name="Joyce")
    gerente.user_permissions.add(Permission.objects.get(codename="override_production_shortage"))
    PinCredential.set_for(gerente, "2468")
    quem = grant_production_operator(User.objects.create_user("diofer", password="pw", is_staff=True))
    quem.user_permissions.add(Permission.objects.get(codename="quick_finish_production"))
    client.force_login(quem)
    return client


def _pao(*, preparo=MASSA, fechou_ha=timedelta(minutes=5), status="finished"):
    """O pão que fechou e tirou 1.000 g de farinha pela ficha do ``preparo``."""
    pao = craft.plan(Recipe.objects.get(ref="pao"), 1050, date=timezone.localdate(), position_ref="producao")
    craft.start(pao, quantity=1050, actor="t")
    craft.finish(pao, finished=1050, actor="t")
    if preparo:
        pao.items.filter(kind="consumption").update(meta={"from_preparos": {preparo: "1000.000"}})
    WorkOrder.objects.filter(pk=pao.pk).update(finished_at=timezone.now() - fechou_ha, status=status)
    pao.refresh_from_db()
    return pao


def _pedido(client, entrada, chave="k1", qtd=1000):
    """``(url, corpo)`` do gesto, com a ação assinada que a tela leu."""
    massa = Recipe.objects.get(ref="massa")
    if entrada == "quick_finish":
        alvo, extra, url = massa.pk, {"recipe_id": massa.pk}, reverse("api-backstage-wo-quick-finish")
    else:
        lote = WorkOrder.objects.filter(output_sku=MASSA).last() or craft.plan(
            massa, qtd, date=timezone.localdate(), position_ref="producao"
        )
        if entrada == "finish" and lote.status == "planned":
            craft.start(lote, quantity=qtd, actor="t")  # aberto fora da tela: ninguém perguntou ainda
        alvo, extra, url = lote.pk, {}, reverse(f"api-backstage-wo-{entrada}", args=[lote.pk])
    nome, chave_da_tela = ("", "board") if entrada == "start" else ("-qc", "qc")
    tela = client.get(reverse(f"api-backstage-production{nome}")).json()[chave_da_tela]
    acao = next(item for item in tela["actions"] if item["ref"] == f"{entrada}:{alvo}")
    if entrada != "quick_finish":
        extra = {"expected_rev": acao["expected_rev"]}
    lido = {campo: tela[campo] for campo in ("generated_at", "source_revision", "fresh_until", "contract_version")}
    lido["projection_generated_at"] = lido.pop("generated_at")
    return url, {
        **extra, **lido, "quantity": str(qtd), "idempotency_key": chave,
        "action_ref": acao["ref"], "action_proof": acao["proof"],
    }


def _envia(client, url, corpo, **mais):
    return client.post(url, {**corpo, **mais}, content_type="application/json")


def _assina(client, saidas):
    """A Gerente assina a falta com o PIN, e a tela manda o nome dela como motivo."""
    url = reverse("api-backstage-production-shortage-authorization")
    assinada = _envia(client, url, {"override_proof": saidas["force"]["proof"], "username": "joyce", "pin": "2468"}).json()
    motivo = f"Autorizado por {assinada['authorizer_name']}, com PIN."
    return {"force": True, "reason": motivo, "override_proof": assinada["override_proof"]}


def _recusa(resposta):
    assert resposta.status_code == 409, f"passou calada: {resposta.status_code} {resposta.content[:200]}"
    erro = resposta.json()["error"]
    return erro, {item["kind"]: item for item in erro["possibilities"]}


@pytest.mark.parametrize("entrada", ENTRADAS)
def test_pergunta_sem_pin_e_quem_segue_fica_gravado_no_lote(casa, entrada):
    pao = _pao()
    url, corpo = _pedido(casa, entrada)
    antes = list(WorkOrder.objects.values_list("pk", "status", "rev"))

    erro, saidas = _recusa(_envia(casa, url, corpo))

    assert erro["already_out"] == (
        f"Os insumos de Massa Campagne já saíram com Campagne, às {format_clock(pao.finished_at)}. "
        "É a mesma massa? Então não registre. É outra? Siga."
    )
    assert (erro["missing"], erro["authorizers"], set(saidas)) == ([], [], {"retry", "confirm"})
    assert (saidas["retry"]["label"], saidas["confirm"]["label"]) == ("É a mesma, não registrar", "É outra, seguir")
    assert list(WorkOrder.objects.values_list("pk", "status", "rev")) == antes, "quem desiste não deixa lote para trás"

    horas = set()
    for _vez in range(2):
        resposta = _envia(casa, url, corpo, material_shortage_proof=saidas["confirm"]["proof"])
        assert resposta.status_code == 200, resposta.content
        lote = WorkOrder.objects.get(output_sku=MASSA)
        fato = lote.meta["another_dough_confirmed"]
        assert (fato["by"], fato["action"], fato["lots"]) == ("production:diofer", entrada, [pao.ref])
        assert fato["items"] == [{"sku": FARINHA, "quantity": "1000", "unit": "g"}]
        horas.add(fato["at"])
    assert len(horas) == 1, "repetir o pedido não grava de novo"
    if entrada == "start":
        fechou = _envia(casa, *_pedido(casa, "finish", chave="k2"))
        assert fechou.status_code == 200, "quem respondeu na abertura não é perguntado no fechamento"
    assert not OperatorAlert.objects.filter(type="stock_discrepancy").exists()


@pytest.mark.parametrize("entrada", ENTRADAS)
@pytest.mark.parametrize(
    "pao",
    [{"fechou_ha": timedelta(hours=25)}, {"preparo": ""}, {"preparo": "LEVAIN"}, {"status": "void"}],
    ids=["fora das 24 h", "usou a massa do estoque", "outro preparo", "pão cancelado"],
)
def test_nao_pergunta(casa, entrada, pao):
    _pao(**pao)
    resposta = _envia(casa, *_pedido(casa, entrada))
    assert resposta.status_code == 200, resposta.content
    assert "another_dough_confirmed" not in WorkOrder.objects.get(output_sku=MASSA).meta


@pytest.mark.parametrize("entrada", ["start", "finish"])
@pytest.mark.parametrize("dias", [0, 1], ids=["para hoje", "para amanhã"])
def test_lote_que_ja_existia_so_pergunta_se_nao_contava_como_massa(casa, entrada, dias):
    """O lote de hoje já era massa quando o pão fechou: a ficha cobriu o que faltava além dele."""
    lote = craft.plan(
        Recipe.objects.get(ref="massa"), 1000, date=timezone.localdate() + timedelta(days=dias), position_ref="producao"
    )
    if entrada == "finish":
        craft.start(lote, quantity=1000, actor="t")
    _pao(fechou_ha=timedelta(0))
    gesto = production.apply_start if entrada == "start" else production.apply_finish
    perguntou = False
    try:
        gesto(work_order_id=lote.pk, quantity="1000", actor="p:x", expected_rev=lote.rev, idempotency_key="k")
    except production.ProductionStockShortError as exc:
        perguntou = "É a mesma massa?" in str(exc)
    assert perguntou is bool(dias)


@pytest.mark.parametrize("entrada", ENTRADAS)
def test_com_falta_junto_as_duas_aparecem_e_a_falta_manda(casa, entrada):
    _pao()
    url, corpo = _pedido(casa, entrada, qtd=9000)

    erro, saidas = _recusa(_envia(casa, url, corpo))

    assert "É a mesma massa?" in erro.get("already_out", "") and [item["sku"] for item in erro["missing"]] == [FARINHA]
    if entrada == "start":  # na abertura a falta já era aviso, sem PIN: uma confirmação responde às duas
        assert (saidas["retry"]["label"], saidas["confirm"]["label"]) == ("Revisar quantidade", "Abrir assim mesmo")
        assert _envia(casa, url, corpo, material_shortage_proof=saidas["confirm"]["proof"]).status_code == 200
        return
    assert "confirm" not in saidas and saidas["force"]["label"] == "Fechar com autorização"
    fechou = _envia(casa, url, corpo, **_assina(casa, saidas))
    assert fechou.status_code == 200, fechou.content
    assert WorkOrder.objects.get(output_sku=MASSA).meta["another_dough_confirmed"]["action"] == entrada


JUNTAS = [causas for n in (1, 2, 3) for causas in combinations(("curto", "falta", "massa"), n)]


@pytest.mark.parametrize(
    ("entrada", "causas"),
    [(entrada, causas) for entrada in ENTRADAS for causas in JUNTAS],
    ids=lambda valor: valor if isinstance(valor, str) else "+".join(valor),
)
def test_toda_confirmacao_vai_junto_e_o_lote_fecha_uma_vez_so(casa, entrada, causas):
    """Rendeu menos, falta com PIN e mesma massa: cada pergunta uma vez, e a última resposta conclui."""
    if "massa" in causas:
        _pao()
    qtd = 11000 if "falta" in causas else 1000
    if "curto" in causas:
        dia = {"delivery_date": timezone.localdate().isoformat()}
        pedido = Order.objects.create(ref="NB-1", channel_ref="web", status="accepted", data=dia)
        OrderItem.objects.create(
            order=pedido, line_id="L1", sku=MASSA, name="Massa", qty=qtd + 500, unit_price_q=1, line_total_q=1
        )
    respostas, perguntas = {}, []
    for _pergunta in range(4):
        url, corpo = _pedido(casa, entrada, qtd=qtd)  # o painel releu entre uma resposta e outra
        resposta = _envia(casa, url, corpo, **respostas)
        if resposta.status_code == 200:
            break
        erro, saidas = _recusa(resposta)
        curto = erro["code"] == "order_shortage"
        perguntas.append("curto" if curto else "falta" if erro["missing"] else "massa")
        if "confirm" in saidas:
            respostas["short_lot_proof" if curto else "material_shortage_proof"] = saidas["confirm"]["proof"]
        else:
            respostas |= _assina(casa, saidas)

    assert resposta.status_code == 200, f"a pergunta voltou em círculo: {perguntas}"
    esperadas = [causa for causa in causas if causa != "massa" or "falta" not in causas]
    # O avulso pergunta pela massa antes de medir a encomenda: a ordem muda, a conta não.
    assert (sorted(perguntas) if entrada == "quick_finish" else perguntas) == esperadas
    assert _envia(casa, url, corpo, **respostas).status_code == 200, "repetir devolve o recibo"
    lote = WorkOrder.objects.get(output_sku=MASSA)
    assert lote.events.filter(kind="started" if entrada == "start" else "finished").count() == 1
    assert ("another_dough_confirmed" in lote.meta) is ("massa" in causas)


def test_sem_tela_recusa_com_o_motivo_e_forcar_nao_responde(casa):
    _pao()
    pedido = {
        "recipe_id": Recipe.objects.get(ref="massa").pk, "quantity": D(1000), "position_id": None,
        "actor": "system:robo", "idempotency_key": "robo",
    }
    for extra in ({}, {"force": True, "override_reason": "rotina"}):
        motivo = ""
        try:
            production.apply_quick_finish(**pedido, **extra)
        except production.ProductionStockShortError as exc:
            motivo = str(exc)
        assert "Os insumos de Massa Campagne já saíram com Campagne" in motivo, "passou calada"
    assert not WorkOrder.objects.filter(output_sku=MASSA).exists()
