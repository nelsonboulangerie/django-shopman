"""Pedido de troco sem trânsito: o dinheiro não anda, o troco vem até o balcão.

Antes o operador atravessava a loja com dinheiro até o cofre. Parte do trajeto
tem câmera, parte não — a janela clássica de desvio, com a falta aparecendo só
no fechamento, horas depois e misturada com o turno inteiro. Aqui o operador
PEDE, alguém traz, e a troca acontece no balcão, entre duas pessoas.

O pedido é linha do livro (``cashman.Entry``): ``change_requested`` com
``amount_q = 0``, e o atendimento/cancelamento é outra linha apontando para ele
por ``parent``. O estado é dobrado do livro (``cashman.services.change_requests``).

⚠️ O que este arquivo protege acima de tudo: a troca é NET ZERO. Saem R$ 50,
entram 5×R$ 10 — o total da gaveta não muda. Atender um pedido NÃO pode mexer no
saldo do livro. Já aconteceu o contrário (Troco entrou como motivo de sangria,
PR #178): o esperado caía por um dinheiro que nunca saiu e o turno fechava com
falta fantasma.
"""

from __future__ import annotations

import pytest
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from shopman.cashman import services as cash
from shopman.cashman.models import Entry, Shift, Terminal
from shopman.doorman.models import PinCredential

from shopman.backstage.projections.pos import build_pos
from shopman.backstage.services import pos as pos_service
from shopman.backstage.services.drawer_pulse import PURPOSE_NO_SALE, VIA_LOCAL, open_drawer
from shopman.backstage.services.exceptions import POSError
from shopman.shop.services.pos_intent import PosIntentError

pytestmark = [pytest.mark.django_db, pytest.mark.channels("pdv")]

MANAGER_PIN = "4321"


def _grant(user, codename: str) -> None:
    ct = ContentType.objects.get_for_model(Shift)
    user.user_permissions.add(Permission.objects.get(content_type=ct, codename=codename))


@pytest.fixture
def operator():
    user = get_user_model().objects.create_user(username="marina", password="x", is_staff=True)
    cash.open_shift(operator=user, float_q=10000)
    return user


@pytest.fixture
def manager():
    user = get_user_model().objects.create_user(username="pablo", password="x", is_staff=True)
    _grant(user, "adjust_shift")
    PinCredential.set_for(user, MANAGER_PIN)
    return user


def _approval(username: str = "pablo", pin: str = MANAGER_PIN) -> dict:
    return {"username": username, "pin": pin}


def _requests(operator) -> list[dict]:
    return cash.change_requests(cash.open_shift_for_terminal(Terminal.default()))


# ── Pedir ─────────────────────────────────────────────────────────────────


def test_pedir_troco_grava_quem_o_que_e_quando(operator):
    entry = pos_service.request_change(
        operator=operator, amount_raw="100,00", denominations=[50, 25]
    )

    assert entry.kind == Entry.Kind.CHANGE_REQUESTED
    assert entry.amount_q == 0
    pedidos = _requests(operator)
    assert len(pedidos) == 1
    assert pedidos[0]["entry_id"] == entry.pk
    assert pedidos[0]["amount_q"] == 10000
    assert pedidos[0]["denominations"] == [50, 25]
    assert pedidos[0]["status"] == "pending"
    assert pedidos[0]["requested_by"] == "marina"
    assert pedidos[0]["requested_at"]


def test_o_valor_e_exato_e_vive_no_payload(operator):
    """O valor pedido é payload, nunca efeito no saldo: a linha continua zerada."""
    entry = pos_service.request_change(operator=operator, amount_raw="50,00")
    assert entry.payload["amount_q"] == 5000
    assert entry.amount_q == 0


def test_pedido_sem_valor_e_recusado(operator):
    """Sem número, quem vai buscar o troco tem de adivinhar quanto trazer.

    Era o defeito do modelo antigo: "moedas" era um pedido válido e mudo, e a
    pessoa voltava do cofre com o que achou. Agora o valor é sempre exigido.
    """
    with pytest.raises(POSError, match="valor"):
        pos_service.request_change(operator=operator, amount_raw="0")


