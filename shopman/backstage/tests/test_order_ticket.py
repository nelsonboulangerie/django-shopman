"""A filipeta do pedido remoto — o papel que vai para o painel de parede.

Ela sai ANTES do pagamento, e é isso que separa esta suíte da do recibo: um
papel com total impresso, entregue antes de o dinheiro entrar, passa por
comprovante de pagamento se não disser o contrário. Os testes abaixo prendem as
três coisas que a filipeta não pode perder de vista — o que ela diz que NÃO é,
os dois vocabulários da janela combinada, e o carimbo de segunda via.
"""

from __future__ import annotations

import base64
from datetime import date, timedelta
from unittest.mock import patch

import pytest
from django.contrib.auth.models import Permission, User
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from django.utils import timezone
from shopman.orderman.models import Order, OrderItem

from shopman.backstage.services import order_ticket as tickets
from shopman.backstage.services.receipt_escpos import COLUMNS, ENCODING, order_ticket
from shopman.shop.models import Shop

pytestmark = [pytest.mark.django_db, pytest.mark.channels("web")]


# ── Cenário ───────────────────────────────────────────────────────────────


@pytest.fixture
def shop(db):
    return Shop.objects.create(
        name="Nelson Boulangerie",
        defaults={
            "pickup_slots": [
                {"ref": "slot-09", "label": "A partir das 9h", "starts_at": "09:00"},
                {"ref": "slot-12", "label": "A partir das 12h", "starts_at": "12:00"},
                {"ref": "slot-15", "label": "A partir das 15h", "starts_at": "15:00"},
            ]
        },
    )


def _order(ref: str, *, status: str = "accepted", items=(("Pão de fermentação natural", 2, 1800),), **data_extra) -> Order:
    data = {"customer": {"name": "Ana"}, "payment": {"method": "link"}}
    data.update(data_extra)
    order = Order.objects.create(
        ref=ref,
        channel_ref="web",
        status=status,
        total_q=sum(qty * price for _, qty, price in items),
        data=data,
    )
    for seq, (name, qty, price) in enumerate(items, start=1):
        OrderItem.objects.create(
            order=order,
            line_id=str(seq),
            sku=f"SKU-{seq}",
            name=name,
            qty=qty,
            unit_price_q=price,
            line_total_q=qty * price,
        )
    return order


def _texto(papel: bytes) -> str:
    return papel.decode(ENCODING, "replace")


def _linhas(papel: bytes) -> list[str]:
    """As linhas do papel SEM os bytes de controle de corpo duplo.

    ``GS ! n`` vive colado ao texto da linha que ele engorda; deixá-lo dentro
    faria toda asserção sobre a linha de destaque procurar caracteres de
    controle junto com o texto.
    """
    limpo = _texto(papel).replace("\x1d!\x11", "").replace("\x1d!\x00", "")
    return [linha.rstrip() for linha in limpo.split("\n")]


# ── O que ela DIZ QUE NÃO É ───────────────────────────────────────────────


def test_a_filipeta_diz_que_nao_e_nota_nem_comprovante_de_pagamento(shop):
    """⚠️ Ela nasce antes do pagamento e traz um total impresso.

    Sem estas duas frases, um papel com "TOTAL R$ 36,00" na mão do cliente é
    indistinguível de um recibo — e quem o guarda tem toda a razão em achar que
    já pagou.
    """
    papel = order_ticket(_order("ORD-T1"))

    # Em DESTAQUE (corpo duplo), por exigência legal: a ficha viaja com a
    # sacola, e documento não fiscal entregue ao consumidor final tem de dizer
    # "NÃO É DOCUMENTO FISCAL" destacado (Ajuste SINIEF 32/24).
    assert "\x1d!\x11 NÃO É DOCUMENTO FISCAL" in _texto(papel)
    assert "não comprova pagamento" in _texto(papel)


# ── A ficha VIAJA com a sacola: o filtro de identificação vale para ela ──


def _pedido_de_marketplace(ref: str, *, delivered_by: str | None = "IFOOD") -> Order:
    """Entrega do iFood, com tudo o que o cliente deu — e que não pode sair."""
    ifood = {"display_id": "7K2Q"}
    if delivered_by:
        ifood["delivered_by"] = delivered_by
    return _order(
        ref,
        customer={"name": "Ana Souza", "phone": "+5543999990000", "phone_localizer": "12345678"},
        fulfillment_type="delivery",
        delivery_address="Rua das Flores, 100",
        order_notes="Deixar na portaria",
        ifood=ifood,
    )


