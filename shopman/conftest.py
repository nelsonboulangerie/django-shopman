"""Shared pytest fixtures for the shopman surfaces (shop, storefront, backstage)."""

from __future__ import annotations

import pytest

from shopman.shop.tests.postgres_lock_rule import install as _install_postgres_lock_rule

# SQLite ignora FOR UPDATE; esta trava aplica a regra de lock do PostgreSQL a toda
# consulta da suíte (ver o módulo). Nasceu do pulso da gaveta (#1640).
_install_postgres_lock_rule()

#: As fixtures do pytest-django que abrem o banco (além do marcador e do TestCase do Django).
_PEDE_BANCO = frozenset({"db", "transactional_db", "django_db_reset_sequences", "django_db_serialized_rollback"})


def varredura_com_banco(item) -> bool:
    """O teste marcado `varredura` pede banco: marcador, fixture do pytest-django ou TestCase do Django."""
    from django.test import TransactionTestCase

    cls = getattr(item, "cls", None)
    return bool(item.get_closest_marker("varredura")) and bool(
        item.get_closest_marker("django_db")
        or _PEDE_BANCO & set(getattr(item, "fixturenames", ()))
        or (isinstance(cls, type) and issubclass(cls, TransactionTestCase))
    )


@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    """Teste `varredura` não usa banco (#5120, DEV-2026-1580).

    O `make ready` roda `pytest -m varredura` antes de enfileirar, e a promessa é ser leve: ler o
    repositório (AST, grep, arquivo) e nada mais. O teste marcado que pede banco reprova antes de o
    banco subir, com o nome e o que fazer; sob xdist também (uma recusa na coleta derrubava o worker
    sem a mensagem).
    """
    if varredura_com_banco(item):
        pytest.fail(
            f"teste marcado `varredura` usa banco: {item.nodeid}. A varredura do `make ready` só lê o "
            "repositório: tire o marcador desse teste ou o banco dele.",
            pytrace=False,
        )


@pytest.fixture(autouse=True)
def _migration_graph_back_to_the_top(request):
    """Teste de migração devolve o banco ao topo do grafo ao terminar.

    Vários testes migram o banco para um ponto antigo e terminam lá (o "antes"
    da migração que testam). O próximo teste do mesmo processo herdava um esquema
    de antes de toda migração posterior, e quebrava com ``no such column`` no
    primeiro campo novo. Só vale para módulos que usam o ``MigrationExecutor``.
    """
    yield
    if "MigrationExecutor" not in vars(request.module):
        return
    if request.node.get_closest_marker("django_db") is None:
        return
    from django.db import connection
    from django.db.migrations.executor import MigrationExecutor

    executor = MigrationExecutor(connection)
    targets = executor.loader.graph.leaf_nodes()
    if executor.migration_plan(targets):
        executor.migrate(targets)


@pytest.fixture(autouse=True)
def _avisos_fora_do_horario_de_silencio(monkeypatch):
    """A suíte também roda de noite: aviso ao cliente não espera a manhã, salvo no teste que põe a hora."""
    from shopman.shop.services import marketing_time

    monkeypatch.setattr(marketing_time, "quiet_wait", lambda now=None: None, raising=False)


@pytest.fixture(autouse=True)
def _materialized_channels(request):
    """Materializa os canais que o teste declara com ``@pytest.mark.channels("web", ...)``.

    A suíte roda no mesmo regime da produção: ``ChannelConfig.for_channel`` falha
    fechado quando o canal não existe no banco (#1868), e não há fallback de teste.
    Quem precisa de um canal o declara. A linha nasce vazia (config = defaults +
    ``Shop.defaults``), como o canal que o descritor cria sem overrides.
    """
    marker = request.node.get_closest_marker("channels")
    if marker is None:
        return
    import unittest

    if request.node.get_closest_marker("django_db") is None and not isinstance(
        request.instance, unittest.TestCase
    ):
        # Pedir o banco aqui, tarde, não reordena o teste: o pytest-django roda
        # os testes sem marca DEPOIS dos transacionais, e lá o esquema pode estar
        # num estado de migração antigo. Quem precisa de canal é teste de banco.
        pytest.fail("@pytest.mark.channels exige @pytest.mark.django_db no teste", pytrace=False)
    from shopman.shop.models import Channel

    for ref in marker.args:
        Channel.objects.get_or_create(ref=ref, defaults={"name": ref})


