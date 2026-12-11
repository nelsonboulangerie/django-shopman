"""Aceite do reparo das lacunas da auditoria #4777 na ficha DEV-2026-279.

A auditoria do PR #4774 (árvore 5c39d0c5f96d) mediu três lacunas na ficha que documenta a frente do
fiscal (#3448, #3449, #3463):

1. A ficha promete que a data que não é ISO, como "ontem", copia a nota sem horário e não para o deploy,
   mas o aceite congelado só cobria uma data ISO; uma implementação que levantasse exceção ou ignorasse o
   pedido nesse caso ainda passaria.
2. A ficha atribuía ao esquema uma regra de escolha conservadora que não existe; o grupo Fiscal foi uma
   decisão de navegação do executor, reversível, sem a palavra do dono.
3. A ficha deixava a chave fiscal duplicada como "Decisão a confirmar com o dono", embora a Tarefa 3 já
   mandasse abortar sem gravar; a execução ficava autorizada a implementar uma decisão aberta.

No main de antes este aceite falha por ``AssertionError``: a ficha DEV-2026-1048 não existe, a ficha
DEV-2026-279 ainda inventa a regra do esquema e deixa a chave duplicada "a confirmar", e o caso da data não
ISO não existe. No PR, ele lê a ficha real e os testes. O caso da data não ISO exercita a migração 0150 no
banco de teste; o resto não toca banco, rede nem browser.
"""

from __future__ import annotations

import importlib
import json
from pathlib import Path

import pytest
from django.apps import apps as django_apps
from shopman.fiscalman.models import FiscalDocument
from shopman.orderman.models import Order

from shopman.shop.tests.fiscal_document_support import access_key_for

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1048.md"
HISTORICA = RAIZ / "docs/frentes/DEV-2026-279.md"
ACEITE = "docs/tests/test_lacunas_4777.py"
TESTE = RAIZ / "shopman/shop/tests/test_nota_lida_do_documento.py"
ADMIN = RAIZ / "shopman/shop/tests/test_fiscal_document_admin.py"
MIGRATION = "shopman.shop.migrations.0150_nota_do_pedido_no_documento_fiscal"
CASO_DATA = "test_a_legacy_note_with_a_non_iso_date_is_copied_without_the_time"
CASO_CHAVE = "test_a_key_owned_by_another_order_stops_without_writing"
CASO_MENU = "test_the_menu_offers_the_notes_in_their_own_group"


def _texto(caminho: Path) -> str:
    assert caminho.is_file(), f"falta {caminho.relative_to(RAIZ)}"
    return caminho.read_text(encoding="utf-8")


def _prosa(caminho: Path) -> str:
    return " ".join(_texto(caminho).split())


def _cabecalho(texto: str) -> dict:
    linhas = texto.splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _corpo(texto: str, nome: str) -> str:
    assert f"def {nome}(" in texto, f"falta o teste {nome}"
    return texto.split(f"def {nome}(")[1].split("\ndef ")[0]


def _frente() -> dict:
    cabecalho = _cabecalho(_texto(FICHA))
    assert cabecalho["id"] == "DEV-2026-1048"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    for caminho in (
        ACEITE,
        "docs/frentes/DEV-2026-279.md",
    ):
        assert caminho in tarefa["pode_tocar"], f"{caminho} fora do pode_tocar"
    prosa = _prosa(FICHA)
    for numero in (1, 2, 3):
        assert f"Lacuna {numero}:" in prosa, f"a ficha não registra a lacuna {numero}"
    return cabecalho


def test_lacuna_1_a_data_nao_iso_tem_teste_e_fica_sem_horario():
    _frente()
    corpo = _corpo(_texto(Path(__file__)), CASO_DATA)
    assert '"nfce_authorized_at": "ontem"' in corpo, "o teste não usa a data que não é ISO"
    assert 'FiscalDocument.objects.get(reference="LAC4777-SEM-DATA")' in corpo, (
        "o teste não procura o documento da nota antiga"
    )
    assert "document.status == FiscalDocument.Status.AUTHORIZED" in corpo, (
        "o teste não afirma a nota autorizada"
    )
    assert "document.authorized_at is None" in corpo, "o teste não afirma a nota sem horário"
    assert "pytest.raises" not in corpo, "o teste espera exceção em vez de a nota se copiar"


def test_lacuna_2_a_ficha_nao_inventa_regra_no_esquema_e_a_navegacao_tem_teste():
    _frente()
    historica = _prosa(HISTORICA)
    assert "o esquema manda escolher a conservadora" not in historica, (
        "a ficha ainda atribui ao esquema uma regra que não existe"
    )
    assert "o esquema não tem uma regra que a mande" in historica, (
        "a ficha não registra que a escolha foi do executor, não do esquema"
    )
    assert "dividir a Auditoria depois muda só a navegação" in historica, (
        "a ficha não registra o caminho de volta da escolha"
    )
    assert "lacuna 2 da #4777" in historica, "a ficha não cita a lacuna que corrigiu"
    admin = _texto(ADMIN)
    assert f"def {CASO_MENU}(" in admin, "a navegação do grupo Fiscal não tem teste"
    assert 'group["title"] == "Fiscal"' in admin, "o teste não procura o grupo Fiscal"
    assert 'item["title"] == "Notas fiscais"' in admin, "o teste não procura as Notas fiscais"


def test_lacuna_3_a_chave_duplicada_vira_decisao_conservadora_com_teste():
    _frente()
    historica = _prosa(HISTORICA)
    assert "Decisão a confirmar com o dono" not in historica, "a chave duplicada ainda está a confirmar"
    assert "Decisão tomada pela saída conservadora" in historica, (
        "a ficha não registra a decisão conservadora"
    )
    assert "abortar sem gravar nada" in historica, "a ficha não diz que o aborto não grava"
    assert CASO_CHAVE in historica, "a ficha não nomeia o teste que trava o aborto"
    corpo = _corpo(_texto(TESTE), CASO_CHAVE)
    assert "pytest.raises(RuntimeError" in corpo, "o teste não espera o aborto"
    assert 'reference__in=["NOTA-ANTES", "NOTA-COPIA"]' in corpo, (
        "o teste não afirma que nada foi gravado"
    )


def test_a_frente_e_o_aceite_estao_registrados():
    _frente()
    compromisso = json.loads(_texto(RAIZ / "docs/coordination/commitments/DEV-2026-1048.json"))
    assert compromisso["estado"] == "FEITO"
    assert "#4777" in compromisso["prova"]


@pytest.mark.django_db
def test_a_legacy_note_with_a_non_iso_date_is_copied_without_the_time():
    access_key = access_key_for("LAC4777-SEM-DATA")
    Order.objects.create(
        ref="LAC4777-SEM-DATA",
        channel_ref="web",
        status=Order.Status.COMPLETED,
        total_q=1200,
        data={
            "nfce_access_key": access_key,
            "nfce_authorized_at": "ontem",
            "nfce_status": "authorized",
        },
    )

    importlib.import_module(MIGRATION).copy_notes(django_apps, None)

    document = FiscalDocument.objects.get(reference="LAC4777-SEM-DATA")
    assert document.status == FiscalDocument.Status.AUTHORIZED
    assert document.access_key == access_key
    assert document.authorized_at is None
