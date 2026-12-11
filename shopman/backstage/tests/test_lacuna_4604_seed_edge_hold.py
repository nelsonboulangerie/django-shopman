"""A trava do #4604 no aceite do seed: pedido de borda não ganha reserva.

O comportamento já estava certo no main; a lacuna era o aceite não afirmar a
ausência de ``hold_ids`` no pedido de cenário de borda, então um executor que
reservasse todos os pedidos abertos passaria verde. A trava mora em
``_edge_case_refs_with_hold`` e é usada por
``test_nelson_seed_populates_production_history_alerts_and_batches``. Este teste
prova as três pontas: a trava existe, o teste real do seed a chama, e ela acusa
a chave ``hold_ids`` mesmo quando o valor é uma lista vazia.
"""

from types import SimpleNamespace

from shopman.backstage.tests import test_nelson_seed_operational as seed_test


def test_o_aceite_do_seed_trava_o_pedido_de_borda_que_ganhou_reserva():
    travar = getattr(seed_test, "_edge_case_refs_with_hold", None)
    assert travar is not None, (
        "o aceite do seed precisa afirmar a ausência de hold_ids no pedido de borda (#4604)"
    )
    # A helper existir não basta: o teste real do seed tem de chamá-la.
    teste_do_seed = getattr(
        seed_test, "test_nelson_seed_populates_production_history_alerts_and_batches", None
    )
    assert teste_do_seed is not None
    assert "_edge_case_refs_with_hold" in teste_do_seed.__code__.co_names, (
        "o teste do seed não chama a trava do pedido de borda (#4604)"
    )
    # O contrato é a presença da chave, não o valor: hold_ids vazio também acusa.
    assert travar([
        SimpleNamespace(ref="BORDA-COM-HOLD", data={"hold_ids": [{"hold_id": "H-1"}]}),
        SimpleNamespace(ref="BORDA-COM-CHAVE-VAZIA", data={"hold_ids": []}),
        SimpleNamespace(ref="PEDIDO-COMUM", data={}),
    ]) == ["BORDA-COM-HOLD", "BORDA-COM-CHAVE-VAZIA"]
    assert travar([SimpleNamespace(ref="PEDIDO-COMUM", data={})]) == []