def test_valor_sem_denominacao_e_um_pedido_completo(operator):
    """"Me traz R$ 100" basta — escolher cédula é refino, não obrigação."""
    entry = pos_service.request_change(operator=operator, amount_raw="100")
    assert entry.payload["amount_q"] == 10000
    assert entry.payload["denominations"] == []


def test_denominacao_que_nao_existe_e_recusada(operator):
    """R$ 0,03 não é um pedido, é um dedo errado — e viajaria calado ao balcão."""
    with pytest.raises(POSError, match="Denominação"):
        pos_service.request_change(operator=operator, amount_raw="10", denominations=[3])


def test_nota_grande_nao_e_troco(operator):
    """R$ 50 e R$ 100 existem; pedir troco neles é o oposto do problema."""
    with pytest.raises(POSError, match="Denominação"):
        pos_service.request_change(operator=operator, amount_raw="200", denominations=[5000])


def test_denominacoes_saem_ordenadas_e_sem_repetir(operator):
    """A lista é do maior para o menor, e o dedo trêmulo não vira dois pedidos."""
    entry = pos_service.request_change(
        operator=operator, amount_raw="100", denominations=[25, 2000, 25, 500]
    )
    assert entry.payload["denominations"] == [2000, 500, 25]


def test_pedir_sem_caixa_aberto_e_recusado():
    user = get_user_model().objects.create_user(username="sem-turno", password="x")
    with pytest.raises(POSError, match="Caixa não aberto"):
        pos_service.request_change(operator=user, amount_raw="50")


def test_pedidos_acumulam_sem_apagar_o_anterior(operator):
    pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])
    pos_service.request_change(operator=operator, amount_raw="80", denominations=[500])

    assert [p["amount_q"] for p in _requests(operator)] == [5000, 8000]
    assert [p["denominations"] for p in _requests(operator)] == [[50], [500]]


def test_pedido_e_abertura_de_gaveta_convivem_no_mesmo_livro(operator):
    """Os dois vizinhos são linhas do mesmo turno; uma não apaga a outra."""
    open_drawer(operator=operator, purpose=PURPOSE_NO_SALE, reason="Conferência", via=VIA_LOCAL)
    pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    shift = cash.open_shift_for_terminal(Terminal.default())
    kinds = [e.kind for e in cash.timeline(shift)]
    assert kinds == [Entry.Kind.FLOAT_IN, Entry.Kind.DRAWER_OPEN, Entry.Kind.CHANGE_REQUESTED]


# ── Atender ───────────────────────────────────────────────────────────────


def test_atender_exige_pin_de_gerente(operator):
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    with pytest.raises(PosIntentError) as exc:
        pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk))
    assert exc.value.code == "manager_approval_required"


def test_pin_de_quem_nao_e_gerente_nao_atende(operator):
    """O balconista não assina a própria exceção — é a segunda assinatura que vale."""
    PinCredential.set_for(operator, "1111")
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    with pytest.raises(PosIntentError) as exc:
        pos_service.serve_change_request(
            operator=operator,
            request_ref=str(entry.pk),
            manager_approval=_approval("marina", "1111"),
        )
    assert exc.value.code == "manager_approval_invalid"


def test_atender_grava_quem_atendeu_e_quando(operator, manager):
    entry = pos_service.request_change(operator=operator, amount_raw="80", denominations=[500])

    served = pos_service.serve_change_request(
        operator=operator, request_ref=str(entry.pk), manager_approval=_approval()
    )

    # A linha de atendimento aponta para o pedido e leva a segunda assinatura.
    assert served.kind == Entry.Kind.CHANGE_SERVED
    assert served.parent_id == entry.pk
    assert served.approved_by == manager
    pedido = _requests(operator)[0]
    assert pedido["status"] == "served"
    assert pedido["served_by"] == "pablo"
    assert pedido["served_at"]
    # As duas assinaturas: quem pediu continua gravado ao lado de quem atendeu.
    assert pedido["requested_by"] == "marina"


