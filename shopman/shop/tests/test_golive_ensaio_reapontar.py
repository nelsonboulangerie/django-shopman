"""O spec da ida do §0b reaponta o app de verdade (ensaio de 21/12, #5375).

No ensaio de 21/12 o ``golive_ensaio.py reapontar`` trocou só o ``cluster_name``.
O deployment ficou ``ACTIVE``, mas o ``DATABASE_URL`` do app é a referência
``${postgres.shopman-staging-pool.DATABASE_URL}``: ela continuou resolvendo para o
pool do cluster original, o valor resolvido não mudou e nenhum contêiner
reiniciou. O app nunca falou com a cópia.

A ida certa renomeia o componente de banco e troca a referência para o nome novo:
o texto e o valor do ``DATABASE_URL`` mudam, e todo componente sobe de novo. O
spec é falso e sem segredo (``EV[...]`` de mentira); nada aqui fala com a DO.
"""

from __future__ import annotations

from scripts import golive_ensaio as ensaio
from shopman.shop.tests.test_golive_spec_delta import _today

RESTAURADO = "shopman-restore-drill-20261221"


def _vivo() -> dict:
    spec = _today()
    spec["databases"] = [
        {"cluster_name": "shopman-staging-postgres", "db_name": "shopman", "db_user": "shopman",
         "engine": "PG", "name": "postgres", "production": True, "version": "16"},
        {"cluster_name": "shopman-staging-cache", "engine": "VALKEY", "name": "cache", "production": True},
    ]
    return spec


def _flat(node, prefix=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _flat(value, f"{prefix}.{key}")
    elif isinstance(node, list):
        for index, value in enumerate(node):
            yield from _flat(value, f"{prefix}[{index}]")
    else:
        yield prefix, node


def _env(spec: dict, key: str) -> str:
    return next(entry["value"] for entry in spec["envs"] if entry["key"] == key)


def test_a_ida_troca_a_referencia_do_database_url_e_nao_so_o_cluster():
    antes = _vivo()

    ida = ensaio.repoint(antes, cluster=RESTAURADO)[0]

    # O que faltou em 21/12: com o mesmo texto, a referência resolve para o pool de antes.
    assert _env(ida, "DATABASE_URL") != _env(antes, "DATABASE_URL")
    assert _env(ida, "DATABASE_URL") == "${postgres-restaurado.shopman-staging-pool.DATABASE_URL}"
    banco = ida["databases"][0]
    assert (banco["name"], banco["cluster_name"]) == ("postgres-restaurado", RESTAURADO)
    # O banco novo herda usuário, base e versão: é o mesmo dado, restaurado.
    assert {k: v for k, v in banco.items() if k not in {"name", "cluster_name"}} == {
        k: v for k, v in antes["databases"][0].items() if k not in {"name", "cluster_name"}
    }


def test_a_ida_muda_o_banco_e_a_referencia_e_nada_mais():
    antes = _vivo()
    index = next(i for i, entry in enumerate(antes["envs"]) if entry["key"] == "DATABASE_URL")

    ida = ensaio.repoint(antes, cluster=RESTAURADO)[0]

    before, after = dict(_flat(antes)), dict(_flat(ida))
    changed = {key for key in before.keys() | after.keys() if before.get(key) != after.get(key)}
    assert changed == {".databases[0].name", ".databases[0].cluster_name", f".envs[{index}].value"}
    # Cache, segredos cifrados e o resto do app ficam como estavam.
    assert _env(ida, "REDIS_URL") == "${cache.REDIS_URL}"
    assert _env(ida, "DJANGO_SECRET_KEY") == "EV[1:antes-DJANGO_SECRET_KEY]"