@pytest.mark.parametrize("delivered_by", ["IFOOD", None])
def test_ficha_de_entrega_de_terceiro_sai_sem_identificar_o_cliente(shop, delivered_by):
    """⚠️ Grampeada na sacola do iFood, a ficha entregava ao parceiro nome,
    telefone, endereço e observação do cliente — o que a via do entregador
    existe para proteger. Responsável não informado desce junto: na dúvida, a
    casa não repete dado pessoal."""
    papel = _texto(order_ticket(_pedido_de_marketplace(f"ORD-MKT-{delivered_by}", delivered_by=delivered_by)))

    for dado in ("Ana Souza", "+5543999990000", "Rua das Flores", "Deixar na portaria"):
        assert dado not in papel
    assert "Endereço, telefone e nome do cliente" in papel
    # A ausência é DITA, e o número do iFood ocupa a posição do nome.
    linhas = _linhas(order_ticket(_pedido_de_marketplace("ORD-MKT-X")))
    posicao_do_nome = linhas.index(next(linha for linha in linhas if linha.strip() == "ENTREGA")) + 1
    assert linhas[posicao_do_nome].strip() == "iFood #7K2Q"


def test_o_localizador_do_rele_de_voz_sobrevive_ao_filtro(shop):
    """Ele não identifica ninguém: é um código de relé, e sem ele ninguém
    completa a ligação."""
    papel = _texto(order_ticket(_pedido_de_marketplace("ORD-MKT-LOC")))

    assert "Localizador iFood: 12345678" in papel


def test_entrega_da_casa_continua_com_endereco_e_nome(shop):
    """Contraprova: a transportadora da casa não tem app, e o endereço só
    existe para ela no papel."""
    papel = _texto(order_ticket(_pedido_de_marketplace("ORD-MERCHANT", delivered_by="MERCHANT")))

    assert "Ana Souza" in papel
    assert "Rua das Flores, 100" in papel
    assert "Deixar na portaria" in papel


def test_pedido_em_ABERTO_grita_que_o_pagamento_esta_pendente(shop):
    papel = _texto(order_ticket(_order("ORD-T2")))

    assert "*** PAGAMENTO PENDENTE ***" in papel


def test_pedido_PAGO_nao_grita_pendencia(shop):
    """O aviso é sobre este pedido, não decoração do leiaute."""
    pago = _order("ORD-T3", payment={"method": "pix", "status": "captured"})

    papel = _texto(order_ticket(pago))

    assert "PAGAMENTO PENDENTE" not in papel
    assert "Pago" in papel


def _com_economia(ref: str) -> Order:
    # O snapshot é selado na criação: o pedido nasce com ele, nunca o ganha depois.
    order = Order.objects.create(
        ref=ref,
        channel_ref="web",
        status="accepted",
        total_q=3600,
        data={"customer": {"name": "Ana"}, "payment": {"method": "link"}},
        snapshot={
            "pricing": {
                "discount": {
                    "savings": {"message": "Hoje economizou R$ 3,00 por ser da Equipe"}
                }
            }
        },
    )
    OrderItem.objects.create(
        order=order,
        line_id="1",
        sku="SKU-1",
        name="Pão de fermentação natural",
        qty=2,
        unit_price_q=1800,
        line_total_q=3600,
    )
    return order


def test_economia_do_grupo_imprime_na_ficha(shop):
    """A mensagem do grupo sai do snapshot imutável do pedido, não do cadastro vivo."""
    papel = _texto(order_ticket(_com_economia("ORD-SAV")))

    assert "Hoje economizou R$ 3,00" in papel
    assert "por ser da Equipe" in papel


def test_economia_do_grupo_imprime_no_recibo(shop):
    from shopman.backstage.services.receipt_escpos import sale_receipt

    papel = sale_receipt(_com_economia("ORD-SAV2")).decode(ENCODING, "replace")

    assert "Hoje economizou R$ 3,00" in papel
    assert "por ser da Equipe" in papel


