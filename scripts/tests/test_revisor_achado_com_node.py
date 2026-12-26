"""O teste do achado roda com o Node da superfície que ele cita, como a prova da ficha já rodava.

No #5950 (25/12/2026) dois achados importantes eram `cd surfaces/production-nuxt && ... node_modules/.bin/vitest`: a
medição não preparava o Node da superfície, o teste saía por "ambiente" e o revisor aprovava. Os dois eram defeito.
Falsos aqui só o que a CI não tem: o `sandbox-exec` (um script que repassa o comando) e o `npm` (um binário posto em
`node_modules/.bin` no lugar da preparação).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import revisor  # noqa: E402

ACHADO = {"arquivo": "surfaces/loja-nuxt/dado.txt", "linha": 1, "gravidade": "importante", "certeza": "CONFIRMADO",
          "cenario": "o dado sai errado", "classe": "defeito",
          "teste": "cd surfaces/loja-nuxt && ferramenta-da-superficie dado.txt"}


@pytest.fixture
def copia(tmp_path, monkeypatch):
    copia = tmp_path / "copia"
    superficie = copia / "surfaces" / "loja-nuxt"
    superficie.mkdir(parents=True)
    (superficie / "package-lock.json").write_text("{}", encoding="utf-8")
    (superficie / "dado.txt").write_text("valor errado\n", encoding="utf-8")
    repassa = tmp_path / "repassa"  # no lugar do `sandbox-exec -f perfil comando...`
    repassa.write_text('#!/bin/sh\nshift 2\nexec "$@"\n', encoding="utf-8")
    repassa.chmod(0o755)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "TMPDIR": str(tmp_path), "PYTHONPATH": ""}
    monkeypatch.setattr(revisor, "SANDBOX", str(repassa))
    monkeypatch.setattr(revisor, "ambiente_da_medicao", lambda c: (Path(sys.executable), tmp_path / "perfil.sb", env))
    monkeypatch.setattr(revisor, "ambiente_do_node", lambda c, sup="": dict(env))
    monkeypatch.setattr(revisor, "perfil_do_node", lambda c: tmp_path / "node.sb")
    return copia


def instalar(copia: Path, sup: str) -> None:
    ferramenta = copia / sup / "node_modules" / ".bin" / "ferramenta-da-superficie"
    ferramenta.parent.mkdir(parents=True, exist_ok=True)
    ferramenta.write_text('#!/bin/sh\ncat "$1"\nexit 1\n', encoding="utf-8")  # roda e mostra o defeito
    ferramenta.chmod(0o755)


def test_finding_test_runs_with_surface_node(copia, monkeypatch):
    monkeypatch.setattr(revisor, "preparar_node", instalar)
    medido = revisor.medir_testes(copia, [ACHADO])[0]
    assert (medido["medido"], medido.get("rebaixado")) == ("reproduz", None)


def test_surface_that_cannot_be_prepared_says_why_and_is_not_run(copia, monkeypatch):
    def falha(c: Path, sup: str) -> None:
        raise revisor.Indisponivel("sem node_modules do lockfile")

    monkeypatch.setattr(revisor, "preparar_node", falha)
    medido = revisor.medir_testes(copia, [ACHADO])[0]
    assert medido["medido"] == "nao_medido"
    assert "sem node_modules do lockfile" in medido["rebaixado"]
