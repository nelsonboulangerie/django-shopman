"""Aceite das cinco lacunas da auditoria #4861.

A auditoria do PR #4851 mediu cinco lacunas no contrato da ficha DEV-2026-312 que descreve o lote
iFood:

1. A ficha manda os dois tipos novos entrarem em ``TYPE_CHOICES``, mas não em ``ORDER_TYPES``. O
   alerta de endereço/telefone nasce com público ``operations`` e não chega ao sino do Gestor de
   pedidos.
2. Depois do prazo do aceite, o aviso não pode oferecer ``Tentar de novo``. A ficha promete a
   frase do portal, mas nenhum aceite lia ``notice_text``.
3. No endereço, "traz as cinco chaves" não dizia se chave vazia conta. A decisão conservadora é
   contar como ausente: o evento volta ``failed``, sem ACK, e o endereço anterior fica.
4. No telefone, a releitura podia voltar vazia ou com o mesmo número. A decisão conservadora é
   não gravar fato falso: o evento volta ``failed``, sem ACK, e o iFood reentrega.
5. A prova do contrato oficial só procurava URL e palavras soltas no documento inteiro. Agora ela
   lê a seção §7 e exige as linhas exatas do dispatch, do prazo e dos eventos.

As lacunas 2, 3 e 4 já estão no código do main e viram trava; a 1 é o conserto; a 5 é a prova. A
ficha da frente (DEV-2026-1068) registra as cinco decisões, porque a DEV-2026-312 já entrou FECHADA
e o PR de código não edita outra ficha.

No ``main`` de antes (``df33d6a02``) este arquivo falha por ``AssertionError`` na lacuna 1 (o
público dos dois alertas é ``operations``) e nas lacunas 5 e da ficha (o arquivo do reparo não
existe). No PR, as cinco passam.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1068.md"
COMPROMISSO = RAIZ / "docs/coordination/commitments/DEV-2026-1068.json"
REFERENCIA = RAIZ / "docs/reference/ifood-outbound-verification.md"
ACEITE = "docs/tests/test_lacunas_4861_ficha.py"

# (número, fragmentos que a decisão precisa ter)
LACUNAS = (
    (1, ("ORDER_TYPES", "orders", "sino do Gestor")),
    (2, ("notice_text", "Tentar de novo", "portal")),
    (3, ("streetName", "vazio", "failed", "sem ACK")),
    (4, ("releitura", "vazio", "igual", "failed", "sem ACK", "fato falso")),
    (5, ("§7", "dispatch", "8 min", "DELIVERY_PHONE_CHANGE", "prova")),
)


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _secao(texto: str) -> str:
    # O cabeçalho de verdade começa a linha; a prova no JSON cita o mesmo texto.
    inicio = texto.find("\n## Decisões da auditoria #4861")
    assert inicio >= 0, "a ficha do reparo não registra as decisões da auditoria #4861"
    inicio += 1
    fim = texto.find("\n## ", inicio + 1)
    return texto[inicio:fim if fim >= 0 else len(texto)]


def _decisao(texto: str, numero: int) -> str:
    trecho = _secao(texto)
    marcador = f"- Lacuna {numero} ("
    inicio = trecho.find(marcador)
    assert inicio >= 0, f"a ficha do reparo não separa a lacuna {numero} da auditoria #4861"
    fim = trecho.find("\n- Lacuna ", inicio + 1)
    return " ".join(trecho[inicio:fim if fim >= 0 else len(trecho)].split())


def _aviso_vencido() -> SimpleNamespace:
    return SimpleNamespace(ref="IF-1", data={"ifood": {"confirm_by": "2000-01-01T00:00:00+00:00"}})


def test_lacuna_1_os_dois_alertas_de_mudanca_vao_ao_gestor_de_pedidos():
    from shopman.backstage.models import OperatorAlert

    assert OperatorAlert.audience_for_type("ifood_delivery_address_changed") == "orders"
    assert OperatorAlert.audience_for_type("ifood_delivery_phone_changed") == "orders"


def test_lacuna_2_aviso_vencido_nao_oferece_tentar_de_novo():
    from shopman.shop.services import ifood_accept_sync

    texto = ifood_accept_sync.notice_text(_aviso_vencido())
    assert "Tentar de novo" not in texto
    assert "portal" in texto.lower()


def test_lacuna_3_endereco_com_campo_vazio_nao_apaga_o_anterior():
    from shopman.shop.services.ifood_events import _apply_address_change

    order = SimpleNamespace(status="preparing")
    data = {
        "delivery_address": "Rua Velha, 10, Centro, Cidade, SP",
        "delivery_address_structured": {"route": "Rua Velha", "street_number": "10"},
    }
    event = {
        "metadata": {
            "address": {
                "streetName": "",
                "streetNumber": "99",
                "neighborhood": "Bairro Novo",
                "city": "Cidade",
                "state": "SP",
            },
        },
    }

    previous, current, applied, ok = _apply_address_change(order, data, event)

    assert (current, applied, ok) == ("", False, False)
    assert data["delivery_address"] == "Rua Velha, 10, Centro, Cidade, SP"
    assert data["delivery_address_structured"] == {"route": "Rua Velha", "street_number": "10"}


def test_lacuna_4_releitura_sem_numero_novo_nao_vira_fato_falso():
    from shopman.shop.services.ifood_events import _apply_phone_change

    order = SimpleNamespace(status="preparing")
    data = {"customer": {"phone": "0800 000"}}
    event = {"oldPhone": "0800 000"}

    # A releitura devolve o mesmo número que o pedido já tem.
    same = {"customer": {"phone": "0800 000"}}
    previous, current, applied, ok = _apply_phone_change(order, data, event, same)
    assert (current, applied, ok) == ("", False, False)
    assert data["customer"]["phone"] == "0800 000"

    # A releitura devolve telefone vazio: não há número legível.
    empty = {"customer": {"phone": ""}}
    previous, current, applied, ok = _apply_phone_change(order, data, event, empty)
    assert (current, applied, ok) == ("", False, False)
    assert data["customer"]["phone"] == "0800 000"


def test_lacuna_5_a_prova_do_contrato_oficial_e_exata():
    texto = _texto(FICHA)
    comandos = "\n".join(p["comando"] for p in _cabecalho(texto).get("provas", []))

    assert "docs/tests/test_lacunas_4861_ficha.py" in comandos


def test_a_referencia_tem_as_linhas_exatas_do_contrato_oficial():
    secao = _texto(REFERENCIA).split("## 7.", 1)[1]
    linhas = [linha.strip() for linha in secao.splitlines() if linha.strip()]

    # A seção inteira, na ordem: linha nova ou complemento contraditório reprova.
    assert linhas == [
        "Contratos conferidos na Merchant API (10/12/2026)",
        "Fonte oficial, lida antes do reparo DEV-2026-312:",
        '- `POST /order/v1.0/orders/{id}/dispatch` leva `{"deliveredBy": "MERCHANT"}` '
        "e só vale para entrega própria",
        "(`DELIVERY` com `deliveredBy = MERCHANT`):",
        "https://developer.ifood.com.br/pt-BR/docs/food/guides/modules/order/endpoints",
        "- O aceite tem 8 min (`createdAt` no imediato, `preparationStartDateTime` no agendado):",
        "https://developer.ifood.com.br/pt-BR/docs/food/guides/modules/order/fundamentals",
        "- `DELIVERY_ADDRESS_CHANGE_REQUESTED` (DAR) traz o novo endereço em `metadata.address`; "
        "`DELIVERY_PHONE_CHANGE`",
        "traz `oldPhone` e pede atualizar o contato:",
        "https://developer.ifood.com.br/pt-BR/docs/food/guides/modules/order/events",
        "- `RECOMMENDED_PREPARATION_START` é sugestão do Preparo Inteligente; "
        "vale o `preparationStartDateTime` quando ele",
        "for mais restritivo:",
        "https://developer.ifood.com.br/pt-BR/docs/food/guides/modules/order/scheduled-orders",
    ]


def test_o_reparo_entra_fechado_no_trilho_rapido_e_o_compromisso_feito():
    ficha = _cabecalho(_texto(FICHA))
    assert ficha["trilho"] == "rapido"
    assert ficha["estado"] == "FECHADA"
    assert ACEITE in ficha["aceite"]
    assert json.loads(_texto(COMPROMISSO))["estado"] == "FEITO"


def test_cada_lacuna_tem_decisao_na_ficha():
    texto = _texto(FICHA)
    for numero, fragmentos in LACUNAS:
        trecho = _decisao(texto, numero)
        for fragmento in fragmentos:
            assert fragmento in trecho, f"a lacuna {numero} não decide {fragmento!r}"
