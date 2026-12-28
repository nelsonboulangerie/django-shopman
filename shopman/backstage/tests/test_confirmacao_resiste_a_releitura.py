"""A confirmação dada na tela vale depois de o painel reler, e vence em 10 minutos (DEV-2026-1678).

O painel da Produção relê sozinho com o diálogo aberto. A prova da recusa era amarrada à hora
dessa leitura, e quem demorava a responder recebia "pertence a outra ação ou tentativa". Aqui
todas as portas que usam a prova passam pela API de verdade, com pedido, estoque e PIN reais.
"""

import time
from datetime import timedelta
from decimal import Decimal as D

import pytest
from django.contrib.auth.models import Permission, User
from django.core import signing
from django.urls import reverse
from django.utils import timezone
from shopman.craftsman import craft
from shopman.craftsman.models import Recipe, RecipeItem, WorkOrder, WorkOrderEvent
from shopman.doorman.models import PinCredential
from shopman.orderman.models import IdempotencyKey, Order, OrderItem
from shopman.stockman import stock
from shopman.stockman.models import Position

from shopman.backstage.services import production
from shopman.backstage.tests.production_grants import grant_production_operator
from shopman.shop.models import Shop

pytestmark = pytest.mark.django_db

FARINHA = "FARINHA"
#: porta: (gesto, o que a recusa pergunta). Falta em ``start`` se confirma; nas outras, pede o PIN.
PORTAS = {
    "planejar menos que o encomendado": ("plan", "encomenda"),
    "abrir menos que o encomendado": ("start", "encomenda"),
    "abrir com falta": ("start", "falta"),
    "finalizar menos que o encomendado": ("finish", "encomenda"),
    "finalizar com falta, PIN": ("finish", "falta"),
    "avulso com falta, PIN": ("quick_finish", "falta"),
    "avulso menos que o encomendado": ("quick_finish", "encomenda"),
}
COM_PIN = [porta for porta in PORTAS if "PIN" in porta]


def _pessoa(nome, *permissoes):
    quem = grant_production_operator(User.objects.create_user(nome, password="pw", is_staff=True))
    quem.user_permissions.add(*Permission.objects.filter(codename__in=permissoes))
    return quem


@pytest.fixture
def casa(client):
    Shop.objects.create(name="Casa")
    Position.objects.create(ref="vitrine", name="Vitrine", is_saleable=True)
    producao = Position.objects.create(ref="producao", name="Produção", is_default=True)
    stock.receive(D(5000), FARINHA, position=producao, reason="compra")
    for ref in ("pao", "outro"):
        ficha = Recipe.objects.create(ref=ref, name=ref.title(), output_sku=ref.upper(), batch_size=D(1))
        RecipeItem.objects.create(recipe=ficha, input_sku=FARINHA, quantity=D(1), unit="g")
    PinCredential.set_for(_pessoa("joyce", "override_production_shortage"), "2468")
    client.force_login(_pessoa("diofer", "quick_finish_production", "override_production_shortage"))
    return client


@pytest.fixture(autouse=True)
def relogio(monkeypatch):
    """A hora do sistema e a das assinaturas, paradas às 10h de hoje até o teste adiantar.

    Os 10 minutos de espera, contados das 23h55, caem no dia seguinte: o lote e a encomenda de
    hoje saem da tela, e o que o teste mede deixa de ser o prazo (#5963).
    """
    momento = timezone.localtime().replace(hour=10, minute=0, second=0, microsecond=0)
    passou = [0]
    monkeypatch.setattr(timezone, "now", lambda: momento + timedelta(seconds=passou[0]))
    monkeypatch.setattr(time, "time", lambda: momento.timestamp() + passou[0])
    return lambda segundos: passou.__setitem__(0, passou[0] + segundos)


