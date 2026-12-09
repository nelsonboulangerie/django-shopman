"""DEV-2026-284: o python-dateutil fica travado no Dependabot a partir da 3, e só enquanto o botocore exigir.

O python-dateutil 4.0 não instala com o botocore, que exige ``python-dateutil<3`` (#3891), e o PR do Dependabot
voltaria a cada segunda. O teste lê a exigência real do botocore instalado: no dia em que o teto mudar, ele
diz que a trava muda. Sem Django e sem rede: roda com ``-p no:django``, como os outros testes de ``scripts/``.
"""

from __future__ import annotations

from importlib.metadata import requires
from pathlib import Path

import pytest
import yaml
from packaging.requirements import Requirement
from packaging.version import Version

# O que o teste lê do checkout sem importar: o check-fast o escolhe quando isso muda.
EXERCISES = (".github/dependabot.yml", "constraints.txt")

ROOT = Path(__file__).resolve().parents[2]


def travas_do_pip(dado: object) -> list:
    """O `ignore` da única entrada pip da raiz; YAML torto reprova por asserção, nunca por AttributeError."""
    assert isinstance(dado, dict), "o dependabot.yml não é um mapa"
    updates = dado.get("updates")
    assert isinstance(updates, list), "o dependabot.yml não tem a lista updates"
    assert all(isinstance(u, dict) for u in updates), "entrada de updates que não é mapa"
    pips = [u for u in updates if u.get("package-ecosystem") == "pip" and u.get("directory") == "/"]
    assert len(pips) == 1, f"o dependabot.yml tem {len(pips)} entradas pip da raiz; é uma"
    ignore = pips[0].get("ignore", [])
    assert isinstance(ignore, list), "o ignore do pip não é lista"
    assert all(isinstance(t, dict) for t in ignore), "entrada do ignore do pip que não é mapa"
    return ignore


def _fixado(nome: str) -> Version:
    for linha in (ROOT / "constraints.txt").read_text(encoding="utf-8").splitlines():
        pacote, sep, versao = linha.strip().partition("==")
        if sep and pacote.strip().lower() == nome.lower():
            return Version(versao.strip())
    raise AssertionError(f"{nome} não está fixado no constraints.txt")


def test_dateutil_travado_a_partir_da_3():
    dado = yaml.safe_load((ROOT / ".github/dependabot.yml").read_text(encoding="utf-8"))
    travas = [t for t in travas_do_pip(dado) if t.get("dependency-name") == "python-dateutil"]
    assert travas == [{"dependency-name": "python-dateutil", "versions": [">=3.0.0"]}]


PIP = {"package-ecosystem": "pip", "directory": "/"}


TORTOS = (
    None, [], "texto", 1, True, {}, {"updates": None}, {"updates": [None]}, {"updates": ["pip"]}, {"updates": [PIP, None]}, {"updates": []}, {"updates": [PIP, PIP]},
    {"updates": [{**PIP, "ignore": None}]}, {"updates": [{**PIP, "ignore": [None]}]},
    {"updates": [{**PIP, "ignore": ["python-dateutil"]}]},
)


def test_entrada_torta_reprova_por_assercao():
    for dado in TORTOS:
        with pytest.raises(AssertionError):
            travas_do_pip(dado)
    assert travas_do_pip({"updates": [dict(PIP)]}) == []


def test_dateutil_segue_travado_porque_o_botocore_exige():
    assert _fixado("python-dateutil").major == 2
    reqs = [Requirement(r) for r in requires("botocore") or []]
    achados = [r for r in reqs if r.name.lower() == "python-dateutil" and r.marker is None]
    assert len(achados) == 1, f"o botocore instalado não exige o python-dateutil uma vez: {achados}"
    req = achados[0]
    # O teto efetivo é o menor `<`; outro operador que recusa versão (`<=`, `!=`, `==`, `~=`) muda a primeira recusada.
    tetos = [Version(s.version) for s in req.specifier if s.operator == "<"]
    outros = [str(s) for s in req.specifier if s.operator not in ("<", ">=", ">")]
    assert tetos and min(tetos) == Version("3.0.0") and not outros, (
        f"Trava sem motivo: o teto do botocore instalado no python-dateutil não é mais 3.0.0 ({req}); a trava do python-dateutil "
        "no .github/dependabot.yml passa à primeira versão que ele recusa, ou sai se ele não recusar nenhuma (#3891)"
    )
