"""O spec que o ensaio grava tem todo ``envs[].value`` em texto para o doctl (DEV-2026-1388).

``scripts/golive_ensaio.py`` gravava YAML com um Dumper que adivinhava quando pôr
aspas. Adivinhava errado em ``0o17``: o PyYAML (YAML 1.1) lê isso como texto e o
deixava sem aspas; o doctl (go-yaml) lê como número e o ``apps propose`` recusa o
spec inteiro (``cannot unmarshal number into ... envs.value of type string``). O
#5450 consertou o mesmo defeito no ``do_spec_apply.py`` gravando JSON, que não
adivinha nada. Este aceite relê os arquivos do ``depois`` e do ``reapontar`` (ida e
volta) como o doctl lê e exige ``str`` em todo ``value``, com o texto do vivo.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from scripts import golive_ensaio as ensaio
from shopman.shop.tests.test_golive_spec_delta import _env, _today

#: Os valores que enganam um leitor de YAML: octal do YAML 1.2, CNPJ com zero à
#: esquerda, inteiro e booleano. Todos são texto no vivo.
TRAPS = {"ENSAIO_OCTAL": "0o17", "ENSAIO_CNPJ": "02119381000158", "ENSAIO_INTEIRO": "15", "ENSAIO_BOOL": "true"}


class _ReadsLikeDoctl(yaml.SafeLoader):
    """Lê sem aspas como o doctl (go-yaml): ``0o17`` e ``02119381000158``, texto para o PyYAML, são número lá."""


_ReadsLikeDoctl.add_implicit_resolver(
    "!numero-do-doctl",
    re.compile(r"^(?:[-+]?(?:\.[0-9]+|[0-9][0-9_]*(?:\.[0-9]*)?)(?:[eE][-+]?[0-9]+)?|0[xob][0-9a-fA-F_]+)$"),
    list("-+.0123456789"),
)
_ReadsLikeDoctl.add_constructor("!numero-do-doctl", lambda loader, node: ("número", loader.construct_scalar(node)))


def _values(spec: dict) -> dict[tuple[str, str], object]:
    found = {("", env["key"]): env.get("value") for env in spec.get("envs", [])}
    for kind in ("services", "workers", "jobs", "static_sites"):
        for component in spec.get(kind) or []:
            found.update({(component["name"], env["key"]): env.get("value") for env in component.get("envs") or []})
    return found


def _live(tmp_path: Path) -> Path:
    spec = _today()
    spec["databases"] = [{"cluster_name": "shopman-staging-postgres", "db_name": "shopman", "engine": "PG", "name": "postgres"}]
    spec["envs"].extend(_env(key, value) for key, value in TRAPS.items())
    path = tmp_path / "antes.yaml"
    path.write_text(yaml.safe_dump(spec, sort_keys=False), encoding="utf-8")
    return path


def test_todo_value_gravado_pelo_ensaio_e_texto_para_o_doctl(tmp_path):
    antes = _live(tmp_path)
    live = _values(yaml.safe_load(antes.read_text(encoding="utf-8")))
    assert {live[("", key)] for key in TRAPS} == set(TRAPS.values()), "o vivo de exemplo perdeu os valores que enganam"

    depois, novo = tmp_path / "depois.ensaio.yaml", tmp_path / "reapontado.ensaio.yaml"
    volta = tmp_path / "volta.ensaio.yaml"
    assert ensaio.main(["depois", "--antes", str(antes), "--saida", str(depois)]) == 0
    reapontar = ["reapontar", "--antes", str(antes), "--cluster", "drill", "--saida", str(novo), "--saida-volta", str(volta)]
    assert ensaio.main(reapontar) == 0

    for path in (depois, novo, volta):
        text = path.read_text(encoding="utf-8")
        assert text.startswith("# ENSAIO GERAL DA VIRADA"), path.name
        as_doctl = _values(yaml.load(text, Loader=_ReadsLikeDoctl))
        not_text = sorted(key for key, value in as_doctl.items() if not isinstance(value, str))
        assert not_text == [], f"{path.name}: o doctl lê como número o value de {not_text}"
        # O texto de cada valor que enganava chega intacto, sem mudar tipo nem texto.
        assert {key: as_doctl[("", key)] for key in TRAPS} == TRAPS, path.name

    # A ida muda só a referência do DATABASE_URL; a volta é o vivo, texto por texto.
    ida = _values(yaml.load(novo.read_text(encoding="utf-8"), Loader=_ReadsLikeDoctl))
    assert ida == {**live, ("", "DATABASE_URL"): "${postgres-restaurado.shopman-staging-pool.DATABASE_URL}"}
    assert _values(yaml.load(volta.read_text(encoding="utf-8"), Loader=_ReadsLikeDoctl)) == live