# ── O bloco que se lê de longe ────────────────────────────────────────────


def test_o_papel_destaca_dia_janela_recebimento_e_nome(shop):
    """O painel é físico e se lê a metros. Estes quatro são o que se lê de longe."""
    amanha = timezone.localdate() + timedelta(days=1)
    order = _order(
        "ORD-T4",
        delivery_date=amanha.isoformat(),
        delivery_time_slot="slot-12",
        fulfillment_type="delivery",
        customer={"name": "Ana"},
    )

    destaque = [linha.strip() for linha in _linhas(order_ticket(order)) if "\x1d" not in linha]

    assert "AMANHÃ" in destaque
    assert "A PARTIR DAS 12H" in destaque
    assert "ENTREGA" in destaque
    assert "Ana" in destaque


def test_retirada_e_entrega_nao_se_parecem_no_papel(shop):
    retirada = _order("ORD-T5", fulfillment_type="pickup")
    entrega = _order("ORD-T6", fulfillment_type="delivery")

    assert "RETIRADA" in _texto(order_ticket(retirada))
    assert "ENTREGA" in _texto(order_ticket(entrega))


def test_nome_comprido_encurta_pelo_MEIO_e_nao_pelo_fim(shop):
    """"Maria Aparecida da Silva Xavier" cortado no fim é o nome de ninguém."""
    order = _order("ORD-T7", customer={"name": "Maria Aparecida da Silva Xavier"})

    papel = _texto(order_ticket(order))

    assert "Maria Xavier" in papel
    # O nome inteiro continua no corpo — o encurtamento é só do destaque.
    assert "Cliente: Maria Aparecida da Silva Xavier" in papel


# ── ⚠️ Os DOIS vocabulários de `delivery_time_slot` ───────────────────────


def test_a_ENCOMENDA_imprime_o_rotulo_do_slot_e_NUNCA_o_ref(shop):
    """⚠️ ``"slot-09"`` na cara do cliente é identificador vazando.

    A chave carrega dois vocabulários (data-schemas) e quem imprime tem de
    tolerar os dois. Este é o lado da encomenda: ref canônico.
    """
    order = _order(
        "ORD-T8",
        delivery_date=(timezone.localdate() + timedelta(days=3)).isoformat(),
        delivery_time_slot="slot-09",
    )

    papel = _texto(order_ticket(order))

    assert "A PARTIR DAS 9H" in papel
    assert "slot-09" not in papel.lower()


def test_a_venda_do_DIA_no_PDV_imprime_o_par_de_horas(shop):
    """O outro lado da mesma chave: a meia hora do expediente, que se lê sozinha."""
    order = _order(
        "ORD-T9",
        delivery_date=timezone.localdate().isoformat(),
        delivery_time_slot="14:00-14:30",
    )

    papel = _texto(order_ticket(order))

    assert "14H ÀS 14H30" in papel


def test_janela_desconhecida_nao_sai_crua_nem_some(shop):
    """Ref cru é identificador vazando; em branco é o compromisso sumindo do papel."""
    order = _order("ORD-T10", delivery_time_slot="slot-inexistente")

    with patch("shopman.shop.services.fulfillment_window.logger"):
        papel = _texto(order_ticket(order))

    assert "HORÁRIO NÃO RECONHECIDO" in papel
    assert "SLOT-INEXISTENTE" not in papel


# ── ⚠️ O pedido SEM agendamento ───────────────────────────────────────────


def test_pedido_sem_data_combinada_nao_finge_ser_de_hoje(shop):
    """⚠️ Não existe campo ``scheduled_for``; a ausência é `delivery_date` vazia.

    Chamar de "HOJE" o pedido que ninguém agendou o jogaria para o topo do
    painel como trabalho de agora. Ele diz o que é.
    """
    order = _order("ORD-T11")

    papel = _texto(order_ticket(order))

    assert "SEM AGENDAMENTO" in papel
    assert "HOJE" not in papel


def test_pedido_de_HOJE_diz_hoje(shop):
    order = _order("ORD-T12", delivery_date=timezone.localdate().isoformat())

    assert "HOJE" in _texto(order_ticket(order))


# ── O corpo ───────────────────────────────────────────────────────────────


