"""A limpeza da virada com os workers de pé: a ordem do SQL, em qualquer banco.

Na virada ninguém para os workers (a DigitalOcean não aceita zero instâncias) e eles gravam
a cada ciclo. Uma linha gravada entre o ``DELETE`` e a conferência reprovava a limpeza, que
desfazia tudo. Aqui se prova que a gravação de fora é segurada antes da primeira contagem.
E a espera que estoura em qualquer passo, commit incluído, para a limpeza com aviso.
A prova com duas conexões está em ``test_purga_com_worker_de_pe_postgres.py``.
"""

from __future__ import annotations

from django.db import OperationalError, connection, connections
from shopman.orderman.models import Directive
from shopman.stockman.models import Quant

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


def test_espera_estourada_em_qualquer_passo_para_a_limpeza_sem_gravar(db, monkeypatch):
    """Varre a transação inteira: o primeiro e o último comando de cada tipo, até o commit."""
    Directive.objects.create(topic="rehearsal", payload={})
    Quant.objects.create(sku="PAO-DA-VARREDURA")
    real_vendor = connection.vendor
    monkeypatch.setattr(connections["default"], "vendor", "postgresql")

    def rehearse(*, refuse_at: int | None, apply: bool) -> tuple[list[str], str]:
        emitted: list[str] = []

        def intercept(execute, sql, params, many, context):
            emitted.append(sql.split()[0].upper())
            if len(emitted) - 1 == refuse_at:
                raise OperationalError("canceling statement due to lock timeout")
            if real_vendor != "postgresql" and sql.startswith(("SET LOCAL", "LOCK TABLE")):
                return None
            return execute(sql, params, many, context)

        outcome = "terminou"
        with connection.execute_wrapper(intercept):
            try:
                synthetic_purge.run(apply=apply)
            except Exception as exc:  # noqa: BLE001 - o tipo é o que se confere
                outcome = f"{type(exc).__name__}: {exc}"
        return emitted, outcome

    # O ensaio termina em ROLLBACK e RELEASE; a gravação, só em RELEASE (o commit deste teste).
    verbs = [verb for verb in rehearse(refuse_at=None, apply=False)[0] if verb != "ROLLBACK"]
    assert {"DELETE", "INSERT", "UPDATE", "SELECT", "RELEASE"} <= set(verbs)
    steps = {verbs.index(verb) for verb in verbs} | {len(verbs) - 1 - verbs[::-1].index(verb) for verb in verbs}

    loose = {}
    for step in sorted(steps):
        _emitted, outcome = rehearse(refuse_at=step, apply=True)
        kept = (Directive.objects.count(), Quant.objects.count())
        if not outcome.startswith("PurgeAborted") or "nada foi gravado" not in outcome or kept != (1, 1):
            loose[f"{step} {verbs[step]}"] = (outcome, kept)
    assert loose == {}, "a espera estourou e quem comanda a virada recebeu o erro cru do banco"
