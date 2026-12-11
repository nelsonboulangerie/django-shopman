"""Aceite do reparo das cinco lacunas da auditoria #4654 na ficha DEV-2026-283.

A auditoria do PR #4633 mediu cinco lacunas de aceite e prova na ficha da recusa
da próxima data: (1) o 409 sem ``title`` com ``detail``; (2) a linha pausada ou
recusada por código que não é ``insufficient_supply`` com ``delivery_date``; (3)
o aviso de sucesso da troca; (4) a antecedência por item conferida só por grep; e
(5) a régua do dia e o rótulo conferidos só por assinatura. O código do main já
faz o certo em todos os casos; o que faltava era a trava de cada um.

No main de antes este aceite falha por ``AssertionError``: a ficha desta frente e
os casos novos não existem lá. No PR, ele lê a ficha real e os arquivos de aceite
e confere que cada lacuna virou teste exercitado. Não toca em banco, rede nem
browser.
"""

from __future__ import annotations

import json
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
FICHA = RAIZ / "docs/frentes/DEV-2026-1034.md"
ACEITE = "docs/tests/test_lacunas_4654.py"
SERVIDOR = RAIZ / "shopman/storefront/tests/api/test_checkout_stock_alternatives.py"
DIA = RAIZ / "shopman/shop/tests/test_preorder_day_rules.py"
LEAD = RAIZ / "shopman/storefront/tests/test_checkout_lead_time.py"
VITEST = RAIZ / "surfaces/storefront-nuxt/tests/components/substituteSheet.test.ts"
CART = RAIZ / "surfaces/storefront-nuxt/app/composables/useCartState.ts"


def _texto(caminho: Path) -> str:
    return caminho.read_text(encoding="utf-8")


def _cabecalho(caminho: Path) -> dict:
    linhas = _texto(caminho).splitlines()
    inicio = linhas.index("---")
    fim = linhas.index("---", inicio + 1)
    return json.loads("\n".join(linhas[inicio + 1:fim]))


def _prova_com(texto: str) -> dict:
    return next(prova for prova in _cabecalho(FICHA)["provas"] if texto in prova["afirma"])


def _frente_registrada() -> None:
    assert FICHA.is_file(), "a ficha DEV-2026-1034 registra o reparo das cinco lacunas"
    cabecalho = _cabecalho(FICHA)
    assert cabecalho["id"] == "DEV-2026-1034"
    assert cabecalho["estado"] == "FECHADA"
    assert cabecalho["trilho"] == "rapido"
    assert cabecalho["aceite"] == [ACEITE]
    assert len(cabecalho["tarefas"]) == 1
    tarefa = cabecalho["tarefas"][0]
    assert tarefa["papel"] == "execucao"
    assert ACEITE in tarefa["pode_tocar"]
    ficha = _texto(FICHA)
    for numero in range(1, 6):
        assert f"- Lacuna {numero}:" in ficha


def test_lacuna_1_o_409_sem_title_mostra_o_detail():
    _frente_registrada()
    assert "409 da troca sem `title` mostra o `detail`" in _texto(FICHA)
    caso = _texto(VITEST)
    assert "it('a troca recusada sem title mostra o detail do servidor'" in caso
    assert "expect(toastError).toHaveBeenCalledWith('O sábado acabou de lotar')" in caso
    assert "String(data?.title || data?.detail" in _texto(CART)


def test_lacuna_2_pausa_e_recusa_que_nao_e_falta_nao_oferecem_dia():
    _frente_registrada()
    ficha = _texto(FICHA)
    assert "linha pausada" in ficha
    assert "insufficient_supply" in ficha
    caso = _texto(SERVIDOR)
    assert "def test_a_paused_line_offers_no_next_day" in caso
    assert "def test_a_refusal_that_is_not_shortage_offers_no_next_day" in caso
    assert "assert shortage.is_paused is True" in caso
    assert "assert shortage.cart_date is None" in caso
    assert "assert shortage.next_date is None" in caso


def test_lacuna_3_a_troca_aceita_confirma_a_data_no_aviso():
    _frente_registrada()
    assert "a troca aceita chama `useSonner.success`" in _texto(FICHA)
    caso = _texto(VITEST)
    assert "it('a troca aceita confirma a data no aviso'" in caso
    assert "expect(toastSuccess).toHaveBeenCalledWith('Pedido passado para sábado, 13/12.')" in caso
    assert "useSonner.success(`Pedido passado para ${issue.next_date_display}.`)" in _texto(CART)


def test_lacuna_4_a_antecedencia_e_exercitada_por_teste():
    _frente_registrada()
    prova = _prova_com("preorder_date_errors")
    assert "pytest" in prova["comando"]
    assert "test_date_before_lead_time_blocked_with_first_possible_date" in prova["comando"]
    assert "def preorder_date_errors(" not in prova["comando"]
    caso = _texto(LEAD)
    assert "def test_date_before_lead_time_blocked_with_first_possible_date" in caso
    assert 'self.assertIn("delivery_date", errors)' in caso
    assert 'self.assertIn(f"{LEAD_HOURS}h de antecedência", message)' in caso


def test_lacuna_5_a_regua_do_dia_e_o_rotulo_sao_exercitados():
    _frente_registrada()
    prova = _prova_com("régua do dia")
    assert "pytest" in prova["comando"]
    assert "test_preorder_day_rules.py" in prova["comando"]
    assert "def cart_day_refusal" not in prova["comando"]
    caso = _texto(DIA)
    assert "def test_a_closed_day_is_refused_for_the_whole_bag" in caso
    assert '== "Fechado: Folga. Escolha outra data."' in caso
    assert '== "amanhã, terça"' in caso
    assert '== "quarta, 09/12"' in caso