def test_atender_duas_vezes_diz_que_ja_foi_resolvido(operator, manager):
    """Duas pessoas na mesma tela: o segundo toque precisa explicar, não confundir."""
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])
    pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())

    with pytest.raises(POSError, match="já foi resolvido"):
        pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())


def test_atender_pedido_inexistente_e_recusado(operator, manager):
    with pytest.raises(POSError, match="não encontrado"):
        pos_service.serve_change_request(operator=operator, request_ref="nao-existe", manager_approval=_approval())
    with pytest.raises(POSError, match="não encontrado"):
        pos_service.serve_change_request(operator=operator, request_ref="999999", manager_approval=_approval())


def test_pedido_de_outro_turno_nao_e_atendido_daqui(operator, manager):
    """O ``ref`` é id de linha, mas só do livro DO OPERADOR: turno alheio não resolve.

    ⚠️ O `terminal_ref` aqui não é decoração. O cenário abre uma SEGUNDA gaveta (é o
    veículo para o turno alheio), e com duas ativas uma mutação que não diz onde está
    passa a ser recusada por ambiguidade — de propósito, porque escolher a gaveta errada
    com convicção é o modo de falha caro. Dizendo o balcão, o teste volta a medir o que
    ele existe para medir: isolamento entre turnos. A ambiguidade em si tem teste
    próprio em `test_terminal_ambiguo.py`.
    """
    other = get_user_model().objects.create_user(username="outro", password="x", is_staff=True)
    from shopman.cashman.models import Terminal

    other_shift = cash.open_shift(
        operator=other, terminal=Terminal.objects.create(ref="pos-2", label="POS 2"), float_q=0
    )
    alheio = cash.record(Entry.Kind.CHANGE_REQUESTED, shift=other_shift, operator=other, payload={"amount_q": 10000})

    with pytest.raises(POSError, match="não encontrado"):
        pos_service.serve_change_request(
            operator=operator,
            request_ref=str(alheio.pk),
            manager_approval=_approval(),
            terminal_ref=Terminal.default().ref,
        )


# ── ⚠️ A regra que não pode ser violada: NET ZERO ─────────────────────────


def test_atender_pedido_nao_altera_o_saldo_do_livro(operator, manager):
    """A prova da feature: trocar dinheiro NÃO muda o total da gaveta.

    Saem R$ 50, entram 5×R$ 10. Se atender lançasse valor, o esperado do
    fechamento cairia por um dinheiro que nunca saiu e o turno fecharia com falta
    fantasma — exatamente o defeito que o PR #178 desfez quando "Troco" era
    motivo de sangria. Este teste falha se alguém reintroduzir isso.
    """
    shift = cash.open_shift_for_terminal(Terminal.default())
    saldo_antes = cash.balance(shift)

    entry = pos_service.request_change(operator=operator, amount_raw="50,00")
    pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())

    assert cash.balance(shift) == saldo_antes
    assert not Entry.objects.filter(shift=shift, kind__in=[Entry.Kind.CASH_OUT, Entry.Kind.CASH_IN]).exists()


def test_fechamento_cego_nao_sente_o_pedido_de_troco(operator, manager):
    """A prova pelo fechamento: o esperado sai igual com e sem pedido atendido."""
    entry = pos_service.request_change(operator=operator, amount_raw="50,00")
    pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())

    shift = cash.open_shift_for_terminal(Terminal.default())
    cash.close_shift(shift, counted_q=10000, actor=operator)

    # Fundo 100,00, zero vendas, zero movimentos → esperado 100,00 e sem
    # diferença. Um lançamento escondido no pedido apareceria aqui como falta.
    assert cash.expected_before_count(shift) == 10000
    assert cash.difference(shift) == 0