def test_o_papel_traz_itens_endereco_e_as_DUAS_notas_com_nome(shop):
    """As notas são de donos diferentes: o cliente pediu, a cozinha anotou."""
    order = _order(
        "ORD-T13",
        items=(("Croissant de amêndoas", 3, 1200),),
        fulfillment_type="delivery",
        delivery_address="Rua das Flores, 123",
        delivery_address_structured={"complement": "apto 42", "delivery_instructions": "portão azul"},
        order_notes="Sem cebola, por favor",
        kitchen_note="Embalar separado",
    )

    papel = _texto(order_ticket(order))

    assert "3 x Croissant de amêndoas" in papel
    assert "Rua das Flores, 123 - apto 42" in papel
    assert "Referência: portão azul" in papel
    assert "Observação do cliente:" in papel
    assert "Sem cebola, por favor" in papel
    assert "Nota da cozinha:" in papel
    assert "Embalar separado" in papel


def test_a_retirada_nao_imprime_bloco_de_endereco(shop):
    order = _order("ORD-T14", fulfillment_type="pickup", delivery_address="Rua das Flores, 123")

    assert "ENTREGAR EM:" not in _texto(order_ticket(order))


def test_o_valor_da_linha_sai_INTEIRO_mesmo_na_encomenda_de_festa(shop):
    """⚠️ "R$ 12.345,67" tem 12 colunas; goteira apertada comeria o último dígito."""
    order = _order("ORD-T15b", items=(("Pão de fermentação natural com sementes", 29, 42_571),))

    assert "R$ 12.345,59" in _texto(order_ticket(order))


def test_nenhuma_linha_passa_de_48_colunas(shop):
    """48 colunas foram medidas com régua no papel; estourar é texto perdido."""
    order = _order(
        "ORD-T15",
        items=(("Pão de fermentação natural com sementes e castanhas do Pará", 12, 4250),),
        fulfillment_type="delivery",
        delivery_address="Rua Comendador Alberto Bonfiglioli Sobrinho, 1234, Jardim das Américas",
        order_notes="Por favor entregar depois das dezoito horas porque não tem ninguém em casa antes",
    )

    for linha in _linhas(order_ticket(order)):
        assert len(linha) <= COLUMNS, f"linha estourou a bobina: {linha!r}"


def test_o_papel_impoe_a_tabela_de_acento_e_reseta_a_impressora(shop):
    papel = order_ticket(_order("ORD-T16"))

    assert papel.startswith(bytes([0x1B, ord("@")])), "sem reset, herda estado do job anterior"
    assert bytes([0x1B, ord("t"), 3]) in papel
    assert papel.endswith(bytes([0x1D, ord("V"), 1])), "sem corte, a filipeta seguinte vem colada"


def test_o_QR_aponta_para_o_acompanhamento_do_pedido(shop, settings):
    settings.SHOPMAN_STOREFRONT_BASE_URL = "https://nelson.com.br"

    papel = tickets.ticket_bytes(_order("ORD-T17"))

    assert b"https://nelson.com.br/pedido/ORD-T17" in papel
    assert bytes([0x1D, 0x28, 0x6B]) in papel, "faltou o comando de QR"


def test_sem_base_de_loja_o_papel_sai_SEM_o_QR_do_cliente(shop, settings):
    """Melhor sem QR do que com um QR que não abre nada.

    O QR de CONFERÊNCIA da sacola (o da casa, lido no posto Saída) continua:
    ele não depende da loja online. Sobra um QR só, e ele não é um endereço.
    """
    settings.SHOPMAN_STOREFRONT_BASE_URL = ""

    papel = tickets.ticket_bytes(_order("ORD-T18"))

    imprime_qr = bytes([0x1D, 0x28, 0x6B, 0x03, 0x00, 0x31, 0x51, 0x30])
    assert b"http" not in papel
    assert papel.count(imprime_qr) == 1
    assert papel.count(b"VP-ORD-T18-1-1-") == 1


# ── A janela do lote ──────────────────────────────────────────────────────


def test_o_padrao_do_lote_e_a_semana_QUE_VEM(shop):
    """⚠️ Divergência deliberada do relatório de produção (7 dias para trás).

    O painel de filipetas pergunta o que a casa prometeu, não o que aconteceu.
    """
    hoje = timezone.localdate()

    date_from, date_to = tickets.parse_period(None, None)

    assert date_from == hoje
    assert date_to == hoje + timedelta(days=6)


