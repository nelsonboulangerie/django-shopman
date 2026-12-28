"""A limpeza da virada com os workers de pé: a ordem do SQL, em qualquer banco.

Na virada ninguém para os workers (a DigitalOcean não aceita zero instâncias) e eles gravam
a cada ciclo. Uma linha gravada entre o ``DELETE`` e a conferência reprovava a limpeza, que
desfazia tudo. Aqui se prova que a gravação de fora é segurada antes da primeira contagem.
A prova com duas conexões está em ``test_purga_com_worker_de_pe_postgres.py``.
"""

from __future__ import annotations

from django.db import connection, connections

from config import synthetic_purge


def test_a_gravacao_de_fora_e_segurada_antes_da_primeira_contagem(db, monkeypatch):
    real_vendor = connection.vendor
    emitted: list[str] = []

    def record(execute, sql, params, many, context):
        emitted.append(sql)
        if real_vendor != "postgresql" and sql.startswith(("SET LOCAL", "LOCK TABLE")):
            return None
        return execute(sql, params, many, context)

    monkeypatch.setattr(connections["default"], "vendor", "postgresql")
    with connection.execute_wrapper(record):
        synthetic_purge.run(apply=False)

    locks = [i for i, sql in enumerate(emitted) if sql.startswith("LOCK TABLE")]
    counts = [i for i, sql in enumerate(emitted) if "COUNT(" in sql.upper()]
    assert locks, "a limpeza não segura a gravação dos outros processos"
    assert locks[0] < counts[0], "contou antes de segurar a gravação"
    lock = emitted[locks[0]]
    assert "SHARE ROW EXCLUSIVE" in lock
    missing = [
        label
        for label, model in synthetic_purge.check_policy().items()
        if connection.ops.quote_name(model._meta.db_table) not in lock
    ]
    assert missing == [], "tabelas que outro processo ainda poderia mudar no meio"