def test_cancelar_tambem_nao_mexe_no_saldo(operator):
    shift = cash.open_shift_for_terminal(Terminal.default())
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])
    cancelled = pos_service.cancel_change_request(operator=operator, request_ref=str(entry.pk))

    assert cancelled.kind == Entry.Kind.CHANGE_CANCELLED
    assert cancelled.parent_id == entry.pk
    assert cancelled.amount_q == 0
    assert cash.balance(shift) == 10000


# ── Cancelar ──────────────────────────────────────────────────────────────


def test_cancelar_tira_o_pedido_da_tela_sem_apagar_a_trilha(operator):
    """Achou troco na gaveta: o pendente some da tela, mas o registro fica."""
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    pos_service.cancel_change_request(operator=operator, request_ref=str(entry.pk))

    shift = cash.open_shift_for_terminal(Terminal.default())
    assert pos_service.pending_change_requests(shift) == []
    pedido = _requests(operator)[0]
    assert pedido["status"] == "cancelled"
    assert pedido["cancelled_at"]
    # A trilha é o livro: pedido e cancelamento continuam lá, em ordem.
    assert Entry.objects.filter(shift=shift, kind=Entry.Kind.CHANGE_REQUESTED).count() == 1
    assert Entry.objects.filter(shift=shift, kind=Entry.Kind.CHANGE_CANCELLED).count() == 1


# ── Projection ────────────────────────────────────────────────────────────


def test_o_pendente_chega_a_antesala_pelo_cash_runtime(operator):
    entry = pos_service.request_change(
        operator=operator, amount_raw="50,00", denominations=[1000], note="notas de 10"
    )

    runtime = build_pos(operator=operator).cash_runtime
    assert len(runtime.pending_change_requests) == 1
    pedido = runtime.pending_change_requests[0]
    # O ``ref`` da tela é o id da linha: é por ele que a tela atende e cancela.
    assert pedido.ref == str(entry.pk)
    assert pedido.denominations == (1000,)
    assert pedido.amount_display == "R$ 50,00"
    assert pedido.note == "notas de 10"
    assert pedido.requested_by == "marina"


def test_o_valor_pedido_chega_formatado_a_tela(operator):
    """Quem vai buscar o troco lê um número, não um adjetivo."""
    pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    pedido = build_pos(operator=operator).cash_runtime.pending_change_requests[0]
    assert pedido.amount_display == "R$ 50,00"
    assert pedido.denominations == (50,)


def test_atendido_sai_da_tela(operator, manager):
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])
    pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())

    assert build_pos(operator=operator).cash_runtime.pending_change_requests == ()


def test_as_acoes_do_pedido_de_troco_estao_no_contrato(operator):
    refs = {a.ref for a in build_pos(operator=operator).actions}
    assert {"request_change", "serve_change_request", "cancel_change_request"} <= refs


# ── Endpoints ─────────────────────────────────────────────────────────────


def test_endpoints_exigem_permissao_de_operar_pdv(client):
    user = get_user_model().objects.create_user(username="curioso", password="x")
    client.force_login(user)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)

    response = client.post(
        reverse("api-backstage-pos-change-request"),
        data={"client_request_id": "test-change_request-360", "kind": "coins"},
        content_type="application/json",
    )
    assert response.status_code in (401, 403)


def test_endpoint_pede_troco_e_devolve_a_ref(client, operator):
    _grant(operator, "operate_pos")
    client.force_login(operator)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)

    response = client.post(
        reverse("api-backstage-pos-change-request"),
        data={"client_request_id": "test-change_request-375", "amount": "20", "denominations": [50, 25], "note": "acabou moeda de 50 centavos"},
        content_type="application/json",
    )

    assert response.status_code == 200
    ref = response.json()["request_ref"]
    pedido = _requests(operator)[0]
    assert str(pedido["entry_id"]) == ref
    assert pedido["note"] == "acabou moeda de 50 centavos"


