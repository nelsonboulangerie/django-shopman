"""A trava do #4604 no aceite do seed: pedido de borda não ganha reserva.

O comportamento já estava certo no main; a lacuna era o aceite não afirmar a
ausência de ``hold_ids`` no pedido de cenário de borda, então um executor que
reservasse todos os pedidos abertos passaria verde. A trava mora em
``_edge_case_refs_with_hold`` e é usada por
``test_nelson_seed_populates_production_history_alerts_and_batches``. Este teste
prova as duas pontas: a trava existe e ela acusa o hold no pedido de borda.
"""

from types import SimpleNamespace

from shopman.backstage.tests import test_nelson_seed_operational as seed_test


def test_o_aceite_do_seed_trava_o_pedido_de_borda_que_ganhou_reserva():
    travar = getattr(seed_test, "_edge_case_refs_with_hold", None)
    assert travar is not None, (
        "o aceite do seed precisa afirmar a ausência de hold_ids no pedido de borda (#4604)"
    )
    assert travar([
        SimpleNamespace(ref="PEDIDO-BORDA", data={"hold_ids": [{"hold_id": "H-1"}]}),
        SimpleNamespace(ref="PEDIDO-COMUM", data={}),
    ]) == ["PEDIDO-BORDA"]
    assert travar([SimpleNamespace(ref="PEDIDO-BORDA", data={})]) == []
