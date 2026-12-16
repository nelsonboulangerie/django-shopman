"""Numeração de migração: a nova pega número acima do maior do app.

A trava de deploy (``migration_safety.collect_ahead``, DEV-2026-1313) separa o rollback da história de squash
pelo número e pela ordem de aplicação. Uma migração nova com número de buraco (``0030_x`` depois da ``0155``),
aplicada no mesmo ``migrate`` antes de uma que o código antigo já conhecia, escaparia das duas réguas. O gate de
numeração (``scripts/check_migrations.py``, ``migrations.prefix_collisions``) fecha a porta na origem: toda
migração tem número acima do maior número dos ancestrais do mesmo app.

O script vive fora da árvore do pacote, então o módulo é carregado por caminho (mesmo padrão de
``test_migration_prefix_gate.py``). Nenhum teste lê símbolo novo do módulo direto: no main de antes eles falham
por assertion, não por atributo ausente.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "check_migrations.py"
_spec = importlib.util.spec_from_file_location("check_migrations_numeracao", _SCRIPT)
check_migrations = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = check_migrations
_spec.loader.exec_module(check_migrations)


class _Graph:
    """Grafo na forma do ``MigrationGraph``: ``node_map[chave].parents``, ``nodes`` e folhas."""

    def __init__(self, parents: dict[tuple[str, str], list[tuple[str, str]]]):
        self.node_map = {
            key: SimpleNamespace(key=key, parents=[SimpleNamespace(key=p) for p in deps])
            for key, deps in parents.items()
        }
        self.nodes = dict.fromkeys(parents, SimpleNamespace())
        children = {p for deps in parents.values() for p in deps}
        self._leaves = [key for key in parents if key not in children]

    def leaf_nodes(self):
        return list(self._leaves)


def _verdict(parents):
    return check_migrations.migration_prefix_check(_Graph(parents), strict=False)


def test_cadeia_em_ordem_passa():
    resultado = _verdict(
        {
            ("shop", "0001_initial"): [],
            ("shop", "0154_a"): [("shop", "0001_initial")],
            ("shop", "0155_b"): [("shop", "0154_a")],
            ("shop", "0156_c"): [("shop", "0155_b")],
        }
    )
    assert resultado.status == "passed", resultado.message


def test_numero_de_buraco_depois_da_ponta_reprova_e_diz_o_que_fazer():
    resultado = _verdict(
        {
            ("shop", "0001_initial"): [],
            ("shop", "0155_b"): [("shop", "0001_initial")],
            ("shop", "0030_nova_num_buraco"): [("shop", "0155_b")],
        }
    )
    assert resultado.status == "failed"
    assert "shop.0030_nova_num_buraco" in resultado.message
    assert "acima do maior" in resultado.message


def test_numero_igual_ao_do_ancestral_reprova_sem_dizer_que_e_menor():
    resultado = _verdict(
        {
            ("shop", "0155_a"): [],
            ("shop", "0155_b"): [("shop", "0155_a")],
        }
    )
    assert resultado.status == "failed"
    assert "shop.0155_b vem depois de shop.0155_a" in resultado.message
    assert "abaixo" not in resultado.message.split(".")[0]


def test_ancestral_de_outro_app_nao_conta():
    """``shop.0002`` depender de ``orderman.0090`` não obriga o número do shop a passar de 90."""
    resultado = _verdict(
        {
            ("orderman", "0090_x"): [],
            ("shop", "0001_initial"): [],
            ("shop", "0002_y"): [("shop", "0001_initial"), ("orderman", "0090_x")],
        }
    )
    assert resultado.status == "passed", resultado.message


def test_ancestral_indireto_do_mesmo_app_conta():
    """O teto é o maior número entre TODOS os ancestrais do app, não só o pai direto."""
    resultado = _verdict(
        {
            ("shop", "0155_b"): [],
            ("orderman", "0010_ponte"): [("shop", "0155_b")],
            ("shop", "0040_nova"): [("orderman", "0010_ponte")],
        }
    )
    assert resultado.status == "failed"
    assert "shop.0040_nova" in resultado.message


def test_grafo_real_passa_e_a_divida_herdada_ainda_existe():
    """O CI fica verde e a dívida nomeada não apodrece: cada herdada ainda está abaixo de um ancestral."""
    from django.db.migrations.loader import MigrationLoader

    graph = MigrationLoader(None, ignore_no_migrations=True).graph
    resultado = check_migrations.migration_prefix_check(graph, strict=False)
    assert resultado.status == "passed", resultado.message
    medidas = {(item["app"], item["migration"]) for item in resultado.details.get("below_ancestor", [])}
    assert medidas == {("shop", "0150_nota_do_pedido_no_documento_fiscal")}
    # A lista nomeada é exatamente a medida: exceção que não existe mais (ou inventada) reprova.
    assert set(getattr(check_migrations, "LEGACY_BELOW_ANCESTOR", frozenset())) == medidas