@pytest.fixture(autouse=True)
def _isolate_rules_state():
    """Keep process-level singletons deterministic across tests, regardless of order.

    Several process-level stores leak between tests because a transaction rollback
    removes DB rows without firing the signals/teardown that would clean up the
    derived in-Python state:

    * ``django.core.cache`` caches the active RuleConfig list under ``CACHE_KEY``
      and the singleton ``Shop`` under ``SHOP_CACHE_KEY``. A test that creates a
      ``Shop`` (rolled back afterwards) leaves a stale instance cached for the
      next test's ``Shop.load()``.
    * ``shopman.orderman`` registers validator *instances* (e.g. a
      ``business_hours`` rule with custom params) in an in-process registry; a
      test that registers one leaves it grabbed for every later test.
    * ``shopman.shop.rules.engine._bootstrapped`` is a module-level flag set once
      by ``bootstrap_active_rules()`` and never reset, so a test that triggers a
      bootstrap blocks re-bootstrap for every later test.
    * ``shopman.shop.services.attributes`` cacheia o REGISTRO de atributos sob
      ``CACHE_KEY``. Uma definição criada (ou alterada por migração) num teste
      sobrevive em cache para o seguinte, e a leitura passa a coagir o valor com
      a definição errada — devolvendo ``None`` em silêncio. Foi assim que o
      ``porcoes`` (texto) lido com a definição antiga (número) sumiu do seed.
    * ``shopman.shop.adapters._external._suppressed_reason`` is a module-level
      flag set by ``suppress()`` — which the ``seed`` command calls at startup and
      never restores. A test that runs ``seed`` (e.g. the Nelson seed coverage in
      backstage) leaves every external adapter inert for the rest of the process,
      so a later test that asserts a real send (``test_sms_opt_in_...``) sees no
      call and fails. It only reproduces under full-suite ordering, never in
      isolation — the classic test-pollution signature.
    * ``notification_manychat`` reserva o assinante no cache por uma janela de
      assentamento (uma mensagem com flow por pessoa por vez). A reserva de um teste
      deixaria o MESMO assinante sintético "ocupado" no seguinte.
    * ``dynamic_collections`` guarda o ranking dos Destaques por alguns minutos. Os
      pedidos de um teste (desfeitos no rollback) decidiriam os Destaques do
      seguinte.

    Clear the caches, reset the bootstrap flag, drop the suppression flag, and
    snapshot/restore the validator registry around each test so state created in
    one test cannot bleed into another.
    """
    from django.core.cache import cache
    from shopman.orderman import registry as orderman_registry

    from shopman.shop import dynamic_collections
    from shopman.shop.adapters import _external
    from shopman.shop.models.shop import SHOP_CACHE_KEY
    from shopman.shop.rules import engine as rules_engine
    from shopman.shop.services import attributes as attributes_service

    reg = orderman_registry._registry
    with reg._lock:
        validators_snapshot = list(reg._validators)

    def _reset_process_state() -> None:
        cache.delete(rules_engine.CACHE_KEY)
        cache.delete(attributes_service.CACHE_KEY)
        cache.delete(SHOP_CACHE_KEY)
        dynamic_collections.invalidate_featured_ranking()
        _drop_manychat_flow_reservations()
        rules_engine._bootstrapped = False
        _external._suppressed_reason = None

    _reset_process_state()

    yield

    _reset_process_state()
    with reg._lock:
        reg._validators[:] = validators_snapshot


def _drop_manychat_flow_reservations() -> None:
    """Apagar as reservas ``manychat:flow-busy:*`` do cache local da suíte.

    O cache da suíte é LocMem, que não tem busca por padrão; as chaves são poucas e
    vivem no dicionário interno, então a varredura é direta.
    """
    from django.core.cache import caches

    from shopman.shop.services.manychat_marketing_safety import FLOW_RESERVATION_KEY_PREFIX

    backend = caches["default"]
    store = getattr(backend, "_cache", None)
    lock = getattr(backend, "_lock", None)
    if not isinstance(store, dict) or lock is None:
        return
    prefix = backend.make_key(FLOW_RESERVATION_KEY_PREFIX)
    with lock:
        for key in [key for key in store if key.startswith(prefix)]:
            backend._delete(key)


# A fixture `_identifica_o_operador_da_sessao` viveu aqui entre o T4 e a D1
# Parte B, e morreu de causa boa.
#
# Ela existia porque havia DUAS identidades: `force_login` estabelecia a sessão do
# DISPOSITIVO, e a permissão era conferida contra um "operador ativo" guardado à
# parte, que o teste nunca criava — 302 testes batiam em 403 `station_locked`.
# A fixture preenchia esse segundo sujeito.
#
# Com a D1 Parte B existe uma identidade só: quem prova o PIN vira a sessão. Então
# `force_login(alguem)` JÁ é "alguém se identificou", sem ajuda nenhuma do
# harness, e o marcador `estacao_travada` também perdeu o sentido — estação
# travada agora é, literalmente, ninguém logado.
#
# Uma peça de harness que some porque o desenho ficou mais simples é o melhor
# tipo de dívida paga.