class Tentativa:
    """Um gesto da tela: a mesma chave, sempre com a leitura atual do painel."""

    def __init__(self, client, porta, *, chave="k1", ficha="pao", qtd=None):
        self.client, self.chave = client, chave
        self.gesto, self.causa = PORTAS[porta]
        self.qtd = qtd or (6000 if self.causa == "falta" else 1000)
        self.ficha, self.lote = Recipe.objects.get(ref=ficha), None
        if self.gesto != "quick_finish":
            planejado = 2000 if self.gesto == "plan" else self.qtd
            self.lote = craft.plan(self.ficha, planejado, date=timezone.localdate(), position_ref="producao")
            if self.gesto == "finish":
                craft.start(self.lote, quantity=self.qtd, actor="t")

    def envia(self, **mais):
        url = reverse(f"api-backstage-wo-{self.gesto.replace('_', '-')}", args=[self.lote.pk] if self.gesto in ("start", "finish") else [])
        return self.client.post(url, {**self.corpo(), **mais}, content_type="application/json")

    def corpo(self):
        nome, chave = ("-qc", "qc") if "finish" in self.gesto else ("", "board")
        tela = self.client.get(reverse(f"api-backstage-production{nome}")).json()[chave]
        ref = f"{self.gesto}:{self.lote.pk if self.lote else self.ficha.pk}"
        acao = next((item for item in tela["actions"] if item["ref"] == ref), None)
        if acao is None:  # o lote já mudou de estado: resta a leitura de antes
            return self.ultimo
        corpo = {campo: tela[campo] for campo in ("source_revision", "fresh_until", "contract_version")}
        corpo |= {"projection_generated_at": tela["generated_at"], "action_ref": ref, "action_proof": acao["proof"]}
        corpo |= {"quantity": str(self.qtd), "idempotency_key": self.chave}
        if self.lote:
            corpo["expected_rev"] = acao["expected_rev"]
        if self.gesto in ("plan", "quick_finish"):
            corpo["recipe_id"] = self.ficha.pk
        if self.gesto == "plan":
            corpo |= {"work_order_id": self.lote.pk, "target_date": tela["selected_date"], "position_ref": "producao", "source": "manual"}
        self.ultimo = corpo
        return corpo

    def recusa(self, **mais):
        """A resposta que a tela mandaria: a prova da recusa, no campo dela."""
        resposta = self.envia(**mais)
        assert resposta.status_code == 409, resposta.content
        saidas = {item["kind"]: item["proof"] for item in resposta.json()["error"]["possibilities"]}
        if "confirm" in saidas:
            return {"short_lot_proof" if self.causa == "encomenda" else "material_shortage_proof": saidas["confirm"]}
        return {"force": True, "reason": "autorizado", "override_proof": saidas["force"]}


def _assina(client, resposta):
    url = reverse("api-backstage-production-shortage-authorization")
    corpo = {"override_proof": resposta["override_proof"], "username": "joyce", "pin": "2468"}
    return client.post(url, corpo, content_type="application/json")


def _abre_a_recusa(casa, porta, corpo=lambda qtd: {}, **extra):
    """A recusa da porta e a resposta pronta para reenviar, com o PIN quando ela pede."""
    if PORTAS[porta][1] == "encomenda":
        dia = {"delivery_date": timezone.localdate().isoformat()}
        pedido = Order.objects.create(ref="NB-1", channel_ref="web", status="accepted", data=dia)
        qtd = extra.get("qtd", 1000) + 500
        OrderItem.objects.create(order=pedido, line_id="L1", sku="PAO", name="Pão", qty=qtd, unit_price_q=1, line_total_q=1)
    tentativa = Tentativa(casa, porta, **extra)
    resposta = tentativa.recusa(**corpo(tentativa.qtd))
    if porta in COM_PIN:
        assinada = _assina(casa, resposta).json()
        resposta |= {"override_proof": assinada["override_proof"], "reason": f"Autorizado por {assinada['authorizer_name']}, com PIN."}
    return tentativa, resposta


def _gravado():
    return list(WorkOrder.objects.order_by("pk").values_list("pk", "status", "quantity", "rev")), WorkOrderEvent.objects.count()


@pytest.mark.parametrize("porta", PORTAS)
@pytest.mark.parametrize("espera", [40, 590], ids=["uma releitura", "quase 10 minutos"])
def test_o_painel_rele_e_a_confirmacao_passa(casa, relogio, porta, espera):
    tentativa, resposta = _abre_a_recusa(casa, porta)
    antes = tentativa.ultimo["source_revision"]
    relogio(espera)

    passou = tentativa.envia(**resposta)

    assert passou.status_code == 200, f"a releitura derrubou a confirmação: {passou.content[:200]}"
    assert tentativa.ultimo["source_revision"] != antes, "o painel releu de verdade"


@pytest.mark.parametrize("porta", ["abrir menos que o encomendado", "finalizar menos que o encomendado"])
def test_rendeu_menos_e_falta_juntos_passam_com_o_painel_relido_a_cada_resposta(casa, relogio, porta):
    tentativa, respostas = _abre_a_recusa(casa, porta, qtd=6000)
    relogio(40)
    tentativa.causa = "falta"
    respostas |= tentativa.recusa(**respostas)
    if tentativa.gesto == "finish":
        respostas["override_proof"] = _assina(casa, respostas).json()["override_proof"]
    relogio(40)

    passou = tentativa.envia(**respostas)

    assert passou.status_code == 200, passou.content


