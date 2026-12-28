"""O leitor de avisos do teste da queda do Redis não disputa a tabela com quem grava (DEV-2026-1795).

``test_sse_redis_fanout_volta`` lê os avisos em laço enquanto a thread do executor grava o aviso da queda. No SQLite
em memória com cache compartilhado, o leitor que cruza com a gravação recebia "database table is locked" na hora, sem
espera, e derrubava da fila um PR que nada tinha com isso (#6047, 28/12). Aqui o cruzamento é forçado.
"""

from __future__ import annotations

import threading

import pytest
from django.db import connection, transaction

from shopman.backstage.models import OperatorAlert
from shopman.shop.tests.test_sse_redis_fanout_volta import _fanout_alerts


@pytest.mark.django_db(transaction=True)
def test_ler_os_avisos_enquanto_outra_thread_grava_nao_trava():
    if connection.vendor != "sqlite":
        pytest.skip("a trava de tabela é do SQLite em memória; no Postgres o leitor não espera")
    outcome: list = []

    def read():
        try:
            outcome.append(_fanout_alerts())
        except Exception as error:  # noqa: BLE001 (a thread devolve o erro ao teste)
            outcome.append(error)

    with transaction.atomic():
        OperatorAlert.objects.create(type="integration_failed", message="Dedupe: redis: prova")
        reader = threading.Thread(target=read)
        reader.start()
        reader.join(10)

    assert outcome and isinstance(outcome[0], list), outcome