def test_endpoint_de_atender_sem_pin_devolve_o_codigo_do_desafio(client, operator):
    """A tela precisa do CÓDIGO para abrir o diálogo de PIN, não de um toast mudo."""
    _grant(operator, "operate_pos")
    client.force_login(operator)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    response = client.post(
        reverse("api-backstage-pos-change-request-serve", args=[str(entry.pk)]),
        data={"client_request_id": "test-change_request-397", },
        content_type="application/json",
    )

    # 422 é o dialeto do desafio de PIN em todo o PDV (mesmo da sangria): não é
    # "você não pode", é "falta a assinatura" — e a tela distingue pelo código.
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "manager_approval_required"


def test_endpoint_de_atender_com_pin_do_gerente_resolve(client, operator, manager):
    _grant(operator, "operate_pos")
    client.force_login(operator)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    response = client.post(
        reverse("api-backstage-pos-change-request-serve", args=[str(entry.pk)]),
        data={"client_request_id": "test-change_request-417", "manager_approval": _approval()},
        content_type="application/json",
    )

    assert response.status_code == 200
    shift = cash.open_shift_for_terminal(Terminal.default())
    assert _requests(operator)[0]["status"] == "served"
    # ⚠️ Net zero também pelo endpoint: o saldo do livro não mexeu.
    assert cash.balance(shift) == 10000


def test_endpoint_de_cancelar_resolve(client, operator):
    _grant(operator, "operate_pos")
    client.force_login(operator)
    from shopman.cashman.models import Terminal

    from shopman.backstage.tests.pos_test_runtime import bind_station
    bind_station(client, Terminal.default().ref)
    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    response = client.post(
        reverse("api-backstage-pos-change-request-cancel", args=[str(entry.pk)]),
        data={"client_request_id": "test-change_request-438", },
        content_type="application/json",
    )

    assert response.status_code == 200
    assert _requests(operator)[0]["status"] == "cancelled"


# ── Aviso ─────────────────────────────────────────────────────────────────


def test_o_pedido_anuncia_no_canal_de_caixa(operator, monkeypatch, django_capture_on_commit_callbacks):
    """O evento é um SINAL para as outras estações, não o dado em si.

    O corpo é mínimo (``kind``+``ref``+``status``, ADR-016): quem recebe refaz o
    fetch canônico da Projection do terminal, onde valor e cédulas moram atrás
    do mesmo gate ``cashman.operate_pos`` do canal. Valor no push seria uma
    segunda cópia da verdade, viajando por um caminho que ninguém audita.

    O publish é adiado para o COMMIT (ADR-016) — sem o `capture`, o evento nunca
    sairia dentro do teste e o assert seria mentira nas duas direções.
    """
    enviados = []
    monkeypatch.setattr(
        "shopman.shop.handlers._sse_emitters._publish_backstage",
        lambda kind, event_type, payload, scope: enviados.append((kind, event_type, payload, scope)),
    )

    with django_capture_on_commit_callbacks(execute=True):
        entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[50])

    assert enviados, "o pedido de troco precisa deixar sinal no canal de caixa"
    kind, event_type, payload, scope = enviados[-1]
    assert (kind, event_type) == ("cash", "backstage-cash-update")
    assert payload["kind"] == "change_request"
    assert payload["ref"] == str(entry.pk)
    assert payload["status"] == "pending"
    # Sinal mínimo: nada de valor nem cédulas no push.
    assert "amount_q" not in payload
    assert "denominations" not in payload
    # O escopo é o terminal — endereçável no dia do balcão + totem.
    assert scope == Terminal.default().ref


def test_a_segunda_assinatura_e_o_user_que_o_pin_autorizou(operator, manager):
    """Quem valida é quem persiste: o validador devolve o User autorizado.

    Antes o PIN era conferido num objeto e a assinatura gravada por outro — uma
    releitura pelo nome digitado, exigindo só `is_active + is_staff`, sem
    re-checar `cashman.adjust_shift`. Dá o mesmo resultado enquanto os dois
    momentos moram na mesma request, e é buraco pronto no refactor que os
    separar.
    """
    from shopman.shop.services.pos import validate_manager_override

    autorizado = validate_manager_override(
        _approval(), operator_username=operator.get_username(), action="cash_change_request_serve"
    )

    assert autorizado == manager
    assert autorizado.has_perm("cashman.adjust_shift")