def test_intervalo_invertido_e_TROCADO_e_nao_recusado(shop):
    date_from, date_to = tickets.parse_period("2026-09-10", "2026-09-04")

    assert (date_from.isoformat(), date_to.isoformat()) == ("2026-09-04", "2026-09-10")


def test_data_ilegivel_cai_no_padrao_em_vez_de_estourar(shop):
    hoje = date(2026, 9, 4)


    date_from, date_to = tickets.parse_period("ontem", "2026-09-10", today=hoje)

    assert date_from == hoje
    assert date_to.isoformat() == "2026-09-10"


# ── O lote ────────────────────────────────────────────────────────────────


def test_o_lote_vai_pela_data_COMBINADA_e_nao_pela_data_da_venda(shop):
    """A encomenda feita hoje para sábado é filipeta de sábado."""
    hoje = timezone.localdate()
    sabado = hoje + timedelta(days=3)
    encomenda = _order("ORD-B1", delivery_date=sabado.isoformat())
    _order("ORD-B2", delivery_date=(hoje + timedelta(days=30)).isoformat())

    refs = [o.ref for o in tickets.orders_for_period(sabado, sabado)]

    assert refs == [encomenda.ref]


def test_pedido_sem_data_combinada_entra_pelo_dia_em_que_foi_feito(shop):
    hoje = timezone.localdate()
    order = _order("ORD-B3")

    refs = [o.ref for o in tickets.orders_for_period(hoje, hoje)]

    assert order.ref in refs


def test_o_lote_sai_na_ordem_do_PAINEL_dia_e_depois_hora(shop):
    hoje = timezone.localdate()
    amanha = hoje + timedelta(days=1)
    _order("ORD-B-TARDE", delivery_date=hoje.isoformat(), delivery_time_slot="slot-15")
    _order("ORD-B-CEDO", delivery_date=hoje.isoformat(), delivery_time_slot="slot-09")
    _order("ORD-B-AMANHA", delivery_date=amanha.isoformat(), delivery_time_slot="slot-09")

    refs = [o.ref for o in tickets.orders_for_period(hoje, amanha)]

    assert refs == ["ORD-B-CEDO", "ORD-B-TARDE", "ORD-B-AMANHA"]


def test_o_pedido_sem_janela_vai_para_o_FIM_do_dia_dele(shop):
    """Ausência de hora é "não combinado", não meia-noite."""
    hoje = timezone.localdate()
    _order("ORD-B-SEM-JANELA", delivery_date=hoje.isoformat())
    _order("ORD-B-COM-JANELA", delivery_date=hoje.isoformat(), delivery_time_slot="slot-15")

    refs = [o.ref for o in tickets.orders_for_period(hoje, hoje)]

    assert refs == ["ORD-B-COM-JANELA", "ORD-B-SEM-JANELA"]


def test_pedido_cancelado_nao_vai_para_a_parede(shop):
    hoje = timezone.localdate()
    _order("ORD-B-MORTO", status="cancelled", delivery_date=hoje.isoformat())

    assert tickets.orders_for_period(hoje, hoje) == []


def test_venda_de_BALCAO_nao_vai_para_a_parede(shop):
    """⚠️ A venda de balcão não tem ``delivery_date`` e entrava pelo ramo "feito
    hoje": o lote do dia imprimia um papel por café vendido. A mercadoria já saiu
    na mão do cliente — não é compromisso de ninguém. Mesma régua do Gestor."""
    hoje = timezone.localdate()
    _order("ORD-B-BALCAO", origin_channel="pos", pos={"sales_mode": "counter"})
    _order("ORD-B-ENCOMENDA-PDV", origin_channel="pos", pos={"sales_mode": "order"}, delivery_date=hoje.isoformat())
    _order("ORD-B-LOJA", delivery_date=hoje.isoformat())

    refs = [o.ref for o in tickets.orders_for_period(hoje, hoje)]

    assert "ORD-B-BALCAO" not in refs
    assert set(refs) == {"ORD-B-ENCOMENDA-PDV", "ORD-B-LOJA"}