def _outro_lote(casa, porta, tentativa, resposta):
    return Tentativa(casa, porta, ficha="outro"), resposta


def _outra_quantidade(casa, porta, tentativa, resposta):
    tentativa.qtd -= 1
    return tentativa, resposta


def _outra_tentativa(casa, porta, tentativa, resposta):
    tentativa.chave = "k2"
    return tentativa, resposta


def _outro_operador(casa, porta, tentativa, resposta):
    casa.force_login(_pessoa("marina", "quick_finish_production", "override_production_shortage"))
    return tentativa, resposta


def _revisao_mudada(casa, porta, tentativa, resposta):
    WorkOrder.objects.filter(pk=tentativa.lote.pk).update(rev=tentativa.lote.rev + 7)
    return tentativa, resposta


def _impacto_mudado(casa, porta, tentativa, resposta):
    OrderItem.objects.update(qty=1600)
    stock.issue(D(100), stock.get_quant(FARINHA, Position.objects.get(ref="producao")), reason="quebra")
    return tentativa, resposta


def _adulterada(casa, porta, tentativa, resposta):
    campo = next(campo for campo in resposta if campo.endswith("_proof"))
    prova = signing.loads(resposta[campo], salt="shopman.backstage.production-override.v1")
    prova["shortage_snapshot"]["work_order_ref"] = "WO-FALSO"
    falsa = signing.dumps(prova, key="outra-chave", salt="shopman.backstage.production-override.v1", compress=True)
    return tentativa, {**resposta, campo: falsa}


def _depois_de_concluida(casa, porta, tentativa, resposta):
    assert tentativa.envia(**resposta).status_code == 200
    tentativa.chave = "k2"
    tentativa.ultimo = {**tentativa.ultimo, "idempotency_key": "k2"}
    return tentativa, resposta


MUDANCAS = [_outro_lote, _outra_quantidade, _outra_tentativa, _outro_operador, _revisao_mudada, _impacto_mudado,
            _adulterada, _depois_de_concluida]


@pytest.mark.parametrize(
    ("porta", "mudou"),
    # O lote avulso ainda não existe quando a tela pergunta: não tem revisão para mudar.
    [(porta, mudou) for porta in PORTAS for mudou in MUDANCAS if (PORTAS[porta][0], mudou) != ("quick_finish", _revisao_mudada)],
)
def test_a_confirmacao_nao_serve_para_o_que_a_pessoa_nao_leu(casa, relogio, porta, mudou):
    tentativa, resposta = _abre_a_recusa(casa, porta)
    relogio(40)
    tentativa, resposta = mudou(casa, porta, tentativa, resposta)
    antes = _gravado()

    recusa = tentativa.envia(**resposta)

    assert recusa.status_code in (400, 409), recusa.content
    assert _gravado() == antes, "a recusa não grava nada"


@pytest.mark.parametrize("porta", PORTAS)
def test_passados_10_minutos_a_confirmacao_vence_e_diz_o_que_fazer(casa, relogio, porta):
    tentativa, resposta = _abre_a_recusa(casa, porta)
    relogio(601)
    antes = _gravado()

    recusa = tentativa.envia(**resposta)

    assert recusa.status_code == 400
    assert "venceu. Confirme o lote de novo" in recusa.json()["detail"]
    assert _gravado() == antes


@pytest.mark.parametrize("porta", COM_PIN)
def test_o_pin_nao_revive_recusa_vencida_e_cai_com_quem_perdeu_a_permissao(casa, relogio, porta):
    tentativa = Tentativa(casa, porta)
    resposta = tentativa.recusa()
    relogio(601)
    vencida = _assina(casa, resposta)
    assert vencida.status_code == 400 and "venceu" in vencida.json()["detail"]

    resposta = tentativa.recusa()
    resposta["override_proof"] = _assina(casa, resposta).json()["override_proof"]
    User.objects.get(username="joyce").user_permissions.clear()
    recusa = tentativa.envia(**resposta)
    assert recusa.status_code == 400 and "não pode mais autorizar" in recusa.json()["detail"]


def _lote(qtd, **grupo):
    return {"partition": [{"quantity": f"{qtd}.0", "quality_grade_ref": "standard", **grupo}]}


