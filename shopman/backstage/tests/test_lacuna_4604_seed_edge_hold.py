"""A trava do #4604 no aceite do seed: pedido de borda não ganha reserva.

O comportamento já estava certo no main; a lacuna era o aceite não afirmar a
ausência de ``hold_ids`` no pedido de cenário de borda, então um executor que
reservasse todos os pedidos abertos passaria verde. A trava mora em
``_edge_case_refs_with_hold`` e é usada por
``test_nelson_seed_populates_production_history_alerts_and_batches``. Este teste
prova as três pontas: a trava existe, o teste real do seed a afirma sobre os
pedidos que ele seleciona, e ela acusa a chave ``hold_ids`` mesmo quando o valor
é uma lista vazia.
"""

import ast
import inspect
import textwrap
from types import SimpleNamespace

import pytest

from shopman.backstage.tests import test_nelson_seed_operational as seed_test

pytestmark = pytest.mark.varredura


def _teste_real_trava_o_pedido_de_borda() -> bool:
    """O teste do seed seleciona os ``edge_case`` e afirma a helper sobre eles."""
    teste = getattr(
        seed_test, "test_nelson_seed_populates_production_history_alerts_and_batches", None
    )
    if teste is None:
        return False
    try:
        fonte = textwrap.dedent(inspect.getsource(teste))
    except (OSError, TypeError):
        return False
    arvore = ast.parse(fonte)
    selecionados = set()
    for no in ast.walk(arvore):
        if not isinstance(no, ast.Assign) or not isinstance(no.value, ast.Call):
            continue
        palavras = {kw.arg: kw.value for kw in no.value.keywords}
        has_edge_case = (
            isinstance(palavras.get("data__has_key"), ast.Constant)
            and palavras["data__has_key"].value == "edge_case"
        )
        status = palavras.get("status__in")
        valores = (
            {el.value for el in status.elts if isinstance(el, ast.Constant)}
            if isinstance(status, (ast.List, ast.Tuple, ast.Set))
            else set()
        )
        if has_edge_case and {"accepted", "preparing", "ready"} <= valores:
            selecionados.update(
                alvo.id for alvo in no.targets if isinstance(alvo, ast.Name)
            )
    for no in ast.walk(arvore):
        if not isinstance(no, ast.Assert):
            continue
        teste_assert = no.test
        if (
            isinstance(teste_assert, ast.UnaryOp)
            and isinstance(teste_assert.op, ast.Not)
            and isinstance(teste_assert.operand, ast.Call)
            and isinstance(teste_assert.operand.func, ast.Name)
            and teste_assert.operand.func.id == "_edge_case_refs_with_hold"
            and len(teste_assert.operand.args) == 1
            and isinstance(teste_assert.operand.args[0], ast.Name)
            and teste_assert.operand.args[0].id in selecionados
        ):
            return True
    return False


def test_o_aceite_do_seed_trava_o_pedido_de_borda_que_ganhou_reserva():
    travar = getattr(seed_test, "_edge_case_refs_with_hold", None)
    assert travar is not None, (
        "o aceite do seed precisa afirmar a ausência de hold_ids no pedido de borda (#4604)"
    )
    # A helper existir não basta: o teste real do seed tem de afirmá-la sobre
    # os pedidos que ele mesmo selecionou com data__has_key="edge_case".
    assert _teste_real_trava_o_pedido_de_borda(), (
        "o teste real do seed não afirma a ausência de hold_ids nos pedidos de borda (#4604)"
    )
    # O contrato é a presença da chave, não o valor: hold_ids vazio também acusa.
    assert travar([
        SimpleNamespace(ref="BORDA-COM-HOLD", data={"hold_ids": [{"hold_id": "H-1"}]}),
        SimpleNamespace(ref="BORDA-COM-CHAVE-VAZIA", data={"hold_ids": []}),
        SimpleNamespace(ref="PEDIDO-COMUM", data={}),
    ]) == ["BORDA-COM-HOLD", "BORDA-COM-CHAVE-VAZIA"]
    assert travar([SimpleNamespace(ref="PEDIDO-COMUM", data={})]) == []