def test_periodo_vazio_devolve_lista_vazia(shop):
    futuro = timezone.localdate() + timedelta(days=400)

    assert tickets.orders_for_period(futuro, futuro) == []


# ── Os endpoints ──────────────────────────────────────────────────────────


@pytest.fixture
def gestor(db, shop):
    """Operador do Gestor: staff + ``shop.manage_orders``, NÃO superusuário."""
    user = User.objects.create_user("gestor-filipeta", password="pw", is_staff=True)
    user.user_permissions.add(
        Permission.objects.get(
            content_type=ContentType.objects.get(app_label="shop", model="shop"),
            codename="manage_orders",
        )
    )
    return user


@pytest.fixture
def logado(client, gestor):
    client.force_login(gestor)
    return client


def test_o_servidor_entrega_os_bytes_prontos_de_UMA_filipeta(logado, shop):
    """A tela relaia; ela não sabe compor ESC/POS nem precisa saber."""
    order = _order("ORD-E1")

    corpo = logado.post(reverse("api-backstage-order-ticket-escpos", args=[order.ref])).json()

    papel = base64.b64decode(corpo["payload_b64"])
    assert papel.startswith(bytes([0x1B, 0x40]))
    assert corpo["title"] == "filipeta:ORD-E1"
    assert corpo["reprint"] is False


def test_filipeta_de_pedido_inexistente_e_404(logado, shop):
    assert logado.post(reverse("api-backstage-order-ticket-escpos", args=["NAO-EXISTE"])).status_code == 404


def test_staff_SEM_manage_orders_nao_imprime_filipeta(client, db, shop):
    User.objects.create_user("sem-permissao", password="pw", is_staff=True)
    client.login(username="sem-permissao", password="pw")
    order = _order("ORD-E2")

    resposta = client.post(reverse("api-backstage-order-ticket-escpos", args=[order.ref]))

    assert resposta.status_code in (401, 403)


# ── ⚠️ O carimbo de segunda via ───────────────────────────────────────────


def test_a_SEGUNDA_composicao_sai_carimbada(logado, shop):
    """Sem a marca, o painel ganha uma cópia que passa por original."""
    order = _order("ORD-E3")
    url = reverse("api-backstage-order-ticket-escpos", args=[order.ref])

    primeira = logado.post(url).json()
    segunda = logado.post(url).json()

    assert primeira["reprint"] is False
    assert segunda["reprint"] is True
    assert "REIMPRESSÃO" in _texto(base64.b64decode(segunda["payload_b64"]))
    assert "REIMPRESSÃO" not in _texto(base64.b64decode(primeira["payload_b64"]))


def test_o_carimbo_fica_gravado_no_pedido(logado, shop):
    order = _order("ORD-E4")

    logado.post(reverse("api-backstage-order-ticket-escpos", args=[order.ref]))

    order.refresh_from_db()
    assert order.data["ticket_printed_at"]


def test_o_lote_carimba_pedido_a_pedido(logado, shop):
    hoje = timezone.localdate()
    ja_impresso = _order("ORD-E6", delivery_date=hoje.isoformat())
    ja_impresso.data["ticket_printed_at"] = timezone.now().isoformat()
    ja_impresso.save(update_fields=["data"])
    novo = _order("ORD-E7", delivery_date=hoje.isoformat())

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat()},
    ).json()

    assert corpo["count"] == 2
    assert corpo["reprint_count"] == 1
    assert set(corpo["refs"]) == {ja_impresso.ref, novo.ref}
    novo.refresh_from_db()
    assert novo.data["ticket_printed_at"]


def test_o_lote_sai_como_filipetas_CONSECUTIVAS_num_trabalho_so(logado, shop):
    """Cada filipeta termina no corte parcial; um POST rende N papéis destacáveis."""
    hoje = timezone.localdate()
    _order("ORD-E8", delivery_date=hoje.isoformat())
    _order("ORD-E9", delivery_date=hoje.isoformat())

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat()},
    ).json()

    papel = base64.b64decode(corpo["payload_b64"])
    assert papel.count(bytes([0x1D, ord("V"), 1])) == 2
    assert b"ORD-E8" in papel and b"ORD-E9" in papel