#: O que o servidor troca, completa ou ignora entre receber e gravar, por gesto.
CORPOS = {
    "o que a tela manda": (("plan", "start", "finish", "quick_finish"), lambda qtd: {}),
    "número com casas": (("plan", "start", "finish", "quick_finish"), lambda qtd: {"quantity": f"{qtd}.00"}),
    "partição": (("finish", "quick_finish"), _lote),
    "observação e operador com espaços": (("start",), lambda qtd: {"note": " obs ", "operator_ref": " diofer "}),
    "rendeu menos que o previsto": (
        ("finish",),
        lambda qtd: {"yield_deviation_confirmed": True, "yield_deviation_reason": " Massa fraca ", "quantity": f"{qtd - 1}"},
    ),
}


def _grava(casa, porta, extra, **outra_resposta):
    """Responde à recusa, grava, e devolve quem reenvia o mesmo pedido (a resposta se perdeu)."""
    tentativa, resposta = _abre_a_recusa(casa, porta, extra)
    corpo = {**tentativa.ultimo, **extra(tentativa.qtd)}
    tentativa.corpo = lambda: corpo
    resposta |= outra_resposta
    gravou = tentativa.envia(**resposta)
    assert gravou.status_code == 200, gravou.content
    return gravou.json(), lambda **mais: tentativa.envia(**{**resposta, **mais})


def _so_o_recibo(gravou, repetida, antes):
    assert repetida.status_code == 200, f"o recibo se perdeu: {repetida.content[:200]}"
    assert (repetida.json()["wo_ref"], repetida.json()["quantity"]) == (gravou["wo_ref"], gravou["quantity"])
    assert _gravado() == antes, "repetir não grava de novo"


@pytest.mark.parametrize("espera", [0, 601], ids=["na hora", "depois do prazo"])
@pytest.mark.parametrize(
    ("porta", "corpo"), [(porta, corpo) for porta in PORTAS for corpo in CORPOS if PORTAS[porta][0] in CORPOS[corpo][0]]
)
def test_o_reenvio_identico_devolve_o_recibo_sem_gravar_de_novo(casa, relogio, porta, corpo, espera):
    gravou, repete = _grava(casa, porta, CORPOS[corpo][1])
    antes = _gravado()
    relogio(espera)
    _so_o_recibo(gravou, repete(), antes)


@pytest.mark.parametrize("porta", COM_PIN)
@pytest.mark.parametrize("mudou", ["outro texto", "sem texto", "nome da gerente", "gerente sem permissão"])
def test_assinada_com_pin_a_tentativa_se_reconhece_pela_pessoa(casa, relogio, porta, mudou):
    texto = {"outro texto": {"reason": "texto livre"}, "sem texto": {"reason": ""}}.get(mudou, {})
    gravou, repete = _grava(casa, porta, lambda qtd: {}, **texto)
    antes = _gravado()
    joyce = User.objects.get(username="joyce")
    if mudou == "nome da gerente":
        User.objects.filter(pk=joyce.pk).update(first_name="Joyce", last_name="Lima")
    elif mudou == "gerente sem permissão":
        joyce.user_permissions.clear()
    relogio(601)
    _so_o_recibo(gravou, repete(), antes)


@pytest.mark.parametrize("espera", [0, 601], ids=["na hora", "depois do prazo"])
@pytest.mark.parametrize("porta", PORTAS)
def test_outro_corpo_com_a_mesma_chave_segue_recusado(casa, relogio, porta, espera):
    _, repete = _grava(casa, porta, lambda qtd: {})
    antes = _gravado()
    outros = [{"quantity": "77"}]
    if "finish" in PORTAS[porta][0]:
        outros += [_lote(6000 if porta in COM_PIN else 1000)]
    if porta in COM_PIN:
        outros += [{"force": False, "override_proof": None}]
    relogio(espera)
    for outro in outros:
        recusa = repete(**outro)
        assert recusa.status_code in (400, 409), (outro, recusa.content)
        assert _gravado() == antes


def test_avulso_interrompido_depois_de_gravar_recupera_o_recibo(casa, relogio):
    """O lote fechou, mas o processo caiu antes de concluir o recibo da tentativa."""
    gravou, repete = _grava(casa, "avulso com falta, PIN", lambda qtd: {})
    antes = _gravado()
    recibo = IdempotencyKey.objects.get(scope=production.QUICK_FINISH_RECEIPT_SCOPE)
    recibo.status, recibo.response_body["phase"] = "in_progress", "executing"
    recibo.save()
    _so_o_recibo(gravou, repete(), antes)