def test_o_anuncio_sai_de_quem_ouve_a_linha_entrar_no_livro(operator, monkeypatch, django_capture_on_commit_callbacks):
    """Gravar direto no livro, sem passar pelo service do balcão, também anuncia.

    O anúncio é consequência do FATO (a linha entrou), não de alguém lembrar de
    anunciar: quem escreve por outro caminho — um comando, o Admin, um fluxo
    novo — não precisa saber que existe SSE.
    """
    enviados = []
    monkeypatch.setattr(
        "shopman.shop.handlers._sse_emitters._publish_backstage",
        lambda kind, event_type, payload, scope: enviados.append(payload),
    )
    shift = cash.open_shift_for_terminal(Terminal.default())

    with django_capture_on_commit_callbacks(execute=True):
        entry = cash.record(
            "change_requested", shift=shift, operator=operator, payload={"amount_q": 5000, "denominations": [1000]}
        )

    assert enviados, "a linha no livro é o que dispara o anúncio"
    assert enviados[-1]["kind"] == "change_request"
    assert enviados[-1]["ref"] == str(entry.pk)
    assert enviados[-1]["status"] == "pending"


def test_atender_o_pedido_anuncia_o_estado_do_PEDIDO_nao_o_do_atendimento(
    operator, manager, monkeypatch, django_capture_on_commit_callbacks
):
    enviados = []
    entry = pos_service.request_change(operator=operator, amount_raw="50")
    monkeypatch.setattr(
        "shopman.shop.handlers._sse_emitters._publish_backstage",
        lambda kind, event_type, payload, scope: enviados.append(payload),
    )

    with django_capture_on_commit_callbacks(execute=True):
        pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())

    assert enviados[-1]["ref"] == str(entry.pk)
    assert enviados[-1]["status"] == "served"


def test_change_request_alert_reaches_manager_and_resolves_on_cancel(operator):
    from shopman.backstage.models import OperatorAlert
    from shopman.backstage.services.alerts import list_active_alerts

    entry = pos_service.request_change(operator=operator, amount_raw="50", denominations=[1000, 50], note="Moedas para fila")
    alert = OperatorAlert.objects.get(pk=entry.payload["alert_id"])
    assert alert.type == "cash_change_requested"
    assert alert.audience == "operations"
    assert "R$ 50,00" in alert.message
    assert "marina" in alert.message
    assert "R$ 10,00" in alert.message
    assert "Moedas para fila" in alert.message
    assert alert in list_active_alerts()
    pos_service.cancel_change_request(operator=operator, request_ref=str(entry.pk))
    alert.refresh_from_db()
    assert alert.resolved_at is not None
    assert alert.resolved_by == "marina"
    assert alert not in list_active_alerts()


def test_change_request_alert_resolves_on_service(operator, manager):
    from shopman.backstage.models import OperatorAlert

    entry = pos_service.request_change(operator=operator, amount_raw="50")
    pos_service.serve_change_request(operator=operator, request_ref=str(entry.pk), manager_approval=_approval())
    alert = OperatorAlert.objects.get(pk=entry.payload["alert_id"])
    assert alert.resolved_at is not None


def test_change_request_failure_does_not_leave_orphan_alert(operator, monkeypatch):
    from shopman.backstage.models import OperatorAlert

    def fail(*args, **kwargs):
        raise POSError("Turno fechado")

    monkeypatch.setattr(pos_service, "_record", fail)
    with pytest.raises(POSError):
        pos_service.request_change(operator=operator, amount_raw="50")
    assert not OperatorAlert.objects.filter(type="cash_change_requested").exists()