def test_periodo_sem_pedido_devolve_lote_vazio(logado, shop):
    futuro = (timezone.localdate() + timedelta(days=400)).isoformat()

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"), {"date_from": futuro, "date_to": futuro}
    ).json()

    assert corpo["count"] == 0
    assert base64.b64decode(corpo["payload_b64"]) == b""


def test_lote_maior_que_a_bobina_e_RECUSADO_antes_de_carimbar(logado, shop, monkeypatch):
    """⚠️ O custo do intervalo digitado errado é o rolo inteiro no chão."""
    monkeypatch.setattr(tickets, "MAX_BATCH", 1)
    hoje = timezone.localdate()
    a = _order("ORD-E10", delivery_date=hoje.isoformat())
    _order("ORD-E11", delivery_date=hoje.isoformat())

    resposta = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat()},
    )

    assert resposta.status_code == 409
    a.refresh_from_db()
    assert "ticket_printed_at" not in (a.data or {})


def test_GET_nao_compoe_nem_carimba_via_nenhuma(logado, shop):
    """Pedir os bytes é emitir a via: só o POST compõe. Um GET (pré-carga, aba
    reaberta, robô) nunca gasta a primeira via do pedido."""
    hoje = timezone.localdate()
    order = _order("ORD-GET", delivery_date=hoje.isoformat())

    rotas = (
        reverse("api-backstage-order-ticket-escpos", args=[order.ref]),
        reverse("api-backstage-order-courier-ticket-escpos", args=[order.ref]),
        reverse("api-backstage-order-tickets-escpos") + f"?date_from={hoje}&date_to={hoje}",
    )
    for rota in rotas:
        assert logado.get(rota).status_code == 405

    order.refresh_from_db()
    assert "ticket_printed_at" not in (order.data or {})
    assert "courier_ticket_printed_at" not in (order.data or {})


def test_o_lote_le_periodo_e_recorte_do_corpo_JSON(logado, shop):
    """O corpo que a tela manda: período e refs separados por vírgula."""
    hoje = timezone.localdate()
    a = _order("ORD-J1", delivery_date=hoje.isoformat())
    _order("ORD-J2", delivery_date=hoje.isoformat())

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        data={"date_from": hoje.isoformat(), "date_to": hoje.isoformat(), "refs": a.ref},
        content_type="application/json",
    ).json()

    assert corpo["refs"] == [a.ref]
    assert corpo["reprint_count"] == 0


# ── A rota do lote não pode ser engolida pelo `<str:ref>` ─────────────────


def test_a_rota_do_lote_nao_e_confundida_com_um_ref_de_pedido(logado, shop):
    """⚠️ ``orders/tickets/escpos/`` casa com ``orders/<str:ref>/…`` se vier depois."""
    resposta = logado.post(reverse("api-backstage-order-tickets-escpos"))

    assert resposta.status_code == 200
    assert "refs" in resposta.json()


def test_a_previa_legada_do_lote_continua_disponivel_sem_carimbar(logado, shop):
    """A tela antiga saiu, mas o contrato de leitura não quebra nesta release."""
    hoje = timezone.localdate()
    order = _order("ORD-PREVIEW", delivery_date=hoje.isoformat())

    resposta = logado.get(
        reverse("api-backstage-order-tickets"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat()},
    )

    assert resposta.status_code == 200
    assert resposta.json()["count"] == 1
    order.refresh_from_db()
    assert "ticket_printed_at" not in order.data


# ── O recorte: imprimir o que a tela MOSTRA ───────────────────────────────


def test_o_lote_imprime_so_o_recorte_visivel_na_ordem_do_painel(logado, shop):
    """"Imprimir 2 vias" com o filtro ligado imprime as duas que o operador vê."""
    hoje = timezone.localdate()
    tarde = _order("ORD-R1", delivery_date=hoje.isoformat(), delivery_time_slot="slot-15")
    fora = _order("ORD-R2", delivery_date=hoje.isoformat())
    cedo = _order("ORD-R3", delivery_date=hoje.isoformat(), delivery_time_slot="slot-09")

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat(), "refs": f"{tarde.ref},{cedo.ref}"},
    ).json()

    assert corpo["refs"] == [cedo.ref, tarde.ref]
    fora.refresh_from_db()
    assert "ticket_printed_at" not in (fora.data or {})


def test_o_recorte_nunca_alarga_o_lote(logado, shop):
    """Ref de fora do período (ou de venda de Balcão) não sai, mesmo pedido."""
    hoje = timezone.localdate()
    longe = _order("ORD-R4", delivery_date=(hoje + timedelta(days=30)).isoformat())

    corpo = logado.post(
        reverse("api-backstage-order-tickets-escpos"),
        {"date_from": hoje.isoformat(), "date_to": hoje.isoformat(), "refs": longe.ref},
    ).json()

    assert corpo["count"] == 0


@pytest.mark.parametrize("method,tenders,cash_due", [
    ("cash", [], 3600),
    ("mixed", [{"method": "cash", "amount_q": 2000, "collection": "on_delivery", "status": "pending"},
               {"method": "credit", "amount_q": 1600, "collection": "on_delivery", "status": "pending"}], 2000),
])
def test_delivery_ticket_states_cash_tender_and_correct_change(shop, method, tenders, cash_due):
    order = _order("ORD-CHANGE", fulfillment_type="delivery", delivery_address="Rua Azul, 42",
                   payment={"method": method, "collection": "on_delivery", "change_for_q": 5000, "tenders": tenders})
    lines = _linhas(order_ticket(order))
    paper = "\n".join(lines)
    from shopman.utils.monetary import format_money

    assert "COBRAR NA ENTREGA" in paper
    assert any("Troco para" in line and "R$ 50,00" in line for line in lines)
    assert any("Levar de troco" in line and f"R$ {format_money(5000 - cash_due)}" in line for line in lines)
    assert paper.index("Rua Azul, 42") < paper.index("ITENS (")
    if method == "mixed":
        assert "R$ 20,00" in paper
        assert "R$ 16,00" in paper


def test_paid_delivery_ticket_does_not_ask_courier_to_collect_again(shop):
    order = _order("ORD-CHANGE-PAID", fulfillment_type="delivery", payment={
        "method": "cash", "collection": "on_delivery", "status": "captured", "change_for_q": 5000,
    })
    paper = _texto(order_ticket(order))
    assert "COBRAR NA ENTREGA" not in paper
    assert "Levar de troco" not in paper
    assert "Pago" in paper


def test_delivery_ticket_without_change_amount_requests_confirmation(shop):
    order = _order("ORD-NO-CHANGE", fulfillment_type="delivery", payment={"method": "cash", "collection": "on_delivery"})
    paper = _texto(order_ticket(order))
    assert "Troco: não informado; confirmar com cliente" in paper
    assert "Levar de troco" not in paper


def test_o_papel_se_chama_ficha_do_pedido_e_nunca_comprovante(shop):
    """O papel que diz no rodapé que não comprova pagamento não pode se
    apresentar como "comprovante" no topo."""
    order = _order("ORD-FICHA")
    linhas = _linhas(order_ticket(order))

    assert "Ficha do pedido" in [linha.strip() for linha in linhas]
    assert not any("Comprovante de pedido" in linha for linha in linhas)


# ── Uma via por volume ────────────────────────────────────────────────────

_CORTE = bytes([0x1D, ord("V"), 1])


def test_com_mais_de_um_volume_sai_uma_via_por_volume_com_volume_k_de_n(shop):
    """Quem embalou declarou 3 volumes: cada sacola leva a sua via ("Volume k de 3")."""
    papel = tickets.ticket_bytes(_order("ORD-VOL3", volumes=3))
    linhas = [linha.strip() for linha in _linhas(papel)]
    assert [linha for linha in linhas if linha.startswith("Volume ")] == [
        "Volume 1 de 3", "Volume 2 de 3", "Volume 3 de 3",
    ]
    # Três papéis inteiros: três cortes, três cabeçalhos.
    assert papel.count(_CORTE) == 3
    assert _texto(papel).count("Ficha do pedido") == 3


@pytest.mark.parametrize("volumes", [None, 1])
def test_sem_volumes_ou_com_um_so_sai_uma_via_sem_a_linha_de_volume(shop, volumes):
    extra = {} if volumes is None else {"volumes": volumes}
    papel = tickets.ticket_bytes(_order(f"ORD-VOL-{volumes}", **extra))
    assert "Volume " not in _texto(papel)
    assert papel.count(_CORTE) == 1
